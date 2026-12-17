//! The window menu (File, View with the reload/zoom/full-screen shortcuts) and the tray icon.
//!
//! Shortcuts: Ctrl+R reload, Ctrl+= / Ctrl+- / Ctrl+0 zoom, F11 full screen, Ctrl+Q quit.
//! Studio's own shortcuts (Ctrl+K, Ctrl+1, Ctrl+2, Ctrl+,) are never bound here.

use tauri::menu::{Menu, MenuItem, PredefinedMenuItem, Submenu};
use tauri::tray::{MouseButton, MouseButtonState, TrayIcon, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Wry};

use crate::l10n;

pub mod ids {
    pub const OPEN_BROWSER: &str = "open-browser";
    pub const SHOW_LOGS: &str = "show-logs";
    pub const QUIT: &str = "quit";
    pub const RELOAD: &str = "reload";
    pub const ZOOM_IN: &str = "zoom-in";
    pub const ZOOM_OUT: &str = "zoom-out";
    pub const ZOOM_RESET: &str = "zoom-reset";
    pub const FULL_SCREEN: &str = "full-screen";
    pub const TRAY_OPEN: &str = "tray-open";
    pub const TRAY_STATUS: &str = "tray-status";
    pub const TRAY_UNLOAD: &str = "tray-unload";
    pub const TRAY_BROWSER: &str = "tray-open-browser";
    pub const TRAY_LOGS: &str = "tray-show-logs";
    pub const TRAY_QUIT: &str = "tray-quit";
}

/// Handles to every item whose text follows the language.
pub struct Menus {
    file: Submenu<Wry>,
    view: Submenu<Wry>,
    open_browser: MenuItem<Wry>,
    show_logs: MenuItem<Wry>,
    quit: MenuItem<Wry>,
    reload: MenuItem<Wry>,
    zoom_in: MenuItem<Wry>,
    zoom_out: MenuItem<Wry>,
    zoom_reset: MenuItem<Wry>,
    full_screen: MenuItem<Wry>,
    tray_open: MenuItem<Wry>,
    tray_status: MenuItem<Wry>,
    tray_unload: MenuItem<Wry>,
    tray_browser: MenuItem<Wry>,
    tray_logs: MenuItem<Wry>,
    tray_quit: MenuItem<Wry>,
    _tray: Option<TrayIcon<Wry>>,
}

/// Builds the window menu (returned for the window builder) and the tray icon.
pub fn build(app: &AppHandle) -> tauri::Result<(Menus, Menu<Wry>)> {
    let item = |id: &str, text: String, accel: Option<&str>| MenuItem::with_id(app, id, text, true, accel);

    let open_browser = item(ids::OPEN_BROWSER, l10n::open_in_browser(), None)?;
    let show_logs = item(ids::SHOW_LOGS, l10n::show_logs(), None)?;
    let quit = item(ids::QUIT, l10n::quit_app(), Some("CmdOrCtrl+Q"))?;
    let file = Submenu::with_items(
        app,
        l10n::menu_file(),
        true,
        &[&open_browser, &show_logs, &PredefinedMenuItem::separator(app)?, &quit],
    )?;

    let reload = item(ids::RELOAD, l10n::reload(), Some("CmdOrCtrl+R"))?;
    let zoom_in = item(ids::ZOOM_IN, l10n::zoom_in(), Some("CmdOrCtrl+="))?;
    let zoom_out = item(ids::ZOOM_OUT, l10n::zoom_out(), Some("CmdOrCtrl+-"))?;
    let zoom_reset = item(ids::ZOOM_RESET, l10n::actual_size(), Some("CmdOrCtrl+0"))?;
    let full_screen = item(ids::FULL_SCREEN, l10n::full_screen(), Some("F11"))?;
    let view = Submenu::with_items(
        app,
        l10n::menu_view(),
        true,
        &[
            &reload,
            &PredefinedMenuItem::separator(app)?,
            &zoom_in,
            &zoom_out,
            &zoom_reset,
            &PredefinedMenuItem::separator(app)?,
            &full_screen,
        ],
    )?;
    let window_menu = Menu::with_items(app, &[&file, &view])?;

    let tray_status = MenuItem::with_id(app, ids::TRAY_STATUS, l10n::status_loading(), false, None::<&str>)?;
    let tray_open = item(ids::TRAY_OPEN, l10n::open_studio(), None)?;
    let tray_unload = MenuItem::with_id(app, ids::TRAY_UNLOAD, l10n::unload_chat_model(), false, None::<&str>)?;
    let tray_browser = item(ids::TRAY_BROWSER, l10n::open_in_browser(), None)?;
    let tray_logs = item(ids::TRAY_LOGS, l10n::show_logs(), None)?;
    let tray_quit = item(ids::TRAY_QUIT, l10n::quit_app(), None)?;
    let tray_menu = Menu::with_items(
        app,
        &[
            &tray_status,
            &PredefinedMenuItem::separator(app)?,
            &tray_open,
            &tray_unload,
            &tray_browser,
            &tray_logs,
            &PredefinedMenuItem::separator(app)?,
            &tray_quit,
        ],
    )?;

    // Linux needs libayatana-appindicator for the tray; without it the app still works (window + menu).
    let tray = TrayIconBuilder::with_id("main")
        .icon(tauri::include_image!("./icons/tray.png"))
        .tooltip("Cloudfree Studio")
        .menu(&tray_menu)
        .show_menu_on_left_click(false)
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                crate::shell::show_main_window(tray.app_handle());
            }
        })
        .build(app);
    let tray = match tray {
        Ok(tray) => Some(tray),
        Err(err) => {
            crate::shell::log_line(app, &format!("No tray icon: {err}"));
            None
        }
    };

    let menus = Menus {
        file,
        view,
        open_browser,
        show_logs,
        quit,
        reload,
        zoom_in,
        zoom_out,
        zoom_reset,
        full_screen,
        tray_open,
        tray_status,
        tray_unload,
        tray_browser,
        tray_logs,
        tray_quit,
        _tray: tray,
    };
    Ok((menus, window_menu))
}

impl Menus {
    /// Sets every title in the current language (after a language change).
    pub fn retitle(&self) {
        let _ = self.file.set_text(l10n::menu_file());
        let _ = self.view.set_text(l10n::menu_view());
        let _ = self.open_browser.set_text(l10n::open_in_browser());
        let _ = self.show_logs.set_text(l10n::show_logs());
        let _ = self.quit.set_text(l10n::quit_app());
        let _ = self.reload.set_text(l10n::reload());
        let _ = self.zoom_in.set_text(l10n::zoom_in());
        let _ = self.zoom_out.set_text(l10n::zoom_out());
        let _ = self.zoom_reset.set_text(l10n::actual_size());
        let _ = self.full_screen.set_text(l10n::full_screen());
        let _ = self.tray_open.set_text(l10n::open_studio());
        let _ = self.tray_unload.set_text(l10n::unload_chat_model());
        let _ = self.tray_browser.set_text(l10n::open_in_browser());
        let _ = self.tray_logs.set_text(l10n::show_logs());
        let _ = self.tray_quit.set_text(l10n::quit_app());
    }

    /// The disabled status line and whether "Unload Chat Model" can be used.
    pub fn set_status(&self, line: &str, can_unload: bool) {
        let _ = self.tray_status.set_text(line);
        let _ = self.tray_unload.set_enabled(can_unload);
    }
}
