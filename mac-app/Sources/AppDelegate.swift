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
        if AppConfig.unified { ModeDialog.handle(CommandLine.arguments) }
        if AppConfig.unified && ProcessInfo.processInfo.environment["STUDIO_UNIFIED"] != "1" {
            // Started from the Finder there is no LANG; the supervisor needs it for its last-resort message.
            setenv("LANG", L10n.current == .de ? "de_DE.UTF-8" : "en_US.UTF-8", 0)
            let base = Bundle.main.resourceURL!.appending(path: "Studio")
            let python: String = base.appending(path: "runtime/bin/python3.13").path
            let words: [String] = [python, "-IB", base.appending(path: "studio_modes.py").path]
            // A loop: in one expression with `map`, Xcode 16 takes the words for C strings
            var argv: [UnsafeMutablePointer<CChar>?] = []
            for word in words { argv.append(strdup(word)) }
            argv.append(nil)
            execv(python, &argv)
            exit(1)
        }
        // macOS adds dictation to the Edit menu by itself; it can send speech to Apple.
        if AppConfig.restricted { UserDefaults.standard.register(defaults: ["NSDisabledDictationMenuItem": true]) }
        let app = NSApplication.shared
        if AppConfig.enterprise && ProcessInfo.processInfo.environment["STUDIO_ENTERPRISE"] != "1" {
            let alert = NSAlert()
            alert.messageText = Text.managedLaunch
            alert.runModal()
            exit(1)
        }
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        app.run()
    }

    private let config = AppConfig.load()
    private lazy var server = ServerController(config: config)
    private lazy var notifications = NotificationBridge()
    private var windowController: WebWindowController?
    private var givenFiles: [URL] = []
    private var statusItem: StatusItemController?
    private var nextMode: String?
    private var lastActivity = Date()
    private var quitting = false
    /// The server is being stopped. Before that, while the question about running work is open, a lock still counts.
    private var stopping = false
    private var policyFile: Data?
    private var supervisor: pid_t = 0
    private var orphaned = false

    /// The workspace is locked or the policy changed: nothing may keep the window open.
    private var forced: Bool { ["lock", "policy"].contains(nextMode) }

    /// Ends the window with a request for the supervisor (`scripts/studio_modes.py`), which goes on in the new mode.
    /// Works without a running server too: a mode that does not start must not trap the person in it.
    func selectMode(_ mode: String) {
        guard AppConfig.unified, !quitting, nextMode == nil, mode != AppConfig.mode,
              ["standard", "offline", "enterprise", "backup", "restore", "lock"].contains(mode) else { return }
        if mode == "lock" { return force("lock") }
        let prompt = NSAlert()
        prompt.messageText = Text.switchTitle
        prompt.informativeText = Text.switchDetail(mode, from: AppConfig.mode)
        prompt.addButton(withTitle: Text.restart)
        prompt.addButton(withTitle: Text.cancel)
        guard prompt.runModal() == .alertFirstButtonReturn, nextMode == nil else { return }
        nextMode = mode
        endSoon()
    }

    /// Hides everything at once and ends the window, also while a question or a file dialog is open.
    private func force(_ mode: String) {
        guard !forced, !stopping else { return }
        nextMode = mode
        for window in NSApp.windows { window.orderOut(nil) }
        if NSApp.modalWindow != nil { NSApp.abortModal() }
        if !quitting { endSoon() } // otherwise the quit that is waiting for an answer goes on by itself
    }

    private func endSoon() {
        NSApp.perform(#selector(NSApplication.terminate(_:)), with: nil, afterDelay: 0, inModes: [.default, .modalPanel])
    }

    /// Timers keep running while a dialog is open.
    private func every(_ seconds: Double, _ action: Selector) {
        RunLoop.main.add(Timer(timeInterval: seconds, target: self, selector: action, userInfo: nil, repeats: true), forMode: .common)
    }

    /// Menu "Security Mode": the mode or action is in `representedObject`.
    @objc func chooseMode(_ sender: NSMenuItem) {
        if let mode = sender.representedObject as? String { selectMode(mode) }
    }

    /// The policy file is read again every few seconds: a change applies at once, not at the next start.
    private func watchPolicy() {
        guard AppConfig.unified else { return }
        supervisor = getppid()
        every(2, #selector(checkSupervisor))
        policyFile = try? Data(contentsOf: AppConfig.policyURL)
        every(10, #selector(checkPolicy))
    }

    /// Without the supervisor nobody would switch modes or eject the encrypted volume: end as if locked.
    @objc private func checkSupervisor() {
        guard getppid() != supervisor, !orphaned else { return }
        orphaned = true
        force("lock")
    }

    /// The supervisor is gone, so the app ejects the volume itself: a moment after its own end, then by force.
    private func ejectOrphan() {
        guard orphaned, AppConfig.enterprise else { return }
        let p = Process()
        p.executableURL = URL(filePath: "/bin/sh")
        p.arguments = ["-c", "sleep 2; /usr/bin/hdiutil detach \"$1\" || { sleep 5; /usr/bin/hdiutil detach -force \"$1\"; }",
                       "sh", config.studioHome.path]
        p.currentDirectoryURL = URL(filePath: "/")
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        try? p.run()
    }

    @objc private func checkPolicy() {
        let now = try? Data(contentsOf: AppConfig.policyURL)
        guard now != policyFile, !quitting, nextMode == nil, NSApp.modalWindow == nil else { return }
        policyFile = now
        if !AppConfig.enterprise {
            // Only a policy that forces Enterprise changes anything for the other modes.
            let data = now.flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
            guard data?["force_enterprise"] as? Bool == true else { return }
            let alert = NSAlert()
            alert.messageText = Text.policyChangedTitle
            alert.informativeText = Text.policyChangedDetail
            alert.addButton(withTitle: Text.restart)
            alert.runModal()
        }
        force("policy")
    }

    @objc private func autoLock() {
        guard AppConfig.enterprise else { return }
        force("lock")
    }

    @objc private func checkIdle() {
        guard !stopping, !forced else { return lockWarning.close() }
        let limit = Double((AppConfig.policy["idle_minutes"] as? Int ?? 5) * 60)
        let left = limit - Date().timeIntervalSince(lastActivity)
        if left <= 0 {
            lockWarning.close()
            autoLock()
        } else if left <= min(60, limit / 2) {
            lockWarning.show(seconds: Int(left.rounded(.up)), config: config) { [weak self] in
                await self?.windowController?.hasUnsavedWork() == true
            }
        } else {
            lockWarning.close()
        }
    }

    private lazy var lockWarning = LockWarning { [weak self] in
        self?.lastActivity = Date()
        self?.checkIdle()
    }

    private func protectSession() {
        guard AppConfig.unified && AppConfig.enterprise else { return }
        let center = NSWorkspace.shared.notificationCenter
        for name in [NSWorkspace.willSleepNotification, NSWorkspace.sessionDidResignActiveNotification] {
            center.addObserver(self, selector: #selector(autoLock), name: name, object: nil)
        }
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(autoLock),
            name: Notification.Name("com.apple.screenIsLocked"), object: nil)
        NSEvent.addLocalMonitorForEvents(matching: [.keyDown,.leftMouseDown,.rightMouseDown,.scrollWheel,.mouseMoved]) { [weak self] event in
            self?.lastActivity = Date()
            self?.lockWarning.close()
            // Nothing leaves through the clipboard or a printer. Pasting text in stays possible.
            if event.type == .keyDown, event.modifierFlags.contains(.command),
               let key = event.charactersIgnoringModifiers?.lowercased(), ["c", "x", "p"].contains(key) {
                if !event.isARepeat { self?.windowController?.showBlocked(key == "p" ? "print" : "copy", in: event.window) }
                return nil
            }
            return event
        }
        every(1, #selector(checkIdle))
    }
    private var starting = false
    /// A reload was asked for while a start was already running (restart after an update that
    /// raced with a failed page load): the running start reloads the page when it succeeds.
    private var pendingReload = false
    /// Once the page in the window reported its language, it wins over the server setting:
    /// the app's texts should match what the window shows.
    private var pageReportedLanguage = false
    private var termSignal: DispatchSourceSignal?

    func applicationDidFinishLaunching(_ notification: Notification) {
        protectSession()
        watchPolicy()
        NSApp.mainMenu = MainMenu.build(target: self)
        let wc = WebWindowController(config: config, notifications: notifications)
        wc.onRetry = { [weak self] in self?.startServer() }
        wc.onRecoveryChanged = { [weak self] in self?.dumpTexts() }
        server.onRestartRequested = { [weak self] in
            self?.windowController?.forgetPage()
            self?.startServer(reloadPage: true)
        }
        server.onEnded = { [weak self] code in
            self?.windowController?.forgetPage()
            self?.serverEnded(code: code)
        }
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
        passFilesOn()
        startServer()
    }

    private var crashes: [Date] = []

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

    /// A crash: start the server again and keep the open page with its unsent text. After the second crash
    /// within five minutes, and always in the protected modes (there the server also ends itself for safety),
    /// the person decides on the recovery screen.
    private func serverEnded(code: Int32) {
        guard !quitting, !starting else { return }
        let now = Date()
        crashes = crashes.filter { now.timeIntervalSince($0) < 300 } + [now]
        if crashes.count == 1 && !AppConfig.restricted { return startServer() }
        windowController?.showError(.ended(code: code), logTail: server.logTail(40))
        dumpTexts()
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
        guard let path = AppConfig.testSwitch("CLOUDFREE_MENU_DUMP") else { return }
        var lines = ["language: \(L10n.current.rawValue)"]
        func walk(_ menu: NSMenu, _ depth: Int) {
            for item in menu.items {
                // Commas, not &&: its right side is a closure, which Swift on macOS 26 refuses here
                guard !item.isSeparatorItem, !item.isHidden, !item.isAlternate else { continue }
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
        lines.append(Text.stillWorking)
        lines.append("\(Text.quit) / \(Text.cancel)")
        try? (lines.joined(separator: "\n") + "\n").write(toFile: path, atomically: true, encoding: .utf8)
    }

    // MARK: App lifecycle

    // Dock click with the window closed: show the window again.
    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { showMainWindow() }
        return true
    }

    /// "Open With" in the Finder, or a file dropped on the Dock icon. If that starts the app, the files come before the window.
    func application(_ application: NSApplication, open urls: [URL]) {
        givenFiles += urls.filter { $0.isFileURL }
        if windowController != nil { passFilesOn() }
    }

    private func passFilesOn() {
        guard !givenFiles.isEmpty, !quitting else { return }
        let files = givenFiles
        givenFiles = []
        showMainWindow()
        if AppConfig.enterprise {
            windowController?.showBlocked("drop", in: nil)
        } else {
            windowController?.openFiles(files)
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationSupportsSecureRestorableState(_ app: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if quitting { return .terminateCancel } // the first request is still at work and ends the app
        quitting = true
        Task { @MainActor in
            // Unsaved text and layouts reach the server before it stops, also when the workspace locks itself.
            await windowController?.flush()
            let owns = server.ownsServer // a server that somebody else started goes on
            var reasons: [String] = []
            if owns { reasons = await StudioStatus.fetch(config: config)?.losses ?? [] }
            if await windowController?.hasUnsavedWork() == true { reasons.append(Text.unsavedWork) }
            // The workspace can lock itself while the question is open; then it is no longer a question.
            if !forced, !reasons.isEmpty,
               !WebWindowController.confirm(Text.quitAnywayTitle, reasons.joined(separator: "\n\n"), Text.quit), !forced {
                nextMode = nil
                quitting = false
                NSApp.reply(toApplicationShouldTerminate: false)
                return
            }
            stopping = true
            lockWarning.close()
            if owns {
                windowController?.showStopping()
                await server.stop()
            }
            announceMode()
            NSApp.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }

    private func announceMode() {
        if orphaned { return ejectOrphan() } // nobody reads the pipe any more
        guard let nextMode else { return }
        FileHandle.standardOutput.write(Data(("switch:" + nextMode + "\n").utf8))
        self.nextMode = nil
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
    @objc func openInBrowser() { if !AppConfig.restricted { NSWorkspace.shared.open(config.studioURL) } }

    @objc func openLog() {
        if AppConfig.restricted { Self.tellLogFolder(config.logDirectory) } else { NSWorkspace.shared.open(config.logDirectory) }
    }

    /// The lock of Offline lets nothing open the Finder, so the window says where the logs are.
    static func tellLogFolder(_ folder: URL) {
        let alert = NSAlert()
        alert.messageText = Text.logFolderTitle
        alert.informativeText = Text.logFolderText(folder.path)
        alert.runModal()
    }
}
