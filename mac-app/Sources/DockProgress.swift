import AppKit
import WebKit

/// The progress of the running image as a bar on the Dock icon, so it can be seen while another app is in front.
///
/// The page reports a number from 0 to 1, or null when nothing runs (`web/src/lib/dock.ts`). Only this number
/// reaches the Dock: no file name and no prompt. A page that loads anew starts without a bar.
@MainActor
final class DockProgress: NSObject, WKScriptMessageHandler {
    private var shown: Double?
    /// Tool windows load the same script; only the main page speaks for the Dock.
    weak var page: WKWebView?

    func install(into controller: WKUserContentController) {
        controller.add(self, contentWorld: .page, name: "studioDock")
        controller.addUserScript(WKUserScript(
            source: "window.webkit.messageHandlers.studioDock.postMessage(null)",
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.webView === page else { return }
        show((message.body as? NSNumber)?.doubleValue)
    }

    /// nil or a value that is not a number takes the bar away.
    func show(_ value: Double?) {
        let next = value.flatMap { $0.isFinite ? (min(1, max(0, $0)) * 100).rounded() / 100 : nil }
        guard next != shown else { return }
        shown = next
        let tile = NSApp.dockTile
        if let next {
            let view = tile.contentView as? DockTileView ?? DockTileView(frame: NSRect(origin: .zero, size: tile.size))
            view.progress = next
            tile.contentView = view
        } else {
            tile.contentView = nil
        }
        tile.display()
    }
}

/// The app icon with a bar in its lower part. The Dock draws it once per `display()`.
final class DockTileView: NSView {
    var progress = 0.0

    override func draw(_ dirtyRect: NSRect) {
        NSApp.applicationIconImage.draw(in: bounds)
        let unit = bounds.width / 128
        let bar = NSRect(x: 22 * unit, y: 20 * unit, width: 84 * unit, height: 12 * unit)
        // dark ring and track, so the bar stays readable on the icon and on every desktop picture
        NSColor(white: 0, alpha: 0.72).setFill()
        NSBezierPath(roundedRect: bar.insetBy(dx: -2 * unit, dy: -2 * unit), xRadius: 8 * unit, yRadius: 8 * unit).fill()
        NSColor(white: 1, alpha: 0.28).setFill()
        NSBezierPath(roundedRect: bar, xRadius: 6 * unit, yRadius: 6 * unit).fill()
        // orange means live work in Studio (DESIGN.md); at least a full dot, so 0 % can be seen too
        NSColor(red: 0xff / 255, green: 0x8a / 255, blue: 0x55 / 255, alpha: 1).setFill()
        let filled = NSRect(x: bar.minX, y: bar.minY, width: max(bar.height, bar.width * progress), height: bar.height)
        NSBezierPath(roundedRect: filled, xRadius: 6 * unit, yRadius: 6 * unit).fill()
    }
}
