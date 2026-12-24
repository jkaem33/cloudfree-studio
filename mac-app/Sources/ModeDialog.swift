import AppKit
import LocalAuthentication

/// The dialogs of the mode supervisor (`scripts/studio_modes.py`), which has no window of its own.
///
/// `Cloudfree --studio-dialog <kind> [details]` shows one dialog, writes the answer to stdout and ends with
/// 0 (answered), 2 (cancelled) or 1 (unknown kind). A passphrase leaves this process only through that pipe.
/// `Cloudfree --studio-auth` asks for Touch ID: 0 (confirmed), 2 (not confirmed), 3 (not available on this Mac).
@MainActor
enum ModeDialog {
    static func handle(_ arguments: [String]) {
        if arguments.contains("--studio-auth") { authenticate() }
        if let index = arguments.firstIndex(of: "--studio-dialog"), arguments.count > index + 1 {
            show(arguments[index + 1], details: Array(arguments[(index + 2)...]))
        }
    }

    // MARK: Touch ID

    private static func authenticate() -> Never {
        let context = LAContext()
        guard context.canEvaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, error: nil) else { exit(3) }
        // `@Sendable`: the answer comes on another queue (see NotificationBridge.authorizationStatus)
        context.evaluatePolicy(.deviceOwnerAuthenticationWithBiometrics, localizedReason: Text.verifyIdentity) { @Sendable ok, _ in
            exit(ok ? 0 : 2)
        }
        RunLoop.main.run()
        exit(2)
    }

    // MARK: Dialogs

    private static func show(_ kind: String, details: [String]) -> Never {
        let app = NSApplication.shared
        app.setActivationPolicy(.regular)
        app.mainMenu = editMenu() // ⌘V in the passphrase field needs an Edit menu
        app.finishLaunching()
        app.activate(ignoringOtherApps: true)
        snapshotForTests()
        let detail = details.first ?? ""
        switch kind {
        case "unlock": finish(unlock(wrong: detail == "wrong"))
        case "create": finish(create())
        case "wait": finish(wait(seconds: Int(detail) ?? 60))
        case "choose": finish(chooseMode())
        case "folder": finish(chooseFolder())
        case "archive": finish(chooseArchive())
        case "volume":
            finish(volumeBusy(forceAfter: Int(detail) ?? 0))
        case "leave":
            finish(choice(Text.leaveTitle, Text.leaveDetail,
                          [(Text.tryAgain, "retry"), (Text.leaveStandard, "standard"), (Text.quit, nil)], style: .informational))
        case "damaged":
            finish(choice(Text.damagedTitle, Text.damagedDetail(details.last ?? ""),
                          [(Text.tryAgain, "retry"), (Text.restoreBackup, "restore"), (Text.quit, nil)], style: .critical))
        case "crashed":
            finish(choice(Text.crashedTitle, Text.crashedDetail(detail), [(Text.startAgain, "restart"), (Text.quit, nil)], style: .warning))
        case "notice":
            let text = Text.problem(detail, details.count > 1 ? details[1] : "")
            finish(choice(text.title, text.detail, [("OK", "ok")], style: text.isError ? .critical : .informational))
        default: exit(1)
        }
    }

    /// Tests only: CLOUDFREE_SNAPSHOT=/path.png saves an image of the open dialog after a second.
    private static func snapshotForTests() {
        guard let path = ProcessInfo.processInfo.environment["CLOUDFREE_SNAPSHOT"], !path.isEmpty else { return }
        let timer = Timer(timeInterval: 1, repeats: false) { _ in
            MainActor.assumeIsolated {
                guard let view = NSApp.modalWindow?.contentView, let image = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
                view.cacheDisplay(in: view.bounds, to: image)
                try? image.representation(using: .png, properties: [:])?.write(to: URL(filePath: path))
            }
        }
        RunLoop.main.add(timer, forMode: .common)
    }

    private static func finish(_ answer: String?) -> Never {
        guard let answer else { exit(2) }
        FileHandle.standardOutput.write(Data((answer + "\n").utf8))
        exit(0)
    }

    private static func choice(_ title: String, _ detail: String, _ buttons: [(String, String?)], style: NSAlert.Style) -> String? {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = detail
        alert.alertStyle = style
        for (label, value) in buttons {
            let button = alert.addButton(withTitle: label)
            if value == nil { button.keyEquivalent = "\u{1b}" }
        }
        let index = alert.runModal().rawValue - NSApplication.ModalResponse.alertFirstButtonReturn.rawValue
        return buttons.indices.contains(index) ? buttons[index].1 : nil
    }

    /// With a limit the volume is ejected by force when the time is up: after a lock nobody may be there to answer.
    private static func volumeBusy(forceAfter limit: Int) -> String? {
        var expired = false
        let timer = Timer(timeInterval: Double(max(limit, 1)), repeats: false) { _ in
            MainActor.assumeIsolated {
                expired = true
                NSApp.abortModal()
            }
        }
        if limit > 0 { RunLoop.main.add(timer, forMode: .common) }
        defer { timer.invalidate() }
        // With a limit there is no Quit: it would leave the volume open for as long as the person likes.
        var buttons: [(String, String?)] = [(Text.tryAgain, "retry"), (Text.ejectAnyway, "force")]
        if limit == 0 { buttons.append((Text.quit, nil)) }
        let answer = choice(Text.volumeBusyTitle, limit > 0 ? Text.volumeBusyLocked(limit) : Text.volumeBusyDetail,
                            buttons, style: .warning)
        return expired ? "force" : answer
    }

    private static func unlock(wrong: Bool) -> String? {
        let alert = NSAlert()
        alert.messageText = Text.unlockTitle
        alert.informativeText = wrong ? Text.unlockWrong : Text.unlockDetail
        alert.addButton(withTitle: Text.unlock)
        alert.addButton(withTitle: Text.cancel)
        let field = NSSecureTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
        field.placeholderString = Text.passphrase
        field.setAccessibilityLabel(Text.passphrase)
        let form = PassphraseForm(fields: [field], button: alert.buttons[0], hint: nil) { $0[0].isEmpty ? "" : nil }
        alert.accessoryView = field
        alert.window.initialFirstResponder = field
        defer { withExtendedLifetime(form) {} }
        return alert.runModal() == .alertFirstButtonReturn ? field.stringValue : nil
    }

    private static func create() -> String? {
        let alert = NSAlert()
        alert.messageText = Text.createTitle
        alert.informativeText = Text.createDetail
        alert.addButton(withTitle: Text.createWorkspace)
        alert.addButton(withTitle: Text.cancel)
        let first = NSSecureTextField(), second = NSSecureTextField()
        let hint = NSTextField(wrappingLabelWithString: "")
        hint.textColor = .secondaryLabelColor
        hint.font = .systemFont(ofSize: NSFont.smallSystemFontSize)
        let stack = NSStackView()
        stack.orientation = .vertical
        stack.alignment = .leading
        stack.spacing = 6
        for (field, title) in [(first, Text.passphraseNew), (second, Text.passphraseRepeat)] {
            let label = NSTextField(labelWithString: title)
            field.setAccessibilityLabel(title)
            stack.addArrangedSubview(label)
            stack.addArrangedSubview(field)
            field.widthAnchor.constraint(equalToConstant: 300).isActive = true
            stack.setCustomSpacing(10, after: field)
        }
        stack.addArrangedSubview(hint)
        hint.widthAnchor.constraint(equalToConstant: 300).isActive = true
        hint.heightAnchor.constraint(greaterThanOrEqualToConstant: 32).isActive = true
        stack.frame = NSRect(origin: .zero, size: NSSize(width: 300, height: 156))
        first.nextKeyView = second
        let form = PassphraseForm(fields: [first, second], button: alert.buttons[0], hint: hint) { values in
            if values[0].count < 16 { return Text.passphraseShort(values[0].count) }
            if values[1].isEmpty { return Text.passphraseRepeatHint }
            return values[0] == values[1] ? nil : Text.passphraseMismatch
        }
        alert.accessoryView = stack
        alert.window.initialFirstResponder = first
        defer { withExtendedLifetime(form) {} }
        return alert.runModal() == .alertFirstButtonReturn ? first.stringValue : nil
    }

    private static func wait(seconds: Int) -> String? {
        let alert = NSAlert()
        alert.messageText = Text.lockedTitle
        alert.informativeText = Text.lockedDetail(seconds)
        alert.addButton(withTitle: Text.tryAgain).isEnabled = false
        alert.addButton(withTitle: Text.quit).keyEquivalent = "\u{1b}"
        let end = Date().addingTimeInterval(Double(seconds))
        let timer = Timer(timeInterval: 1, repeats: true) { _ in
            MainActor.assumeIsolated {
                let left = Int(end.timeIntervalSinceNow.rounded(.up))
                alert.informativeText = Text.lockedDetail(max(0, left))
                if left <= 0 { alert.buttons[0].isEnabled = true }
            }
        }
        RunLoop.main.add(timer, forMode: .common)
        defer { timer.invalidate() }
        return alert.runModal() == .alertFirstButtonReturn ? "ok" : nil
    }

    private static func chooseMode() -> String? {
        let alert = NSAlert()
        alert.messageText = Text.chooseModeTitle
        alert.informativeText = Text.chooseModeDetail
        alert.addButton(withTitle: Text.continueButton)
        alert.addButton(withTitle: Text.quit).keyEquivalent = "\u{1b}"
        let menu = NSPopUpButton(frame: NSRect(x: 0, y: 0, width: 280, height: 26))
        let modes = ["enterprise", "offline", "standard"] // the strictest one is preselected
        menu.addItems(withTitles: modes.map(Text.modeName))
        menu.setAccessibilityLabel(Text.securityMode)
        alert.accessoryView = menu
        return alert.runModal() == .alertFirstButtonReturn ? modes[menu.indexOfSelectedItem] : nil
    }

    private static func chooseFolder() -> String? {
        let panel = NSOpenPanel()
        panel.message = Text.backupFolder
        panel.prompt = Text.saveBackup
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    private static func chooseArchive() -> String? {
        let panel = NSOpenPanel()
        let filter = ArchiveFilter()
        panel.message = Text.restoreFile
        panel.prompt = Text.restoreBackupShort
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.delegate = filter
        defer { withExtendedLifetime(filter) {} }
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    private static func editMenu() -> NSMenu {
        let main = NSMenu()
        let item = NSMenuItem(title: Text.editMenu, action: nil, keyEquivalent: "")
        let edit = NSMenu(title: Text.editMenu)
        edit.addItem(withTitle: Text.paste, action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: Text.selectAll, action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        item.submenu = edit
        main.addItem(NSMenuItem()) // the application menu
        main.addItem(item)
        return main
    }
}

/// Keeps the confirm button off until the fields are valid and says what is still missing.
@MainActor
private final class PassphraseForm: NSObject, NSTextFieldDelegate {
    private let fields: [NSTextField]
    private let button: NSButton
    private let hint: NSTextField?
    /// nil = valid, otherwise what is missing.
    private let check: ([String]) -> String?

    init(fields: [NSTextField], button: NSButton, hint: NSTextField?, check: @escaping ([String]) -> String?) {
        self.fields = fields
        self.button = button
        self.hint = hint
        self.check = check
        super.init()
        for field in fields { field.delegate = self }
        update()
    }

    func controlTextDidChange(_ notification: Notification) { update() }

    private func update() {
        let missing = check(fields.map(\.stringValue))
        button.isEnabled = missing == nil
        hint?.stringValue = missing ?? Text.passphraseReady
    }
}

/// Only encrypted Studio backups can be picked; folders stay open for browsing.
private final class ArchiveFilter: NSObject, NSOpenSavePanelDelegate {
    func panel(_ sender: Any, shouldEnable url: URL) -> Bool {
        url.pathExtension == "sparsebundle" || url.hasDirectoryPath && !NSWorkspace.shared.isFilePackage(atPath: url.path)
    }
}
