//! Every text the desktop shell shows, in English (default) and German.
//!
//! The wording follows `mac-app/Sources/L10n.swift` wherever the same text exists there.
//! Where the language comes from, strongest first:
//! 1. `CLOUDFREE_LANG=en|de` (test switch, only at start),
//! 2. the Studio setting `language` from `GET /api/status` (on start and every status poll),
//! 3. the last language seen (`state.json` in the app config folder),
//! 4. the language of the operating system (German if it is German, else English).

use std::sync::atomic::{AtomicU8, Ordering};

use crate::modes::Mode;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Lang {
    En,
    De,
}

impl Lang {
    /// Accepts "en", "de", "de-DE", "en_US", "de_DE.UTF-8" and the like; anything else is None.
    pub fn parse(raw: &str) -> Option<Lang> {
        let value = raw.trim().to_lowercase();
        if value.is_empty() {
            return None;
        }
        if value == "de" || value.starts_with("de-") || value.starts_with("de_") || value.starts_with("de.") {
            return Some(Lang::De);
        }
        if value == "en" || value.starts_with("en-") || value.starts_with("en_") || value.starts_with("en.") {
            return Some(Lang::En);
        }
        None
    }

    pub fn code(self) -> &'static str {
        match self {
            Lang::En => "en",
            Lang::De => "de",
        }
    }
}

static CURRENT: AtomicU8 = AtomicU8::new(0);

pub fn current() -> Lang {
    if CURRENT.load(Ordering::SeqCst) == 1 {
        Lang::De
    } else {
        Lang::En
    }
}

/// Sets the language. Returns true if it changed.
pub fn set(lang: Lang) -> bool {
    let value = if lang == Lang::De { 1 } else { 0 };
    CURRENT.swap(value, Ordering::SeqCst) != value
}

/// The language of the operating system: German if it is German, else English.
pub fn system() -> Lang {
    sys_locale::get_locale()
        .and_then(|locale| Lang::parse(&locale))
        .unwrap_or(Lang::En)
}

fn t(en: &str, de: &str) -> String {
    match current() {
        Lang::En => en.to_string(),
        Lang::De => de.to_string(),
    }
}

fn tf(en: String, de: String) -> String {
    match current() {
        Lang::En => en,
        Lang::De => de,
    }
}

// ---- Window menu --------------------------------------------------------------------------------

pub fn menu_file() -> String {
    t("&File", "&Datei")
}
pub fn menu_view() -> String {
    t("&View", "D&arstellung")
}
pub fn reload() -> String {
    t("Reload", "Neu laden")
}
pub fn zoom_in() -> String {
    t("Zoom In", "Größer")
}
pub fn zoom_out() -> String {
    t("Zoom Out", "Kleiner")
}
pub fn actual_size() -> String {
    t("Actual Size", "Originalgröße")
}
pub fn full_screen() -> String {
    t("Full Screen", "Vollbild")
}
pub fn open_in_browser() -> String {
    t("Open in Browser", "Im Browser öffnen")
}
pub fn show_logs() -> String {
    t("Show Logs", "Protokolle zeigen")
}
pub fn quit_app() -> String {
    t("Quit Cloudfree", "Cloudfree beenden")
}

// ---- Tray ---------------------------------------------------------------------------------------

pub fn open_studio() -> String {
    t("Open Cloudfree Studio", "Cloudfree Studio öffnen")
}
pub fn unload_chat_model() -> String {
    t("Unload Chat Model", "Chatmodell entladen")
}
pub fn status_loading() -> String {
    t("Loading status …", "Status wird geladen …")
}
pub fn status_unreachable() -> String {
    t("Server not reachable", "Server nicht erreichbar")
}
pub fn status_starting() -> String {
    t("Starting …", "Startet …")
}

/// One line on what Studio is doing, for the tray menu.
pub fn status_summary(llm_state: &str, model: Option<&str>, image_running: bool) -> String {
    if image_running {
        return t("Rendering an image", "Bild wird gerechnet");
    }
    match (llm_state, model) {
        ("generating", Some(m)) => tf(format!("{m} is writing"), format!("{m} schreibt")),
        ("generating", None) => t("The chat model is writing", "Das Chatmodell schreibt"),
        ("loading", Some(m)) => tf(format!("{m} is loading …"), format!("{m} lädt …")),
        ("loading", None) => t("Chat model is loading …", "Chatmodell lädt …"),
        ("ready", Some(m)) => tf(format!("Ready · {m} loaded"), format!("Bereit · {m} geladen")),
        ("ready", None) => t("Ready · chat model loaded", "Bereit · Chatmodell geladen"),
        _ => t("Ready", "Bereit"),
    }
}

/// Plain words if quitting would interrupt something; otherwise None.
pub fn busy_description(
    llm_state: &str,
    model: Option<&str>,
    image_running: bool,
    jobs_waiting: u64,
    media_running: bool,
) -> Option<String> {
    if image_running && jobs_waiting == 1 {
        return Some(t(
            "An image is rendering and 1 more is waiting.",
            "Ein Bild wird gerade gerechnet, 1 weiteres wartet.",
        ));
    }
    if image_running && jobs_waiting > 1 {
        return Some(tf(
            format!("An image is rendering and {jobs_waiting} more are waiting."),
            format!("Ein Bild wird gerade gerechnet, {jobs_waiting} weitere warten."),
        ));
    }
    if image_running {
        return Some(t("An image is rendering.", "Ein Bild wird gerade gerechnet."));
    }
    if jobs_waiting == 1 {
        return Some(t("1 image job is still waiting.", "1 Bildauftrag wartet noch."));
    }
    if jobs_waiting > 1 {
        return Some(tf(
            format!("{jobs_waiting} image jobs are still waiting."),
            format!("{jobs_waiting} Bildaufträge warten noch."),
        ));
    }
    if llm_state == "generating" {
        return Some(match model {
            Some(m) => tf(format!("{m} is writing an answer."), format!("{m} schreibt gerade eine Antwort.")),
            None => t("The chat model is writing an answer.", "Das Chatmodell schreibt gerade eine Antwort."),
        });
    }
    if llm_state == "loading" {
        return Some(match model {
            Some(m) => tf(format!("{m} is loading."), format!("{m} wird gerade geladen.")),
            None => t("The chat model is loading.", "Das Chatmodell wird gerade geladen."),
        });
    }
    if media_running {
        return Some(t(
            "A video or a tool of the workspace is still working.",
            "Ein Video oder ein Werkzeug im Arbeitsbereich arbeitet noch.",
        ));
    }
    None
}

// ---- Quit ---------------------------------------------------------------------------------------

pub fn quit_anyway_title() -> String {
    t("Quit Cloudfree Studio anyway?", "Cloudfree Studio trotzdem beenden?")
}
pub fn quit_anyway_detail(busy: &str) -> String {
    tf(
        format!("{busy} Quitting stops the server and cancels this work."),
        format!("{busy} Beim Beenden wird der Server gestoppt und die Arbeit abgebrochen."),
    )
}
pub fn quit() -> String {
    t("Quit", "Beenden")
}
pub fn cancel() -> String {
    t("Cancel", "Abbrechen")
}

// ---- Start screen -------------------------------------------------------------------------------

pub fn starting() -> String {
    t("Cloudfree Studio is starting …", "Cloudfree Studio startet …")
}
pub fn starting_detail() -> String {
    t(
        "The first start after an update can take a few minutes.",
        "Beim ersten Start nach einem Update kann das einige Minuten dauern.",
    )
}
pub fn stopping() -> String {
    t("Cloudfree Studio is quitting …", "Cloudfree Studio wird beendet …")
}
pub fn stopping_detail() -> String {
    t(
        "The server is shutting down and freeing memory.",
        "Der Server fährt herunter und gibt den Arbeitsspeicher frei.",
    )
}
pub fn try_again() -> String {
    t("Try Again", "Erneut versuchen")
}
pub fn log_tail_label() -> String {
    t("Last lines of the log", "Letzte Zeilen des Protokolls")
}

// ---- Start failures -----------------------------------------------------------------------------

pub fn start_script_missing(script: &str, path: &str) -> String {
    tf(format!("{script} is missing at {path}."), format!("{script} fehlt unter {path}."))
}
pub fn could_not_start(reason: &str) -> String {
    tf(
        format!("Cloudfree Studio could not be started: {reason}"),
        format!("Cloudfree Studio ließ sich nicht starten: {reason}"),
    )
}
pub fn exited_at_start(code: Option<i32>) -> String {
    let code = code.map(|c| c.to_string()).unwrap_or_else(|| "–".to_string());
    tf(
        format!("Cloudfree Studio quit while starting (code {code})."),
        format!("Cloudfree Studio hat sich beim Start beendet (Code {code})."),
    )
}
pub fn port_busy(port: u16) -> String {
    tf(format!("Port {port} is in use."), format!("Der Port {port} ist belegt."))
}
pub fn port_other(port: u16) -> String {
    tf(
        format!("Port {port} is used by another program, not by Cloudfree Studio. Quit that program or choose another port (STUDIO_PORT)."),
        format!("Den Port {port} belegt ein anderes Programm, nicht Cloudfree Studio. Beende dieses Programm oder wähle einen anderen Port (STUDIO_PORT)."),
    )
}
pub fn start_timeout() -> String {
    t(
        "Cloudfree Studio did not answer within 4 minutes. The log has the details.",
        "Cloudfree Studio hat nach 4 Minuten nicht geantwortet. Details stehen im Protokoll.",
    )
}

// ---- First run: where is the repo? --------------------------------------------------------------

pub fn choose_title() -> String {
    t("Where is Cloudfree Studio?", "Wo liegt Cloudfree Studio?")
}
pub fn choose_detail(script: &str) -> String {
    tf(
        format!("Choose the Cloudfree Studio folder that setup installed. It contains {script} and the folder server."),
        format!("Wähle den Ordner von Cloudfree Studio, den das Setup installiert hat. Er enthält {script} und den Ordner server."),
    )
}
pub fn choose_button() -> String {
    t("Choose Folder …", "Ordner wählen …")
}
pub fn choose_invalid(path: &str, script: &str) -> String {
    tf(
        format!("{path} is not a Cloudfree Studio folder: server/pyproject.toml or {script} is missing."),
        format!("{path} ist kein Ordner von Cloudfree Studio: server/pyproject.toml oder {script} fehlt."),
    )
}
pub fn save_pointer_failed(reason: &str) -> String {
    tf(
        format!("The choice could not be saved: {reason}"),
        format!("Die Auswahl ließ sich nicht speichern: {reason}"),
    )
}

// ---- Downloads ----------------------------------------------------------------------------------

pub fn save_failed() -> String {
    t("Saving did not work", "Speichern hat nicht geklappt")
}
pub fn save_failed_detail(name: &str) -> String {
    tf(
        format!("{name} could not be saved to the Downloads folder."),
        format!("{name} ließ sich nicht im Ordner Downloads speichern."),
    )
}

// ---- Security modes -----------------------------------------------------------------------------

pub fn security_mode() -> String {
    t("Security Mode", "Sicherheitsmodus")
}
pub fn mode_name(mode: Mode) -> String {
    match mode {
        Mode::Standard => t("Standard", "Standard"),
        Mode::Offline => t("Offline", "Offline"),
        Mode::Enterprise => t("Enterprise", "Enterprise"),
    }
}
pub fn lock_now() -> String {
    t("Lock Now", "Jetzt sperren")
}
pub fn backup_workspace() -> String {
    t("Save Encrypted Backup …", "Verschlüsselte Sicherung anlegen …")
}
pub fn restore_workspace() -> String {
    t("Restore Encrypted Backup …", "Verschlüsselte Sicherung einspielen …")
}
pub fn switch_title() -> String {
    t("Restart Studio?", "Studio neu starten?")
}
pub fn restart() -> String {
    t("Restart", "Neu starten")
}

/// What a switch to `target` means, for the confirmation.
pub fn switch_detail(target: &str, from_enterprise: bool) -> String {
    let start = match target {
        "offline" => t(
            "Offline uses the same chats and files. Studio cannot reach the network: no model search, downloads or updates.",
            "Offline nutzt dieselben Chats und Dateien. Studio erreicht das Netzwerk nicht: keine Modellsuche, keine Downloads, keine Updates.",
        ),
        "enterprise" => t(
            "Enterprise has its own encrypted workspace. Your present chats and files stay in the regular folder and are not visible there.",
            "Enterprise hat einen eigenen verschlüsselten Arbeitsbereich. Deine jetzigen Chats und Dateien bleiben im normalen Ordner und sind dort nicht sichtbar.",
        ),
        "backup" => t(
            "Studio locks the workspace, asks for a folder and an administrator, and saves an encrypted copy.",
            "Studio sperrt den Arbeitsbereich, fragt nach einem Ordner und einem Administrator und legt eine verschlüsselte Kopie an.",
        ),
        "restore" => t(
            "Studio locks the workspace and replaces it with a backup of your choice. The present workspace is kept next to it.",
            "Studio sperrt den Arbeitsbereich und ersetzt ihn durch eine Sicherung deiner Wahl. Der jetzige Arbeitsbereich bleibt daneben erhalten.",
        ),
        _ => t(
            "Standard uses the regular folder and allows model search, downloads and updates when you start them.",
            "Standard nutzt den normalen Ordner und erlaubt Modellsuche, Downloads und Updates, wenn du sie startest.",
        ),
    };
    if from_enterprise && matches!(target, "standard" | "offline") {
        let leave = t(
            "Leaving Enterprise needs an administrator.",
            "Zum Verlassen von Enterprise ist ein Administrator nötig.",
        );
        return format!("{start} {leave}");
    }
    start
}
pub fn unsaved_work() -> String {
    t(
        "Something you made or typed is not saved yet, for example layers, a timeline, a recording or a form you have open. It will be lost.",
        "Etwas, das du gemacht oder eingegeben hast, ist noch nicht gesichert, zum Beispiel Ebenen, eine Timeline, eine Aufnahme oder ein offenes Formular. Es geht verloren.",
    )
}

/// Why Enterprise stopped something. `name`: an event of the page or "print". For a script that knows both languages.
pub fn blocked(name: &str, lang: Lang) -> &'static str {
    let (en, de) = match name {
        "copy" => (
            "Copying is off in Enterprise, so that nothing leaves the encrypted workspace. Pasting works.",
            "Kopieren ist in Enterprise aus, damit nichts den verschlüsselten Arbeitsbereich verlässt. Einfügen geht.",
        ),
        "print" => ("Printing is off in Enterprise.", "Drucken ist in Enterprise aus."),
        "drop" => (
            "Dropping files is off in Enterprise. Use the button for choosing a file.",
            "Dateien ablegen ist in Enterprise aus. Nimm den Knopf zum Auswählen einer Datei.",
        ),
        "dragstart" => ("Dragging is off in Enterprise.", "Ziehen ist in Enterprise aus."),
        "contextmenu" => (
            "The context menu is off in Enterprise. You can paste with Ctrl+V.",
            "Das Kontextmenü ist in Enterprise aus. Einfügen geht mit Strg+V.",
        ),
        _ => ("", ""),
    };
    match lang {
        Lang::En => en,
        Lang::De => de,
    }
}
pub fn saved_in_workspace(name: &str) -> String {
    tf(
        format!("Saved in the encrypted workspace, in the folder Downloads: {name}"),
        format!("Im verschlüsselten Arbeitsbereich gespeichert, im Ordner Downloads: {name}"),
    )
}

// The server ended while the window was open
pub fn ended_title() -> String {
    t("Cloudfree Studio has stopped", "Cloudfree Studio wurde beendet")
}
/// Codes 76 and 77: `STOP_NETWORK` and `STOP_CHECK` in enterprise.py.
pub fn server_ended(code: Option<i32>) -> String {
    match code {
        Some(76) => t(
            "Studio stopped itself: one of its programs had a connection outside this computer. That program was ended at once and the event is in the security log. Tell your IT before you go on.",
            "Studio hat sich selbst beendet: Eines seiner Programme hatte eine Verbindung nach außerhalb dieses Computers. Es wurde sofort beendet, der Vorfall steht im Sicherheitsprotokoll. Sag deiner IT Bescheid, bevor du weiterarbeitest.",
        ),
        Some(77) => t(
            "Studio stopped itself because it could not check its network connections several times in a row. Try again. If it happens again, tell your IT.",
            "Studio hat sich selbst beendet, weil es seine Netzverbindungen mehrmals hintereinander nicht prüfen konnte. Versuche es erneut. Passiert es wieder, sag deiner IT Bescheid.",
        ),
        _ => {
            let code = code.map(|c| c.to_string()).unwrap_or_else(|| "–".to_string());
            tf(
                format!("Cloudfree Studio stopped unexpectedly (code {code}). Chats and files that were saved are kept."),
                format!("Cloudfree Studio hat sich unerwartet beendet (Code {code}). Gespeicherte Chats und Dateien sind erhalten."),
            )
        }
    }
}

// ---- Dialogs of the mode supervisor (dialog.rs) -------------------------------------------------

pub fn passphrase() -> String {
    t("Passphrase", "Passphrase")
}
pub fn unlock() -> String {
    t("Unlock", "Entsperren")
}
pub fn unlock_title() -> String {
    t("Unlock the encrypted workspace", "Verschlüsselten Arbeitsbereich entsperren")
}
pub fn unlock_detail() -> String {
    t(
        "Enter the passphrase of your Enterprise workspace.",
        "Gib die Passphrase deines Enterprise-Arbeitsbereichs ein.",
    )
}
pub fn unlock_wrong() -> String {
    t(
        "That passphrase is not correct. After three wrong entries Studio pauses for a while.",
        "Diese Passphrase stimmt nicht. Nach drei falschen Eingaben macht Studio eine Pause.",
    )
}
pub fn create_title() -> String {
    t("Create your encrypted workspace", "Verschlüsselten Arbeitsbereich anlegen")
}
pub fn create_detail() -> String {
    t(
        "Enterprise keeps its chats and files in an encrypted workspace. Without the passphrase nobody can open it, and nobody can reset it. Keep it in a safe place.",
        "Enterprise speichert Chats und Dateien in einem verschlüsselten Arbeitsbereich. Ohne die Passphrase kann ihn niemand öffnen, und niemand kann sie zurücksetzen. Bewahre sie sicher auf.",
    )
}
pub fn create_workspace() -> String {
    t("Create", "Anlegen")
}
pub fn passphrase_new() -> String {
    t("New passphrase", "Neue Passphrase")
}
pub fn passphrase_repeat() -> String {
    t("Repeat passphrase", "Passphrase wiederholen")
}
/// `count` is a number or the placeholder the page fills in.
pub fn passphrase_short(count: &str) -> String {
    tf(
        format!("At least 16 characters. A few unrelated words work well. ({count} of 16)"),
        format!("Mindestens 16 Zeichen. Gut sind mehrere Wörter ohne Zusammenhang. ({count} von 16)"),
    )
}
pub fn passphrase_repeat_hint() -> String {
    t("Enter the passphrase again.", "Gib die Passphrase noch einmal ein.")
}
pub fn passphrase_mismatch() -> String {
    t("The two entries differ.", "Die beiden Eingaben unterscheiden sich.")
}
pub fn passphrase_ready() -> String {
    t("Both entries match.", "Beide Eingaben stimmen überein.")
}
pub fn locked_title() -> String {
    t("Too many wrong passphrases", "Zu viele falsche Passphrasen")
}
/// `time` is "2:05" or the placeholder the page fills in.
pub fn locked_detail(time: &str) -> String {
    tf(
        format!("You can try again in {time} minutes."),
        format!("Du kannst es in {time} Minuten wieder versuchen."),
    )
}
pub fn locked_over() -> String {
    t("You can try again now.", "Du kannst es jetzt wieder versuchen.")
}
pub fn continue_button() -> String {
    t("Continue", "Weiter")
}
pub fn choose_mode_title() -> String {
    t("Which security mode should Studio use?", "Welchen Sicherheitsmodus soll Studio nutzen?")
}
pub fn choose_mode_detail() -> String {
    t(
        "The saved mode could not be read. Your chats and files are not affected.",
        "Der gespeicherte Modus war nicht lesbar. Deine Chats und Dateien sind davon nicht betroffen.",
    )
}
pub fn backup_folder() -> String {
    t("Where should the encrypted backup go?", "Wohin soll die verschlüsselte Sicherung?")
}
pub fn backup_folder_detail() -> String {
    t(
        "Choose a folder. Studio saves an encrypted copy of the workspace there.",
        "Wähle einen Ordner. Studio legt dort eine verschlüsselte Kopie des Arbeitsbereichs an.",
    )
}
pub fn restore_title() -> String {
    t("Which backup should Studio restore?", "Welche Sicherung soll Studio einspielen?")
}
/// `suffix`: ".gocryptfs" (a folder, Linux) or ".vhdx" (a file, Windows)
pub fn restore_detail(suffix: &str, folder: bool) -> String {
    if folder {
        tf(
            format!("Choose the folder of an encrypted backup. Its name ends in {suffix}."),
            format!("Wähle den Ordner einer verschlüsselten Sicherung. Sein Name endet auf {suffix}."),
        )
    } else {
        tf(
            format!("Choose the file of an encrypted backup. Its name ends in {suffix}."),
            format!("Wähle die Datei einer verschlüsselten Sicherung. Ihr Name endet auf {suffix}."),
        )
    }
}
pub fn choose_backup_button() -> String {
    t("Choose Backup …", "Sicherung wählen …")
}
pub fn restore_backup() -> String {
    t("Restore Backup …", "Sicherung einspielen …")
}
pub fn start_again() -> String {
    t("Start Again", "Neu starten")
}
pub fn volume_busy_title() -> String {
    t("The encrypted workspace is still in use", "Der verschlüsselte Arbeitsbereich wird noch benutzt")
}
pub fn volume_busy_detail() -> String {
    t(
        "Close other programs that show files from it, then try again. Studio stays closed until the workspace is closed.",
        "Schließe andere Programme, die Dateien daraus zeigen, und versuche es dann erneut. Studio bleibt zu, bis der Arbeitsbereich geschlossen ist.",
    )
}
pub fn volume_busy_locked(seconds: u64) -> String {
    tf(
        format!("Close other programs that show files from it. Studio locked the workspace, so it closes it by force in {seconds} seconds. Unsaved changes in other programs would be lost."),
        format!("Schließe andere Programme, die Dateien daraus zeigen. Studio hat den Arbeitsbereich gesperrt und schließt ihn deshalb in {seconds} Sekunden zwangsweise. Ungesicherte Änderungen in anderen Programmen gingen dabei verloren."),
    )
}
pub fn close_anyway() -> String {
    t("Close Anyway", "Trotzdem schließen")
}
pub fn leave_title() -> String {
    t("The encrypted workspace stays closed", "Der verschlüsselte Arbeitsbereich bleibt geschlossen")
}
pub fn leave_detail() -> String {
    t(
        "You can go on in Standard with your regular chats and files. That needs an administrator. The encrypted workspace is kept as it is and opens only with its passphrase.",
        "Du kannst in Standard mit deinen normalen Chats und Dateien weiterarbeiten. Dafür ist ein Administrator nötig. Der verschlüsselte Arbeitsbereich bleibt unverändert und öffnet sich nur mit seiner Passphrase.",
    )
}
pub fn leave_standard() -> String {
    t("Open Standard …", "Standard öffnen …")
}
pub fn damaged_title() -> String {
    t(
        "The encrypted workspace could not be opened",
        "Der verschlüsselte Arbeitsbereich ließ sich nicht öffnen",
    )
}
pub fn damaged_detail(reason: &str) -> String {
    tf(
        format!("The passphrase is not the cause. The system reports: {reason}"),
        format!("An der Passphrase liegt es nicht. Das System meldet: {reason}"),
    )
}
pub fn crashed_title() -> String {
    t("Studio closed unexpectedly", "Studio wurde unerwartet beendet")
}
pub fn crashed_detail(code: &str) -> String {
    tf(
        format!("Your saved chats and files are not affected. (Code {code})"),
        format!("Deine gespeicherten Chats und Dateien sind nicht betroffen. (Code {code})"),
    )
}

/// A notice of the supervisor.
#[derive(Clone, PartialEq, Eq, Debug)]
pub struct Notice {
    pub title: String,
    pub detail: String,
    pub error: bool,
}

/// The texts for `Problem` and `notice` in `scripts/studio_modes.py`, `modes_linux.py` and `modes_windows.py`, by key.
/// The keys of the Mac app are in `mac-app/Sources/L10n.swift`; the last five exist only here.
pub fn problem(key: &str, detail: &str) -> Notice {
    let policy = || {
        t(
            "The security policy of your organization cannot be used",
            "Die Sicherheitsrichtlinie deiner Organisation ist nicht verwendbar",
        )
    };
    let contact = t("Please contact your IT department.", "Bitte wende dich an deine IT-Abteilung.");
    let (title, text, error) = match key {
        "running" => (
            t("Studio is already running", "Studio läuft bereits"),
            t(
                "Close the other window or a waiting passphrase dialog first.",
                "Schließe zuerst das andere Fenster oder einen wartenden Passphrasen-Dialog.",
            ),
            false,
        ),
        "signature" => (
            t("The app was changed or is incomplete", "Die App wurde verändert oder ist unvollständig"),
            tf(
                format!("Studio does not start in this state. Install the app again. {detail}"),
                format!("In diesem Zustand startet Studio nicht. Installiere die App neu. {detail}"),
            ),
            true,
        ),
        "folder" => (
            t("A Studio folder has unsafe permissions", "Ein Studio-Ordner hat unsichere Zugriffsrechte"),
            tf(
                format!("Only your account may access it, and it must not be a link: {detail}"),
                format!("Nur dein Benutzerkonto darf darauf zugreifen, und er darf kein Verweis sein: {detail}"),
            ),
            true,
        ),
        "biometrics" => (
            t("A fingerprint or face check is required", "Eine Prüfung per Fingerabdruck oder Gesicht ist erforderlich"),
            tf(
                format!("The policy of your organization asks for it (“biometrics”). Studio offers it only on the Mac. {contact}"),
                format!("Die Richtlinie deiner Organisation verlangt sie („biometrics“). Studio bietet sie nur auf dem Mac. {contact}"),
            ),
            true,
        ),
        "create" => (
            t(
                "The encrypted workspace could not be created",
                "Der verschlüsselte Arbeitsbereich konnte nicht angelegt werden",
            ),
            detail.to_string(),
            true,
        ),
        // `ask("damaged")` has a dialog of its own; as a notice it comes when a restore fails half way
        "damaged" => (damaged_title(), damaged_detail(detail), true),
        "crashed" => (crashed_title(), crashed_detail(detail), true),
        "volume" => (
            t("The encrypted workspace is still open", "Der verschlüsselte Arbeitsbereich ist noch geöffnet"),
            tf(
                format!("Shut down or restart the computer before you leave it. That closes the workspace: {detail}"),
                format!("Fahre den Computer herunter oder starte ihn neu, bevor du ihn verlässt. Das schließt den Arbeitsbereich: {detail}"),
            ),
            true,
        ),
        "policy_owner" => (
            policy(),
            tf(
                format!("The file or one of its folders does not belong to the system or can be changed by others. {contact} ({detail})"),
                format!("Die Datei oder einer ihrer Ordner gehört nicht dem System oder ist für andere änderbar. {contact} ({detail})"),
            ),
            true,
        ),
        "policy_json" => (
            policy(),
            tf(
                format!("The file is not valid JSON. {contact} ({detail})"),
                format!("Die Datei ist kein gültiges JSON. {contact} ({detail})"),
            ),
            true,
        ),
        "policy_value" => (
            policy(),
            tf(
                format!("This entry is not valid: {detail}. {contact}"),
                format!("Dieser Eintrag ist ungültig: {detail}. {contact}"),
            ),
            true,
        ),
        "policy_unknown" => (
            policy(),
            tf(
                format!("Studio does not know this entry, perhaps because of a typing error: {detail}. {contact}"),
                format!("Diesen Eintrag kennt Studio nicht, vielleicht wegen eines Tippfehlers: {detail}. {contact}"),
            ),
            true,
        ),
        "policy_needs" => (
            policy(),
            tf(
                format!("In “tools”, these two belong together, but the second one is missing: {detail}. {contact}"),
                format!("Unter „tools“ gehören diese beiden zusammen, aber der zweite Eintrag fehlt: {detail}. {contact}"),
            ),
            true,
        ),
        "policy_downloads" => (
            policy(),
            tf(
                format!("“downloads” names models that are missing in “models”: {detail}. {contact}"),
                format!("„downloads“ nennt Modelle, die unter „models“ fehlen: {detail}. {contact}"),
            ),
            true,
        ),
        "unknown_models" => (
            t("Some approved models are not available", "Einige freigegebene Modelle sind nicht verfügbar"),
            tf(
                format!("This version does not offer: {detail}. Everything else works."),
                format!("Diese Version bietet sie nicht an: {detail}. Alles andere funktioniert."),
            ),
            false,
        ),
        "needs_engine" => (
            t("Some approved models cannot run", "Einige freigegebene Modelle können nicht laufen"),
            tf(
                format!("The policy leaves out the engine they need. Your IT can add: {detail}"),
                format!("In der Richtlinie fehlt die Engine, die sie brauchen. Deine IT kann ergänzen: {detail}"),
            ),
            false,
        ),
        "high_ignores" => (
            t(
                "Part of the security policy has no effect",
                "Ein Teil der Sicherheitsrichtlinie bleibt ohne Wirkung",
            ),
            tf(
                format!("The profile “high” always blocks downloads and tools, so these entries are ignored: {detail}"),
                format!("Das Profil „high“ sperrt Downloads und Werkzeuge immer. Diese Einträge werden deshalb ignoriert: {detail}"),
            ),
            false,
        ),
        "pinned" => (
            t("Your organization requires the Enterprise mode", "Deine Organisation verlangt den Enterprise-Modus"),
            contact,
            false,
        ),
        "space" => (
            t("Not enough free space", "Nicht genug freier Speicher"),
            tf(
                format!("Nothing was changed. Free some space or choose another place: {detail}"),
                format!("Es wurde nichts verändert. Schaffe Platz oder wähle einen anderen Ort: {detail}"),
            ),
            true,
        ),
        "copy" => (
            t("The copy failed", "Die Kopie ist fehlgeschlagen"),
            tf(
                format!("The unfinished copy was removed and your workspace is unchanged. ({detail})"),
                format!("Die unfertige Kopie wurde entfernt, dein Arbeitsbereich ist unverändert. ({detail})"),
            ),
            true,
        ),
        "backup_invalid" => (
            t("This is not a Studio backup", "Das ist keine Studio-Sicherung"),
            detail.to_string(),
            true,
        ),
        "backup_changed" => (
            t("The backup was changed after it was made", "Die Sicherung wurde nachträglich verändert"),
            tf(
                format!("Its checksum does not match, so Studio did not use it. Your workspace is unchanged. ({detail})"),
                format!("Die Prüfsumme stimmt nicht, deshalb wurde sie nicht verwendet. Dein Arbeitsbereich ist unverändert. ({detail})"),
            ),
            true,
        ),
        "backup_expired" => (
            t(
                "This backup is older than your organization allows",
                "Diese Sicherung ist älter, als deine Organisation erlaubt",
            ),
            tf(
                format!("Workspaces are kept for {detail} days. This one would be removed at the next start, so Studio did not use it. Your workspace is unchanged."),
                format!("Arbeitsbereiche werden {detail} Tage aufbewahrt. Dieser würde beim nächsten Start entfernt, deshalb wurde er nicht verwendet. Dein Arbeitsbereich ist unverändert."),
            ),
            true,
        ),
        "backup_done" => (
            t("Backup saved", "Sicherung angelegt"),
            tf(
                format!("It opens only with your present passphrase. Keep the .sha256 file next to it. {detail}"),
                format!("Sie lässt sich nur mit deiner jetzigen Passphrase öffnen. Lass die .sha256-Datei daneben liegen. {detail}"),
            ),
            false,
        ),
        "restore_done" if detail.is_empty() => (
            t("Backup restored", "Sicherung eingespielt"),
            t(
                "Unlock it with the passphrase of the backup.",
                "Entsperre sie mit der Passphrase der Sicherung.",
            ),
            false,
        ),
        "restore_done" => (
            t("Backup restored", "Sicherung eingespielt"),
            tf(
                format!("Unlock it with the passphrase of the backup. The replaced workspace is still there: {detail}"),
                format!("Entsperre sie mit der Passphrase der Sicherung. Der ersetzte Arbeitsbereich ist noch da: {detail}"),
            ),
            false,
        ),
        "expires" => {
            let (en, de) = match detail.trim().parse::<u32>().unwrap_or(0) {
                0 => ("in less than a day".to_string(), "in weniger als einem Tag".to_string()),
                1 => ("in 1 day".to_string(), "in 1 Tag".to_string()),
                n => (format!("in {n} days"), format!("in {n} Tagen")),
            };
            (
                tf(
                    format!("Your encrypted workspace expires {en}"),
                    format!("Dein verschlüsselter Arbeitsbereich läuft {de} ab"),
                ),
                tf(
                    format!("Your organization limits how long it is kept. After that Studio moves the whole workspace to {}. Save what you still need.", trash_en()),
                    "Deine Organisation begrenzt die Aufbewahrung. Danach legt Studio den ganzen Arbeitsbereich in den Papierkorb. Sichere, was du noch brauchst.".to_string(),
                ),
                false,
            )
        }
        "expired" => (
            t("Your encrypted workspace has expired", "Dein verschlüsselter Arbeitsbereich ist abgelaufen"),
            tf(
                format!("After {detail} days Studio moved it to {}, still encrypted. You can now create a new one.", trash_en()),
                format!("Nach {detail} Tagen hat Studio ihn in den Papierkorb gelegt, weiterhin verschlüsselt. Du kannst jetzt einen neuen anlegen."),
            ),
            false,
        ),
        "namespace" => (
            t("Linux does not allow the network lock", "Linux erlaubt die Netzwerksperre nicht"),
            tf(
                format!("Offline and Enterprise start only with it. On Ubuntu 24.04 or later, install Studio from the .deb package: it brings the permission (an AppArmor profile). Otherwise ask your IT. {detail}"),
                format!("Offline und Enterprise starten nur mit ihr. Installiere Studio unter Ubuntu ab 24.04 aus dem .deb-Paket: Es bringt die Erlaubnis mit (ein AppArmor-Profil). Sonst frag deine IT. {detail}"),
            ),
            true,
        ),
        "gocryptfs" => (
            t("The program gocryptfs is missing", "Das Programm gocryptfs fehlt"),
            tf(
                format!("Enterprise encrypts its workspace with it. Install the package gocryptfs with your package manager or ask your IT. Then start Studio again. {detail}"),
                format!("Enterprise verschlüsselt damit seinen Arbeitsbereich. Installiere das Paket gocryptfs über die Paketverwaltung oder frag deine IT. Starte Studio dann neu. {detail}"),
            ),
            true,
        ),
        "bitlocker" => (
            t(
                "This Windows edition cannot create the encrypted workspace",
                "Diese Windows-Edition kann den verschlüsselten Arbeitsbereich nicht anlegen",
            ),
            tf(
                format!("Enterprise needs BitLocker, which is part of Windows Pro, Enterprise and Education. Offline works on every edition. {detail}"),
                format!("Enterprise braucht BitLocker. Das gehört zu Windows Pro, Enterprise und Education. Offline läuft auf jeder Edition. {detail}"),
            ),
            true,
        ),
        "appcontainer" => (
            t("Windows refused the network lock", "Windows hat die Netzwerksperre abgelehnt"),
            tf(
                format!("Offline and Enterprise start only with it, so Studio stays closed. Restart the computer and try again. If it happens again, tell your IT. {detail}"),
                format!("Offline und Enterprise starten nur mit ihr, deshalb bleibt Studio zu. Starte den Computer neu und versuche es erneut. Passiert es wieder, sag deiner IT Bescheid. {detail}"),
            ),
            true,
        ),
        "setup" => (
            t(
                "Setting up the encrypted workspace needs an administrator",
                "Zum Einrichten des verschlüsselten Arbeitsbereichs ist ein Administrator nötig",
            ),
            tf(
                format!("This is needed only once. Nothing was created. Start Studio again and approve the request, or ask your IT. {detail}"),
                format!("Das ist nur einmal nötig. Es wurde nichts angelegt. Starte Studio neu und stimme der Nachfrage zu, oder frag deine IT. {detail}"),
            ),
            true,
        ),
        "program" => (
            t("Enterprise needs another installation", "Enterprise braucht eine andere Installation"),
            tf(
                format!("Studio was installed for one person or in a folder that others may change. Programs could then change the part that an administrator starts. Uninstall it and install the .msi file in the suggested folder, or ask your IT. Your data stays. {detail}"),
                format!("Studio wurde nur für eine Person installiert oder in einem Ordner, den andere ändern dürfen. Programme könnten dann den Teil verändern, den ein Administrator startet. Deinstalliere es und installiere die .msi-Datei im vorgeschlagenen Ordner, oder frag deine IT. Deine Daten bleiben. {detail}"),
            ),
            true,
        ),
        "account" => (
            t(
                "This workspace belongs to another Windows account",
                "Dieser Arbeitsbereich gehört zu einem anderen Windows-Konto",
            ),
            t(
                "Studio opens it only under the account that created it. An administrator can unlock the file in Windows with its passphrase and copy the data. If you restored a backup, the workspace it replaced is still there: your IT can put it back.",
                "Studio öffnet ihn nur unter dem Konto, das ihn angelegt hat. Ein Administrator kann die Datei in Windows mit der Passphrase entsperren und die Daten kopieren. Wenn du eine Sicherung zurückgeholt hast, ist der ersetzte Arbeitsbereich noch da: Deine IT kann ihn wieder einsetzen.",
            )
            .to_string(),
            true,
        ),
        // the app itself could not start the supervisor
        "supervisor" => (
            t("Studio could not start", "Studio konnte nicht starten"),
            tf(
                format!("The part that watches over the security modes did not start, so Studio stays closed. Install the app again if it happens again. ({detail})"),
                format!("Der Teil, der über die Sicherheitsmodi wacht, ist nicht gestartet. Deshalb bleibt Studio zu. Installiere die App neu, wenn es wieder passiert. ({detail})"),
            ),
            true,
        ),
        _ => (t("Studio stopped", "Studio wurde beendet"), format!("{key} {detail}"), true),
    };
    Notice { title, detail: text.trim().to_string(), error }
}

fn trash_en() -> &'static str {
    if cfg!(windows) {
        "the Recycle Bin"
    } else {
        "the trash"
    }
}

// ---- Recovery screen (the server did not start) -------------------------------------------------

pub fn recovery_title() -> String {
    t("Cloudfree Studio did not start", "Cloudfree Studio ist nicht gestartet")
}
pub fn what_failed() -> String {
    t("What failed", "Was schiefging")
}
pub fn log_empty() -> String {
    t("The log is empty.", "Das Protokoll ist leer.")
}
pub fn open_log_folder() -> String {
    t("Open Log Folder", "Protokollordner öffnen")
}
pub fn run_diagnostics() -> String {
    t("Run Diagnostics", "Diagnose ausführen")
}
pub fn copy_details() -> String {
    t("Copy Details", "Details kopieren")
}
pub fn diagnostics_title() -> String {
    t("Diagnostics", "Diagnose")
}
pub fn diagnostics_running() -> String {
    t("Running diagnostics …", "Diagnose läuft …")
}
pub fn details_copied() -> String {
    t("Details copied to the clipboard.", "Details in die Zwischenablage kopiert.")
}
pub fn copy_failed() -> String {
    t(
        "Copying did not work. The details are shown below: select them and copy them yourself.",
        "Kopieren hat nicht geklappt. Die Details stehen unten: markiere sie und kopiere sie selbst.",
    )
}
pub fn details_label() -> String {
    t("Details for a bug report", "Details für eine Fehlermeldung")
}
pub fn check_ok() -> String {
    t("OK", "OK")
}
pub fn check_problem() -> String {
    t("Problem", "Problem")
}
pub fn diagnostics_from_server(port: u16) -> String {
    tf(
        format!("Reported by the Cloudfree Studio that answers on port {port}:"),
        format!("Vom Cloudfree Studio gemeldet, das auf Port {port} antwortet:"),
    )
}
pub fn diagnostics_local() -> String {
    t(
        "Checks on this computer (no Cloudfree Studio answers):",
        "Prüfungen auf diesem Computer (kein Cloudfree Studio antwortet):",
    )
}
pub fn diagnostics_done(problems: usize) -> String {
    match problems {
        0 => t("Diagnostics finished: no problem found.", "Diagnose fertig: kein Problem gefunden."),
        1 => t("Diagnostics finished: 1 problem found.", "Diagnose fertig: 1 Problem gefunden."),
        n => tf(
            format!("Diagnostics finished: {n} problems found."),
            format!("Diagnose fertig: {n} Probleme gefunden."),
        ),
    }
}

// Local checks
pub fn port_label(port: u16) -> String {
    tf(format!("Port {port}"), format!("Port {port}"))
}
pub fn port_free() -> String {
    t("free", "frei")
}
pub fn port_studio() -> String {
    t(
        "Cloudfree Studio already answers there; Try Again connects to it.",
        "Dort antwortet schon Cloudfree Studio; Erneut versuchen verbindet sich damit.",
    )
}
pub fn port_other_short() -> String {
    t(
        "used by another program: quit it or choose another port (STUDIO_PORT)",
        "von einem anderen Programm belegt: beende es oder wähle einen anderen Port (STUDIO_PORT)",
    )
}
pub fn repo_label() -> String {
    t("Studio folder", "Studio-Ordner")
}
pub fn repo_not_chosen() -> String {
    t("not chosen yet", "noch nicht gewählt")
}
pub fn missing(path: &str) -> String {
    tf(format!("missing: {path}"), format!("fehlt: {path}"))
}
pub fn start_script_label(script: &str) -> String {
    tf(format!("Start script ({script})"), format!("Startskript ({script})"))
}
pub fn present() -> String {
    t("present", "vorhanden")
}
pub fn uv_label() -> String {
    t("uv (Python tool)", "uv (Python-Werkzeug)")
}
pub fn found_at(path: &str) -> String {
    tf(format!("found: {path}"), format!("gefunden: {path}"))
}
pub fn uv_missing() -> String {
    t(
        "not found on the PATH the app uses: install uv (see docs/INSTALL.md)",
        "nicht im PATH der App gefunden: uv installieren (siehe docs/INSTALL.md)",
    )
}
pub fn venv_label() -> String {
    t("Python environment (server/.venv)", "Python-Umgebung (server/.venv)")
}
pub fn venv_missing(setup: &str) -> String {
    tf(format!("missing: run {setup}"), format!("fehlt: {setup} ausführen"))
}
pub fn web_build_label() -> String {
    t("Interface build", "Gebaute Oberfläche")
}
pub fn web_build_missing(script: &str) -> String {
    tf(
        format!("missing: {script} builds it at the next start (needs Node.js and npm)"),
        format!("fehlt: {script} baut sie beim nächsten Start (braucht Node.js und npm)"),
    )
}
pub fn home_label() -> String {
    t("Data folder (STUDIO_HOME)", "Datenordner (STUDIO_HOME)")
}
pub fn writable() -> String {
    t("writable", "beschreibbar")
}
pub fn not_writable() -> String {
    t("not writable", "nicht beschreibbar")
}
pub fn created_at_start() -> String {
    t("does not exist yet; it is created at the start", "existiert noch nicht; wird beim Start angelegt")
}
pub fn disk_label() -> String {
    t("Free disk space", "Freier Speicherplatz")
}
pub fn disk_free(text: &str) -> String {
    tf(format!("{text} free"), format!("{text} frei"))
}
pub fn disk_low(text: &str) -> String {
    tf(
        format!("only {text} free (at least 1 GB needed)"),
        format!("nur {text} frei (mindestens 1 GB nötig)"),
    )
}
pub fn unknown() -> String {
    t("unknown", "unbekannt")
}
pub fn server_answers(port: u16) -> String {
    tf(format!("Studio answers on port {port}"), format!("Studio antwortet auf Port {port}"))
}
pub fn recent_errors() -> String {
    t("Recent errors", "Letzte Fehler")
}

// Copy Details
pub fn details_header() -> String {
    t("Cloudfree Studio: details for a bug report", "Cloudfree Studio: Details für eine Fehlermeldung")
}
pub fn details_app() -> String {
    t("App", "App")
}
pub fn details_system() -> String {
    t("System", "System")
}
pub fn details_processor() -> String {
    t("Processor", "Prozessor")
}
pub fn details_log() -> String {
    t("Log (last 40 lines)", "Protokoll (letzte 40 Zeilen)")
}
pub fn details_no_failure() -> String {
    t("(no start failure)", "(kein Startfehler)")
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_locales() {
        assert_eq!(Lang::parse("de-DE"), Some(Lang::De));
        assert_eq!(Lang::parse("de_DE.UTF-8"), Some(Lang::De));
        assert_eq!(Lang::parse("en_US"), Some(Lang::En));
        assert_eq!(Lang::parse("fr"), None);
        assert_eq!(Lang::parse(""), None);
    }

    /// Every key that the Python side raises (`Problem(...)`, `notice(...)`) and the ones of the app itself.
    #[test]
    fn every_problem_has_a_text() {
        const KEYS: [&str; 34] = [
            "running", "signature", "folder", "biometrics", "create", "damaged", "crashed", "volume", "policy_owner",
            "policy_json", "policy_value", "policy_unknown", "policy_needs", "policy_downloads", "unknown_models",
            "needs_engine", "high_ignores", "pinned", "space", "copy", "backup_invalid", "backup_changed",
            "backup_expired", "backup_done", "restore_done", "expires", "expired", "namespace", "gocryptfs", "bitlocker",
            "appcontainer", "setup", "program", "account",
        ];
        let unknown = problem("something new", "7").title;
        for key in KEYS {
            let notice = problem(key, "7");
            assert_ne!(notice.title, unknown, "{key}");
            assert!(!notice.detail.is_empty(), "{key}");
        }
        assert_eq!(problem("something new", "7").detail, "something new 7");
        assert!(problem("expires", "0").title.contains(if current() == Lang::De { "weniger" } else { "less" }));
    }
}
