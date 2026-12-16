import AppKit

/// Cloudfree – die Mac-Hülle für Cloudfree Studio.
///
/// Beim Öffnen startet die App den lokalen Server (`start.sh` im Repo) oder nutzt einen, der schon läuft,
/// und zeigt http://localhost:8790 in einem eigenen Fenster. Beim Beenden (⌘Q) stoppt sie den Server
/// wieder, aber nur, wenn sie ihn selbst gestartet hat. Fenster schließen (⌘W) beendet nichts.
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

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.mainMenu = MainMenu.build(target: self)
        let wc = WebWindowController(config: config, notifications: notifications)
        wc.onRetry = { [weak self] in self?.startServer() }
        wc.onOpenLog = { [weak self] in self?.openLog() }
        notifications.onClick = { [weak wc] id in
            NSApp.activate()
            wc?.showWindow(nil)
            wc?.notificationClicked(id: id)
        }
        windowController = wc
        wc.showWindow(nil)
        statusItem = StatusItemController(config: config, onOpen: { [weak self] in self?.showMainWindow() })
        startServer()
    }

    private func startServer() {
        windowController?.showStarting()
        server.ensureRunning { [weak self] result in
            guard let self else { return }
            switch result {
            case .success:
                self.windowController?.showStudio()
            case .failure(let message):
                self.windowController?.showError(message)
            }
        }
    }

    // Dock-Klick bei geschlossenem Fenster: Fenster wieder zeigen.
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

    private func confirmQuit(busy: String) -> Bool {
        let alert = NSAlert()
        alert.messageText = "Cloudfree Studio trotzdem beenden?"
        alert.informativeText = "\(busy) Beim Beenden wird der Server gestoppt und die Arbeit abgebrochen."
        alert.addButton(withTitle: "Beenden")
        alert.addButton(withTitle: "Abbrechen")
        alert.alertStyle = .warning
        return alert.runModal() == .alertFirstButtonReturn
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
