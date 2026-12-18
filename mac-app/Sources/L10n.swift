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
        UserDefaults.standard.set(language.rawValue, forKey: defaultsKey)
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
    private static func t(_ en: String, _ de: String) -> String { L10n.pick(en, de) }

    // MARK: App menu
    static var aboutApp: String { t("About Cloudfree Studio", "Über Cloudfree Studio") }
    static var services: String { t("Services", "Dienste") }
    static var hideApp: String { t("Hide Cloudfree", "Cloudfree ausblenden") }
    static var hideOthers: String { t("Hide Others", "Andere ausblenden") }
    static var showAll: String { t("Show All", "Alle einblenden") }
    static var quitApp: String { t("Quit Cloudfree", "Cloudfree beenden") }
    static var copyright: String { t("Cloudfree Studio · runs only on this Mac", "Cloudfree Studio · läuft nur auf diesem Mac") }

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
    static func portBusy(_ port: Int) -> String {
        t("Port \(port) is in use.", "Der Port \(port) ist belegt.")
    }
    static var startTimeout: String {
        t("Cloudfree Studio did not answer within 4 minutes. The log has the details.",
          "Cloudfree Studio hat nach 4 Minuten nicht geantwortet. Details stehen im Protokoll.")
    }

    // MARK: Downloads
    static var saveFailed: String { t("Saving did not work", "Speichern hat nicht geklappt") }

    // MARK: Recovery screen (the server did not start)
    static var recoveryTitle: String { t("Cloudfree Studio did not start", "Cloudfree Studio ist nicht gestartet") }
    static var whatFailed: String { t("What failed", "Was schiefging") }
    static var logTailLabel: String { t("Last lines of the server log", "Letzte Zeilen des Server-Protokolls") }
    static var logEmpty: String { t("The log is empty.", "Das Protokoll ist leer.") }
    static var openLogFolder: String { t("Open Log Folder", "Protokollordner öffnen") }
    static var runDiagnostics: String { t("Run Diagnostics", "Diagnose ausführen") }
    static var copyDetails: String { t("Copy Details", "Details kopieren") }
    static var diagnosticsTitle: String { t("Diagnostics", "Diagnose") }
    static var diagnosticsRunning: String { t("Running diagnostics …", "Diagnose läuft …") }
    static var detailsCopied: String { t("Details copied to the clipboard.", "Details in die Zwischenablage kopiert.") }
    static func recoveryAnnouncement(_ message: String) -> String {
        t("Cloudfree Studio did not start. \(message)", "Cloudfree Studio ist nicht gestartet. \(message)")
    }
    static func diagnosticsFromServer(_ port: Int) -> String {
        t("Reported by the Cloudfree Studio that answers on port \(port):",
          "Vom Cloudfree Studio gemeldet, das auf Port \(port) antwortet:")
    }
    static var diagnosticsLocal: String {
        t("Checks on this Mac (no Cloudfree Studio answers):", "Prüfungen auf diesem Mac (kein Cloudfree Studio antwortet):")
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
