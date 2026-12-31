import Foundation

/// The two UI languages of Cloudfree Studio. English is the default.
enum AppLanguage: String, Sendable {
    case en, de

    /// Accepts "en", "de", "de-DE", "en_US" and the like; anything else is nil.
    static func parse(_ raw: String?) -> AppLanguage? {
        guard let raw = raw?.trimmingCharacters(in: .whitespaces).lowercased(), !raw.isEmpty else { return nil }
        if raw == "de" || raw.hasPrefix("de-") || raw.hasPrefix("de_") { return .de }
        if raw == "en" || raw.hasPrefix("en-") || raw.hasPrefix("en_") { return .en }
        return nil
    }
}

/// The language of the app's own texts (menus, menu bar item, start and error screens, alerts).
///
/// Where it comes from, strongest first:
/// 1. the language the Studio page in the window shows (it reports every change at once, see `LanguageBridge`),
/// 2. the Studio setting from `GET /api/status` (`language`) whenever the app reads the status,
/// 3. the last language seen, remembered in the app's defaults (so the start screen is right before the server answers),
/// 4. otherwise the first preferred language of macOS (German if it is German, else English).
///
/// A change applies at once: the app rebuilds its menus and redraws the start screen.
@MainActor
enum L10n {
    private static let defaultsKey = "CloudfreeLanguage"

    private(set) static var current: AppLanguage = initial()

    private static func initial() -> AppLanguage {
        if let forced = AppLanguage.parse(ProcessInfo.processInfo.environment["CLOUDFREE_LANG"]) { return forced }
        if let saved = AppLanguage.parse(UserDefaults.standard.string(forKey: defaultsKey)) { return saved }
        return systemLanguage()
    }

    static func systemLanguage() -> AppLanguage {
        AppLanguage.parse(Locale.preferredLanguages.first) ?? .en
    }

    /// Sets the language and remembers it. Returns true if it changed.
    @discardableResult
    static func set(_ language: AppLanguage) -> Bool {
        if !AppConfig.trial { UserDefaults.standard.set(language.rawValue, forKey: defaultsKey) }
        guard language != current else { return false }
        current = language
        return true
    }

    /// Picks the text for the current language.
    static func pick(_ en: String, _ de: String) -> String {
        current == .de ? de : en
    }
}

/// Every text the app shows, in English and German. Brand and model names stay as they are.
@MainActor
enum Text {
    static var verifyIdentity: String { t("Unlock Cloudfree Studio", "Cloudfree Studio entsperren") }
    static var protectedFile: String { t("Choose a local file outside cloud folders and removable drives.",
                                         "Wähle eine lokale Datei außerhalb von Cloud-Ordnern und Wechseldatenträgern.") }
    static var managedSave: String { t("Save inside the encrypted Studio volume.", "Speichere auf dem verschlüsselten Studio-Volume.") }
    static var managedLaunch: String { t("Start with Enterprise.command to unlock the encrypted volume.",
                                         "Starte über Enterprise.command, um das verschlüsselte Volume zu entsperren.") }
    private static func t(_ en: String, _ de: String) -> String { L10n.pick(en, de) }

    // MARK: Security modes
    static var securityMode: String { t("Security Mode", "Sicherheitsmodus") }
    static func lockWarning(_ seconds: Int) -> String {
        t("Studio locks in \(seconds) seconds", "Studio sperrt in \(seconds) Sekunden")
    }
    static var lockWarningDetail: String { t("Nothing was entered for a while. Move the pointer or press a key to stay in the workspace.",
                                             "Es gab länger keine Eingabe. Bewege den Zeiger oder drück eine Taste, um im Arbeitsbereich zu bleiben.") }
    static func lockInterrupts(_ busy: String) -> String { t("\(busy) Locking stops this work.", "\(busy) Das Sperren bricht diese Arbeit ab.") }
    static var stayUnlocked: String { t("Stay Unlocked", "Entsperrt bleiben") }
    static var lockNow: String { t("Lock Now", "Jetzt sperren") }
    static var backupWorkspace: String { t("Save Encrypted Backup …", "Verschlüsselte Sicherung anlegen …") }
    static var restoreWorkspace: String { t("Restore Encrypted Backup …", "Verschlüsselte Sicherung einspielen …") }
    static var switchTitle: String { t("Restart Studio?", "Studio neu starten?") }
    static var restart: String { t("Restart", "Neu starten") }

    static func modeName(_ mode: String) -> String {
        switch mode {
        case "offline": return t("Offline", "Offline")
        case "enterprise": return t("Enterprise", "Enterprise")
        default: return t("Standard", "Standard")
        }
    }

    /// What a switch to `target` means, for the confirmation.
    static func switchDetail(_ target: String, from current: String) -> String {
        let start: String
        switch target {
        case "offline":
            start = t("Offline uses the same chats and files. Studio cannot reach the network: no model search, downloads or updates.",
                      "Offline nutzt dieselben Chats und Dateien. Studio erreicht das Netzwerk nicht: keine Modellsuche, keine Downloads, keine Updates.")
        case "enterprise":
            start = t("Enterprise has its own encrypted workspace. Your present chats and files stay in the regular folder and are not visible there.",
                      "Enterprise hat einen eigenen verschlüsselten Arbeitsbereich. Deine jetzigen Chats und Dateien bleiben im normalen Ordner und sind dort nicht sichtbar.")
        case "backup":
            start = t("Studio locks the workspace, asks for a folder and an administrator, and saves an encrypted copy.",
                      "Studio sperrt den Arbeitsbereich, fragt nach einem Ordner und einem Administrator und legt eine verschlüsselte Kopie an.")
        case "restore":
            start = t("Studio locks the workspace and replaces it with a backup of your choice. The present workspace is kept next to it.",
                      "Studio sperrt den Arbeitsbereich und ersetzt ihn durch eine Sicherung deiner Wahl. Der jetzige Arbeitsbereich bleibt daneben erhalten.")
        default:
            start = t("Standard uses the regular folder and allows model search, downloads and updates when you start them.",
                      "Standard nutzt den normalen Ordner und erlaubt Modellsuche, Downloads und Updates, wenn du sie startest.")
        }
        let leave = current == "enterprise" && ["standard", "offline"].contains(target)
            ? " " + t("Leaving Enterprise needs an administrator.", "Zum Verlassen von Enterprise ist ein Administrator nötig.") : ""
        return start + leave
    }

    /// Why Enterprise stopped something: an event of the page or "print".
    static func blocked(_ name: String) -> String? {
        switch name {
        case "copy", "cut":
            return t("Copying is off in Enterprise, so that nothing leaves the encrypted workspace. Pasting works.",
                     "Kopieren ist in Enterprise aus, damit nichts den verschlüsselten Arbeitsbereich verlässt. Einsetzen geht.")
        case "print": return t("Printing is off in Enterprise.", "Drucken ist in Enterprise aus.")
        case "drop":
            return t("Dropping files is off in Enterprise. Use the button for choosing a file.",
                     "Dateien ablegen ist in Enterprise aus. Nimm den Knopf zum Auswählen einer Datei.")
        case "dragstart": return t("Dragging is off in Enterprise.", "Ziehen ist in Enterprise aus.")
        case "contextmenu":
            return t("The context menu is off in Enterprise. You can paste with ⌘V.",
                     "Das Kontextmenü ist in Enterprise aus. Einsetzen geht mit ⌘V.")
        default: return nil
        }
    }

    static var policyChangedTitle: String { t("Your organization changed the security policy", "Deine Organisation hat die Sicherheitsrichtlinie geändert") }
    static var policyChangedDetail: String { t("Studio restarts to apply it.", "Studio startet neu, damit sie gilt.") }

    // MARK: Dialogs of the mode supervisor
    static var passphrase: String { t("Passphrase", "Passphrase") }
    static var unlock: String { t("Unlock", "Entsperren") }
    static var unlockTitle: String { t("Unlock the encrypted workspace", "Verschlüsselten Arbeitsbereich entsperren") }
    static var unlockDetail: String { t("Enter the passphrase of your Enterprise workspace.", "Gib die Passphrase deines Enterprise-Arbeitsbereichs ein.") }
    static var unlockWrong: String { t("That passphrase is not correct. After three wrong entries Studio pauses for a while.",
                                       "Diese Passphrase stimmt nicht. Nach drei falschen Eingaben macht Studio eine Pause.") }
    static var createTitle: String { t("Create your encrypted workspace", "Verschlüsselten Arbeitsbereich anlegen") }
    static var createDetail: String { t("Enterprise keeps its chats and files in an encrypted volume. Without the passphrase nobody can open it, and nobody can reset it. Keep it in a safe place.",
                                        "Enterprise speichert Chats und Dateien in einem verschlüsselten Volume. Ohne die Passphrase kann es niemand öffnen, und niemand kann sie zurücksetzen. Bewahre sie sicher auf.") }
    static var createWorkspace: String { t("Create", "Anlegen") }
    static var passphraseNew: String { t("New passphrase", "Neue Passphrase") }
    static var passphraseRepeat: String { t("Repeat passphrase", "Passphrase wiederholen") }
    static func passphraseShort(_ count: Int) -> String {
        t("At least 16 characters. A few unrelated words work well. (\(count) of 16)",
          "Mindestens 16 Zeichen. Gut sind mehrere Wörter ohne Zusammenhang. (\(count) von 16)")
    }
    static var passphraseRepeatHint: String { t("Enter the passphrase again.", "Gib die Passphrase noch einmal ein.") }
    static var passphraseMismatch: String { t("The two entries differ.", "Die beiden Eingaben unterscheiden sich.") }
    static var passphraseReady: String { t("Both entries match.", "Beide Eingaben stimmen überein.") }
    static var lockedTitle: String { t("Too many wrong passphrases", "Zu viele falsche Passphrasen") }
    static func lockedDetail(_ seconds: Int) -> String {
        if seconds <= 0 { return t("You can try again now.", "Du kannst es jetzt wieder versuchen.") }
        let time = String(format: "%d:%02d", seconds / 60, seconds % 60)
        return t("You can try again in \(time) minutes.", "Du kannst es in \(time) Minuten wieder versuchen.")
    }
    static var continueButton: String { t("Continue", "Weiter") }
    static var chooseModeTitle: String { t("Which security mode should Studio use?", "Welchen Sicherheitsmodus soll Studio nutzen?") }
    static var chooseModeDetail: String { t("The saved mode could not be read. Your chats and files are not affected.",
                                            "Der gespeicherte Modus war nicht lesbar. Deine Chats und Dateien sind davon nicht betroffen.") }
    static var backupFolder: String { t("Where should the encrypted backup go?", "Wohin soll die verschlüsselte Sicherung?") }
    static var saveBackup: String { t("Save Backup", "Sicherung anlegen") }
    static var restoreFile: String { t("Choose an encrypted backup (.sparsebundle).", "Wähle eine verschlüsselte Sicherung (.sparsebundle).") }
    static var restoreBackup: String { t("Restore Backup …", "Sicherung einspielen …") }
    static var restoreBackupShort: String { t("Restore", "Einspielen") }
    static var startAgain: String { t("Start Again", "Neu starten") }
    static var volumeBusyTitle: String { t("The encrypted volume is still in use", "Das verschlüsselte Volume wird noch benutzt") }
    static var volumeBusyDetail: String { t("Close other apps that show files from it, then try again. Studio stays closed until the volume is ejected.",
                                            "Schließe andere Apps, die Dateien daraus zeigen, und versuche es dann erneut. Studio bleibt geschlossen, bis das Volume ausgeworfen ist.") }
    static func volumeBusyLocked(_ seconds: Int) -> String {
        t("Close other apps that show files from it. Studio locked the workspace, so it ejects the volume by force in \(seconds) seconds. Unsaved changes in other apps would be lost.",
          "Schließe andere Apps, die Dateien daraus zeigen. Studio hat den Arbeitsbereich gesperrt und wirft das Volume deshalb in \(seconds) Sekunden zwangsweise aus. Ungesicherte Änderungen in anderen Apps gingen dabei verloren.")
    }
    static var ejectAnyway: String { t("Eject Anyway", "Trotzdem auswerfen") }
    static var leaveTitle: String { t("The encrypted workspace stays closed", "Der verschlüsselte Arbeitsbereich bleibt geschlossen") }
    static var leaveDetail: String { t("You can go on in Standard with your regular chats and files. That needs an administrator. The encrypted workspace is kept as it is and opens only with its passphrase.",
                                       "Du kannst in Standard mit deinen normalen Chats und Dateien weiterarbeiten. Dafür ist ein Administrator nötig. Der verschlüsselte Arbeitsbereich bleibt unverändert und öffnet sich nur mit seiner Passphrase.") }
    static var leaveStandard: String { t("Open Standard …", "Standard öffnen …") }
    static var damagedTitle: String { t("macOS could not open the encrypted workspace", "macOS konnte den verschlüsselten Arbeitsbereich nicht öffnen") }
    static func damagedDetail(_ reason: String) -> String {
        t("The passphrase is not the cause. macOS reports: \(reason)", "An der Passphrase liegt es nicht. macOS meldet: \(reason)")
    }
    static var crashedTitle: String { t("Studio closed unexpectedly", "Studio wurde unerwartet beendet") }
    static func crashedDetail(_ code: String) -> String {
        t("Your saved chats and files are not affected. (Code \(code))", "Deine gespeicherten Chats und Dateien sind nicht betroffen. (Code \(code))")
    }

    /// The texts for `Problem` and `notice` in `scripts/studio_modes.py`, by key.
    static func problem(_ key: String, _ detail: String) -> (title: String, detail: String, isError: Bool) {
        let policy = t("The security policy of your organization cannot be used", "Die Sicherheitsrichtlinie deiner Organisation ist nicht verwendbar")
        let contact = t("Please contact your IT department.", "Bitte wende dich an deine IT-Abteilung.")
        switch key {
        case "running":
            return (t("Studio is already running", "Studio läuft bereits"),
                    t("Close the other window or a waiting passphrase dialog first.", "Schließe zuerst das andere Fenster oder einen wartenden Passphrasen-Dialog."), false)
        case "signature":
            return (t("The app was changed or is incomplete", "Die App wurde verändert oder ist unvollständig"),
                    t("Studio does not start in this state. Replace the app with a fresh copy. \(detail)",
                      "In diesem Zustand startet Studio nicht. Ersetze die App durch eine frische Kopie. \(detail)"), true)
        case "folder":
            return (t("A Studio folder has unsafe permissions", "Ein Studio-Ordner hat unsichere Zugriffsrechte"),
                    t("Only your account may access it, and it must not be a link: \(detail)",
                      "Nur dein Benutzerkonto darf darauf zugreifen, und er darf kein Verweis sein: \(detail)"), true)
        case "biometrics":
            return (t("Touch ID is required", "Touch ID ist erforderlich"),
                    t("Your organization requires Touch ID, but it is not set up or not available on this Mac.",
                      "Deine Organisation verlangt Touch ID. Auf diesem Mac ist es nicht eingerichtet oder nicht verfügbar."), true)
        case "create":
            return (t("The encrypted workspace could not be created", "Der verschlüsselte Arbeitsbereich konnte nicht angelegt werden"), detail, true)
        case "volume":
            return (t("The encrypted volume is still open", "Das verschlüsselte Volume ist noch geöffnet"),
                    t("Eject it in the Finder before you leave the Mac: \(detail)", "Wirf es im Finder aus, bevor du den Mac verlässt: \(detail)"), true)
        case "policy_owner":
            return (policy, t("The file or one of its folders does not belong to the system or can be changed by others. \(contact) (\(detail))",
                              "Die Datei oder einer ihrer Ordner gehört nicht dem System oder ist für andere änderbar. \(contact) (\(detail))"), true)
        case "policy_json":
            return (policy, t("The file is not valid JSON. \(contact) (\(detail))", "Die Datei ist kein gültiges JSON. \(contact) (\(detail))"), true)
        case "policy_value":
            return (policy, t("This entry is not valid: \(detail). \(contact)", "Dieser Eintrag ist ungültig: \(detail). \(contact)"), true)
        case "policy_unknown":
            return (policy, t("Studio does not know this entry, perhaps because of a typing error: \(detail). \(contact)",
                              "Diesen Eintrag kennt Studio nicht, vielleicht wegen eines Tippfehlers: \(detail). \(contact)"), true)
        case "policy_needs":
            return (policy, t("In “tools”, these two belong together, but the second one is missing: \(detail). \(contact)",
                              "Unter „tools“ gehören diese beiden zusammen, aber der zweite Eintrag fehlt: \(detail). \(contact)"), true)
        case "policy_downloads":
            return (policy, t("“downloads” names models that are missing in “models”: \(detail). \(contact)",
                              "„downloads“ nennt Modelle, die unter „models“ fehlen: \(detail). \(contact)"), true)
        case "unknown_models":
            return (t("Some approved models are not available", "Einige freigegebene Modelle sind nicht verfügbar"),
                    t("This version does not offer: \(detail). Everything else works.", "Diese Version bietet sie nicht an: \(detail). Alles andere funktioniert."), false)
        case "needs_engine":
            return (t("Some approved models cannot run", "Einige freigegebene Modelle können nicht laufen"),
                    t("The policy leaves out the engine they need. Your IT can add: \(detail)",
                      "In der Richtlinie fehlt die Engine, die sie brauchen. Deine IT kann ergänzen: \(detail)"), false)
        case "high_ignores":
            return (t("Part of the security policy has no effect", "Ein Teil der Sicherheitsrichtlinie bleibt ohne Wirkung"),
                    t("The profile “high” always blocks downloads and tools, so these entries are ignored: \(detail)",
                      "Das Profil „high“ sperrt Downloads und Werkzeuge immer. Diese Einträge werden deshalb ignoriert: \(detail)"), false)
        case "pinned":
            return (t("Your organization requires the Enterprise mode", "Deine Organisation verlangt den Enterprise-Modus"), contact, false)
        case "space":
            return (t("Not enough free space", "Nicht genug freier Speicher"),
                    t("Nothing was changed. Free some space or choose another place: \(detail)",
                      "Es wurde nichts verändert. Schaffe Platz oder wähle einen anderen Ort: \(detail)"), true)
        case "copy":
            return (t("The copy failed", "Die Kopie ist fehlgeschlagen"),
                    t("The unfinished copy was removed and your workspace is unchanged. (\(detail))",
                      "Die unfertige Kopie wurde entfernt, dein Arbeitsbereich ist unverändert. (\(detail))"), true)
        case "backup_invalid":
            return (t("This is not a Studio backup", "Das ist keine Studio-Sicherung"), detail, true)
        case "backup_changed":
            return (t("The backup was changed after it was made", "Die Sicherung wurde nachträglich verändert"),
                    t("Its checksum does not match, so Studio did not use it. Your workspace is unchanged. (\(detail))",
                      "Die Prüfsumme stimmt nicht, deshalb wurde sie nicht verwendet. Dein Arbeitsbereich ist unverändert. (\(detail))"), true)
        case "backup_expired":
            return (t("This backup is older than your organization allows", "Diese Sicherung ist älter, als deine Organisation erlaubt"),
                    t("Workspaces are kept for \(detail) days. This one would be removed at the next start, so Studio did not use it. Your workspace is unchanged.",
                      "Arbeitsbereiche werden \(detail) Tage aufbewahrt. Dieser würde beim nächsten Start entfernt, deshalb wurde er nicht verwendet. Dein Arbeitsbereich ist unverändert."), true)
        case "backup_done":
            return (t("Backup saved", "Sicherung angelegt"),
                    t("It opens only with your present passphrase. Keep the .sha256 file next to it. \(detail)",
                      "Sie lässt sich nur mit deiner jetzigen Passphrase öffnen. Lass die .sha256-Datei daneben liegen. \(detail)"), false)
        case "restore_done":
            return (t("Backup restored", "Sicherung eingespielt"),
                    detail.isEmpty ? t("Unlock it with the passphrase of the backup.", "Entsperre sie mit der Passphrase der Sicherung.")
                        : t("Unlock it with the passphrase of the backup. The replaced workspace is still there: \(detail)",
                            "Entsperre sie mit der Passphrase der Sicherung. Der ersetzte Arbeitsbereich ist noch da: \(detail)"), false)
        case "expires":
            let days = Int(detail) ?? 0
            let en = days == 0 ? "in less than a day" : days == 1 ? "in 1 day" : "in \(days) days"
            let de = days == 0 ? "in weniger als einem Tag" : days == 1 ? "in 1 Tag" : "in \(days) Tagen"
            return (t("Your encrypted workspace expires \(en)", "Dein verschlüsselter Arbeitsbereich läuft \(de) ab"),
                    t("Your organization limits how long it is kept. After that Studio moves the whole workspace to the Trash. Save what you still need.",
                      "Deine Organisation begrenzt die Aufbewahrung. Danach legt Studio den ganzen Arbeitsbereich in den Papierkorb. Sichere, was du noch brauchst."), false)
        case "expired":
            return (t("Your encrypted workspace has expired", "Dein verschlüsselter Arbeitsbereich ist abgelaufen"),
                    t("After \(detail) days Studio moved it to the Trash, still encrypted. You can now create a new one.",
                      "Nach \(detail) Tagen hat Studio ihn in den Papierkorb gelegt, weiterhin verschlüsselt. Du kannst jetzt einen neuen anlegen."), false)
        default:
            return (t("Studio stopped", "Studio wurde beendet"), "\(key) \(detail)", true)
        }
    }

    // MARK: App menu
    static var aboutApp: String { t("About Cloudfree Studio", "Über Cloudfree Studio") }
    static var services: String { t("Services", "Dienste") }
    static var hideApp: String { t("Hide Cloudfree", "Cloudfree ausblenden") }
    static var hideOthers: String { t("Hide Others", "Andere ausblenden") }
    static var showAll: String { t("Show All", "Alle einblenden") }
    static var quitApp: String { t("Quit Cloudfree", "Cloudfree beenden") }
    static var copyright: String { t("Cloudfree Studio · runs only on this Mac", "Cloudfree Studio · läuft nur auf diesem Mac") }

    // MARK: File menu
    static var fileMenu: String { t("File", "Ablage") }
    static var print: String { t("Print…", "Drucken …") }

    // MARK: Edit menu
    static var editMenu: String { t("Edit", "Bearbeiten") }
    static var undo: String { t("Undo", "Widerrufen") }
    static var redo: String { t("Redo", "Wiederholen") }
    static var cut: String { t("Cut", "Ausschneiden") }
    static var copy: String { t("Copy", "Kopieren") }
    static var paste: String { t("Paste", "Einsetzen") }
    static var selectAll: String { t("Select All", "Alles auswählen") }

    // MARK: View menu
    static var viewMenu: String { t("View", "Darstellung") }
    static var reload: String { t("Reload", "Neu laden") }
    static var zoomIn: String { t("Zoom In", "Größer") }
    static var zoomOut: String { t("Zoom Out", "Kleiner") }
    static var actualSize: String { t("Actual Size", "Originalgröße") }
    static var openInBrowser: String { t("Open in Browser", "Im Browser öffnen") }
    static var showLogs: String { t("Show Logs", "Protokolle zeigen") }
    static var fullScreen: String { t("Enter Full Screen", "Vollbild") }

    // MARK: Window menu
    static var windowMenu: String { t("Window", "Fenster") }
    static var close: String { t("Close", "Schließen") }
    static var minimize: String { t("Minimize", "Im Dock ablegen") }
    static var zoomWindow: String { t("Zoom", "Zoomen") }

    // MARK: Menu bar item
    static var statusLoading: String { t("Loading status …", "Status wird geladen …") }
    static var statusUnreachable: String { t("Server not reachable", "Server nicht erreichbar") }
    static var openStudio: String { t("Open Cloudfree Studio", "Cloudfree Studio öffnen") }
    static var unloadChatModel: String { t("Unload Chat Model", "Chatmodell entladen") }

    /// One line on what Studio is doing, for the menu bar item.
    static func statusSummary(llmState: String, model: String?, imageRunning: Bool) -> String {
        if imageRunning { return t("Rendering an image", "Bild wird gerechnet") }
        switch llmState {
        case "generating":
            if let model { return t("\(model) is writing", "\(model) schreibt") }
            return t("The chat model is writing", "Das Chatmodell schreibt")
        case "loading":
            if let model { return t("\(model) is loading …", "\(model) lädt …") }
            return t("Chat model is loading …", "Chatmodell lädt …")
        case "ready":
            if let model { return t("Ready · \(model) loaded", "Bereit · \(model) geladen") }
            return t("Ready · chat model loaded", "Bereit · Chatmodell geladen")
        default:
            return t("Ready", "Bereit")
        }
    }

    static var mediaRunning: String { t("A video or a tool of the workspace is still working.", "Ein Video oder ein Werkzeug im Arbeitsbereich arbeitet noch.") }

    static var downloadRunning: String { t("A model is downloading.", "Ein Modell wird geladen.") }

    /// Plain words if quitting would interrupt something; otherwise nil.
    static func busyDescription(llmState: String, model: String?, imageRunning: Bool, jobsWaiting: Int) -> String? {
        if imageRunning && jobsWaiting == 1 {
            return t("An image is rendering and 1 more is waiting.", "Ein Bild wird gerade gerechnet, 1 weiteres wartet.")
        }
        if imageRunning && jobsWaiting > 1 {
            return t("An image is rendering and \(jobsWaiting) more are waiting.",
                     "Ein Bild wird gerade gerechnet, \(jobsWaiting) weitere warten.")
        }
        if imageRunning { return t("An image is rendering.", "Ein Bild wird gerade gerechnet.") }
        if jobsWaiting == 1 { return t("1 image job is still waiting.", "1 Bildauftrag wartet noch.") }
        if jobsWaiting > 1 { return t("\(jobsWaiting) image jobs are still waiting.", "\(jobsWaiting) Bildaufträge warten noch.") }
        if llmState == "generating" {
            if let model { return t("\(model) is writing an answer.", "\(model) schreibt gerade eine Antwort.") }
            return t("The chat model is writing an answer.", "Das Chatmodell schreibt gerade eine Antwort.")
        }
        return nil
    }

    // MARK: Quit
    static var quitAnywayTitle: String { t("Quit Cloudfree Studio anyway?", "Cloudfree Studio trotzdem beenden?") }
    static func quitAnywayDetail(_ busy: String) -> String {
        t("\(busy) Quitting stops the server and cancels this work.",
          "\(busy) Beim Beenden wird der Server gestoppt und die Arbeit abgebrochen.")
    }
    static var reloadAnywayTitle: String { t("Reload the page anyway?", "Seite trotzdem neu laden?") }
    static var unsavedWork: String {
        t("Something you made or typed is not saved yet, for example layers, a timeline, a recording or a form you have open. It will be lost.",
          "Etwas, das du gemacht oder eingegeben hast, ist noch nicht gesichert, zum Beispiel Ebenen, eine Timeline, eine Aufnahme oder ein offenes Formular. Es geht verloren.")
    }
    static var quit: String { t("Quit", "Beenden") }
    static var cancel: String { t("Cancel", "Abbrechen") }
    static var ok: String { t("OK", "OK") }

    // MARK: Start screen
    static var starting: String { t("Cloudfree Studio is starting …", "Cloudfree Studio startet …") }
    static var startingDetail: String {
        t("The first start after an update can take up to a minute.",
          "Beim ersten Start nach einem Update kann das bis zu einer Minute dauern.")
    }
    static var stopping: String { t("Cloudfree Studio is quitting …", "Cloudfree Studio wird beendet …") }
    static var stoppingDetail: String {
        t("The server is shutting down and freeing memory.", "Der Server fährt herunter und gibt den Arbeitsspeicher frei.")
    }
    static var unreachable: String { t("Cloudfree Studio is not reachable", "Cloudfree Studio ist nicht erreichbar") }
    static var tryAgain: String { t("Try Again", "Erneut versuchen") }
    static var openLog: String { t("Open Log", "Protokoll öffnen") }

    // MARK: Start failures
    static func startScriptMissing(_ path: String) -> String {
        t("start.sh is missing at \(path).", "start.sh fehlt unter \(path).")
    }
    static func couldNotStart(_ reason: String) -> String {
        t("Cloudfree Studio could not be started: \(reason)", "Cloudfree Studio ließ sich nicht starten: \(reason)")
    }
    static func exitedAtStart(code: Int32) -> String {
        t("Cloudfree Studio quit while starting (code \(code)).", "Cloudfree Studio hat sich beim Start beendet (Code \(code)).")
    }
    static func portBusy(_ port: Int, owner: String) -> String {
        owner.isEmpty
            ? t("Another program uses port \(port), which Studio needs. Quit it, then try again.",
                "Ein anderes Programm belegt den Port \(port), den Studio braucht. Beende es und versuche es dann erneut.")
            : t("The program “\(owner)” uses port \(port), which Studio needs. Quit it, then try again.",
                "Das Programm „\(owner)“ belegt den Port \(port), den Studio braucht. Beende es und versuche es dann erneut.")
    }
    static func otherStudio(_ port: Int) -> String {
        t("Another Cloudfree Studio is already running and uses port \(port). Quit the other app, or press Control-C in the Terminal window where it was started. Then try again.",
          "Ein anderes Cloudfree Studio läuft schon und belegt den Port \(port). Beende die andere App oder drücke Control-C in dem Terminal-Fenster, in dem es gestartet wurde. Versuche es dann erneut.")
    }
    /// Codes 76 and 77: `STOP_NETWORK` and `STOP_CHECK` in enterprise.py.
    static func serverEnded(code: Int32) -> String {
        if code == 76 {
            return t("Studio stopped itself: one of its programs had a connection outside this Mac. That program was ended at once and the event is in the security log. Tell your IT before you go on.",
                     "Studio hat sich selbst beendet: Eines seiner Programme hatte eine Verbindung nach außerhalb dieses Macs. Es wurde sofort beendet, der Vorfall steht im Sicherheitsprotokoll. Sag deiner IT Bescheid, bevor du weiterarbeitest.")
        }
        if code == 77 {
            return t("Studio stopped itself because it could not check its network connections several times in a row. Try again. If it happens again, tell your IT.",
                     "Studio hat sich selbst beendet, weil es seine Netzverbindungen mehrmals hintereinander nicht prüfen konnte. Versuche es erneut. Passiert es wieder, sag deiner IT Bescheid.")
        }
        return t("Cloudfree Studio stopped unexpectedly (code \(code)). Chats and files that were saved are kept.",
          "Cloudfree Studio hat sich unerwartet beendet (Code \(code)). Gespeicherte Chats und Dateien sind erhalten.")
    }
    static var startTimeout: String {
        t("Cloudfree Studio did not answer within 4 minutes. The log has the details.",
          "Cloudfree Studio hat nach 4 Minuten nicht geantwortet. Details stehen im Protokoll.")
    }

    // MARK: Downloads
    static var saveFailed: String { t("Saving did not work", "Speichern hat nicht geklappt") }

    // MARK: Recovery screen (the server did not start)
    static var recoveryTitle: String { t("Cloudfree Studio did not start", "Cloudfree Studio ist nicht gestartet") }
    static var endedTitle: String { t("Cloudfree Studio has stopped", "Cloudfree Studio wurde beendet") }
    static var whatFailed: String { t("What failed", "Was schiefging") }
    static var logTailLabel: String { t("Last lines of the server log", "Letzte Zeilen des Server-Protokolls") }
    static var logEmpty: String { t("The log is empty.", "Das Protokoll ist leer.") }
    static var openLogFolder: String { t("Open Log Folder", "Protokollordner öffnen") }
    static var logFolderTitle: String { t("Studio cannot open folders in this mode", "In diesem Modus kann Studio keine Ordner öffnen") }
    static func logFolderText(_ path: String) -> String {
        t("The logs are here:\n\(path)", "Die Protokolle liegen hier:\n\(path)")
    }
    static var runDiagnostics: String { t("Run Diagnostics", "Diagnose ausführen") }
    static var copyDetails: String { t("Copy Details", "Details kopieren") }
    static var diagnosticsTitle: String { t("Diagnostics", "Diagnose") }
    static var diagnosticsRunning: String { t("Running diagnostics …", "Diagnose läuft …") }
    static var detailsCopied: String { t("Details copied to the clipboard.", "Details in die Zwischenablage kopiert.") }
    static func diagnosticsFromServer(_ port: Int) -> String {
        t("Reported by the Cloudfree Studio that answers on port \(port):",
          "Vom Cloudfree Studio gemeldet, das auf Port \(port) antwortet:")
    }
    static var diagnosticsLocal: String {
        t("Checks on this Mac:", "Prüfungen auf diesem Mac:")
    }
    static func diagnosticsDone(problems: Int) -> String {
        switch problems {
        case 0: return t("Diagnostics finished: no problem found.", "Diagnose fertig: kein Problem gefunden.")
        case 1: return t("Diagnostics finished: 1 problem found.", "Diagnose fertig: 1 Problem gefunden.")
        default: return t("Diagnostics finished: \(problems) problems found.", "Diagnose fertig: \(problems) Probleme gefunden.")
        }
    }
    static var checkOK: String { t("OK", "OK") }
    static var checkProblem: String { t("Problem", "Problem") }

    // Local checks
    static func portLabel(_ port: Int) -> String { t("Port \(port)", "Port \(port)") }
    static var portFree: String { t("free", "frei") }
    static var portStudio: String {
        t("Cloudfree Studio already answers there; Try Again connects to it.",
          "Dort antwortet schon Cloudfree Studio; Erneut versuchen verbindet sich damit.")
    }
    static var portOther: String {
        t("used by another program: quit it or choose another port",
          "von einem anderen Programm belegt: beende es oder wähle einen anderen Port")
    }
    static var portOtherStudio: String {
        t("another Cloudfree Studio answers there: quit it, then try again",
          "dort antwortet ein anderes Cloudfree Studio: beende es und versuche es dann erneut")
    }
    static var portQuit: String { t("used by another program: quit it", "von einem anderen Programm belegt: beende es") }
    static var portNoAnswer: String {
        t("something listens there but does not answer", "dort lauscht etwas, antwortet aber nicht")
    }
    static var repoLabel: String { t("Studio folder", "Studio-Ordner") }
    static func missing(_ path: String) -> String { t("missing: \(path)", "fehlt: \(path)") }
    static var startScriptLabel: String { t("Start script (start.sh)", "Startskript (start.sh)") }
    static var presentExecutable: String { t("present and executable", "vorhanden und ausführbar") }
    static var notExecutable: String { t("not executable (chmod +x start.sh)", "nicht ausführbar (chmod +x start.sh)") }
    static var uvLabel: String { t("uv (Python tool)", "uv (Python-Werkzeug)") }
    static func foundAt(_ path: String) -> String { t("found: \(path)", "gefunden: \(path)") }
    static var uvMissing: String {
        t("not found on the PATH the app uses (brew install uv)",
          "nicht im PATH der App gefunden (brew install uv)")
    }
    static var venvLabel: String { t("Python environment (server/.venv)", "Python-Umgebung (server/.venv)") }
    static var present: String { t("present", "vorhanden") }
    static var venvMissing: String { t("missing: run ./setup.sh", "fehlt: ./setup.sh ausführen") }
    static var webBuildLabel: String { t("Interface build", "Gebaute Oberfläche") }
    static var webBuildMissing: String {
        t("missing: start.sh builds it at the next start (needs Node.js and npm)",
          "fehlt: start.sh baut sie beim nächsten Start (braucht Node.js und npm)")
    }
    static var homeLabel: String { t("Data folder (STUDIO_HOME)", "Datenordner (STUDIO_HOME)") }
    static var writable: String { t("writable", "beschreibbar") }
    static var notWritable: String { t("not writable", "nicht beschreibbar") }
    static var createdAtStart: String { t("does not exist yet; it is created at the start", "existiert noch nicht; wird beim Start angelegt") }
    static var diskLabel: String { t("Free disk space", "Freier Speicherplatz") }
    static func diskFree(_ text: String) -> String { t("\(text) free", "\(text) frei") }
    static func diskLow(_ text: String) -> String {
        t("only \(text) free (at least 1 GB needed)", "nur \(text) frei (mindestens 1 GB nötig)")
    }
    static var unknown: String { t("unknown", "unbekannt") }

    // Checks reported by a running server
    static func serverAnswers(_ port: Int) -> String { t("Studio answers on port \(port)", "Studio antwortet auf Port \(port)") }
    static var recentErrors: String { t("Recent errors", "Letzte Fehler") }

    // Copy Details
    static var detailsHeader: String {
        t("Cloudfree Studio: details for a bug report", "Cloudfree Studio: Details für eine Fehlermeldung")
    }
    static var detailsApp: String { t("App", "App") }
    static var detailsFailure: String { t("What failed", "Was schiefging") }
    static var detailsNoDiagnostics: String { t("(diagnostics not run)", "(Diagnose nicht ausgeführt)") }
    static var detailsLog: String { t("Log (last 40 lines)", "Protokoll (letzte 40 Zeilen)") }
}
