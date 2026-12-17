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
pub fn unreachable() -> String {
    t("Cloudfree Studio is not reachable", "Cloudfree Studio ist nicht erreichbar")
}
pub fn try_again() -> String {
    t("Try Again", "Erneut versuchen")
}
pub fn open_log() -> String {
    t("Open Log", "Protokoll öffnen")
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
