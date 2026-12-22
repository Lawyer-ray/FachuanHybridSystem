//! 会话导出（转录 → Markdown / 纯文本），对齐 Apple `FachuanKit/SessionExport.swift`：
//! 律师要把回答带进卷宗；导出只取当前已加载窗口。
//!
//! 导出范围与隐私口径：
//! - 服务端历史接口不返回总数，无法确认完整时一律标注 `partial`（导出文件头 + `preflight` 双重说明）；
//! - 默认不含思考过程、原始工具参数、凭据与文件地址；
//! - 扩展导出（`include_thinking` / `include_tools`）在预检和文件头明确提示敏感性；
//! - 隐藏业务/协议块、界面按钮名与工具参数不进入 Markdown / 纯文本。
//!
//! 临时文件生命周期（分享路径）：写入 `temporary_directory/法穿问答-<时间>.md`；分享完成后
//! 调用 `remove_temporary_file` 立即删除；导出前 / 启动时 `cleanup` 清理超过 24 小时的旧导出。
//! 只清理本应用生成的 `法穿问答-*.md`，不碰用户文件。

use crate::message_actions::{ExportRangeModel, MessageActions};
pub use crate::message_actions::ExportCompleteness;
use crate::models::{CopilotMessage, MessageRole};
use crate::tool_redaction::ToolRedaction;
use std::path::{Path, PathBuf};
use std::time::UNIX_EPOCH;

pub const DEFAULT_TITLE: &str = "法穿问答";

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SessionExportOptions {
    pub include_thinking: bool,
    pub include_tools: bool,
    pub title: String,
    /// 导出完整性；默认 `Partial`（客户端无法确认历史完整）。
    pub completeness: ExportCompleteness,
    /// 导出范围声明；None 时按 `completeness` 与消息条数自动生成。
    pub range_notice: Option<String>,
}

impl Default for SessionExportOptions {
    fn default() -> Self {
        Self {
            include_thinking: false,
            include_tools: false,
            title: DEFAULT_TITLE.to_string(),
            completeness: ExportCompleteness::Partial,
            range_notice: None,
        }
    }
}

impl SessionExportOptions {
    pub fn includes_sensitive_data(&self) -> bool {
        self.include_thinking || self.include_tools
    }
}

/// 导出前说明：范围（已加载 N 条 / 无法确认完整）与扩展导出的敏感性提示。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExportPreflight {
    pub loaded_count: usize,
    pub completeness: ExportCompleteness,
    pub range_notice: String,
    pub sensitivity_notice: Option<String>,
    pub includes_sensitive_data: bool,
}

pub struct SessionExporter;

impl SessionExporter {
    pub fn to_markdown(messages: &[CopilotMessage], options: &SessionExportOptions) -> String {
        render(messages, options, true)
    }

    pub fn to_plain_text(messages: &[CopilotMessage], options: &SessionExportOptions) -> String {
        render(messages, options, false)
    }

    /// 导出前说明：范围（当前已加载 N 条 / partial）与扩展导出敏感性。
    pub fn preflight(messages: &[CopilotMessage], options: &SessionExportOptions) -> ExportPreflight {
        let notice = options
            .range_notice
            .clone()
            .unwrap_or_else(|| Self::range_notice(messages.len(), options.completeness));
        let sensitive = Self::sensitivity_notice(options.include_thinking, options.include_tools);
        ExportPreflight {
            loaded_count: messages.len(),
            completeness: options.completeness,
            range_notice: notice,
            sensitivity_notice: sensitive,
            includes_sensitive_data: options.includes_sensitive_data(),
        }
    }

    /// 配合 `ExportRangeModel` 的预检入口：取消/失败/无权威总数都由模型标成 partial。
    pub fn preflight_with_range(
        messages: &[CopilotMessage],
        range: &ExportRangeModel,
        include_thinking: bool,
        include_tools: bool,
        title: &str,
    ) -> ExportPreflight {
        Self::preflight(
            messages,
            &SessionExportOptions {
                include_thinking,
                include_tools,
                title: title.to_string(),
                completeness: range.completeness(),
                range_notice: Some(range.scope_notice()),
            },
        )
    }

    pub fn range_notice(loaded_count: usize, completeness: ExportCompleteness) -> String {
        match completeness {
            ExportCompleteness::Complete => {
                format!("导出范围：当前已加载的 {} 条消息（已确认完整）。", loaded_count)
            }
            ExportCompleteness::Partial => format!(
                "导出范围：当前已加载的 {} 条消息；更早历史未加载或无法确认完整，已标注为部分记录（partial）。",
                loaded_count
            ),
        }
    }

    pub fn sensitivity_notice(include_thinking: bool, include_tools: bool) -> Option<String> {
        let mut parts: Vec<&str> = Vec::new();
        if include_thinking {
            parts.push("思考过程");
        }
        if include_tools {
            parts.push("工具调用记录");
        }
        if parts.is_empty() {
            return None;
        }
        Some(format!(
            "敏感导出：包含{}，可能含有模型内部推理、工具入参与材料摘录；仅供内部复核，请勿外传。",
            parts.join("与")
        ))
    }

    /// `法穿问答-2026-11-20-0930.md`；`now_unix` 按 UTC 分解，调用方传入本地偏移后的秒数即可得到本地文件名。
    pub fn filename(now_unix: i64) -> String {
        let days = now_unix.div_euclid(86400);
        let secs = now_unix.rem_euclid(86400);
        let (year, month, day) = civil_from_days(days);
        let hour = secs / 3600;
        let minute = (secs % 3600) / 60;
        format!(
            "{}-{:04}-{:02}-{:02}-{:02}{:02}.md",
            DEFAULT_TITLE, year, month, day, hour, minute
        )
    }

    /// 导出文本统一清洗：去隐藏协议块 → 凭据/号码脱敏 → 文件地址与内部定位符脱敏。
    /// `tool_output` 为 true 时额外抹掉工具输出里的 URL（可能指向内网文件下载地址）。
    pub fn sanitize_text(text: &str, tool_output: bool) -> String {
        if text.is_empty() {
            return String::new();
        }
        let mut out = MessageActions::strip_hidden_blocks(text);
        out = ToolRedaction::redact_text(&out);
        out = redact_credential_assignments(&out);
        out = strip_attachment_id(&out);
        out = strip_subpath(&out);
        out = strip_file_urls(&out);
        out = strip_absolute_paths(&out);
        out = strip_windows_paths(&out);
        if tool_output {
            out = strip_http_urls(&out);
        }
        // 已脱敏占位符再次被后续规则命中时会把 `]` 叠成 `]]` 或留下相邻占位符；统一收回单个占位符。
        out = out.replace("[已脱敏]]", "[已脱敏]");
        out = out.replace("[已脱敏] [已脱敏]", "[已脱敏]");
        out
    }
}

fn render(messages: &[CopilotMessage], options: &SessionExportOptions, markdown: bool) -> String {
    let sanitized_title = SessionExporter::sanitize_text(&options.title, false);
    let title = sanitized_title.trim();
    let title_text = if title.is_empty() { DEFAULT_TITLE } else { title };
    let mut out: Vec<String> = vec![
        if markdown {
            format!("# {}", title_text)
        } else {
            title_text.to_string()
        },
        String::new(),
    ];
    let notice = options
        .range_notice
        .clone()
        .unwrap_or_else(|| SessionExporter::range_notice(messages.len(), options.completeness));
    out.push(if markdown {
        format!("> {}", notice)
    } else {
        notice
    });
    out.push(String::new());
    if let Some(warning) =
        SessionExporter::sensitivity_notice(options.include_thinking, options.include_tools)
    {
        out.push(if markdown {
            format!("> ⚠️ {}", warning)
        } else {
            format!("⚠️ {}", warning)
        });
        out.push(String::new());
    }
    for message in messages {
        match message.role {
            MessageRole::User => {
                out.push(if markdown { "## 我：" } else { "我：" }.to_string());
                out.push(String::new());
                if let Some(reference) = reference_line(message) {
                    out.push(if markdown {
                        format!("> 引用：{}", reference)
                    } else {
                        format!("引用：{}", reference)
                    });
                    out.push(String::new());
                }
                let body = SessionExporter::sanitize_text(&message.content, false);
                if !body.is_empty() {
                    out.push(body);
                    out.push(String::new());
                }
            }
            MessageRole::Tool => {
                if options.include_tools {
                    out.push(tool_line(message));
                    out.push(String::new());
                }
            }
            MessageRole::Assistant => {
                let heading = answer_heading(message);
                out.push(if markdown {
                    format!("### {}", heading)
                } else {
                    heading
                });
                out.push(String::new());
                let thinking = SessionExporter::sanitize_text(&message.thinking, false);
                if options.include_thinking && !thinking.is_empty() {
                    if markdown {
                        for (index, line) in thinking.split('\n').enumerate() {
                            out.push(format!(
                                "> {}{}",
                                if index == 0 { "思考：" } else { "" },
                                line
                            ));
                        }
                    } else {
                        out.push(format!("思考：{}", thinking));
                    }
                    out.push(String::new());
                }
                let body = SessionExporter::sanitize_text(&message.content, false);
                if !body.is_empty() {
                    out.push(body);
                    out.push(String::new());
                }
                if message.truncated {
                    out.push(
                        if markdown {
                            "> （本条被中断，内容可能不完整）"
                        } else {
                            "（本条被中断，内容可能不完整）"
                        }
                        .to_string(),
                    );
                    out.push(String::new());
                }
            }
        }
    }
    format!("{}\n", out.join("\n").trim())
}

/// 引用 chip 压成一行可读文本；只留业务名/文件名，不带 `subpath`、`attachment_id` 等文件地址。
fn reference_line(message: &CopilotMessage) -> Option<String> {
    let mut parts: Vec<String> = Vec::new();
    if let Some(biz) = &message.biz_hint {
        parts.push(format!(
            "{}“{}” #{}",
            if biz.kind == "case" { "本案" } else { "本委托" },
            SessionExporter::sanitize_text(&biz.title, false),
            biz.ref_id
        ));
    }
    if let Some(page) = &message.page_hint {
        if !page.is_empty() {
            parts.push(format!("页面：{}", SessionExporter::sanitize_text(page, false)));
        }
    }
    for reference in &message.refs {
        parts.push(format!(
            "{}：{}",
            if reference.is_folder { "目录" } else { "文件" },
            SessionExporter::sanitize_text(&reference.name, false)
        ));
    }
    if let Some(quote) = &message.quote {
        parts.push(format!(
            "选段：{}「{}」",
            SessionExporter::sanitize_text(&quote.name, false),
            clip(&SessionExporter::sanitize_text(&quote.text, false), 40)
        ));
    }
    if parts.is_empty() {
        None
    } else {
        Some(parts.join("；"))
    }
}

fn answer_heading(message: &CopilotMessage) -> String {
    let agent = match message.agent_kind.as_deref() {
        Some(kind) if !kind.is_empty() => kind,
        _ => "pi",
    };
    let model = message.model.as_deref().unwrap_or("").trim();
    let agent_clean = SessionExporter::sanitize_text(agent, false);
    let model_clean = SessionExporter::sanitize_text(model, false);
    if model_clean.is_empty() {
        agent_clean
    } else {
        format!("{} · {}", agent_clean, model_clean)
    }
}

fn tool_line(message: &CopilotMessage) -> String {
    let name = SessionExporter::sanitize_text(message.tool_name.as_deref().unwrap_or("工具调用"), false);
    let first_raw = message.content.split('\n').next().unwrap_or("");
    let first = SessionExporter::sanitize_text(first_raw, true);
    format!(
        "- 🔧 {}：{}",
        name,
        if first.is_empty() {
            "（无输出）".to_string()
        } else {
            clip(&first, 80)
        }
    )
}

/// `\s+` → 单空格后再 trim；超过 `max` 字符截断并加省略号。
fn clip(text: &str, max: usize) -> String {
    let mut normalized = String::with_capacity(text.len());
    let mut in_ws = false;
    for ch in text.chars() {
        if ch.is_whitespace() {
            if !in_ws {
                normalized.push(' ');
                in_ws = true;
            }
        } else {
            normalized.push(ch);
            in_ws = false;
        }
    }
    let trimmed = normalized.trim();
    if trimmed.chars().count() <= max {
        return trimmed.to_string();
    }
    let prefix: String = trimmed.chars().take(max).collect();
    format!("{}…", prefix)
}

// MARK: - 导出临时文件生命周期

/// 只清理本应用生成的 `法穿问答-*.md`，不碰用户文件。
pub struct SessionExportTemporaryFiles;

impl SessionExportTemporaryFiles {
    pub const MAX_AGE_SECONDS: i64 = 24 * 60 * 60;
    pub const FILENAME_PREFIX: &'static str = "法穿问答-";

    pub fn temporary_path(directory: &Path, filename: &str) -> PathBuf {
        directory.join(filename)
    }

    /// 是否本应用导出文件名（`法穿问答-*.md`）。
    pub fn is_export_filename(name: &str) -> bool {
        name.starts_with(Self::FILENAME_PREFIX) && name.ends_with(".md")
    }

    /// 分享面板完成/取消回调后的即时清理点；只接受本应用导出文件名。
    pub fn remove_temporary_file(path: &Path) -> bool {
        let name = path
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or_default();
        if !Self::is_export_filename(name) {
            return false;
        }
        std::fs::remove_file(path).is_ok()
    }

    /// 每次导出前 / 应用启动时的超时清理点：删除超过 `older_than_seconds`（默认 24h）的旧导出。
    pub fn cleanup(directory: &Path, now_unix: i64, older_than_seconds: i64) -> Vec<PathBuf> {
        let Ok(entries) = std::fs::read_dir(directory) else {
            return Vec::new();
        };
        let mut removed: Vec<PathBuf> = Vec::new();
        for entry in entries.flatten() {
            let path = entry.path();
            let name = entry.file_name();
            let Some(name) = name.to_str() else { continue };
            if !Self::is_export_filename(name) {
                continue;
            }
            let modified = entry
                .metadata()
                .ok()
                .and_then(|meta| meta.modified().ok())
                .and_then(|time| time.duration_since(UNIX_EPOCH).ok())
                .map(|d| d.as_secs() as i64)
                .unwrap_or(i64::MIN / 2);
            if now_unix - modified < older_than_seconds {
                continue;
            }
            if std::fs::remove_file(&path).is_ok() {
                removed.push(path);
            }
        }
        removed
    }
}

// MARK: - 手写扫描器（替代 Swift 的 NSRegularExpression）

fn utf8_len(first: u8) -> usize {
    if first < 0x80 {
        1
    } else if first >> 5 == 0b110 {
        2
    } else if first >> 4 == 0b1110 {
        3
    } else if first >> 3 == 0b11110 {
        4
    } else {
        1
    }
}

fn is_word_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

fn word_boundary(b: &[u8], i: usize) -> bool {
    i == 0 || !is_word_byte(b[i - 1])
}

fn starts_with_ignore_case(b: &[u8], i: usize, needle: &str) -> bool {
    let n = needle.as_bytes();
    i + n.len() <= b.len() && b[i..i + n.len()].eq_ignore_ascii_case(n)
}

/// `[^\s，。；)）\]"']` 的终止字符（全角标点按字符比较，不能按字节）。
fn is_location_terminator(ch: char) -> bool {
    ch.is_whitespace() || matches!(ch, '，' | '。' | '；' | ')' | '）' | ']' | '"' | '\'')
}

/// 从 `from` 起消费到第一个终止字符（或文本结束），返回结束字节位置。
fn consume_until_terminator(text: &str, from: usize) -> usize {
    let mut end = from;
    for (offset, ch) in text[from..].char_indices() {
        if is_location_terminator(ch) {
            return from + offset;
        }
        end = from + offset + ch.len_utf8();
    }
    end
}

/// `(?i)("?(?:password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie)"?\s*[:=]\s*"?(?!\[已脱敏\]))[^"\s,;\]\}]+`
/// → `$1[已脱敏]`。
fn redact_credential_assignments(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if let Some((end, group1_end)) = credential_match(text, b, i) {
            out.push_str(&text[i..group1_end]);
            out.push_str("[已脱敏]");
            i = end;
            continue;
        }
        let len = utf8_len(b[i]);
        out.push_str(&text[i..i + len]);
        i += len;
    }
    out
}

const CREDENTIAL_KEYWORDS: &[&str] = &[
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "api-key",
    "apikey",
    "authorization",
    "cookie",
];

fn credential_match(text: &str, b: &[u8], start: usize) -> Option<(usize, usize)> {
    let mut k = start;
    if b.get(k) == Some(&b'"') {
        k += 1;
    }
    let keyword = CREDENTIAL_KEYWORDS
        .iter()
        .find(|kw| starts_with_ignore_case(b, k, kw))?;
    k += keyword.len();
    if b.get(k) == Some(&b'"') {
        k += 1;
    }
    while k < b.len() && (b[k] as char).is_ascii_whitespace() {
        k += 1;
    }
    if b.get(k) != Some(&b':') && b.get(k) != Some(&b'=') {
        return None;
    }
    k += 1;
    while k < b.len() && (b[k] as char).is_ascii_whitespace() {
        k += 1;
    }
    if b.get(k) == Some(&b'"') {
        k += 1;
    }
    // 负向环视：已经是占位符就不再重复遮蔽。
    if text[k..].starts_with("[已脱敏]") {
        return None;
    }
    let group1_end = k;
    let value_start = k;
    while k < b.len() && !is_credential_terminator(b[k]) {
        k += 1;
    }
    if k == value_start {
        return None;
    }
    Some((k, group1_end))
}

fn is_credential_terminator(b: u8) -> bool {
    (b as char).is_ascii_whitespace() || matches!(b, b'"' | b',' | b';' | b']' | b'}')
}

/// `\battachment_id=[A-Za-z0-9_-]+` → `attachment_id=[已省略]`。
fn strip_attachment_id(text: &str) -> String {
    const PREFIX: &str = "attachment_id=";
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if word_boundary(b, i) && text[i..].starts_with(PREFIX) {
            let mut k = i + PREFIX.len();
            while k < b.len() && (is_word_byte(b[k]) || b[k] == b'-') {
                k += 1;
            }
            if k > i + PREFIX.len() {
                out.push_str("attachment_id=[已省略]");
                i = k;
                continue;
            }
        }
        let len = utf8_len(b[i]);
        out.push_str(&text[i..i + len]);
        i += len;
    }
    out
}

/// `\bsubpath="[^"]*"` → `subpath=[已省略]`。
fn strip_subpath(text: &str) -> String {
    const PREFIX: &str = "subpath=\"";
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if word_boundary(b, i) && text[i..].starts_with(PREFIX) {
            if let Some(close) = b[i + PREFIX.len()..].iter().position(|c| *c == b'"') {
                out.push_str("subpath=[已省略]");
                i = i + PREFIX.len() + close + 1;
                continue;
            }
        }
        let len = utf8_len(b[i]);
        out.push_str(&text[i..i + len]);
        i += len;
    }
    out
}

/// `(?i)\bfile://[^\s，。；)）\]"']+` → `[文件地址已省略]`。
fn strip_file_urls(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if word_boundary(b, i) && starts_with_ignore_case(b, i, "file://") {
            let k = consume_until_terminator(text, i + 7);
            if k > i + 7 {
                out.push_str("[文件地址已省略]");
                i = k;
                continue;
            }
        }
        let len = utf8_len(b[i]);
        out.push_str(&text[i..i + len]);
        i += len;
    }
    out
}

const UNIX_ROOT_DIRS: &[&str] = &[
    "Users", "home", "private", "tmp", "var", "Volumes", "mnt", "data",
];

/// `(?<![\w:])/(?:Users|home|private|tmp|var|Volumes|mnt|data)/[^\s，。；)）\]"']+` → `[文件地址已省略]`。
fn strip_absolute_paths(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if b[i] == b'/' && (i == 0 || !(is_word_byte(b[i - 1]) || b[i - 1] == b':')) {
            let mut matched_end: Option<usize> = None;
            for dir in UNIX_ROOT_DIRS {
                let segment = format!("{}/", dir);
                if text[i + 1..].starts_with(&segment) {
                    let content_start = i + 1 + segment.len();
                    let k = consume_until_terminator(text, content_start);
                    if k > content_start {
                        matched_end = Some(k);
                    }
                    break;
                }
            }
            if let Some(k) = matched_end {
                out.push_str("[文件地址已省略]");
                i = k;
                continue;
            }
        }
        let len = utf8_len(b[i]);
        out.push_str(&text[i..i + len]);
        i += len;
    }
    out
}

/// `\b[A-Za-z]:\\[^\s，。；)）\]"']+` → `[文件地址已省略]`。
fn strip_windows_paths(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if word_boundary(b, i)
            && b[i].is_ascii_alphabetic()
            && b.get(i + 1) == Some(&b':')
            && b.get(i + 2) == Some(&b'\\')
        {
            let k = consume_until_terminator(text, i + 3);
            if k > i + 3 {
                out.push_str("[文件地址已省略]");
                i = k;
                continue;
            }
        }
        let len = utf8_len(b[i]);
        out.push_str(&text[i..i + len]);
        i += len;
    }
    out
}

/// `(?i)https?://[^\s，。；)）\]"']+` → `[链接已省略]`。
fn strip_http_urls(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        let scheme_len = if starts_with_ignore_case(b, i, "https://") {
            Some(8)
        } else if starts_with_ignore_case(b, i, "http://") {
            Some(7)
        } else {
            None
        };
        if let Some(scheme_len) = scheme_len {
            let k = consume_until_terminator(text, i + scheme_len);
            if k > i + scheme_len {
                out.push_str("[链接已省略]");
                i = k;
                continue;
            }
        }
        let len = utf8_len(b[i]);
        out.push_str(&text[i..i + len]);
        i += len;
    }
    out
}

fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719_468;
    let era = if z >= 0 { z } else { z - 146_096 } / 146_097;
    let doe = z - era * 146_097;
    let yoe = (doe - doe / 1460 + doe / 36_524 - doe / 146_096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{BizHint, CopilotMessage, MessageRole, SelectionQuote, SentRefMeta};

    fn user(content: &str) -> CopilotMessage {
        CopilotMessage {
            id: "u-1".into(),
            role: MessageRole::User,
            content: content.into(),
            ..Default::default()
        }
    }

    fn assistant(content: &str) -> CopilotMessage {
        CopilotMessage {
            id: "a-1".into(),
            role: MessageRole::Assistant,
            content: content.into(),
            agent_kind: Some("pi".into()),
            model: Some("demo-model".into()),
            ..Default::default()
        }
    }

    #[test]
    fn markdown_export_contains_headers_range_notice_and_reference_line() {
        let mut question = user("这笔违约金怎么算？");
        question.biz_hint = Some(BizHint {
            kind: "contract".into(),
            title: "样例采购合同".into(),
            ref_id: 5,
        });
        question.refs = vec![SentRefMeta {
            kind: "contract".into(),
            owner_id: 5,
            subpath: "parties".into(),
            name: "样例合同正文".into(),
            is_folder: false,
        }];
        question.quote = Some(SelectionQuote {
            kind: "contract".into(),
            owner_id: 5,
            subpath: "parties".into(),
            name: "样例条款".into(),
            text: "违约方应支付违约金。".into(),
        });

        let messages = vec![question, assistant("违约金按合同第 9 条计算。")];
        let markdown = SessionExporter::to_markdown(&messages, &SessionExportOptions::default());
        assert!(markdown.starts_with("# 法穿问答\n\n> 导出范围：当前已加载的 2 条消息"));
        assert!(markdown.contains("## 我："));
        assert!(markdown.contains(
            "> 引用：本委托“样例采购合同” #5；文件：样例合同正文；选段：样例条款「违约方应支付违约金。」"
        ));
        assert!(markdown.contains("### pi · demo-model"));
        assert!(markdown.ends_with("\n"));
        assert!(!markdown.contains("思考："));
    }

    #[test]
    fn tool_rows_and_thinking_only_appear_when_opted_in() {
        let tool = CopilotMessage {
            id: "t-1".into(),
            role: MessageRole::Tool,
            content: "行1\n行2".into(),
            tool_name: Some("mcp__fachuan__read_contract".into()),
            ..Default::default()
        };
        let mut answer = assistant("结论");
        answer.thinking = "先看条款\n再看金额".into();
        answer.truncated = true;
        let messages = vec![tool, answer];

        let default_text = SessionExporter::to_plain_text(&messages, &SessionExportOptions::default());
        assert!(!default_text.contains("🔧"));
        assert!(!default_text.contains("思考："));

        let options = SessionExportOptions {
            include_thinking: true,
            include_tools: true,
            ..Default::default()
        };
        assert!(options.includes_sensitive_data());
        let extended = SessionExporter::to_markdown(&messages, &options);
        assert!(extended.contains("> ⚠️ 敏感导出：包含思考过程与工具调用记录"));
        assert!(extended.contains("- 🔧 mcp__fachuan__read_contract：行1"));
        assert!(extended.contains("> 思考：先看条款"));
        assert!(extended.contains("> 再看金额"));
        assert!(extended.contains("> （本条被中断，内容可能不完整）"));
    }

    #[test]
    fn preflight_reports_range_and_sensitivity() {
        let messages = vec![assistant("回答")];
        let preflight = SessionExporter::preflight(&messages, &SessionExportOptions::default());
        assert_eq!(preflight.loaded_count, 1);
        assert_eq!(preflight.completeness, ExportCompleteness::Partial);
        assert!(preflight.range_notice.contains("partial"));
        assert_eq!(preflight.sensitivity_notice, None);
        assert!(!preflight.includes_sensitive_data);

        let complete = SessionExportOptions {
            completeness: ExportCompleteness::Complete,
            range_notice: Some("自定义范围".into()),
            include_tools: true,
            ..Default::default()
        };
        let preflight = SessionExporter::preflight(&messages, &complete);
        assert_eq!(preflight.range_notice, "自定义范围");
        assert!(preflight
            .sensitivity_notice
            .as_deref()
            .unwrap()
            .contains("工具调用记录"));
    }

    #[test]
    fn preflight_with_range_uses_range_model_completeness() {
        let loaded = vec![CopilotMessage {
            id: "local-1".into(),
            server_id: Some(1),
            role: MessageRole::Assistant,
            content: "回答".into(),
            ..Default::default()
        }];
        let mut range = ExportRangeModel::new(&loaded, true, Some(1));
        assert_eq!(range.phase(), crate::message_actions::ExportPhase::Loading);
        let preflight =
            SessionExporter::preflight_with_range(&loaded, &range, false, false, DEFAULT_TITLE);
        assert_eq!(preflight.completeness, ExportCompleteness::Partial);
        assert!(preflight.range_notice.contains("正在加载更早历史"));

        range.cancel();
        let cancelled =
            SessionExporter::preflight_with_range(&loaded, &range, false, false, DEFAULT_TITLE);
        assert!(cancelled.range_notice.contains("导出已取消"));
    }

    #[test]
    fn sanitize_text_strips_credentials_paths_and_protocol_markers() {
        assert_eq!(
            SessionExporter::sanitize_text(r#""token": "abc123secret""#, false),
            r#""token": "[已脱敏]""#
        );
        assert_eq!(
            SessionExporter::sanitize_text("password=abc123secret", false),
            "password=[已脱敏]"
        );
        assert_eq!(
            SessionExporter::sanitize_text("材料在 /home/demo/样例.pdf 里", false),
            "材料在 [文件地址已省略] 里"
        );
        assert_eq!(
            SessionExporter::sanitize_text("见 file:///tmp/demo/a.docx", false),
            "见 [文件地址已省略]"
        );
        assert_eq!(
            SessionExporter::sanitize_text("附件 attachment_id=doc_123 已解析", false),
            "附件 attachment_id=[已省略] 已解析"
        );
        assert_eq!(
            SessionExporter::sanitize_text("定位 subpath=\"parties\" 已用", false),
            "定位 subpath=[已省略] 已用"
        );
        assert_eq!(
            SessionExporter::sanitize_text("路径 C:\\Users\\demo\\a.docx 存在", false),
            "路径 [文件地址已省略] 存在"
        );
        assert_eq!(
            SessionExporter::sanitize_text("[当前业务：样例项目]\n正文", false),
            "正文"
        );
        assert_eq!(
            SessionExporter::sanitize_text("下载 https://inner.example.test/f?id=1 完成", true),
            "下载 [链接已省略] 完成"
        );
        // 非工具输出时 URL 不抹（只抹内网工具地址）
        assert!(SessionExporter::sanitize_text("https://example.test/a", false)
            .contains("https://example.test/a"));
    }

    #[test]
    fn filename_uses_timestamp_components() {
        // 2023-11-14T22:13:20Z
        assert_eq!(
            SessionExporter::filename(1_700_000_000),
            "法穿问答-2023-11-14-2213.md"
        );
    }

    #[test]
    fn temporary_files_cleanup_only_touches_export_files() {
        assert!(SessionExportTemporaryFiles::is_export_filename("法穿问答-2023-11-14-2213.md"));
        assert!(!SessionExportTemporaryFiles::is_export_filename("notes.md"));

        let dir = std::env::temp_dir().join("fachuan-session-export-test");
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let export_file = SessionExportTemporaryFiles::temporary_path(&dir, "法穿问答-2023-11-14-2213.md");
        let other_file = SessionExportTemporaryFiles::temporary_path(&dir, "user-notes.md");
        std::fs::write(&export_file, "md").unwrap();
        std::fs::write(&other_file, "md").unwrap();

        // 刚写入的文件：未超 24h 不删
        let modified = std::fs::metadata(&export_file)
            .unwrap()
            .modified()
            .unwrap()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_secs() as i64;
        assert!(SessionExportTemporaryFiles::cleanup(&dir, modified + 60, 86_400).is_empty());
        assert!(export_file.exists());

        // 超过 24h 后只删本应用的导出文件（user-notes.md 不碰）
        let removed = SessionExportTemporaryFiles::cleanup(&dir, modified + 86_401, 86_400);
        assert_eq!(removed.len(), 1);
        assert!(!export_file.exists());
        assert!(other_file.exists());

        // older_than = 0：刚写的导出也会被清理
        std::fs::write(&export_file, "md").unwrap();

        let removed = SessionExportTemporaryFiles::cleanup(&dir, modified + 86_401, 0);
        assert_eq!(removed.len(), 1);
        assert!(!export_file.exists());

        // 直接删除点：只接受导出文件名
        assert!(!SessionExportTemporaryFiles::remove_temporary_file(&other_file));
        assert!(other_file.exists());
        std::fs::write(&export_file, "md").unwrap();
        assert!(SessionExportTemporaryFiles::remove_temporary_file(&export_file));
        assert!(!export_file.exists());

        let _ = std::fs::remove_dir_all(&dir);
    }
}
