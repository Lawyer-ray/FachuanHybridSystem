//! 工具返回原文 → 可读纯文本，以及工具结果里的 `[page: N]` 页标切段。
//!
//! 1:1 移植自 Swift `ToolContent.swift`（对齐 `frontend/src/features/copilot/domain/tool-content.ts`
//! 与 `page-span.ts`）。唯一偏差：Swift 用 `JSONSerialization` 美化 JSON（冒号前有空格，
//! 形如 `"a" : 1`），这里用 `serde_json` 的 2 空格缩进（`"a": 1`），键序同样按字典序。

use serde_json::Value;

pub struct ToolContent;

/// MCP 信封头：`{ 'type': 'text', 'text': '…'`。
fn unwrap_mcp_envelope(source: &str) -> Option<String> {
    let chars: Vec<char> = source.chars().collect();
    let mut i = 0usize;
    let skip_ws = |i: &mut usize| {
        while *i < chars.len() && chars[*i].is_whitespace() {
            *i += 1;
        }
    };
    let expect = |i: &mut usize, literal: &str| -> bool {
        let lit: Vec<char> = literal.chars().collect();
        if *i + lit.len() > chars.len() {
            return false;
        }
        if chars[*i..*i + lit.len()] != lit[..] {
            return false;
        }
        *i += lit.len();
        true
    };

    skip_ws(&mut i);
    if !expect(&mut i, "{") {
        return None;
    }
    skip_ws(&mut i);
    if !expect(&mut i, "'type'") {
        return None;
    }
    skip_ws(&mut i);
    if !expect(&mut i, ":") {
        return None;
    }
    skip_ws(&mut i);
    if !expect(&mut i, "'text'") {
        return None;
    }
    skip_ws(&mut i);
    if !expect(&mut i, ",") {
        return None;
    }
    skip_ws(&mut i);
    if !expect(&mut i, "'text'") {
        return None;
    }
    skip_ws(&mut i);
    if !expect(&mut i, ":") {
        return None;
    }
    skip_ws(&mut i);
    if !expect(&mut i, "'") {
        return None;
    }

    let mut text = String::new();
    while i < chars.len() {
        let ch = chars[i];
        if ch == '\\' {
            if i + 1 >= chars.len() {
                return None;
            }
            let next = chars[i + 1];
            if next == '\'' {
                text.push('\'');
            } else {
                text.push(ch);
                text.push(next);
            }
            i += 2;
            continue;
        }
        if ch == '\'' {
            let tail: String = chars[i + 1..].iter().collect();
            return if tail.trim() == "}" { Some(text) } else { None };
        }
        text.push(ch);
        i += 1;
    }
    Some(text)
}

/// 字面转义（`\n` 两个字符）→ 真字符。单趟扫描；未知转义原样保留。
fn unescape_literal_escapes(text: &str) -> String {
    if !text.contains('\\') {
        return text.to_string();
    }
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut index = 0usize;
    while index < chars.len() {
        let ch = chars[index];
        if ch != '\\' {
            out.push(ch);
            index += 1;
            continue;
        }
        let next = chars.get(index + 1).copied();
        let decoded = match next {
            Some('n') => Some('\n'),
            Some('t') => Some('\t'),
            Some('r') => Some('\r'),
            Some('"') => Some('"'),
            Some('\\') => Some('\\'),
            Some('\'') => Some('\''),
            Some('/') => Some('/'),
            _ => None,
        };
        match decoded {
            Some(decoded) => {
                out.push(decoded);
                index += 2;
            }
            None => {
                out.push(ch);
                index += 1;
            }
        }
    }
    out
}

fn parse_json(text: &str) -> Option<Value> {
    serde_json::from_str::<Value>(text).ok()
}

fn readable_payload(payload: &str) -> String {
    let mut value = parse_json(payload);
    if value.is_none() {
        value = parse_json(&unescape_literal_escapes(payload));
    }
    if let Some(value) = value {
        if let Value::String(inner) = value {
            return readable_payload(&inner);
        }
        if value.is_object() || value.is_array() {
            if let Ok(text) = serde_json::to_string_pretty(&value) {
                return text;
            }
        }
    }
    unescape_literal_escapes(payload)
}

fn is_word_char(ch: char) -> bool {
    ch.is_alphanumeric() || ch == '_'
}

/// `<br\b[^>]*>|</(?:p|div|li|tr|h[1-6])\s*>` → `\n`（大小写不敏感）。
fn replace_break_tags(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0usize;
    while i < chars.len() {
        if chars[i] == '<' {
            if let Some(end) = match_break_tag(&chars, i) {
                out.push('\n');
                i = end;
                continue;
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

/// 从 `chars[start] == '<'` 起匹配换行标签，返回匹配结束后的下标。
fn match_break_tag(chars: &[char], start: usize) -> Option<usize> {
    let n = chars.len();
    let at = |i: usize| -> Option<char> { chars.get(i).map(|ch| ch.to_ascii_lowercase()) };
    let name_at = |cursor: usize, literal: &str| -> bool {
        let lit: Vec<char> = literal.chars().collect();
        if cursor + lit.len() > n {
            return false;
        }
        (0..lit.len()).all(|k| chars[cursor + k].to_ascii_lowercase() == lit[k])
    };

    // `<br\b[^>]*>`
    if at(start + 1) == Some('b') && at(start + 2) == Some('r') {
        let boundary_ok = match chars.get(start + 3) {
            None => false,
            Some(ch) => !is_word_char(*ch),
        };
        if boundary_ok {
            if let Some(close) = chars[start + 3..].iter().position(|ch| *ch == '>') {
                return Some(start + 3 + close + 1);
            }
        }
    }

    // `</(?:p|div|li|tr|h[1-6])\s*>`
    if at(start + 1) == Some('/') {
        let mut cursor = start + 2;
        let mut matched_name = false;
        for alt in ["div", "li", "tr", "p"] {
            if name_at(cursor, alt) {
                cursor += alt.len();
                matched_name = true;
                break;
            }
        }
        if !matched_name && at(cursor) == Some('h') {
            if let Some(digit) = chars.get(cursor + 1).and_then(|ch| ch.to_digit(10)) {
                if (1..=6).contains(&digit) {
                    cursor += 2;
                    matched_name = true;
                }
            }
        }
        if matched_name {
            while cursor < n && chars[cursor].is_whitespace() {
                cursor += 1;
            }
            if chars.get(cursor) == Some(&'>') {
                return Some(cursor + 1);
            }
        }
    }
    None
}

/// `<[^>]+>` → 空串。
fn strip_tags(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0usize;
    while i < chars.len() {
        if chars[i] == '<' {
            if let Some(offset) = chars[i + 1..].iter().position(|ch| *ch == '>') {
                if offset >= 1 {
                    i = i + 1 + offset + 1;
                    continue;
                }
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

fn decode_entity(body: &str) -> String {
    let lower = body.to_lowercase();
    let named = match lower.as_str() {
        "nbsp" => Some(" "),
        "amp" => Some("&"),
        "lt" => Some("<"),
        "gt" => Some(">"),
        "quot" => Some("\""),
        "#39" => Some("'"),
        _ => None,
    };
    if let Some(named) = named {
        return named.to_string();
    }
    let code: Option<u32> = if let Some(hex) = lower.strip_prefix("#x") {
        u32::from_str_radix(hex, 16).ok()
    } else if let Some(dec) = lower.strip_prefix('#') {
        dec.parse::<u32>().ok()
    } else {
        None
    };
    match code.and_then(char::from_u32) {
        Some(ch) => ch.to_string(),
        None => format!("&{body};"),
    }
}

/// `&(nbsp|amp|lt|gt|quot|#39|#x[0-9a-f]+|#[0-9]+);`（大小写不敏感）解码。
fn decode_entities(text: &str) -> String {
    if !text.contains('&') {
        return text.to_string();
    }
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0usize;
    while i < chars.len() {
        if chars[i] == '&' {
            if let Some((end, body)) = match_entity(&chars, i) {
                out.push_str(&decode_entity(&body));
                i = end;
                continue;
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

/// 从 `&` 起匹配实体，返回（结束后下标，实体名）。
fn match_entity(chars: &[char], start: usize) -> Option<(usize, String)> {
    let mut cursor = start + 1;
    let mut body = String::new();
    while cursor < chars.len() && chars[cursor] != ';' {
        let ch = chars[cursor];
        if !(ch.is_ascii_alphanumeric() || ch == '#') {
            return None;
        }
        body.push(ch);
        cursor += 1;
    }
    if cursor >= chars.len() || chars[cursor] != ';' {
        return None;
    }
    let lower = body.to_lowercase();
    let valid = match lower.as_str() {
        "nbsp" | "amp" | "lt" | "gt" | "quot" | "#39" => true,
        _ => {
            if let Some(hex) = lower.strip_prefix("#x") {
                !hex.is_empty() && hex.chars().all(|c| c.is_ascii_hexdigit())
            } else if let Some(dec) = lower.strip_prefix('#') {
                !dec.is_empty() && dec.chars().all(|c| c.is_ascii_digit())
            } else {
                false
            }
        }
    };
    if !valid {
        return None;
    }
    Some((cursor + 1, body))
}

/// 结构标签换行、其余标签剥掉、实体在剥标签之后解码（`&lt;b&gt;` 是文字）。
fn html_to_text(text: &str) -> String {
    if !text.contains('<') && !text.contains('&') {
        return text.to_string();
    }
    let result = replace_break_tags(text);
    let result = strip_tags(&result);
    decode_entities(&result)
}

/// 把 3 个及以上连续换行折叠成 2 个。
fn collapse_newlines(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut run = 0usize;
    for ch in text.chars() {
        if ch == '\n' {
            run += 1;
            if run <= 2 {
                out.push(ch);
            }
        } else {
            run = 0;
            out.push(ch);
        }
    }
    out
}

impl ToolContent {
    /// 工具返回原文 → 可读文本（绝不注入 HTML）。
    ///
    /// 串联：MCP 信封拆壳 → 解字面转义 → JSON 美化 → HTML 兜底 → 收尾。
    pub fn format(raw: Option<&str>) -> String {
        let source = raw.map(|text| text.trim()).unwrap_or("");
        if source.is_empty() {
            return String::new();
        }
        let payload = unwrap_mcp_envelope(source).unwrap_or_else(|| source.to_string());
        let text = html_to_text(&readable_payload(&payload));
        collapse_newlines(&text).trim().to_string()
    }

    /// 按 `[page: N]` 切段：剔除页标、丢空段、合并相邻同页；无页标整段 `page` 为 nil。
    pub fn split_page_spans(text: &str) -> Vec<(Option<i32>, String)> {
        let chars: Vec<char> = text.chars().collect();
        let mut spans: Vec<(Option<i32>, String)> = Vec::new();

        fn push(spans: &mut Vec<(Option<i32>, String)>, chunk: &str, page: Option<i32>) {
            let trimmed = chunk.trim();
            if trimmed.is_empty() {
                return;
            }
            if let Some(last) = spans.last_mut() {
                if last.0 == page {
                    last.1.push('\n');
                    last.1.push_str(trimmed);
                    return;
                }
            }
            spans.push((page, trimmed.to_string()));
        }

        let mut page: Option<i32> = None;
        let mut cursor = 0usize;
        for (start, end, number) in page_marks(&chars) {
            let chunk: String = chars[cursor..start].iter().collect();
            push(&mut spans, &chunk, page);
            page = Some(number);
            cursor = end;
        }
        let tail: String = chars[cursor..].iter().collect();
        push(&mut spans, &tail, page);

        spans
    }
}

/// 找出所有 `\[page:\s*(\d{1,6})\s*\]`（大小写不敏感）匹配，返回（起点，终点，页号）。
fn page_marks(chars: &[char]) -> Vec<(usize, usize, i32)> {
    let mut marks = Vec::new();
    let mut i = 0usize;
    while i < chars.len() {
        if chars[i] != '[' {
            i += 1;
            continue;
        }
        let head: Vec<char> = chars[i + 1..].iter().take(5).map(|c| c.to_ascii_lowercase()).collect();
        if head != ['p', 'a', 'g', 'e', ':'] {
            i += 1;
            continue;
        }
        let mut cursor = i + 6;
        while cursor < chars.len() && chars[cursor].is_whitespace() {
            cursor += 1;
        }
        let digits_start = cursor;
        while cursor < chars.len() && chars[cursor].is_ascii_digit() {
            cursor += 1;
        }
        let digit_count = cursor - digits_start;
        if digit_count == 0 || digit_count > 6 {
            i += 1;
            continue;
        }
        let number: i32 = match chars[digits_start..cursor].iter().collect::<String>().parse() {
            Ok(number) => number,
            Err(_) => {
                i += 1;
                continue;
            }
        };
        while cursor < chars.len() && chars[cursor].is_whitespace() {
            cursor += 1;
        }
        if cursor >= chars.len() || chars[cursor] != ']' {
            i += 1;
            continue;
        }
        marks.push((i, cursor + 1, number));
        i = cursor + 1;
    }
    marks
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn format_unwraps_mcp_envelope_and_pretty_prints_json() {
        let raw = r#"{'type': 'text', 'text': '{"b": 2, "a": 1}'}"#;
        let out = ToolContent::format(Some(raw));
        assert!(!out.contains("'type'"));
        assert!(out.contains("\"a\": 1"), "unexpected output: {out}");
        let a_index = out.find("\"a\"").expect("a key");
        let b_index = out.find("\"b\"").expect("b key");
        assert!(a_index < b_index);

        let escaped_quote = r#"{'type': 'text', 'text': 'it\'s ok'}"#;
        assert_eq!(ToolContent::format(Some(escaped_quote)), "it's ok");
    }

    #[test]
    fn format_unescapes_literal_escapes_before_json() {
        let raw = r#"{\n  "id": 1\n}"#;
        let out = ToolContent::format(Some(raw));
        assert!(out.contains("\"id\": 1"), "unexpected output: {out}");
        assert!(out.contains('\n'));
    }

    #[test]
    fn format_html_fallback_and_plain_text() {
        assert_eq!(
            ToolContent::format(Some("第一行<br>第二行&nbsp;&amp;&lt;b&gt;")),
            "第一行\n第二行 &<b>"
        );
        assert_eq!(ToolContent::format(Some("示例普通文本")), "示例普通文本");
        assert_eq!(ToolContent::format(Some("a\n\n\n\nb")), "a\n\nb");
        assert_eq!(ToolContent::format(None), "");
        assert_eq!(ToolContent::format(Some("  ")), "");
    }

    #[test]
    fn split_page_spans_merges_and_separates_pages() {
        let no_mark = ToolContent::split_page_spans("纯文本正文");
        assert_eq!(no_mark.len(), 1);
        assert!(no_mark[0].0.is_none());
        assert_eq!(no_mark[0].1, "纯文本正文");

        let merged = ToolContent::split_page_spans("[page: 1]甲\n[page: 1]乙");
        assert_eq!(merged.len(), 1);
        assert_eq!(merged[0].0, Some(1));
        assert_eq!(merged[0].1, "甲\n乙");

        let two_pages = ToolContent::split_page_spans("[PAGE:  2 ]乙\n[page: 3]丙");
        assert_eq!(two_pages.len(), 2);
        assert_eq!(two_pages[0].0, Some(2));
        assert_eq!(two_pages[1].0, Some(3));
        assert!(!two_pages[0].1.contains("[page"));
    }
}
