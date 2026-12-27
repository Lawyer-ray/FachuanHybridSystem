//! 集中日志脱敏（C-24）：与 Windows `Fachuan.Core.LogRedaction` 同口径。
//!
//! 所有写盘 / stderr 的日志行与崩溃报告在落地前统一经过 [`redact`]：
//! - 折平 CR/LF（防日志注入），截断到 [`MAX_MESSAGE_CHARS`] 字符；
//! - 遮蔽凭据（`Bearer …`、JWT、`token/password/authorization/cookie/api_key/...=…`、`sk-…`）；
//! - 遮蔽邮箱、Windows 盘符/UNC 路径、`/Users/<name>`、`/home/<name>` 与 `…/users|home/<name>` 用户段。
//!
//! 正则用 Rust `regex`（线性时间，无回溯 ReDoS）；路径扫描手写以复刻 Windows 端
//! 「遇到 `: ` 结束、保留后续诊断」的行为（Rust regex 不支持 lookaround）。

use std::sync::OnceLock;

use regex::Regex;

/// 单条日志消息上限（字符数）；超出截断并补 `…`。
pub const MAX_MESSAGE_CHARS: usize = 4096;

pub const SECRET_PLACEHOLDER: &str = "%Secret%";
pub const EMAIL_PLACEHOLDER: &str = "%Email%";
pub const PATH_PLACEHOLDER: &str = "%Path%";
pub const USER_PLACEHOLDER: &str = "%User%";

/// 脱敏后的单行文本（永不 panic；空串返回空串）。
pub fn redact(text: &str) -> String {
    if text.is_empty() {
        return String::new();
    }
    let one_line = text.replace('\r', " ").replace('\n', " ");
    let out = secret_regex().replace_all(&one_line, SECRET_PLACEHOLDER);
    let out = email_regex().replace_all(&out, EMAIL_PLACEHOLDER);
    let out = redact_paths(&out);
    let out = redact_user_segments(&out);
    truncate_chars(&out, MAX_MESSAGE_CHARS)
}

fn secret_regex() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    RX.get_or_init(|| {
        Regex::new(
            r#"(?i)(bearer\s+[A-Za-z0-9._~+/=\-]+|eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+|(?:access_token|refresh_token|password|passwd|pwd|secret|token|ticket|authorization|cookie|api[_-]?key|apikey)\b\s*[:=]\s*(?:"(?:[^"\\]|\\.)*"?|'(?:[^'\\]|\\.)*'?|[^&"\s,;}]+)|"(?:access_token|refresh_token|password|passwd|pwd|secret|token|ticket|authorization|cookie|api[_-]?key|apikey)"\s*:\s*(?:"(?:[^"\\]|\\.)*"?|[^,}\s]+)|sk-[A-Za-z0-9_\-]{16,})"#,
        )
        .expect("log redaction secret regex is valid")
    })
}

fn email_regex() -> &'static Regex {
    static RX: OnceLock<Regex> = OnceLock::new();
    RX.get_or_init(|| {
        Regex::new(r"[A-Za-z0-9._+\-]+(?:@|%40)[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
            .expect("log redaction email regex is valid")
    })
}

fn truncate_chars(value: &str, max_chars: usize) -> String {
    if value.chars().count() <= max_chars {
        return value.to_string();
    }
    let mut cut: String = value.chars().take(max_chars).collect();
    cut.push('…');
    cut
}

fn is_ascii_word(c: char) -> bool {
    c.is_ascii_alphanumeric() || c == '_'
}

/// 路径终止符：引号 / 尖括号 / 管道 / 换行（已折平）/ 末尾的 `: `（保留冒号后的诊断）。
fn path_stop(chars: &[char], i: usize) -> bool {
    match chars[i] {
        '"' | '\'' | '<' | '>' | '|' | '\r' | '\n' => true,
        ':' => match chars.get(i + 1) {
            None => true,
            Some(next) => next.is_whitespace(),
        },
        _ => false,
    }
}

fn starts_with_ignore_case(chars: &[char], i: usize, needle: &str) -> bool {
    let mut k = i;
    for expected in needle.chars() {
        match chars.get(k) {
            Some(actual) if actual.eq_ignore_ascii_case(&expected) => k += 1,
            _ => return false,
        }
    }
    true
}

fn scan_path(chars: &[char], start: usize, body_start: usize) -> usize {
    let mut k = body_start;
    while k < chars.len() && !path_stop(chars, k) {
        k += 1;
    }
    if k == start {
        start + 1
    } else {
        k
    }
}

/// 在 `i` 处尝试匹配一段路径；命中时返回字节长度（以字符计）。
fn path_match_len(chars: &[char], i: usize) -> Option<usize> {
    let prev = if i == 0 { None } else { chars.get(i - 1).copied() };
    let c = chars[i];

    // Windows 盘符路径：`C:\...`（前面不是 ASCII 字母数字/下划线，避免命中 URL scheme 等）。
    if c.is_ascii_alphabetic()
        && chars.get(i + 1) == Some(&':')
        && chars.get(i + 2) == Some(&'\\')
        && prev.map_or(true, |p| !is_ascii_word(p))
    {
        let end = scan_path(chars, i, i + 3);
        if end > i + 3 {
            return Some(end - i);
        }
    }

    // UNC 路径：`\\server\share...`
    if c == '\\' && chars.get(i + 1) == Some(&'\\') && prev != Some('\\') {
        let end = scan_path(chars, i, i + 2);
        if end > i + 2 {
            return Some(end - i);
        }
    }

    // Unix 家目录路径：`/Users/<name>...`、`/home/<name>...`
    if c == '/' && prev.map_or(true, |p| !is_ascii_word(p) && p != ':') {
        let prefix_len = if starts_with_ignore_case(chars, i + 1, "users") {
            6
        } else if starts_with_ignore_case(chars, i + 1, "home") {
            5
        } else {
            0
        };
        if prefix_len > 0 && chars.get(i + prefix_len) == Some(&'/') {
            let end = scan_path(chars, i, i + prefix_len + 1);
            if end > i + prefix_len + 1 {
                return Some(end - i);
            }
        }
    }

    None
}

fn redact_paths(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < chars.len() {
        if let Some(len) = path_match_len(&chars, i) {
            out.push_str(PATH_PLACEHOLDER);
            i += len;
            continue;
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

fn is_user_segment_stop(c: char) -> bool {
    matches!(c, '/' | '\\' | '"' | '\'' | '<' | '>' | '|' | '\r' | '\n') || c.is_whitespace()
}

/// 遮蔽 `…/users/<name>` / `…/home/<name>` 中的用户名段（对齐 Windows `UserSegmentRx`）。
fn redact_user_segments(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < chars.len() {
        let delim = chars[i];
        if delim == '/' || delim == '\\' {
            let name_len = if starts_with_ignore_case(&chars, i + 1, "users") {
                5
            } else if starts_with_ignore_case(&chars, i + 1, "home") {
                4
            } else {
                0
            };
            let after = i + 1 + name_len;
            if name_len > 0 && chars.get(after).copied() == Some(delim) {
                let seg_start = after + 1;
                let mut k = seg_start;
                while k < chars.len() && !is_user_segment_stop(chars[k]) {
                    k += 1;
                }
                if k > seg_start {
                    out.extend(&chars[i..seg_start]);
                    out.push_str(USER_PLACEHOLDER);
                    i = k;
                    continue;
                }
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn redact_empty_plain_and_bounded() {
        assert_eq!(redact(""), "");
        assert_eq!(redact("hello 世界"), "hello 世界");

        let input = "a".repeat(MAX_MESSAGE_CHARS + 50);
        let output = redact(&input);
        assert_eq!(output.chars().count(), MAX_MESSAGE_CHARS + 1);
        assert!(output.ends_with('…'));

        let cjk = "字".repeat(MAX_MESSAGE_CHARS + 10);
        let cjk_out = redact(&cjk);
        assert_eq!(cjk_out.chars().count(), MAX_MESSAGE_CHARS + 1);
        assert!(cjk_out.ends_with('…'));
    }

    #[test]
    fn redact_masks_bearer_jwt_query_email_and_paths() {
        // 测试向量为虚构串，仅用于验证脱敏规则。
        let jwt = concat!("eyJhbGciOiJIUzI1NiJ9.", "eyJzdWIiOiIxIn0.", "sig123");
        let text = format!(
            "Bearer abc.def-123 {jwt} access_token=secretvalue&x=1 alice@example.com /Users/alice/起诉状.docx /home/bob/secret.pdf"
        );
        let output = redact(&text);
        assert!(!output.contains("abc.def-123"));
        assert!(!output.contains("eyJhbGciOiJIUzI1NiJ9"));
        assert!(!output.contains("secretvalue"));
        assert!(!output.contains("alice@example.com"));
        assert!(!output.contains("alice"));
        assert!(!output.contains("起诉状.docx"));
        assert!(!output.contains("bob"));
        assert!(!output.contains("secret.pdf"));
        assert!(output.contains(SECRET_PLACEHOLDER));
        assert!(output.contains(EMAIL_PLACEHOLDER));
        assert!(output.contains(PATH_PLACEHOLDER));
        assert!(output.contains("x=1"));
    }

    #[test]
    fn redact_masks_download_ticket_and_quoted_secrets() {
        let ticket = redact("GET https://api.example.com/api/v1/files/1/download?ticket=abc123XYZ&x=1 ok");
        assert!(!ticket.contains("abc123XYZ"));
        assert!(ticket.contains(SECRET_PLACEHOLDER));
        assert!(ticket.contains("x=1"));

        let quoted = redact("password=\"my secret pass\"");
        assert!(!quoted.contains("secret"));
        assert!(quoted.contains(SECRET_PLACEHOLDER));

        let json = redact(r#"{"password":"hunter2","token":"abc123","refresh_token":"r1"}"#);
        assert!(!json.contains("hunter2"));
        assert!(!json.contains("abc123"));
        assert!(!json.contains("r1"));
        assert!(!json.contains("hunter2"));

        let headers = redact("Authorization: Bearer eyJx.y.z Cookie: sessionid=abc123 api_key=sk-abcdefghijklmnopqrstuvwxyz");
        assert!(!headers.contains("eyJx"));
        assert!(!headers.contains("sessionid"));
        assert!(!headers.contains("sk-abcdefghijklmnopqrstuvwxyz"));
    }

    #[test]
    fn redact_masks_windows_unc_and_unix_prefix_paths() {
        let win = redact("读取C:\\Users\\alice\\起诉状.docx");
        assert!(!win.contains("alice"));
        assert!(!win.contains("C:\\"));
        assert!(win.contains(PATH_PLACEHOLDER));

        let spaced = redact("打开 C:\\Users\\Jane Doe\\secret.pdf 失败");
        assert!(!spaced.contains("Jane"));
        assert!(!spaced.contains("secret.pdf"));

        let unc = redact("copy \\\\srv\\share\\a to \\\\srv2\\b");
        assert!(!unc.contains("srv"));
        assert!(!unc.contains("share"));

        let diag = redact("Failed to read C:\\Program Files\\App\\config.json: access denied");
        assert!(!diag.contains("Program Files"));
        assert!(diag.contains("access denied"));

        let unix = redact("读取/Users/alice/起诉状.docx");
        assert!(!unix.contains("alice"));
        assert!(!unix.contains("起诉状.docx"));
        assert!(unix.contains(PATH_PLACEHOLDER));

        let file_url = redact("file:///Users/alice/secret.pdf");
        assert!(!file_url.contains("alice"));
        assert!(!file_url.contains("secret.pdf"));
        assert!(file_url.contains(PATH_PLACEHOLDER));

        let user_segment = redact("prefix/users/alice/file");
        assert!(!user_segment.contains("alice"));
        assert!(user_segment.contains(USER_PLACEHOLDER));
    }

    #[test]
    fn redact_flattens_crlf_and_does_not_touch_lookalike_keys() {
        assert_eq!(redact("a\r\nb"), "a  b");
        let injected = redact("token=abc123\n[ERR] forged");
        assert!(!injected.contains("abc123"));
        assert!(!injected.contains('\n'));
        assert!(injected.contains("[ERR] forged"));

        // `tokenizer=` / `token_type=` 等仅前缀相同的键不应被误伤。
        assert_eq!(redact("tokenizer=enabled token_type=bearer"), "tokenizer=enabled token_type=bearer");
        // 中文前缀 + 空格路径。
        let url_path = redact("GET https://api.example.com/home/health ok");
        assert!(url_path.contains("ok"));
    }

    #[test]
    fn redact_token_pair_words_inside_diagnostics_still_keep_context() {
        let out = redact("refresh failed for /Users/alice/case.docx: token=abc123");
        assert!(out.contains("refresh failed"));
        assert!(out.contains("access") || out.contains("token") || out.contains(PATH_PLACEHOLDER));
        assert!(!out.contains("alice"));
        assert!(!out.contains("abc123"));
    }
}
