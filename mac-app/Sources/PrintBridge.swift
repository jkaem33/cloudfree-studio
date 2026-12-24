import AppKit
import WebKit

/// Printing and "Save as PDF" for the page (a WKWebView has no `window.print` of its own).
///
/// `window.print()` in the page and File > Print… both open the print dialog of macOS, which also
/// saves a PDF. Not installed in Enterprise: there content leaves the encrypted volume on no path.
@MainActor
final class PrintBridge: NSObject, WKScriptMessageHandler {
    func install(into controller: WKUserContentController) {
        controller.add(self, contentWorld: .page, name: "studioPrint")
        controller.addUserScript(WKUserScript(
            source: "window.print = () => window.webkit.messageHandlers.studioPrint.postMessage(null)",
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let page = message.webView else { return }
        Self.print(page)
    }

    static func print(_ page: WKWebView) {
        guard !AppConfig.enterprise, let window = page.window, window.attachedSheet == nil else { return }
        operation(for: page).runModal(for: window, delegate: nil, didRun: nil, contextInfo: nil)
    }

    static func operation(for page: WKWebView) -> NSPrintOperation {
        // A copy: the margins must not change what other print jobs of the app use
        let info = NSPrintInfo.shared.copy() as! NSPrintInfo
        info.horizontalPagination = .fit
        info.verticalPagination = .automatic
        info.isHorizontallyCentered = false
        info.isVerticallyCentered = false
        let operation = page.printOperation(with: info)
        operation.showsPrintPanel = true
        operation.showsProgressPanel = true
        operation.jobTitle = page.title ?? "Cloudfree Studio" // also the suggested name of the PDF
        // Without a size of its own, the view that draws the pages stays empty
        operation.view?.frame = NSRect(origin: .zero, size: info.paperSize)
        return operation
    }
}

/// File > Print… reaches the window through the responder chain.
extension WebWindowController: NSMenuItemValidation {
    private var shownPage: WKWebView? { window?.contentView as? WKWebView }

    @objc func printPage(_ sender: Any?) {
        if let page = shownPage { PrintBridge.print(page) }
    }

    func validateMenuItem(_ item: NSMenuItem) -> Bool {
        item.action != #selector(printPage(_:)) || shownPage != nil
    }
}
