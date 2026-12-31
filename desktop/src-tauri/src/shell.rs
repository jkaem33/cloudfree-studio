//! What the shell does: attach to or start the server, show the start/error/first-run page or
//! Studio, follow the Studio language, keep the tray status line current, and quit cleanly.
//! Mirrors the Mac app (`mac-app/Sources/AppDelegate.swift`, `ServerController.swift`).
//!
//! Under the mode supervisor (`modes.rs`) the window also ends when the page, the menu or the supervisor asks for
//! another mode or the lock, and says so in its last line on stdout (`channel.rs`). In Offline and Enterprise it never
//! attaches to a server it did not start, shows only `http://127.0.0.1:<port>` and opens no browser.

use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU16, AtomicU32, Ordering};
use std::sync::{mpsc, Arc, Mutex, MutexGuard};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{json, Value};
use tauri::webview::cookie::SameSite;
use tauri::webview::{Cookie, DownloadEvent, PermissionKind, PermissionResponse};
use tauri::{AppHandle, Manager, Url};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};

use crate::channel::{self, Order};
use crate::l10n::{self, Lang};
use crate::log::AppLog;
use crate::modes;
use crate::paths::{self, RepoSource, UiState};
use crate::server::{self, Haste, StartError};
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
    /// A question before the end is open, or the end has begun.
    pub quitting: AtomicBool,
    /// The end has begun and nothing takes it back. Stronger than `quitting`: a lock does not wait for a question.
    pub ending: AtomicBool,
    pub starting: AtomicBool,
    pub choosing: AtomicBool,
    pub ui: Mutex<UiState>,
    pub ui_file: Option<PathBuf>,
    pub menus: Mutex<Option<Menus>>,
    pub last_status: Mutex<Option<Status>>,
    pub downloads: PathBuf,
    pub misses: AtomicU32,
    /// When the server ended by itself in the last minutes (`may_start_again`).
    pub crashes: Mutex<Vec<Instant>>,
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

    pub fn leaving(&self) -> bool {
        self.quitting.load(Ordering::SeqCst) || self.ending.load(Ordering::SeqCst)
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
    // Offline and Enterprise: the address the session cookie belongs to
    let host = if modes::restricted() { "127.0.0.1" } else { "localhost" };
    Url::parse(&format!("http://{host}:{port}/")).expect("valid studio url")
}

/// The bundled page (`tauri://localhost` on Linux, `http://tauri.localhost` on Windows).
/// Only the form of this system: the other one, or one with a port, is an address that any program could serve.
pub fn is_local(url: &Url) -> bool {
    let (scheme, host) = if cfg!(windows) { ("http", "tauri.localhost") } else { ("tauri", "localhost") };
    url.scheme() == scheme && url.host_str() == Some(host) && url.port().is_none()
}

/// Studio itself: http on localhost, 127.0.0.1 or [::1] with the Studio port.
pub fn is_studio(url: &Url, port: u16) -> bool {
    studio_address(url, port, modes::restricted())
}

/// A page of Studio, not one of its files: a picture in the window would take the place of Studio, and nothing leads back.
pub fn is_page(url: &Url, port: u16) -> bool {
    is_studio(url, port) && !["/media/", "/api/"].iter().any(|files| url.path().starts_with(files))
}

/// `restricted`: Offline and Enterprise, only the one address that has the session cookie.
fn studio_address(url: &Url, port: u16, restricted: bool) -> bool {
    let host = match url.host_str() {
        Some("127.0.0.1") => true,
        Some("localhost") | Some("[::1]") => !restricted,
        _ => false,
    };
    url.scheme() == "http" && host && url.port_or_known_default() == Some(port)
}

#[derive(Debug, PartialEq, Eq)]
pub enum Nav {
    Allow,
    External,
    Block,
}

pub fn classify(url: &Url, port: u16, restricted: bool) -> Nav {
    if is_local(url) || studio_address(url, port, restricted) {
        return Nav::Allow;
    }
    match url.scheme() {
        "about" | "blob" | "data" => Nav::Allow,
        // a browser would be outside the lock
        _ if restricted => Nav::Block,
        // everything outside Studio belongs in the real browser
        "http" | "https" | "mailto" => Nav::External,
        _ => Nav::Block,
    }
}

pub fn open_external(app: &AppHandle, url: &Url) {
    if modes::restricted() {
        return;
    }
    let text = url.to_string();
    let app = app.clone();
    thread::spawn(move || {
        if let Err(err) = tauri_plugin_opener::open_url(&text, None::<&str>) {
            log_line(&app, &format!("Could not open a link in the browser: {err}"));
        }
    });
}

/// `on_navigation`: only Studio and the bundled page load in the window, and no picture alone. Nothing opens the browser
/// from here: the call does not say whether a person clicked, and on Linux it also comes from the frame that shows HTML
/// from an answer. All links of Studio to the outside ask for a new window (`on_new_window`).
pub fn on_navigation(s: &Shared, url: &Url) -> bool {
    let picture = is_studio(url, s.port()) && url.path().starts_with("/media/");
    classify(url, s.port(), modes::restricted()) == Nav::Allow && !picture
}

/// `on_new_window` (target=_blank, window.open): Studio pages load in the main window, its files (a picture) not at all,
/// everything else opens in the browser. The shell never opens a second web view.
pub fn on_new_window(app: &AppHandle, s: &Shared, url: Url) {
    match classify(&url, s.port(), modes::restricted()) {
        Nav::Allow if is_studio(&url, s.port()) && url.path() == DOWNLOADS_PATH => open_downloads(app, s),
        Nav::Allow if is_page(&url, s.port()) => {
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

/// `on_permission_request`, Offline and Enterprise only: nothing that leads out of the window. The microphone (for
/// dictation) and everything else stay as the web view handles them.
pub fn on_permission_request(kind: PermissionKind) -> PermissionResponse {
    match kind {
        PermissionKind::Geolocation | PermissionKind::DisplayCapture => PermissionResponse::Deny,
        // The notification center of the system would keep a text of the encrypted workspace.
        PermissionKind::Notifications | PermissionKind::ClipboardRead if modes::enterprise() => PermissionResponse::Deny,
        _ => PermissionResponse::Default,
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
        let already = win.url().map(|u| is_page(&u, port)).unwrap_or(false);
        if !already {
            if let Some(key) = status::session() {
                // The cookie is set on the main thread, before the navigation below is.
                if let Err(err) = win.set_cookie(session_cookie(key)) {
                    s.log.line(&format!("Could not set the session cookie: {err}"));
                }
            }
            let _ = win.navigate(studio_url(port));
        }
    }
    refresh_tray(s);
}

/// What lets the page into the server. HttpOnly: no script reads it. No date: it ends with the window.
fn session_cookie(key: String) -> Cookie<'static> {
    Cookie::build(("studio_session", key))
        .domain("127.0.0.1")
        .path("/")
        .http_only(true)
        .same_site(SameSite::Strict)
        .build()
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
            err.title(),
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
            !modes::enterprise(),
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
            // Enterprise: nothing goes to the clipboard
            "copy": { "show": failed && !modes::enterprise(), "text": l10n::copy_details() },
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
    let (line, can_unload) = if s.leaving() {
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
    if s.leaving() || s.starting.swap(true, Ordering::SeqCst) {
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
    let restricted = modes::restricted();

    match probe_patiently(port) {
        // Offline and Enterprise talk only to a server of their own.
        Probe::Studio(_) if restricted && lock(&s.owned).is_none() => {
            s.log.line(&format!("Port {port} is taken by another server."));
            set_view(app, s, View::Failed(StartError::PortOther));
            return;
        }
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
        server::stop(owned, port, &s.log, Haste::Patient);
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
                // only the server that came with the app
                _ if restricted => {
                    set_view(app, s, View::Failed(StartError::ScriptMissing(paths::start_script(&repo))));
                }
                _ => set_view(app, s, View::Choose { invalid: Some(repo) }),
            }
            return;
        }
        // A new key for every server: whoever takes the port of an old one knows nothing.
        let key = match restricted.then(server::random_token).transpose() {
            Ok(key) => key,
            Err(err) => {
                s.log.line(&format!("No random numbers from the system: {err}"));
                set_view(app, s, View::Failed(StartError::Launch(err.to_string())));
                return;
            }
        };
        if let Some(key) = &key {
            status::set_session(key.clone());
        }
        let cfg = server::Config { repo, port, home: s.home.clone(), key };
        match server::spawn(&cfg, &s.log) {
            Ok(owned) => *lock(&s.owned) = Some(owned),
            Err(err) => {
                s.log.line(&format!("Start failed: {}", err.message(port)));
                set_view(app, s, View::Failed(err));
                return;
            }
        }
        if s.ending.load(Ordering::SeqCst) {
            // The end began while the server was being started: stop it again at once.
            let owned = lock(&s.owned).take();
            if let Some(owned) = owned {
                server::stop(owned, port, &s.log, Haste::Urgent);
            }
            return;
        }
    }

    // On the first start the start script may still build the interface: the wait is generous.
    let deadline = Instant::now() + Duration::from_secs(240);
    loop {
        if s.ending.load(Ordering::SeqCst) {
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
                server::stop(owned, port, &s.log, Haste::Patient);
            }
            if s.ending.load(Ordering::SeqCst) {
                return;
            }
            if lock_refused(app, s, code) {
                return;
            }
            if restricted && matches!(code, Some(76) | Some(77)) {
                set_view(app, s, View::Failed(StartError::Ended(code)));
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
        if s.leaving() {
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
                // Offline and Enterprise: `watch_mode` sees the end of the server and does not start it again.
                if in_studio && misses >= 2 && !modes::restricted() && !s.starting.load(Ordering::SeqCst) {
                    let child_running = {
                        let mut guard = lock(&s.owned);
                        guard.as_mut().map(|o| server::exited(&mut o.child).is_none()).unwrap_or(false)
                    };
                    let crashed = !child_running && lock(&s.owned).is_some();
                    if crashed && !may_start_again(&mut lock(&s.crashes), Instant::now()) {
                        s.log.line("Studio stopped again within five minutes.");
                        server_ended(&app, &s);
                    } else if !child_running {
                        s.log.line("Studio stopped answering – reconnecting or starting it again.");
                        start(&app);
                    }
                }
            }
        }
    });
}

/// A server that ended by itself is started again once; after the second time within five minutes the person decides,
/// like in the Mac app. Otherwise a broken Studio would start for ever and never say so.
fn may_start_again(crashes: &mut Vec<Instant>, now: Instant) -> bool {
    crashes.retain(|at| now.duration_since(*at) < Duration::from_secs(300));
    crashes.push(now);
    crashes.len() == 1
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
    server::stop(owned, s.port(), &s.log, Haste::Patient);
    start(app);
    true
}

// ---- Security modes -----------------------------------------------------------------------------

/// Every second under the supervisor: did the page ask for another mode, did the server end?
pub fn watch_mode(app: AppHandle) {
    thread::spawn(move || loop {
        thread::sleep(Duration::from_secs(1));
        let s = shared(&app);
        if s.ending.load(Ordering::SeqCst) {
            return;
        }
        if s.starting.load(Ordering::SeqCst) || !matches!(current_view(&s), View::Studio) {
            continue;
        }
        if modes::restricted() && server_ended(&app, &s) {
            continue;
        }
        let token = lock(&s.owned).as_ref().map(|owned| owned.token.clone());
        let Some(token) = token else { continue };
        if let Some(action) = status::pending(s.port(), &token) {
            // The page has asked the person already. An open question of the app goes first; the server keeps the wish.
            if action == "lock" || !s.quitting.swap(true, Ordering::SeqCst) {
                s.log.line(&format!("The page asked for: {action}."));
                end(&app, &s, Some(action), action == "lock");
            }
        }
    });
}

/// Enterprise: the lock when nobody uses the window. Studio's page counts down itself and is first (`IdleLock.tsx`).
/// This is for a page that is not there: the server ended, the page hangs, its process died. So the loop goes on in
/// every view, and it never waits for the page: without an answer the time simply runs on.
pub fn watch_idle(app: AppHandle) {
    thread::spawn(move || {
        let last = Arc::new(Mutex::new(Instant::now()));
        loop {
            thread::sleep(Duration::from_secs(5));
            let s = shared(&app);
            if s.ending.load(Ordering::SeqCst) {
                return;
            }
            let now = Instant::now();
            if s.starting.load(Ordering::SeqCst) {
                *lock(&last) = now; // a start has a time limit of its own
                continue;
            }
            let idle = now.saturating_duration_since(*lock(&last));
            if idle_over(idle, modes::idle_minutes()) {
                s.log.line(&format!("No input for {} s. The app locks the workspace.", idle.as_secs()));
                end(&app, &s, Some("lock"), true);
                return;
            }
            let Some(win) = app.get_webview_window(MAIN) else { continue };
            let seen = Arc::clone(&last);
            let _ = win.eval_with_callback("window.__cfIdle ? window.__cfIdle() : null", move |answer| {
                let mut last = lock(&seen);
                *last = latest_input(*last, now, &answer);
            });
        }
    });
}

/// The page is 30 s ahead, the same as in the supervisor.
fn idle_over(idle: Duration, minutes: u64) -> bool {
    idle >= Duration::from_secs(minutes * 60 + 30)
}

/// `answer`: seconds since the last input, counted by the page, for a question asked at `asked`. It can only bring the
/// known time forward, and never past the question: an answer that comes late proves nothing about the time since.
fn latest_input(known: Instant, asked: Instant, answer: &str) -> Instant {
    answer
        .trim()
        .parse::<f64>()
        .ok()
        .and_then(|seconds| Duration::try_from_secs_f64(seconds).ok())
        .and_then(|ago| asked.checked_sub(ago))
        .map_or(known, |input| input.max(known))
}

/// A server that ended by itself is shown and not started again (except after code 75): always in Offline and
/// Enterprise, in Standard when it happens again.
fn server_ended(app: &AppHandle, s: &Shared) -> bool {
    let (code, owned) = {
        let mut guard = lock(&s.owned);
        let Some(code) = guard.as_mut().and_then(|o| server::exited(&mut o.child)) else { return false };
        if server::is_restart_request(code) {
            return false; // `restart_requested` takes care of it
        }
        (code, guard.take())
    };
    if let Some(owned) = owned {
        server::stop(owned, s.port(), &s.log, Haste::Patient);
    }
    *lock(&s.last_status) = None;
    if !lock_refused(app, s, code) && !s.ending.load(Ordering::SeqCst) {
        set_view(app, s, View::Failed(StartError::Ended(code)));
    }
    true
}

/// Windows refused the lock, nothing was started: the supervisor shows what to do.
fn lock_refused(app: &AppHandle, s: &Shared, code: Option<i32>) -> bool {
    if !modes::restricted() || code != Some(server::LOCK_REFUSED_EXIT_CODE) {
        return false;
    }
    if !s.ending.swap(true, Ordering::SeqCst) {
        s.log.line("The lock of this mode was not possible. The app ends.");
        app.exit(server::LOCK_REFUSED_EXIT_CODE);
    }
    true
}

/// A line of the supervisor, or the end of the pipe to it.
pub fn obey(app: &AppHandle, order: Order) {
    let s = shared(app);
    let (word, reason) = match order {
        Order::Lock => (Some("lock"), "The supervisor locks the workspace."),
        Order::Policy => (Some("policy"), "The policy of the organization has changed."),
        Order::Orphaned => (None, "The supervisor is gone."),
    };
    if !s.ending.load(Ordering::SeqCst) {
        s.log.line(reason);
    }
    end(app, &s, word, true);
}

/// The menu: another mode, the lock, a backup. Runs on a thread of its own and may ask.
pub fn request_switch(app: &AppHandle, action: &'static str) {
    let s = shared(app);
    if let Some(menus) = lock(&s.menus).as_ref() {
        menus.check_current_mode();
    }
    if !modes::unified() || action == modes::current().name() {
        return;
    }
    if action == "lock" {
        end(app, &s, Some(action), true);
        return;
    }
    if s.quitting.swap(true, Ordering::SeqCst) {
        return;
    }
    let mut detail = l10n::switch_detail(action, modes::enterprise());
    for reason in concerns(app, &s) {
        detail = format!("{detail}\n\n{reason}");
    }
    if ask(app, &l10n::switch_title(), &detail, l10n::restart()) {
        end(app, &s, Some(action), false);
    } else {
        s.quitting.store(false, Ordering::SeqCst);
        refresh_tray(&s);
    }
}

// ---- First run ----------------------------------------------------------------------------------

/// Folder picker for the repo; the choice is saved to `<STUDIO_HOME>/desktop.json`.
pub fn choose_repo(app: &AppHandle) {
    if modes::restricted() {
        return;
    }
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

/// Window close, tray Quit, Ctrl+Q: if the shell started the server and Studio is busy, or the page holds work that is
/// not saved, ask first; then stop the server cleanly and exit. A Studio the shell did not start keeps running.
pub fn request_quit(app: &AppHandle) {
    let s = shared(app);
    if s.quitting.swap(true, Ordering::SeqCst) {
        return;
    }
    let app = app.clone();
    thread::spawn(move || {
        let s = shared(&app);
        let reasons = concerns(&app, &s);
        if !reasons.is_empty() && !ask(&app, &l10n::quit_anyway_title(), &reasons.join("\n\n"), l10n::quit()) {
            s.log.line("Quit cancelled.");
            s.quitting.store(false, Ordering::SeqCst);
            refresh_tray(&s);
            return;
        }
        end(&app, &s, None, false);
    });
}

/// What an end now would cost, one sentence each: work of the server this app started, and work only the page holds.
fn concerns(app: &AppHandle, s: &Shared) -> Vec<String> {
    let mut reasons = Vec::new();
    if lock(&s.owned).is_none() {
        return reasons;
    }
    if let Probe::Studio(value) = status::probe(s.port()) {
        let st = Status::from_json(&value);
        if let Some(lang) = st.language {
            adopt_language(app, s, lang);
        }
        reasons = st.closing;
    }
    if ask_page(app, s, "!!(window.studioUnsaved && window.studioUnsaved())", 2.0) {
        reasons.push(l10n::unsaved_work());
    }
    reasons
}

fn ask(app: &AppHandle, title: &str, detail: &str, yes: String) -> bool {
    show_main_window(app);
    let mut dialog = app
        .dialog()
        .message(detail)
        .title(title)
        .kind(MessageDialogKind::Warning)
        .buttons(MessageDialogButtons::OkCancelCustom(yes, l10n::cancel()));
    if let Some(win) = app.get_webview_window(MAIN) {
        dialog = dialog.parent(&win);
    }
    dialog.blocking_show()
}

/// Runs an expression in Studio's page. False if it is not true, or if the page does not answer in time.
fn ask_page(app: &AppHandle, s: &Shared, script: &str, seconds: f64) -> bool {
    if !matches!(current_view(s), View::Studio) {
        return false;
    }
    let Some(win) = app.get_webview_window(MAIN) else { return false };
    let (tx, rx) = mpsc::channel();
    let sent = win.eval_with_callback(script, move |answer| {
        let _ = tx.send(answer);
    });
    sent.is_ok() && rx.recv_timeout(Duration::from_secs_f64(seconds)).map(|answer| answer == "true").unwrap_or(false)
}

/// Lets the page store what is not saved yet (`window.studioFlush`, a promise). At most two seconds: a page that
/// hangs must not keep the workspace open.
fn flush_page(app: &AppHandle, s: &Shared) {
    const BEGIN: &str = "(function () { if (!window.studioFlush) return false; window.__cfFlushed = false; \
        Promise.resolve(window.studioFlush()).catch(function () {}).then(function () { window.__cfFlushed = true; }); \
        return true; })()";
    let deadline = Instant::now() + Duration::from_secs(2);
    if !ask_page(app, s, BEGIN, 1.0) {
        return;
    }
    while Instant::now() < deadline && !ask_page(app, s, "window.__cfFlushed === true", 0.5) {
        thread::sleep(Duration::from_millis(50));
    }
}

/// The end, for every reason: hide the window or show that it stops, save, stop the server, tell the supervisor what
/// comes next (`word`), exit with 0. Runs once; whoever comes first wins. Not on the main thread: it waits for it.
fn end(app: &AppHandle, s: &Shared, word: Option<&str>, urgent: bool) {
    if s.ending.swap(true, Ordering::SeqCst) {
        return;
    }
    let begun = Instant::now();
    save_window_state(app, s);
    if urgent {
        if let Some(win) = app.get_webview_window(MAIN) {
            let _ = win.hide();
        }
    }
    flush_page(app, s);
    if lock(&s.owned).is_some() {
        set_view(app, s, View::Stopping);
    }
    // A start that is on its way sees `ending`; without this wait its server would come up after the stop.
    while s.starting.load(Ordering::SeqCst) && begun.elapsed() < Duration::from_secs(10) {
        thread::sleep(Duration::from_millis(50));
    }
    let owned = lock(&s.owned).take();
    if let Some(owned) = owned {
        server::stop(owned, s.port(), &s.log, if urgent { Haste::Urgent } else { Haste::Patient });
    }
    s.log.line(&match word {
        Some(word) => format!("App ends, next: {word}."),
        None => "App quits.".to_string(),
    });
    if let Some(word) = word {
        if !channel::say(&format!("switch:{word}")) {
            s.log.line("The supervisor does not listen any more.");
        }
    }
    app.exit(0);
    // An open question of the system may hold the main thread; a lock does not wait for it.
    thread::sleep(Duration::from_secs(3));
    std::process::exit(0);
}

/// When the event loop ends: a server that is somehow still ours is stopped without waiting.
pub fn on_exit(app: &AppHandle) {
    let s = shared(app);
    let owned = lock(&s.owned).take();
    if let Some(owned) = owned {
        server::kill_now(owned, &s.log);
    }
}

/// The app's own state file, and the language before the server answers: test switch, last seen, then the system.
pub fn load_ui(app: &AppHandle) -> (Option<PathBuf>, UiState) {
    let file = app.path().app_config_dir().ok().map(|dir| dir.join("state.json"));
    let ui = file.as_deref().map(paths::read_ui_state).unwrap_or_default();
    let language = std::env::var("CLOUDFREE_LANG")
        .ok()
        .and_then(|v| Lang::parse(&v))
        .or_else(|| ui.language.as_deref().and_then(Lang::parse))
        .unwrap_or_else(l10n::system);
    l10n::set(language);
    (file, ui)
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
            let page = win.url().map(|u| is_page(&u, s.port())).unwrap_or(false);
            let _ = if page { win.reload() } else { win.navigate(studio_url(s.port())) };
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
    if modes::enterprise() {
        return; // the folder is inside the encrypted workspace
    }
    let s = shared(app);
    let dir = s.log.dir().to_path_buf();
    let _ = std::fs::create_dir_all(&dir);
    if let Err(err) = tauri_plugin_opener::open_path(&dir, None::<&str>) {
        s.log.line(&format!("Could not open the log folder: {err}"));
    }
}

/// "Open folder" below the note about a saved file.
fn open_downloads(app: &AppHandle, s: &Shared) {
    if modes::enterprise() {
        return; // the folder is inside the encrypted workspace
    }
    let (app, dir) = (app.clone(), s.downloads.clone());
    thread::spawn(move || {
        if let Err(err) = tauri_plugin_opener::open_path(&dir, None::<&str>) {
            log_line(&app, &format!("Could not open the Downloads folder: {err}"));
        }
    });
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

/// The page opens this address of Studio in a new window, and the app opens the Downloads folder instead.
const DOWNLOADS_PATH: &str = "/app/downloads";

/// Studio's page says in its own words what happens to a file (`useSavedFiles` in web/src/lib/savedFiles.ts).
/// `state`: "saving", "saved" or "failed".
fn tell_page(app: &AppHandle, s: &Shared, name: &str, state: &'static str) {
    if modes::enterprise() {
        return; // has its own text, and no folder to open
    }
    let folder = s.downloads.file_name().map(|n| n.to_string_lossy().into_owned()).unwrap_or_default();
    let detail = json!({ "name": name, "folder": folder, "state": state });
    let app = app.clone();
    // not from inside the call of the web view
    thread::spawn(move || {
        if let Some(win) = app.get_webview_window(MAIN) {
            let _ = win.eval(format!("window.dispatchEvent(new CustomEvent('studio:saved', {{ detail: {detail} }}))"));
        }
    });
}

/// Image export, ZIP and the like go straight into the Downloads folder under a unique name, and the page says so. In
/// Enterprise that folder is inside the encrypted workspace (`setup` in main.rs), and a short text says that.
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
            if let Some(name) = target.file_name() {
                tell_page(app, s, &name.to_string_lossy(), "saving");
            }
            *destination = target;
            true
        }
        DownloadEvent::Finished { path, success, .. } => {
            let name = path
                .as_ref()
                .and_then(|p| p.file_name())
                .map(|n| n.to_string_lossy().into_owned())
                .unwrap_or_default();
            tell_page(app, s, &name, if success { "saved" } else { "failed" });
            if success && modes::enterprise() {
                if let Some(win) = app.get_webview_window(MAIN) {
                    let text = Value::String(l10n::saved_in_workspace(&name));
                    let _ = win.eval(format!("window.__cfHint && window.__cfHint({text})"));
                }
            }
            if !success {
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
    fn a_studio_that_keeps_crashing_starts_again_once() {
        let first = Instant::now();
        let after = |seconds| first + Duration::from_secs(seconds);
        let mut crashes = Vec::new();
        assert!(may_start_again(&mut crashes, first));
        assert!(!may_start_again(&mut crashes, after(60)));
        assert!(!may_start_again(&mut crashes, after(200)), "Try Again does not start the count anew");
        assert!(may_start_again(&mut crashes, after(600)), "a crash now and then is none of the person's business");
    }

    #[test]
    fn the_lock_without_a_page() {
        let known = Instant::now();
        let asked = known + Duration::from_secs(100);
        let at = |seconds| known + Duration::from_secs(seconds);
        assert_eq!(latest_input(known, asked, "40"), at(60));
        assert_eq!(latest_input(known, asked, "0"), asked);
        // older than what is known, no input yet, no page, nonsense: the time runs on
        for answer in ["4000", "1e300", "null", "", "-3", "NaN", "inf", "\"0\""] {
            assert_eq!(latest_input(known, asked, answer), known, "{answer}");
        }
        assert!(!idle_over(Duration::from_secs(89), 1));
        assert!(idle_over(Duration::from_secs(90), 1));
        assert!(!idle_over(Duration::from_secs(300), 5), "the page is first");
    }

    #[test]
    fn navigation_policy() {
        assert_eq!(classify(&url("http://localhost:8790/chat"), 8790, false), Nav::Allow);
        assert_eq!(classify(&url("http://127.0.0.1:8790/"), 8790, false), Nav::Allow);
        assert_eq!(classify(&url("http://[::1]:8790/"), 8790, false), Nav::Allow);
        assert_eq!(classify(&splash_url(), 8790, false), Nav::Allow);
        assert_eq!(classify(&url("about:blank"), 8790, false), Nav::Allow);
        assert_eq!(classify(&url("http://localhost:3000/"), 8790, false), Nav::External);
        assert_eq!(classify(&url("https://huggingface.co/Qwen"), 8790, false), Nav::External);
        assert_eq!(classify(&url("mailto:a@example.org"), 8790, false), Nav::External);
        assert_eq!(classify(&url("file:///etc/passwd"), 8790, false), Nav::Block);
        assert_eq!(classify(&url("https://localhost:8790/"), 8790, false), Nav::External);
    }

    #[test]
    fn a_picture_is_no_page_of_studio() {
        for page in ["http://localhost:8790/", "http://127.0.0.1:8790/bild/B-0001", "http://localhost:8790/chat#workspace/compare"] {
            assert!(is_page(&url(page), 8790), "{page}");
        }
        for file in ["http://localhost:8790/media/B-0001.png", "http://127.0.0.1:8790/media/vorschau/a.webp", "http://localhost:8790/api/status"] {
            assert!(!is_page(&url(file), 8790), "{file}");
        }
        assert!(!is_page(&splash_url(), 8790));
    }

    #[test]
    fn only_the_bundled_page_is_local() {
        assert!(is_local(&splash_url()));
        let foreign = if cfg!(windows) { "tauri://localhost/index.html" } else { "http://tauri.localhost/index.html" };
        for other in [foreign, "http://tauri.localhost:8080/", "tauri://localhost:8080/", "https://tauri.localhost/", "tauri://other/"] {
            assert!(!is_local(&url(other)), "{other}");
        }
    }

    #[test]
    fn navigation_policy_of_offline_and_enterprise() {
        assert_eq!(classify(&url("http://127.0.0.1:8884/chat"), 8884, true), Nav::Allow);
        assert_eq!(classify(&splash_url(), 8884, true), Nav::Allow);
        assert_eq!(classify(&url("blob:http://127.0.0.1:8884/x"), 8884, true), Nav::Allow);
        for other in [
            "http://localhost:8884/",
            "http://[::1]:8884/",
            "http://127.0.0.1:8790/",
            "https://127.0.0.1:8884/",
            "https://huggingface.co/Qwen",
            "mailto:a@example.org",
            "file:///etc/passwd",
        ] {
            assert_eq!(classify(&url(other), 8884, true), Nav::Block, "{other}");
        }
    }

    #[test]
    fn the_session_cookie_stays_with_the_server() {
        let cookie = session_cookie("ab".to_string());
        assert_eq!(cookie.name_value(), ("studio_session", "ab"));
        assert_eq!((cookie.domain(), cookie.path()), (Some("127.0.0.1"), Some("/")));
        assert_eq!(cookie.http_only(), Some(true));
        assert_eq!(cookie.same_site(), Some(SameSite::Strict));
        assert!(cookie.max_age().is_none() && cookie.expires().is_none());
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
