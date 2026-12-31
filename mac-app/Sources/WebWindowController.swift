import AppKit
import Network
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
    private let themeBridge = ThemeBridge()
    private let printBridge = PrintBridge()
    private let dockProgress = DockProgress()
    private let blockedHint = BlockedHint()
    private var webView: WKWebView?
    /// The web view that has the content rules of the protected modes.
    private weak var fenced: WKWebView?
    /// Kept for as long as the app runs: a new web view (`forgetPage`) finds its unsent texts here. Standard and Offline
    /// each keep their own localStorage (settings, drafts, language). Enterprise leaves nothing outside the encrypted
    /// volume; the server keeps its saved content there.
    /// A start test (`scripts/app_smoke.py`) keeps nothing either: its home folder does not count for WebKit.
    private lazy var store: WKWebsiteDataStore = AppConfig.enterprise || AppConfig.trial ? .nonPersistent()
        : AppConfig.offline ? WKWebsiteDataStore(forIdentifier: Self.offlineStore) : .default()
    /// Protected modes: the key the open page shows to the server.
    private var cookie: HTTPCookie?
    private var tools: [ObjectIdentifier: NSWindow] = [:]
    private var titles: [ObjectIdentifier: NSKeyValueObservation] = [:]

    private func closeTools() {
        for child in Array(tools.values) { child.close() }
    }

    func windowWillClose(_ notification: Notification) {
        guard let child = notification.object as? NSWindow, child !== window else { return }
        if let page = child.contentView as? WKWebView {
            tools.removeValue(forKey: ObjectIdentifier(page))
            titles.removeValue(forKey: ObjectIdentifier(page))
            page.evaluateJavaScript("window.dispatchEvent(new Event('studio:dock'))")
        }
    }

    func webViewDidClose(_ webView: WKWebView) {
        tools[ObjectIdentifier(webView)]?.close()
    }
    private let placeholder = PlaceholderView()
    private let recovery: RecoveryView
    private static let zoomKey = "CloudfreePageZoom"
    private static let offlineStore = UUID(uuidString: "6C1D4B1E-3F0B-4B0E-9C55-0FF11E000001")!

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
        window.backgroundColor = .paper
        window.minSize = NSSize(width: 900, height: 600)
        window.isReleasedWhenClosed = false
        // macOS would keep a picture of the window in the Library folder. The size and position are stored by name below.
        window.isRestorable = false
        window.tabbingMode = .disallowed
        window.center()
        if !AppConfig.trial { window.setFrameAutosaveName("CloudfreeHauptfenster") }
        super.init(window: window)
        window.delegate = self
        recovery.onRetry = { [weak self] in self?.onRetry?() }
        recovery.onChanged = { [weak self] in self?.onRecoveryChanged?() }
        languageBridge.onLanguage = { [weak self] lang in self?.onPageLanguage?(lang) }
        themeBridge.onTheme = { [weak self] in self?.followTheme() }
        window.contentView = placeholder
        followTheme()
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) is not supported") }

    // ⌘W only hides the window; Studio keeps running, a click on the Dock icon brings it back.
    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if sender !== window { return true }
        closeTools()
        sender.orderOut(nil)
        return false
    }

    /// Title bar, start screen, recovery screen and tool windows are light or dark like Studio's page.
    private func followTheme() {
        for each in [window].compactMap({ $0 }) + Array(tools.values) { each.appearance = ThemeBridge.appearance }
        paint(webView)
    }

    /// WebKit takes the color as it is now, so it is set again with every change.
    private func paint(_ web: WKWebView?) {
        window?.effectiveAppearance.performAsCurrentDrawingAppearance { web?.underPageBackgroundColor = .paper }
    }

    // MARK: States

    func showStarting() {
        dockProgress.show(nil)
        placeholder.show(.starting)
        window?.contentView = placeholder
    }

    /// Asks every open page to store what is not saved yet (`window.studioFlush`, set by the interface).
    func flush() async {
        _ = await askPages("if (window.studioFlush) await window.studioFlush()")
    }

    /// Does a page hold work that exists only there (layers of a picture, a timeline, a finished recording)?
    func hasUnsavedWork() async -> Bool {
        await askPages("return !!window.studioUnsaved && window.studioUnsaved()")
    }

    /// Runs a script in every open page; true if one of them answers true.
    /// Waits at most two seconds: a page that hangs must not keep the workspace unlocked.
    private func askPages(_ script: String) async -> Bool {
        let pages = [webView].compactMap { $0 } + tools.values.compactMap { $0.contentView as? WKWebView }
        guard !pages.isEmpty else { return false }
        return await withCheckedContinuation { (done: CheckedContinuation<Bool, Never>) in
            var open = true
            // With the type in front: Xcode 16 does not read `{ @MainActor (answer: Bool) in`
            let finish: @MainActor (Bool) -> Void = { answer in
                if open { open = false; done.resume(returning: answer) }
            }
            Task { @MainActor in
                var answer = false
                for page in pages {
                    let value = try? await page.callAsyncJavaScript(script, contentWorld: .page)
                    if value as? Bool == true { answer = true }
                }
                finish(answer)
            }
            Task { @MainActor in
                try? await Task.sleep(for: .seconds(2))
                finish(false)
            }
        }
    }

    func showStopping() {
        closeTools()
        dockProgress.show(nil)
        placeholder.show(.stopping)
        window?.contentView = placeholder
    }

    /// The recovery screen: what failed, the last 40 log lines and the ways out.
    func showError(_ failure: StartFailure, logTail: String) {
        dockProgress.show(nil)
        closeTools()
        recovery.show(failure, logTail: logTail)
        closeTools()
        window?.contentView = recovery
        window?.makeFirstResponder(recovery.retryButton)
        // Tests only: CLOUDFREE_TEST_DIAGNOSE=1 runs the diagnostics at once (the dump then has them).
        if AppConfig.testSwitch("CLOUDFREE_TEST_DIAGNOSE") == "1" { recovery.runDiagnostics() }
        // Tests only: CLOUDFREE_SNAPSHOT=/path.png saves an image of the recovery screen after 4 s.
        if let path = AppConfig.testSwitch("CLOUDFREE_SNAPSHOT") {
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
        if let cookie, cookie.value != AppConfig.secret { forgetPage() } // it belongs to an earlier server
        let web = webView ?? makeWebView()
        webView = web
        window?.contentView = web
        if reload || web.url.map(config.isPage) != true {
            Task { @MainActor in
                do {
                    if AppConfig.restricted { try await fence(web) }
                    guard web === webView else { return } // the server ended in the meantime
                    open(web)
                } catch {
                    showError(.launchFailed(reason: error.localizedDescription), logTail: "")
                }
            }
        }
    }

    /// Protected modes: the server has ended, and another program may take its port. The open page would go on asking
    /// there, with its cookie and its texts, so it goes away. The next server gets a new page and a new key.
    func forgetPage() {
        guard AppConfig.restricted, let web = webView else { return }
        closeTools()
        web.stopLoading()
        web.navigationDelegate = nil
        web.uiDelegate = nil
        if window?.contentView === web { window?.contentView = placeholder }
        webView = nil
        if let cookie { store.httpCookieStore.delete(cookie) }
        cookie = nil
    }

    /// Protected modes: every page, frame and tool window may load only from Studio itself. A rule set that
    /// WebKit does not accept stops the start instead of leaving the page without it.
    private func fence(_ web: WKWebView) async throws {
        guard fenced !== web else { return }
        let own = NSRegularExpression.escapedPattern(for: "http://127.0.0.1:\(config.port)/").replacingOccurrences(of: "\\", with: "\\\\")
        let allowed = ["^" + own, "^blob:", "^data:", "^about:"]
            .map { #"{"trigger":{"url-filter":"\#($0)"},"action":{"type":"ignore-previous-rules"}}"# }
        let rules = "[" + ([#"{"trigger":{"url-filter":".*"},"action":{"type":"block"}}"#] + allowed).joined(separator: ",") + "]"
        // WebKit keeps the finished list as a file. A start test puts it into the folder that goes with the app.
        let folder = URL(filePath: ProcessInfo.processInfo.environment["TMPDIR"] ?? NSTemporaryDirectory(), directoryHint: .isDirectory)
        let lists: WKContentRuleListStore? = AppConfig.trial ? WKContentRuleListStore(url: folder) : WKContentRuleListStore.default()
        guard let list = try await lists?.compileContentRuleList(
            forIdentifier: "studio-\(config.port)", encodedContentRuleList: rules) else { throw CocoaError(.featureUnsupported) }
        web.configuration.userContentController.add(list)
        fenced = web
    }

    private func open(_ web: WKWebView) {
        let request = URLRequest(url: config.studioURL)
        guard AppConfig.restricted else {
            web.load(request)
            return
        }
        guard let cookie = HTTPCookie(properties: [
            .name: "studio_session", .value: AppConfig.secret, .domain: "127.0.0.1", .path: "/",
            HTTPCookiePropertyKey("HttpOnly"): "TRUE", HTTPCookiePropertyKey("SameSite"): "Strict"
        ]) else { return }
        self.cookie = cookie
        web.configuration.websiteDataStore.httpCookieStore.setCookie(cookie) { web.load(request) }
    }

    func reload() {
        guard let web = webView, window?.contentView === web else {
            closeTools()
            onRetry?()
            return
        }
        Task { @MainActor in
            await flush()
            // WebKit does not ask by itself (`beforeunload`) when the app reloads the page.
            if await hasUnsavedWork(), !Self.confirm(Text.reloadAnywayTitle, Text.unsavedWork, Text.reload) { return }
            guard window?.contentView === web else { return } // stopped or failed while the question was open
            closeTools()
            if web.url.map(config.isPage) == true { web.reload() } else { open(web) }
        }
    }

    static func confirm(_ title: String, _ detail: String, _ button: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = detail
        alert.addButton(withTitle: button)
        alert.addButton(withTitle: Text.cancel)
        alert.alertStyle = .warning
        return alert.runModal() == .alertFirstButtonReturn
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

    /// Enterprise stopped a shortcut (`AppDelegate.protectSession`): say so in the window it was meant for.
    func showBlocked(_ name: String, in window: NSWindow?) {
        blockedHint.show(name, over: window ?? self.window)
    }

    /// Files given to the app (`AppDelegate.application(_:open:)`): the page attaches them to a new chat and sends nothing.
    /// A page can read no file by its path, so it gets the contents. What the chat takes and up to which size, it says itself.
    func openFiles(_ urls: [URL]) {
        var files: [[String: String]] = []
        for url in urls {
            let size = (try? url.resourceValues(forKeys: [.fileSizeKey]))?.fileSize ?? 0
            if size <= 40 * 1024 * 1024, let data = try? Data(contentsOf: url) {
                files.append(["name": url.lastPathComponent, "data": data.base64EncodedString()])
            } else {
                let alert = NSAlert()
                alert.messageText = Text.openFailed
                alert.informativeText = Text.openFailedDetail(url.lastPathComponent)
                alert.runModal()
            }
        }
        guard !files.isEmpty else { return }
        Task { @MainActor in
            // The page is there once the server has answered: up to four minutes, like the start
            for _ in 0..<480 {
                if let web = webView, window?.contentView === web {
                    let ready = try? await web.callAsyncJavaScript("return !!window.studioOpenFiles", contentWorld: .page)
                    if ready as? Bool == true {
                        _ = try? await web.callAsyncJavaScript("window.studioOpenFiles(files)", arguments: ["files": files], contentWorld: .page)
                        return
                    }
                }
                try? await Task.sleep(for: .milliseconds(500))
            }
        }
    }

    func notificationClicked(id: String) {
        let js = "window.__cloudfreeNotificationClick && window.__cloudfreeNotificationClick(\(jsString(id)))"
        webView?.evaluateJavaScript(js)
    }

    private func makeWebView() -> WKWebView {
        let conf = WKWebViewConfiguration()
        conf.websiteDataStore = store
        if AppConfig.restricted {
            // macOS does not apply the app's sandbox to the network process of WebKit. A proxy that does not
            // exist, without a way round it, keeps every request and name lookup of the page on this Mac.
            var nowhere = ProxyConfiguration(socksv5Proxy: .hostPort(host: "127.0.0.1", port: 9))
            nowhere.allowFailover = false
            nowhere.excludedDomains = ["127.0.0.1"]
            conf.websiteDataStore.proxyConfigurations = [nowhere]
            // Peer connections and WebTransport do not go through the proxy or the content rules.
            let noPeers = """
            for (const name of ['RTCPeerConnection','webkitRTCPeerConnection','RTCDataChannel','WebTransport']) {
              try { delete window[name] } catch (_) {}
              if (name in window) Object.defineProperty(window, name, { value: undefined })
            }
            """
            conf.userContentController.addUserScript(
                WKUserScript(source: noPeers, injectionTime: .atDocumentStart, forMainFrameOnly: false))
            // Writing Tools can hand text to a service outside this Mac.
            // The header hides this property from apps that also run on macOS 14, so it is set by name.
            if #available(macOS 15.0, *), conf.responds(to: Selector(("setWritingToolsBehavior:"))) {
                conf.setValue(NSWritingToolsBehavior.none.rawValue, forKey: "writingToolsBehavior")
            }
        }
        conf.applicationNameForUserAgent = "CloudfreeApp/1.0"
        conf.preferences.isElementFullscreenEnabled = true
        if !AppConfig.enterprise { notifications.install(into: conf.userContentController) }
        languageBridge.install(into: conf.userContentController)
        themeBridge.install(into: conf.userContentController)
        dockProgress.install(into: conf.userContentController)
        if !AppConfig.enterprise { printBridge.install(into: conf.userContentController) }
        if AppConfig.unified {
            conf.userContentController.add(languageBridge, contentWorld: .page, name: "studioMode")
        }
        if AppConfig.enterprise {
            conf.userContentController.add(blockedHint, contentWorld: .page, name: "studioBlocked")
            let block = BlockedHint.script + """

            for (const name of ['share','clipboard']) Object.defineProperty(navigator,name,{value:undefined})
            window.print = () => {}
            """
            conf.userContentController.addUserScript(WKUserScript(source:block,injectionTime:.atDocumentStart,forMainFrameOnly:false))
        }
        let web = StudioWebView.make(conf)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsBackForwardNavigationGestures = false
        web.allowsMagnification = true
        web.allowsLinkPreview = !AppConfig.restricted // a preview loads the page behind the link
        web.isInspectable = !AppConfig.restricted
        paint(web)
        let zoom = UserDefaults.standard.double(forKey: Self.zoomKey)
        if zoom > 0 { web.pageZoom = zoom }
        notifications.webView = web
        dockProgress.page = web
        return web
    }

    // MARK: Navigation

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor @Sendable (WKNavigationActionPolicy) -> Void) {
        if AppConfig.restricted {
            guard let url = action.request.url, config.isStudio(url) || ["about", "blob", "data"].contains(url.scheme ?? "")
            else { return decisionHandler(.cancel) }
        }
        // The Backspace key must not leave the page. Steps inside the page do not come through here.
        if action.navigationType == .backForward { return decisionHandler(.cancel) }
        if action.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        guard let url = action.request.url else { return decisionHandler(.cancel) }
        if config.isStudio(url), url.path().hasPrefix("/media/"), action.targetFrame?.isMainFrame != false {
            return decisionHandler(.cancel) // a picture alone
        }
        if ["blob", "data", "about"].contains(url.scheme ?? "") || config.isStudio(url) {
            decisionHandler(.allow)
            return
        }
        openOutside(action)
        decisionHandler(.cancel)
    }

    /// Everything outside Studio belongs in the real browser, but only after a click on a link of the page itself:
    /// neither a script nor the frame with HTML from an answer may open an address.
    private func openOutside(_ action: WKNavigationAction) {
        guard !AppConfig.restricted, action.navigationType == .linkActivated, action.targetFrame?.isMainFrame != false,
              let url = action.request.url, ["http", "https", "mailto"].contains(url.scheme ?? "") else { return }
        NSWorkspace.shared.open(url)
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
        guard webView === self.webView else { return }
        enterpriseRetry = false
        guard let path = AppConfig.testSwitch("CLOUDFREE_SNAPSHOT") else { return }
        Task { @MainActor in
            try? await Task.sleep(for: .seconds(4))
            guard let image = try? await webView.takeSnapshot(configuration: nil),
                  let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
                  let png = rep.representation(using: .png, properties: [:]) else { return }
            try? png.write(to: URL(filePath: path))
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        if webView === self.webView { loadFailed(error) } else { webViewDidClose(webView) }
    }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        if webView === self.webView { loadFailed(error) } else { webViewDidClose(webView) }
    }

    private var enterpriseRetry = false

    private func loadFailed(_ error: Error) {
        let ns = error as NSError
        if ns.domain == NSURLErrorDomain && ns.code == NSURLErrorCancelled { return }
        if ns.domain == "WebKitErrorDomain" && ns.code == 102 { return } // a download takes over
        if AppConfig.restricted {
            if enterpriseRetry {
                showError(.launchFailed(reason: ns.localizedDescription), logTail: "")
                return
            }
            enterpriseRetry = true
        }
        onRetry?() // server gone? Reconnect or start it again.
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) {
        if webView === self.webView { closeTools(); webView.reload() }
        else { webViewDidClose(webView) }
    }

    // MARK: Downloads

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping @MainActor @Sendable (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = AppConfig.enterprise ? config.studioHome : FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        panel.canCreateDirectories = true
        guard let window = download.webView?.window ?? self.window else { return completionHandler(nil) }
        panel.beginSheetModal(for: window) { result in
            guard result == .OK, let url = panel.url else { return completionHandler(nil) }
            let parent = url.deletingLastPathComponent().resolvingSymlinksInPath().standardizedFileURL
            let vault = self.config.studioHome.resolvingSymlinksInPath().standardizedFileURL
            if AppConfig.enterprise && (parent.path != vault.path && !parent.path.hasPrefix(vault.path + "/")
                || (try? parent.resourceValues(forKeys: [.volumeURLKey]).volume?.path) != vault.path
                || (try? url.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) == true) {
                let alert = NSAlert()
                alert.messageText = Text.managedSave
                alert.beginSheetModal(for: window)
                return completionHandler(nil)
            }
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
        if action.request.url?.absoluteString == "about:blank",
           action.sourceFrame.isMainFrame, webView === self.webView,
           let origin = webView.url, config.isStudio(origin), tools.count < 4 {
            let child = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 600, height: 640),
                                 styleMask: [.titled, .closable, .miniaturizable, .resizable],
                                 backing: .buffered, defer: false)
            let tool = StudioWebView.make(configuration)
            tool.uiDelegate = self
            tool.navigationDelegate = self
            tool.pageZoom = webView.pageZoom
            child.contentView = tool
            child.title = "Cloudfree Studio"
            child.appearance = ThemeBridge.appearance
            child.backgroundColor = .paper
            child.tabbingMode = .disallowed
            child.minSize = NSSize(width: 350, height: 300)
            child.isReleasedWhenClosed = false
            child.isRestorable = false // as the main window
            child.delegate = self
            child.center()
            child.setFrameOrigin(NSPoint(x: child.frame.minX + CGFloat(tools.count * 24),
                                         y: child.frame.minY - CGFloat(tools.count * 24)))
            // The page names its tool, and names it again when the language changes
            titles[ObjectIdentifier(tool)] = tool.observe(\.title) { [weak child] page, _ in
                MainActor.assumeIsolated {
                    if let title = page.title, !title.isEmpty { child?.title = title }
                }
            }
            tools[ObjectIdentifier(tool)] = child
            child.makeKeyAndOrderFront(nil)
            return tool
        }
        if let url = action.request.url {
            if config.isPage(url) { webView.load(action.request) } else if !config.isStudio(url) { openOutside(action) }
        }
        return nil
    }

    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor @Sendable ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.canChooseFiles = true
        guard let window = webView.window ?? self.window else { return completionHandler(nil) }
        panel.beginSheetModal(for: window) { result in
            if result == .OK && AppConfig.enterprise {
                for url in panel.urls {
                    let path = url.resolvingSymlinksInPath()
                    let props = try? path.resourceValues(forKeys: [.volumeIsLocalKey,.volumeIsInternalKey,.isUbiquitousItemKey])
                    let inVault = path.path.hasPrefix(self.config.studioHome.path + "/")
                    let cloud = ["/Library/CloudStorage/","/Library/Mobile Documents/","/Dropbox/","/OneDrive/"].contains { path.path.contains($0) }
                    if !inVault && (cloud || props?.isUbiquitousItem == true || props?.volumeIsLocal != true
                        || props?.volumeIsInternal != true || AppConfig.policy["profile"] as? String == "high") {
                        let alert=NSAlert()
                        alert.messageText=Text.protectedFile
                        alert.beginSheetModal(for: window)
                        return completionHandler(nil)
                    }
                }
            }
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
        guard let window = webView.window ?? self.window else { alert.runModal(); return completionHandler() }
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo,
                 completionHandler: @escaping @MainActor @Sendable (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = message
        alert.addButton(withTitle: Text.ok)
        alert.addButton(withTitle: Text.cancel)
        guard let window = webView.window ?? self.window else { return completionHandler(alert.runModal() == .alertFirstButtonReturn) }
        alert.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    private func jsString(_ s: String) -> String {
        let data = (try? JSONSerialization.data(withJSONObject: [s])) ?? Data("[\"\"]".utf8)
        return String(decoding: data, as: UTF8.self).dropFirst().dropLast().description
    }
}

private extension NSColor {
    /// A color of Studio's page in the light and in the dark theme (web/src/styles/tokens.css).
    static func page(light: Int, dark: Int) -> NSColor {
        NSColor(name: nil) { appearance in
            let rgb = appearance.bestMatch(from: [.aqua, .darkAqua]) == .darkAqua ? dark : light
            return NSColor(red: CGFloat((rgb >> 16) & 0xff) / 255, green: CGFloat((rgb >> 8) & 0xff) / 255,
                           blue: CGFloat(rgb & 0xff) / 255, alpha: 1)
        }
    }

    static var paper: NSColor { page(light: 0xffffff, dark: 0x191a1c) }
}

/// Empty area with the logo and a line of text: "starting …" or "quitting …". Failures go to `RecoveryView`.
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

        icon.image = NSApp.applicationIconImage
        icon.imageScaling = .scaleProportionallyUpOrDown
        title.font = .systemFont(ofSize: 15, weight: .semibold)
        title.textColor = .page(light: 0x1c1c1e, dark: 0xffffff)
        title.alignment = .center
        detail.font = .systemFont(ofSize: 12)
        detail.textColor = .page(light: 0x5a5a5a, dark: 0xcfd0d6)
        detail.alignment = .center
        detail.maximumNumberOfLines = 16
        detail.isSelectable = !AppConfig.restricted // a selection brings Look Up and Translate (see `StudioWebView`)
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

    // The layer follows a change between light and dark
    override var wantsUpdateLayer: Bool { true }
    override func updateLayer() { layer?.backgroundColor = NSColor.paper.cgColor }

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
        if message.name == "studioMode" {
            guard message.frameInfo.isMainFrame, let url=message.frameInfo.request.url,
                  AppConfig.load().isStudio(url), let mode=message.body as? String else { return }
            (NSApp.delegate as? AppDelegate)?.selectMode(mode)
            return
        }
        guard message.frameInfo.isMainFrame, let lang = AppLanguage.parse(message.body as? String) else { return }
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

/// Tells the app whether Studio's page is light, dark or like the system, so the window around it matches.
///
/// The page keeps the choice (localStorage `studio.theme`, web/src/lib/theme.ts) and reports it when it starts, on every
/// change and when macOS changes. On load the store may still be empty, always in Enterprise: then the page fetches the
/// choice from the server first. The app remembers it: its start screen is there before the page.
@MainActor
final class ThemeBridge: NSObject, WKScriptMessageHandler {
    private static let defaultsKey = "CloudfreeTheme"
    private static var theme = UserDefaults.standard.string(forKey: defaultsKey) ?? "light"
    var onTheme: (() -> Void)?

    /// nil: like the system.
    static var appearance: NSAppearance? {
        theme == "system" ? nil : NSAppearance(named: theme == "dark" ? .darkAqua : .aqua)
    }

    func install(into controller: WKUserContentController) {
        controller.add(self, contentWorld: .page, name: "cloudfreeTheme")
        controller.addUserScript(WKUserScript(source: Self.script, injectionTime: .atDocumentStart, forMainFrameOnly: true))
    }

    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, let theme = message.body as? String,
              ["light", "dark", "system"].contains(theme) else { return }
        Self.theme = theme
        if !AppConfig.trial { UserDefaults.standard.set(theme, forKey: Self.defaultsKey) }
        onTheme?()
    }

    private static let script = #"""
    (() => {
      const post = (event) => {
        let theme = null;
        try { theme = window.localStorage.getItem('studio.theme'); } catch (_) {}
        if (theme === null && event.type === 'DOMContentLoaded') return;
        if (theme !== 'dark' && theme !== 'system') theme = 'light';
        try { window.webkit.messageHandlers.cloudfreeTheme.postMessage(theme); } catch (_) {}
      };
      window.addEventListener('studio:theme', post);
      window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', post);
      document.addEventListener('DOMContentLoaded', post);
    })();
    """#
}
