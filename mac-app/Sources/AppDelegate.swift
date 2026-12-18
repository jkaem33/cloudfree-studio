import AppKit

/// Cloudfree – the Mac shell for Cloudfree Studio.
///
/// On launch the app starts the local server (`start.sh` in the repo) or uses one that is already running,
/// and shows http://localhost:8790 in its own window. On quit (⌘Q) it stops the server again, but only if
/// it started it itself. Closing the window (⌘W) quits nothing.
///
/// The app's own texts follow the Studio language (English by default, German optional), see `L10n`.
@main
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate {
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        app.run()
    }

    private let config = AppConfig.load()
    private lazy var server = ServerController(config: config)
    private lazy var notifications = NotificationBridge()
    private var windowController: WebWindowController?
    private var statusItem: StatusItemController?
    private var quitting = false
    private var starting = false
    /// A reload was asked for while a start was already running (restart after an update that
    /// raced with a failed page load): the running start reloads the page when it succeeds.
    private var pendingReload = false
    /// Once the page in the window reported its language, it wins over the server setting:
    /// the app's texts should match what the window shows.
    private var pageReportedLanguage = false
    private var termSignal: DispatchSourceSignal?

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.mainMenu = MainMenu.build(target: self)
        let wc = WebWindowController(config: config, notifications: notifications)
        wc.onRetry = { [weak self] in self?.startServer() }
        wc.onRecoveryChanged = { [weak self] in self?.dumpTexts() }
        server.onRestartRequested = { [weak self] in self?.startServer(reloadPage: true) }
        wc.onPageLanguage = { [weak self] lang in
            self?.pageReportedLanguage = true
            self?.applyLanguage(lang)
        }
        notifications.onClick = { [weak wc] id in
            NSApp.activate()
            wc?.showWindow(nil)
            wc?.notificationClicked(id: id)
        }
        windowController = wc
        wc.showWindow(nil)
        statusItem = StatusItemController(
            config: config,
            onOpen: { [weak self] in self?.showMainWindow() },
            onStatus: { [weak self] status in self?.adoptServerLanguage(status.language) })
        installTermHandler()
        dumpTexts()
        startServer()
    }

    /// Attaches to or starts the server. A second call while one runs starts nothing (a failed page load
    /// and Try Again can both ask for it), but its `reloadPage` is kept for the running start.
    /// `reloadPage`: after a restart for an update, load the page again once the server answers.
    private func startServer(reloadPage: Bool = false) {
        guard !quitting else { return }
        if starting {
            pendingReload = pendingReload || reloadPage
            return
        }
        starting = true
        pendingReload = reloadPage
        windowController?.showStarting()
        server.ensureRunning { [weak self] result in
            guard let self else { return }
            self.starting = false
            let reload = self.pendingReload
            self.pendingReload = false
            switch result {
            case .success:
                Task { @MainActor in
                    // Menus and alerts follow the Studio setting before the page has loaded.
                    if let status = await StudioStatus.fetch(config: self.config) { self.adoptServerLanguage(status.language) }
                    self.windowController?.showStudio(reload: reload)
                }
            case .failure(let failure):
                self.windowController?.showError(failure, logTail: self.server.logTail(40))
                self.dumpTexts()
            }
        }
    }

    // MARK: Language

    private func adoptServerLanguage(_ language: AppLanguage?) {
        guard let language, !pageReportedLanguage else { return }
        applyLanguage(language)
    }

    /// Switches the app's texts live: rebuilds the main menu and redraws the menu bar item and the start screen.
    private func applyLanguage(_ language: AppLanguage) {
        guard L10n.set(language) else { return }
        NSApp.mainMenu = MainMenu.build(target: self)
        statusItem?.applyLanguage()
        windowController?.applyLanguage()
        dumpTexts()
    }

    /// Tests only: CLOUDFREE_MENU_DUMP=/path.txt writes the language, every menu title and the start screen text
    /// to that file at launch, after a start failure and after each language change.
    private func dumpTexts() {
        guard let path = ProcessInfo.processInfo.environment["CLOUDFREE_MENU_DUMP"], !path.isEmpty else { return }
        var lines = ["language: \(L10n.current.rawValue)"]
        func walk(_ menu: NSMenu, _ depth: Int) {
            for item in menu.items where !item.isSeparatorItem && !item.isHidden && !item.isAlternate {
                let key = item.keyEquivalent.isEmpty ? "" : "  [⌘\(item.keyEquivalent)]"
                lines.append(String(repeating: "  ", count: depth) + item.title + key)
                if let sub = item.submenu, sub !== NSApp.servicesMenu { walk(sub, depth + 1) }
            }
        }
        if let main = NSApp.mainMenu { lines.append("== main menu"); walk(main, 0) }
        if let menu = statusItem?.menu { lines.append("== menu bar item"); walk(menu, 0) }
        if let text = windowController?.placeholderText { lines.append("== start screen"); lines.append(text) }
        if let details = windowController?.recoveryDetails { lines.append("== details"); lines.append(details) }
        lines.append("== quit alert")
        lines.append(Text.quitAnywayTitle)
        lines.append(Text.quitAnywayDetail(Text.busyDescription(llmState: "idle", model: nil, imageRunning: true, jobsWaiting: 2) ?? ""))
        lines.append("\(Text.quit) / \(Text.cancel)")
        try? (lines.joined(separator: "\n") + "\n").write(toFile: path, atomically: true, encoding: .utf8)
    }

    // MARK: App lifecycle

    // Dock click with the window closed: show the window again.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { showMainWindow() }
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if quitting || !server.ownsServer { return .terminateNow }
        quitting = true
        Task { @MainActor in
            let busy = await StudioStatus.fetch(config: config)?.busyDescription
            if let busy, !confirmQuit(busy: busy) {
                quitting = false
                NSApp.reply(toApplicationShouldTerminate: false)
                return
            }
            windowController?.showStopping()
            await server.stop()
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    /// SIGTERM (`kill <pid>`, a script) quits like ⌘Q, so a server the app started is stopped too.
    private func installTermHandler() {
        signal(SIGTERM, SIG_IGN)
        let source = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        source.setEventHandler {
            // Not terminate() right here: this handler runs inside a main-queue callout, and the
            // terminateLater path below needs the main queue to run its Task. A run-loop timer is outside it.
            MainActor.assumeIsolated {
                NSApp.perform(#selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0)
            }
        }
        source.resume()
        termSignal = source
    }

    private func confirmQuit(busy: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = Text.quitAnywayTitle
        alert.informativeText = Text.quitAnywayDetail(busy)
        alert.addButton(withTitle: Text.quit)
        alert.addButton(withTitle: Text.cancel)
        alert.alertStyle = .warning
        return alert.runModal() == .alertFirstButtonReturn
    }

    // MARK: Menu actions

    @objc func showAbout() {
        NSApp.activate()
        NSApp.orderFrontStandardAboutPanel(options: [NSApplication.AboutPanelOptionKey(rawValue: "Copyright"): Text.copyright])
    }

    @objc func showMainWindow() {
        NSApp.activate()
        windowController?.showWindow(nil)
        windowController?.window?.makeKeyAndOrderFront(nil)
    }

    @objc func reloadStudio() { windowController?.reload() }
    @objc func zoomIn() { windowController?.zoom(by: 0.1) }
    @objc func zoomOut() { windowController?.zoom(by: -0.1) }
    @objc func zoomReset() { windowController?.zoomReset() }
    @objc func openInBrowser() { NSWorkspace.shared.open(config.studioURL) }

    @objc func openLog() {
        NSWorkspace.shared.open(config.logDirectory)
    }
}
