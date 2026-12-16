import AppKit

/// Symbol in der Menüleiste: zeigt beim Aufklappen den Zustand („Bereit · Qwen geladen“, „Bild wird
/// gerechnet“) und bietet Öffnen, Qwen entladen und Beenden.
@MainActor
final class StatusItemController: NSObject, NSMenuDelegate {
    private let config: AppConfig
    private let onOpen: () -> Void
    private let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
    private let statusLine = NSMenuItem(title: "Status wird geladen …", action: nil, keyEquivalent: "")
    private let unloadItem = NSMenuItem(title: "Qwen entladen", action: nil, keyEquivalent: "")

    init(config: AppConfig, onOpen: @escaping () -> Void) {
        self.config = config
        self.onOpen = onOpen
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
        let open = NSMenuItem(title: "Cloudfree Studio öffnen", action: #selector(openTapped), keyEquivalent: "")
        open.target = self
        menu.addItem(open)
        unloadItem.target = self
        unloadItem.action = #selector(unloadTapped)
        menu.addItem(unloadItem)
        menu.addItem(.separator())
        let quit = NSMenuItem(title: "Cloudfree beenden", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
        menu.addItem(quit)
        item.menu = menu
    }

    func menuWillOpen(_ menu: NSMenu) {
        Task { @MainActor in
            let status = await StudioStatus.fetch(config: config)
            statusLine.title = status?.summary ?? "Server nicht erreichbar"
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
