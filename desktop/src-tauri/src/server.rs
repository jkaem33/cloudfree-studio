//! Starts and stops the Studio server.
//!
//! - Windows: `powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File <repo>\start.ps1`
//!   without a console window, in a new process group, inside a Job object with
//!   KILL_ON_JOB_CLOSE: if the shell dies, the whole tree (powershell, uv, python, llama-server,
//!   sd-cli) dies with it and nothing is left running.
//! - Linux: `/bin/bash <repo>/start.sh` in its own process group.
//! - Stopping: `POST /api/app/shutdown` with a token only this shell knows (STUDIO_SHUTDOWN_TOKEN),
//!   then up to 20 s for the server to exit cleanly (it unloads the chat model and stops its engines).
//!   Fallback on Linux: SIGINT to the group, 15 s, SIGTERM, 5 s, SIGKILL. On Windows: TerminateJobObject.
//! - A server the shell did not start (attached) is never stopped.
//! - Offline and Enterprise: the server gets the session key of this window (STUDIO_ENTERPRISE_KEY) and keeps the
//!   environment the supervisor made. On Windows `modes_windows.py serve` starts it inside its AppContainer and ends
//!   with its exit code; on Linux the whole app is already inside the lock.

use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::thread;
use std::time::{Duration, Instant};

use crate::l10n;
use crate::log::AppLog;
#[cfg(windows)]
use crate::modes;
use crate::paths;
use crate::status;

pub struct Config {
    pub repo: PathBuf,
    pub port: u16,
    pub home: PathBuf,
    /// Offline and Enterprise.
    pub key: Option<String>,
}

/// How long a stop may take. The supervisor ends an app that needs more than 20 s to lock.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Haste {
    Patient,
    Urgent,
}

impl Haste {
    /// Seconds for: the shutdown request, a clean end, SIGINT, SIGTERM, what is left of the group.
    fn limits(self) -> [f64; 5] {
        match self {
            Haste::Patient => [5.0, 20.0, 15.0, 5.0, 10.0],
            Haste::Urgent => [2.0, 6.0, 2.0, 1.0, 1.0],
        }
    }
}

/// Why the server did not start. The text is built when it is shown, so it follows a language change.
#[derive(Clone, Debug)]
pub enum StartError {
    ScriptMissing(PathBuf),
    Launch(String),
    Exited { code: Option<i32>, port_busy: bool, tail: String },
    Timeout,
    PortOther,
    PointerNotSaved(String),
    /// Offline and Enterprise: the server ended by itself; it is not started again without the person.
    Ended(Option<i32>),
}

impl StartError {
    pub fn message(&self, port: u16) -> String {
        match self {
            StartError::ScriptMissing(path) => {
                let script = paths::start_script_name();
                l10n::could_not_start(&l10n::start_script_missing(script, &path.to_string_lossy()))
            }
            StartError::Launch(reason) => l10n::could_not_start(reason),
            StartError::Exited { code, port_busy, .. } => {
                let mut text = l10n::exited_at_start(*code);
                if *port_busy {
                    text.push(' ');
                    text.push_str(&l10n::port_busy(port));
                }
                text
            }
            StartError::Timeout => l10n::start_timeout(),
            StartError::PortOther => l10n::port_other(port),
            StartError::PointerNotSaved(reason) => l10n::save_pointer_failed(reason),
            StartError::Ended(code) => l10n::server_ended(*code),
        }
    }

    pub fn title(&self) -> String {
        match self {
            StartError::Ended(_) => l10n::ended_title(),
            _ => l10n::recovery_title(),
        }
    }

    pub fn log_tail(&self) -> Option<&str> {
        match self {
            StartError::Exited { tail, .. } if !tail.is_empty() => Some(tail.as_str()),
            _ => None,
        }
    }
}

/// The server process the shell started (None when attached or not running).
pub struct Owned {
    pub child: Child,
    pub token: String,
    #[cfg(windows)]
    pub job: Option<win::Job>,
}

/// Starts the server. The child writes its output into `app.log`.
pub fn spawn(cfg: &Config, log: &AppLog) -> Result<Owned, StartError> {
    let restricted = cfg.key.is_some();
    let script = server_script(&cfg.repo, restricted);
    if !script.is_file() {
        return Err(StartError::ScriptMissing(script));
    }
    let (out, err) = log.child_stdio().map_err(|e| StartError::Launch(e.to_string()))?;
    let token = random_token();

    let mut cmd = base_command(&cfg.repo, &script, restricted);
    cmd.current_dir(&cfg.repo)
        .stdin(Stdio::null())
        .stdout(Stdio::from(out))
        .stderr(Stdio::from(err))
        .env("STUDIO_PORT", cfg.port.to_string())
        .env("STUDIO_HOME", &cfg.home)
        .env("STUDIO_SHUTDOWN_TOKEN", &token)
        .env("PYTHONUTF8", "1")
        .env("CLOUDFREE_APP", "desktop");
    if let Some(key) = &cfg.key {
        // The supervisor chose the PATH: only folders the system owns.
        cmd.env("STUDIO_ENTERPRISE_KEY", key);
    } else if let Some(path) = paths::child_path() {
        cmd.env("PATH", path);
    }
    scrub_appimage_env(&mut cmd);

    log.line(&format!("Starting Cloudfree Studio ({}) on port {} …", script.display(), cfg.port));
    #[cfg_attr(not(windows), allow(unused_mut))]
    let mut child = cmd.spawn().map_err(|e| StartError::Launch(e.to_string()))?;

    // Windows: the child starts suspended (CREATE_SUSPENDED in base_command), joins the job
    // object, and only then runs. So no grandchild (uv, python) can start outside the job.
    #[cfg(windows)]
    let job = {
        let job = win::Job::kill_on_close();
        match &job {
            Some(job) if job.assign(&child) => {}
            _ => log.line("Could not put the server into a job object; it may outlive a crash of the app."),
        }
        if !win::resume(&child) {
            let _ = child.kill();
            let _ = child.wait();
            return Err(StartError::Launch("could not resume the suspended start script".into()));
        }
        job
    };
    Ok(Owned {
        child,
        token,
        #[cfg(windows)]
        job,
    })
}

/// Running as an AppImage, the app's environment points GTK, GIO and the library path into the
/// AppImage. The server and its engines must not inherit that.
fn scrub_appimage_env(cmd: &mut Command) {
    let Some(appdir) = paths::appimage_dir() else { return };
    for key in [
        "APPDIR",
        "APPIMAGE",
        "ARGV0",
        "OWD",
        "GDK_PIXBUF_MODULE_FILE",
        "GDK_PIXBUF_MODULEDIR",
        "GIO_EXTRA_MODULES",
        "GIO_MODULE_DIR",
        "GSETTINGS_SCHEMA_DIR",
        "GTK_DATA_PREFIX",
        "GTK_EXE_PREFIX",
        "GTK_PATH",
        "GTK_IM_MODULE_FILE",
    ] {
        cmd.env_remove(key);
    }
    for key in ["LD_LIBRARY_PATH", "XDG_DATA_DIRS", "PYTHONPATH"] {
        if let Some(value) = std::env::var_os(key) {
            match paths::without_appimage_entries(&value, &appdir) {
                Some(kept) => cmd.env(key, kept),
                None => cmd.env_remove(key),
            };
        }
    }
}

/// What starts the server. `restricted`: Offline and Enterprise.
pub fn server_script(repo: &Path, restricted: bool) -> PathBuf {
    if restricted && cfg!(windows) {
        repo.join("modes_windows.py")
    } else {
        paths::start_script(repo)
    }
}

#[cfg(windows)]
fn base_command(repo: &Path, script: &Path, restricted: bool) -> Command {
    use std::os::windows::process::CommandExt;
    const CREATE_SUSPENDED: u32 = 0x0000_0004; // resumed in spawn() after joining the job object
    const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
    const CREATE_NO_WINDOW: u32 = 0x0800_0000;
    if restricted {
        let mut cmd = Command::new(modes::python(repo));
        cmd.arg("-IB")
            .arg(script)
            .arg("serve")
            .creation_flags(CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW);
        return cmd;
    }
    // The full path to Windows PowerShell 5.1, so no other powershell.exe on PATH is picked up.
    let system_ps = std::env::var_os("SystemRoot")
        .map(PathBuf::from)
        .map(|root| root.join("System32").join("WindowsPowerShell").join("v1.0").join("powershell.exe"))
        .filter(|p| p.is_file());
    let mut cmd = Command::new(system_ps.unwrap_or_else(|| PathBuf::from("powershell.exe")));
    cmd.args(["-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File"])
        .arg(script)
        .creation_flags(CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW);
    cmd
}

#[cfg(not(windows))]
fn base_command(_repo: &Path, script: &Path, _restricted: bool) -> Command {
    use std::os::unix::process::CommandExt;
    let mut cmd = Command::new("/bin/bash");
    cmd.arg(script).process_group(0);
    cmd
}

/// Did the child exit? Some(code) if so (code None = ended by a signal).
pub fn exited(child: &mut Child) -> Option<Option<i32>> {
    match child.try_wait() {
        Ok(Some(status)) => Some(status.code()),
        Ok(None) => None,
        Err(_) => Some(None),
    }
}

fn wait_exit(child: &mut Child, seconds: f64) -> bool {
    let deadline = Instant::now() + Duration::from_secs_f64(seconds);
    loop {
        if exited(child).is_some() {
            return true;
        }
        if Instant::now() >= deadline {
            return false;
        }
        thread::sleep(Duration::from_millis(100));
    }
}

/// Exit code of a server that wants to be started again (after an update from Settings).
pub const RESTART_EXIT_CODE: i32 = 75;

/// Exit code of `modes_windows.py serve` if Windows refused the lock: nothing was started. The app ends with the same
/// code, and the supervisor says what is wrong.
pub const LOCK_REFUSED_EXIT_CODE: i32 = 78;

/// Did the server exit asking for a restart? (`code` as returned by `exited`.)
pub fn is_restart_request(code: Option<i32>) -> bool {
    code == Some(RESTART_EXIT_CODE)
}

/// The server prints these in English or German (startup.port_busy / startup.port_answers).
pub fn looks_like_port_busy(tail: &str) -> bool {
    let lower = tail.to_lowercase();
    lower.contains("port")
        && ["not free", "already answers", "nicht frei", "antwortet schon", "belegt", "in use"]
            .iter()
            .any(|needle| lower.contains(needle))
}

/// Stops a server the shell started and returns once it is gone.
pub fn stop(mut owned: Owned, port: u16, log: &AppLog, haste: Haste) {
    let [request, clean, ..] = haste.limits();
    if let Some(code) = exited(&mut owned.child) {
        log.line(&format!("Server had already exited (code {}).", code_text(code)));
        cleanup_after_exit(&mut owned, log, haste);
        return;
    }
    log.line("Stopping server (shutdown request) …");
    let answer = status::request_shutdown(port, &owned.token, Duration::from_secs_f64(request));
    let mut gone = false;
    match answer {
        Some(202) | Some(200) => {
            gone = wait_exit(&mut owned.child, clean);
            if !gone {
                log.line(&format!("Server did not exit within {clean} s after the shutdown request."));
            }
        }
        Some(code) => log.line(&format!("Shutdown request answered with HTTP {code}; stopping it directly.")),
        None => log.line("Shutdown request got no answer; stopping it directly."),
    }
    if !gone {
        force_stop(&mut owned, log, haste);
    }
    if let Some(code) = exited(&mut owned.child) {
        log.line(&format!("Server exited (code {}).", code_text(code)));
    }
    cleanup_after_exit(&mut owned, log, haste);
}

/// Last resort when the app itself exits: no waiting for a clean shutdown.
pub fn kill_now(mut owned: Owned, log: &AppLog) {
    if exited(&mut owned.child).is_some() {
        cleanup_after_exit(&mut owned, log, Haste::Urgent);
        return;
    }
    log.line("App exits while the server still runs – stopping it now.");
    #[cfg(windows)]
    {
        if let Some(job) = &owned.job {
            job.terminate();
        } else {
            let _ = owned.child.kill();
        }
    }
    #[cfg(not(windows))]
    {
        unix::signal_group(owned.child.id(), libc::SIGTERM);
        if !wait_exit(&mut owned.child, 3.0) {
            unix::signal_group(owned.child.id(), libc::SIGKILL);
        }
    }
    let _ = wait_exit(&mut owned.child, 2.0);
}

fn code_text(code: Option<i32>) -> String {
    code.map(|c| c.to_string()).unwrap_or_else(|| "signal".to_string())
}

#[cfg(not(windows))]
fn force_stop(owned: &mut Owned, log: &AppLog, haste: Haste) {
    let [_, _, interrupt, terminate, _] = haste.limits();
    let pgid = owned.child.id();
    log.line("Stopping server (SIGINT to its process group) …");
    unix::signal_group(pgid, libc::SIGINT);
    if wait_exit(&mut owned.child, interrupt) {
        return;
    }
    log.line("Server does not respond – SIGTERM.");
    unix::signal_group(pgid, libc::SIGTERM);
    if wait_exit(&mut owned.child, terminate) {
        return;
    }
    log.line("Server still runs – SIGKILL.");
    unix::signal_group(pgid, libc::SIGKILL);
    let _ = wait_exit(&mut owned.child, 2.0);
}

#[cfg(windows)]
fn force_stop(owned: &mut Owned, log: &AppLog, _haste: Haste) {
    log.line("Stopping server (terminating its job object) …");
    match &owned.job {
        Some(job) => {
            job.terminate();
        }
        None => {
            let _ = owned.child.kill();
        }
    }
    let _ = wait_exit(&mut owned.child, 5.0);
}

/// After the start script exited: anything left in its process group (Linux) or job (Windows)
/// is stopped too, so no Python server keeps the port.
#[cfg(not(windows))]
fn cleanup_after_exit(owned: &mut Owned, log: &AppLog, haste: Haste) {
    let [.., rest] = haste.limits();
    let pgid = owned.child.id();
    if !unix::group_alive(pgid) {
        return;
    }
    log.line("Processes of the server's group are still running – SIGINT.");
    unix::signal_group(pgid, libc::SIGINT);
    let deadline = Instant::now() + Duration::from_secs_f64(rest);
    while unix::group_alive(pgid) && Instant::now() < deadline {
        thread::sleep(Duration::from_millis(200));
    }
    if unix::group_alive(pgid) {
        log.line("Still running – SIGKILL.");
        unix::signal_group(pgid, libc::SIGKILL);
    }
}

#[cfg(windows)]
fn cleanup_after_exit(owned: &mut Owned, _log: &AppLog, _haste: Haste) {
    if let Some(job) = &owned.job {
        // Ends whatever the start script left behind; a no-op when the job is already empty.
        job.terminate();
    }
}

#[cfg(not(windows))]
mod unix {
    pub fn signal_group(pgid: u32, signal: i32) {
        if pgid == 0 || pgid > i32::MAX as u32 {
            return;
        }
        // SAFETY: plain syscall; the group id is the pid of a child we started with process_group(0).
        unsafe {
            libc::killpg(pgid as libc::pid_t, signal);
        }
    }

    pub fn group_alive(pgid: u32) -> bool {
        if pgid == 0 || pgid > i32::MAX as u32 {
            return false;
        }
        // SAFETY: signal 0 only checks whether the group exists.
        unsafe { libc::killpg(pgid as libc::pid_t, 0) == 0 }
    }
}

#[cfg(windows)]
pub mod win {
    //! A Job object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE (kernel32, declared here to keep the
    //! dependency list short). The handle is never closed: it closes when the app exits, and then
    //! Windows ends every process still in the job.

    use std::ffi::c_void;
    use std::os::windows::io::AsRawHandle;
    use std::process::Child;

    #[repr(C)]
    #[derive(Default)]
    struct BasicLimitInformation {
        per_process_user_time_limit: i64,
        per_job_user_time_limit: i64,
        limit_flags: u32,
        minimum_working_set_size: usize,
        maximum_working_set_size: usize,
        active_process_limit: u32,
        affinity: usize,
        priority_class: u32,
        scheduling_class: u32,
    }

    #[repr(C)]
    #[derive(Default)]
    struct IoCounters {
        read_operation_count: u64,
        write_operation_count: u64,
        other_operation_count: u64,
        read_transfer_count: u64,
        write_transfer_count: u64,
        other_transfer_count: u64,
    }

    #[repr(C)]
    #[derive(Default)]
    struct ExtendedLimitInformation {
        basic: BasicLimitInformation,
        io: IoCounters,
        process_memory_limit: usize,
        job_memory_limit: usize,
        peak_process_memory_used: usize,
        peak_job_memory_used: usize,
    }

    const JOB_OBJECT_EXTENDED_LIMIT_INFORMATION: i32 = 9;
    const JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: u32 = 0x0000_2000;

    #[link(name = "kernel32")]
    extern "system" {
        fn CreateJobObjectW(attributes: *const c_void, name: *const u16) -> *mut c_void;
        fn SetInformationJobObject(job: *mut c_void, class: i32, info: *const c_void, length: u32) -> i32;
        fn AssignProcessToJobObject(job: *mut c_void, process: *mut c_void) -> i32;
        fn TerminateJobObject(job: *mut c_void, exit_code: u32) -> i32;
    }

    pub struct Job(*mut c_void);

    // SAFETY: a job handle is a kernel handle; the functions used here may be called from any thread.
    unsafe impl Send for Job {}
    unsafe impl Sync for Job {}

    impl Job {
        pub fn kill_on_close() -> Option<Job> {
            // SAFETY: documented Win32 calls with a zeroed, correctly sized structure.
            unsafe {
                let handle = CreateJobObjectW(std::ptr::null(), std::ptr::null());
                if handle.is_null() {
                    return None;
                }
                let mut info = ExtendedLimitInformation::default();
                info.basic.limit_flags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                let ok = SetInformationJobObject(
                    handle,
                    JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                    &info as *const ExtendedLimitInformation as *const c_void,
                    std::mem::size_of::<ExtendedLimitInformation>() as u32,
                );
                if ok == 0 {
                    return None;
                }
                Some(Job(handle))
            }
        }

        pub fn assign(&self, child: &Child) -> bool {
            // SAFETY: the child's process handle stays valid while `child` lives.
            unsafe { AssignProcessToJobObject(self.0, child.as_raw_handle() as *mut c_void) != 0 }
        }

        pub fn terminate(&self) -> bool {
            // SAFETY: valid job handle.
            unsafe { TerminateJobObject(self.0, 1) != 0 }
        }
    }

    #[link(name = "ntdll")]
    extern "system" {
        fn NtResumeProcess(process: *mut c_void) -> i32;
    }

    /// Resumes a process started with CREATE_SUSPENDED (all its threads). NTSTATUS >= 0 = success.
    pub fn resume(child: &Child) -> bool {
        // SAFETY: the child's process handle stays valid while `child` lives.
        unsafe { NtResumeProcess(child.as_raw_handle() as *mut c_void) >= 0 }
    }
}

/// 32 random bytes as hex (64 characters) for STUDIO_SHUTDOWN_TOKEN.
pub fn random_token() -> String {
    let mut bytes = [0u8; 32];
    if !os_random(&mut bytes) {
        fallback_random(&mut bytes);
    }
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

#[cfg(windows)]
fn os_random(buf: &mut [u8]) -> bool {
    #[link(name = "advapi32")]
    extern "system" {
        // RtlGenRandom
        fn SystemFunction036(buffer: *mut u8, length: u32) -> u8;
    }
    // SAFETY: writes exactly buf.len() bytes into buf.
    unsafe { SystemFunction036(buf.as_mut_ptr(), buf.len() as u32) != 0 }
}

#[cfg(not(windows))]
fn os_random(buf: &mut [u8]) -> bool {
    use std::io::Read;
    std::fs::File::open("/dev/urandom")
        .and_then(|mut f| f.read_exact(buf))
        .is_ok()
}

/// Only if the OS random source failed: hashers seeded by the OS (std's RandomState) plus the time.
fn fallback_random(buf: &mut [u8]) {
    use std::collections::hash_map::RandomState;
    use std::hash::{BuildHasher, Hasher};
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    for (i, chunk) in buf.chunks_mut(8).enumerate() {
        let mut hasher = RandomState::new().build_hasher();
        hasher.write_u128(nanos);
        hasher.write_usize(i);
        hasher.write_u32(std::process::id());
        let value = hasher.finish().to_le_bytes();
        chunk.copy_from_slice(&value[..chunk.len()]);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn token_is_64_hex() {
        let a = random_token();
        let b = random_token();
        assert_eq!(a.len(), 64);
        assert!(a.chars().all(|c| c.is_ascii_hexdigit()));
        assert_ne!(a, b);
    }

    #[test]
    fn a_lock_ends_before_the_supervisor_loses_patience() {
        let waits: f64 = Haste::Urgent.limits().iter().sum();
        assert!(waits < 15.0, "{waits} s, and the page gets 2 s more to save");
    }

    #[test]
    fn the_script_of_a_mode() {
        let repo = Path::new("repo");
        assert_eq!(server_script(repo, false), paths::start_script(repo));
        let locked = if cfg!(windows) { "modes_windows.py" } else { "start.sh" };
        assert_eq!(server_script(repo, true), repo.join(locked));
    }

    #[test]
    fn restart_code() {
        assert!(is_restart_request(Some(75)));
        assert!(!is_restart_request(Some(0)));
        assert!(!is_restart_request(None));
    }

    #[test]
    fn port_busy_detection() {
        assert!(looks_like_port_busy("Port 8790 is not free"));
        assert!(looks_like_port_busy("Der Port 8790 ist belegt"));
        assert!(!looks_like_port_busy("Traceback: something else"));
    }
}
