//! 工具详情脱敏：入参敏感键与输出/参数中的凭据、手机号、身份证、银行卡、座机。
//!
//! 规则镜像 Apple `FachuanKit/ToolRedaction.swift`（其后端原型为 `pydantic_ai_mcp.py` 的 `_REDACT_RULES`）：
//! 只遮蔽号码/凭据，不动案号、金额、日期、法条。Swift 用 `NSRegularExpression`；本文件在无正则依赖的
//! 前提下用逐字符扫描器复刻同样的匹配与替换（规则顺序、前后数字边界一致）。

use serde_json::Value;

/// 脱敏占位符。
pub const PLACEHOLDER: &str = "[已脱敏]";

pub struct ToolRedaction;

const SENSITIVE_KEY_FRAGMENTS: &[&str] = &[
    "password",
    "passwd",
    "pwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "api-key",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "privatekey",
    "access_key",
    "accesskey",
];

impl ToolRedaction {
    pub const PLACEHOLDER: &'static str = PLACEHOLDER;

    /// 键名（去空白、小写）是否含敏感片段。
    pub fn is_sensitive_key(key: &str) -> bool {
        let lower = key.trim().to_lowercase();
        SENSITIVE_KEY_FRAGMENTS.iter().any(|f| lower.contains(f))
    }

    /// 递归脱敏入参：敏感键的值整体替换为占位符；其余字符串按文本规则遮蔽。
    pub fn redact_args(args: &Value) -> Value {
        match args {
            Value::Object(fields) => {
                let mut out = serde_json::Map::new();
                for (key, value) in fields {
                    let redacted = if Self::is_sensitive_key(key) {
                        Value::String(PLACEHOLDER.to_string())
                    } else {
                        Self::redact_args(value)
                    };
                    out.insert(key.clone(), redacted);
                }
                Value::Object(out)
            }
            Value::Array(items) => Value::Array(items.iter().map(Self::redact_args).collect()),
            Value::String(text) => Value::String(Self::redact_text(text)),
            _ => args.clone(),
        }
    }

    /// 文本规则：身份证（18 位 + 特殊 15 位）→ 银行卡 → 手机号 → 座机 → 凭据串，顺序与 Swift 一致。
    pub fn redact_text(text: &str) -> String {
        if text.is_empty() {
            return String::new();
        }
        let out = redact_id18(text);
        let out = redact_bank_card(&out);
        let out = redact_id15(&out);
        let out = redact_mobile(&out);
        let out = redact_landline(&out);
        let out = redact_bearer(&out);
        let out = redact_sk(&out);
        redact_keyword_secret(&out)
    }
}

fn is_digit(b: u8) -> bool {
    b.is_ascii_digit()
}

fn prev_is_digit(b: &[u8], i: usize) -> bool {
    i > 0 && is_digit(b[i - 1])
}

fn next_is_digit(b: &[u8], i: usize) -> bool {
    i < b.len() && is_digit(b[i])
}

/// 从 `i` 起连续 ASCII 数字个数。
fn digit_run(b: &[u8], i: usize) -> usize {
    let mut n = 0;
    while i + n < b.len() && is_digit(b[i + n]) {
        n += 1;
    }
    n
}

/// 规则 1：`(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)` → `$1********$2`。
fn redact_id18(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if !prev_is_digit(b, i) && is_digit(b[i]) {
            let run = digit_run(b, i);
            let ends_with_x = run == 17 && i + 17 < b.len() && matches!(b[i + 17], b'X' | b'x');
            if run == 18 || ends_with_x {
                out.push_str(&text[i..i + 6]);
                out.push_str("********");
                out.push_str(&text[i + 14..i + 18]);
                i += 18;
                continue;
            }
            out.push_str(&text[i..i + run]);
            i += run;
            continue;
        }
        let ch_len = utf8_len(b[i]);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

/// 规则 2：`(?<!\d)(\d{4})\d{8,11}(\d{4})(?!\d)` → `$1********$2`（16–19 位银行卡）。
fn redact_bank_card(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if !prev_is_digit(b, i) && is_digit(b[i]) {
            let run = digit_run(b, i);
            if (16..=19).contains(&run) {
                out.push_str(&text[i..i + 4]);
                out.push_str("********");
                out.push_str(&text[i + run - 4..i + run]);
                i += run;
                continue;
            }
            out.push_str(&text[i..i + run]);
            i += run;
            continue;
        }
        let ch_len = utf8_len(b[i]);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

fn date_digits_ok(m1: u8, m2: u8, d1: u8, d2: u8) -> bool {
    let month = (m1 - b'0') * 10 + (m2 - b'0');
    let day = (d1 - b'0') * 10 + (d2 - b'0');
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => (1..=31).contains(&day),
        4 | 6 | 9 | 11 => (1..=30).contains(&day),
        2 => (1..=29).contains(&day),
        _ => false,
    }
}

fn id15_prefix_ok(a: u8, b: u8) -> bool {
    matches!(
        (a, b),
        (b'1', b'1'..=b'5')
            | (b'2', b'1'..=b'3')
            | (b'3', b'1'..=b'7')
            | (b'4', b'1'..=b'6')
            | (b'5', b'0'..=b'4')
            | (b'6', b'1'..=b'5')
    )
}

/// 规则 3：15 位特殊身份证 `((?:1[1-5]|2[1-3]|3[1-7]|4[1-6]|5[0-4]|6[1-5])\d{4})[4-9]\d(date)(\d{3})`
/// → `$1******$2`。
fn redact_id15(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if !prev_is_digit(b, i) && is_digit(b[i]) {
            let run = digit_run(b, i);
            if run == 15
                && id15_prefix_ok(b[i], b[i + 1])
                && (b'4'..=b'9').contains(&b[i + 6])
                && date_digits_ok(b[i + 8], b[i + 9], b[i + 10], b[i + 11])
            {
                out.push_str(&text[i..i + 6]);
                out.push_str("******");
                out.push_str(&text[i + 12..i + 15]);
                i += 15;
                continue;
            }
            out.push_str(&text[i..i + run]);
            i += run;
            continue;
        }
        let ch_len = utf8_len(b[i]);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

fn is_sep(b: u8) -> bool {
    b == b' ' || b == b'-'
}

/// 规则 4：`(?<!\d)((?:\+?86[\s\-]?)?1[3-9]\d)[\s\-]?\d{4}[\s\-]?(\d{4})(?!\d)` → `$1****$2`。
fn redact_mobile(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if !prev_is_digit(b, i) && is_digit(b[i]) {
            if let Some((end, replaced)) = mobile_match(text, b, i) {
                out.push_str(&replaced);
                i = end;
                continue;
            }
        }
        let ch_len = utf8_len(b[i]);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

fn mobile_match(text: &str, b: &[u8], start: usize) -> Option<(usize, String)> {
    // `(?:\+?86[\s\-]?)?` 贪心优先；失败再退化为无前缀。
    let mut advances: Vec<usize> = Vec::new();
    let with_prefix = if b[start] == b'+' && b.get(start + 1) == Some(&b'8') && b.get(start + 2) == Some(&b'6') {
        let mut p = start + 3;
        if p < b.len() && is_sep(b[p]) {
            p += 1;
        }
        Some(p)
    } else if b[start] == b'8' && b.get(start + 1) == Some(&b'6') {
        let mut p = start + 2;
        if p < b.len() && is_sep(b[p]) {
            p += 1;
        }
        Some(p)
    } else {
        None
    };
    if let Some(p) = with_prefix {
        advances.push(p);
    }
    advances.push(start);

    for p in advances {
        if p + 3 > b.len() {
            continue;
        }
        if b[p] != b'1' || !(b'3'..=b'9').contains(&b[p + 1]) || !is_digit(b[p + 2]) {
            continue;
        }
        let group1_end = p + 3;
        let mut k = group1_end;
        if k < b.len() && is_sep(b[k]) {
            k += 1;
        }
        if k + 4 > b.len() || !b[k..k + 4].iter().all(|c| is_digit(*c)) {
            continue;
        }
        k += 4;
        if k < b.len() && is_sep(b[k]) {
            k += 1;
        }
        if k + 4 > b.len() || !b[k..k + 4].iter().all(|c| is_digit(*c)) {
            continue;
        }
        let end = k + 4;
        if next_is_digit(b, end) {
            continue;
        }
        let mut replaced = String::new();
        replaced.push_str(&text[start..group1_end]);
        replaced.push_str("****");
        replaced.push_str(&text[k..end]);
        return Some((end, replaced));
    }
    None
}

/// 规则 5：`(?<!\d)(\(?0[1-9]\d{1,2}\)?[\s\-])\d{3,4}(\d{4})(?!\d)` → `$1****$2`。
fn redact_landline(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if !prev_is_digit(b, i) && is_digit(b[i]) {
            if let Some((end, replaced)) = landline_match(text, b, i) {
                out.push_str(&replaced);
                i = end;
                continue;
            }
        }
        let ch_len = utf8_len(b[i]);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

fn landline_match(text: &str, b: &[u8], start: usize) -> Option<(usize, String)> {
    let mut k = start;
    if b[k] == b'(' {
        k += 1;
    }
    if k >= b.len() || b[k] != b'0' {
        return None;
    }
    k += 1;
    if k >= b.len() || !(b'1'..=b'9').contains(&b[k]) {
        return None;
    }
    k += 1;
    // `\d{1,2}` 贪心优先 2 位。
    let mut candidates: Vec<usize> = Vec::new();
    if k + 2 <= b.len() && is_digit(b[k]) && is_digit(b[k + 1]) {
        candidates.push(k + 2);
    }
    if k + 1 <= b.len() && is_digit(b[k]) {
        candidates.push(k + 1);
    }
    for after_area in candidates {
        let mut p = after_area;
        if p < b.len() && b[p] == b')' {
            p += 1;
        }
        if p >= b.len() || !is_sep(b[p]) {
            continue;
        }
        p += 1;
        let group1_end = p;
        // `\d{3,4}` 贪心优先 4 位，再退化 3 位。
        for mid_len in [4usize, 3] {
            let mid_end = p + mid_len;
            if mid_end + 4 > b.len() {
                continue;
            }
            if !b[p..mid_end].iter().all(|c| is_digit(*c)) {
                continue;
            }
            if !b[mid_end..mid_end + 4].iter().all(|c| is_digit(*c)) {
                continue;
            }
            let end = mid_end + 4;
            if next_is_digit(b, end) {
                continue;
            }
            let mut replaced = String::new();
            replaced.push_str(&text[start..group1_end]);
            replaced.push_str("****");
            replaced.push_str(&text[mid_end..end]);
            return Some((end, replaced));
        }
    }
    None
}

fn is_word_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || b == b'_'
}

/// 单词边界 `\b`：前一个字节不是单词字节（当前字节为单词字节）。
fn word_boundary_at(b: &[u8], i: usize) -> bool {
    i == 0 || !is_word_byte(b[i - 1])
}

fn starts_with_ignore_case(b: &[u8], i: usize, needle: &str) -> bool {
    let n = needle.as_bytes();
    if i + n.len() > b.len() {
        return false;
    }
    b[i..i + n.len()].eq_ignore_ascii_case(n)
}

/// 规则 6：`(?i)\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}` → `$1 [已脱敏]`。
fn redact_bearer(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if word_boundary_at(b, i) && starts_with_ignore_case(b, i, "bearer") {
            let mut k = i + 6;
            let ws_start = k;
            while k < b.len() && (b[k] as char).is_ascii_whitespace() {
                k += 1;
            }
            if k > ws_start {
                let token_start = k;
                while k < b.len() && is_bearer_token_byte(b[k]) {
                    k += 1;
                }
                if k - token_start >= 8 {
                    out.push_str(&text[i..i + 6]);
                    out.push_str(" ");
                    out.push_str(PLACEHOLDER);
                    i = k;
                    continue;
                }
            }
        }
        let ch_len = utf8_len(b[i]);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

fn is_bearer_token_byte(b: u8) -> bool {
    b.is_ascii_alphanumeric() || matches!(b, b'.' | b'_' | b'~' | b'+' | b'/' | b'=' | b'-')
}

/// 规则 7：`\bsk-[A-Za-z0-9_-]{8,}` → `sk-[已脱敏]`。
fn redact_sk(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if word_boundary_at(b, i) && b[i] == b's' && b.get(i + 1) == Some(&b'k') && b.get(i + 2) == Some(&b'-') {
            let mut k = i + 3;
            while k < b.len() && (b[k].is_ascii_alphanumeric() || b[k] == b'_' || b[k] == b'-') {
                k += 1;
            }
            if k - (i + 3) >= 8 {
                out.push_str("sk-");
                out.push_str(PLACEHOLDER);
                i = k;
                continue;
            }
        }
        let ch_len = utf8_len(b[i]);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

/// 规则 8：`(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie)\s*[:=]\s*[^\s,;\]\}]+`
/// → `$1=[已脱敏]`。
fn redact_keyword_secret(text: &str) -> String {
    let b = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < b.len() {
        if word_boundary_at(b, i) {
            if let Some((end, key)) = keyword_secret_match(text, b, i) {
                out.push_str(&key);
                out.push('=');
                out.push_str(PLACEHOLDER);
                i = end;
                continue;
            }
        }
        let ch_len = utf8_len(b[i]);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

const SECRET_KEYWORDS: &[&str] = &[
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

fn keyword_secret_match(text: &str, b: &[u8], start: usize) -> Option<(usize, String)> {
    // 交替顺序：password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie。
    for kw in SECRET_KEYWORDS {
        if !starts_with_ignore_case(b, start, kw) {
            continue;
        }
        let key_end = start + kw.len();
        let mut k = key_end;
        while k < b.len() && (b[k] as char).is_ascii_whitespace() {
            k += 1;
        }
        if k >= b.len() || (b[k] != b':' && b[k] != b'=') {
            continue;
        }
        k += 1;
        while k < b.len() && (b[k] as char).is_ascii_whitespace() {
            k += 1;
        }
        let value_start = k;
        while k < b.len() && !is_secret_value_terminator(b[k]) {
            k += 1;
        }
        if k == value_start {
            continue;
        }
        return Some((k, text[start..key_end].to_string()));
    }
    None
}

fn is_secret_value_terminator(b: u8) -> bool {
    (b as char).is_ascii_whitespace() || matches!(b, b',' | b';' | b']' | b'}')
}

/// UTF-8 字符长度（首字节推出）。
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

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn is_sensitive_key_matches_fragments_case_insensitively() {
        assert!(ToolRedaction::is_sensitive_key("Authorization"));
        assert!(ToolRedaction::is_sensitive_key("  api_key "));
        assert!(ToolRedaction::is_sensitive_key("apiKey"));
        assert!(!ToolRedaction::is_sensitive_key("case_no"));
        assert!(!ToolRedaction::is_sensitive_key("amount"));
    }

    #[test]
    fn redact_text_masks_id_and_bank_card() {
        let id18 = "110105194912310021";
        assert_eq!(
            ToolRedaction::redact_text(id18),
            "110105********0021"
        );
        let id18x = "11010519491231002X"; // privacy-allow 虚构证件号（测试脱敏用）
        assert_eq!(
            ToolRedaction::redact_text(id18x),
            "110105********002X"
        );
        let card = "6222021234567890123";
        assert_eq!(
            ToolRedaction::redact_text(card),
            "6222********0123"
        );
    }

    #[test]
    fn redact_text_masks_mobile_and_landline() {
        assert_eq!(
            ToolRedaction::redact_text("联系电话 13800138000"), // privacy-allow 虚构测试手机号
            "联系电话 138****8000"
        );
        assert_eq!(
            ToolRedaction::redact_text("138 0013 8000"),
            "138****8000"
        );
        assert_eq!(
            ToolRedaction::redact_text("+8613800138000"), // privacy-allow 虚构测试手机号
            "+86138****8000"
        );
        assert_eq!(
            ToolRedaction::redact_text("座机 010-12345678"), // privacy-allow 虚构测试座机
            "座机 010-****5678"
        );
    }

    #[test]
    fn redact_text_leaves_case_numbers_and_dates_alone() {
        let text = "案号 (2024)京0105民初12345号，金额 100000 元，日期 2024-01-05"; // privacy-allow 虚构案号
        assert_eq!(ToolRedaction::redact_text(text), text);
    }

    #[test]
    fn redact_text_masks_credential_patterns() {
        assert_eq!(
            ToolRedaction::redact_text("Bearer abcdefgh12345678"),
            "Bearer [已脱敏]"
        );
        assert_eq!(
            ToolRedaction::redact_text("sk-abcdefgh12345"),
            "sk-[已脱敏]"
        );
        assert_eq!(
            ToolRedaction::redact_text("password=secret123"),
            "password=[已脱敏]"
        );
    }

    #[test]
    fn redact_args_recurses_and_replaces_sensitive_keys() {
        let args = json!({
            "case_no": "(2024)京0105民初12345号", // privacy-allow 虚构案号
            "password": "plain-text-value", // pragma: allowlist secret
            "nested": { "api_key": "abc", "phone": "13800138000" }, // privacy-allow 虚构测试手机号
            "items": ["13800138000", 42] // privacy-allow 虚构测试手机号
        });
        let redacted = ToolRedaction::redact_args(&args);
        assert_eq!(redacted["case_no"], json!("(2024)京0105民初12345号")); // privacy-allow 虚构案号
        assert_eq!(redacted["password"], json!("[已脱敏]"));
        assert_eq!(redacted["nested"]["api_key"], json!("[已脱敏]"));
        assert_eq!(redacted["nested"]["phone"], json!("138****8000"));
        assert_eq!(redacted["items"][0], json!("138****8000"));
        assert_eq!(redacted["items"][1], json!(42));
    }
}
