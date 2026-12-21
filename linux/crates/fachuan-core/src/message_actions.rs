//! 消息级操作纯模型：取回草稿、编辑另发校验、复制到新会话、导出范围与无障碍文案。
//!
//! 对齐 Apple `FachuanKit/MessageActions.swift`。不依赖网络或磁盘；壳层负责真正写草稿、
//! 发请求和访问文件系统。Swift 用 `NSRegularExpression` 剥隐藏协议块，本文件改为手写扫描器。

use crate::models::{CopilotMessage, MessageRole, SelectionQuote, SentRefMeta};
use crate::plain_text::MarkdownPlainText;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;

/// 导出完整性：服务端无权威总数/取消/失败时只能是 `Partial`。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ExportCompleteness {
    Complete,
    Partial,
}

impl ExportCompleteness {
    pub fn raw_value(&self) -> &'static str {
        match self {
            ExportCompleteness::Complete => "complete",
            ExportCompleteness::Partial => "partial",
        }
    }
}

/// 出站协议块前缀（与 `OutgoingBuilder` 的拦截清单一致）：不能混进草稿、导出正文或无障碍播报。
const HIDDEN_PROTOCOL_PREFIXES: &[&str] = &[
    "[已引用文件：",
    "[已引用目录：",
    "[已引用选段：",
    "[已上传附件：",
    "[当前业务：",
    "[当前页面：",
    "[已引用文件:",
    "[已引用目录:",
    "[已引用选段:",
    "[已上传附件:",
    "[当前业务:",
    "[当前页面:",
];

pub struct MessageActions;

impl MessageActions {
    // MARK: - Hidden protocol blocks

    pub fn contains_protocol_marker(text: &str) -> bool {
        HIDDEN_PROTOCOL_PREFIXES.iter().any(|p| text.contains(p))
    }

    /// 去掉思考/工具标签与隐藏协议块，只留正文。纯函数，取回草稿与导出共用。
    pub fn strip_hidden_blocks(text: &str) -> String {
        if text.is_empty() {
            return String::new();
        }
        let mut out = text.replace("\r\n", "\n");
        out = strip_tag_blocks(&out, &["think", "thinking"], &["</think>", "</thinking>"]);
        out = strip_tag_blocks(
            &out,
            &[
                "tool_call",
                "tool_calls",
                "tool_result",
                "function_call",
                "function_calls",
            ],
            &[
                "</tool_call>",
                "</tool_calls>",
                "</tool_result>",
                "</function_call>",
                "</function_calls>",
            ],
        );
        out = strip_tag_blocks(&out, &["system-reminder"], &["</system-reminder>"]);
        out = strip_fenced_blocks(&out);
        let kept: Vec<&str> = out
            .split('\n')
            .filter(|line| !Self::contains_protocol_marker(line.trim()))
            .collect();
        let out = collapse_newlines(&kept.join("\n"));
        out.trim().to_string()
    }

    // MARK: - 取回到草稿

    /// 取回草稿的两份等价文本：`markdown` 用于保留 Markdown 编辑，`plain_text` 作为输入框纯文本。
    /// 思考过程、工具参数、工具输出与隐藏协议块永远不进入这里。
    pub fn retrieve_draft(message: &CopilotMessage) -> Option<RetrievedDraft> {
        if message.role != MessageRole::Assistant {
            return None;
        }
        let body = Self::strip_hidden_blocks(&message.content);
        if body.is_empty() {
            return None;
        }
        let plain = MarkdownPlainText::render(&body).trim().to_string();
        if plain.is_empty() {
            return None;
        }
        Some(RetrievedDraft {
            markdown: body,
            plain_text: plain,
        })
    }

    /// 取回/编辑另发写入草稿前的守卫：**已有文字或材料时绝不覆盖**，返回可展示的原因。
    pub fn plan_insert_to_draft(
        existing_text: &str,
        existing_has_materials: bool,
        incoming_text: &str,
    ) -> DraftInsertPlan {
        let incoming = incoming_text.trim();
        if incoming.is_empty() {
            return DraftInsertPlan::Blocked("没有可取回到草稿的正文。".to_string());
        }
        let existing = existing_text.trim();
        if !existing.is_empty() || existing_has_materials {
            return DraftInsertPlan::Blocked(
                "输入框已有草稿，未覆盖；请先处理现有草稿后再取回。".to_string(),
            );
        }
        DraftInsertPlan::Insert(incoming.to_string())
    }

    // MARK: - 编辑后另发校验

    /// 与草稿中重新选择材料时的稳定键。
    pub fn material_key_ref(reference: &SentRefMeta) -> String {
        format!(
            "ref:{}:{}:{}",
            reference.kind, reference.owner_id, reference.subpath
        )
    }

    pub fn material_key_quote(quote: &SelectionQuote) -> String {
        format!("quote:{}:{}:{}", quote.kind, quote.owner_id, quote.subpath)
    }

    pub fn material_key_attachment(name: &str) -> String {
        format!("attachment:{}", name)
    }

    /// 从原提问提取材料清单。历史附件名只供展示、不构成复用授权，同样列入未知材料。
    pub fn materials(message: Option<&CopilotMessage>) -> Vec<EditResendMaterial> {
        let Some(message) = message else {
            return Vec::new();
        };
        let mut out: Vec<EditResendMaterial> = Vec::new();
        let mut seen: HashSet<String> = HashSet::new();
        let mut append = |kind: EditResendMaterialKind, key: String, label: String| {
            if seen.insert(key.clone()) {
                out.push(EditResendMaterial { kind, key, label });
            }
        };
        for reference in &message.refs {
            append(
                EditResendMaterialKind::Reference,
                Self::material_key_ref(reference),
                format!(
                    "{}：{}",
                    if reference.is_folder { "目录" } else { "文件" },
                    reference.name
                ),
            );
        }
        if let Some(quote) = message.quote.as_ref() {
            append(
                EditResendMaterialKind::Quote,
                Self::material_key_quote(quote),
                format!("选段：{}", quote.name),
            );
        }
        for name in &message.attachment_names {
            append(
                EditResendMaterialKind::Attachment,
                Self::material_key_attachment(name),
                format!("附件：{}", name),
            );
        }
        out
    }

    /// 校验「取回回答 → 编辑 → 作为新问题另发」。
    ///
    /// - 保留原问与新问两份文本，绝不把原问的材料块拼回新问；
    /// - 旧材料只有出现在 `reattached_material_keys`（当前草稿已重新选择）时才随新稿发出；
    /// - 其余材料进入 `unresolved_materials`，未在 `acknowledged_dropped_keys` 中明示放弃前阻止发送；
    /// - 输入框已有草稿、新稿含隐藏协议标记或为空时一律阻止，避免静默覆盖/夹带。
    pub fn plan_edit_and_resend(
        assistant: &CopilotMessage,
        original_question: Option<&CopilotMessage>,
        edited_text: &str,
        draft_is_empty: bool,
        reattached_material_keys: &HashSet<String>,
        acknowledged_dropped_keys: &HashSet<String>,
    ) -> EditResendPlan {
        let trimmed = edited_text.trim();
        let original = original_question.map(|m| Self::strip_hidden_blocks(&m.content));
        let all = Self::materials(original_question);
        let carried: Vec<EditResendMaterial> = all
            .iter()
            .filter(|m| reattached_material_keys.contains(&m.key))
            .cloned()
            .collect();
        let unresolved: Vec<EditResendMaterial> = all
            .iter()
            .filter(|m| !reattached_material_keys.contains(&m.key))
            .cloned()
            .collect();
        let unacknowledged_count = unresolved
            .iter()
            .filter(|m| !acknowledged_dropped_keys.contains(&m.key))
            .count();
        let reason: Option<String> = if assistant.role != MessageRole::Assistant {
            Some("只有助手回答可以编辑后另发。".to_string())
        } else if trimmed.is_empty() {
            Some("新问题为空。".to_string())
        } else if Self::contains_protocol_marker(trimmed) {
            Some("新稿含引用或归属标记，请移除标记后从当前会话重新选择材料。".to_string())
        } else if !draft_is_empty {
            Some("输入框已有草稿，未覆盖；请先处理现有草稿。".to_string())
        } else if unacknowledged_count > 0 {
            Some(format!(
                "原提问有 {} 项材料无法随新稿复用，未静默携带；请重新选择或确认不带这些材料。",
                unacknowledged_count
            ))
        } else {
            None
        };
        EditResendPlan {
            original_question: original,
            edited_question: trimmed.to_string(),
            carried_materials: carried,
            unresolved_materials: unresolved,
            requires_material_confirmation: unacknowledged_count > 0,
            can_resend: reason.is_none(),
            block_reason: reason,
        }
    }

    // MARK: - 复制到新会话

    /// 无真实截点契约：只生成可粘贴文本与免责声明，不承诺可回溯的会话分叉。
    pub fn copy_to_new_session(message: &CopilotMessage) -> Option<NewSessionCopy> {
        let draft = Self::retrieve_draft(message)?;
        Some(NewSessionCopy {
            seed_text: draft.insertion_text().to_string(),
            notice: NEW_SESSION_NOTICE.to_string(),
            inherits_full_context: false,
        })
    }

    // MARK: - 动作菜单

    /// 新动作菜单可用性：
    /// - 没有回调的动作隐藏（模型仍保留 reason，便于壳层/测试核对）；
    /// - 有回调但这条消息没有可操作正文时显式禁用并给出原因；
    /// - 非助手消息全部隐藏。调用方只渲染 `is_visible` 项，空数组时**不得**渲染空菜单。
    pub fn action_menu(
        message: &CopilotMessage,
        has_insert_to_draft: bool,
        has_edit_and_resend: bool,
        has_copy_to_new_session: bool,
    ) -> Vec<MessageActionItem> {
        let has_body = Self::retrieve_draft(message).is_some();
        let is_assistant = message.role == MessageRole::Assistant;
        let item = |action: MessageRowAction,
                    has_handler: bool,
                    missing_handler: &str,
                    empty_reason: &str| {
            if !is_assistant {
                return MessageActionItem {
                    action,
                    disposition: MessageActionDisposition::Hidden(format!(
                        "只有助手回答支持{}",
                        action.title()
                    )),
                };
            }
            if !has_body {
                return MessageActionItem {
                    action,
                    disposition: MessageActionDisposition::Disabled(empty_reason.to_string()),
                };
            }
            if !has_handler {
                return MessageActionItem {
                    action,
                    disposition: MessageActionDisposition::Hidden(missing_handler.to_string()),
                };
            }
            MessageActionItem {
                action,
                disposition: MessageActionDisposition::Available,
            }
        };
        vec![
            item(
                MessageRowAction::RetrieveToDraft,
                has_insert_to_draft,
                "当前界面未提供取回到草稿回调",
                "这条回复没有可取回的正文",
            ),
            item(
                MessageRowAction::EditAndResend,
                has_edit_and_resend,
                "当前界面未提供编辑后另发回调",
                "这条回复没有可编辑另发的正文",
            ),
            item(
                MessageRowAction::CopyToNewSession,
                has_copy_to_new_session,
                "当前界面未提供复制到新会话回调",
                "这条回复没有可复制到新会话的正文",
            ),
        ]
    }

    // MARK: - 无障碍文案

    pub fn action_accessibility_label(action: MessageRowAction) -> String {
        action.accessibility_label().to_string()
    }

    /// 来源角标：用业务名而不是泛化「查看来源」。
    /// 例：`citation_accessibility_label(2, "签收单")` → `"来源 K2、签收单、查看节选"`。
    pub fn citation_accessibility_label(cite_no: i32, name: &str) -> String {
        let clean = name.trim();
        if clean.is_empty() {
            format!("来源 K{}、查看节选", cite_no)
        } else {
            format!("来源 K{}、{}、查看节选", cite_no, clean)
        }
    }

    /// 待确认修改计数（供差异/审批类交互统一读屏口径）。
    pub fn pending_changes_accessibility_label(index: i32, total: i32) -> String {
        let safe_total = total.max(0);
        let safe_index = index.clamp(0, safe_total);
        format!("待确认修改 {}/{}", safe_index, safe_total)
    }

    /// 流式期间不逐字播报；只在「流式中 → 结束」这一刻返回一次完成/中断播报。
    pub fn streaming_completion_announcement(
        was_streaming: bool,
        is_streaming: bool,
        failed: bool,
        truncated: bool,
    ) -> Option<&'static str> {
        if !was_streaming || is_streaming {
            return None;
        }
        if failed {
            return Some("回答未完成");
        }
        if truncated {
            return Some("回答已中断");
        }
        Some("回答已完成")
    }
}

// MARK: - Types

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RetrievedDraft {
    pub markdown: String,
    pub plain_text: String,
}

impl RetrievedDraft {
    /// 写入输入框的默认文本：纯文本，避免 Markdown 标记污染新问题。
    pub fn insertion_text(&self) -> &str {
        &self.plain_text
    }
}

/// 取回/编辑另发写入草稿前的守卫结论。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum DraftInsertPlan {
    Insert(String),
    Blocked(String),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum EditResendMaterialKind {
    Reference,
    Quote,
    Attachment,
}

impl EditResendMaterialKind {
    pub fn raw_value(&self) -> &'static str {
        match self {
            EditResendMaterialKind::Reference => "reference",
            EditResendMaterialKind::Quote => "quote",
            EditResendMaterialKind::Attachment => "attachment",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EditResendMaterial {
    pub kind: EditResendMaterialKind,
    /// 与草稿中重新选择材料时的稳定键（见 `MessageActions::material_key_*`）。
    pub key: String,
    pub label: String,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct EditResendPlan {
    /// 原问（去掉隐藏协议块后的正文）；调用方用于对照/审计，不拼进新问。
    pub original_question: Option<String>,
    /// 新问（用户编辑后的文本，绝不自动拼接原问的材料块）。
    pub edited_question: String,
    /// 已在当前草稿重新选择/确认的材料，只有这些会随新稿发出。
    pub carried_materials: Vec<EditResendMaterial>,
    /// 原问带有、但当前草稿未重新选择的材料；不得静默携带。
    pub unresolved_materials: Vec<EditResendMaterial>,
    /// 仍有未确认的旧材料时必须先让用户决定（重新选择或明示不带）。
    pub requires_material_confirmation: bool,
    pub can_resend: bool,
    pub block_reason: Option<String>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NewSessionCopy {
    pub seed_text: String,
    pub notice: String,
    /// 永远为 false：没有真实会话截点契约，只能复制本条文本。
    pub inherits_full_context: bool,
}

pub const NEW_SESSION_ACTION_TITLE: &str = "复制到新会话";
pub const NEW_SESSION_NOTICE: &str =
    "仅把本条回答复制到新会话的输入框；不继承当前会话的完整上下文、材料或历史。";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum MessageRowAction {
    RetrieveToDraft,
    EditAndResend,
    CopyToNewSession,
    CopyMarkdown,
    CopyPlainText,
    Regenerate,
    ContinueWriting,
    RateUp,
    RateDown,
}

impl MessageRowAction {
    pub const ALL: &'static [MessageRowAction] = &[
        MessageRowAction::RetrieveToDraft,
        MessageRowAction::EditAndResend,
        MessageRowAction::CopyToNewSession,
        MessageRowAction::CopyMarkdown,
        MessageRowAction::CopyPlainText,
        MessageRowAction::Regenerate,
        MessageRowAction::ContinueWriting,
        MessageRowAction::RateUp,
        MessageRowAction::RateDown,
    ];

    pub fn raw_value(&self) -> &'static str {
        match self {
            MessageRowAction::RetrieveToDraft => "retrieveToDraft",
            MessageRowAction::EditAndResend => "editAndResend",
            MessageRowAction::CopyToNewSession => "copyToNewSession",
            MessageRowAction::CopyMarkdown => "copyMarkdown",
            MessageRowAction::CopyPlainText => "copyPlainText",
            MessageRowAction::Regenerate => "regenerate",
            MessageRowAction::ContinueWriting => "continueWriting",
            MessageRowAction::RateUp => "rateUp",
            MessageRowAction::RateDown => "rateDown",
        }
    }

    pub fn title(&self) -> &'static str {
        match self {
            MessageRowAction::RetrieveToDraft => "取回到草稿",
            MessageRowAction::EditAndResend => "编辑后另发",
            MessageRowAction::CopyToNewSession => NEW_SESSION_ACTION_TITLE,
            MessageRowAction::CopyMarkdown => "复制",
            MessageRowAction::CopyPlainText => "复制纯文本",
            MessageRowAction::Regenerate => "重生成",
            MessageRowAction::ContinueWriting => "继续写",
            MessageRowAction::RateUp => "赞",
            MessageRowAction::RateDown => "踩",
        }
    }

    pub fn system_image(&self) -> &'static str {
        match self {
            MessageRowAction::RetrieveToDraft => "arrow.down.doc",
            MessageRowAction::EditAndResend => "square.and.pencil",
            MessageRowAction::CopyToNewSession => "plus.bubble",
            MessageRowAction::CopyMarkdown => "doc.on.doc",
            MessageRowAction::CopyPlainText => "textformat",
            MessageRowAction::Regenerate => "arrow.clockwise",
            MessageRowAction::ContinueWriting => "arrow.uturn.forward",
            MessageRowAction::RateUp => "hand.thumbsup",
            MessageRowAction::RateDown => "hand.thumbsdown",
        }
    }

    pub fn accessibility_label(&self) -> &'static str {
        match self {
            MessageRowAction::RetrieveToDraft => "取回到草稿",
            MessageRowAction::EditAndResend => "编辑后另发",
            MessageRowAction::CopyToNewSession => "复制到新会话（仅本条，不继承完整上下文）",
            MessageRowAction::CopyMarkdown => "复制回答（Markdown）",
            MessageRowAction::CopyPlainText => "复制纯文本",
            MessageRowAction::Regenerate => "重新生成回答",
            MessageRowAction::ContinueWriting => "继续写这条回答",
            MessageRowAction::RateUp => "评价：有帮助",
            MessageRowAction::RateDown => "评价：没帮助",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MessageActionDisposition {
    Available,
    Disabled(String),
    Hidden(String),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MessageActionItem {
    pub action: MessageRowAction,
    pub disposition: MessageActionDisposition,
}

impl MessageActionItem {
    pub fn id(&self) -> &'static str {
        self.action.raw_value()
    }

    pub fn title(&self) -> &'static str {
        self.action.title()
    }

    pub fn system_image(&self) -> &'static str {
        self.action.system_image()
    }

    pub fn accessibility_label(&self) -> &'static str {
        self.action.accessibility_label()
    }

    pub fn is_visible(&self) -> bool {
        !matches!(self.disposition, MessageActionDisposition::Hidden(_))
    }

    pub fn is_enabled(&self) -> bool {
        matches!(self.disposition, MessageActionDisposition::Available)
    }

    pub fn reason(&self) -> Option<&str> {
        match &self.disposition {
            MessageActionDisposition::Available => None,
            MessageActionDisposition::Disabled(reason)
            | MessageActionDisposition::Hidden(reason) => Some(reason.as_str()),
        }
    }

    pub fn detail(&self) -> Option<&'static str> {
        if self.action == MessageRowAction::CopyToNewSession {
            Some(NEW_SESSION_NOTICE)
        } else {
            None
        }
    }

    pub fn menu_title(&self) -> String {
        match &self.disposition {
            MessageActionDisposition::Available => {
                if self.action == MessageRowAction::CopyToNewSession {
                    format!("{}（仅本条，不继承上下文）", self.title())
                } else {
                    self.title().to_string()
                }
            }
            MessageActionDisposition::Disabled(reason)
            | MessageActionDisposition::Hidden(reason) => {
                format!("{}（{}）", self.title(), reason)
            }
        }
    }
}

// MARK: - Export range model

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ExportPhase {
    Idle,
    Loading,
    Finished,
    Cancelled,
    Failed,
}

/// 导出范围/分页状态机（纯值类型）：
/// - 初始只持有当前已加载窗口；`requested_full` 才进入翻页加载；
/// - 分页按 `server_id`（无则本地 `id`）去重，重复页不累加、不空转；
/// - 服务端未给出权威总数时，即使翻到底也只能是 `Partial`；
/// - 取消或失败一律 `Partial`，绝不报完整。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ExportRangeModel {
    requested_full: bool,
    authoritative_total: Option<i64>,
    seen_keys: HashSet<String>,
    pages_received: usize,
    next_before_id: Option<i64>,
    phase: ExportPhase,
    failure_message: Option<String>,
}

impl ExportRangeModel {
    pub fn new(
        loaded_messages: &[CopilotMessage],
        requested_full: bool,
        authoritative_total: Option<i64>,
    ) -> Self {
        let mut keys: HashSet<String> = HashSet::new();
        for message in loaded_messages {
            keys.insert(Self::key_for(message));
        }
        let next_before_id = loaded_messages.iter().filter_map(|m| m.server_id).min();
        Self {
            requested_full,
            authoritative_total,
            seen_keys: keys,
            pages_received: 0,
            next_before_id,
            phase: if requested_full {
                ExportPhase::Loading
            } else {
                ExportPhase::Finished
            },
            failure_message: None,
        }
    }

    pub fn key_for(message: &CopilotMessage) -> String {
        match message.server_id {
            Some(server_id) => format!("server:{}", server_id),
            None => format!("local:{}", message.id),
        }
    }

    pub fn requested_full(&self) -> bool {
        self.requested_full
    }

    pub fn authoritative_total(&self) -> Option<i64> {
        self.authoritative_total
    }

    pub fn pages_received(&self) -> usize {
        self.pages_received
    }

    pub fn next_before_id(&self) -> Option<i64> {
        self.next_before_id
    }

    pub fn phase(&self) -> ExportPhase {
        self.phase
    }

    pub fn failure_message(&self) -> Option<&str> {
        self.failure_message.as_deref()
    }

    pub fn loaded_count(&self) -> usize {
        self.seen_keys.len()
    }

    pub fn completeness(&self) -> ExportCompleteness {
        match (self.phase, self.authoritative_total) {
            (ExportPhase::Finished, Some(total))
                if total >= 0 && self.loaded_count() as i64 >= total =>
            {
                ExportCompleteness::Complete
            }
            _ => ExportCompleteness::Partial,
        }
    }

    pub fn is_partial(&self) -> bool {
        self.completeness() == ExportCompleteness::Partial
    }

    pub fn is_complete(&self) -> bool {
        self.completeness() == ExportCompleteness::Complete
    }

    /// 并入一页更早历史；只有 `requested_full && phase == Loading` 时生效。
    pub fn receive_page(
        &mut self,
        rows: &[CopilotMessage],
        limit: usize,
        authoritative_total: Option<i64>,
    ) {
        if !self.requested_full || self.phase != ExportPhase::Loading {
            return;
        }
        if let Some(total) = authoritative_total {
            self.authoritative_total = Some(total);
        }
        self.pages_received += 1;
        let mut added = 0usize;
        for row in rows {
            if self.seen_keys.insert(Self::key_for(row)) {
                added += 1;
            }
        }
        let previous = self.next_before_id;
        let oldest = rows.iter().filter_map(|r| r.server_id).min();
        if let Some(oldest) = oldest {
            self.next_before_id = Some(match previous {
                Some(prev) => prev.min(oldest),
                None => oldest,
            });
        }
        let exhausted = rows.is_empty()
            || added == 0
            || rows.len() < limit.max(1)
            || oldest.is_none()
            || (previous.is_some() && self.next_before_id == previous);
        if exhausted {
            self.phase = ExportPhase::Finished;
        }
    }

    /// 取消导出：已取消的导出永远按部分记录处理，不报完整。
    pub fn cancel(&mut self) {
        self.phase = ExportPhase::Cancelled;
    }

    /// 失败：保留已加载条数，但明确不代表完整会话。
    pub fn fail(&mut self, message: &str) {
        self.phase = ExportPhase::Failed;
        self.failure_message = Some(message.trim().to_string());
    }

    pub fn scope_notice(&self) -> String {
        match self.phase {
            ExportPhase::Cancelled => format!(
                "导出已取消：仅有已加载的 {} 条消息，不代表完整会话（partial）。",
                self.loaded_count()
            ),
            ExportPhase::Failed => {
                let detail = match self.failure_message.as_deref() {
                    Some(msg) if !msg.is_empty() => format!("（{}）", msg),
                    _ => String::new(),
                };
                format!(
                    "导出加载失败{}：仅有已加载的 {} 条消息，不代表完整会话（partial）。",
                    detail,
                    self.loaded_count()
                )
            }
            ExportPhase::Loading => format!(
                "正在加载更早历史：当前已加载的 {} 条消息，尚未确认完整（partial）。",
                self.loaded_count()
            ),
            ExportPhase::Idle | ExportPhase::Finished => {
                if self.completeness() == ExportCompleteness::Complete {
                    return format!(
                        "导出范围：已加载的 {} 条消息，服务端确认完整。",
                        self.loaded_count()
                    );
                }
                let total = match self.authoritative_total {
                    Some(total) => format!("（已知总数 {}）", total),
                    None => String::new(),
                };
                format!(
                    "导出范围：当前已加载的 {} 条消息{}；无法确认会话完整，已标注为部分记录（partial）。",
                    self.loaded_count(),
                    total
                )
            }
        }
    }
}

// MARK: - Hand-written scanners (Swift NSRegularExpression replacements)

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

fn find_ignore_case(hay: &[u8], needle_lower: &[u8], from: usize) -> Option<usize> {
    if needle_lower.is_empty() {
        return Some(from);
    }
    let mut i = from;
    while i + needle_lower.len() <= hay.len() {
        if hay[i..i + needle_lower.len()]
            .iter()
            .zip(needle_lower)
            .all(|(a, b)| a.to_ascii_lowercase() == *b)
        {
            return Some(i);
        }
        i += 1;
    }
    None
}

/// `(?is)<name\b[^>]*>.*?</close>`：非贪婪配对，删除整个块。
fn strip_tag_blocks(text: &str, open_names: &[&str], close_tags: &[&str]) -> String {
    let bytes = text.as_bytes();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    'outer: while i < bytes.len() {
        if bytes[i] == b'<' {
            for name in open_names {
                let name_end = i + 1 + name.len();
                if name_end > bytes.len() {
                    continue;
                }
                if !bytes[i + 1..name_end].eq_ignore_ascii_case(name.as_bytes()) {
                    continue;
                }
                // `\b`：标签名后必须是非单词字符。
                if name_end < bytes.len() && is_word_byte(bytes[name_end]) {
                    continue;
                }
                // `[^>]*>`：开标签到第一个 `>`。
                let Some(gt_offset) = bytes[name_end..].iter().position(|b| *b == b'>') else {
                    continue;
                };
                let content_start = name_end + gt_offset + 1;
                let mut best: Option<(usize, usize)> = None;
                for close in close_tags {
                    if let Some(found) = find_ignore_case(bytes, close.as_bytes(), content_start) {
                        let end = found + close.len();
                        if best.map(|(b_end, _)| end < b_end).unwrap_or(true) {
                            best = Some((end, end));
                        }
                    }
                }
                if let Some((end, _)) = best {
                    i = end;
                    continue 'outer;
                }
            }
        }
        let ch_len = utf8_len(bytes[i]);
        out.push_str(&text[i..i + ch_len]);
        i += ch_len;
    }
    out
}

const FENCE_BLOCK_LANGS: &[&str] = &["tool", "tool_call", "tool_result", "thinking"];

/// `(?ms)^```(?:tool|tool_call|tool_result|thinking)[^\n]*\n.*?^```[^\n]*$` → ""
/// 被删的是「开围栏行首 → 收尾行行尾」这一段，收尾行自己的换行保留（与 Swift 替换一致）。
fn strip_fenced_blocks(text: &str) -> String {
    fn line_of(piece: &str) -> &str {
        piece.strip_suffix('\n').unwrap_or(piece)
    }
    let pieces: Vec<&str> = text.split_inclusive('\n').collect();
    let mut out = String::with_capacity(text.len());
    let mut idx = 0;
    while idx < pieces.len() {
        let line = line_of(pieces[idx]);
        if let Some(rest) = line.strip_prefix("```") {
            if FENCE_BLOCK_LANGS.iter().any(|lang| rest.starts_with(lang)) {
                // 找下一个以 ``` 开头的行作为收尾。
                if let Some(close) =
                    (idx + 1..pieces.len()).find(|j| line_of(pieces[*j]).starts_with("```"))
                {
                    if pieces[close].ends_with('\n') {
                        out.push('\n');
                    }
                    idx = close + 1;
                    continue;
                }
            }
        }
        out.push_str(pieces[idx]);
        idx += 1;
    }
    out
}

/// `\n{3,}` → "\n\n"
fn collapse_newlines(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut run = 0usize;
    for ch in text.chars() {
        if ch == '\n' {
            run += 1;
            if run > 2 {
                continue;
            }
        } else {
            run = 0;
        }
        out.push(ch);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{CopilotMessage, SentRefMeta};

    fn assistant(content: &str) -> CopilotMessage {
        CopilotMessage {
            id: "m-1".into(),
            role: MessageRole::Assistant,
            content: content.into(),
            ..Default::default()
        }
    }

    #[test]
    fn strips_thinking_tool_and_protocol_lines() {
        let raw = "开头\n<think>内部推理</think>\n<tool_call id=\"1\">{\"a\":1}</tool_call>\n[已引用文件：样例.md]\n正文段落";
        assert_eq!(
            MessageActions::strip_hidden_blocks(raw),
            "开头\n\n正文段落"
        );
        assert!(MessageActions::contains_protocol_marker("[当前业务：样例项目]"));
        assert!(!MessageActions::contains_protocol_marker("普通正文"));
    }

    #[test]
    fn strips_fenced_tool_block() {
        let raw = "第一段\n```tool_call\n{\"name\":\"read\"}\n```\n第二段";
        assert_eq!(
            MessageActions::strip_hidden_blocks(raw),
            "第一段\n\n第二段"
        );
    }

    #[test]
    fn retrieve_draft_only_for_assistant_with_body() {
        let message = assistant("## 结论\n**要点**一");
        let draft = MessageActions::retrieve_draft(&message).expect("draft");
        assert_eq!(draft.markdown, "## 结论\n**要点**一");
        assert_eq!(draft.insertion_text(), "结论\n要点一");

        let user = CopilotMessage {
            role: MessageRole::User,
            content: "问题".into(),
            ..Default::default()
        };
        assert!(MessageActions::retrieve_draft(&user).is_none());

        let empty = assistant("<think>只有思考</think>");
        assert!(MessageActions::retrieve_draft(&empty).is_none());
    }

    #[test]
    fn plan_insert_blocks_when_draft_not_empty() {
        assert_eq!(
            MessageActions::plan_insert_to_draft("", false, "  新文本  "),
            DraftInsertPlan::Insert("新文本".to_string())
        );
        assert!(matches!(
            MessageActions::plan_insert_to_draft("已有", false, "新文本"),
            DraftInsertPlan::Blocked(_)
        ));
        assert!(matches!(
            MessageActions::plan_insert_to_draft("", true, "新文本"),
            DraftInsertPlan::Blocked(_)
        ));
        assert!(matches!(
            MessageActions::plan_insert_to_draft("", false, "   "),
            DraftInsertPlan::Blocked(_)
        ));
    }

    #[test]
    fn materials_and_edit_resend_require_acknowledgement() {
        let mut question = CopilotMessage {
            role: MessageRole::User,
            content: "原问题\n[当前业务：样例项目]".into(),
            ..Default::default()
        };
        question.refs = vec![SentRefMeta {
            kind: "contract".into(),
            owner_id: 5,
            subpath: "parties".into(),
            name: "样例合同".into(),
            is_folder: false,
        }];
        question.attachment_names = vec!["样例附件.pdf".into()];

        let listed = MessageActions::materials(Some(&question));
        assert_eq!(listed.len(), 2);
        assert_eq!(listed[0].key, "ref:contract:5:parties");
        assert_eq!(listed[1].key, "attachment:样例附件.pdf");

        let none: HashSet<String> = HashSet::new();
        let blocked = MessageActions::plan_edit_and_resend(
            &assistant("回答"),
            Some(&question),
            "新问题",
            true,
            &none,
            &none,
        );
        assert!(!blocked.can_resend);
        assert!(blocked.requires_material_confirmation);
        assert_eq!(blocked.unresolved_materials.len(), 2);
        assert_eq!(
            blocked.original_question.as_deref(),
            Some("原问题")
        );

        let acknowledged: HashSet<String> = listed.iter().map(|m| m.key.clone()).collect();
        let allowed = MessageActions::plan_edit_and_resend(
            &assistant("回答"),
            Some(&question),
            "新问题",
            true,
            &none,
            &acknowledged,
        );
        assert!(allowed.can_resend);
        assert_eq!(allowed.block_reason, None);

        let reattached: HashSet<String> = ["ref:contract:5:parties".to_string()].into_iter().collect();
        let carried = MessageActions::plan_edit_and_resend(
            &assistant("回答"),
            Some(&question),
            "新问题",
            true,
            &reattached,
            &none,
        );
        assert_eq!(carried.carried_materials.len(), 1);
        assert_eq!(carried.unresolved_materials.len(), 1);
        assert!(!carried.can_resend);
    }

    #[test]
    fn action_menu_hides_for_non_assistant_and_reports_reasons() {
        let message = assistant("正文");
        let menu = MessageActions::action_menu(&message, true, false, true);
        assert_eq!(menu.len(), 3);
        assert!(menu[0].is_visible() && menu[0].is_enabled());
        assert!(!menu[1].is_visible());
        assert_eq!(menu[1].reason().as_deref(), Some("当前界面未提供编辑后另发回调"));
        assert_eq!(
            menu[2].menu_title(),
            "复制到新会话（仅本条，不继承上下文）"
        );
        assert_eq!(menu[2].detail(), Some(NEW_SESSION_NOTICE));

        let user = CopilotMessage {
            role: MessageRole::User,
            content: "问题".into(),
            ..Default::default()
        };
        let hidden = MessageActions::action_menu(&user, true, true, true);
        assert!(hidden.iter().all(|item| !item.is_visible()));
        assert_eq!(
            hidden[0].reason().as_deref(),
            Some("只有助手回答支持取回到草稿")
        );

        let empty = assistant("");
        let disabled = MessageActions::action_menu(&empty, true, true, true);
        assert!(!disabled[0].is_enabled());
        assert_eq!(disabled[0].reason().as_deref(), Some("这条回复没有可取回的正文"));
    }

    #[test]
    fn copy_to_new_session_uses_plain_text_and_disclaims_context() {
        let message = assistant("**结论**：可以");
        let copy = MessageActions::copy_to_new_session(&message).expect("copy");
        assert_eq!(copy.seed_text, "结论：可以");
        assert_eq!(copy.notice, NEW_SESSION_NOTICE);
        assert!(!copy.inherits_full_context);
    }

    #[test]
    fn export_range_model_stays_partial_without_authoritative_total() {
        let loaded: Vec<CopilotMessage> = (1..=3)
            .map(|i| CopilotMessage {
                id: format!("local-{}", i),
                server_id: Some(i),
                role: MessageRole::Assistant,
                content: "回答".into(),
                ..Default::default()
            })
            .collect();
        let mut model = ExportRangeModel::new(&loaded, true, None);
        assert_eq!(model.phase(), ExportPhase::Loading);
        assert_eq!(model.loaded_count(), 3);
        assert_eq!(model.completeness(), ExportCompleteness::Partial);
        assert!(model.scope_notice().contains("正在加载更早历史"));

        // 一页更早历史：重复 key 不再累加
        let page = vec![
            CopilotMessage {
                id: "local-2".into(),
                server_id: Some(2),
                ..Default::default()
            },
            CopilotMessage {
                id: "local-0".into(),
                server_id: Some(0),
                ..Default::default()
            },
        ];
        model.receive_page(&page, 200, Some(4));
        assert_eq!(model.loaded_count(), 4);
        assert_eq!(model.pages_received(), 1);
        assert_eq!(model.next_before_id(), Some(0));
        // 页大小 2 < limit 200 → 视为翻到底
        assert_eq!(model.phase(), ExportPhase::Finished);
        assert_eq!(model.completeness(), ExportCompleteness::Complete);

        let mut cancelled = ExportRangeModel::new(&loaded, true, Some(3));
        cancelled.cancel();
        assert_eq!(cancelled.completeness(), ExportCompleteness::Partial);
        assert!(cancelled.scope_notice().contains("导出已取消"));

        let mut failed = ExportRangeModel::new(&loaded, true, Some(3));
        failed.fail(" 网络错误 ");
        assert!(failed.scope_notice().contains("（网络错误）"));
    }

    #[test]
    fn accessibility_labels_cover_citation_pending_and_streaming() {
        assert_eq!(
            MessageActions::citation_accessibility_label(2, " 签收单 "),
            "来源 K2、签收单、查看节选"
        );
        assert_eq!(
            MessageActions::citation_accessibility_label(1, "  "),
            "来源 K1、查看节选"
        );
        assert_eq!(
            MessageActions::pending_changes_accessibility_label(1, 2),
            "待确认修改 1/2"
        );
        assert_eq!(
            MessageActions::pending_changes_accessibility_label(5, 2),
            "待确认修改 2/2"
        );
        assert_eq!(
            MessageActions::streaming_completion_announcement(true, false, false, false),
            Some("回答已完成")
        );
        assert_eq!(
            MessageActions::streaming_completion_announcement(true, false, true, false),
            Some("回答未完成")
        );
        assert_eq!(
            MessageActions::streaming_completion_announcement(true, true, false, false),
            None
        );
    }
}
