//! Cloudfree Studio – the desktop shell for Windows and Linux (Tauri 2).
//!
//! On launch it starts the local Studio server (`start.ps1` / `start.sh` in the repo) or attaches to
//! one that already runs, and shows http://localhost:<port> in its own window. Closing the window or
//! Quit stops the server again, but only if the shell started it. The shell's own texts follow the
//! Studio language (English by default, German optional). Built only in GitHub Actions.

// No console window next to the app in release builds on Windows.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod diag;
mod l10n;
mod log;
mod paths;
mod server;
mod shell;
mod status;
mod tray;

use std::sync::atomic::{AtomicBool, AtomicU16, AtomicU32};
use std::sync::{Arc, Mutex};
use std::thread;

use tauri::webview::NewWindowResponse;
use tauri::{AppHandle, Manager, RunEvent, Webview, WebviewUrl, WebviewWindowBuilder, WindowEvent};

use shell::{Shared, MAIN};

/// Linux only: WebKitGTK has no built-in F5 (Windows' WebView2 has it). Runs in every page of the
/// window, but uses no IPC: it only reloads the page.
#[cfg(target_os = "linux")]
const F5_RELOAD: &str = "window.addEventListener('keydown', function (e) { if (e.key === 'F5' && !e.ctrlKey && !e.altKey && !e.metaKey && !e.shiftKey) { e.preventDefault(); window.location.reload(); } }, true);";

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
        _ => {}
    });
}

fn setup(app: &mut tauri::App) -> Result<(), Box<dyn std::error::Error>> {
    let handle = app.handle().clone();
    let home = paths::studio_home();
    let app_log = log::AppLog::new(paths::log_dir(&home));
    app_log.line(&format!(
        "Cloudfree Studio desktop {} starting (STUDIO_HOME {}).",
        env!("CARGO_PKG_VERSION"),
        home.display()
    ));

    let ui_file = handle.path().app_config_dir().ok().map(|dir| dir.join("state.json"));
    let ui = ui_file.as_deref().map(paths::read_ui_state).unwrap_or_default();

    // Language before the server answers: test switch, last seen, then the system.
    let initial = std::env::var("CLOUDFREE_LANG")
        .ok()
        .and_then(|v| l10n::Lang::parse(&v))
        .or_else(|| ui.language.as_deref().and_then(l10n::Lang::parse))
        .unwrap_or_else(l10n::system);
    l10n::set(initial);

    let downloads = handle
        .path()
        .download_dir()
        .ok()
        .or_else(|| paths::home_dir().map(|h| h.join("Downloads")))
        .unwrap_or_else(|| home.clone());

    let shared = Arc::new(Shared {
        port: AtomicU16::new(paths::find_port(&home)),
        repo: Mutex::new(paths::find_repo(&home)),
        home,
        log: app_log,
        owned: Mutex::new(None),
        view: Mutex::new(shell::View::Starting),
        quitting: AtomicBool::new(false),
        starting: AtomicBool::new(false),
        choosing: AtomicBool::new(false),
        ui: Mutex::new(ui.clone()),
        ui_file,
        menus: Mutex::new(None),
        last_status: Mutex::new(None),
        downloads,
        misses: AtomicU32::new(0),
        diagnostics: Mutex::new(None),
    });
    app.manage(shared.clone());

    let (menus, window_menu) = tray::build(&handle)?;
    *shell::lock(&shared.menus) = Some(menus);

    let nav = (handle.clone(), shared.clone());
    let popup = (handle.clone(), shared.clone());
    let downloads = (handle.clone(), shared.clone());
    #[allow(unused_mut)]
    let mut builder = WebviewWindowBuilder::new(app, MAIN, WebviewUrl::App("index.html".into()))
        .title("Cloudfree Studio")
        .inner_size(ui.width, ui.height)
        .min_inner_size(900.0, 600.0)
        .maximized(ui.maximized)
        .center()
        .menu(window_menu)
        .on_navigation(move |url| shell::on_navigation(&nav.0, &nav.1, url))
        .on_new_window(move |url, _features| {
            shell::on_new_window(&popup.0, &popup.1, url);
            NewWindowResponse::Deny
        })
        .on_download(move |_webview, event| shell::on_download(&downloads.0, &downloads.1, event));
    #[cfg(target_os = "linux")]
    {
        builder = builder.initialization_script(F5_RELOAD);
    }
    let window = builder.build()?;
    if (ui.zoom - 1.0).abs() > 0.01 {
        let _ = window.set_zoom(ui.zoom);
    }

    shell::refresh_tray(&shared);
    shell::start(&handle);
    shell::spawn_status_poller(handle.clone());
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
        .build(tauri::generate_context!())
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
