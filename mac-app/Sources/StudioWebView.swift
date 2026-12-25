import AppKit
import WebKit

/// The web view of the main window and of the tool windows.
///
/// macOS offers functions for a selected text or picture that hand it to services outside this Mac: Look Up,
/// Translate, Search with …, Share and Services. They run in system processes, where neither the app's sandbox nor
/// the proxy of the page applies. In Offline and Enterprise they are left out.
class StudioWebView: WKWebView {
    static func make(_ configuration: WKWebViewConfiguration) -> StudioWebView {
        AppConfig.enterprise ? SealedWebView(frame: .zero, configuration: configuration)
            : StudioWebView(frame: .zero, configuration: configuration)
    }

    override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) {
        super.willOpenMenu(menu, with: event)
        if AppConfig.restricted { LocalMenu.reduce(menu) { LocalMenu.webTags.contains($0.tag) } }
    }

    /// Without this answer, macOS offers no service for the selection, neither in a menu nor by a shortcut.
    override func validRequestor(forSendType sendType: NSPasteboard.PasteboardType?,
                                 returnType: NSPasteboard.PasteboardType?) -> Any? {
        AppConfig.restricted ? nil : super.validRequestor(forSendType: sendType, returnType: returnType)
    }

    /// Look Up by a tap with three fingers. The one by a firm click is off with `allowsLinkPreview`.
    override func quickLook(with event: NSEvent) {
        if !AppConfig.restricted { super.quickLook(with: event) }
    }
}

/// Enterprise: no context menu, no copy and no drag out of the window. A script does the same in the page and says why
/// (`BlockedHint`), but no script runs in the sealed frame that shows HTML from an answer. So macOS is told as well.
final class SealedWebView: StudioWebView {
    override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) {
        super.willOpenMenu(menu, with: event)
        menu.removeAllItems()
        menu.cancelTrackingWithoutAnimation() // an empty menu still shows its frame
    }

    /// The actions of the Edit menu, wherever they come from. WebKit has them, its headers do not name them.
    @objc func copy(_ sender: Any?) {}
    @objc func cut(_ sender: Any?) {}

    /// A drag that starts here may be dropped nowhere.
    @objc(draggingSession:sourceOperationMaskForDraggingContext:)
    func operations(_ session: NSDraggingSession, for context: NSDraggingContext) -> NSDragOperation { [] }
}

/// Context menus in Offline and Enterprise. The lists name what may stay, so an entry that a later macOS adds does
/// not appear by itself.
@MainActor
enum LocalMenu {
    /// WebKit's numbers for its entries (`WKContextMenuItemTag`); many have no identifier of their own.
    static let webTags: Set<Int> = Set([
        Array(1...8), // open, load or copy a link or a picture; copy the selection
        [12], // reload
        Array(13...18), // cut, paste, spelling suggestions, ignore and learn a word
        [33], // open link
        Array(36...39), Array(62...69), // spelling and substitutions
        Array(41...47), [49, 50], // font, speech
        Array(52...54), Array(59...61), Array(71...73), // writing direction, upper and lower case
        Array(75...82), [88, 90, 91], // sound and video
        [97], // copy the subject of a picture
    ].joined())

    /// Entries of a text view of macOS. Enterprise does not copy.
    static func isLocal(_ item: NSMenuItem) -> Bool {
        item.action == #selector(NSText.selectAll(_:)) || item.action == #selector(NSText.copy(_:)) && !AppConfig.enterprise
    }

    /// Removes every entry that `keep` does not name, then empty submenus and separators without a neighbor.
    static func reduce(_ menu: NSMenu, keep: (NSMenuItem) -> Bool) {
        menu.allowsContextMenuPlugIns = false // Services
        for item in menu.items where !item.isSeparatorItem {
            if let submenu = item.submenu { reduce(submenu, keep: keep) }
            if item.submenu.map({ $0.items.isEmpty }) ?? !keep(item) { menu.removeItem(item) }
        }
        for (index, item) in menu.items.enumerated().reversed() where item.isSeparatorItem {
            if index == 0 || index == menu.items.count - 1 || menu.items[index - 1].isSeparatorItem { menu.removeItem(item) }
        }
    }
}
