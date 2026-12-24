//! The two pipes between the app and the mode supervisor (`scripts/studio_modes.py`).
//!
//! - stdout carries nothing but one last word: `switch:<target>` of the window, or the answer of a dialog. A
//!   passphrase leaves the dialog process only here; it is never logged.
//! - stdin carries `lock` or `policy`. Its end means that the supervisor is gone.
//!
//! `prepare()` runs before any window exists. The programs that the web view and the server start must not hold these
//! pipes: the supervisor waits for the end of stdout, and no other program may write into it. So on Linux both pipes
//! move to private descriptors and 0 and 1 become `/dev/null`; on Windows the handles stop being inheritable.

use std::io::{BufRead, BufReader, Read};

/// What the supervisor tells the window.
#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Order {
    Lock,
    Policy,
    /// The pipe ended: nobody is left to close the workspace or to start the next mode.
    Orphaned,
}

/// One line of the supervisor. Unknown words are ignored, so a later version may add some.
pub fn parse_order(line: &str) -> Option<Order> {
    match line.trim() {
        "lock" => Some(Order::Lock),
        "policy" => Some(Order::Policy),
        _ => None,
    }
}

/// Calls `act` for every order and once more at the end of the pipe. Blocks.
pub fn read_orders<R: Read, F: FnMut(Order)>(source: R, mut act: F) {
    let mut reader = BufReader::new(source);
    let mut line = Vec::new();
    loop {
        line.clear();
        match reader.read_until(b'\n', &mut line) {
            Ok(0) | Err(_) => {
                act(Order::Orphaned);
                return;
            }
            Ok(_) => {
                if let Some(order) = parse_order(&String::from_utf8_lossy(&line)) {
                    act(order);
                }
            }
        }
    }
}

/// Writes one line to the supervisor. False if it does not listen any more.
pub fn say(line: &str) -> bool {
    sys::with_output(|out| {
        out.write_all(line.as_bytes()).and_then(|()| out.write_all(b"\n")).and_then(|()| out.flush()).is_ok()
    })
}

pub use sys::{input, prepare};

#[cfg(unix)]
mod sys {
    use std::fs::File;
    use std::io::{Read, Write};
    use std::os::fd::FromRawFd;
    use std::sync::Mutex;

    static INPUT: Mutex<Option<File>> = Mutex::new(None);
    static OUTPUT: Mutex<Option<File>> = Mutex::new(None);

    /// A private copy of `fd` that no child program inherits; `fd` itself becomes `/dev/null`.
    fn take(fd: libc::c_int) -> Option<File> {
        // SAFETY: plain descriptor calls before any other thread runs. The new descriptor belongs to the File alone.
        unsafe {
            let copy = libc::fcntl(fd, libc::F_DUPFD_CLOEXEC, 3);
            if copy < 0 {
                return None;
            }
            let null = libc::open(c"/dev/null".as_ptr(), libc::O_RDWR | libc::O_CLOEXEC);
            if null >= 0 {
                libc::dup2(null, fd);
                libc::close(null);
            }
            Some(File::from_raw_fd(copy))
        }
    }

    pub fn prepare() {
        let input = take(0);
        let output = take(1);
        *INPUT.lock().unwrap_or_else(|e| e.into_inner()) = input;
        *OUTPUT.lock().unwrap_or_else(|e| e.into_inner()) = output;
    }

    /// The supervisor's orders. Can be taken once.
    pub fn input() -> Option<Box<dyn Read + Send>> {
        let file = INPUT.lock().unwrap_or_else(|e| e.into_inner()).take()?;
        Some(Box::new(file))
    }

    pub fn with_output<F: FnOnce(&mut dyn Write) -> bool>(write: F) -> bool {
        match OUTPUT.lock().unwrap_or_else(|e| e.into_inner()).as_mut() {
            Some(file) => write(file),
            None => false,
        }
    }
}

#[cfg(windows)]
mod sys {
    use std::ffi::c_void;
    use std::io::{Read, Write};

    #[link(name = "kernel32")]
    extern "system" {
        fn GetStdHandle(which: u32) -> *mut c_void;
        fn SetHandleInformation(handle: *mut c_void, mask: u32, flags: u32) -> i32;
    }
    const STD_INPUT_HANDLE: u32 = -10i32 as u32;
    const STD_OUTPUT_HANDLE: u32 = -11i32 as u32;
    const HANDLE_FLAG_INHERIT: u32 = 1;

    pub fn prepare() {
        for which in [STD_INPUT_HANDLE, STD_OUTPUT_HANDLE] {
            // SAFETY: documented Win32 calls; a missing or invalid handle only makes the second one fail.
            unsafe {
                let handle = GetStdHandle(which);
                if !handle.is_null() {
                    SetHandleInformation(handle, HANDLE_FLAG_INHERIT, 0);
                }
            }
        }
    }

    /// The supervisor's orders.
    pub fn input() -> Option<Box<dyn Read + Send>> {
        Some(Box::new(std::io::stdin()))
    }

    pub fn with_output<F: FnOnce(&mut dyn Write) -> bool>(write: F) -> bool {
        write(&mut std::io::stdout().lock())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn orders() {
        assert_eq!(parse_order("lock\n"), Some(Order::Lock));
        assert_eq!(parse_order("policy\r\n"), Some(Order::Policy));
        assert_eq!(parse_order("standard"), None);
        assert_eq!(parse_order(""), None);
    }

    #[test]
    fn the_end_of_the_pipe_is_an_order_too() {
        let mut seen = Vec::new();
        read_orders(&b"hello\nlock\n\xff\xfe\npolicy"[..], |order| seen.push(order));
        assert_eq!(seen, vec![Order::Lock, Order::Policy, Order::Orphaned]);
    }
}
