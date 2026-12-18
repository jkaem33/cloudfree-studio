import AppKit
import WebKit

/// The main window: first "starting …", then Studio in a WKWebView, and the recovery screen if the server
/// does not start.
///
/// What a browser does on its own, the web view has to be given explicitly: file pickers (attachments, photos),
/// downloads (images, export), microphone (dictation), confirmation dialogs and outside links (opened in the browser).
@MainActor
final class WebWindowController: NSWindowController, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    var onRetry: (() -> Void)?
    /// The recovery screen changed (diagnostics finished, details copied): for the test dump.
    var onRecoveryChanged: (() -> Void)?
    /// The page reported its UI language (on load if the person chose one, and on every change).
    var onPageLanguage: ((AppLanguage) -> Void)?

    private let config: AppConfig
    private let notifications: NotificationBridge
    private let languageBridge = LanguageBridge()
    private var webView: WKWebView?
    private let placeholder = PlaceholderView()
    private let recovery: RecoveryView
    private static let zoomKey = "CloudfreePageZoom"

    init(config: AppConfig, notifications: NotificationBridge) {
        self.config = config
        self.notifications = notifications
        self.recovery = RecoveryView(config: config)
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1320, height: 860),
            // without .fullSizeContentView: the content starts below the window buttons, nothing lies beneath them
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered, defer: false)
        window.title = "Cloudfree Studio"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.backgroundColor = .white
        window.minSize = NSSize(width: 900, height: 600)
        window.isReleasedWhenClosed = false
        window.tabbingMode = .disallowed
        window.center()
        window.setFrameAutosaveName("CloudfreeHauptfenster")
        super.init(window: window)
        window.delegate = self
        recovery.onRetry = { [weak self] in self?.onRetry?() }
        recovery.onChanged = { [weak self] in self?.onRecoveryChanged?() }
        languageBridge.onLanguage = { [weak self] lang in self?.onPageLanguage?(lang) }
        window.contentView = placeholder
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not supported") }

    // ⌘W only hides the window; Studio keeps running, a click on the Dock icon brings it back.
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        return false
    }

    // MARK: States

    func showStarting() {
        placeholder.show(.starting)
        window?.contentView = placeholder
    }

    func showStopping() {
        placeholder.show(.stopping)
        window?.contentView = placeholder
    }

    /// The recovery screen: what failed, the last 40 log lines and the ways out.
    func showError(_ failure: StartFailure, logTail: String) {
        recovery.show(failure, logTail: logTail)
        window?.contentView = recovery
        window?.makeFirstResponder(recovery.retryButton)
        let env = ProcessInfo.processInfo.environment
        // Tests only: CLOUDFREE_TEST_DIAGNOSE=1 runs the diagnostics at once (the dump then has them).
        if env["CLOUDFREE_TEST_DIAGNOSE"] == "1" { recovery.runDiagnostics() }
        // Tests only: CLOUDFREE_SNAPSHOT=/path.png saves an image of the recovery screen after 4 s.
        if let path = env["CLOUDFREE_SNAPSHOT"], !path.isEmpty {
            Task { @MainActor in
                try? await Task.sleep(for: .seconds(4))
                if window?.contentView === recovery { recovery.writeSnapshot(to: path) }
            }
        }
    }

    /// Redraws the start or recovery screen in the current language (the web page translates itself).
    func applyLanguage() {
        placeholder.applyLanguage()
        recovery.applyLanguage()
    }

    /// Title and text of the start or recovery screen, for the test dump.
    var placeholderText: String { window?.contentView === recovery ? recovery.text : placeholder.text }

    /// Copy Details of the recovery screen while it is shown, for the test dump.
    var recoveryDetails: String? { window?.contentView === recovery ? recovery.detailsText : nil }

    /// Shows Studio. `reload`: load the page again even if the web view shows Studio already
    /// (after the server restarted for an update, the interface may be new).
    func showStudio(reload: Bool = false) {
        let web = webView ?? makeWebView()
        webView = web
        window?.contentView = web
        if reload || web.url == nil || !config.isStudio(web.url!) {
            web.load(URLRequest(url: config.studioURL))
        }
    }

    func reload() {
        if let web = webView, window?.contentView === web { web.reload() } else { onRetry?() }
    }

    func zoom(by delta: CGFloat) {
        guard let web = webView else { return }
        web.pageZoom = min(2.0, max(0.6, (web.pageZoom + delta * 10).rounded() / 10))
        UserDefaults.standard.set(Double(web.pageZoom), forKey: Self.zoomKey)
    }

    func zoomReset() {
        webView?.pageZoom = 1
        UserDefaults.standard.removeObject(forKey: Self.zoomKey)
    }

    func notificationClicked(id: String) {
        let js = "window.__cloudfreeNotificationClick && window.__cloudfreeNotificationClick(\(jsString(id)))"
        webView?.evaluateJavaScript(js)
    }

    private func makeWebView() -> WKWebView {
        let conf = WKWebViewConfiguration()
        conf.websiteDataStore = .default() // localStorage (settings, drafts, language) is kept
        conf.applicationNameForUserAgent = "CloudfreeApp/1.0"
        conf.preferences.isElementFullscreenEnabled = true
        notifications.install(into: conf.userContentController)
        languageBridge.install(into: conf.userContentController)
        let web = WKWebView(frame: .zero, configuration: conf)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = false
        web.allowsMagnification = true
        web.isInspectable = true
        web.underPageBackgroundColor = .white
        let zoom = UserDefaults.standard.double(forKey: Self.zoomKey)
        if zoom > 0 { web.pageZoom = zoom }
        notifications.webView = web
        return web
    }

    // MARK: Navigation

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void) {
        if action.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        if ["blob", "data", "about"].contains(url.scheme ?? "") || config.isStudio(url) {
            decisionHandler(.allow)
            return
        }
        // everything outside Studio belongs in the real browser
        if ["http", "https", "mailto"].contains(url.scheme ?? "") { NSWorkspace.shared.open(url) }
        decisionHandler(.cancel)
    }

    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping @MainActor @Sendable (WKNavigationResponsePolicy) -> Void) {
        let disposition = (response.response as? HTTPURLResponse)?.value(forHTTPHeaderField: "Content-Disposition") ?? ""
        if !response.canShowMIMEType || disposition.lowercased().hasPrefix("attachment") {
            decisionHandler(.download)
        } else {
            decisionHandler(.allow)
        }
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    // Tests only: CLOUDFREE_SNAPSHOT=/path.png saves an image of the window content 4 s after loading.
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard let path = ProcessInfo.processInfo.environment["CLOUDFREE_SNAPSHOT"], !path.isEmpty else { return }
        Task { @MainActor in
            try? await Task.sleep(for: .seconds(4))
            guard let image = try? await webView.takeSnapshot(configuration: nil),
                  let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
                  let png = rep.representation(using: .png, properties: [:]) else { return }
            try? png.write(to: URL(filePath: path))
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) { loadFailed(error) }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) { loadFailed(error) }

    private func loadFailed(_ error: Error) {
        let ns = error as NSError
        if ns.domain == NSURLErrorDomain && ns.code == NSURLErrorCancelled { return }
        if ns.domain == "WebKitErrorDomain" && ns.code == 102 { return } // a download takes over
        onRetry?() // server gone? Reconnect or start it again.
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }

    // MARK: Downloads

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping @MainActor @Sendable (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        panel.canCreateDirectories = true
        guard let window else { return completionHandler(nil) }
        panel.beginSheetModal(for: window) { result in
            guard result == .OK, let url = panel.url else { return completionHandler(nil) }
            // WKDownload does not overwrite an existing file: the old one goes to the Trash
            if FileManager.default.fileExists(atPath: url.path) {
                try? FileManager.default.trashItem(at: url, resultingItemURL: nil)
            }
            completionHandler(url)
        }
    }

    func downloadDidFinish(_ download: WKDownload) {}

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let alert = NSAlert()
        alert.messageText = Text.saveFailed
        alert.informativeText = error.localizedDescription
        if let window { alert.beginSheetModal(for: window) } else { alert.runModal() }
    }

    // MARK: UI delegate

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url {
            if config.isStudio(url) { webView.load(action.request) } else { NSWorkspace.shared.open(url) }
        }
        return nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor @Sendable ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        guard let window else { return completionHandler(nil) }
        panel.beginSheetModal(for: window) { result in
            completionHandler(result == .OK ? panel.urls : nil)
        }
    }

    // Microphone for dictation: only for Studio itself. macOS also asks the first time.
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo,
                 type: WKMediaCaptureType, decisionHandler: @escaping @MainActor @Sendable (WKPermissionDecision) -> Void) {
        let local = ["localhost", "127.0.0.1", "::1"].contains(origin.host) && origin.port == config.port
        decisionHandler(local && type == .microphone ? .grant : .deny)
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor @Sendable () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: Text.ok)
        guard let window else { alert.runModal(); return completionHandler() }
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor @Sendable (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: Text.ok)
        alert.addButton(withTitle: Text.cancel)
        guard let window else { return completionHandler(alert.runModal() == .alertFirstButtonReturn) }
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    private func jsString(_ s: String) -> String {
        let data = (try? JSONSerialization.data(withJSONObject: [s])) ?? Data("[\"\"]".utf8)
        return String(decoding: data, as: UTF8.self).dropFirst().dropLast().description
    }
}

/// White area with the logo and a line of text: "starting …" or "quitting …". Failures go to `RecoveryView`.
@MainActor
final class PlaceholderView: NSView {
    enum State { case starting, stopping }

    private let icon = NSImageView()
    private let title = NSTextField(labelWithString: "")
    private let detail = NSTextField(wrappingLabelWithString: "")
    private let spinner = NSProgressIndicator()
    private var state: State = .starting

    override init(frame: NSRect) {
        super.init(frame: frame)
        wantsLayer = true
        layer?.backgroundColor = NSColor.white.cgColor

        icon.image = NSApp.applicationIconImage
        icon.imageScaling = .scaleProportionallyUpOrDown
        title.font = .systemFont(ofSize: 15, weight: .semibold)
        title.textColor = NSColor(red: 0x1c / 255, green: 0x1c / 255, blue: 0x1e / 255, alpha: 1)
        title.alignment = .center
        detail.font = .systemFont(ofSize: 12)
        detail.textColor = NSColor(red: 0x5c / 255, green: 0x5a / 255, blue: 0x55 / 255, alpha: 1)
        detail.alignment = .center
        detail.maximumNumberOfLines = 16
        detail.isSelectable = true
        spinner.style = .spinning
        spinner.controlSize = .small

        let stack = NSStackView(views: [icon, title, spinner, detail])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 12
        stack.setCustomSpacing(18, after: icon)
        stack.translatesAutoresizingMaskIntoConstraints = false
        addSubview(stack)
        NSLayoutConstraint.activate([
            icon.widthAnchor.constraint(equalToConstant: 96),
            icon.heightAnchor.constraint(equalToConstant: 96),
            detail.widthAnchor.constraint(lessThanOrEqualToConstant: 520),
            stack.centerXAnchor.constraint(equalTo: centerXAnchor),
            stack.centerYAnchor.constraint(equalTo: centerYAnchor, constant: -20),
            stack.leadingAnchor.constraint(greaterThanOrEqualTo: leadingAnchor, constant: 40),
        ])
        show(.starting)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not supported") }

    func show(_ state: State) {
        self.state = state
        switch state {
        case .starting:
            title.stringValue = Text.starting
            detail.stringValue = Text.startingDetail
        case .stopping:
            title.stringValue = Text.stopping
            detail.stringValue = Text.stoppingDetail
        }
        spinner.isHidden = false
        spinner.startAnimation(nil)
        setAccessibilityLabel(title.stringValue)
    }

    /// Shows the current state again in the current language.
    func applyLanguage() { show(state) }

    var text: String { title.stringValue + "\n" + detail.stringValue }
}

/// Tells the app which language the Studio page shows, so menus and alerts can match it.
///
/// The page fires the window event `studio:lang` (detail: "en" | "de") on every language change (settings page,
/// another tab, or the server setting adopted on first load). On load it also reports its language, but only if the
/// person chose one in this web view (localStorage `studio.lang`); otherwise the Studio setting from /api/status decides.
@MainActor
final class LanguageBridge: NSObject, WKScriptMessageHandler {
    var onLanguage: ((AppLanguage) -> Void)?

    func install(into controller: WKUserContentController) {
        controller.add(self, contentWorld: .page, name: "cloudfreeLang")
        controller.addUserScript(WKUserScript(source: Self.script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let lang = AppLanguage.parse(message.body as? String) else { return }
        onLanguage?(lang)
    }

    private static let script = #"""
    (() => {
      const post = (lang) => {
        if (lang !== 'en' && lang !== 'de') return;
        try { window.webkit.messageHandlers.cloudfreeLang.postMessage(lang); } catch (_) {}
      };
      window.addEventListener('studio:lang', (e) => post(e.detail));
      document.addEventListener('DOMContentLoaded', () => {
        let stored = null;
        try { stored = window.localStorage.getItem('studio.lang'); } catch (_) {}
        if (stored) post(document.documentElement.lang);
      });
    })();
    """#
}
