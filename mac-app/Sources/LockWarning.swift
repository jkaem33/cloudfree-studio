import AppKit

/// The last minute before the workspace locks itself: a small window that counts down. Any key, click or pointer
/// movement in Studio keeps the workspace open, so does the button (also through VoiceOver).
@MainActor
final class LockWarning {
    private let onStay: () -> Void
    private var panel: NSPanel?
    private let title = NSTextField(labelWithString: "")
    private let detail = NSTextField(wrappingLabelWithString: "")

    init(onStay: @escaping () -> Void) { self.onStay = onStay }

    func show(seconds: Int, config: AppConfig, unsaved: @escaping () async -> Bool) {
        title.stringValue = Text.lockWarning(seconds)
        guard panel == nil else { return }
        detail.stringValue = Text.lockWarningDetail
        let panel = makePanel()
        self.panel = panel
        panel.center()
        panel.orderFrontRegardless()
        NSAccessibility.post(element: panel, notification: .announcementRequested, userInfo: [
            .announcement: title.stringValue + ". " + detail.stringValue,
            .priority: NSAccessibilityPriorityLevel.high.rawValue,
        ])
        Task { @MainActor in
            let busy = await StudioStatus.fetch(config: config)?.busyDescription
            let lost = [busy.map(Text.lockInterrupts), await unsaved() ? Text.unsavedWork : nil].compactMap { $0 }
            guard !lost.isEmpty, self.panel === panel else { return }
            detail.stringValue = ([Text.lockWarningDetail] + lost).joined(separator: "\n\n")
            panel.setContentSize(panel.contentView?.fittingSize ?? panel.frame.size)
        }
    }

    func close() {
        panel?.close()
        panel = nil
    }

    @objc private func stay() { onStay() }

    private func makePanel() -> NSPanel {
        title.font = .monospacedDigitSystemFont(ofSize: 15, weight: .semibold)
        detail.font = .systemFont(ofSize: 13)
        let button = NSButton(title: Text.stayUnlocked, target: self, action: #selector(stay))
        button.keyEquivalent = "\r"
        let stack = NSStackView(views: [title, detail, button])
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 12
        stack.edgeInsets = NSEdgeInsets(top: 20, left: 20, bottom: 20, right: 20)
        detail.widthAnchor.constraint(equalToConstant: 340).isActive = true
        let panel = NSPanel(contentRect: .zero, styleMask: [.titled, .nonactivatingPanel], backing: .buffered, defer: false)
        panel.title = "Cloudfree Studio"
        panel.isReleasedWhenClosed = false
        panel.isRestorable = false
        panel.level = .floating
        panel.hidesOnDeactivate = false
        panel.worksWhenModal = true // also while a question of Studio is open
        panel.contentView = stack
        panel.setContentSize(stack.fittingSize)
        return panel
    }
}
