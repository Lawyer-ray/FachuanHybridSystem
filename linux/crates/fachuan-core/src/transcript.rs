//! User message reference blocks / anchors <-> `CopilotMessage` mapping.
//!
//! Mirrors Swift `Transcript` (and the Web `domain/transcript.ts` wire format).

use std::collections::HashMap;

use serde_json::Value;

use crate::models::{
    AgentHistoryMessage, BizHint, Citation, CopilotMessage, MessageRole, SelectionQuote,
    SentRefMeta, ToolState,
};

pub enum Transcript {}

impl Transcript {
    // MARK: - Parsing

    /// Split `[已引用文件：…]` / `[已引用目录：…]` lines out of a user message.
    pub fn split_ref_blocks(content: &str) -> (Vec<SentRefMeta>, String) {
        let mut refs = Vec::new();
        let mut kept: Vec<&str> = Vec::new();
        for line in content.split('\n') {
            let trimmed = line.trim();
            if let Some(meta) = parse_sent_ref(trimmed) {
                refs.push(meta);
            } else {
                kept.push(line);
            }
        }
        if refs.is_empty() {
            return (Vec::new(), content.to_string());
        }
        (refs, trim_newlines(&kept.join("\n")))
    }

    /// Split the first `[已引用选段："…" (…)]` line out of a user message.
    pub fn split_quote_block(content: &str) -> (Option<SelectionQuote>, String) {
        let mut quote = None;
        let mut kept: Vec<&str> = Vec::new();
        for line in content.split('\n') {
            if quote.is_none() {
                let trimmed = line.trim();
                if let Some(parsed) = parse_sent_quote(trimmed) {
                    quote = Some(parsed);
                    continue;
                }
            }
            kept.push(line);
        }
        match quote {
            Some(quote) => (Some(quote), trim_newlines(&kept.join("\n"))),
            None => (None, content.to_string()),
        }
    }

    /// Split a leading `[当前页面：…]` anchor line.
    pub fn split_page_hint_line(content: &str) -> (Option<String>, String) {
        let lines: Vec<&str> = content.split('\n').collect();
        let first = lines.first().map(|line| line.trim()).unwrap_or("");
        let Some(hint) = parse_page_hint(first) else {
            return (None, content.to_string());
        };
        let rest = lines[1..].join("\n");
        (Some(hint), trim_leading_newlines(&rest))
    }

    /// Split a leading `[当前业务：本案“…” case_id=N]` anchor line.
    pub fn split_biz_hint_line(content: &str) -> (Option<BizHint>, String) {
        let lines: Vec<&str> = content.split('\n').collect();
        let first = lines.first().map(|line| line.trim()).unwrap_or("");
        let Some(hint) = parse_biz_hint(first) else {
            return (None, content.to_string());
        };
        let rest = lines[1..].join("\n");
        (Some(hint), trim_leading_newlines(&rest))
    }

    // MARK: - Outbound / bubbles

    /// Append `[已上传附件：name (attachment_id=…)]` using the wire format.
    pub fn append_attachment_block(message: &str, filename: &str, attachment_id: &str) -> String {
        let name = sanitize_attachment_name(filename);
        let block = format!("[已上传附件：{name} (attachment_id={attachment_id})]");
        if message.trim().is_empty() {
            return block;
        }
        let separator = if ends_with_attachment_block(message) {
            "\n"
        } else {
            "\n\n"
        };
        format!("{message}{separator}{block}")
    }

    /// Build a user bubble, stripping reference / quote / hint / attachment blocks
    /// from the visible content while retaining them as structured metadata.
    pub fn user_bubble(id: &str, content: &str) -> CopilotMessage {
        let (quote, body) = Self::split_quote_block(content);
        let (page_hint, body) = Self::split_page_hint_line(&body);
        let (biz_hint, body) = Self::split_biz_hint_line(&body);
        let (refs, body) = Self::split_ref_blocks(&body);
        let mut message = CopilotMessage {
            id: id.to_string(),
            role: MessageRole::User,
            content: body,
            refs,
            quote,
            page_hint,
            biz_hint,
            ..Default::default()
        };
        if message.content.contains("[已上传附件：") {
            let mut kept: Vec<&str> = Vec::new();
            for line in message.content.split('\n') {
                if let Some(name) = parse_attachment_line(line) {
                    message.attachment_names.push(name);
                } else {
                    kept.push(line);
                }
            }
            message.content = trim_newlines(&kept.join("\n"));
        }
        message
    }

    /// Map history rows to transcript bubbles. User rows go through `user_bubble`;
    /// assistant metadata supplies model / citations / rating / finish reason.
    pub fn history_to_messages(rows: &[AgentHistoryMessage]) -> Vec<CopilotMessage> {
        rows.iter()
            .map(|row| {
                let role = map_role(&row.role);
                let user = if role == MessageRole::User {
                    Some(Self::user_bubble(&format!("db-{}", row.message_id), &row.content))
                } else {
                    None
                };
                let tool_truncated = role == MessageRole::Tool && row.content.chars().count() > 2000;
                let content = if role == MessageRole::Tool {
                    row.content.chars().take(2000).collect::<String>()
                } else if let Some(user) = &user {
                    user.content.clone()
                } else {
                    row.content.clone()
                };

                let metadata = row.metadata.as_ref();
                let fallback_tool_name = meta_non_empty(metadata, "tool_name")
                    .or_else(|| meta_non_empty(metadata, "name"))
                    .unwrap_or_default();
                let tool_name = if row.tool_name.is_empty() {
                    fallback_tool_name
                } else {
                    row.tool_name.clone()
                };

                let citations = if role == MessageRole::Assistant {
                    decode_citations(meta_get(metadata, "citations"))
                } else {
                    Vec::new()
                };
                let model = if role == MessageRole::Assistant {
                    meta_non_empty(metadata, "model")
                } else {
                    None
                };
                let truncated = tool_truncated || meta_get(metadata, "truncated") == Some(&Value::Bool(true));
                let meta_rating = meta_non_empty(metadata, "rating");
                let rating = row
                    .rating
                    .as_deref()
                    .and_then(valid_rating)
                    .or_else(|| meta_rating.as_deref().and_then(valid_rating));
                let finish_reason = meta_non_empty(metadata, "finish_reason");
                let agent_kind = if role == MessageRole::User {
                    None
                } else {
                    row.agent_kind
                        .clone()
                        .filter(|value| !value.is_empty())
                };
                let tool_state = if role == MessageRole::Tool {
                    Some(if meta_get(metadata, "is_error") == Some(&Value::Bool(true)) {
                        ToolState::Error
                    } else {
                        ToolState::Ok
                    })
                } else {
                    None
                };
                let tool_args = meta_get(metadata, "tool_args")
                    .filter(|value| !value.is_null())
                    .cloned();

                CopilotMessage {
                    id: format!("db-{}", row.message_id),
                    server_id: Some(row.message_id),
                    role,
                    content,
                    streaming: false,
                    failed: false,
                    truncated,
                    thinking: String::new(),
                    thinking_done: false,
                    agent_kind,
                    model,
                    tool_name: non_empty(tool_name),
                    tool_call_id: tool_call_id_from(metadata),
                    tool_state,
                    tool_args,
                    citations,
                    finish_reason,
                    context_used_tokens: None,
                    context_total_tokens: None,
                    rating,
                    refs: user.as_ref().map(|m| m.refs.clone()).unwrap_or_default(),
                    quote: user.as_ref().and_then(|m| m.quote.clone()),
                    page_hint: user.as_ref().and_then(|m| m.page_hint.clone()),
                    biz_hint: user.as_ref().and_then(|m| m.biz_hint.clone()),
                    attachment_names: user
                        .as_ref()
                        .map(|m| m.attachment_names.clone())
                        .unwrap_or_default(),
                    tool_started_at: None,
                    tool_ended_at: None,
                    local_turn: None,
                    is_local_copy: false,
                }
            })
            .collect()
    }

    // MARK: - Citations

    /// Keep only valid citations (`cite_no > 0` and non-empty name); unknown
    /// kinds become `file`; duplicate `cite_no` keeps the last value at the
    /// first position.
    pub fn narrow_citations(raw: &[Citation]) -> Vec<Citation> {
        let mut parsed = Vec::new();
        for item in raw {
            if item.cite_no <= 0 || item.name.is_empty() {
                continue;
            }
            let keywords = item
                .keywords
                .as_ref()
                .map(|values| {
                    values
                        .iter()
                        .filter(|value| !value.is_empty())
                        .cloned()
                        .collect::<Vec<_>>()
                })
                .filter(|values| !values.is_empty());
            parsed.push(Citation {
                cite_no: item.cite_no,
                kind: if CITATION_KINDS.contains(&item.kind.as_str()) {
                    item.kind.clone()
                } else {
                    "file".to_string()
                },
                ref_id: item.ref_id.filter(|id| *id > 0),
                name: item.name.clone(),
                page: item.page.filter(|page| *page > 0),
                clause: item.clause.clone().filter(|value| !value.is_empty()),
                chunk_id: item.chunk_id.filter(|id| *id > 0),
                text: item.text.clone().filter(|value| !value.is_empty()),
                keywords,
            });
        }
        Self::merge_citations(&[], &parsed)
    }

    /// Merge incoming citations: same `cite_no` replaces in place, new numbers
    /// append in arrival order.
    pub fn merge_citations(existing: &[Citation], incoming: &[Citation]) -> Vec<Citation> {
        let mut merged = existing.to_vec();
        let mut index_by_no: HashMap<i32, usize> = HashMap::new();
        for (index, citation) in merged.iter().enumerate() {
            index_by_no.insert(citation.cite_no, index);
        }
        for citation in incoming {
            if let Some(index) = index_by_no.get(&citation.cite_no) {
                merged[*index] = citation.clone();
            } else {
                index_by_no.insert(citation.cite_no, merged.len());
                merged.push(citation.clone());
            }
        }
        merged
    }
}

const CITATION_KINDS: &[&str] = &["case", "contract", "statute", "judgment", "file"];

fn parse_sent_ref(line: &str) -> Option<SentRefMeta> {
    let (rest, is_folder) = if let Some(rest) = line.strip_prefix("[已引用文件：") {
        (rest, false)
    } else if let Some(rest) = line.strip_prefix("[已引用目录：") {
        (rest, true)
    } else {
        return None;
    };
    let mut search = 0;
    while let Some(offset) = rest[search..].find(" (") {
        let pos = search + offset;
        let name = &rest[..pos];
        if !name.is_empty() {
            let tail = &rest[pos + 2..];
            if let Some(meta) = parse_ref_tail(tail, name, is_folder) {
                return Some(meta);
            }
        }
        search = pos + 1;
    }
    None
}

fn parse_ref_tail(tail: &str, name: &str, is_folder: bool) -> Option<SentRefMeta> {
    let tail = tail.strip_suffix(")]")?;
    let tail = if let Some(rest) = tail.strip_prefix("attachment_id=") {
        let comma = rest.find(", ")?;
        let attachment_id = &rest[..comma];
        if !is_attachment_id(attachment_id) {
            return None;
        }
        &rest[comma + 2..]
    } else {
        tail
    };
    let (kind, after_key) = if let Some(rest) = tail.strip_prefix("contract_id=") {
        ("contract", rest)
    } else if let Some(rest) = tail.strip_prefix("case_id=") {
        ("case", rest)
    } else {
        return None;
    };
    let digits_end = after_key
        .find(|c: char| !c.is_ascii_digit())
        .unwrap_or(after_key.len());
    if digits_end == 0 {
        return None;
    }
    let owner_id: i64 = after_key[..digits_end].parse().ok()?;
    let rest = &after_key[digits_end..];
    let subpath = rest.strip_prefix(", subpath=\"")?.strip_suffix('"')?;
    if subpath.is_empty() {
        return None;
    }
    Some(SentRefMeta {
        kind: kind.to_string(),
        owner_id,
        subpath: subpath.to_string(),
        name: name.to_string(),
        is_folder,
    })
}

fn parse_sent_quote(line: &str) -> Option<SelectionQuote> {
    let rest = line.strip_prefix("[已引用选段：\"")?;
    let rest = rest.strip_suffix(")]")?;
    let mut search = 0;
    while let Some(offset) = rest[search..].find("\" (") {
        let pos = search + offset;
        let text = &rest[..pos];
        if !text.is_empty() {
            let tail = &rest[pos + 3..];
            if let Some(quote) = parse_quote_tail(tail, text) {
                return Some(quote);
            }
        }
        search = pos + 1;
    }
    None
}

fn parse_quote_tail(tail: &str, text: &str) -> Option<SelectionQuote> {
    let (kind, after_key) = if let Some(rest) = tail.strip_prefix("contract_id=") {
        ("contract", rest)
    } else if let Some(rest) = tail.strip_prefix("case_id=") {
        ("case", rest)
    } else {
        return None;
    };
    let digits_end = after_key
        .find(|c: char| !c.is_ascii_digit())
        .unwrap_or(after_key.len());
    if digits_end == 0 {
        return None;
    }
    let owner_id: i64 = after_key[..digits_end].parse().ok()?;
    let rest = &after_key[digits_end..];
    let subpath = rest
        .strip_prefix(", subpath=\"")?
        .strip_suffix('"')?;
    if subpath.is_empty() {
        return None;
    }
    let last_segment = subpath.rsplit('/').next().unwrap_or(subpath);
    let name = if last_segment.is_empty() {
        subpath.to_string()
    } else {
        last_segment.to_string()
    };
    Some(SelectionQuote {
        kind: kind.to_string(),
        owner_id,
        subpath: subpath.to_string(),
        name,
        text: text.to_string(),
    })
}

fn parse_page_hint(line: &str) -> Option<String> {
    let inner = line.strip_prefix("[当前页面：")?.strip_suffix(']')?;
    if inner.is_empty() {
        None
    } else {
        Some(inner.to_string())
    }
}

fn parse_biz_hint(line: &str) -> Option<BizHint> {
    let inner = line.strip_prefix("[当前业务：")?.strip_suffix(']')?;
    let rest = if let Some(rest) = inner.strip_prefix("本委托“") {
        rest
    } else if let Some(rest) = inner.strip_prefix("本案“") {
        rest
    } else {
        return None;
    };
    let mut search = 0;
    while let Some(offset) = rest[search..].find("” ") {
        let pos = search + offset;
        let title = &rest[..pos];
        if !title.is_empty() {
            let tail = &rest[pos + "” ".len()..];
            let parsed = if let Some(after) = tail.strip_prefix("contract_id=") {
                Some(("contract", after))
            } else if let Some(after) = tail.strip_prefix("case_id=") {
                Some(("case", after))
            } else {
                None
            };
            if let Some((kind, digits)) = parsed {
                if !digits.is_empty() && digits.chars().all(|c| c.is_ascii_digit()) {
                    if let Ok(ref_id) = digits.parse::<i64>() {
                        return Some(BizHint {
                            kind: kind.to_string(),
                            title: title.to_string(),
                            ref_id,
                        });
                    }
                }
            }
        }
        search = pos + '”'.len_utf8();
    }
    None
}

fn parse_attachment_line(line: &str) -> Option<String> {
    let rest = line.strip_prefix("[已上传附件：")?;
    let rest = rest.strip_suffix(")]")?;
    let mut search = 0;
    while let Some(offset) = rest[search..].find(" (attachment_id=") {
        let pos = search + offset;
        let name = &rest[..pos];
        let attachment_id = &rest[pos + " (attachment_id=".len()..];
        if !name.is_empty() && is_attachment_id(attachment_id) {
            return Some(name.to_string());
        }
        search = pos + 1;
    }
    None
}

fn is_attachment_id(value: &str) -> bool {
    !value.is_empty()
        && value
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

fn sanitize_attachment_name(raw: &str) -> String {
    let mut step_one = String::new();
    let mut in_break_run = false;
    for ch in raw.chars() {
        if matches!(ch, '\r' | '\n' | '[' | ']') {
            if !in_break_run {
                step_one.push(' ');
                in_break_run = true;
            }
        } else {
            step_one.push(ch);
            in_break_run = false;
        }
    }
    let mut collapsed = String::new();
    let mut in_space = false;
    for ch in step_one.chars() {
        if ch.is_whitespace() {
            if !in_space {
                collapsed.push(' ');
                in_space = true;
            }
        } else {
            collapsed.push(ch);
            in_space = false;
        }
    }
    let trimmed = collapsed.trim();
    if trimmed.is_empty() {
        "attachment".to_string()
    } else {
        trimmed.to_string()
    }
}

fn ends_with_attachment_block(message: &str) -> bool {
    let Some(last_line) = message.split('\n').last() else {
        return false;
    };
    let trimmed = last_line.trim();
    trimmed.starts_with("[已上传附件：") && trimmed.ends_with(']')
}

fn trim_newlines(value: &str) -> String {
    let mut start = 0;
    let bytes = value.as_bytes();
    while start < bytes.len() && bytes[start] == b'\n' {
        start += 1;
    }
    let mut end = bytes.len();
    while end > start && bytes[end - 1] == b'\n' {
        end -= 1;
    }
    value[start..end].to_string()
}

fn trim_leading_newlines(value: &str) -> String {
    let bytes = value.as_bytes();
    let mut start = 0;
    while start < bytes.len() && bytes[start] == b'\n' {
        start += 1;
    }
    value[start..].to_string()
}

fn map_role(raw: &str) -> MessageRole {
    match raw {
        "user" => MessageRole::User,
        "tool" => MessageRole::Tool,
        _ => MessageRole::Assistant,
    }
}

fn non_empty(value: String) -> Option<String> {
    if value.is_empty() {
        None
    } else {
        Some(value)
    }
}

fn valid_rating(raw: &str) -> Option<String> {
    if raw == "up" || raw == "down" {
        Some(raw.to_string())
    } else {
        None
    }
}

fn meta_get<'a>(metadata: Option<&'a Value>, key: &str) -> Option<&'a Value> {
    metadata
        .and_then(|value| value.as_object())
        .and_then(|object| object.get(key))
}

fn meta_non_empty(metadata: Option<&Value>, key: &str) -> Option<String> {
    meta_get(metadata, key)
        .and_then(|value| value.as_str())
        .filter(|value| !value.is_empty())
        .map(|value| value.to_string())
}

fn tool_call_id_from(metadata: Option<&Value>) -> Option<String> {
    match meta_get(metadata, "tool_call_id") {
        Some(Value::String(id)) if !id.is_empty() => Some(id.clone()),
        Some(Value::Number(number)) => number.as_i64().map(|id| id.to_string()),
        _ => None,
    }
}

fn decode_citations(value: Option<&Value>) -> Vec<Citation> {
    let Some(Value::Array(items)) = value else {
        return Vec::new();
    };
    let parsed: Vec<Citation> = items
        .iter()
        .filter_map(|item| serde_json::from_value::<Citation>(item.clone()).ok())
        .collect();
    Transcript::narrow_citations(&parsed)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn history_row(message_id: i64, role: &str, content: &str) -> AgentHistoryMessage {
        AgentHistoryMessage {
            message_id,
            role: role.to_string(),
            content: content.to_string(),
            tool_name: String::new(),
            agent_kind: None,
            rating: None,
            created_at: String::new(),
            metadata: None,
        }
    }

    #[test]
    fn split_ref_blocks_parses_file_and_folder_lines() {
        let content = "[已引用文件：虚构材料.txt (attachment_id=att-1, contract_id=7, subpath=\"dir/a.txt\")]\n[已引用目录：虚构目录 (case_id=12, subpath=\"卷宗/子目录\")]\n请总结这些材料";
        let (refs, body) = Transcript::split_ref_blocks(content);
        assert_eq!(refs.len(), 2);
        assert_eq!(refs[0].kind, "contract");
        assert_eq!(refs[0].owner_id, 7);
        assert_eq!(refs[0].subpath, "dir/a.txt");
        assert_eq!(refs[0].name, "虚构材料.txt");
        assert!(!refs[0].is_folder);
        assert_eq!(refs[1].kind, "case");
        assert_eq!(refs[1].owner_id, 12);
        assert_eq!(refs[1].name, "虚构目录");
        assert!(refs[1].is_folder);
        assert_eq!(body, "请总结这些材料");
    }

    #[test]
    fn split_ref_blocks_without_refs_returns_original_content() {
        let content = "  普通正文\n第二行  ";
        let (refs, body) = Transcript::split_ref_blocks(content);
        assert!(refs.is_empty());
        assert_eq!(body, content);
    }

    #[test]
    fn split_ref_blocks_ignores_malformed_lines() {
        let content = "[已引用文件：无编号 (contract_id=, subpath=\"a\")]\n正文";
        let (refs, body) = Transcript::split_ref_blocks(content);
        assert!(refs.is_empty());
        assert_eq!(body, content);
    }

    #[test]
    fn split_quote_block_parses_first_quote_and_name_from_path() {
        let content = "[已引用选段：\"含“引号”的虚构文本\" (case_id=101, subpath=\"卷宗/合同.md\")]\n[已引用选段：\"第二段\" (case_id=101, subpath=\"b.md\")]\n正文";
        let (quote, body) = Transcript::split_quote_block(content);
        let quote = quote.expect("quote");
        assert_eq!(quote.kind, "case");
        assert_eq!(quote.owner_id, 101);
        assert_eq!(quote.subpath, "卷宗/合同.md");
        assert_eq!(quote.name, "合同.md");
        assert_eq!(quote.text, "含“引号”的虚构文本");
        // Only the first quote block is consumed; later ones remain in the body.
        assert!(body.contains("第二段"));
        assert!(body.ends_with("正文"));
    }

    #[test]
    fn split_page_hint_and_biz_hint_parse_leading_anchor() {
        let content = "[当前页面：合同详情]\n\n正文内容";
        let (hint, body) = Transcript::split_page_hint_line(content);
        assert_eq!(hint.as_deref(), Some("合同详情"));
        assert_eq!(body, "正文内容");

        let content = "[当前业务：本案“虚构项目甲” case_id=101]\n正文内容";
        let (hint, body) = Transcript::split_biz_hint_line(content);
        let hint = hint.expect("biz hint");
        assert_eq!(hint.kind, "case");
        assert_eq!(hint.title, "虚构项目甲");
        assert_eq!(hint.ref_id, 101);
        assert_eq!(body, "正文内容");

        let content = "[当前业务：本委托“虚构合同乙” contract_id=9]\n正文";
        let (hint, body) = Transcript::split_biz_hint_line(content);
        let hint = hint.expect("biz hint");
        assert_eq!(hint.kind, "contract");
        assert_eq!(hint.ref_id, 9);
        assert_eq!(body, "正文");
    }

    #[test]
    fn user_bubble_strips_all_blocks_into_metadata() {
        let content = "[已引用选段：\"摘要\" (case_id=101, subpath=\"dir/a.pdf\")]\n[当前页面：案件详情]\n[当前业务：本案“虚构项目甲” case_id=101]\n请帮我总结\n[已引用文件：虚构材料.txt (attachment_id=att-1, contract_id=7, subpath=\"dir/a.txt\")]\n[已上传附件：虚构附件.docx (attachment_id=att-2)]";
        let message = Transcript::user_bubble("local-1", content);
        assert_eq!(message.role, MessageRole::User);
        assert_eq!(message.content, "请帮我总结");
        assert_eq!(message.quote.as_ref().unwrap().text, "摘要");
        assert_eq!(message.page_hint.as_deref(), Some("案件详情"));
        assert_eq!(message.biz_hint.as_ref().unwrap().ref_id, 101);
        assert_eq!(message.refs.len(), 1);
        assert_eq!(message.refs[0].name, "虚构材料.txt");
        assert_eq!(message.attachment_names, vec!["虚构附件.docx".to_string()]);
    }

    #[test]
    fn append_attachment_block_formats_and_sanitizes() {
        assert_eq!(
            Transcript::append_attachment_block("   ", "虚构.txt", "att-1"),
            "[已上传附件：虚构.txt (attachment_id=att-1)]"
        );
        assert_eq!(
            Transcript::append_attachment_block("正文", "虚构.txt", "att-1"),
            "正文\n\n[已上传附件：虚构.txt (attachment_id=att-1)]"
        );
        let appended = Transcript::append_attachment_block(
            "正文\n\n[已上传附件：旧.txt (attachment_id=att-0)]",
            "新.txt",
            "att-1",
        );
        assert_eq!(
            appended,
            "正文\n\n[已上传附件：旧.txt (attachment_id=att-0)]\n[已上传附件：新.txt (attachment_id=att-1)]"
        );
        assert_eq!(
            Transcript::append_attachment_block("[已上传附件：a (attachment_id=x)]", "  [..]\r\n  ", "att-2"),
            "[已上传附件：a (attachment_id=x)]\n[已上传附件：.. (attachment_id=att-2)]"
        );
        assert_eq!(
            Transcript::append_attachment_block("正文", "[[]]\r\n", "att-3"),
            "正文\n\n[已上传附件：attachment (attachment_id=att-3)]"
        );
    }

    #[test]
    fn attachment_block_round_trips_through_user_bubble() {
        let outbound = Transcript::append_attachment_block("请查看附件", "虚构附件 2026.docx", "att-9");
        assert_eq!(
            outbound,
            "请查看附件\n\n[已上传附件：虚构附件 2026.docx (attachment_id=att-9)]"
        );
        let bubble = Transcript::user_bubble("u-1", &outbound);
        assert_eq!(bubble.content, "请查看附件");
        assert_eq!(bubble.attachment_names, vec!["虚构附件 2026.docx".to_string()]);
    }

    #[test]
    fn outbound_blocks_split_round_trip() {
        let quote_line = "[已引用选段：\"虚构摘要文本\" (case_id=101, subpath=\"dir/a.pdf\")]";
        let page_line = "[当前页面：案件详情]";
        let biz_line = "[当前业务：本案“虚构项目甲” case_id=101]";
        let ref_line = "[已引用文件：虚构材料.txt (attachment_id=att-1, contract_id=7, subpath=\"dir/a.txt\")]";
        let body = "请基于以上材料回答";
        let content = format!("{quote_line}\n{page_line}\n{biz_line}\n{body}\n{ref_line}");

        let bubble = Transcript::user_bubble("u-2", &content);
        let rebuilt = format!(
            "{}\n{}\n{}\n{}\n{}",
            format!(
                "[已引用选段：\"{}\" ({}_id={}, subpath=\"{}\")]",
                bubble.quote.as_ref().unwrap().text,
                bubble.quote.as_ref().unwrap().kind,
                bubble.quote.as_ref().unwrap().owner_id,
                bubble.quote.as_ref().unwrap().subpath
            ),
            format!("[当前页面：{}]", bubble.page_hint.as_ref().unwrap()),
            format!(
                "[当前业务：本案“{}” {}_id={}]",
                bubble.biz_hint.as_ref().unwrap().title,
                bubble.biz_hint.as_ref().unwrap().kind,
                bubble.biz_hint.as_ref().unwrap().ref_id
            ),
            bubble.content,
            format!(
                "[已引用文件：{} (contract_id={}, subpath=\"{}\")]",
                bubble.refs[0].name, bubble.refs[0].owner_id, bubble.refs[0].subpath
            )
        );
        let reparsed = Transcript::user_bubble("u-3", &rebuilt);
        assert_eq!(reparsed.content, body);
        assert_eq!(reparsed.quote, bubble.quote);
        assert_eq!(reparsed.page_hint, bubble.page_hint);
        assert_eq!(reparsed.biz_hint, bubble.biz_hint);
        assert_eq!(reparsed.refs, bubble.refs);
    }

    #[test]
    fn narrow_citations_filters_and_normalizes() {
        let raw = vec![
            Citation {
                cite_no: 0,
                kind: "file".into(),
                ref_id: Some(1),
                name: "忽略".into(),
                page: None,
                clause: None,
                chunk_id: None,
                text: None,
                keywords: None,
            },
            Citation {
                cite_no: 2,
                kind: "weird".into(),
                ref_id: Some(0),
                name: "虚构引用".into(),
                page: Some(0),
                clause: Some(String::new()),
                chunk_id: Some(5),
                text: Some("内容".into()),
                keywords: Some(vec!["".into(), "关键词".into()]),
            },
            Citation {
                cite_no: 2,
                kind: "statute".into(),
                ref_id: Some(8),
                name: "后到为准".into(),
                page: Some(4),
                clause: Some("第一条".into()),
                chunk_id: None,
                text: None,
                keywords: Some(vec![]),
            },
            Citation {
                cite_no: 3,
                kind: "file".into(),
                ref_id: None,
                name: String::new(),
                page: None,
                clause: None,
                chunk_id: None,
                text: None,
                keywords: None,
            },
        ];
        let narrowed = Transcript::narrow_citations(&raw);
        assert_eq!(narrowed.len(), 1);
        assert_eq!(narrowed[0].cite_no, 2);
        assert_eq!(narrowed[0].kind, "statute");
        assert_eq!(narrowed[0].name, "后到为准");
        assert_eq!(narrowed[0].ref_id, Some(8));
        assert_eq!(narrowed[0].page, Some(4));
        assert_eq!(narrowed[0].clause.as_deref(), Some("第一条"));
        assert_eq!(narrowed[0].keywords, None);
    }

    #[test]
    fn narrow_citations_normalizes_unknown_kind_and_keywords() {
        let raw = vec![Citation {
            cite_no: 1,
            kind: "unknown".into(),
            ref_id: Some(0),
            name: "虚构".into(),
            page: Some(0),
            clause: Some(String::new()),
            chunk_id: Some(0),
            text: Some(String::new()),
            keywords: Some(vec!["".into(), "有效".into()]),
        }];
        let narrowed = Transcript::narrow_citations(&raw);
        assert_eq!(narrowed.len(), 1);
        assert_eq!(narrowed[0].kind, "file");
        assert_eq!(narrowed[0].ref_id, None);
        assert_eq!(narrowed[0].page, None);
        assert_eq!(narrowed[0].clause, None);
        assert_eq!(narrowed[0].chunk_id, None);
        assert_eq!(narrowed[0].text, None);
        assert_eq!(narrowed[0].keywords, Some(vec!["有效".to_string()]));
    }

    #[test]
    fn merge_citations_replaces_in_place_and_appends_new() {
        let existing = vec![
            Citation {
                cite_no: 1,
                kind: "file".into(),
                name: "旧".into(),
                ..Default::default()
            },
            Citation {
                cite_no: 2,
                kind: "file".into(),
                name: "保留".into(),
                ..Default::default()
            },
        ];
        let incoming = vec![
            Citation {
                cite_no: 3,
                kind: "case".into(),
                name: "新".into(),
                ..Default::default()
            },
            Citation {
                cite_no: 1,
                kind: "statute".into(),
                name: "替换".into(),
                ..Default::default()
            },
        ];
        let merged = Transcript::merge_citations(&existing, &incoming);
        assert_eq!(merged.iter().map(|c| c.cite_no).collect::<Vec<_>>(), vec![1, 2, 3]);
        assert_eq!(merged[0].name, "替换");
        assert_eq!(merged[1].name, "保留");
        assert_eq!(merged[2].name, "新");
    }

    #[test]
    fn history_to_messages_maps_user_assistant_and_tool_rows() {
        let mut user_row = history_row(10, "user", "");
        user_row.content = "[当前业务：本案“虚构项目甲” case_id=101]\n请总结\n[已引用文件：虚构材料.txt (attachment_id=att-1, contract_id=7, subpath=\"dir/a.txt\")]\n[已上传附件：虚构附件.docx (attachment_id=att-2)]".into();

        let mut assistant_row = history_row(11, "assistant", "回答正文");
        assistant_row.agent_kind = Some("pi".into());
        assistant_row.rating = Some("up".into());
        assistant_row.metadata = Some(json!({
            "model": "demo-model",
            "truncated": true,
            "finish_reason": "ok",
            "citations": [
                {"cite_no": 1, "kind": "file", "name": "虚构材料.txt", "page": 2},
                {"cite_no": 0, "kind": "file", "name": "忽略"}
            ]
        }));

        let mut tool_row = history_row(12, "tool", "工具输出");
        tool_row.tool_name = String::new();
        tool_row.metadata = Some(json!({
            "name": "虚构工具",
            "tool_call_id": 77,
            "is_error": true,
            "tool_args": {"path": "dir/a.txt"}
        }));

        let messages = Transcript::history_to_messages(&[user_row, assistant_row, tool_row]);
        assert_eq!(messages.len(), 3);

        assert_eq!(messages[0].id, "db-10");
        assert_eq!(messages[0].server_id, Some(10));
        assert_eq!(messages[0].role, MessageRole::User);
        assert_eq!(messages[0].content, "请总结");
        assert_eq!(messages[0].biz_hint.as_ref().unwrap().title, "虚构项目甲");
        assert_eq!(messages[0].refs.len(), 1);
        assert_eq!(messages[0].attachment_names, vec!["虚构附件.docx".to_string()]);

        assert_eq!(messages[1].role, MessageRole::Assistant);
        assert_eq!(messages[1].content, "回答正文");
        assert_eq!(messages[1].model.as_deref(), Some("demo-model"));
        assert_eq!(messages[1].agent_kind.as_deref(), Some("pi"));
        assert!(messages[1].truncated);
        assert_eq!(messages[1].rating.as_deref(), Some("up"));
        assert_eq!(messages[1].finish_reason.as_deref(), Some("ok"));
        assert_eq!(messages[1].citations.len(), 1);
        assert_eq!(messages[1].citations[0].cite_no, 1);

        assert_eq!(messages[2].role, MessageRole::Tool);
        assert_eq!(messages[2].content, "工具输出");
        assert_eq!(messages[2].tool_name.as_deref(), Some("虚构工具"));
        assert_eq!(messages[2].tool_call_id.as_deref(), Some("77"));
        assert_eq!(messages[2].tool_state, Some(ToolState::Error));
        assert_eq!(messages[2].tool_args, Some(json!({"path": "dir/a.txt"})));
    }

    #[test]
    fn history_to_messages_ignores_invalid_rating_and_truncates_tool_output() {
        let mut assistant = history_row(20, "assistant", "ok");
        assistant.rating = Some("sideways".into());
        assistant.metadata = Some(json!({"rating": "none"}));

        let long_tool_output: String = "字".repeat(2500);
        let tool = history_row(21, "tool", &long_tool_output);

        let messages = Transcript::history_to_messages(&[assistant, tool]);
        assert_eq!(messages[0].rating, None);
        assert_eq!(messages[1].content.chars().count(), 2000);
        assert_eq!(messages[1].tool_state, Some(ToolState::Ok));
    }
}
