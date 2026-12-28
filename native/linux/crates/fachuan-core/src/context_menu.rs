//! Parity module `context_menu` (ported from native/apple FachuanKit).
//!
//! 右键菜单规划器（对齐 Apple `ContextMenuPlanner.swift`）：单个菜单项是纯值，业务启停判据在这里
//! 规划，壳层只负责渲染与执行。能力开关（壳层按 App 同源状态组装，全部规划器共用）：
//! - `is_privacy_shielded == true`：规划器一律返回空数组（菜单隐藏），绝不暴露案名/正文相关动作；
//! - `is_high_risk_locked == true`：破坏性动作与文件外发（微信 / 剪贴板）一律禁用；
//! - 复制文字类本地只读动作离线可用，其余动作按登录/流式/能力开关禁用并给出原因。

/// 单个右键菜单项（纯值）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ContextActionItem {
    pub id: String,
    pub title: String,
    pub system_image: String,
    pub is_enabled: bool,
    pub disabled_reason: Option<String>,
    pub is_destructive: bool,
}

impl ContextActionItem {
    /// 禁用的动作永远给出原因（缺省「当前不可用」），启用的动作不带原因。
    pub fn new(
        id: impl Into<String>, title: impl Into<String>, system_image: impl Into<String>,
        is_enabled: bool, disabled_reason: Option<&str>, is_destructive: bool,
    ) -> Self {
        Self {
            id: id.into(),
            title: title.into(),
            system_image: system_image.into(),
            is_enabled,
            disabled_reason: if is_enabled { None } else { Some(disabled_reason.unwrap_or("当前不可用").to_string()) },
            is_destructive,
        }
    }
}

/// 右键菜单能力开关。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct ContextMenuCapabilities {
    pub is_logged_in: bool,
    pub is_streaming: bool,
    pub is_privacy_shielded: bool,
    pub has_we_chat_service: bool,
    pub can_edit_and_resend: bool,
    pub is_high_risk_locked: bool,
}

/// 菜单栏收款 / 发票行种类。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MenuBarFinanceRowKind { Payment, Invoice }

/// 任务中心条目种类（对齐 Apple `TaskCenterEntryKind`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TaskCenterEntryKind { Approval, Question, ChatRun, SessionSubtask, StandaloneTask, FollowUpJob, Other }

/// 任务中心分组（对齐 Apple `TaskCenterCategory`）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum TaskCenterCategory { Pending, Running, Ended }

// MARK: - 各菜单输入（替代 Swift 的命名参数）

/// 1. 用户提问气泡。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct UserBubbleInput { pub has_text: bool, pub has_attachments: bool, pub has_refs: bool, pub has_quote: bool }

/// 2. 助手整行。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct AssistantRowInput {
    pub has_content: bool, pub has_server_id: bool, pub can_regenerate: bool, pub can_continue: bool,
    pub can_insert_to_draft: bool, pub can_copy_to_new_session: bool, pub can_open_candidate_draft: bool,
    pub can_save_as_memory_note: bool,
}

/// 3. 代码块。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct CodeBlockInput { pub has_code: bool, pub can_save_as_script: bool }

/// 4. 表格卡。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct TableCardInput { pub cell_text: String, pub row_text: String, pub tsv_text: String, pub can_export_xlsx: bool }

/// 5. `[Kn]` 引用胶囊。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct CitationChipInput { pub is_conflict: bool, pub has_original: bool }

/// 6. 附件芯片。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct AttachmentChipInput {
    pub is_draft: bool, pub has_local_data: bool, pub needs_reselection: bool, pub can_download: bool, pub can_remove: bool,
}

/// 7. PDF 选区。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct PdfSelectionInput { pub has_selection: bool, pub has_scope: bool, pub can_save_fact_note: bool, pub can_verify: bool }

/// 8a. 菜单栏法院短信行。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct MenuBarCourtSmsInput { pub has_content: bool, pub has_documents: bool, pub is_completed: bool }

/// 8b. 菜单栏收件箱行。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct MenuBarInboxInput {
    pub has_subject: bool, pub has_attachments: bool, pub is_unread: bool, pub can_convert: bool, pub can_archive: bool,
}

/// 8c. 菜单栏收款 / 发票行。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct MenuBarFinanceInput {
    pub kind: Option<MenuBarFinanceRowKind>, pub is_pending: bool, pub has_summary_text: bool, pub has_invoice_file: bool,
}

/// 9a. 文件目录树行。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct FolderTreeInput {
    pub is_folder: bool, pub is_file: bool, pub has_local_data: bool, pub can_download: bool, pub can_reference: bool,
}

/// 9b. 快照时间轴行。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct SnapshotTimelineInput {
    pub seq: i64, pub is_current: bool, pub can_compare: bool, pub can_restore: bool,
    pub concurrency_protected: bool, pub is_loading_compare: bool, pub is_restoring: bool, pub has_summary: bool,
}

/// 9c. 任务中心行。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct TaskCenterRowInput {
    pub kind: Option<TaskCenterEntryKind>, pub category: Option<TaskCenterCategory>,
    pub supports_cancel: bool, pub can_open_session: bool, pub shows_resync: bool, pub has_title: bool,
}

pub struct ContextMenuPlanner;

impl ContextMenuPlanner {
    // MARK: - 1. 用户提问气泡

    pub fn user_bubble(input: &UserBubbleInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let streaming = streaming_blocker(capabilities);
        let has_materials = input.has_attachments || input.has_refs || input.has_quote;
        vec![
            item("user.copyText", "复制提问正文", "doc.on.doc", input.has_text, Some("没有可复制的提问正文"), false, &[]),
            item("user.editAndResend", "取回编辑重发", "square.and.pencil", input.has_text && capabilities.can_edit_and_resend,
                Some("当前提问不可编辑重发"), false, &[login, streaming]),
            item("user.copyMaterials", "复制引用材料清单", "list.bullet.rectangle", has_materials,
                Some("这条提问没有引用材料"), false, &[]),
            item("user.newMultiLaneSession", "以此提问新建多栏合议会话", "rectangle.split.3x1", input.has_text,
                Some("没有可用于新建会话的提问正文"), false, &[login, streaming]),
        ]
    }

    // MARK: - 2. 助手整行

    pub fn assistant_row(input: &AssistantRowInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let streaming = streaming_blocker(capabilities);
        let (login_streaming, copy_reason) = ([login, streaming], Some("这条回答没有可复制的正文"));
        vec![
            item("assistant.copyMarkdown", "复制回答（Markdown）", "doc.on.doc", input.has_content, copy_reason, false, &[]),
            item("assistant.copyPlainText", "复制纯文本", "textformat", input.has_content, copy_reason, false, &[]),
            item("assistant.insertToDraft", "取回到草稿", "arrow.down.doc", input.has_content && input.can_insert_to_draft,
                Some("当前界面未提供取回到草稿"), false, &login_streaming),
            item("assistant.editAndResend", "编辑后另发", "square.and.pencil", input.has_content && capabilities.can_edit_and_resend,
                Some("当前界面未提供编辑后另发"), false, &login_streaming),
            item("assistant.copyToNewSession", "复制到新会话", "plus.bubble", input.has_content && input.can_copy_to_new_session,
                Some("当前界面未提供复制到新会话"), false, &login_streaming),
            item("assistant.openCandidateDraft", "生成候选稿", "doc.badge.plus", input.has_content && input.can_open_candidate_draft,
                Some("当前界面未提供生成候选稿"), false, &login_streaming),
            item("assistant.saveAsMemoryNote", "保存为案件笔记", "note.text.badge.plus",
                input.has_content && input.can_save_as_memory_note, Some("当前界面未提供保存为案件笔记"), false, &login_streaming),
            item("assistant.regenerate", "重生成", "arrow.clockwise", input.has_server_id && input.can_regenerate,
                Some("当前回答不可重生成"), false, &login_streaming),
            item("assistant.continueWriting", "继续写", "arrow.uturn.forward", input.has_server_id && input.can_continue,
                Some("当前回答不可继续写"), false, &login_streaming),
        ]
    }

    // MARK: - 3. 代码块

    pub fn code_block(input: &CodeBlockInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        vec![
            item("code.copy", "复制代码", "doc.on.doc", input.has_code, Some("这个代码块没有可复制的代码"), false, &[]),
            item("code.saveAsScript", "另存为脚本文件…", "square.and.arrow.down", input.has_code && input.can_save_as_script,
                Some("当前代码块不支持另存为"), false, &[streaming_blocker(capabilities)]),
        ]
    }

    // MARK: - 4. 表格卡

    pub fn table_card(input: &TableCardInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let has_cell = !input.cell_text.trim().is_empty();
        let has_row = !input.row_text.trim().is_empty();
        let has_tsv = !input.tsv_text.trim().is_empty();
        vec![
            item("table.copyCell", "复制单元格", "doc.on.doc", has_cell, Some("没有可复制的单元格"), false, &[]),
            item("table.copyRow", "复制本行", "rectangle.split.1x2", has_row, Some("没有可复制的行"), false, &[]),
            item("table.copyTSV", "复制整表（TSV）", "tablecells", has_tsv, Some("表格为空"), false, &[]),
            item("table.exportXLSX", "导出为 Excel（.xlsx）…", "square.and.arrow.up", has_tsv && input.can_export_xlsx,
                Some("当前界面未提供表格导出"), false, &[streaming_blocker(capabilities)]),
        ]
    }

    // MARK: - 5. [Kn] 引用胶囊

    pub fn citation_chip(input: &CitationChipInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let conflict = if input.is_conflict { Some("来源编号冲突，无法使用该来源") } else { None };
        let no_preview = if input.has_original { None } else { Some("仅本轮摘录，无原件可预览") };
        let no_original = if input.has_original { None } else { Some("仅本轮摘录，无原件可保存") };
        vec![
            item("citation.openInWorkspace", "在成果区打开", "sidebar.right", true, None, false, &[conflict, login]),
            item("citation.quickLook", "QuickLook 速览", "eye", true, None, false, &[conflict, login, no_preview]),
            item("citation.copyLegalCitation", "复制标准法律引注", "text.quote", true, None, false, &[conflict]),
            item("citation.saveOriginal", "保存原件…", "square.and.arrow.down", true, None, false, &[conflict, login, no_original]),
        ]
    }

    // MARK: - 6. 附件芯片

    pub fn attachment_chip(input: &AttachmentChipInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let high_risk = high_risk_blocker(capabilities, true);
        let streaming = streaming_blocker(capabilities);
        let available = (input.has_local_data || input.can_download) && !input.needs_reselection;
        let unavailable = Some(if input.needs_reselection { "原件已失效，需重新选择" } else { "原件尚未下载" });
        let remote_login = if input.has_local_data { None } else { login };
        vec![
            item("attachment.quickLook", "QuickLook 速览", "eye", input.has_local_data && !input.needs_reselection,
                unavailable, false, &[]),
            item("attachment.saveAs", "另存为…", "square.and.arrow.down", available, unavailable, false, &[remote_login]),
            item("attachment.sendToWeChat", "发送到微信（官方扩展）", "paperplane", available, unavailable, false,
                &[login, high_risk, we_chat_blocker(capabilities)]),
            item("attachment.copyToPasteboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard", available, unavailable, false,
                &[remote_login, high_risk]),
            item("attachment.removeFromDraft", "从草稿移除", "trash", input.is_draft && input.can_remove,
                Some(if input.is_draft { "当前不可移除" } else { "历史附件不支持移除" }), true, &[streaming, high_risk]),
        ]
    }

    // MARK: - 7. PDF 选区

    pub fn pdf_selection(input: &PdfSelectionInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let streaming = streaming_blocker(capabilities);
        let selection_reason = Some("请先选择 PDF 文本");
        let save_reason = if !input.has_selection {
            selection_reason
        } else if input.has_scope {
            Some("当前界面未提供事实笔记")
        } else {
            Some("当前未绑定案件，无法存为事实笔记")
        };
        let verify_reason = if input.has_selection { Some("当前来源不可核验") } else { selection_reason };
        vec![
            item("pdf.quoteToComposer", "引用此段证据到输入框（带页码锚点）", "quote.opening", input.has_selection,
                selection_reason, false, &[login, streaming]),
            item("pdf.copyExcerpt", "复制标准法律摘录", "doc.on.doc", input.has_selection, selection_reason, false, &[]),
            item("pdf.saveFactNote", "存为本案事实笔记…", "note.text",
                input.has_selection && input.has_scope && input.can_save_fact_note, save_reason, false, &[login, streaming]),
            item("pdf.verifySupport", "核验标记 · 支持", "checkmark.circle", input.has_selection && input.can_verify,
                verify_reason, false, &[login]),
            item("pdf.verifyReject", "核验标记 · 不支持", "xmark.circle", input.has_selection && input.can_verify,
                verify_reason, false, &[login]),
            item("pdf.verifyNeedMore", "核验标记 · 需补证", "questionmark.circle", input.has_selection && input.can_verify,
                verify_reason, false, &[login]),
        ]
    }

    // MARK: - 8. 菜单栏：法院短信 / 收件箱 / 收款与发票

    pub fn menu_bar_court_sms_row(
        input: &MenuBarCourtSmsInput, capabilities: &ContextMenuCapabilities,
    ) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let high_risk = high_risk_blocker(capabilities, true);
        let we_chat = we_chat_blocker(capabilities);
        let documents_ready = input.has_documents && input.is_completed;
        vec![
            item("menubar.courtSms.openDetail", "查看短信详情", "text.bubble", true, None, false, &[]),
            item("menubar.courtSms.copyContent", "复制短信正文", "doc.on.doc", input.has_content,
                Some("没有可复制的短信正文"), false, &[]),
            item("menubar.courtSms.sendToWeChat", "发送到微信（官方扩展）", "paperplane", documents_ready,
                Some("暂无可发送的文书"), false, &[login, high_risk, we_chat]),
            item("menubar.courtSms.copyFileToClipboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard", documents_ready,
                Some("暂无可复制的文书"), false, &[login, high_risk]),
        ]
    }

    pub fn menu_bar_inbox_row(input: &MenuBarInboxInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let high_risk = high_risk_blocker(capabilities, true);
        let we_chat = we_chat_blocker(capabilities);
        vec![
            item("menubar.inbox.toggleRead", if input.is_unread { "标记为已读" } else { "标记为未读" },
                if input.is_unread { "envelope.open" } else { "envelope.badge" }, true, None, false, &[login]),
            item("menubar.inbox.copySubject", "复制主题", "doc.on.doc", input.has_subject, Some("没有可复制的主题"), false, &[]),
            item("menubar.inbox.sendToWeChat", "发送到微信（官方扩展）", "paperplane", input.has_attachments,
                Some("没有可发送的附件"), false, &[login, high_risk, we_chat]),
            item("menubar.inbox.copyFileToClipboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard", input.has_attachments,
                Some("没有可复制的附件"), false, &[login, high_risk]),
            item("menubar.inbox.convertToPack", "转成材料包", "shippingbox", input.can_convert,
                Some("当前邮件不可转换"), false, &[login]),
            item("menubar.inbox.archiveToFolder", "归档到案件文件夹", "archivebox", input.can_archive,
                Some("当前邮件不可归档"), false, &[login]),
        ]
    }

    pub fn menu_bar_finance_row(
        input: &MenuBarFinanceInput, capabilities: &ContextMenuCapabilities,
    ) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let high_risk = high_risk_blocker(capabilities, true);
        let we_chat = we_chat_blocker(capabilities);
        let file_reason = Some(if input.kind == Some(MenuBarFinanceRowKind::Invoice) {
            "发票原件尚未生成"
        } else {
            "收款记录没有可发送的文件"
        });
        vec![
            item("menubar.finance.openDetail",
                if input.is_pending { "查看待认领详情" } else { "查看已绑定详情" },
                "rectangle.rightthird.inset.filled", true, None, false, &[]),
            item("menubar.finance.copySummary", "复制金额与付款方", "doc.on.doc", input.has_summary_text,
                Some("没有可复制的收款发票摘要"), false, &[]),
            item("menubar.finance.sendToWeChat", "发送到微信（官方扩展）", "paperplane", input.has_invoice_file,
                file_reason, false, &[login, high_risk, we_chat]),
            item("menubar.finance.copyFileToClipboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard",
                input.has_invoice_file, file_reason, false, &[login, high_risk]),
        ]
    }

    // MARK: - 9. 文件目录树 / 快照时间轴 / 任务中心行

    pub fn folder_tree_row(input: &FolderTreeInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let streaming = streaming_blocker(capabilities);
        let high_risk = high_risk_blocker(capabilities, true);
        let we_chat = we_chat_blocker(capabilities);
        let file_ready = input.is_file && (input.has_local_data || input.can_download);
        let remote_login = if input.has_local_data { None } else { login };
        let not_downloaded = Some(if input.is_file { "文件尚未下载" } else { "目录不支持速览" });
        vec![
            item("folderTree.reference",
                if input.is_folder { "引用此目录到输入框" } else { "引用此文件到输入框" },
                if input.is_folder { "folder" } else { "link" }, (input.is_folder || input.is_file) && input.can_reference,
                Some("当前节点不可引用"), false, &[login, streaming]),
            item("folderTree.quickLook", "QuickLook 速览", "eye", input.is_file && input.has_local_data,
                not_downloaded, false, &[]),
            item("folderTree.saveAs", "另存为…", "square.and.arrow.down", file_ready,
                Some(if input.is_file { "文件尚未下载" } else { "目录不支持另存为" }), false, &[remote_login]),
            item("folderTree.sendToWeChat", "发送到微信（官方扩展）", "paperplane", file_ready,
                Some(if input.is_file { "文件尚未下载" } else { "目录不支持发送" }), false, &[login, high_risk, we_chat]),
            item("folderTree.copyFileToClipboard", "复制文件到剪贴板（兜底）", "doc.on.clipboard", file_ready,
                Some(if input.is_file { "文件尚未下载" } else { "目录不支持复制文件" }), false, &[login, high_risk]),
        ]
    }

    pub fn snapshot_timeline_row(
        input: &SnapshotTimelineInput, capabilities: &ContextMenuCapabilities,
    ) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let high_risk = high_risk_blocker(capabilities, true);
        let restore_block: Option<&str> = if input.is_restoring {
            Some("正在恢复中")
        } else if input.is_current {
            Some("当前已是这一版")
        } else if !input.concurrency_protected {
            Some("当前服务不支持并发保护，暂不能恢复")
        } else if !input.can_restore {
            Some("当前快照不可恢复")
        } else {
            None
        };
        vec![
            item("snapshot.compare", if input.is_loading_compare { "正在对照…" } else { "与当前稿段落对照" },
                "arrow.left.arrow.right", input.can_compare && !input.is_loading_compare,
                Some(if input.can_compare { "正在对照中" } else { "当前快照不可对照" }), false, &[login]),
            item("snapshot.restore", "恢复至此版…", "clock.arrow.circlepath", true, None, true,
                &[login, high_risk, restore_block]),
            item("snapshot.copySummary", &format!("复制 v{} 版本摘要", input.seq), "doc.on.doc", input.has_summary,
                Some("没有可复制的版本摘要"), false, &[]),
        ]
    }

    pub fn task_center_row(input: &TaskCenterRowInput, capabilities: &ContextMenuCapabilities) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let high_risk = high_risk_blocker(capabilities, true);
        let cancel_reason: Option<&str> = if input.supports_cancel {
            None
        } else if input.category == Some(TaskCenterCategory::Pending) {
            Some("当前任务不支持取消")
        } else {
            Some("仅排队中的任务可取消")
        };
        let mut items: Vec<ContextActionItem> = Vec::new();
        let pending = input.category == Some(TaskCenterCategory::Pending);
        if pending && matches!(input.kind, Some(TaskCenterEntryKind::Approval) | Some(TaskCenterEntryKind::Question)) {
            let title = if input.kind == Some(TaskCenterEntryKind::Approval) { "处理待审批…" } else { "处理待答提问…" };
            items.push(item("taskCenter.openPending", title, "checkmark.shield", true, None, false, &[login]));
        }
        items.extend([
            item("taskCenter.openSession", "打开原会话", "arrow.up.right.square", input.can_open_session,
                Some("没有可打开的原会话"), false, &[login]),
            item("taskCenter.resync", "重新同步", "arrow.clockwise", input.shows_resync,
                Some("当前任务不需要重新同步"), false, &[login]),
            item("taskCenter.cancel", "取消任务", "stop.circle", true, None, true, &[login, high_risk, cancel_reason]),
            item("taskCenter.copyTitle", "复制任务标题", "doc.on.doc", input.has_title, Some("没有可复制的任务标题"), false, &[]),
        ]);
        items
    }
}

// MARK: - 共用门禁

/// 第一道阻断原因优先；`enabled == false` 时缺省回落 `reason`，再缺省回落「当前不可用」。
fn item(
    id: &str, title: &str, system_image: &str, enabled: bool,
    reason: Option<&str>, destructive: bool, blockers: &[Option<&str>],
) -> ContextActionItem {
    let blocker = blockers.iter().flatten().copied().next();
    let ok = enabled && blocker.is_none();
    ContextActionItem::new(id, title, system_image, ok, if ok { None } else { blocker.or(reason) }, destructive)
}

fn login_blocker(capabilities: &ContextMenuCapabilities) -> Option<&'static str> {
    if capabilities.is_logged_in { None } else { Some("请先登录") }
}

fn streaming_blocker(capabilities: &ContextMenuCapabilities) -> Option<&'static str> {
    if capabilities.is_streaming { Some("回答生成中，完成后可用") } else { None }
}

fn high_risk_blocker(capabilities: &ContextMenuCapabilities, destructive: bool) -> Option<&'static str> {
    if capabilities.is_high_risk_locked && destructive { Some("高风险操作已锁定，需先确认") } else { None }
}

fn we_chat_blocker(capabilities: &ContextMenuCapabilities) -> Option<&'static str> {
    if capabilities.has_we_chat_service { None } else { Some("未安装微信") }
}

// MARK: - Dock 右键可见性与标题栏 Proxy Icon 路径（纯值可单测）

/// Dock 右键菜单隐私守卫：隐私遮罩或未登录时只允许「打开主窗口 / 新建独立办案窗口」，
/// 绝不列出最近会话/案件标题；解锁态最多展示 3 条最近项。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DockMenuVisibility {
    pub shows_summary: bool,
    pub max_recent_items: usize,
}

impl DockMenuVisibility {
    pub const RECENT_LIMIT: usize = 3;

    pub fn resolve(is_privacy_shielded: bool, is_logged_in: bool) -> Self {
        let unlocked = !is_privacy_shielded && is_logged_in;
        Self { shows_summary: unlocked, max_recent_items: if unlocked { Self::RECENT_LIMIT } else { 0 } }
    }
}

/// 标题栏 Proxy Icon 的层级路径：客户 ▸ 合同 ▸ 案件 ▸ 文书；各段清洗空白/控制字符/路径分隔符并截断。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct WindowProxyPath {
    pub segments: Vec<String>,
    /// 真实临时缓存文件的绝对路径（存在时优先作为 represented path）。
    pub document_path: Option<String>,
}

impl WindowProxyPath {
    pub const MAX_SEGMENT_LENGTH: usize = 48;

    pub fn new(
        client_name: Option<&str>, contract_name: Option<&str>, case_name: Option<&str>,
        document_name: Option<&str>, document_path: Option<&str>,
    ) -> Self {
        let segments = [client_name, contract_name, case_name, document_name]
            .into_iter()
            .filter_map(|raw| raw.and_then(Self::sanitized_segment))
            .collect();
        Self {
            segments,
            document_path: document_path.filter(|path| path.starts_with('/')).map(str::to_string),
        }
    }

    /// 清洗一段：去掉控制字符与路径分隔符（`/`、`\`、`:`），去首尾空白，超长按 code point 截断。
    pub fn sanitized_segment(raw: &str) -> Option<String> {
        let cleaned: String = raw.chars().filter(|ch| !ch.is_control() && *ch != '/' && *ch != '\\' && *ch != ':').collect();
        let trimmed = cleaned.trim();
        if trimmed.is_empty() {
            return None;
        }
        let limit = Self::MAX_SEGMENT_LENGTH.max(1);
        if trimmed.chars().count() <= limit {
            return Some(trimmed.to_string());
        }
        let head: String = trimmed.chars().take(limit - 1).collect();
        Some(format!("{head}…"))
    }

    pub fn is_empty(&self) -> bool { self.segments.is_empty() }

    pub fn display_title(&self) -> String { self.segments.join(" ▸ ") }

    pub fn menu_labels(&self) -> &[String] { &self.segments }

    /// 标题栏代理文件路径：优先真实文件，否则由各段拼出 `/客户/合同/案件/文书`。
    pub fn represented_path(&self) -> Option<String> {
        if let Some(path) = &self.document_path {
            return Some(path.clone());
        }
        if self.segments.is_empty() {
            return None;
        }
        Some(format!("/{}", self.segments.join("/")))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn find<'a>(items: &'a [ContextActionItem], id: &str) -> &'a ContextActionItem {
        items.iter().find(|entry| entry.id == id).unwrap_or_else(|| panic!("missing menu item {id}"))
    }
    fn reason<'a>(items: &'a [ContextActionItem], id: &str) -> Option<&'a str> {
        find(items, id).disabled_reason.as_deref()
    }
    fn logged_in() -> ContextMenuCapabilities {
        ContextMenuCapabilities { is_logged_in: true, ..ContextMenuCapabilities::default() }
    }

    #[test]
    fn privacy_shield_hides_every_menu() {
        let caps = ContextMenuCapabilities {
            is_privacy_shielded: true, is_logged_in: true, has_we_chat_service: true,
            ..ContextMenuCapabilities::default()
        };
        assert!(ContextMenuPlanner::user_bubble(&UserBubbleInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::assistant_row(&AssistantRowInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::code_block(&CodeBlockInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::table_card(&TableCardInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::citation_chip(&CitationChipInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::attachment_chip(&AttachmentChipInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::pdf_selection(&PdfSelectionInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::menu_bar_court_sms_row(&MenuBarCourtSmsInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::menu_bar_inbox_row(&MenuBarInboxInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::menu_bar_finance_row(&MenuBarFinanceInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::folder_tree_row(&FolderTreeInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::snapshot_timeline_row(&SnapshotTimelineInput::default(), &caps).is_empty());
        assert!(ContextMenuPlanner::task_center_row(&TaskCenterRowInput::default(), &caps).is_empty());
    }

    #[test]
    fn user_bubble_copy_stays_available_offline_while_actions_need_login() {
        let offline = ContextMenuCapabilities::default();
        let items = ContextMenuPlanner::user_bubble(
            &UserBubbleInput { has_text: true, has_quote: true, ..UserBubbleInput::default() }, &offline);
        assert_eq!(items.len(), 4);
        assert!(find(&items, "user.copyText").is_enabled, "本地只读复制离线可用");
        assert!(find(&items, "user.copyText").disabled_reason.is_none());
        assert!(find(&items, "user.copyMaterials").is_enabled);
        assert_eq!(reason(&items, "user.editAndResend"), Some("请先登录"));

        let empty = ContextMenuPlanner::user_bubble(&UserBubbleInput::default(), &offline);
        assert_eq!(reason(&empty, "user.editAndResend"), Some("请先登录"), "阻断原因优先于 enabled 原因");
        assert_eq!(reason(&empty, "user.copyMaterials"), Some("这条提问没有引用材料"));

        let streaming = ContextMenuCapabilities { is_streaming: true, can_edit_and_resend: true, ..logged_in() };
        let busy = ContextMenuPlanner::user_bubble(&UserBubbleInput { has_text: true, ..UserBubbleInput::default() }, &streaming);
        assert_eq!(reason(&busy, "user.editAndResend"), Some("回答生成中，完成后可用"));
        let idle = ContextMenuCapabilities { is_streaming: false, ..streaming };
        let ready = ContextMenuPlanner::user_bubble(&UserBubbleInput { has_text: true, ..UserBubbleInput::default() }, &idle);
        assert!(find(&ready, "user.editAndResend").is_enabled);
    }

    #[test]
    fn assistant_row_gates_on_server_id_and_capabilities() {
        let caps = logged_in();
        let items = ContextMenuPlanner::assistant_row(
            &AssistantRowInput {
                has_content: true, has_server_id: false, can_regenerate: true, can_continue: true,
                can_insert_to_draft: true, can_copy_to_new_session: true, can_open_candidate_draft: true,
                can_save_as_memory_note: true,
            }, &caps);
        assert_eq!(items.len(), 9);
        assert!(find(&items, "assistant.copyMarkdown").is_enabled);
        assert!(find(&items, "assistant.copyPlainText").is_enabled);
        assert!(find(&items, "assistant.insertToDraft").is_enabled);
        assert_eq!(reason(&items, "assistant.regenerate"), Some("当前回答不可重生成"), "未落库不能重生成");
        assert_eq!(reason(&items, "assistant.continueWriting"), Some("当前回答不可继续写"));
        let empty = ContextMenuPlanner::assistant_row(&AssistantRowInput::default(), &caps);
        assert_eq!(reason(&empty, "assistant.copyPlainText"), Some("这条回答没有可复制的正文"));
    }

    #[test]
    fn code_block_and_table_card_gate_on_content_and_streaming() {
        let caps = ContextMenuCapabilities { is_streaming: true, ..logged_in() };
        let code = ContextMenuPlanner::code_block(
            &CodeBlockInput { has_code: true, can_save_as_script: true }, &caps);
        assert!(find(&code, "code.copy").is_enabled);
        assert_eq!(reason(&code, "code.saveAsScript"), Some("回答生成中，完成后可用"));

        let table = ContextMenuPlanner::table_card(
            &TableCardInput {
                cell_text: " 甲 ".to_string(), row_text: "   ".to_string(), tsv_text: "甲\t乙".to_string(),
                can_export_xlsx: true,
            }, &caps);
        assert!(find(&table, "table.copyCell").is_enabled);
        assert_eq!(reason(&table, "table.copyRow"), Some("没有可复制的行"));
        assert!(find(&table, "table.copyTSV").is_enabled);
        assert!(!find(&table, "table.exportXLSX").is_enabled, "流式中禁止导出");
        let blank = ContextMenuPlanner::table_card(&TableCardInput::default(), &caps);
        assert_eq!(reason(&blank, "table.copyTSV"), Some("表格为空"));
    }

    #[test]
    fn citation_chip_conflict_blocks_every_action() {
        let caps = logged_in();
        let conflicted = ContextMenuPlanner::citation_chip(
            &CitationChipInput { is_conflict: true, has_original: true }, &caps);
        for item in &conflicted {
            assert!(!item.is_enabled, "{}", item.id);
            assert_eq!(item.disabled_reason.as_deref(), Some("来源编号冲突，无法使用该来源"));
        }
        let excerpt_only = ContextMenuPlanner::citation_chip(
            &CitationChipInput { is_conflict: false, has_original: false }, &caps);
        assert!(find(&excerpt_only, "citation.openInWorkspace").is_enabled);
        assert_eq!(reason(&excerpt_only, "citation.quickLook"), Some("仅本轮摘录，无原件可预览"));
        assert!(find(&excerpt_only, "citation.copyLegalCitation").is_enabled, "裁剪过的摘录仍可复制引注");
        assert_eq!(reason(&excerpt_only, "citation.saveOriginal"), Some("仅本轮摘录，无原件可保存"));
    }

    #[test]
    fn attachment_and_pdf_menus_report_the_first_blocker() {
        let locked = ContextMenuCapabilities { has_we_chat_service: true, is_high_risk_locked: true, ..logged_in() };
        let items = ContextMenuPlanner::attachment_chip(
            &AttachmentChipInput {
                is_draft: true, has_local_data: true, needs_reselection: false, can_download: false, can_remove: true,
            }, &locked);
        assert!(find(&items, "attachment.quickLook").is_enabled);
        assert!(find(&items, "attachment.saveAs").is_enabled);
        let we_chat = find(&items, "attachment.sendToWeChat");
        assert_eq!(we_chat.disabled_reason.as_deref(), Some("高风险操作已锁定，需先确认"));
        assert_eq!(reason(&items, "attachment.copyToPasteboard"), Some("高风险操作已锁定，需先确认"));
        assert!(!find(&items, "attachment.removeFromDraft").is_enabled);
        assert!(find(&items, "attachment.removeFromDraft").is_destructive);

        let caps = ContextMenuCapabilities { has_we_chat_service: true, ..logged_in() };
        let stale = ContextMenuPlanner::attachment_chip(
            &AttachmentChipInput {
                is_draft: false, has_local_data: true, needs_reselection: true, can_download: true, can_remove: false,
            }, &caps);
        assert_eq!(reason(&stale, "attachment.saveAs"), Some("原件已失效，需重新选择"));
        assert_eq!(reason(&stale, "attachment.removeFromDraft"), Some("历史附件不支持移除"));
        let remote = ContextMenuPlanner::attachment_chip(
            &AttachmentChipInput {
                is_draft: true, has_local_data: false, needs_reselection: false, can_download: true, can_remove: true,
            }, &ContextMenuCapabilities::default());
        assert_eq!(reason(&remote, "attachment.sendToWeChat"), Some("请先登录"), "未登录且无本地数据");

        let no_selection = ContextMenuPlanner::pdf_selection(&PdfSelectionInput::default(), &caps);
        assert_eq!(no_selection.len(), 6);
        for item in &no_selection {
            assert_eq!(item.disabled_reason.as_deref(), Some("请先选择 PDF 文本"));
        }
        let unscoped = ContextMenuPlanner::pdf_selection(
            &PdfSelectionInput { has_selection: true, has_scope: false, can_save_fact_note: true, can_verify: false },
            &caps);
        assert!(find(&unscoped, "pdf.quoteToComposer").is_enabled);
        assert!(find(&unscoped, "pdf.copyExcerpt").is_enabled);
        assert_eq!(reason(&unscoped, "pdf.saveFactNote"), Some("当前未绑定案件，无法存为事实笔记"));
        assert_eq!(reason(&unscoped, "pdf.verifySupport"), Some("当前来源不可核验"));
    }

    #[test]
    fn menu_bar_rows_reflect_kind_completion_and_wechat_presence() {
        let caps = ContextMenuCapabilities { has_we_chat_service: true, ..logged_in() };
        let sms = ContextMenuPlanner::menu_bar_court_sms_row(
            &MenuBarCourtSmsInput { has_content: true, has_documents: true, is_completed: false }, &caps);
        assert!(find(&sms, "menubar.courtSms.openDetail").is_enabled);
        assert!(find(&sms, "menubar.courtSms.copyContent").is_enabled);
        assert_eq!(reason(&sms, "menubar.courtSms.sendToWeChat"), Some("暂无可发送的文书"));

        let unread = ContextMenuPlanner::menu_bar_inbox_row(
            &MenuBarInboxInput {
                has_subject: true, has_attachments: false, is_unread: true, can_convert: true, can_archive: false,
            }, &caps);
        assert_eq!(find(&unread, "menubar.inbox.toggleRead").title, "标记为已读");
        assert_eq!(find(&unread, "menubar.inbox.toggleRead").system_image, "envelope.open");
        assert!(find(&unread, "menubar.inbox.convertToPack").is_enabled);
        assert_eq!(reason(&unread, "menubar.inbox.sendToWeChat"), Some("没有可发送的附件"));

        let no_we_chat = ContextMenuCapabilities { has_we_chat_service: false, ..caps };
        let read = ContextMenuPlanner::menu_bar_inbox_row(
            &MenuBarInboxInput { has_attachments: true, is_unread: false, ..MenuBarInboxInput::default() }, &no_we_chat);
        assert_eq!(find(&read, "menubar.inbox.toggleRead").title, "标记为未读");
        assert_eq!(find(&read, "menubar.inbox.toggleRead").system_image, "envelope.badge");
        assert_eq!(reason(&read, "menubar.inbox.sendToWeChat"), Some("未安装微信"));

        let invoice = ContextMenuPlanner::menu_bar_finance_row(
            &MenuBarFinanceInput {
                kind: Some(MenuBarFinanceRowKind::Invoice), is_pending: false, has_summary_text: true,
                has_invoice_file: false,
            }, &caps);
        assert_eq!(find(&invoice, "menubar.finance.openDetail").title, "查看已绑定详情");
        assert_eq!(reason(&invoice, "menubar.finance.sendToWeChat"), Some("发票原件尚未生成"));
        let payment = ContextMenuPlanner::menu_bar_finance_row(
            &MenuBarFinanceInput {
                kind: Some(MenuBarFinanceRowKind::Payment), is_pending: true, has_summary_text: false,
                has_invoice_file: true,
            }, &caps);
        assert_eq!(find(&payment, "menubar.finance.openDetail").title, "查看待认领详情");
        assert!(find(&payment, "menubar.finance.copyFileToClipboard").is_enabled, "有文件且已登录时剪贴板兜底可用");
    }

    #[test]
    fn folder_tree_snapshot_and_task_center_rows_gate_on_node_kind() {
        let caps = ContextMenuCapabilities { has_we_chat_service: true, ..logged_in() };
        let folder = ContextMenuPlanner::folder_tree_row(
            &FolderTreeInput {
                is_folder: true, is_file: false, has_local_data: false, can_download: false, can_reference: true,
            }, &caps);
        assert_eq!(find(&folder, "folderTree.reference").title, "引用此目录到输入框");
        assert_eq!(find(&folder, "folderTree.reference").system_image, "folder");
        assert_eq!(reason(&folder, "folderTree.quickLook"), Some("目录不支持速览"));
        assert_eq!(reason(&folder, "folderTree.sendToWeChat"), Some("目录不支持发送"));
        let file = ContextMenuPlanner::folder_tree_row(
            &FolderTreeInput {
                is_folder: false, is_file: true, has_local_data: false, can_download: true, can_reference: true,
            }, &caps);
        assert_eq!(find(&file, "folderTree.reference").title, "引用此文件到输入框");
        assert!(find(&file, "folderTree.saveAs").is_enabled);
        assert!(find(&file, "folderTree.sendToWeChat").is_enabled);
        assert_eq!(reason(&file, "folderTree.quickLook"), Some("文件尚未下载"));

        let restoring = ContextMenuPlanner::snapshot_timeline_row(
            &SnapshotTimelineInput {
                seq: 7, can_compare: true, can_restore: true, concurrency_protected: true,
                is_restoring: true, has_summary: true, ..SnapshotTimelineInput::default()
            }, &caps);
        assert_eq!(find(&restoring, "snapshot.copySummary").title, "复制 v7 版本摘要");
        let restore = find(&restoring, "snapshot.restore");
        assert!(restore.is_destructive);
        assert_eq!(restore.disabled_reason.as_deref(), Some("正在恢复中"));
        let unprotected = ContextMenuPlanner::snapshot_timeline_row(
            &SnapshotTimelineInput {
                seq: 1, concurrency_protected: false, can_restore: true, is_loading_compare: true,
                ..SnapshotTimelineInput::default()
            }, &caps);
        assert_eq!(reason(&unprotected, "snapshot.restore"), Some("当前服务不支持并发保护，暂不能恢复"));
        assert_eq!(find(&unprotected, "snapshot.compare").title, "正在对照…");
        assert_eq!(reason(&unprotected, "snapshot.copySummary"), Some("没有可复制的版本摘要"));

        let approval = ContextMenuPlanner::task_center_row(
            &TaskCenterRowInput {
                kind: Some(TaskCenterEntryKind::Approval), category: Some(TaskCenterCategory::Pending),
                supports_cancel: false, can_open_session: true, shows_resync: false, has_title: true,
            }, &logged_in());
        assert_eq!(approval.len(), 5);
        assert_eq!(find(&approval, "taskCenter.openPending").title, "处理待审批…");
        assert_eq!(reason(&approval, "taskCenter.resync"), Some("当前任务不需要重新同步"));
        assert_eq!(reason(&approval, "taskCenter.cancel"), Some("当前任务不支持取消"));
        assert!(find(&approval, "taskCenter.cancel").is_destructive);
        let running = ContextMenuPlanner::task_center_row(
            &TaskCenterRowInput {
                kind: Some(TaskCenterEntryKind::ChatRun), category: Some(TaskCenterCategory::Running),
                supports_cancel: false, can_open_session: false, shows_resync: true, has_title: false,
            }, &logged_in());
        assert_eq!(running.len(), 4, "非 pending 不出现待处理项");
        assert_eq!(reason(&running, "taskCenter.cancel"), Some("仅排队中的任务可取消"));
        assert!(find(&running, "taskCenter.resync").is_enabled);
        assert_eq!(reason(&running, "taskCenter.openSession"), Some("没有可打开的原会话"));
        let question = ContextMenuPlanner::task_center_row(
            &TaskCenterRowInput {
                kind: Some(TaskCenterEntryKind::Question), category: Some(TaskCenterCategory::Pending),
                supports_cancel: true, ..TaskCenterRowInput::default()
            }, &logged_in());
        assert_eq!(find(&question, "taskCenter.openPending").title, "处理待答提问…");
        assert!(find(&question, "taskCenter.cancel").is_enabled);
    }

    #[test]
    fn dock_visibility_and_proxy_path_stay_minimal_and_clean() {
        let locked = DockMenuVisibility::resolve(true, true);
        assert!(!locked.shows_summary);
        assert_eq!(locked.max_recent_items, 0);
        assert_eq!(DockMenuVisibility::resolve(false, false).max_recent_items, 0);
        let unlocked = DockMenuVisibility::resolve(false, true);
        assert!(unlocked.shows_summary);
        assert_eq!(unlocked.max_recent_items, DockMenuVisibility::RECENT_LIMIT);

        let path = WindowProxyPath::new(
            Some(" 样例客户 "), Some("样例/合同:v2"), None, Some("  "), Some("relative/path"));
        assert_eq!(path.segments, vec!["样例客户".to_string(), "样例合同v2".to_string()]);
        assert_eq!(path.display_title(), "样例客户 ▸ 样例合同v2");
        assert_eq!(path.represented_path().as_deref(), Some("/样例客户/样例合同v2"));
        assert!(path.document_path.is_none(), "相对路径不算真实缓存文件");
        assert_eq!(path.menu_labels().len(), 2);

        let cached = WindowProxyPath::new(None, None, Some("样例案件"), Some("样例文书"), Some("/tmp/cache.pdf"));
        assert_eq!(cached.represented_path().as_deref(), Some("/tmp/cache.pdf"));
        assert!(!cached.is_empty());
        assert!(WindowProxyPath::new(None, None, None, None, None).is_empty());
        assert!(WindowProxyPath::default().represented_path().is_none());
        let truncated = WindowProxyPath::sanitized_segment(&"字".repeat(WindowProxyPath::MAX_SEGMENT_LENGTH + 4))
            .expect("truncated segment");
        assert_eq!(truncated.chars().count(), WindowProxyPath::MAX_SEGMENT_LENGTH);
        assert!(truncated.ends_with('…'));
    }
}
