//! 出站消息文本的组装与校验（纯函数）。
//!
//! 1:1 移植自 Swift `OutgoingBuilder.swift`。`SendIntent` / `SendSnapshot` 等数据类型住在
//! `crate::draft`（对方文件），这里只做校验与拼装。
//!
//! 偏差说明：Swift 里 `base()` 直接调用 `Transcript.buildBizHintBlock` /
//! `buildSelectionQuoteBlock`；Linux 的 `transcript.rs` 目前只提供 split/append（不在本 lane
//! 的写入范围），所以这两个构造点在本文件内以私有函数实现，编码格式与
//! `Transcript::split_biz_hint_line` / `Transcript::split_quote_block` 严格互逆（有往返测试）。

use std::collections::HashMap;

use crate::draft::{ComposerDraft, DraftAttachment, SendMode, SendSnapshot};
use crate::mention::{Mention, MentionCandidate};
use crate::models::{AttachmentReceipt, ScopeKind, SelectionQuote, SessionScope};
use crate::transcript::Transcript;

/// 正文里出现这些协议块前缀就说明是粘贴/伪造的锚点，一律拒绝。
const PROTOCOL_MARKERS: [&str; 6] = [
    "[已引用文件：",
    "[已引用目录：",
    "[已引用选段：",
    "[已上传附件：",
    "[当前业务：",
    "[当前页面：",
];

/// 选段进 block 前的单行化与上限（对齐 Swift `Transcript.outgoingQuoteText`）。
const QUOTE_TEXT_UTF16_CAP: usize = 400;

pub struct OutgoingBuilder;

impl OutgoingBuilder {
    /// 发送前的完整校验；返回用户可见的错误文案（对应 Swift 的 `SendIssue`）。
    pub fn validate(draft: &ComposerDraft, mode: SendMode, scope: &SessionScope) -> Result<(), String> {
        let text = draft.text.trim();
        if text.is_empty() {
            return Err("请输入消息".to_string());
        }
        let scope_bound = if scope.kind == ScopeKind::Chat {
            scope.ref_id.is_none()
        } else {
            scope.ref_id.unwrap_or(0) > 0
        };
        if !draft.key.matches(scope) || !scope_bound {
            return Err("正在确认归属，草稿已保留".to_string());
        }
        if mode != SendMode::Message && draft.has_materials() {
            let operation = if mode == SendMode::Background {
                "后台"
            } else {
                "插话和追问"
            };
            return Err(format!(
                "{operation}暂不能携带这些内容，请改为普通发送。草稿已保留。"
            ));
        }
        // 文本永远不是材料授权。不要将粘贴的协议块当成经选择器确认的文件或业务锚。
        if PROTOCOL_MARKERS.iter().any(|marker| text.contains(marker)) {
            return Err("正文中含引用或归属标记，请移除标记并从当前会话重新选择材料。".to_string());
        }
        for file in &draft.attachments {
            let data = match &file.data {
                Some(data) if !data.is_empty() && data.len() as i64 == file.size => data,
                _ => {
                    return Err(format!("{} 需重新选择，请移除后重新添加。", file.filename));
                }
            };
            let extension = path_extension(&file.filename).to_lowercase();
            let allowed = DraftAttachment::allowed_extensions().contains(&extension.as_str());
            if data.len() > DraftAttachment::max_bytes() || file.filename.contains('/') || !allowed {
                return Err("附件格式或大小不支持，请重新选择（每件上限 20MB）。".to_string());
            }
        }
        for candidate in &draft.mentions {
            Self::validate_mention(candidate, scope)?;
        }
        if let Some(quote) = &draft.quote {
            check_owner(&quote.kind, quote.owner_id, scope)?;
            if !valid_path(&quote.subpath)
                || quote.subpath == "."
                || quote.text.trim().is_empty()
            {
                return Err("选段缺少有效来源，请重新选择。".to_string());
            }
        }
        Ok(())
    }

    /// 单个引用候选的归属 + 路径校验。
    pub fn validate_mention(candidate: &MentionCandidate, scope: &SessionScope) -> Result<(), String> {
        check_owner(&candidate.owner_kind, candidate.owner_id, scope)?;
        let root = candidate.kind == "case" || candidate.kind == "contract";
        let shape_ok = if root {
            candidate.kind == candidate.owner_kind
                && candidate.ref_id == Some(candidate.owner_id)
                && candidate.subpath.as_deref() == Some(".")
        } else {
            candidate.kind == "document" || candidate.kind == "folder"
        };
        let path_ok = match candidate.subpath.as_deref() {
            Some(path) => valid_path(path),
            None => false,
        };
        if !shape_ok || !path_ok || Mention::ref_block(candidate, None).is_empty() {
            return Err("引用缺少有效来源，请重新选择。".to_string());
        }
        Ok(())
    }

    /// 选段 → 业务提示与正文 → @ → 附件。未上传时可先组装本地气泡。
    pub fn base(snapshot: &SendSnapshot) -> String {
        let mut body = biz_hint_block(&snapshot.scope, &snapshot.scope.title, &snapshot.text());
        if let Some(quote) = &snapshot.draft.quote {
            body = format!("{}\n{body}", selection_quote_block(quote));
        }
        for candidate in &snapshot.draft.mentions {
            append(&Mention::ref_block(candidate, None), &mut body);
        }
        body
    }

    /// 在 `base()` 之上追加每个附件的回执块；缺回执直接报错（不发送半截消息）。
    pub fn message(
        snapshot: &SendSnapshot,
        receipts: &HashMap<String, AttachmentReceipt>,
    ) -> Result<String, String> {
        let mut body = Self::base(snapshot);
        for file in &snapshot.draft.attachments {
            let receipt = receipts
                .get(&file.id)
                .ok_or_else(|| format!("缺少 {} 的上传回执。", file.filename))?;
            let block = Self::attachment_block(receipt, &snapshot.scope)?;
            append(&block, &mut body);
        }
        Ok(body)
    }

    /// 附件回执 → 线格式块：引用型附件走 `[已引用文件：…]`，普通上传走 `[已上传附件：…]`。
    pub fn attachment_block(receipt: &AttachmentReceipt, scope: &SessionScope) -> Result<String, String> {
        let id_ok = !receipt.attachment_id.is_empty()
            && receipt
                .attachment_id
                .chars()
                .all(|ch| ch.is_alphanumeric() || ch == '-' || ch == '_');
        if !id_ok {
            return Err("未收到有效的附件回执，草稿已保留。".to_string());
        }
        if receipt.ref_owner_kind.is_some()
            || receipt.ref_subpath.is_some()
            || receipt.ref_contract_id.is_some()
        {
            let (Some(kind), Some(owner)) = (receipt.ref_owner_kind.clone(), receipt.ref_contract_id) else {
                return Err("无法确认附件归属，草稿已保留。".to_string());
            };
            let reference = MentionCandidate {
                kind: "document".to_string(),
                ref_id: None,
                label: receipt.filename.clone(),
                sublabel: None,
                subpath: receipt.ref_subpath.clone(),
                owner_kind: kind,
                owner_id: owner,
            };
            Self::validate_mention(&reference, scope)?;
            return Ok(Mention::ref_block(&reference, Some(&receipt.attachment_id)));
        }
        Ok(Transcript::append_attachment_block(
            "",
            &receipt.filename,
            &receipt.attachment_id,
        ))
    }
}

/// 归属检查：只能引用当前会话的业务范围，跨业务一律拒绝。
fn check_owner(kind: &str, id: i64, scope: &SessionScope) -> Result<(), String> {
    let same_owner = id > 0
        && kind == scope.origin()
        && Some(id) == scope.ref_id
        && scope.kind != ScopeKind::Chat;
    if same_owner {
        return Ok(());
    }
    let source = if kind == "case" { "案件" } else { "合同" };
    let target = if scope.kind == ScopeKind::Chat {
        "通用对话".to_string()
    } else {
        let unit = if scope.kind == ScopeKind::Case {
            "案件"
        } else {
            "合同"
        };
        format!("{unit} #{}", scope.ref_id.unwrap_or(0))
    };
    Err(format!(
        "材料来自{source} #{id}，目标为{target}。暂不支持跨业务引用，请回到来源会话或移除该项。"
    ))
}

/// 相对路径合法性：非空、非绝对、无 `..` 段、无控制字符、无 `\` / `"` / `[` / `]`。
fn valid_path(value: &str) -> bool {
    !value.trim().is_empty()
        && !value.starts_with('/')
        && !value.split('/').any(|segment| segment == "..")
        && !value.chars().any(|ch| ch.is_control())
        && !value
            .chars()
            .any(|ch| ch == '\\' || ch == '"' || ch == '[' || ch == ']')
}

/// `NSString.pathExtension` 的等价物：最后一段里 `.` 之后的扩展名（无扩展名为空）。
fn path_extension(filename: &str) -> &str {
    let base = filename.rsplit('/').next().unwrap_or(filename);
    match base.rfind('.') {
        Some(index) if index > 0 => &base[index + 1..],
        _ => "",
    }
}

/// 追加一个协议块：上一行已是块时只补一个换行，否则空一行。
fn append(block: &str, message: &mut String) {
    let last = message.split('\n').last().unwrap_or("");
    let separator = if last.starts_with('[') && last.ends_with(']') {
        "\n"
    } else {
        "\n\n"
    };
    message.push_str(separator);
    message.push_str(block);
}

/// 是否行分隔符（对齐 ICU `\R`）。
fn is_line_break(ch: char) -> bool {
    matches!(
        ch,
        '\n' | '\r' | '\u{000B}' | '\u{000C}' | '\u{0085}' | '\u{2028}' | '\u{2029}'
    )
}

/// 把「含换行的整段空白」折叠成一个空格（对齐正则 `\s*\R\s*` → " "）。
fn collapse_line_breaks(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut index = 0usize;
    while index < chars.len() {
        if chars[index].is_whitespace() {
            let start = index;
            let mut has_break = false;
            while index < chars.len() && chars[index].is_whitespace() {
                if is_line_break(chars[index]) {
                    has_break = true;
                }
                index += 1;
            }
            if has_break {
                out.push(' ');
            } else {
                out.extend(&chars[start..index]);
            }
            continue;
        }
        out.push(chars[index]);
        index += 1;
    }
    out
}

/// 选段进线格式前的整形：折行、去首尾空白、引号归一、400 UTF-16 上限。
fn outgoing_quote_text(quote: &SelectionQuote) -> String {
    let one_line = collapse_line_breaks(&quote.text)
        .trim()
        .replace('"', "”");
    if one_line.encode_utf16().count() <= QUOTE_TEXT_UTF16_CAP {
        return one_line;
    }
    let mut prefix = String::new();
    let mut units = 0usize;
    for ch in one_line.chars() {
        let width = ch.len_utf16();
        if units + width > QUOTE_TEXT_UTF16_CAP {
            break;
        }
        units += width;
        prefix.push(ch);
    }
    prefix.push_str("……");
    prefix
}

/// 选段块（发送侧；与 `Transcript::split_quote_block` 严格互逆）。
fn selection_quote_block(quote: &SelectionQuote) -> String {
    let id_key = if quote.kind == "case" {
        "case_id"
    } else {
        "contract_id"
    };
    format!(
        "[已引用选段：\"{}\" ({id_key}={}, subpath=\"{}\")]",
        outgoing_quote_text(quote),
        quote.owner_id,
        quote.subpath
    )
}

/// 标题进锚点前的整形：换行归一成空格，引号归一成「“”」。
fn normalize_biz_hint_title(raw: &str) -> String {
    let chars: Vec<char> = raw.chars().collect();
    let mut out = String::with_capacity(raw.len());
    let mut index = 0usize;
    while index < chars.len() {
        if chars[index].is_whitespace() {
            let start = index;
            let mut has_newline = false;
            while index < chars.len() && chars[index].is_whitespace() {
                if chars[index] == '\n' {
                    has_newline = true;
                }
                index += 1;
            }
            if has_newline {
                out.push(' ');
            } else {
                out.extend(&chars[start..index]);
            }
            continue;
        }
        out.push(chars[index]);
        index += 1;
    }
    out.trim().replace('「', "“").replace('」', "”")
}

/// 业务锚点块（发送侧；与 `Transcript::split_biz_hint_line` 严格互逆）。
fn biz_hint_block(scope: &SessionScope, title: &str, text: &str) -> String {
    if scope.kind == ScopeKind::Chat {
        return text.to_string();
    }
    let Some(ref_id) = scope.ref_id else {
        return text.to_string();
    };
    let unit = if scope.kind == ScopeKind::Case {
        "本案"
    } else {
        "本委托"
    };
    let id_key = if scope.kind == ScopeKind::Case {
        "case_id"
    } else {
        "contract_id"
    };
    let normalized = normalize_biz_hint_title(title);
    format!("[当前业务：{unit}“{normalized}” {id_key}={ref_id}]\n{text}")
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::draft::{DraftDestination, DraftKey, DraftOwner, SelectionEpoch, SendIntent};
    use crate::draft_storage::AccountNamespace;
    use crate::models::AgentSpec;

    fn scope(kind: ScopeKind, ref_id: Option<i64>, title: &str) -> SessionScope {
        SessionScope {
            kind,
            ref_id,
            title: title.to_string(),
        }
    }

    fn draft_for(scope: &SessionScope) -> ComposerDraft {
        let key = DraftKey::new(
            AccountNamespace::temporary(),
            DraftDestination::Local("local".to_string()),
            Some(scope),
        );
        let mut draft = ComposerDraft::with_revision(key, 1);
        draft.text = "请核对示例条款".to_string();
        draft
    }

    fn snapshot_for(scope: &SessionScope, draft: ComposerDraft) -> SendSnapshot {
        let intent = SendIntent {
            owner: DraftOwner {
                selection: SelectionEpoch {
                    key: draft.key.clone(),
                    login: "demo-login".to_string(),
                    generation: "gen-1".to_string(),
                },
                editor_id: "editor-1".to_string(),
            },
            revision: draft.revision,
            mode: SendMode::Message,
            target_run: None,
        };
        SendSnapshot::new(
            intent,
            draft,
            scope.clone(),
            vec![AgentSpec {
                kind: "primary".to_string(),
                model: None,
                thinking_level: None,
            }],
            Some("snapshot-1".to_string()),
            None,
        )
    }

    fn mention(owner_kind: &str, owner_id: i64) -> MentionCandidate {
        MentionCandidate {
            kind: "document".to_string(),
            ref_id: None,
            label: "示例材料.pdf".to_string(),
            sublabel: None,
            subpath: Some("1-示例/示例材料.pdf".to_string()),
            owner_kind: owner_kind.to_string(),
            owner_id,
        }
    }

    #[test]
    fn validate_rejects_blank_text_and_protocol_markers() {
        let case_scope = scope(ScopeKind::Case, Some(7), "示例案卷");
        let mut draft = draft_for(&case_scope);
        draft.text = "   ".to_string();
        assert_eq!(
            OutgoingBuilder::validate(&draft, SendMode::Message, &case_scope),
            Err("请输入消息".to_string())
        );

        let mut draft = draft_for(&case_scope);
        draft.text = "正文 [已引用文件：示例 (case_id=7, subpath=\"a.pdf\")]".to_string();
        assert_eq!(
            OutgoingBuilder::validate(&draft, SendMode::Message, &case_scope),
            Err("正文中含引用或归属标记，请移除标记并从当前会话重新选择材料。".to_string())
        );
    }

    #[test]
    fn validate_blocks_materials_on_non_message_modes() {
        let case_scope = scope(ScopeKind::Case, Some(7), "示例案卷");
        let mut draft = draft_for(&case_scope);
        draft.mentions.push(mention("case", 7));
        assert_eq!(
            OutgoingBuilder::validate(&draft, SendMode::Background, &case_scope),
            Err("后台暂不能携带这些内容，请改为普通发送。草稿已保留。".to_string())
        );
        assert_eq!(
            OutgoingBuilder::validate(&draft, SendMode::Steer, &case_scope),
            Err("插话和追问暂不能携带这些内容，请改为普通发送。草稿已保留。".to_string())
        );
        assert!(OutgoingBuilder::validate(&draft, SendMode::Message, &case_scope).is_ok());
    }

    #[test]
    fn validate_mention_rejects_cross_business_references() {
        let case_scope = scope(ScopeKind::Case, Some(7), "示例案卷");
        assert!(OutgoingBuilder::validate_mention(&mention("case", 7), &case_scope).is_ok());

        let other = mention("case", 8);
        assert_eq!(
            OutgoingBuilder::validate_mention(&other, &case_scope),
            Err("材料来自案件 #8，目标为案件 #7。暂不支持跨业务引用，请回到来源会话或移除该项。".to_string())
        );

        let chat_scope = scope(ScopeKind::Chat, None, "");
        assert_eq!(
            OutgoingBuilder::validate_mention(&mention("contract", 3), &chat_scope),
            Err("材料来自合同 #3，目标为通用对话。暂不支持跨业务引用，请回到来源会话或移除该项。".to_string())
        );

        let mut bad_path = mention("case", 7);
        bad_path.subpath = Some("../越界.pdf".to_string());
        assert_eq!(
            OutgoingBuilder::validate_mention(&bad_path, &case_scope),
            Err("引用缺少有效来源，请重新选择。".to_string())
        );
    }

    #[test]
    fn validate_requires_attachment_bytes_and_receipts() {
        let case_scope = scope(ScopeKind::Case, Some(7), "示例案卷");
        let mut draft = draft_for(&case_scope);
        let mut file = DraftAttachment::new(
            "att-1".to_string(),
            "示例.pdf".to_string(),
            "application/pdf".to_string(),
            b"demo-bytes".to_vec(),
        );
        file.data = None;
        draft.attachments.push(file);
        assert_eq!(
            OutgoingBuilder::validate(&draft, SendMode::Message, &case_scope),
            Err("示例.pdf 需重新选择，请移除后重新添加。".to_string())
        );

        let mut draft = draft_for(&case_scope);
        draft.attachments.push(DraftAttachment::new(
            "att-2".to_string(),
            "示例.exe".to_string(),
            "application/octet-stream".to_string(),
            b"demo-bytes".to_vec(),
        ));
        assert_eq!(
            OutgoingBuilder::validate(&draft, SendMode::Message, &case_scope),
            Err("附件格式或大小不支持，请重新选择（每件上限 20MB）。".to_string())
        );

        let mut draft = draft_for(&case_scope);
        draft.attachments.push(DraftAttachment::new(
            "att-3".to_string(),
            "示例.pdf".to_string(),
            "application/pdf".to_string(),
            b"demo-bytes".to_vec(),
        ));
        let snapshot = snapshot_for(&case_scope, draft);
        assert_eq!(
            OutgoingBuilder::message(&snapshot, &HashMap::new()),
            Err("缺少 示例.pdf 的上传回执。".to_string())
        );
    }

    #[test]
    fn base_assembles_biz_hint_quote_and_mentions_in_order() {
        let case_scope = scope(ScopeKind::Case, Some(12), "「示例」\n案");
        let mut draft = draft_for(&case_scope);
        draft.text = "正文".to_string();
        draft.quote = Some(SelectionQuote {
            kind: "case".to_string(),
            owner_id: 12,
            subpath: "1-示例/诉状.pdf".to_string(),
            name: "诉状.pdf".to_string(),
            text: "第一行\n第二行 \"引号\"".to_string(),
        });
        draft.mentions.push(mention("case", 12));
        let snapshot = snapshot_for(&case_scope, draft);
        let body = OutgoingBuilder::base(&snapshot);
        assert_eq!(
            body,
            "[已引用选段：\"第一行 第二行 ”引号”\" (case_id=12, subpath=\"1-示例/诉状.pdf\")]\n\
             [当前业务：本案““示例” 案” case_id=12]\n正文\n\n\
             [已引用文件：示例材料.pdf (case_id=12, subpath=\"1-示例/示例材料.pdf\")]"
        );

        let (quote, rest) = Transcript::split_quote_block(&body);
        assert_eq!(quote.map(|quote| quote.text), Some("第一行 第二行 ”引号”".to_string()));
        let (hint, rest) = Transcript::split_biz_hint_line(&rest);
        let hint = hint.expect("biz hint");
        assert_eq!(hint.kind, "case");
        assert_eq!(hint.ref_id, 12);
        assert_eq!(hint.title, "“示例” 案");
        let (refs, rest) = Transcript::split_ref_blocks(&rest);
        assert_eq!(refs.len(), 1);
        assert_eq!(refs[0].name, "示例材料.pdf");
        assert_eq!(rest, "正文");
    }

    #[test]
    fn attachment_block_builds_reference_and_plain_blocks() {
        let case_scope = scope(ScopeKind::Case, Some(7), "示例案卷");
        let receipt = AttachmentReceipt {
            attachment_id: "att-9".to_string(),
            filename: "示例.pdf".to_string(),
            size: 10,
            mime: "application/pdf".to_string(),
            ref_owner_kind: Some("case".to_string()),
            ref_contract_id: Some(7),
            ref_subpath: Some("1-示例/示例.pdf".to_string()),
        };
        assert_eq!(
            OutgoingBuilder::attachment_block(&receipt, &case_scope),
            Ok("[已引用文件：示例.pdf (attachment_id=att-9, case_id=7, subpath=\"1-示例/示例.pdf\")]".to_string())
        );

        let plain = AttachmentReceipt {
            attachment_id: "att-10".to_string(),
            filename: "普通示例.txt".to_string(),
            size: 4,
            mime: "text/plain".to_string(),
            ref_owner_kind: None,
            ref_contract_id: None,
            ref_subpath: None,
        };
        assert_eq!(
            OutgoingBuilder::attachment_block(&plain, &case_scope),
            Ok("[已上传附件：普通示例.txt (attachment_id=att-10)]".to_string())
        );

        let invalid = AttachmentReceipt {
            attachment_id: "att 11!".to_string(),
            ..plain.clone()
        };
        assert_eq!(
            OutgoingBuilder::attachment_block(&invalid, &case_scope),
            Err("未收到有效的附件回执，草稿已保留。".to_string())
        );

        let conflicting = AttachmentReceipt {
            ref_owner_kind: Some("case".to_string()),
            ref_contract_id: None,
            ..plain
        };
        assert_eq!(
            OutgoingBuilder::attachment_block(&conflicting, &case_scope),
            Err("无法确认附件归属，草稿已保留。".to_string())
        );
    }
}
