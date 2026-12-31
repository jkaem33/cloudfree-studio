//! A tiny HTTP/1.1 client for the Studio server on loopback, and the essentials of `/api/status`.
//!
//! Only `127.0.0.1` and `::1` are ever contacted, without proxy and without TLS: the shell never
//! talks to the network. `Host` is `127.0.0.1:<port>` / `[::1]:<port>`, which the server accepts
//! (security.py); no `Origin` header is sent.
//!
//! In Offline and Enterprise the server answers only to the session key of this app. Before the app sends a key or
//! the shutdown token, whoever listens has to sign a fresh random value with it (`proven`), so another program that
//! took the port learns nothing, even if it repeats an answer of the server it saw earlier.

use std::io::{self, ErrorKind, Read, Write};
use std::net::{IpAddr, Ipv4Addr, Ipv6Addr, SocketAddr, TcpStream};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde_json::Value;

use crate::l10n::{self, Lang};
use crate::server;
use crate::sha256;

/// The key of the server this app started (Offline and Enterprise), for the header and the cookie of the web view.
static SESSION: Mutex<Option<String>> = Mutex::new(None);

pub fn set_session(key: String) {
    *SESSION.lock().unwrap_or_else(|e| e.into_inner()) = Some(key);
}

pub fn session() -> Option<String> {
    SESSION.lock().unwrap_or_else(|e| e.into_inner()).clone()
}

const MAX_RESPONSE: usize = 16 * 1024 * 1024;

pub struct Response {
    pub code: u16,
    pub body: Vec<u8>,
}

/// What answers on the port.
pub enum Probe {
    /// Cloudfree Studio (JSON with an `engine` key).
    Studio(Value),
    /// Something answered, but it is not Studio (or it did not finish its answer in time).
    Other,
    /// Nothing listens.
    Nothing,
}

pub enum RequestError {
    /// Could not connect at all (nothing listens).
    Connect,
    /// Connected, but the exchange failed.
    Exchange,
}

pub fn request(
    port: u16,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    timeout: Duration,
) -> Result<Response, RequestError> {
    let v4 = SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), port);
    let v6 = SocketAddr::new(IpAddr::V6(Ipv6Addr::LOCALHOST), port);
    let Some(key) = session() else {
        return send(&[v4, v6], method, path, headers, timeout);
    };
    let nonce = server::random_token().map_err(|_| RequestError::Exchange)?;
    let proof = send(&[v4], "GET", "/api/enterprise/proof", &[("X-Studio-Nonce", nonce.as_str())], timeout)?;
    if proof.code != 200 || !proven(&proof.body, &nonce, &key) {
        return Err(RequestError::Exchange);
    }
    let mut all = headers.to_vec();
    all.push(("X-Studio-Session", key.as_str()));
    send(&[v4], method, path, &all, timeout)
}

/// The answer is the HMAC of the random value under the key (`enterprise.proof`). Compared in constant time.
fn proven(answer: &[u8], nonce: &str, key: &str) -> bool {
    let expected = sha256::hmac_hex(key.as_bytes(), nonce.as_bytes());
    let differences = answer.iter().zip(expected.as_bytes()).fold(0u8, |all, (a, b)| all | (a ^ b));
    answer.len() == expected.len() && differences == 0
}

fn send(
    addrs: &[SocketAddr],
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    timeout: Duration,
) -> Result<Response, RequestError> {
    for &addr in addrs {
        if let Ok(stream) = TcpStream::connect_timeout(&addr, timeout) {
            return exchange(stream, addr, method, path, headers, timeout).map_err(|_| RequestError::Exchange);
        }
    }
    Err(RequestError::Connect)
}

fn exchange(
    mut stream: TcpStream,
    addr: SocketAddr,
    method: &str,
    path: &str,
    headers: &[(&str, &str)],
    timeout: Duration,
) -> io::Result<Response> {
    stream.set_read_timeout(Some(timeout))?;
    stream.set_write_timeout(Some(timeout))?;
    let _ = stream.set_nodelay(true);
    let host = match addr {
        SocketAddr::V4(_) => format!("127.0.0.1:{}", addr.port()),
        SocketAddr::V6(_) => format!("[::1]:{}", addr.port()),
    };
    let mut head = format!(
        "{method} {path} HTTP/1.1\r\nHost: {host}\r\nUser-Agent: CloudfreeDesktop/2.0\r\nAccept: application/json\r\nCache-Control: no-cache\r\nConnection: close\r\n"
    );
    for (name, value) in headers {
        head.push_str(name);
        head.push_str(": ");
        head.push_str(value);
        head.push_str("\r\n");
    }
    if method != "GET" && method != "HEAD" {
        head.push_str("Content-Length: 0\r\n");
    }
    head.push_str("\r\n");
    stream.write_all(head.as_bytes())?;
    stream.flush()?;

    let deadline = Instant::now() + timeout * 4;
    let mut raw = Vec::new();
    let mut buf = [0u8; 16 * 1024];
    loop {
        match stream.read(&mut buf) {
            Ok(0) => break,
            Ok(n) => {
                raw.extend_from_slice(&buf[..n]);
                if raw.len() > MAX_RESPONSE {
                    return Err(io::Error::new(ErrorKind::InvalidData, "response too large"));
                }
                if response_complete(&raw) {
                    break;
                }
            }
            Err(e) if e.kind() == ErrorKind::Interrupted => continue,
            Err(e) => {
                if response_complete(&raw) {
                    break;
                }
                return Err(e);
            }
        }
        if Instant::now() > deadline {
            return Err(io::Error::new(ErrorKind::TimedOut, "response too slow"));
        }
    }
    parse_response(&raw)
}

fn find(haystack: &[u8], needle: &[u8]) -> Option<usize> {
    haystack.windows(needle.len()).position(|w| w == needle)
}

struct Head {
    code: u16,
    body_start: usize,
    content_length: Option<usize>,
    chunked: bool,
}

fn parse_head(raw: &[u8]) -> Option<Head> {
    let end = find(raw, b"\r\n\r\n")?;
    let text = String::from_utf8_lossy(&raw[..end]);
    let mut lines = text.split("\r\n");
    let status = lines.next()?;
    let mut parts = status.split_whitespace();
    let version = parts.next()?;
    if !version.starts_with("HTTP/1.") {
        return None;
    }
    let code = parts.next()?.parse::<u16>().ok()?;
    let mut content_length = None;
    let mut chunked = false;
    for line in lines {
        let Some((name, value)) = line.split_once(':') else { continue };
        let name = name.trim().to_ascii_lowercase();
        let value = value.trim();
        if name == "content-length" {
            content_length = value.parse::<usize>().ok();
        } else if name == "transfer-encoding" && value.to_ascii_lowercase().contains("chunked") {
            chunked = true;
        }
    }
    Some(Head { code, body_start: end + 4, content_length, chunked })
}

fn response_complete(raw: &[u8]) -> bool {
    let Some(head) = parse_head(raw) else { return false };
    let body = &raw[head.body_start..];
    if head.chunked {
        return dechunk(body).is_some();
    }
    match head.content_length {
        Some(len) => body.len() >= len,
        None => false,
    }
}

/// Decodes a complete chunked body; None while it is incomplete or broken.
fn dechunk(mut body: &[u8]) -> Option<Vec<u8>> {
    let mut out = Vec::new();
    loop {
        let line_end = find(body, b"\r\n")?;
        let size_text = String::from_utf8_lossy(&body[..line_end]);
        let size_hex = size_text.split(';').next().unwrap_or("").trim();
        let size = usize::from_str_radix(size_hex, 16).ok()?;
        body = &body[line_end + 2..];
        if size == 0 {
            return Some(out);
        }
        if body.len() < size + 2 {
            return None;
        }
        out.extend_from_slice(&body[..size]);
        body = &body[size + 2..];
    }
}

pub fn parse_response(raw: &[u8]) -> io::Result<Response> {
    let head = parse_head(raw).ok_or_else(|| io::Error::new(ErrorKind::InvalidData, "no HTTP response"))?;
    let rest = &raw[head.body_start..];
    let body = if head.chunked {
        dechunk(rest).ok_or_else(|| io::Error::new(ErrorKind::InvalidData, "broken chunked body"))?
    } else {
        match head.content_length {
            Some(len) if rest.len() >= len => rest[..len].to_vec(),
            Some(_) => return Err(io::Error::new(ErrorKind::UnexpectedEof, "short body")),
            None => rest.to_vec(),
        }
    };
    Ok(Response { code: head.code, body })
}

/// `GET /api/status` with the given timeout.
pub fn probe_with(port: u16, timeout: Duration) -> Probe {
    match request(port, "GET", "/api/status", &[], timeout) {
        Err(RequestError::Connect) => Probe::Nothing,
        Err(RequestError::Exchange) => Probe::Other,
        Ok(resp) => {
            if resp.code == 200 {
                if let Ok(value) = serde_json::from_slice::<Value>(&resp.body) {
                    // really Cloudfree Studio, not some other service on the port
                    if value.get("engine").is_some() {
                        return Probe::Studio(value);
                    }
                }
            }
            Probe::Other
        }
    }
}

/// `GET /api/status` with the Mac app's 1.5 s timeout.
pub fn probe(port: u16) -> Probe {
    probe_with(port, Duration::from_millis(1500))
}

/// `POST /api/llm/unload` (ready -> unload; the server answers 409 while it is busy).
pub fn unload_chat_model(port: u16) -> Option<u16> {
    request(port, "POST", "/api/llm/unload", &[], Duration::from_secs(10)).ok().map(|r| r.code)
}

/// `POST /api/app/shutdown` with the token only this shell knows. 202 = the server stops.
pub fn request_shutdown(port: u16, token: &str, timeout: Duration) -> Option<u16> {
    request(
        port,
        "POST",
        "/api/app/shutdown",
        &[("X-Studio-Shutdown-Token", token)],
        timeout,
    )
    .ok()
    .map(|r| r.code)
}

/// `GET /api/app/pending`: what the page asked for (another mode, the lock, a backup), or None.
pub fn pending(port: u16, token: &str) -> Option<&'static str> {
    let answer =
        request(port, "GET", "/api/app/pending", &[("X-Studio-Shutdown-Token", token)], Duration::from_secs(2)).ok()?;
    if answer.code != 200 {
        return None;
    }
    pending_action(&serde_json::from_slice::<Value>(&answer.body).ok()?)
}

/// The actions the supervisor knows; anything else is ignored.
fn pending_action(value: &Value) -> Option<&'static str> {
    const ACTIONS: [&str; 6] = ["standard", "offline", "enterprise", "lock", "backup", "restore"];
    let wanted = value.get("action")?.as_str()?;
    ACTIONS.into_iter().find(|action| *action == wanted)
}

/// The essentials of /api/status: is something running, is a chat model loaded, which UI language?
#[derive(Clone, Debug, Default)]
pub struct Status {
    pub llm_state: String,
    pub model: Option<String>,
    pub job_running: bool,
    /// What would stop with the server, one sentence each in the language of the interface.
    pub closing: Vec<String>,
    pub language: Option<Lang>,
}

impl Status {
    pub fn from_json(value: &Value) -> Status {
        let llm = value.get("llm");
        let llm_state = llm
            .and_then(|l| l.get("state"))
            .and_then(Value::as_str)
            .unwrap_or("unloaded")
            .to_string();
        let model = llm
            .and_then(|l| l.get("model"))
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|m| !m.is_empty())
            .map(str::to_string);
        let queue = value.get("queue");
        let job_running = queue
            .and_then(|q| q.get("running"))
            .map(|r| !r.is_null())
            .unwrap_or(false);
        let closing = match value.get("closing").and_then(Value::as_array) {
            Some(sentences) => sentences.iter().filter_map(Value::as_str).map(str::to_string).collect(),
            // A server from source that is older than this app
            None => {
                let media_running = value.get("media_job").map(|job| !job.is_null()).unwrap_or(false);
                let waiting = queue.and_then(|q| q.get("waiting")).and_then(Value::as_u64).unwrap_or(0);
                if job_running || media_running || waiting > 0 || llm_state == "generating" {
                    vec![l10n::still_working()]
                } else {
                    Vec::new()
                }
            }
        };
        let language = value.get("language").and_then(Value::as_str).and_then(Lang::parse);
        Status { llm_state, model, job_running, closing, language }
    }

    pub fn summary(&self) -> String {
        l10n::status_summary(&self.llm_state, self.model.as_deref(), self.job_running)
    }

    pub fn chat_model_loaded(&self) -> bool {
        self.llm_state == "ready"
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_right_proof_counts() {
        let (key, nonce) = ("a".repeat(64), "0".repeat(64));
        // the same value as in server/tests/test_enterprise.py
        let answer = b"ebf8960ce48e20bf9e70aedd7443409406602fe466aba3994775d44c614d0053";
        assert!(proven(answer, &nonce, &key));
        assert!(!proven(answer, &"1".repeat(64), &key), "an answer to an earlier question proves nothing");
        assert!(!proven(answer, &nonce, &"b".repeat(64)));
        assert!(!proven(b"", &nonce, &key));
        assert!(!proven(&answer[..63], &nonce, &key));
        assert!(!proven(key.as_bytes(), &nonce, &key));
    }

    #[test]
    fn pending_actions() {
        let action = |text: &str| pending_action(&serde_json::from_str::<Value>(text).unwrap());
        assert_eq!(action(r#"{"action": null}"#), None);
        assert_eq!(action(r#"{"action": "lock"}"#), Some("lock"));
        assert_eq!(action(r#"{"action": "lock\nswitch:standard"}"#), None);
        assert_eq!(action("{}"), None);
    }

    #[test]
    fn parses_content_length() {
        let raw = b"HTTP/1.1 200 OK\r\ncontent-length: 2\r\ncontent-type: application/json\r\n\r\n{}";
        assert!(response_complete(raw));
        let resp = parse_response(raw).ok().unwrap();
        assert_eq!(resp.code, 200);
        assert_eq!(resp.body, b"{}");
    }

    #[test]
    fn parses_chunked() {
        let raw = b"HTTP/1.1 202 Accepted\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nabcd\r\n2\r\nef\r\n0\r\n\r\n";
        assert!(response_complete(raw));
        assert_eq!(parse_response(raw).ok().unwrap().body, b"abcdef");
        assert!(!response_complete(b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nab"));
    }

    #[test]
    fn status_essentials() {
        let value: Value = serde_json::from_str(
            r#"{"engine":{},"llm":{"state":"ready","model":"Qwen3.6"},"queue":{"running":{"id":1},"waiting":3,"later":1},"language":"de"}"#,
        )
        .unwrap();
        let status = Status::from_json(&value);
        assert_eq!(status.llm_state, "ready");
        assert_eq!(status.model.as_deref(), Some("Qwen3.6"));
        assert!(status.job_running);
        assert_eq!(status.language, Some(Lang::De));
        let idle: Value =
            serde_json::from_str(r#"{"engine":{},"queue":{"running":null},"media_job":null}"#).unwrap();
        let idle = Status::from_json(&idle);
        assert!(!idle.job_running);
    }

    #[test]
    fn what_closing_would_stop() {
        let closing = |text: &str| Status::from_json(&serde_json::from_str::<Value>(text).unwrap()).closing;
        assert_eq!(
            closing(r#"{"engine":{},"media_job":{"name":"Waves"},"closing":["“Waves” is not finished yet.","A download pauses."]}"#),
            ["“Waves” is not finished yet.", "A download pauses."],
            "the words of the server"
        );
        // the model only loads, or a clip waits between two parts: the server knows that nothing is lost
        assert!(closing(r#"{"engine":{},"llm":{"state":"loading"},"closing":[]}"#).is_empty());
        // an older server says nothing: closing the window would still end its clip
        assert_eq!(closing(r#"{"engine":{},"media_job":{"name":"Waves","done":40,"total":100}}"#).len(), 1);
        assert_eq!(closing(r#"{"engine":{},"queue":{"running":null,"waiting":2}}"#).len(), 1);
        assert!(closing(r#"{"engine":{},"queue":{"running":null,"waiting":0},"media_job":null}"#).is_empty());
    }
}
