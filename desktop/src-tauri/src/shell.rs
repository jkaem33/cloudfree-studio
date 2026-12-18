//! What the shell does: attach to or start the server, show the start/error/first-run page or
//! Studio, follow the Studio language, keep the tray status line current, and quit cleanly.
//! Mirrors the Mac app (`mac-app/Sources/AppDelegate.swift`, `ServerController.swift`).

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU16, AtomicU32, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tauri::webview::DownloadEvent;
use tauri::{AppHandle, Manager, Url};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};

use crate::l10n::{self, Lang};
use crate::log::AppLog;
use crate::paths::{self, RepoSource, UiState};
use crate::server::{self, StartError};
use crate::status::{self, Probe, Status};
use crate::tray::Menus;

pub const MAIN: &str = "main";

#[derive(Clone, Debug)]
pub enum View {
    Starting,
    Stopping,
    Failed(StartError),
    Choose { invalid: Option<PathBuf> },
    Studio,
}

pub struct Shared {
    pub home: PathBuf,
    pub log: AppLog,
    pub port: AtomicU16,
    pub repo: Mutex<Option<RepoSource>>,
    pub owned: Mutex<Option<server::Owned>>,
    pub view: Mutex<View>,
    pub quitting: AtomicBool,
    pub starting: AtomicBool,
    pub choosing: AtomicBool,
    pub ui: Mutex<UiState>,
    pub ui_file: Option<PathBuf>,
    pub menus: Mutex<Option<Menus>>,
    pub last_status: Mutex<Option<Status>>,
    pub downloads: PathBuf,
    pub misses: AtomicU32,
    /// Text of the last diagnostics run on the recovery screen (for Copy Details); cleared on a new failure.
    pub diagnostics: Mutex<Option<String>>,
}

pub fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

pub fn shared(app: &AppHandle) -> Arc<Shared> {
    app.state::<Arc<Shared>>().inner().clone()
}

pub fn log_line(app: &AppHandle, message: &str) {
    if let Some(s) = app.try_state::<Arc<Shared>>() {
        s.log.line(message);
    }
}

impl Shared {
    pub fn port(&self) -> u16 {
        self.port.load(Ordering::SeqCst)
    }

    fn save_ui(&self) {
        let Some(file) = &self.ui_file else { return };
        let state = lock(&self.ui).clone();
        if let Err(err) = paths::write_ui_state(file, &state) {
            self.log.line(&format!("Could not save the app state: {err}"));
        }
    }
}

// ---- URLs and navigation ------------------------------------------------------------------------

/// The bundled start/error/first-run page (Tauri's own protocol).
pub fn splash_url() -> Url {
    let raw = if cfg!(windows) { "http://tauri.localhost/index.html" } else { "tauri://localhost/index.html" };
    Url::parse(raw).expect("static splash url")
}

pub fn studio_url(port: u16) -> Url {
    Url::parse(&format!("http://localhost:{port}/")).expect("valid studio url")
}

/// The bundled page (`tauri://localhost` on Linux, `http://tauri.localhost` on Windows).
pub fn is_local(url: &Url) -> bool {
    match url.scheme() {
        "tauri" => url.host_str() == Some("localhost"),
        "http" | "https" => url.host_str() == Some("tauri.localhost"),
        _ => false,
    }
}

/// Studio itself: http on localhost, 127.0.0.1 or [::1] with the Studio port.
pub fn is_studio(url: &Url, port: u16) -> bool {
    url.scheme() == "http"
        && matches!(url.host_str(), Some("localhost") | Some("127.0.0.1") | Some("[::1]"))
        && url.port_or_known_default() == Some(port)
}

#[derive(Debug, PartialEq, Eq)]
pub enum Nav {
    Allow,
    External,
    Block,
}

pub fn classify(url: &Url, port: u16) -> Nav {
    if is_local(url) || is_studio(url, port) {
        return Nav::Allow;
    }
    match url.scheme() {
        "about" | "blob" | "data" => Nav::Allow,
        // everything outside Studio belongs in the real browser
        "http" | "https" | "mailto" => Nav::External,
        _ => Nav::Block,
    }
}

pub fn open_external(app: &AppHandle, url: &Url) {
    let text = url.to_string();
    let app = app.clone();
    thread::spawn(move || {
        if let Err(err) = tauri_plugin_opener::open_url(&text, None::<&str>) {
            log_line(&app, &format!("Could not open a link in the browser: {err}"));
        }
    });
}

/// `on_navigation`: Studio and the bundled page stay in the window, other links go to the browser.
pub fn on_navigation(app: &AppHandle, s: &Shared, url: &Url) -> bool {
    match classify(url, s.port()) {
        Nav::Allow => true,
        Nav::External => {
            open_external(app, url);
            false
        }
        Nav::Block => false,
    }
}

/// `on_new_window` (target=_blank, window.open): Studio pages load in the main window, everything
/// else opens in the browser. The shell never opens a second web view.
pub fn on_new_window(app: &AppHandle, s: &Shared, url: Url) {
    match classify(&url, s.port()) {
        Nav::Allow if is_studio(&url, s.port()) => {
            let app = app.clone();
            thread::spawn(move || {
                if let Some(win) = app.get_webview_window(MAIN) {
                    let _ = win.navigate(url);
                }
            });
        }
        Nav::External => open_external(app, &url),
        _ => {}
    }
}

// ---- Views --------------------------------------------------------------------------------------

pub fn current_view(s: &Shared) -> View {
    lock(&s.view).clone()
}

/// Shows the bundled page with the given state (Studio itself is shown by `open_studio`).
pub fn set_view(app: &AppHandle, s: &Shared, view: View) {
    if matches!(view, View::Failed(_)) {
        *lock(&s.diagnostics) = None;
    }
    *lock(&s.view) = view;
    show_splash(app);
    refresh_tray(s);
}

fn show_splash(app: &AppHandle) {
    let Some(win) = app.get_webview_window(MAIN) else { return };
    let on_splash = win.url().map(|u| is_local(&u)).unwrap_or(false);
    if on_splash {
        let _ = win.eval("window.cfRefresh && window.cfRefresh()");
    } else {
        let _ = win.navigate(splash_url());
    }
}

fn refresh_splash(app: &AppHandle) {
    if let Some(win) = app.get_webview_window(MAIN) {
        if win.url().map(|u| is_local(&u)).unwrap_or(false) {
            let _ = win.eval("window.cfRefresh && window.cfRefresh()");
        }
    }
}

fn open_studio(app: &AppHandle, s: &Shared) {
    let port = s.port();
    s.misses.store(0, Ordering::SeqCst);
    *lock(&s.view) = View::Studio;
    if let Some(win) = app.get_webview_window(MAIN) {
        let already = win.url().map(|u| is_studio(&u, port)).unwrap_or(false);
        if !already {
            let _ = win.navigate(studio_url(port));
        }
    }
    refresh_tray(s);
}

/// The texts and state for the bundled page (`get_view` command). The page has no dictionary of
/// its own: every text comes from here, in the current language. In the failed state the page is
/// the recovery screen: what failed (`log_tail`, the last 40 lines of app.log), Try Again, Open Log
/// Folder, Run Diagnostics and Copy Details.
pub fn view_json(s: &Shared) -> Value {
    let port = s.port();
    let script = paths::start_script_name();
    let lang = l10n::current().code();
    let (state, title, detail, log, busy, retry, open_log, choose) = match current_view(s) {
        View::Starting | View::Studio => {
            ("starting", l10n::starting(), l10n::starting_detail(), String::new(), true, false, false, false)
        }
        View::Stopping => ("stopping", l10n::stopping(), l10n::stopping_detail(), String::new(), true, false, false, false),
        View::Failed(err) => (
            "failed",
            l10n::recovery_title(),
            err.message(port),
            {
                let tail = s.log.tail(40);
                if tail.is_empty() {
                    err.log_tail().unwrap_or("").to_string()
                } else {
                    tail
                }
            },
            false,
            true,
            true,
            false,
        ),
        View::Choose { invalid } => {
            let detail = match invalid {
                Some(path) => format!(
                    "{} {}",
                    l10n::choose_invalid(&path.to_string_lossy(), script),
                    l10n::choose_detail(script)
                ),
                None => l10n::choose_detail(script),
            };
            ("choose", l10n::choose_title(), detail, String::new(), false, false, false, true)
        }
    };
    let failed = state == "failed";
    let log_empty = if failed && log.is_empty() { l10n::log_empty() } else { String::new() };
    json!({
        "lang": lang,
        "state": state,
        "title": title,
        "detail": detail,
        "log": log,
        "log_tail": log,
        "logEmpty": log_empty,
        "logHeading": l10n::what_failed(),
        "logLabel": l10n::log_tail_label(),
        "busy": busy,
        "buttons": {
            "retry": { "show": retry, "text": l10n::try_again() },
            "openLog": { "show": open_log, "text": l10n::open_log_folder() },
            "diagnose": { "show": failed, "text": l10n::run_diagnostics() },
            "copy": { "show": failed, "text": l10n::copy_details() },
            "choose": { "show": choose, "text": l10n::choose_button() }
        },
        "texts": {
            "diagnosticsTitle": l10n::diagnostics_title(),
            "running": l10n::diagnostics_running(),
            "copied": l10n::details_copied(),
            "copyFailed": l10n::copy_failed(),
            "detailsLabel": l10n::details_label()
        }
    })
}

// ---- Language -----------------------------------------------------------------------------------

/// Takes the Studio language; on a change the menus and the bundled page switch at once.
pub fn adopt_language(app: &AppHandle, s: &Shared, lang: Lang) {
    let changed = l10n::set(lang);
    let stored = lock(&s.ui).language.clone();
    if stored.as_deref() != Some(lang.code()) {
        lock(&s.ui).language = Some(lang.code().to_string());
        s.save_ui();
    }
    if changed {
        if let Some(menus) = lock(&s.menus).as_ref() {
            menus.retitle();
        }
        refresh_tray(s);
        refresh_splash(app);
    }
}

fn adopt_status(app: &AppHandle, s: &Shared, value: &Value) {
    let status = Status::from_json(value);
    if let Some(lang) = status.language {
        adopt_language(app, s, lang);
    }
    *lock(&s.last_status) = Some(status);
    refresh_tray(s);
}

/// The disabled status line in the tray menu and whether "Unload Chat Model" can be used.
pub fn refresh_tray(s: &Shared) {
    let (line, can_unload) = if s.quitting.load(Ordering::SeqCst) {
        (l10n::stopping(), false)
    } else if matches!(current_view(s), View::Starting) {
        (l10n::status_starting(), false)
    } else {
        match lock(&s.last_status).as_ref() {
            Some(status) => (status.summary(), status.chat_model_loaded()),
            None => (l10n::status_unreachable(), false),
        }
    };
    if let Some(menus) = lock(&s.menus).as_ref() {
        menus.set_status(&line, can_unload);
    }
}

// ---- Start --------------------------------------------------------------------------------------

/// Attaches to a running Studio or starts one (in a background thread). A second call while a start
/// is running does nothing.
pub fn start(app: &AppHandle) {
    let s = shared(app);
    if s.quitting.load(Ordering::SeqCst) || s.starting.swap(true, Ordering::SeqCst) {
        return;
    }
    let app = app.clone();
    thread::spawn(move || {
        let s = shared(&app);
        run_start(&app, &s);
        s.starting.store(false, Ordering::SeqCst);
        refresh_tray(&s);
    });
}

/// Like the first probe of the Mac app, but a port that answers slowly gets two more chances
/// before it counts as "used by another program".
fn probe_patiently(port: u16) -> Probe {
    let mut attempt = 0;
    loop {
        match status::probe_with(port, Duration::from_secs(3)) {
            Probe::Other if attempt < 2 => {
                attempt += 1;
                thread::sleep(Duration::from_secs(1));
            }
            other => return other,
        }
    }
}

fn run_start(app: &AppHandle, s: &Shared) {
    set_view(app, s, View::Starting);
    let port = s.port();

    match probe_patiently(port) {
        Probe::Studio(value) => {
            if lock(&s.owned).is_none() {
                s.log.line("Studio was already running – the app attaches to it.");
            }
            adopt_status(app, s, &value);
            open_studio(app, s);
            return;
        }
        Probe::Other => {
            s.log.line(&format!("Port {port} answers, but not as Cloudfree Studio."));
            set_view(app, s, View::Failed(StartError::PortOther));
            return;
        }
        Probe::Nothing => {}
    }

    // A server we started earlier that has exited: clean up what is left of it.
    let stale = {
        let mut guard = lock(&s.owned);
        let dead = guard.as_mut().map(|o| server::exited(&mut o.child).is_some()).unwrap_or(false);
        if dead {
            guard.take()
        } else {
            None
        }
    };
    if let Some(owned) = stale {
        server::stop(owned, port, &s.log);
    }

    if lock(&s.owned).is_none() {
        let Some(source) = lock(&s.repo).clone() else {
            set_view(app, s, View::Choose { invalid: None });
            return;
        };
        let repo = source.path().to_path_buf();
        if !paths::repo_valid(&repo) {
            match source {
                RepoSource::Env(_) => {
                    s.log.line(&format!("CLOUDFREE_REPO={} is not a Cloudfree Studio folder.", repo.display()));
                    set_view(app, s, View::Failed(StartError::ScriptMissing(paths::start_script(&repo))));
                }
                _ => set_view(app, s, View::Choose { invalid: Some(repo) }),
            }
            return;
        }
        let cfg = server::Config { repo, port, home: s.home.clone() };
        match server::spawn(&cfg, &s.log) {
            Ok(owned) => *lock(&s.owned) = Some(owned),
            Err(err) => {
                s.log.line(&format!("Start failed: {}", err.message(port)));
                set_view(app, s, View::Failed(err));
                return;
            }
        }
        if s.quitting.load(Ordering::SeqCst) {
            // Quit was chosen while the server was being started: stop it again at once.
            if let Some(owned) = lock(&s.owned).take() {
                server::stop(owned, port, &s.log);
            }
            return;
        }
    }

    // On the first start the start script may still build the interface: the wait is generous.
    let deadline = Instant::now() + Duration::from_secs(240);
    loop {
        if s.quitting.load(Ordering::SeqCst) {
            return;
        }
        thread::sleep(Duration::from_millis(500));
        if let Probe::Studio(value) = status::probe(port) {
            adopt_status(app, s, &value);
            open_studio(app, s);
            return;
        }
        let mut exit_code: Option<Option<i32>> = None;
        let mut gone = None;
        {
            let mut guard = lock(&s.owned);
            match guard.as_mut().and_then(|o| server::exited(&mut o.child)) {
                Some(code) => {
                    exit_code = Some(code);
                    gone = guard.take();
                }
                None if guard.is_none() => exit_code = Some(None),
                None => {}
            }
        }
        if let Some(code) = exit_code {
            if let Some(owned) = gone {
                server::stop(owned, port, &s.log);
            }
            if s.quitting.load(Ordering::SeqCst) {
                return;
            }
            let tail = s.log.tail(20);
            let port_busy = server::looks_like_port_busy(&tail);
            set_view(app, s, View::Failed(StartError::Exited { code, port_busy, tail }));
            return;
        }
        if Instant::now() > deadline {
            s.log.line("Server did not answer within 4 minutes.");
            set_view(app, s, View::Failed(StartError::Timeout));
            return;
        }
    }
}

/// Every 5 s: the tray status line, the Studio language, and a restart if Studio went away.
pub fn spawn_status_poller(app: AppHandle) {
    thread::spawn(move || loop {
        thread::sleep(Duration::from_secs(5));
        let s = shared(&app);
        if s.quitting.load(Ordering::SeqCst) {
            continue;
        }
        if restart_requested(&app, &s) {
            continue;
        }
        match status::probe(s.port()) {
            Probe::Studio(value) => {
                s.misses.store(0, Ordering::SeqCst);
                adopt_status(&app, &s, &value);
            }
            _ => {
                *lock(&s.last_status) = None;
                refresh_tray(&s);
                let misses = s.misses.fetch_add(1, Ordering::SeqCst) + 1;
                let in_studio = matches!(current_view(&s), View::Studio);
                if in_studio && misses >= 2 && !s.starting.load(Ordering::SeqCst) {
                    let child_running = {
                        let mut guard = lock(&s.owned);
                        guard.as_mut().map(|o| server::exited(&mut o.child).is_none()).unwrap_or(false)
                    };
                    if !child_running {
                        s.log.line("Studio stopped answering – reconnecting or starting it again.");
                        start(&app);
                    }
                }
            }
        }
    });
}

/// The server the shell started exited with code 75 ("restart requested", after an update from
/// Settings): start it again at once. `run_start` shows the start page first, so Studio loads anew.
fn restart_requested(app: &AppHandle, s: &Shared) -> bool {
    if s.starting.load(Ordering::SeqCst) || !matches!(current_view(s), View::Studio) {
        return false;
    }
    let owned = {
        let mut guard = lock(&s.owned);
        let wants = guard
            .as_mut()
            .and_then(|o| server::exited(&mut o.child))
            .map(server::is_restart_request)
            .unwrap_or(false);
        if wants {
            guard.take()
        } else {
            None
        }
    };
    let Some(owned) = owned else { return false };
    s.log.line("Server asked for a restart (exit code 75, after an update) – starting it again.");
    server::stop(owned, s.port(), &s.log);
    start(app);
    true
}

// ---- First run ----------------------------------------------------------------------------------

/// Folder picker for the repo; the choice is saved to `<STUDIO_HOME>/desktop.json`.
pub fn choose_repo(app: &AppHandle) {
    let s = shared(app);
    if s.choosing.swap(true, Ordering::SeqCst) {
        return;
    }
    let app = app.clone();
    thread::spawn(move || {
        let s = shared(&app);
        let mut dialog = app.dialog().file().set_title(l10n::choose_title());
        if let Some(home) = paths::home_dir() {
            dialog = dialog.set_directory(home);
        }
        if let Some(win) = app.get_webview_window(MAIN) {
            dialog = dialog.set_parent(&win);
        }
        let picked = dialog.blocking_pick_folder().and_then(|p| p.into_path().ok());
        s.choosing.store(false, Ordering::SeqCst);
        let Some(path) = picked else { return };
        // The repo itself, or an install folder that holds it as `website/`.
        let repo = if paths::repo_valid(&path) {
            path
        } else if paths::repo_valid(&path.join("website")) {
            path.join("website")
        } else {
            set_view(&app, &s, View::Choose { invalid: Some(path) });
            return;
        };
        if let Err(err) = paths::write_pointer(&s.home, &repo, s.port()) {
            s.log.line(&format!("Could not write {}: {err}", s.home.join(paths::POINTER_FILE).display()));
            set_view(&app, &s, View::Failed(StartError::PointerNotSaved(err.to_string())));
            return;
        }
        s.log.line(&format!("Repo chosen: {}", repo.display()));
        *lock(&s.repo) = Some(RepoSource::Pointer(repo));
        start(&app);
    });
}

// ---- Quit ---------------------------------------------------------------------------------------

/// Window close, tray Quit, Ctrl+Q: if the shell started the server and Studio is busy, ask first;
/// then stop the server cleanly and exit. A Studio the shell did not start keeps running.
pub fn request_quit(app: &AppHandle) {
    let s = shared(app);
    if s.quitting.swap(true, Ordering::SeqCst) {
        return;
    }
    let app = app.clone();
    thread::spawn(move || {
        let s = shared(&app);
        save_window_state(&app, &s);
        let port = s.port();
        if lock(&s.owned).is_some() {
            if let Probe::Studio(value) = status::probe(port) {
                let st = Status::from_json(&value);
                if let Some(lang) = st.language {
                    adopt_language(&app, &s, lang);
                }
                if let Some(busy) = st.busy_description() {
                    show_main_window(&app);
                    let mut dialog = app
                        .dialog()
                        .message(l10n::quit_anyway_detail(&busy))
                        .title(l10n::quit_anyway_title())
                        .kind(MessageDialogKind::Warning)
                        .buttons(MessageDialogButtons::OkCancelCustom(l10n::quit(), l10n::cancel()));
                    if let Some(win) = app.get_webview_window(MAIN) {
                        dialog = dialog.parent(&win);
                    }
                    if !dialog.blocking_show() {
                        s.log.line("Quit cancelled: Studio is busy.");
                        s.quitting.store(false, Ordering::SeqCst);
                        refresh_tray(&s);
                        return;
                    }
                }
            }
            refresh_tray(&s);
            set_view(&app, &s, View::Stopping);
            if let Some(owned) = lock(&s.owned).take() {
                server::stop(owned, port, &s.log);
            }
        }
        s.log.line("App quits.");
        app.exit(0);
    });
}

/// When the event loop ends: a server that is somehow still ours is stopped without waiting.
pub fn on_exit(app: &AppHandle) {
    let s = shared(app);
    let owned = lock(&s.owned).take();
    if let Some(owned) = owned {
        server::kill_now(owned, &s.log);
    }
}

fn save_window_state(app: &AppHandle, s: &Shared) {
    let Some(win) = app.get_webview_window(MAIN) else { return };
    let maximized = win.is_maximized().unwrap_or(false);
    let fullscreen = win.is_fullscreen().unwrap_or(false);
    {
        let mut ui = lock(&s.ui);
        ui.maximized = maximized;
        if !maximized && !fullscreen {
            if let (Ok(size), Ok(scale)) = (win.inner_size(), win.scale_factor()) {
                if scale > 0.0 {
                    ui.width = (size.width as f64 / scale).max(900.0);
                    ui.height = (size.height as f64 / scale).max(600.0);
                }
            }
        }
    }
    s.save_ui();
}

// ---- Menu actions -------------------------------------------------------------------------------

pub fn show_main_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window(MAIN) {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

pub fn reload(app: &AppHandle) {
    let s = shared(app);
    if matches!(current_view(&s), View::Studio) {
        if let Some(win) = app.get_webview_window(MAIN) {
            let _ = win.reload();
        }
    } else {
        start(app);
    }
}

/// `delta` None = actual size. 60 % to 200 % in 10 % steps, like the Mac app; remembered.
pub fn zoom(app: &AppHandle, delta: Option<f64>) {
    let s = shared(app);
    let value = {
        let mut ui = lock(&s.ui);
        ui.zoom = match delta {
            Some(d) => (((ui.zoom + d) * 10.0).round() / 10.0).clamp(0.6, 2.0),
            None => 1.0,
        };
        ui.zoom
    };
    if let Some(win) = app.get_webview_window(MAIN) {
        let _ = win.set_zoom(value);
    }
    s.save_ui();
}

pub fn toggle_full_screen(app: &AppHandle) {
    if let Some(win) = app.get_webview_window(MAIN) {
        let on = win.is_fullscreen().unwrap_or(false);
        let _ = win.set_fullscreen(!on);
    }
}

pub fn open_in_browser(app: &AppHandle) {
    let s = shared(app);
    open_external(app, &studio_url(s.port()));
}

pub fn open_logs(app: &AppHandle) {
    let s = shared(app);
    let dir = s.log.dir().to_path_buf();
    let _ = std::fs::create_dir_all(&dir);
    if let Err(err) = tauri_plugin_opener::open_path(&dir, None::<&str>) {
        s.log.line(&format!("Could not open the log folder: {err}"));
    }
}

pub fn unload_chat_model(app: &AppHandle) {
    let s = shared(app);
    match status::unload_chat_model(s.port()) {
        Some(code) if code < 300 => s.log.line("Chat model unloaded (tray)."),
        Some(code) => s.log.line(&format!("Unload chat model answered HTTP {code}.")),
        None => s.log.line("Unload chat model: Studio not reachable."),
    }
    if let Probe::Studio(value) = status::probe(s.port()) {
        adopt_status(app, &s, &value);
    }
}

// ---- Downloads ----------------------------------------------------------------------------------

/// Image export, ZIP and the like go straight into the Downloads folder under a unique name.
pub fn on_download(app: &AppHandle, s: &Shared, event: DownloadEvent<'_>) -> bool {
    match event {
        DownloadEvent::Requested { url, destination, .. } => {
            let suggested = destination
                .file_name()
                .map(|n| n.to_string_lossy().into_owned())
                .filter(|n| !n.trim().is_empty())
                .unwrap_or_else(|| name_from_url(&url));
            let target = unique_target(&s.downloads, &sanitize_file_name(&suggested));
            let _ = std::fs::create_dir_all(&s.downloads);
            s.log.line(&format!("Download: saving to {}", target.display()));
            *destination = target;
            true
        }
        DownloadEvent::Finished { path, success, .. } => {
            if !success {
                let name = path
                    .as_ref()
                    .and_then(|p| p.file_name())
                    .map(|n| n.to_string_lossy().into_owned())
                    .unwrap_or_default();
                s.log.line(&format!("Download failed: {name}"));
                app.dialog()
                    .message(l10n::save_failed_detail(&name))
                    .title(l10n::save_failed())
                    .kind(MessageDialogKind::Error)
                    .show(|_| {});
            }
            true
        }
        _ => true,
    }
}

fn name_from_url(url: &Url) -> String {
    url.path_segments()
        .and_then(|mut segments| segments.next_back().map(str::to_string))
        .filter(|n| !n.is_empty())
        .unwrap_or_else(|| "download".to_string())
}

/// A file name that is valid on Windows and Linux: no separators, reserved or control characters.
pub fn sanitize_file_name(name: &str) -> String {
    let cleaned: String = name
        .chars()
        .map(|c| if c.is_control() || "<>:\"/\\|?*".contains(c) { '_' } else { c })
        .collect();
    let trimmed = cleaned.trim().trim_matches('.').trim();
    let mut out: String = trimmed.chars().take(150).collect();
    if out.is_empty() {
        out = "download".to_string();
    }
    let stem = out.split('.').next().unwrap_or("").to_ascii_uppercase();
    const RESERVED: [&str; 22] = [
        "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9", "LPT1",
        "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
    ];
    if RESERVED.contains(&stem.as_str()) {
        out.insert(0, '_');
    }
    out
}

/// `name.ext`, or `name (2).ext`, `name (3).ext` … if it exists.
pub fn unique_target(dir: &Path, name: &str) -> PathBuf {
    let first = dir.join(name);
    if !first.exists() {
        return first;
    }
    let (stem, ext) = match name.rfind('.') {
        Some(i) if i > 0 => (&name[..i], &name[i..]),
        _ => (name, ""),
    };
    for n in 2..10_000 {
        let candidate = dir.join(format!("{stem} ({n}){ext}"));
        if !candidate.exists() {
            return candidate;
        }
    }
    first
}

#[cfg(test)]
mod tests {
    use super::*;

    fn url(s: &str) -> Url {
        Url::parse(s).unwrap()
    }

    #[test]
    fn navigation_policy() {
        assert_eq!(classify(&url("http://localhost:8790/chat"), 8790), Nav::Allow);
        assert_eq!(classify(&url("http://127.0.0.1:8790/"), 8790), Nav::Allow);
        assert_eq!(classify(&url("http://[::1]:8790/"), 8790), Nav::Allow);
        assert_eq!(classify(&url("tauri://localhost/index.html"), 8790), Nav::Allow);
        assert_eq!(classify(&url("http://tauri.localhost/index.html"), 8790), Nav::Allow);
        assert_eq!(classify(&url("about:blank"), 8790), Nav::Allow);
        assert_eq!(classify(&url("http://localhost:3000/"), 8790), Nav::External);
        assert_eq!(classify(&url("https://huggingface.co/Qwen"), 8790), Nav::External);
        assert_eq!(classify(&url("mailto:a@example.org"), 8790), Nav::External);
        assert_eq!(classify(&url("file:///etc/passwd"), 8790), Nav::Block);
        assert_eq!(classify(&url("https://localhost:8790/"), 8790), Nav::External);
    }

    #[test]
    fn file_names() {
        assert_eq!(sanitize_file_name("a/b\\c:d?.png"), "a_b_c_d_.png");
        assert_eq!(sanitize_file_name("  ..  "), "download");
        assert_eq!(sanitize_file_name("con.txt"), "_con.txt");
        assert_eq!(sanitize_file_name("Bild 1.png"), "Bild 1.png");
    }

    #[test]
    fn unique_names() {
        let dir = std::env::temp_dir().join(format!("cloudfree-dl-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        assert_eq!(unique_target(&dir, "x.png"), dir.join("x.png"));
        std::fs::write(dir.join("x.png"), b"1").unwrap();
        assert_eq!(unique_target(&dir, "x.png"), dir.join("x (2).png"));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
