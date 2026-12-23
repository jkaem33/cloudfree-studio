//! Diagnostics and "Copy Details" for the recovery screen (the server did not start).
//!
//! If a Studio answers on the port, its own `GET /api/diagnose` is shown (loopback only, through
//! `status::request`). Otherwise the shell checks what it can without the server: the port, the
//! repo and its start script, uv on the PATH the server gets, `server/.venv`, the interface build,
//! whether STUDIO_HOME is writable and the free disk space. Mirrors `mac-app/Sources/Diagnostics.swift`.

use std::fs::{self, OpenOptions};
use std::path::{Path, PathBuf};
use std::time::Duration;

use serde_json::{json, Value};

use crate::l10n;
use crate::paths;
use crate::shell::{self, Shared, View};
use crate::status::{self, Probe};

pub struct Check {
    pub id: &'static str,
    pub ok: bool,
    pub label: String,
    pub detail: String,
}

impl Check {
    fn new(id: &'static str, ok: bool, label: String, detail: String) -> Check {
        Check { id, ok, label, detail }
    }
}

pub struct Report {
    /// "server" or "local"
    pub source: &'static str,
    pub checks: Vec<Check>,
}

impl Report {
    pub fn problems(&self) -> usize {
        self.checks.iter().filter(|c| !c.ok).count()
    }

    fn heading(&self, port: u16) -> String {
        if self.source == "server" {
            l10n::diagnostics_from_server(port)
        } else {
            l10n::diagnostics_local()
        }
    }

    /// For the bundled page (`run_diagnostics` command).
    pub fn to_json(&self, port: u16) -> Value {
        let checks: Vec<Value> = self
            .checks
            .iter()
            .map(|c| json!({ "id": c.id, "ok": c.ok, "label": c.label, "detail": c.detail }))
            .collect();
        json!({
            "source": self.source,
            "heading": self.heading(port),
            "summary": l10n::diagnostics_done(self.problems()),
            "ok": l10n::check_ok(),
            "problem": l10n::check_problem(),
            "checks": checks,
        })
    }

    /// Plain text, one check per line; "OK" / "Problem" are words, not only a color.
    pub fn text(&self, port: u16) -> String {
        let mut lines = vec![self.heading(port)];
        for c in &self.checks {
            lines.push(check_line(c.ok, &c.label, &c.detail));
        }
        lines.join("\n")
    }
}

pub fn check_line(ok: bool, label: &str, detail: &str) -> String {
    let mark = if ok { format!("✓ {}", l10n::check_ok()) } else { format!("✗ {}", l10n::check_problem()) };
    if detail.is_empty() {
        format!("{mark} · {label}")
    } else {
        format!("{mark} · {label}: {detail}")
    }
}

/// Runs the diagnostics and remembers the text for "Copy Details". Blocks up to a few seconds.
pub fn run(s: &Shared) -> Report {
    let port = s.port();
    let report = from_server(port).unwrap_or_else(|| local(s));
    *shell::lock(&s.diagnostics) = Some(report.text(port));
    report
}

fn from_server(port: u16) -> Option<Report> {
    let resp = status::request(port, "GET", "/api/diagnose", &[], Duration::from_secs(3)).ok()?;
    if resp.code != 200 {
        return None;
    }
    let value: Value = serde_json::from_slice(&resp.body).ok()?;
    let versions = value.get("versions")?.as_array()?;
    let mut checks = vec![Check::new("server", true, l10n::server_answers(port), String::new())];
    for item in versions {
        let Some(name) = item.get("name").and_then(Value::as_str) else { continue };
        let version = item.get("version").and_then(Value::as_str).unwrap_or("");
        checks.push(Check::new("version", true, name.to_string(), version.to_string()));
    }
    let errors = value.get("errors").and_then(Value::as_array).map(|a| a.len()).unwrap_or(0);
    checks.push(Check::new("errors", errors == 0, l10n::recent_errors(), errors.to_string()));
    Some(Report { source: "server", checks })
}

fn local(s: &Shared) -> Report {
    let port = s.port();
    let home = paths::home_dir().map(|h| h.to_string_lossy().into_owned());
    let shown = |p: &Path| -> String { replace_home(&p.to_string_lossy(), home.as_deref()) };
    let script = paths::start_script_name();
    let mut checks = Vec::new();

    checks.push(match status::probe_with(port, Duration::from_secs(2)) {
        Probe::Nothing => Check::new("port", true, l10n::port_label(port), l10n::port_free()),
        Probe::Studio(_) => Check::new("port", true, l10n::port_label(port), l10n::port_studio()),
        Probe::Other => Check::new("port", false, l10n::port_label(port), l10n::port_other_short()),
    });

    let repo = shell::lock(&s.repo).as_ref().map(|r| r.path().to_path_buf());
    match &repo {
        None => checks.push(Check::new("repo", false, l10n::repo_label(), l10n::repo_not_chosen())),
        Some(repo) => {
            let there = repo.is_dir();
            let detail = if there { shown(repo.as_path()) } else { l10n::missing(&shown(repo.as_path())) };
            checks.push(Check::new("repo", there, l10n::repo_label(), detail));

            let start = paths::start_script(repo);
            let ok = start.is_file();
            let detail = if ok { l10n::present() } else { l10n::missing(&shown(start.as_path())) };
            checks.push(Check::new("start_script", ok, l10n::start_script_label(script), detail));

            if !repo.join("runtime").is_dir() {
                let venv = repo.join("server").join(".venv");
                let ok = venv.is_dir();
                let detail = if ok { l10n::present() } else { l10n::venv_missing(setup_command()) };
                checks.push(Check::new("venv", ok, l10n::venv_label(), detail));
            }

            let web = static_dir(repo);
            let ok = web.join("index.html").is_file();
            let detail = if ok { shown(web.as_path()) } else { l10n::web_build_missing(script) };
            checks.push(Check::new("web_build", ok, l10n::web_build_label(), detail));
        }
    }

    if !repo.as_ref().is_some_and(|p| p.join("runtime").is_dir()) {
        let uv = find_in_path(if cfg!(windows) { "uv.exe" } else { "uv" }, paths::child_path());
        checks.push(match uv {
            Some(path) => Check::new("uv", true, l10n::uv_label(), l10n::found_at(&shown(path.as_path()))),
            None => Check::new("uv", false, l10n::uv_label(), l10n::uv_missing()),
        });
    }

    let (ok, state) = if s.home.is_dir() {
        let ok = dir_writable(&s.home);
        (ok, if ok { l10n::writable() } else { l10n::not_writable() })
    } else {
        let parent = existing_ancestor(&s.home);
        let ok = fs::metadata(&parent).map(|m| !m.permissions().readonly()).unwrap_or(false);
        (ok, if ok { l10n::created_at_start() } else { l10n::not_writable() })
    };
    checks.push(Check::new("home", ok, l10n::home_label(), format!("{} · {}", shown(s.home.as_path()), state)));

    checks.push(match free_bytes(&existing_ancestor(&s.home)) {
        Some(free) if free >= 1_000_000_000 => {
            Check::new("disk", true, l10n::disk_label(), l10n::disk_free(&format_bytes(free)))
        }
        Some(free) => Check::new("disk", false, l10n::disk_label(), l10n::disk_low(&format_bytes(free))),
        None => Check::new("disk", true, l10n::disk_label(), l10n::unknown()),
    });

    Report { source: "local", checks }
}

/// The text "Copy Details" puts on the clipboard: app, system, port, paths (home folder as "~"),
/// what failed, the diagnostics (run now if they have not run yet) and the last 40 log lines.
pub fn details(s: &Shared) -> String {
    let port = s.port();
    let stored = shell::lock(&s.diagnostics).clone();
    let diagnostics = stored.unwrap_or_else(|| run(s).text(port));
    let failure = match shell::current_view(s) {
        View::Failed(err) => err.message(port),
        _ => l10n::details_no_failure(),
    };
    let repo = shell::lock(&s.repo)
        .as_ref()
        .map(|r| r.path().to_string_lossy().into_owned())
        .unwrap_or_else(l10n::repo_not_chosen);
    let tail = s.log.tail(40);
    let lines = [
        l10n::details_header(),
        String::new(),
        format!("{}: Cloudfree Studio desktop {}", l10n::details_app(), env!("CARGO_PKG_VERSION")),
        format!("{}: {}", l10n::details_system(), system_description()),
        format!("{}: {}", l10n::details_processor(), processor().unwrap_or_else(l10n::unknown)),
        format!("Port: {port}"),
        format!("{}: {}", l10n::repo_label(), repo),
        format!("STUDIO_HOME: {}", s.home.display()),
        String::new(),
        format!("{}:", l10n::what_failed()),
        failure,
        String::new(),
        format!("{}:", l10n::diagnostics_title()),
        diagnostics,
        String::new(),
        format!("{}:", l10n::details_log()),
        if tail.is_empty() { l10n::log_empty() } else { tail },
    ];
    let home = paths::home_dir().map(|h| h.to_string_lossy().into_owned());
    replace_home(&lines.join("\n"), home.as_deref()) + "\n"
}

// ---- helpers ------------------------------------------------------------------------------------

fn setup_command() -> &'static str {
    if cfg!(windows) {
        ".\\setup.ps1"
    } else {
        "./setup.sh"
    }
}

/// The built interface the server serves: STUDIO_STATIC_DIR if set, else `server/static`.
fn static_dir(repo: &Path) -> PathBuf {
    match std::env::var_os("STUDIO_STATIC_DIR").filter(|v| !v.is_empty()) {
        Some(dir) => PathBuf::from(dir),
        None => repo.join("server").join("static"),
    }
}

/// The first `name` that is a file in one of the PATH entries.
pub fn find_in_path(name: &str, path: Option<std::ffi::OsString>) -> Option<PathBuf> {
    let path = path?;
    std::env::split_paths(&path)
        .filter(|dir| !dir.as_os_str().is_empty())
        .map(|dir| dir.join(name))
        .find(|candidate| candidate.is_file())
}

/// The home folder written as "~", so copied details do not carry the user name.
pub fn replace_home(text: &str, home: Option<&str>) -> String {
    match home {
        Some(h) if h.len() > 1 => text.replace(h, "~"),
        _ => text.to_string(),
    }
}

/// The nearest folder that exists (for a STUDIO_HOME that is not created yet).
pub fn existing_ancestor(path: &Path) -> PathBuf {
    let mut current = path.to_path_buf();
    while !current.exists() {
        match current.parent() {
            Some(parent) if parent != current => current = parent.to_path_buf(),
            _ => break,
        }
    }
    current
}

/// Writes and removes a small probe file of our own.
fn dir_writable(dir: &Path) -> bool {
    let probe = dir.join(format!(".cloudfree-write-test-{}", std::process::id()));
    match OpenOptions::new().write(true).create_new(true).open(&probe) {
        Ok(file) => {
            drop(file);
            let _ = fs::remove_file(&probe);
            true
        }
        Err(_) => false,
    }
}

/// 1.5 GB / 512 MB, decimal units like the server and the Mac app.
pub fn format_bytes(bytes: u64) -> String {
    const GB: f64 = 1_000_000_000.0;
    const MB: f64 = 1_000_000.0;
    let b = bytes as f64;
    if b >= GB {
        format!("{:.1} GB", b / GB)
    } else {
        format!("{:.0} MB", b / MB)
    }
}

#[cfg(unix)]
#[allow(clippy::unnecessary_cast)]
fn free_bytes(path: &Path) -> Option<u64> {
    use std::ffi::CString;
    use std::os::unix::ffi::OsStrExt;
    let c_path = CString::new(path.as_os_str().as_bytes()).ok()?;
    // SAFETY: statvfs fills the zeroed struct; the path is a valid C string.
    let mut st: libc::statvfs = unsafe { std::mem::zeroed() };
    if unsafe { libc::statvfs(c_path.as_ptr(), &mut st) } != 0 {
        return None;
    }
    Some((st.f_bavail as u64).saturating_mul(st.f_frsize as u64))
}

#[cfg(windows)]
fn free_bytes(path: &Path) -> Option<u64> {
    use std::os::windows::ffi::OsStrExt;
    #[link(name = "kernel32")]
    extern "system" {
        fn GetDiskFreeSpaceExW(dir: *const u16, available: *mut u64, total: *mut u64, free: *mut u64) -> i32;
    }
    let wide: Vec<u16> = path.as_os_str().encode_wide().chain(std::iter::once(0)).collect();
    let mut available: u64 = 0;
    // SAFETY: a NUL-terminated wide path and one valid out pointer; the others may be null.
    let ok = unsafe { GetDiskFreeSpaceExW(wide.as_ptr(), &mut available, std::ptr::null_mut(), std::ptr::null_mut()) };
    if ok == 0 {
        None
    } else {
        Some(available)
    }
}

#[cfg(not(any(unix, windows)))]
fn free_bytes(_path: &Path) -> Option<u64> {
    None
}

/// "Ubuntu 24.04.1 LTS (x86_64)", "Windows (x86_64)".
fn system_description() -> String {
    let arch = std::env::consts::ARCH;
    let name = if cfg!(target_os = "linux") {
        fs::read_to_string("/etc/os-release").ok().and_then(|text| os_release_name(&text))
    } else {
        None
    };
    let name = name.unwrap_or_else(|| {
        let os = std::env::consts::OS;
        let mut chars = os.chars();
        chars.next().map(|c| c.to_uppercase().collect::<String>() + chars.as_str()).unwrap_or_default()
    });
    format!("{name} ({arch})")
}

/// PRETTY_NAME from /etc/os-release, without quotes.
pub fn os_release_name(text: &str) -> Option<String> {
    text.lines()
        .find_map(|line| line.strip_prefix("PRETTY_NAME="))
        .map(|v| v.trim().trim_matches('"').trim_matches('\'').to_string())
        .filter(|v| !v.is_empty())
}

fn processor() -> Option<String> {
    if cfg!(windows) {
        return std::env::var("PROCESSOR_IDENTIFIER").ok().filter(|v| !v.trim().is_empty());
    }
    let text = fs::read_to_string("/proc/cpuinfo").ok()?;
    text.lines()
        .find(|line| line.starts_with("model name"))
        .and_then(|line| line.split_once(':'))
        .map(|(_, v)| v.trim().to_string())
        .filter(|v| !v.is_empty())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn home_is_replaced() {
        assert_eq!(replace_home("/home/ada/x and /home/ada", Some("/home/ada")), "~/x and ~");
        assert_eq!(replace_home("/home/ada/x", Some("/")), "/home/ada/x");
        assert_eq!(replace_home("C:\\Users\\Ada\\x", Some("C:\\Users\\Ada")), "~\\x");
        assert_eq!(replace_home("abc", None), "abc");
    }

    #[test]
    fn bytes() {
        assert_eq!(format_bytes(1_500_000_000), "1.5 GB");
        assert_eq!(format_bytes(512_000_000), "512 MB");
    }

    #[test]
    fn os_release() {
        let text = "NAME=\"Ubuntu\"\nPRETTY_NAME=\"Ubuntu 24.04.1 LTS\"\nID=ubuntu\n";
        assert_eq!(os_release_name(text).as_deref(), Some("Ubuntu 24.04.1 LTS"));
        assert_eq!(os_release_name("ID=x\n"), None);
    }

    #[test]
    fn lines_say_ok_or_problem_in_words() {
        l10n::set(l10n::Lang::En);
        assert_eq!(check_line(true, "uv", "found"), "✓ OK · uv: found");
        assert_eq!(check_line(false, "Port 1", ""), "✗ Problem · Port 1");
    }

    #[test]
    fn path_search_and_ancestor() {
        let dir = std::env::temp_dir().join(format!("cloudfree-diag-{}", std::process::id()));
        fs::create_dir_all(&dir).unwrap();
        fs::write(dir.join("tool"), b"x").unwrap();
        let path = std::env::join_paths([dir.clone()]).unwrap();
        assert_eq!(find_in_path("tool", Some(path.clone())), Some(dir.join("tool")));
        assert_eq!(find_in_path("missing-tool", Some(path)), None);
        assert_eq!(find_in_path("tool", None), None);
        assert_eq!(existing_ancestor(&dir.join("a").join("b")), dir);
        assert!(dir_writable(&dir));
        assert_eq!(fs::read_dir(&dir).unwrap().count(), 1, "the probe file is removed again");
        let _ = fs::remove_dir_all(&dir);
    }
}
