//! The security modes of the packaged app (Standard, Offline, Enterprise) as the window sees them.
//!
//! The person starts the app without any mode. If the package holds the mode supervisor (`Studio/studio_modes.py`),
//! the app starts that one and ends. The supervisor asks what it needs to know (`dialog.rs`), locks the network,
//! opens the encrypted workspace and starts the app again with `STUDIO_UNIFIED=1` and `STUDIO_MODE`. A checkout
//! without a package has no supervisor and runs as Standard always did.
//!
//! Whatever is unclear ends with a text. No path leads from a failure to a window with fewer rules.
//! The rules of a mode: `docs/MODES.md`; the counterpart on the Mac: `mac-app/Sources/AppConfig.swift`.

use std::path::{Path, PathBuf};
use std::process::Command;
use std::sync::OnceLock;

use serde_json::{json, Value};

use crate::l10n::{self, Lang};
use crate::paths;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Mode {
    Standard,
    Offline,
    Enterprise,
}

impl Mode {
    pub const ALL: [Mode; 3] = [Mode::Standard, Mode::Offline, Mode::Enterprise];

    pub fn parse(name: &str) -> Option<Mode> {
        Mode::ALL.into_iter().find(|mode| mode.name() == name)
    }

    pub fn name(self) -> &'static str {
        match self {
            Mode::Standard => "standard",
            Mode::Offline => "offline",
            Mode::Enterprise => "enterprise",
        }
    }

    /// Offline and Enterprise: no network, a session key, never a foreign server.
    pub fn restricted(self) -> bool {
        self != Mode::Standard
    }

    /// The port of its own, so that two modes never share a web view origin. None = as without modes.
    pub fn port(self) -> Option<u16> {
        match self {
            Mode::Standard => None,
            Mode::Offline => Some(8886),
            Mode::Enterprise => Some(8884),
        }
    }
}

/// What the supervisor told this window. Set once at the start; absent when there is no supervisor.
struct Session {
    mode: Mode,
    /// The policy of the organization leaves only Enterprise.
    pinned: bool,
    /// The policy allows a copy of the encrypted workspace.
    backup: bool,
    /// Enterprise: minutes without input until the lock.
    idle: u64,
}

static SESSION: OnceLock<Session> = OnceLock::new();

pub fn begin(mode: Mode, pinned: bool, policy: Option<&str>) {
    let _ = SESSION.set(Session { mode, pinned, backup: policy_allows_backup(policy), idle: policy_idle(policy) });
}

/// Does a supervisor run this window?
pub fn unified() -> bool {
    SESSION.get().is_some()
}

pub fn current() -> Mode {
    SESSION.get().map(|s| s.mode).unwrap_or(Mode::Standard)
}

pub fn restricted() -> bool {
    current().restricted()
}

pub fn enterprise() -> bool {
    current() == Mode::Enterprise
}

pub fn pinned() -> bool {
    SESSION.get().map(|s| s.pinned).unwrap_or(false)
}

pub fn backup_allowed() -> bool {
    SESSION.get().map(|s| s.backup).unwrap_or(false)
}

pub fn idle_minutes() -> u64 {
    SESSION.get().map(|s| s.idle).unwrap_or(IDLE_MINUTES)
}

/// Without a policy, or with one that says nothing usable: as in `studio_modes.py`.
const IDLE_MINUTES: u64 = 5;

fn policy_idle(policy: Option<&str>) -> u64 {
    policy
        .and_then(|text| serde_json::from_str::<Value>(text).ok())
        .and_then(|value| value.get("idle_minutes").and_then(Value::as_u64))
        .filter(|minutes| (1..=60).contains(minutes))
        .unwrap_or(IDLE_MINUTES)
}

fn policy_allows_backup(policy: Option<&str>) -> bool {
    policy
        .and_then(|text| serde_json::from_str::<Value>(text).ok())
        .and_then(|value| value.get("backup").and_then(Value::as_bool))
        .unwrap_or(false)
}

// ---- What this start is -------------------------------------------------------------------------

/// The server that came with the app.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Bundle {
    /// A build without a server, or an app that was never packaged.
    None,
    /// Server and supervisor are there.
    Ready,
    /// There is a packaged runtime, but the supervisor or its Python is missing.
    Incomplete,
}

/// The part of the environment that decides.
#[derive(Default, Debug)]
pub struct Found {
    pub unified: bool,
    pub mode: Option<String>,
    pub home: bool,
    pub focus: bool,
    pub own_repo: bool,
}

#[derive(PartialEq, Eq, Debug)]
pub enum Launch {
    /// `--studio-auth`: no fingerprint reader or face camera is used on Windows and Linux.
    Auth,
    /// `--studio-dialog <kind> [details]`
    Dialog(String, Vec<String>),
    /// Bring the running window to the front and end.
    Focus,
    /// The window, under a supervisor (Some) or on its own (None).
    Window(Option<Mode>),
    /// Hand over to the supervisor.
    Supervisor,
    /// Say why and end: the key of a notice and its detail.
    Refuse(&'static str, String),
}

pub fn decide(args: &[String], found: &Found, bundle: Bundle) -> Launch {
    if args.iter().any(|a| a == "--studio-auth") {
        return Launch::Auth;
    }
    if let Some(at) = args.iter().position(|a| a == "--studio-dialog") {
        let kind = args.get(at + 1).cloned().unwrap_or_default();
        return Launch::Dialog(kind, args.iter().skip(at + 2).cloned().collect());
    }
    if found.unified {
        let name = found.mode.clone().unwrap_or_default();
        return match Mode::parse(&name) {
            Some(_) if !found.home => Launch::Refuse("supervisor", "STUDIO_HOME".to_string()),
            Some(mode) => Launch::Window(Some(mode)),
            None => Launch::Refuse("supervisor", format!("STUDIO_MODE={name}")),
        };
    }
    if found.focus {
        return Launch::Focus;
    }
    if found.own_repo {
        return Launch::Window(None);
    }
    match bundle {
        Bundle::Ready => Launch::Supervisor,
        Bundle::Incomplete => Launch::Refuse("signature", String::new()),
        Bundle::None => Launch::Window(None),
    }
}

fn filled(name: &str) -> Option<String> {
    std::env::var(name).ok().filter(|v| !v.trim().is_empty())
}

pub fn environment() -> Found {
    Found {
        unified: filled("STUDIO_UNIFIED").is_some(),
        mode: filled("STUDIO_MODE"),
        home: filled("STUDIO_HOME").is_some(),
        focus: filled("CLOUDFREE_FOCUS").is_some(),
        own_repo: filled("CLOUDFREE_REPO").is_some(),
    }
}

// ---- The supervisor -----------------------------------------------------------------------------

/// The Python that came with the app.
pub fn python(studio: &Path) -> PathBuf {
    let runtime = studio.join("runtime");
    if cfg!(windows) {
        runtime.join("python.exe")
    } else {
        runtime.join("bin").join("python3.13")
    }
}

fn supervisor(studio: &Path) -> PathBuf {
    studio.join("studio_modes.py")
}

/// The part of the supervisor for this system.
const BACKEND: &str = if cfg!(windows) { "modes_windows.py" } else { "modes_linux.py" };

pub fn bundle(studio: &Path) -> Bundle {
    if !studio.join("runtime").is_dir() {
        return Bundle::None;
    }
    // On Linux nobody is left to show a text once this process has become a supervisor that cannot run.
    let files = [supervisor(studio), studio.join(BACKEND), python(studio)];
    if files.iter().all(|file| file.is_file()) && paths::repo_valid(studio) {
        Bundle::Ready
    } else {
        Bundle::Incomplete
    }
}

fn supervisor_command(studio: &Path) -> Result<Command, String> {
    let app = std::env::current_exe().map_err(|e| e.to_string())?;
    let mut cmd = Command::new(python(studio));
    cmd.arg("-IB").arg(supervisor(studio)).env("CLOUDFREE_APP_BINARY", app);
    Ok(cmd)
}

/// Linux: this process becomes the supervisor. Returns only if that failed.
#[cfg(not(windows))]
pub fn hand_over(studio: &Path) -> Result<(), String> {
    use std::os::unix::process::CommandExt;
    let mut cmd = supervisor_command(studio)?;
    Err(cmd.exec().to_string())
}

/// Windows: starts the supervisor without a console window. One that ends at once with a failure did not start.
#[cfg(windows)]
pub fn hand_over(studio: &Path) -> Result<(), String> {
    use std::os::windows::process::CommandExt;
    use std::process::Stdio;
    use std::time::Duration;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    let mut cmd = supervisor_command(studio)?;
    cmd.stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null()).creation_flags(CREATE_NO_WINDOW);
    let mut child = cmd.spawn().map_err(|e| e.to_string())?;
    for _ in 0..15 {
        std::thread::sleep(Duration::from_millis(100));
        match child.try_wait() {
            Ok(Some(status)) if status.success() => return Ok(()),
            Ok(Some(status)) => return Err(status.to_string()),
            _ => {}
        }
    }
    Ok(())
}

// ---- The web view -------------------------------------------------------------------------------

/// Offline and Enterprise, all frames.
pub const NO_PEERS: &str = include_str!("../scripts/no_peers.js");

/// Enterprise, all frames: the script with its texts in both languages, because the language can change later.
pub fn enterprise_script() -> String {
    format!("{}({});", include_str!("../scripts/enterprise.js").trim_end(), blocked_texts())
}

fn blocked_texts() -> Value {
    let texts = |lang: Lang| {
        json!({
            "copy": l10n::blocked("copy", lang),
            "print": l10n::blocked("print", lang),
            "drop": l10n::blocked("drop", lang),
            "dragstart": l10n::blocked("dragstart", lang),
            "contextmenu": l10n::blocked("contextmenu", lang),
        })
    };
    json!({ "en": texts(Lang::En), "de": texts(Lang::De) })
}

/// WebView2 runs outside the AppContainer of the server, so its network goes to a proxy that does not exist. Only
/// Studio's own address goes past it. `<-loopback>` takes back the rule that sends every loopback address past a
/// proxy. The two `.localhost` names are the app's own pages; Chromium resolves them to this computer in any case.
/// wry adds nothing of its own to arguments that are given here, so its default (the first one) is repeated.
pub fn browser_args(port: u16) -> String {
    [
        "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection".to_string(),
        "--proxy-server=socks5://127.0.0.1:9".to_string(),
        format!("--proxy-bypass-list=<-loopback>;127.0.0.1:{port};tauri.localhost;ipc.localhost"),
        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp".to_string(),
        "--disable-background-networking".to_string(),
        "--disable-component-update".to_string(),
        "--disable-domain-reliability".to_string(),
        "--disable-sync".to_string(),
        "--dns-prefetch-disable".to_string(),
        "--no-pings".to_string(),
        "--disable-quic".to_string(),
    ]
    .join(" ")
}

/// Where the web view keeps its files. None = the usual place. Web views with other arguments need another folder.
/// Enterprise keeps nothing (private mode); what WebView2 still writes stays inside the encrypted workspace.
pub fn web_data(mode: Mode, app_data: &Path, home: &Path) -> Option<PathBuf> {
    match mode {
        Mode::Standard => None,
        Mode::Offline => Some(app_data.join("offline")),
        Mode::Enterprise => Some(home.join("tmp").join("webview")),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(list: &[&str]) -> Vec<String> {
        list.iter().map(|s| s.to_string()).collect()
    }

    fn under(mode: &str) -> Found {
        Found { unified: true, mode: Some(mode.to_string()), home: true, ..Found::default() }
    }

    #[test]
    fn names_and_ports() {
        assert_eq!(Mode::parse("enterprise"), Some(Mode::Enterprise));
        assert_eq!(Mode::parse("Enterprise"), None);
        assert_eq!(Mode::parse(""), None);
        assert_eq!(Mode::Offline.port(), Some(8886));
        assert_eq!(Mode::Enterprise.port(), Some(8884));
        assert_eq!(Mode::Standard.port(), None);
        assert!(Mode::Offline.restricted() && !Mode::Standard.restricted());
    }

    #[test]
    fn a_start_by_the_person() {
        let plain = Found::default();
        assert_eq!(decide(&args(&["app"]), &plain, Bundle::Ready), Launch::Supervisor);
        assert_eq!(decide(&args(&["app"]), &plain, Bundle::None), Launch::Window(None));
        let own = Found { own_repo: true, ..Found::default() };
        assert_eq!(decide(&args(&["app"]), &own, Bundle::Ready), Launch::Window(None));
        let focus = Found { focus: true, ..Found::default() };
        assert_eq!(decide(&args(&["app"]), &focus, Bundle::Ready), Launch::Focus);
    }

    #[test]
    fn a_package_without_its_supervisor_never_opens() {
        let launch = decide(&args(&["app"]), &Found::default(), Bundle::Incomplete);
        assert!(matches!(launch, Launch::Refuse("signature", _)));
    }

    #[test]
    fn a_start_by_the_supervisor() {
        assert_eq!(decide(&args(&["app"]), &under("offline"), Bundle::Ready), Launch::Window(Some(Mode::Offline)));
        assert_eq!(decide(&args(&["app"]), &under("standard"), Bundle::Ready), Launch::Window(Some(Mode::Standard)));
        // an unknown mode or a missing folder never becomes Standard
        assert!(matches!(decide(&args(&["app"]), &under("strict"), Bundle::Ready), Launch::Refuse(..)));
        assert!(matches!(decide(&args(&["app"]), &under(""), Bundle::None), Launch::Refuse(..)));
        let homeless = Found { home: false, ..under("enterprise") };
        assert!(matches!(decide(&args(&["app"]), &homeless, Bundle::Ready), Launch::Refuse(..)));
    }

    #[test]
    fn dialogs() {
        assert_eq!(
            decide(&args(&["app", "--studio-dialog", "notice", "space", "/x y"]), &Found::default(), Bundle::Ready),
            Launch::Dialog("notice".into(), args(&["space", "/x y"]))
        );
        assert_eq!(
            decide(&args(&["app", "--studio-dialog"]), &Found::default(), Bundle::Ready),
            Launch::Dialog(String::new(), Vec::new())
        );
        assert_eq!(decide(&args(&["app", "--studio-auth"]), &under("offline"), Bundle::Ready), Launch::Auth);
    }

    #[test]
    fn the_bundle() {
        let dir = std::env::temp_dir().join(format!("cloudfree-bundle-{}", std::process::id()));
        assert_eq!(bundle(&dir), Bundle::None);
        let python = python(&dir);
        std::fs::create_dir_all(python.parent().unwrap()).unwrap();
        std::fs::write(&python, b"x").unwrap();
        assert_eq!(bundle(&dir), Bundle::Incomplete);
        std::fs::write(dir.join("studio_modes.py"), b"x").unwrap();
        std::fs::write(dir.join(BACKEND), b"x").unwrap();
        std::fs::create_dir_all(dir.join("server")).unwrap();
        std::fs::write(dir.join("server").join("pyproject.toml"), b"x").unwrap();
        std::fs::write(paths::start_script(&dir), b"x").unwrap();
        assert_eq!(bundle(&dir), Bundle::Ready);
        let _ = std::fs::remove_dir_all(&dir);
    }

    #[test]
    fn backups_need_the_policy() {
        assert!(policy_allows_backup(Some(r#"{"backup": true}"#)));
        assert!(!policy_allows_backup(Some(r#"{"backup": "true"}"#)));
        assert!(!policy_allows_backup(Some("not json")));
        assert!(!policy_allows_backup(None));
    }

    #[test]
    fn idle_minutes_of_the_policy() {
        assert_eq!(policy_idle(Some(r#"{"idle_minutes": 1}"#)), 1);
        assert_eq!(policy_idle(Some(r#"{"idle_minutes": 60}"#)), 60);
        for unusable in [r#"{"idle_minutes": 0}"#, r#"{"idle_minutes": 61}"#, r#"{"idle_minutes": "9"}"#, "{}", "no json"] {
            assert_eq!(policy_idle(Some(unusable)), 5, "{unusable}");
        }
        assert_eq!(policy_idle(None), 5);
    }

    #[test]
    fn the_web_view_reaches_only_studio() {
        let args = browser_args(8884);
        assert!(args.contains("--proxy-server=socks5://127.0.0.1:9"));
        assert!(args.contains("--proxy-bypass-list=<-loopback>;127.0.0.1:8884;"));
        assert_eq!(args.matches("--disable-features=").count(), 1, "a second list would replace the first");
        let (app, home) = (Path::new("app"), Path::new("home"));
        assert_eq!(web_data(Mode::Standard, app, home), None);
        assert_eq!(web_data(Mode::Offline, app, home), Some(app.join("offline")));
        assert!(web_data(Mode::Enterprise, app, home).unwrap().starts_with(home));
    }

    #[test]
    fn the_enterprise_script_carries_both_languages() {
        assert!(enterprise_script().ends_with("}});"));
        let texts = blocked_texts();
        for name in ["copy", "print", "drop", "dragstart", "contextmenu"] {
            let (en, de) = (texts["en"][name].as_str().unwrap(), texts["de"][name].as_str().unwrap());
            assert!(!en.is_empty() && !de.is_empty() && en != de, "{name}");
        }
    }
}
