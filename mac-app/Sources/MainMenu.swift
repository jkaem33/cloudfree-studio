import AppKit

/// The app's menu bar. The Edit menu is required: without it ⌘C/⌘V/⌘A do not work in the web view.
/// Deliberately without "Settings…" (⌘,), ⌘1/⌘2 and ⌘K: those shortcuts belong to Studio itself.
/// Built again whenever the language changes (`AppDelegate.applyLanguage`); the shortcuts stay the same.
@MainActor
enum MainMenu {
    static func build(target: AppDelegate) -> NSMenu {
        let main = NSMenu()

        let app = submenu(in: main, title: "Cloudfree")
        add(app, Text.aboutApp, #selector(AppDelegate.showAbout), "", target)
        app.addItem(.separator())
        let services = NSMenuItem(title: Text.services, action: nil, keyEquivalent: "")
        services.submenu = NSMenu(title: Text.services)
        NSApp.servicesMenu = services.submenu
        app.addItem(services)
        app.addItem(.separator())
        app.addItem(withTitle: Text.hideApp, action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let others = app.addItem(withTitle: Text.hideOthers, action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        others.keyEquivalentModifierMask = [.command, .option]
        app.addItem(withTitle: Text.showAll, action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        app.addItem(.separator())
        app.addItem(withTitle: Text.quitApp, action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")

        let edit = submenu(in: main, title: Text.editMenu)
        edit.addItem(withTitle: Text.undo, action: Selector(("undo:")), keyEquivalent: "z")
        let redo = edit.addItem(withTitle: Text.redo, action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        edit.addItem(.separator())
        edit.addItem(withTitle: Text.cut, action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: Text.copy, action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: Text.paste, action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: Text.selectAll, action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")

        let view = submenu(in: main, title: Text.viewMenu)
        add(view, Text.reload, #selector(AppDelegate.reloadStudio), "r", target)
        view.addItem(.separator())
        add(view, Text.zoomIn, #selector(AppDelegate.zoomIn), "+", target)
        add(view, Text.zoomOut, #selector(AppDelegate.zoomOut), "-", target)
        add(view, Text.actualSize, #selector(AppDelegate.zoomReset), "0", target)
        view.addItem(.separator())
        add(view, Text.openInBrowser, #selector(AppDelegate.openInBrowser), "", target)
        add(view, Text.showLogs, #selector(AppDelegate.openLog), "", target)
        view.addItem(.separator())
        let full = view.addItem(withTitle: Text.fullScreen, action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        full.keyEquivalentModifierMask = [.command, .control]

        let window = submenu(in: main, title: Text.windowMenu)
        window.addItem(withTitle: Text.close, action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        window.addItem(withTitle: Text.minimize, action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        window.addItem(withTitle: Text.zoomWindow, action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        window.addItem(.separator())
        add(window, "Cloudfree Studio", #selector(AppDelegate.showMainWindow), "", target)
        NSApp.windowsMenu = window

        return main
    }

    private static func submenu(in main: NSMenu, title: String) -> NSMenu {
        let item = NSMenuItem(title: title, action: nil, keyEquivalent: "")
        let menu = NSMenu(title: title)
        item.submenu = menu
        main.addItem(item)
        return menu
    }

    private static func add(_ menu: NSMenu, _ title: String, _ action: Selector, _ key: String, _ target: AnyObject) {
        let item = NSMenuItem(title: title, action: action, keyEquivalent: key)
        item.target = target
        menu.addItem(item)
    }
}
