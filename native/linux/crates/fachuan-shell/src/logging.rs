//! Lightweight, privacy-safe structured logging and crash hook.
//!
//! Writes timestamped `tracing` events to
//! `$XDG_STATE_HOME/top.xlaw.fachuan/fachuan.log` (rotating at 5 MiB, mode
//! `0600`) and panic reports to `crash.log`. Never logs credentials, tokens,
//! draft text or message bodies.

use std::fs::{File, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};

use fachuan_core::log_redaction;
use tracing::field::{Field, Visit};
use tracing::span::{Attributes, Id, Record};
use tracing::{Event, Level, Metadata, Subscriber};

const MAX_LOG_BYTES: u64 = 5 * 1024 * 1024;

/// `$XDG_STATE_HOME/top.xlaw.fachuan` (fallback `~/.local/state/top.xlaw.fachuan`).
pub fn state_dir() -> Option<PathBuf> {
    if let Some(xdg) = std::env::var_os("XDG_STATE_HOME").filter(|v| !v.is_empty()) {
        let path = PathBuf::from(xdg);
        if path.is_absolute() {
            return Some(path.join("top.xlaw.fachuan"));
        }
    }
    let home = std::env::var_os("HOME").filter(|v| !v.is_empty())?;
    Some(
        PathBuf::from(home)
            .join(".local")
            .join("state")
            .join("top.xlaw.fachuan"),
    )
}

/// Initialize the file-backed tracing subscriber and panic crash hook.
pub fn init() {
    let min_level = parse_log_level(std::env::var("FACHUAN_LOG").ok().as_deref());
    let mirror_stderr = std::env::var_os("FACHUAN_LOG").is_some();
    let log_file = open_log_file("fachuan.log");

    let subscriber = FileSubscriber {
        min_level,
        mirror_stderr,
        file: Arc::new(Mutex::new(log_file)),
        next_span_id: AtomicU64::new(1),
    };
    let _ = tracing::subscriber::set_global_default(subscriber);

    install_panic_hook();
}

fn parse_log_level(raw: Option<&str>) -> Level {
    match raw
        .unwrap_or("info")
        .trim()
        .to_ascii_lowercase()
        .as_str()
    {
        "trace" => Level::TRACE,
        "debug" => Level::DEBUG,
        "warn" | "warning" => Level::WARN,
        "error" => Level::ERROR,
        _ => Level::INFO,
    }
}

fn open_log_file(filename: &str) -> Option<File> {
    let dir = state_dir()?;
    std::fs::create_dir_all(&dir).ok()?;
    restrict_dir(&dir);
    let path = dir.join(filename);
    if let Ok(meta) = std::fs::metadata(&path) {
        if meta.len() > MAX_LOG_BYTES {
            let rotated = dir.join(format!("{filename}.1"));
            let _ = std::fs::rename(&path, &rotated);
        }
    }
    open_private_append(&path).ok()
}

fn install_panic_hook() {
    let previous = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        if let Some(mut file) = open_log_file("crash.log") {
            let ts = now_secs();
            let location = info
                .location()
                .map(|loc| format!("{}:{}:{}", loc.file(), loc.line(), loc.column()))
                .unwrap_or_else(|| "unknown".to_string());
            let payload = if let Some(s) = info.payload().downcast_ref::<&str>() {
                (*s).to_string()
            } else if let Some(s) = info.payload().downcast_ref::<String>() {
                s.clone()
            } else {
                "non-string panic payload".to_string()
            };
            let _ = writeln!(
                file,
                "[{ts}] PANIC at {}: {}",
                log_redaction::redact(&location),
                log_redaction::redact(&payload)
            );
            let _ = file.flush();
        }
        previous(info);
    }));
}

struct FileSubscriber {
    min_level: Level,
    mirror_stderr: bool,
    file: Arc<Mutex<Option<File>>>,
    next_span_id: AtomicU64,
}

impl Subscriber for FileSubscriber {
    fn enabled(&self, metadata: &Metadata<'_>) -> bool {
        *metadata.level() <= self.min_level
    }

    fn new_span(&self, _span: &Attributes<'_>) -> Id {
        Id::from_u64(self.next_span_id.fetch_add(1, Ordering::Relaxed))
    }

    fn record(&self, _span: &Id, _values: &Record<'_>) {}
    fn record_follows_from(&self, _span: &Id, _follows: &Id) {}

    fn event(&self, event: &Event<'_>) {
        let meta = event.metadata();
        if !self.enabled(meta) {
            return;
        }
        let mut visitor = FieldFormatter::default();
        event.record(&mut visitor);
        // C-24：所有日志行在落盘 / 镜像 stderr 前统一集中脱敏（token、Authorization、路径、邮箱等），
        // 不再只依赖调用方自觉不传敏感值。
        let body = redact_event_body(visitor.out.trim());
        let line = format!(
            "[{}] {:<5} {} {}\n",
            now_secs(),
            meta.level(),
            meta.target(),
            body
        );
        if self.mirror_stderr {
            let _ = std::io::stderr().write_all(line.as_bytes());
        }
        if let Ok(mut guard) = self.file.lock() {
            if let Some(file) = guard.as_mut() {
                let _ = file.write_all(line.as_bytes());
            }
        }
    }

    fn enter(&self, _span: &Id) {}
    fn exit(&self, _span: &Id) {}
}

#[derive(Default)]
struct FieldFormatter {
    out: String,
}

impl Visit for FieldFormatter {
    fn record_debug(&mut self, field: &Field, value: &dyn std::fmt::Debug) {
        use std::fmt::Write as _;
        if field.name() == "message" {
            let _ = write!(&mut self.out, "{value:?} ");
        } else {
            let _ = write!(&mut self.out, "{}={value:?} ", field.name());
        }
    }

    fn record_str(&mut self, field: &Field, value: &str) {
        use std::fmt::Write as _;
        if field.name() == "message" {
            let _ = write!(&mut self.out, "{value} ");
        } else {
            let _ = write!(&mut self.out, "{}={value} ", field.name());
        }
    }
}

/// 单条事件正文的集中脱敏入口（抽成函数便于单测钉住管线）。
fn redact_event_body(raw: &str) -> String {
    log_redaction::redact(raw)
}

fn now_secs() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0)
}

#[cfg(unix)]
fn restrict_dir(path: &Path) {
    use std::os::unix::fs::PermissionsExt;
    let _ = std::fs::set_permissions(path, std::fs::Permissions::from_mode(0o700));
}

#[cfg(not(unix))]
fn restrict_dir(_path: &Path) {}

#[cfg(unix)]
fn open_private_append(path: &Path) -> std::io::Result<File> {
    use std::os::unix::fs::OpenOptionsExt;
    OpenOptions::new()
        .create(true)
        .append(true)
        .mode(0o600)
        .open(path)
}

#[cfg(not(unix))]
fn open_private_append(path: &Path) -> std::io::Result<File> {
    OpenOptions::new().create(true).append(true).open(path)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn redact_event_body_masks_secrets_paths_and_emails() {
        let raw = "token=abc123 Bearer eyJx.y.z /Users/alice/起诉状.docx: alice@example.com";
        let out = redact_event_body(raw);
        assert!(!out.contains("abc123"));
        assert!(!out.contains("eyJx.y.z"));
        assert!(!out.contains("alice"));
        assert!(!out.contains("起诉状.docx"));
        assert!(!out.contains("alice@example.com"));
        assert!(out.contains("%Secret%"));
        assert!(out.contains("%Path%"));
        assert!(out.contains("%Email%"));
    }

    #[test]
    fn redact_event_body_flattens_newlines_and_bounds_length() {
        let injected = redact_event_body("first line\n[ERR] forged token=secretvalue");
        assert!(!injected.contains('\n'));
        assert!(injected.contains("first line [ERR] forged"));
        assert!(!injected.contains("secretvalue"));

        let long = "x".repeat(log_redaction::MAX_MESSAGE_CHARS + 20);
        let bounded = redact_event_body(&long);
        assert_eq!(bounded.chars().count(), log_redaction::MAX_MESSAGE_CHARS + 1);
        assert!(bounded.ends_with('…'));
    }

    #[test]
    fn redact_event_body_plain_text_unchanged() {
        assert_eq!(redact_event_body("starting Fachuan Linux client"), "starting Fachuan Linux client");
        assert_eq!(redact_event_body(""), "");
    }
}
