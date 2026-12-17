import AppKit

/// Menu bar item: when opened it shows the state ("Ready · Qwen3.6 loaded", "Rendering an image") and offers
/// Open, Unload Chat Model and Quit.
@MainActor
final class StatusItemController: NSObject, NSMenuDelegate {
    private let config: AppConfig
    private let onOpen: () -> Void
    /// Called with the Studio language setting each time the menu reads the status.
    private let onStatus: (StudioStatus) -> Void
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let statusLine = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    private let openItem = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    private let unloadItem = NSMenuItem(title: "", action: nil, keyEquivalent: "")
    private let quitItem = NSMenuItem(title: "", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
    private var lastStatus: StudioStatus?

    init(config: AppConfig, onOpen: @escaping () -> Void, onStatus: @escaping (StudioStatus) -> Void) {
        self.config = config
        self.onOpen = onOpen
        self.onStatus = onStatus
        super.init()
        if let button = item.button {
            let image = NSImage(named: "CloudfreeMenuTemplate")
            image?.isTemplate = true
            image?.size = NSSize(width: 18, height: 18)
            button.image = image
            button.setAccessibilityLabel("Cloudfree Studio")
            button.toolTip = "Cloudfree Studio"
        }
        let menu = NSMenu()
        menu.delegate = self
        statusLine.isEnabled = false
        menu.addItem(statusLine)
        menu.addItem(.separator())
        openItem.target = self
        openItem.action = #selector(openTapped)
        menu.addItem(openItem)
        unloadItem.target = self
        unloadItem.action = #selector(unloadTapped)
        menu.addItem(unloadItem)
        menu.addItem(.separator())
        menu.addItem(quitItem)
        item.menu = menu
        applyLanguage()
    }

    /// Sets every title in the current language (also called after a language change).
    func applyLanguage() {
        statusLine.title = lastStatus?.summary ?? Text.statusLoading
        openItem.title = Text.openStudio
        unloadItem.title = Text.unloadChatModel
        quitItem.title = Text.quitApp
    }

    /// For the test dump (`CLOUDFREE_MENU_DUMP`).
    var menu: NSMenu? { item.menu }

    func menuWillOpen(_ menu: NSMenu) {
        Task { @MainActor in
            let status = await StudioStatus.fetch(config: config)
            lastStatus = status
            if let status { onStatus(status) }
            statusLine.title = status?.summary ?? Text.statusUnreachable
            unloadItem.isHidden = status?.llmState != "ready"
        }
    }

    @objc private func openTapped() { onOpen() }

    @objc private func unloadTapped() {
        Task { @MainActor in
            var request = URLRequest(url: config.unloadURL, timeoutInterval: 10)
            request.httpMethod = "POST"
            _ = try? await URLSession.shared.data(for: request)
        }
    }
}
