//! The dialogs of the mode supervisor (`scripts/studio_modes.py`), which has no window of its own.
//!
//! `cloudfree-studio --studio-dialog <kind> [details]` shows one dialog, writes the answer to stdout and ends with
//! 0 (answered), 2 (cancelled) or 1 (unknown kind). A passphrase goes from the page through one command to that pipe
//! and nowhere else: it is never logged, stored or put into an error text.
//! The counterpart on the Mac: `mac-app/Sources/ModeDialog.swift`.
//!
//! The page (`ui/dialog.html`) has no texts of its own. Kinds, texts and what counts as an answer are in here.

use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

use serde_json::{json, Value};
use tauri::{AppHandle, LogicalSize, Manager, RunEvent, Webview, WebviewUrl, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_dialog::DialogExt;

use crate::channel;
use crate::l10n;
use crate::modes::Mode;

pub const DIALOG: &str = "dialog";
const WIDTH: f64 = 520.0;
/// The shortest passphrase for a new workspace, as in `studio_modes.unlock`.
const SHORTEST: usize = 16;
/// A backup of the workspace: a folder on Linux, one file on Windows (`BACKUP_SUFFIX` in `modes_*.py`).
const BACKUP_SUFFIX: &str = if cfg!(windows) { ".vhdx" } else { ".gocryptfs" };
const BACKUP_IS_FOLDER: bool = !cfg!(windows);

#[derive(Clone, PartialEq, Eq, Debug)]
pub enum Kind {
    Unlock { wrong: bool },
    Create,
    Wait { seconds: u64 },
    Choose,
    Folder,
    Archive,
    /// With a limit the workspace closes by force when the time is up: after a lock nobody may be there to answer.
    Volume { limit: u64 },
    Leave,
    Damaged { reason: String },
    Crashed { code: String },
    Notice { key: String, detail: String },
}

impl Kind {
    pub fn parse(kind: &str, details: &[String]) -> Option<Kind> {
        let first = details.first().cloned().unwrap_or_default();
        Some(match kind {
            "unlock" => Kind::Unlock { wrong: first == "wrong" },
            "create" => Kind::Create,
            "wait" => Kind::Wait { seconds: first.parse().unwrap_or(60) },
            "choose" => Kind::Choose,
            "folder" => Kind::Folder,
            "archive" => Kind::Archive,
            "volume" => Kind::Volume { limit: first.parse().unwrap_or(0) },
            "leave" => Kind::Leave,
            "damaged" => Kind::Damaged { reason: details.last().cloned().unwrap_or_default() },
            "crashed" => Kind::Crashed { code: first },
            "notice" => Kind::Notice { key: first, detail: details.get(1).cloned().unwrap_or_default() },
            _ => return None,
        })
    }

    /// Is this one of the answers the supervisor expects? Everything else from the page is refused.
    pub fn accepts(&self, answer: &str) -> bool {
        if answer.contains(['\n', '\r', '\0']) {
            return false; // the supervisor reads one line
        }
        match self {
            Kind::Unlock { .. } => !answer.is_empty(),
            Kind::Create => answer.chars().count() >= SHORTEST,
            Kind::Wait { .. } => answer == "ok",
            Kind::Choose => Mode::parse(answer).is_some(),
            // these two come from the file dialog of the system, never from the page
            Kind::Folder | Kind::Archive => false,
            Kind::Volume { .. } => matches!(answer, "retry" | "force"),
            Kind::Leave => matches!(answer, "retry" | "standard"),
            Kind::Damaged { .. } => matches!(answer, "retry" | "restore"),
            Kind::Crashed { .. } => answer == "restart",
            Kind::Notice { .. } => answer == "ok",
        }
    }
}

fn button(text: String, value: &str) -> Value {
    json!({ "text": text, "value": value })
}

/// Everything the page shows. `buttons`: the first one is the default (Return). `cancel`: the text of the button that
/// ends without an answer (Escape), or null.
fn view(kind: &Kind) -> Value {
    let mut form = Value::Null;
    let quit = Some(l10n::quit());
    let (tone, title, detail, buttons, cancel) = match kind {
        Kind::Unlock { wrong } => {
            form = json!({ "type": "unlock", "label": l10n::passphrase(), "wrong": wrong });
            (
                if *wrong { "warning" } else { "key" },
                l10n::unlock_title(),
                if *wrong { l10n::unlock_wrong() } else { l10n::unlock_detail() },
                vec![button(l10n::unlock(), "")],
                Some(l10n::cancel()),
            )
        }
        Kind::Create => {
            form = json!({
                "type": "create",
                "label": l10n::passphrase_new(),
                "repeat": l10n::passphrase_repeat(),
                "shortest": SHORTEST,
                "short": l10n::passphrase_short("{count}"),
                "again": l10n::passphrase_repeat_hint(),
                "mismatch": l10n::passphrase_mismatch(),
                "ready": l10n::passphrase_ready(),
            });
            (
                "key",
                l10n::create_title(),
                l10n::create_detail(),
                vec![button(l10n::create_workspace(), "")],
                Some(l10n::cancel()),
            )
        }
        Kind::Wait { seconds } => {
            form = json!({
                "type": "wait",
                "seconds": seconds,
                "left": l10n::locked_detail("{time}"),
                "over": l10n::locked_over(),
            });
            ("warning", l10n::locked_title(), String::new(), vec![button(l10n::try_again(), "ok")], quit)
        }
        Kind::Choose => {
            // the strictest one is preselected
            let modes: Vec<Value> = [Mode::Enterprise, Mode::Offline, Mode::Standard]
                .into_iter()
                .map(|mode| json!({ "text": l10n::mode_name(mode), "value": mode.name() }))
                .collect();
            form = json!({ "type": "choose", "label": l10n::security_mode(), "options": modes });
            (
                "key",
                l10n::choose_mode_title(),
                l10n::choose_mode_detail(),
                vec![button(l10n::continue_button(), "")],
                quit,
            )
        }
        Kind::Folder => {
            form = json!({ "type": "pick" });
            (
                "key",
                l10n::backup_folder(),
                l10n::backup_folder_detail(),
                vec![button(l10n::choose_button(), "")],
                Some(l10n::cancel()),
            )
        }
        Kind::Archive => {
            form = json!({ "type": "pick" });
            (
                "key",
                l10n::restore_title(),
                l10n::restore_detail(BACKUP_SUFFIX, BACKUP_IS_FOLDER),
                vec![button(l10n::choose_backup_button(), "")],
                Some(l10n::cancel()),
            )
        }
        Kind::Volume { limit } => (
            "warning",
            l10n::volume_busy_title(),
            if *limit > 0 { l10n::volume_busy_locked(*limit) } else { l10n::volume_busy_detail() },
            vec![button(l10n::try_again(), "retry"), button(l10n::close_anyway(), "force")],
            // With a limit there is no Quit: it would leave the workspace open for as long as the person likes.
            if *limit > 0 { None } else { quit },
        ),
        Kind::Leave => (
            "key",
            l10n::leave_title(),
            l10n::leave_detail(),
            vec![button(l10n::try_again(), "retry"), button(l10n::leave_standard(), "standard")],
            quit,
        ),
        Kind::Damaged { reason } => (
            "error",
            l10n::damaged_title(),
            l10n::damaged_detail(reason),
            vec![button(l10n::try_again(), "retry"), button(l10n::restore_backup(), "restore")],
            quit,
        ),
        Kind::Crashed { code } => (
            "warning",
            l10n::crashed_title(),
            l10n::crashed_detail(code),
            vec![button(l10n::start_again(), "restart")],
            quit,
        ),
        Kind::Notice { key, detail } => {
            let text = l10n::problem(key, detail);
            (if text.error { "error" } else { "info" }, text.title, text.detail, vec![button(l10n::check_ok(), "ok")], None)
        }
    };
    json!({
        "lang": l10n::current().code(),
        "tone": tone,
        "title": title,
        "detail": detail,
        "form": form,
        "buttons": buttons,
        "cancel": cancel,
    })
}

// ---- The process --------------------------------------------------------------------------------

/// Who wants the dialog.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Reason {
    /// The supervisor. The answer goes to stdout.
    Asked,
    /// The app reports its own failure and ends with 1.
    Failure,
    /// The open window comes to the front. The text is needed only if there is none (a passphrase dialog waits
    /// somewhere). It goes by itself, because the supervisor waits only 30 s for this process.
    Focus,
}

const FOCUS_SECONDS: u64 = 20;

/// The exit code: 0 answered, 2 cancelled. A failure of the app is a failure, whatever the person clicks.
fn exit_code(reason: Reason, answered: bool) -> i32 {
    match reason {
        Reason::Asked if answered => 0,
        Reason::Asked => 2,
        Reason::Failure => 1,
        Reason::Focus => 0,
    }
}

struct Dialog {
    kind: Kind,
    reason: Reason,
    done: AtomicBool,
    picking: AtomicBool,
}

/// Writes the answer (None = cancelled) and ends. Only the first answer counts.
fn finish(app: &AppHandle, answer: Option<String>) {
    let state = app.state::<Dialog>();
    if answer.is_none() && matches!(&state.kind, Kind::Volume { limit } if *limit > 0) {
        return; // the workspace closes when the time is up; there is nothing to cancel
    }
    if state.done.swap(true, Ordering::SeqCst) {
        return;
    }
    let mut answered = false;
    if let Some(text) = answer {
        // An answer that did not arrive is no answer.
        answered = state.reason != Reason::Asked || channel::say(&text);
        let mut bytes = text.into_bytes();
        bytes.fill(0);
        let _ = std::hint::black_box(&bytes);
    }
    app.exit(exit_code(state.reason, answered));
}

fn local_only(webview: &Webview) -> Result<(), String> {
    match webview.url() {
        Ok(url) if crate::shell::is_local(&url) => Ok(()),
        _ => Err("not allowed".to_string()),
    }
}

#[tauri::command]
async fn dialog_view(webview: Webview, state: tauri::State<'_, Dialog>) -> Result<Value, String> {
    local_only(&webview)?;
    Ok(view(&state.kind))
}

/// The page measured itself: fit the window to it and show it.
#[tauri::command]
async fn dialog_ready(app: AppHandle, webview: Webview, height: f64) -> Result<(), String> {
    local_only(&webview)?;
    if let Some(win) = app.get_webview_window(DIALOG) {
        if height.is_finite() {
            let _ = win.set_size(LogicalSize::new(WIDTH, height.clamp(160.0, 720.0)));
            let _ = win.center();
        }
    }
    show(&app);
    Ok(())
}

#[tauri::command]
async fn dialog_answer(app: AppHandle, webview: Webview, answer: String) -> Result<(), String> {
    local_only(&webview)?;
    if !app.state::<Dialog>().kind.accepts(&answer) {
        return Err("not an answer".to_string());
    }
    finish(&app, Some(answer));
    Ok(())
}

#[tauri::command]
async fn dialog_cancel(app: AppHandle, webview: Webview) -> Result<(), String> {
    local_only(&webview)?;
    finish(&app, None);
    Ok(())
}

/// Folder and archive: the file dialog of the system. Its answer never passes through the page.
#[tauri::command]
async fn dialog_pick(app: AppHandle, webview: Webview) -> Result<(), String> {
    local_only(&webview)?;
    let state = app.state::<Dialog>();
    let archive = match state.kind {
        Kind::Folder => false,
        Kind::Archive => true,
        _ => return Err("not allowed".to_string()),
    };
    if state.picking.swap(true, Ordering::SeqCst) {
        return Ok(());
    }
    let app = app.clone();
    thread::spawn(move || {
        let title = if archive { l10n::restore_title() } else { l10n::backup_folder() };
        let mut dialog = app.dialog().file().set_title(title);
        if let Some(home) = crate::paths::home_dir() {
            dialog = dialog.set_directory(home);
        }
        if let Some(win) = app.get_webview_window(DIALOG) {
            dialog = dialog.set_parent(&win);
        }
        let picked = if archive && !BACKUP_IS_FOLDER {
            dialog
                .add_filter(l10n::restore_backup(), &[BACKUP_SUFFIX.trim_start_matches('.')])
                .blocking_pick_file()
        } else {
            dialog.blocking_pick_folder()
        };
        app.state::<Dialog>().picking.store(false, Ordering::SeqCst);
        let path = picked.and_then(|p| p.into_path().ok()).and_then(|p| p.to_str().map(str::to_string));
        finish(&app, path.filter(|p| !p.contains(['\n', '\r'])));
    });
    Ok(())
}

fn show(app: &AppHandle) {
    if let Some(win) = app.get_webview_window(DIALOG) {
        if !win.is_visible().unwrap_or(false) {
            let _ = win.show();
        }
        let _ = win.set_focus();
    }
}

fn open(app: &mut tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    let handle = app.handle().clone();
    let _ = crate::shell::load_ui(&handle); // the language
    #[allow(unused_mut)]
    let mut builder = WebviewWindowBuilder::new(app, DIALOG, WebviewUrl::App("dialog.html".into()))
        .title("Cloudfree Studio")
        .inner_size(WIDTH, 320.0)
        .min_inner_size(360.0, 160.0)
        .center()
        .visible(false)
        .always_on_top(true)
        .minimizable(false)
        .maximizable(false)
        .incognito(true)
        .general_autofill_enabled(false)
        .devtools(false)
        .on_navigation(crate::shell::is_local);
    // WebView2 allows one set of browser arguments per folder; the main window may use others.
    #[cfg(windows)]
    {
        builder = builder.data_directory(handle.path().app_local_data_dir()?.join("dialog"));
        // Without the network, like the window of the locked modes. The dialogs need only their own page.
        builder = builder.additional_browser_args(&crate::modes::browser_args(9));
    }
    builder.build()?;

    // The page shows the window once it has its size. If it cannot, the person still gets a window to close.
    let late = handle.clone();
    thread::spawn(move || {
        thread::sleep(Duration::from_secs(4));
        show(&late);
    });

    let state = app.state::<Dialog>();
    let timer = match (&state.kind, state.reason) {
        (_, Reason::Focus) => Some((FOCUS_SECONDS, "ok")),
        (Kind::Volume { limit }, _) if *limit > 0 => Some((*limit, "force")),
        _ => None,
    };
    if let Some((seconds, answer)) = timer {
        thread::spawn(move || {
            thread::sleep(Duration::from_secs(seconds));
            finish(&handle, Some(answer.to_string()));
        });
    }
    Ok(())
}

/// Shows one dialog and ends the process with its result.
pub fn run(context: tauri::Context, kind: Kind, reason: Reason) {
    let state = Dialog { kind, reason, done: AtomicBool::new(false), picking: AtomicBool::new(false) };
    let mut builder = tauri::Builder::default();
    if reason == Reason::Focus {
        // If a window is open, this plugin tells it to come to the front and ends this process inside `build`.
        builder = builder.plugin(tauri_plugin_single_instance::init(|_app, _argv, _cwd| {}));
    }
    let app = builder
        .plugin(tauri_plugin_dialog::init())
        .manage(state)
        .invoke_handler(tauri::generate_handler![
            dialog_view,
            dialog_ready,
            dialog_answer,
            dialog_cancel,
            dialog_pick
        ])
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                finish(window.app_handle(), None);
            }
        })
        .setup(open)
        .build(context);
    let Ok(app) = app else {
        // Without a display there is no dialog. The supervisor takes any other code as a failure.
        std::process::exit(3);
    };
    if reason == Reason::Focus {
        // No window is open. The name belongs to the next real one, not to this text.
        tauri_plugin_single_instance::destroy(&app);
    }
    app.run(|handle, event| {
        if let RunEvent::ExitRequested { code: None, api, .. } = event {
            api.prevent_exit();
            finish(handle, None);
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn details(list: &[&str]) -> Vec<String> {
        list.iter().map(|s| s.to_string()).collect()
    }

    fn all() -> Vec<Kind> {
        [
            ("unlock", vec![]),
            ("unlock", vec!["wrong"]),
            ("create", vec![]),
            ("wait", vec!["61"]),
            ("choose", vec![]),
            ("folder", vec![]),
            ("archive", vec![]),
            ("volume", vec!["0"]),
            ("volume", vec!["10"]),
            ("leave", vec![]),
            ("damaged", vec!["reason"]),
            ("crashed", vec!["-6"]),
            ("notice", vec!["space", "/x"]),
        ]
        .into_iter()
        .map(|(kind, list)| Kind::parse(kind, &details(&list)).unwrap())
        .collect()
    }

    #[test]
    fn kinds() {
        assert_eq!(Kind::parse("wait", &details(&["x"])), Some(Kind::Wait { seconds: 60 }));
        assert_eq!(Kind::parse("volume", &[]), Some(Kind::Volume { limit: 0 }));
        assert_eq!(
            Kind::parse("notice", &details(&["copy", "/a"])),
            Some(Kind::Notice { key: "copy".into(), detail: "/a".into() })
        );
        assert_eq!(Kind::parse("other", &[]), None);
        assert_eq!(Kind::parse("", &[]), None);
    }

    #[test]
    fn answers() {
        assert!(!Kind::Create.accepts("too short"));
        assert!(Kind::Create.accepts("ä".repeat(16).as_str()), "characters count, not bytes");
        assert!(!Kind::Unlock { wrong: false }.accepts(""));
        assert!(!Kind::Unlock { wrong: false }.accepts("a\nb"));
        assert!(Kind::Choose.accepts("offline") && !Kind::Choose.accepts("none"));
        assert!(!Kind::Folder.accepts("/tmp"), "a path comes only from the file dialog");
        assert!(!Kind::Leave.accepts("force"));
    }

    #[test]
    fn exit_codes() {
        assert_eq!(exit_code(Reason::Asked, true), 0);
        assert_eq!(exit_code(Reason::Asked, false), 2);
        assert_eq!(exit_code(Reason::Failure, true), 1);
        assert_eq!(exit_code(Reason::Focus, false), 0);
    }

    #[test]
    fn every_dialog_is_complete() {
        for kind in all() {
            let view = view(&kind);
            assert!(!view["title"].as_str().unwrap().is_empty(), "{kind:?}");
            let buttons = view["buttons"].as_array().unwrap();
            assert!(!buttons.is_empty(), "{kind:?}");
            for button in buttons {
                let value = button["value"].as_str().unwrap();
                assert!(value.is_empty() || kind.accepts(value), "{kind:?} does not accept {value}");
            }
        }
    }

    #[test]
    fn a_locked_workspace_offers_no_way_to_leave_it_open() {
        assert!(view(&Kind::Volume { limit: 10 })["cancel"].is_null());
        assert!(view(&Kind::Volume { limit: 0 })["cancel"].is_string());
    }

    #[test]
    fn the_strictest_mode_comes_first() {
        assert_eq!(view(&Kind::Choose)["form"]["options"][0]["value"], "enterprise");
    }
}
