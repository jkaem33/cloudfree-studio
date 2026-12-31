//! Cloudfree Studio – the desktop shell for Windows and Linux (Tauri 2).
//!
//! On launch it starts the local Studio server (`start.ps1` / `start.sh` in the repo) or attaches to
//! one that already runs, and shows http://localhost:<port> in its own window. Closing the window or
//! Quit stops the server again, but only if the shell started it. The shell's own texts follow the
//! Studio language (English by default, German optional). Built only in GitHub Actions.
//!
//! A packaged app hands over to the mode supervisor first (`modes.rs`), which starts this program again: as the window
//! of a security mode, as one of its dialogs (`dialog.rs`) or to bring the open window to the front.

// No console window next to the app in release builds on Windows.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod channel;
mod diag;
mod dialog;
mod l10n;
mod log;
mod modes;
mod paths;
mod server;
mod sha256;
mod shell;
mod status;
mod tray;

use std::sync::atomic::{AtomicBool, AtomicU16, AtomicU32, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

use modes::{Bundle, Launch, Mode};
use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, RunEvent, Webview, WebviewUrl, WebviewWindowBuilder, WindowEvent};

use shell::{Shared, MAIN};

/// WebKitGTK has no built-in F5. WebView2 has it, but not in Enterprise, where its own shortcuts are off (Ctrl+S,
/// Ctrl+P). Runs in every page of the window, but uses no IPC: it only reloads the page.
const F5_RELOAD: &str = "window.addEventListener('keydown', function (e) { if (e.key === 'F5' && !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey) { e.preventDefault(); window.location.reload(); } }, true);";

/// Studio's page knows whose window it is in: no window beside it, no notifications, and it says where a file was
/// saved (`shellApp` in web/src/lib/shellApp.ts).
const APP_MARK: &str = "window.__cloudfreeApp = 'desktop';";

/// Commands are for the bundled page only; Studio (a remote origin for Tauri) has no IPC access by
/// the capability file, and every command checks the caller's URL once more.
fn local_only(webview: &Webview) -> Result<(), String> {
    match webview.url() {
        Ok(url) if shell::is_local(&url) => Ok(()),
        _ => Err("not allowed".to_string()),
    }
}

#[tauri::command]
async fn get_view(webview: Webview, state: tauri::State<'_, Arc<Shared>>) -> Result<serde_json::Value, String> {
    local_only(&webview)?;
    static ASKED: AtomicBool = AtomicBool::new(false);
    if !ASKED.swap(true, Ordering::SeqCst) {
        state.log.line("The start page is open."); // desktop/tests/smoke_linux.sh waits for it
    }
    Ok(shell::view_json(&state))
}

#[tauri::command]
async fn retry(app: AppHandle, webview: Webview) -> Result<(), String> {
    local_only(&webview)?;
    shell::start(&app);
    Ok(())
}

#[tauri::command]
async fn open_log(app: AppHandle, webview: Webview) -> Result<(), String> {
    local_only(&webview)?;
    shell::open_logs(&app);
    Ok(())
}

#[tauri::command]
async fn open_log_folder(app: AppHandle, webview: Webview) -> Result<(), String> {
    local_only(&webview)?;
    shell::open_logs(&app);
    Ok(())
}

/// Recovery screen: the server's diagnostics if a Studio answers, else local checks (blocks up to
/// a few seconds, so it runs on a blocking thread).
#[tauri::command]
async fn run_diagnostics(webview: Webview, state: tauri::State<'_, Arc<Shared>>) -> Result<serde_json::Value, String> {
    local_only(&webview)?;
    let shared = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let report = diag::run(&shared);
        report.to_json(shared.port())
    })
    .await
    .map_err(|e| e.to_string())
}

/// Recovery screen: the details for a bug report; the page puts them on the clipboard.
#[tauri::command]
async fn copy_details(webview: Webview, state: tauri::State<'_, Arc<Shared>>) -> Result<String, String> {
    local_only(&webview)?;
    if modes::enterprise() {
        return Err("not allowed".to_string());
    }
    let shared = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || diag::details(&shared))
        .await
        .map_err(|e| e.to_string())
}

#[tauri::command]
async fn choose_repo(app: AppHandle, webview: Webview) -> Result<(), String> {
    local_only(&webview)?;
    shell::choose_repo(&app);
    Ok(())
}

fn on_menu(app: &AppHandle, id: &str) {
    let app = app.clone();
    let id = id.to_string();
    // Off the main thread: some actions wait for the server or for the main thread.
    thread::spawn(move || match id.as_str() {
        tray::ids::QUIT | tray::ids::TRAY_QUIT => shell::request_quit(&app),
        tray::ids::TRAY_OPEN => shell::show_main_window(&app),
        tray::ids::OPEN_BROWSER | tray::ids::TRAY_BROWSER => shell::open_in_browser(&app),
        tray::ids::SHOW_LOGS | tray::ids::TRAY_LOGS => shell::open_logs(&app),
        tray::ids::TRAY_UNLOAD => shell::unload_chat_model(&app),
        tray::ids::RELOAD => shell::reload(&app),
        tray::ids::ZOOM_IN => shell::zoom(&app, Some(0.1)),
        tray::ids::ZOOM_OUT => shell::zoom(&app, Some(-0.1)),
        tray::ids::ZOOM_RESET => shell::zoom(&app, None),
        tray::ids::FULL_SCREEN => shell::toggle_full_screen(&app),
        other => {
            if let Some(target) = tray::switch_target(other) {
                shell::request_switch(&app, target);
            }
        }
    });
}

fn setup(app: &mut tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    let handle = app.handle().clone();
    let home = paths::studio_home();
    let app_log = log::AppLog::new(paths::log_dir(&home));
    app_log.line(&format!(
        "Cloudfree Studio desktop {} starting (STUDIO_HOME {}, mode {}).",
        env!("CARGO_PKG_VERSION"),
        home.display(),
        modes::current().name()
    ));

    let (ui_file, ui) = shell::load_ui(&handle);

    let downloads = if modes::enterprise() {
        home.join("Downloads") // nothing leaves the encrypted workspace
    } else {
        handle
            .path()
            .download_dir()
            .ok()
            .or_else(|| paths::home_dir().map(|h| h.join("Downloads")))
            .unwrap_or_else(|| home.clone())
    };

    let bundled = handle.path().resource_dir().ok().map(|dir| paths::plain(dir).join("Studio"));
    let source = if modes::restricted() {
        // Never a folder that a file in STUDIO_HOME names: only the server that came with the app. CLOUDFREE_REPO
        // counts only in a build without one (desktop/tests).
        match bundled {
            Some(dir) if dir.is_dir() => Some(paths::RepoSource::Guess(dir)),
            missing => paths::env_repo().or(missing.map(paths::RepoSource::Guess)),
        }
    } else {
        match (paths::find_repo(&home), bundled) {
            (Some(explicit @ paths::RepoSource::Env(_)), _) => Some(explicit),
            (_, Some(dir)) if paths::repo_valid(&dir) => Some(paths::RepoSource::Guess(dir)),
            (source, _) => source,
        }
    };
    let shared = Arc::new(Shared {
        port: AtomicU16::new(paths::find_port(&home, modes::current().port())),
        repo: Mutex::new(source),
        home: home.clone(),
        log: app_log,
        owned: Mutex::new(None),
        view: Mutex::new(shell::View::Starting),
        quitting: AtomicBool::new(false),
        ending: AtomicBool::new(false),
        starting: AtomicBool::new(false),
        choosing: AtomicBool::new(false),
        ui: Mutex::new(ui.clone()),
        ui_file,
        menus: Mutex::new(None),
        last_status: Mutex::new(None),
        downloads,
        misses: AtomicU32::new(0),
        crashes: Mutex::new(Vec::new()),
        diagnostics: Mutex::new(None),
    });
    app.manage(shared.clone());

    let (menus, window_menu) = tray::build(&handle)?;
    *shell::lock(&shared.menus) = Some(menus);

    let nav = shared.clone();
    let popup = (handle.clone(), shared.clone());
    let downloads = (handle.clone(), shared.clone());
    let mut builder = WebviewWindowBuilder::new(app, MAIN, WebviewUrl::App("index.html".into()))
        .title("Cloudfree Studio")
        .inner_size(ui.width, ui.height)
        .min_inner_size(900.0, 600.0)
        .maximized(ui.maximized)
        .center()
        .menu(window_menu)
        .initialization_script(APP_MARK)
        .on_navigation(move |url| shell::on_navigation(&nav, url))
        .on_new_window(move |url, _features| {
            shell::on_new_window(&popup.0, &popup.1, url);
            NewWindowResponse::Deny
        })
        .on_download(move |_webview, event| shell::on_download(&downloads.0, &downloads.1, event));
    if cfg!(target_os = "linux") || modes::enterprise() {
        builder = builder.initialization_script(F5_RELOAD);
    }
    if modes::restricted() {
        builder = builder
            .initialization_script_for_all_frames(modes::NO_PEERS)
            .on_permission_request(|_webview, kind| shell::on_permission_request(kind))
            .general_autofill_enabled(false)
            .devtools(false);
        let app_data = handle.path().app_local_data_dir()?;
        if let Some(dir) = modes::web_data(modes::current(), &app_data, &home) {
            builder = builder.data_directory(dir);
        }
        // Windows: the web view is outside the lock of the server. On Linux the whole app is inside it.
        if cfg!(windows) {
            builder = builder.additional_browser_args(&modes::browser_args(shared.port()));
        }
    }
    if modes::enterprise() {
        builder = builder
            .incognito(true)
            .initialization_script_for_all_frames(modes::enterprise_script())
            .browser_accelerator_keys(false);
    }
    let window = builder.build()?;
    if (ui.zoom - 1.0).abs() > 0.01 {
        let _ = window.set_zoom(ui.zoom);
    }

    shell::refresh_tray(&shared);
    shell::start(&handle);
    shell::spawn_status_poller(handle.clone());
    if modes::unified() {
        shell::watch_mode(handle.clone());
        if modes::enterprise() {
            shell::watch_idle(handle.clone());
        }
        thread::spawn(move || match channel::input() {
            Some(input) => channel::read_orders(input, |order| shell::obey(&handle, order)),
            None => shell::obey(&handle, channel::Order::Orphaned),
        });
    }
    Ok(())
}

fn main() {
    // Linux with NVIDIA drivers: WebKitGTK's DMA-BUF renderer can leave the window blank.
    #[cfg(target_os = "linux")]
    {
        if std::env::var_os("WEBKIT_DISABLE_DMABUF_RENDERER").is_none() {
            std::env::set_var("WEBKIT_DISABLE_DMABUF_RENDERER", "1");
        }
    }

    let args: Vec<String> = std::env::args_os().map(|a| a.to_string_lossy().into_owned()).collect();
    let context: tauri::Context = tauri::generate_context!();
    let studio = tauri::utils::platform::resource_dir(context.package_info(), &tauri::utils::Env::default())
        .ok()
        .map(|dir| paths::plain(dir).join("Studio"));
    let bundle = studio.as_deref().map(modes::bundle).unwrap_or(Bundle::None);
    let refuse = |key: &str, detail: String| dialog::Kind::Notice { key: key.to_string(), detail };

    match modes::decide(&args, &modes::environment(), bundle) {
        Launch::Auth => std::process::exit(3),
        Launch::Dialog(name, details) => {
            let Some(kind) = dialog::Kind::parse(&name, &details) else {
                eprintln!("Unknown dialog: {name}");
                std::process::exit(1);
            };
            channel::prepare();
            dialog::run(context, kind, dialog::Reason::Asked);
        }
        Launch::Focus => {
            dialog::run(context, refuse("running", String::new()), dialog::Reason::Focus);
        }
        Launch::Refuse(key, detail) => {
            dialog::run(context, refuse(key, detail), dialog::Reason::Failure);
        }
        Launch::Supervisor => {
            // On Linux this process becomes the supervisor, so the line after it runs only on Windows or on an error.
            let started = studio.as_deref().map(modes::hand_over).unwrap_or_else(|| Err(String::new()));
            if let Err(reason) = started {
                dialog::run(context, refuse("supervisor", reason), dialog::Reason::Failure);
            }
        }
        Launch::Window(mode) => {
            if let Some(mode) = mode {
                channel::prepare();
                begin(mode);
            }
            window(context);
        }
    }
}

fn begin(mode: Mode) {
    let pinned = std::env::var("STUDIO_PINNED").map(|v| v == "1").unwrap_or(false);
    let policy = std::env::var("STUDIO_POLICY").ok();
    modes::begin(mode, pinned, policy.as_deref());
}

fn window(context: tauri::Context) {
    let app = tauri::Builder::default()
        // must be the first plugin: a second launch only brings the existing window to the front
        .plugin(tauri_plugin_single_instance::init(|app, _argv, _cwd| {
            shell::show_main_window(app);
        }))
        .plugin(tauri_plugin_dialog::init())
        .invoke_handler(tauri::generate_handler![
            get_view,
            retry,
            open_log,
            open_log_folder,
            run_diagnostics,
            copy_details,
            choose_repo
        ])
        .on_menu_event(|app, event| on_menu(app, event.id().0.as_str()))
        .on_window_event(|window, event| {
            if window.label() == MAIN {
                if let WindowEvent::CloseRequested { api, .. } = event {
                    api.prevent_close();
                    shell::request_quit(window.app_handle());
                }
            }
        })
        .setup(setup)
        .build(context)
        .expect("error while building Cloudfree Studio");

    app.run(|handle, event| match event {
        // Exit not started by the shell itself (app.exit(0) after the quit flow): run the quit flow.
        RunEvent::ExitRequested { code: None, api, .. } => {
            api.prevent_exit();
            shell::request_quit(handle);
        }
        RunEvent::Exit => shell::on_exit(handle),
        _ => {}
    });
}
