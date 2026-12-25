import AppKit
import WebKit

/// Says why nothing happened when Enterprise stops a shortcut, a drop or the context menu: a short text at the top of
/// the window for a few seconds, away from the text field. It takes no focus and no clicks, and VoiceOver reads it.
@MainActor
final class BlockedHint: NSObject, WKScriptMessageHandler {
    /// Stops the events in the page and reports the ones a person caused.
    static let script = """
    (() => {
      const hint = window.webkit?.messageHandlers?.studioBlocked;
      for (const name of ['copy','cut','drop','dragover','dragstart','contextmenu']) {
        window.addEventListener(name, e => {
          e.stopImmediatePropagation(); e.preventDefault();
          if (e.isTrusted && name !== 'dragover') hint?.postMessage(name);
        }, true);
      }
    })();
    """

    private let label = NSTextField(wrappingLabelWithString: "")
    private var panel: NSPanel?
    private var hiding: Timer?
    private var shown: [String: Date] = [:]

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        if message.frameInfo.isMainFrame, let name = message.body as? String { show(name, over: message.webView?.window) }
    }

    /// `name`: an event of the page or "print". The same text comes back after ten seconds at the earliest,
    /// so a repeated key press does not repeat it.
    func show(_ name: String, over window: NSWindow?) {
        guard let window, window.isVisible, let text = Text.blocked(name) else { return }
        guard Date().timeIntervalSince(shown[text] ?? .distantPast) > 10 else { return }
        shown[text] = Date()
        close()
        label.stringValue = text
        let panel = makePanel(width: min(460, window.frame.width - 80))
        self.panel = panel
        panel.setFrameOrigin(NSPoint(x: window.frame.midX - panel.frame.width / 2, y: window.frame.maxY - panel.frame.height - 48))
        window.addChildWindow(panel, ordered: .above)
        NSAccessibility.post(element: window, notification: .announcementRequested, userInfo: [
            .announcement: text, .priority: NSAccessibilityPriorityLevel.high.rawValue,
        ])
        let timer = Timer(timeInterval: 6, target: self, selector: #selector(close), userInfo: nil, repeats: false)
        RunLoop.main.add(timer, forMode: .common)
        hiding = timer
    }

    @objc func close() {
        hiding?.invalidate()
        guard let panel else { return }
        panel.parent?.removeChildWindow(panel)
        panel.close()
        self.panel = nil
    }

    private func makePanel(width: CGFloat) -> NSPanel {
        label.font = .systemFont(ofSize: 13)
        label.textColor = .labelColor
        label.alignment = .center
        label.isSelectable = false
        label.preferredMaxLayoutWidth = width - 32
        label.removeFromSuperview()
        let stack = NSStackView(views: [label])
        stack.edgeInsets = NSEdgeInsets(top: 10, left: 16, bottom: 10, right: 16)
        let box = NSBox() // follows light and dark mode by itself
        box.boxType = .custom
        box.fillColor = .windowBackgroundColor
        box.borderColor = .secondaryLabelColor
        box.cornerRadius = 8
        box.contentViewMargins = .zero
        box.contentView = stack
        let panel = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.isReleasedWhenClosed = false
        panel.isRestorable = false
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.ignoresMouseEvents = true
        panel.hidesOnDeactivate = false
        panel.contentView = box
        panel.setContentSize(stack.fittingSize)
        return panel
    }
}
