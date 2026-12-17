//! `app.log` in the server's log folder: the shell's own lines and the output of the server it starts.
//!
//! The same file the Mac app writes. Lines are English, whatever the UI language. At start the file
//! is rotated once it is larger than 1 MB (one `app.log.1` is kept).

use std::fs::{self, File, OpenOptions};
use std::io::{self, Read, Seek, SeekFrom, Write};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

const ROTATE_BYTES: u64 = 1024 * 1024;

pub struct AppLog {
    dir: PathBuf,
    path: PathBuf,
    lock: Mutex<()>,
}

impl AppLog {
    pub fn new(dir: PathBuf) -> AppLog {
        let path = dir.join("app.log");
        let log = AppLog { dir, path, lock: Mutex::new(()) };
        log.rotate();
        log
    }

    pub fn dir(&self) -> &Path {
        &self.dir
    }

    fn rotate(&self) {
        let Ok(meta) = fs::metadata(&self.path) else { return };
        if meta.len() <= ROTATE_BYTES {
            return;
        }
        let old = self.dir.join("app.log.1");
        // Only our own rotated log is replaced (Windows cannot rename onto an existing file).
        let _ = fs::remove_file(&old);
        let _ = fs::rename(&self.path, &old);
    }

    fn open_append(&self) -> io::Result<File> {
        fs::create_dir_all(&self.dir)?;
        OpenOptions::new().create(true).append(true).open(&self.path)
    }

    /// Writes one line: `[2026-12-17T10:00:00Z] [App] message`.
    pub fn line(&self, message: &str) {
        let _guard = self.lock.lock().unwrap_or_else(|e| e.into_inner());
        if let Ok(mut file) = self.open_append() {
            let _ = writeln!(file, "[{}] [App] {}", utc_stamp(), message);
        }
    }

    /// Two append handles for the child's stdout and stderr.
    pub fn child_stdio(&self) -> io::Result<(File, File)> {
        let out = self.open_append()?;
        let err = out.try_clone()?;
        Ok((out, err))
    }

    /// The last `n` lines (from the last 8 KB of the file).
    pub fn tail(&self, n: usize) -> String {
        let Ok(mut file) = File::open(&self.path) else { return String::new() };
        let len = file.metadata().map(|m| m.len()).unwrap_or(0);
        let start = len.saturating_sub(8000);
        if file.seek(SeekFrom::Start(start)).is_err() {
            return String::new();
        }
        let mut bytes = Vec::new();
        if file.read_to_end(&mut bytes).is_err() {
            return String::new();
        }
        let text = String::from_utf8_lossy(&bytes);
        let lines: Vec<&str> = text.lines().filter(|l| !l.trim().is_empty()).collect();
        let skip = lines.len().saturating_sub(n);
        lines[skip..].join("\n")
    }
}

/// UTC time as `YYYY-MM-DDTHH:MM:SSZ` (ISO 8601, like the Mac app), without a date library.
pub fn utc_stamp() -> String {
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);
    stamp_for(secs)
}

fn stamp_for(secs: i64) -> String {
    let days = secs.div_euclid(86_400);
    let rem = secs.rem_euclid(86_400);
    let (y, m, d) = civil_from_days(days);
    format!(
        "{:04}-{:02}-{:02}T{:02}:{:02}:{:02}Z",
        y,
        m,
        d,
        rem / 3600,
        (rem % 3600) / 60,
        rem % 60
    )
}

/// Days since 1970-01-01 to (year, month, day) in the proleptic Gregorian calendar (H. Hinnant).
fn civil_from_days(days: i64) -> (i64, u32, u32) {
    let z = days + 719_468;
    let era = (if z >= 0 { z } else { z - 146_096 }) / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = (doy - (153 * mp + 2) / 5 + 1) as u32;
    let m = (if mp < 10 { mp + 3 } else { mp - 9 }) as u32;
    (if m <= 2 { y + 1 } else { y }, m, d)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn stamps() {
        assert_eq!(stamp_for(0), "1970-01-01T00:00:00Z");
        assert_eq!(stamp_for(951_782_400), "2000-02-29T00:00:00Z");
        assert_eq!(stamp_for(1_797_518_096), "2026-12-17T14:34:56Z");
    }
}
