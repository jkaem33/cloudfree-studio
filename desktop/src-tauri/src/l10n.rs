//! Every text the desktop shell shows, in English (default) and German.
//!
//! The wording follows `mac-app/Sources/L10n.swift` wherever the same text exists there.
//! Where the language comes from, strongest first:
//! 1. `CLOUDFREE_LANG=en|de` (test switch, only at start),
//! 2. the Studio setting `language` from `GET /api/status` (on start and every status poll),
//! 3. the last language seen (`state.json` in the app config folder),
//! 4. the language of the operating system (German if it is German, else English).

use std::sync::atomic::{AtomicU8, Ordering};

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
pub fn busy_description(llm_state: &str, model: Option<&str>, image_running: bool, jobs_waiting: u64) -> Option<String> {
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
}
