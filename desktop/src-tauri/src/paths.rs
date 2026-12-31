//! Where things are: STUDIO_HOME, the repo, the port, the log folder and the shell's own state.
//!
//! The default STUDIO_HOME rule is the same in the server (`platform_support.default_home()`),
//! `setup.sh`, `setup.ps1` and here:
//! 1. `STUDIO_HOME` set and not empty: that folder (`~` expanded),
//! 2. Windows: `%LOCALAPPDATA%\CloudfreeStudio`,
//! 3. Linux: `~/Projekte/studio` if it already holds `data/`, `daten/`, `models/` or `modelle/`
//!    (v1.0 installs), else `${XDG_DATA_HOME:-~/.local/share}/cloudfree-studio`,
//! 4. macOS: `~/Projekte/studio`.
//!
//! The repo pointer is `<STUDIO_HOME>/desktop.json` = `{"repo": "<absolute repo path>", "port": 8790}`,
//! written by setup and by the shell's first-run folder picker.

use std::env;
use std::fs;
use std::io;
use std::path::{Path, PathBuf};

use serde_json::{Map, Value};

pub const DEFAULT_PORT: u16 = 8790;
pub const POINTER_FILE: &str = "desktop.json";

pub fn home_dir() -> Option<PathBuf> {
    #[cfg(windows)]
    let raw = env::var_os("USERPROFILE");
    #[cfg(not(windows))]
    let raw = env::var_os("HOME");
    raw.filter(|v| !v.is_empty()).map(PathBuf::from)
}

fn expand_tilde(raw: &str) -> PathBuf {
    if raw == "~" {
        if let Some(home) = home_dir() {
            return home;
        }
    }
    if let Some(rest) = raw.strip_prefix("~/").or_else(|| raw.strip_prefix("~\\")) {
        if let Some(home) = home_dir() {
            return home.join(rest);
        }
    }
    PathBuf::from(raw)
}

fn env_nonempty(name: &str) -> Option<String> {
    env::var(name).ok().map(|v| v.trim().to_string()).filter(|v| !v.is_empty())
}

/// STUDIO_HOME by the shared rule (see the module comment).
pub fn studio_home() -> PathBuf {
    if let Some(value) = env_nonempty("STUDIO_HOME") {
        return expand_tilde(&value);
    }
    default_home()
}

#[cfg(windows)]
fn default_home() -> PathBuf {
    if let Some(local) = env::var_os("LOCALAPPDATA").filter(|v| !v.is_empty()) {
        return PathBuf::from(local).join("CloudfreeStudio");
    }
    home_dir()
        .unwrap_or_default()
        .join("AppData")
        .join("Local")
        .join("CloudfreeStudio")
}

#[cfg(target_os = "macos")]
fn default_home() -> PathBuf {
    home_dir().unwrap_or_default().join("Projekte").join("studio")
}

#[cfg(all(unix, not(target_os = "macos")))]
fn default_home() -> PathBuf {
    let home = home_dir().unwrap_or_default();
    let v1 = home.join("Projekte").join("studio");
    if ["data", "daten", "models", "modelle"].iter().any(|name| v1.join(name).is_dir()) {
        return v1;
    }
    // The XDG spec ignores relative values (same as platform_support.default_home()).
    let base = env::var_os("XDG_DATA_HOME")
        .map(PathBuf::from)
        .filter(|p| p.is_absolute())
        .unwrap_or_else(|| home.join(".local").join("share"));
    base.join("cloudfree-studio")
}

/// Legacy (German) folder layout if `daten/` or `modelle/` exists; `STUDIO_LAYOUT=legacy|en` forces it.
/// Same rule as `config.detect_layout` on the server and `AppConfig.logDirectory` in the Mac app.
pub fn legacy_layout(home: &Path) -> bool {
    match env_nonempty("STUDIO_LAYOUT").map(|v| v.to_lowercase()).as_deref() {
        Some("legacy") => true,
        Some("en") => false,
        _ => home.join("daten").is_dir() || home.join("modelle").is_dir(),
    }
}

/// The server's log folder: `daten/logs` (legacy layout) or `data/logs`. `app.log` lives there.
pub fn log_dir(home: &Path) -> PathBuf {
    home.join(if legacy_layout(home) { "daten" } else { "data" }).join("logs")
}

/// The script the shell starts: `start.ps1` on Windows, `start.sh` elsewhere.
pub fn start_script_name() -> &'static str {
    if cfg!(windows) {
        "start.ps1"
    } else {
        "start.sh"
    }
}

pub fn start_script(repo: &Path) -> PathBuf {
    repo.join(start_script_name())
}

/// Windows names the folder of the installed app `\\?\C:\...`. Windows PowerShell 5.1 finds no drive in that form, so
/// start.ps1 would end at its first `Join-Path $PSScriptRoot`.
pub fn plain(path: PathBuf) -> PathBuf {
    let short = path.to_str().and_then(|text| text.strip_prefix(r"\\?\")).map(|rest| match rest.strip_prefix(r"UNC\") {
        Some(share) => PathBuf::from(format!(r"\\{share}")),
        None => PathBuf::from(rest),
    });
    short.unwrap_or(path)
}

/// A repo is usable if it has the server project and the start script for this OS.
pub fn repo_valid(repo: &Path) -> bool {
    repo.join("server").join("pyproject.toml").is_file() && start_script(repo).is_file()
}

/// What a pointer file says. Missing or broken files give an empty pointer.
#[derive(Default, Clone, Debug)]
pub struct Pointer {
    pub repo: Option<PathBuf>,
    pub port: Option<u16>,
}

fn parse_port(value: &Value) -> Option<u16> {
    match value {
        Value::Number(n) => n.as_u64().filter(|p| (1..=65535).contains(p)).map(|p| p as u16),
        Value::String(s) => s.trim().parse::<u16>().ok().filter(|p| *p > 0),
        _ => None,
    }
}

pub fn read_pointer(file: &Path) -> Pointer {
    let Ok(text) = fs::read_to_string(file) else {
        return Pointer::default();
    };
    let Ok(Value::Object(map)) = serde_json::from_str::<Value>(text.trim_start_matches('\u{feff}')) else {
        return Pointer::default();
    };
    let repo = map
        .get("repo")
        .and_then(Value::as_str)
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(expand_tilde);
    let port = map.get("port").and_then(parse_port);
    Pointer { repo, port }
}

/// Pointer files, strongest first: `<STUDIO_HOME>/desktop.json`, then one next to the executable
/// (for a portable copy of the app).
pub fn pointers(home: &Path) -> Vec<Pointer> {
    let mut out = vec![read_pointer(&home.join(POINTER_FILE))];
    if let Some(dir) = env::current_exe().ok().and_then(|exe| exe.parent().map(Path::to_path_buf)) {
        out.push(read_pointer(&dir.join(POINTER_FILE)));
    }
    out
}

/// Where the repo came from; an explicit CLOUDFREE_REPO that is wrong is an error, a stale pointer
/// only asks the person again.
#[derive(Clone, Debug)]
pub enum RepoSource {
    Env(PathBuf),
    Pointer(PathBuf),
    Guess(PathBuf),
}

impl RepoSource {
    pub fn path(&self) -> &Path {
        match self {
            RepoSource::Env(p) | RepoSource::Pointer(p) | RepoSource::Guess(p) => p,
        }
    }
}

/// CLOUDFREE_REPO, for tests and for working on the code.
pub fn env_repo() -> Option<RepoSource> {
    env_nonempty("CLOUDFREE_REPO").map(|value| RepoSource::Env(expand_tilde(&value)))
}

pub fn find_repo(home: &Path) -> Option<RepoSource> {
    if let Some(source) = env_repo() {
        return Some(source);
    }
    for pointer in pointers(home) {
        if let Some(repo) = pointer.repo {
            return Some(RepoSource::Pointer(repo));
        }
    }
    // An install that keeps the repo inside STUDIO_HOME (the layout of ~/Projekte/studio/website).
    let guess = home.join("website");
    if repo_valid(&guess) {
        return Some(RepoSource::Guess(guess));
    }
    None
}

/// `fixed`: the port of Offline and Enterprise, which no pointer file changes.
pub fn find_port(home: &Path, fixed: Option<u16>) -> u16 {
    if let Some(port) = env_nonempty("STUDIO_PORT").and_then(|v| v.parse::<u16>().ok()).filter(|p| *p > 0) {
        return port;
    }
    if let Some(port) = fixed {
        return port;
    }
    pointers(home)
        .into_iter()
        .find_map(|p| p.port)
        .unwrap_or(DEFAULT_PORT)
}

/// Writes `<home>/desktop.json` (keeps other keys that are already there).
pub fn write_pointer(home: &Path, repo: &Path, port: u16) -> io::Result<()> {
    fs::create_dir_all(home)?;
    let file = home.join(POINTER_FILE);
    let mut map = match fs::read_to_string(&file)
        .ok()
        .and_then(|text| serde_json::from_str::<Value>(text.trim_start_matches('\u{feff}')).ok())
    {
        Some(Value::Object(map)) => map,
        _ => Map::new(),
    };
    map.insert("repo".into(), Value::String(repo.to_string_lossy().into_owned()));
    map.insert("port".into(), Value::from(port));
    write_json(&file, &Value::Object(map))
}

/// Writes JSON through a temporary file and a rename, so a crash never leaves half a file.
pub fn write_json(file: &Path, value: &Value) -> io::Result<()> {
    let mut text = serde_json::to_string_pretty(value).map_err(io::Error::other)?;
    text.push('\n');
    let tmp = file.with_extension("json.tmp");
    fs::write(&tmp, text.as_bytes())?;
    fs::rename(&tmp, file)
}

/// The shell's own state (`state.json` in the Tauri app config folder): language last seen, window
/// size and page zoom. Nothing of the person's Studio data.
#[derive(Clone, Debug)]
pub struct UiState {
    pub language: Option<String>,
    pub width: f64,
    pub height: f64,
    pub maximized: bool,
    pub zoom: f64,
}

impl Default for UiState {
    fn default() -> Self {
        UiState { language: None, width: 1320.0, height: 860.0, maximized: false, zoom: 1.0 }
    }
}

pub fn read_ui_state(file: &Path) -> UiState {
    let mut state = UiState::default();
    let Some(Value::Object(map)) = fs::read_to_string(file).ok().and_then(|t| serde_json::from_str::<Value>(&t).ok()) else {
        return state;
    };
    state.language = map.get("language").and_then(Value::as_str).map(str::to_string);
    if let Some(w) = map.get("width").and_then(Value::as_f64).filter(|w| (600.0..=20000.0).contains(w)) {
        state.width = w;
    }
    if let Some(h) = map.get("height").and_then(Value::as_f64).filter(|h| (400.0..=20000.0).contains(h)) {
        state.height = h;
    }
    state.maximized = map.get("maximized").and_then(Value::as_bool).unwrap_or(false);
    if let Some(z) = map.get("zoom").and_then(Value::as_f64).filter(|z| (0.5..=3.0).contains(z)) {
        state.zoom = z;
    }
    state
}

pub fn write_ui_state(file: &Path, state: &UiState) -> io::Result<()> {
    if let Some(dir) = file.parent() {
        fs::create_dir_all(dir)?;
    }
    let mut map = Map::new();
    if let Some(lang) = &state.language {
        map.insert("language".into(), Value::String(lang.clone()));
    }
    map.insert("width".into(), Value::from(state.width.round()));
    map.insert("height".into(), Value::from(state.height.round()));
    map.insert("maximized".into(), Value::Bool(state.maximized));
    map.insert("zoom".into(), Value::from((state.zoom * 10.0).round() / 10.0));
    write_json(file, &Value::Object(map))
}

/// Extra PATH entries for a child started from the desktop (no terminal profile was read):
/// where uv, node and npm usually live. Appended after the inherited PATH, so the person's own
/// order wins.
pub fn extra_path_entries() -> Vec<PathBuf> {
    let mut out = Vec::new();
    let home = home_dir();
    #[cfg(windows)]
    {
        if let Some(h) = &home {
            out.push(h.join(".local").join("bin"));
            out.push(h.join(".cargo").join("bin"));
        }
        if let Some(local) = env::var_os("LOCALAPPDATA").filter(|v| !v.is_empty()) {
            out.push(PathBuf::from(local).join("Microsoft").join("WinGet").join("Links"));
        }
        if let Some(pf) = env::var_os("ProgramFiles").filter(|v| !v.is_empty()) {
            out.push(PathBuf::from(pf).join("nodejs"));
        }
        if let Some(roaming) = env::var_os("APPDATA").filter(|v| !v.is_empty()) {
            out.push(PathBuf::from(roaming).join("npm"));
        }
    }
    #[cfg(not(windows))]
    {
        if let Some(h) = &home {
            out.push(h.join(".local").join("bin"));
            out.push(h.join(".cargo").join("bin"));
        }
        out.push(PathBuf::from("/usr/local/bin"));
        out.push(PathBuf::from("/home/linuxbrew/.linuxbrew/bin"));
    }
    out
}

/// The AppImage mount point while the app runs as an AppImage (Linux), else None.
pub fn appimage_dir() -> Option<PathBuf> {
    if env::var_os("APPIMAGE").filter(|v| !v.is_empty()).is_none() {
        return None;
    }
    env::var_os("APPDIR").filter(|v| !v.is_empty()).map(PathBuf::from)
}

/// The entries of a path list variable that do not point into the AppImage (None if none is left).
pub fn without_appimage_entries(value: &std::ffi::OsStr, appdir: &Path) -> Option<std::ffi::OsString> {
    let kept: Vec<PathBuf> = env::split_paths(value).filter(|p| !p.starts_with(appdir)).collect();
    if kept.is_empty() {
        None
    } else {
        env::join_paths(kept).ok()
    }
}

/// The inherited PATH (without AppImage entries) plus the entries above that are missing.
pub fn child_path() -> Option<std::ffi::OsString> {
    let appdir = appimage_dir();
    let mut parts: Vec<PathBuf> = env::var_os("PATH")
        .map(|p| env::split_paths(&p).filter(|e| appdir.as_ref().map_or(true, |a| !e.starts_with(a))).collect())
        .unwrap_or_default();
    for extra in extra_path_entries() {
        let known = parts.iter().any(|p| same_path(p, &extra));
        if !known && extra.is_dir() {
            parts.push(extra);
        }
    }
    env::join_paths(parts).ok()
}

fn same_path(a: &Path, b: &Path) -> bool {
    if cfg!(windows) {
        a.to_string_lossy().trim_end_matches('\\').eq_ignore_ascii_case(b.to_string_lossy().trim_end_matches('\\'))
    } else {
        a == b
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pointer_round_trip() {
        let dir = env::temp_dir().join(format!("cloudfree-desktop-test-{}", std::process::id()));
        let repo = dir.join("repo");
        write_pointer(&dir, &repo, 8811).unwrap();
        let pointer = read_pointer(&dir.join(POINTER_FILE));
        assert_eq!(pointer.repo.as_deref(), Some(repo.as_path()));
        assert_eq!(pointer.port, Some(8811));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn broken_pointer_is_empty() {
        let dir = env::temp_dir().join(format!("cloudfree-desktop-broken-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join(POINTER_FILE), "{not json").unwrap();
        let pointer = read_pointer(&dir.join(POINTER_FILE));
        assert!(pointer.repo.is_none() && pointer.port.is_none());
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn plain_paths() {
        assert_eq!(plain(PathBuf::from(r"\\?\C:\Program Files\Cloudfree Studio")), Path::new(r"C:\Program Files\Cloudfree Studio"));
        assert_eq!(plain(PathBuf::from(r"\\?\UNC\server\share\app")), Path::new(r"\\server\share\app"));
        for same in [r"D:\Studio", r"\\server\share", "/usr/lib/Cloudfree Studio"] {
            assert_eq!(plain(PathBuf::from(same)), Path::new(same));
        }
    }

    #[test]
    fn port_values() {
        assert_eq!(parse_port(&Value::from(8790)), Some(8790));
        assert_eq!(parse_port(&Value::from("8800")), Some(8800));
        assert_eq!(parse_port(&Value::from(0)), None);
        assert_eq!(parse_port(&Value::from(70000)), None);
    }
}
