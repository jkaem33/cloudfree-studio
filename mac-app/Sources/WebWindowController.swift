import AppKit
import WebKit

/// Das Hauptfenster: erst „startet …“, dann Studio in einer WKWebView, bei Fehlern eine klare Meldung.
///
/// Was ein Browser von selbst kann, muss die WebView ausdrücklich bekommen: Datei-Auswahl (Anhänge, Fotos),
/// Downloads (Bilder, Export), Mikrofon (Diktat), Bestätigungsdialoge und Links nach außen (öffnen im Browser).
@MainActor
final class WebWindowController: NSWindowController, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    var onRetry: (() -> Void)?
    var onOpenLog: (() -> Void)?

    private let config: AppConfig
    private let notifications: NotificationBridge
    private var webView: WKWebView?
    private let placeholder = PlaceholderView()
    private static let zoomKey = "CloudfreePageZoom"

    init(config: AppConfig, notifications: NotificationBridge) {
        self.config = config
        self.notifications = notifications
        let window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1320, height: 860),
            // ohne .fullSizeContentView: der Inhalt beginnt unter den Fensterknöpfen, nichts liegt darunter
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
        placeholder.onRetry = { [weak self] in self?.onRetry?() }
        placeholder.onOpenLog = { [weak self] in self?.onOpenLog?() }
        window.contentView = placeholder
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) nicht unterstützt") }

    // ⌘W versteckt das Fenster nur; Studio läuft weiter, ein Klick aufs Dock-Symbol holt es zurück.
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        sender.orderOut(nil)
        return false
    }

    // MARK: Zustände

    func showStarting() {
        placeholder.show(.starting)
        window?.contentView = placeholder
    }

    func showStopping() {
        placeholder.show(.stopping)
        window?.contentView = placeholder
    }

    func showError(_ message: String) {
        placeholder.show(.failed(message))
        window?.contentView = placeholder
    }

    func showStudio() {
        let web = webView ?? makeWebView()
        webView = web
        window?.contentView = web
        if web.url == nil || !config.isStudio(web.url!) {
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
        conf.websiteDataStore = .default() // localStorage (Einstellungen, Entwürfe) bleibt erhalten
        conf.applicationNameForUserAgent = "CloudfreeApp/1.0"
        conf.preferences.isElementFullscreenEnabled = true
        notifications.install(into: conf.userContentController)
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
        // alles außerhalb von Studio gehört in den richtigen Browser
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

    // Nur für Tests: CLOUDFREE_SNAPSHOT=/pfad.png speichert 4 s nach dem Laden ein Bild des Fensterinhalts.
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
        if ns.domain == "WebKitErrorDomain" && ns.code == 102 { return } // Download übernimmt
        onRetry?() // Server weg? Neu verbinden bzw. starten.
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
            // WKDownload schreibt nicht über eine bestehende Datei: die alte darf in den Papierkorb
            if FileManager.default.fileExists(atPath: url.path) {
                try? FileManager.default.trashItem(at: url, resultingItemURL: nil)
            }
            completionHandler(url)
        }
    }

    func downloadDidFinish(_ download: WKDownload) {}

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        let alert = NSAlert()
        alert.messageText = "Speichern hat nicht geklappt"
        alert.informativeText = error.localizedDescription
        if let window { alert.beginSheetModal(for: window) } else { alert.runModal() }
    }

    // MARK: UI-Delegate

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

    // Mikrofon fürs Diktat: nur für Studio selbst. macOS fragt beim ersten Mal zusätzlich nach.
    func webView(_ webView: WKWebView, requestMediaCapturePermissionFor origin: WKSecurityOrigin, initiatedByFrame frame: WKFrameInfo,
                 type: WKMediaCaptureType, decisionHandler: @escaping @MainActor @Sendable (WKPermissionDecision) -> Void) {
        let local = ["localhost", "127.0.0.1", "::1"].contains(origin.host) && origin.port == config.port
        decisionHandler(local && type == .microphone ? .grant : .deny)
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor @Sendable () -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        guard let window else { alert.runModal(); return completionHandler() }
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor @Sendable (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: "OK")
        alert.addButton(withTitle: "Abbrechen")
        guard let window else { return completionHandler(alert.runModal() == .alertFirstButtonReturn) }
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    private func jsString(_ s: String) -> String {
        let data = (try? JSONSerialization.data(withJSONObject: [s])) ?? Data("[\"\"]".utf8)
        return String(decoding: data, as: UTF8.self).dropFirst().dropLast().description
    }
}

/// Weiße Fläche mit Logo und einer Zeile Text: „startet …“, „wird beendet …“ oder ein Fehler mit zwei Knöpfen.
@MainActor
final class PlaceholderView: NSView {
    enum State { case starting, stopping, failed(String) }

    var onRetry: (() -> Void)?
    var onOpenLog: (() -> Void)?

    private let icon = NSImageView()
    private let title = NSTextField(labelWithString: "")
    private let detail = NSTextField(wrappingLabelWithString: "")
    private let spinner = NSProgressIndicator()
    private let retry = NSButton(title: "Erneut versuchen", target: nil, action: nil)
    private let logButton = NSButton(title: "Protokoll öffnen", target: nil, action: nil)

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
        retry.bezelStyle = .push
        retry.keyEquivalent = "\r"
        retry.target = self
        retry.action = #selector(retryTapped)
        logButton.bezelStyle = .push
        logButton.target = self
        logButton.action = #selector(logTapped)

        let buttons = NSStackView(views: [logButton, retry])
        buttons.spacing = 8
        let stack = NSStackView(views: [icon, title, spinner, detail, buttons])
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

    required init?(coder: NSCoder) { fatalError("init(coder:) nicht unterstützt") }

    func show(_ state: State) {
        switch state {
        case .starting:
            title.stringValue = "Cloudfree Studio startet …"
            detail.stringValue = "Beim ersten Start nach einem Update kann das bis zu einer Minute dauern."
            spinner.isHidden = false
            spinner.startAnimation(nil)
            retry.isHidden = true
            logButton.isHidden = true
        case .stopping:
            title.stringValue = "Cloudfree Studio wird beendet …"
            detail.stringValue = "Der Server fährt herunter und gibt den Arbeitsspeicher frei."
            spinner.isHidden = false
            spinner.startAnimation(nil)
            retry.isHidden = true
            logButton.isHidden = true
        case .failed(let message):
            title.stringValue = "Cloudfree Studio ist nicht erreichbar"
            detail.stringValue = message
            spinner.stopAnimation(nil)
            spinner.isHidden = true
            retry.isHidden = false
            logButton.isHidden = false
        }
        setAccessibilityLabel(title.stringValue)
    }

    @objc private func retryTapped() { onRetry?() }
    @objc private func logTapped() { onOpenLog?() }
}
