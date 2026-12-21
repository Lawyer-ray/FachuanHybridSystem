//! Message list: user/assistant bubbles, tool rows (redaction + rewrite diff),
//! inline approval / question cards and the empty state.

use std::cell::RefCell;
use std::collections::{HashMap, HashSet};
use std::rc::Rc;
use std::sync::Arc;
use std::time::{Duration, Instant};

use fachuan_core::{
    Citation, CopilotMessage, MessageRole, PendingApproval, PendingQuestion, QuestionAnswerItem,
    QuestionSpec, ToolState, Transcript,
};
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};

use crate::app::AppContext;

pub struct MessageCallbacks {
    pub on_edit_resend: Rc<dyn Fn(CopilotMessage)>,
    pub on_copy_new_session: Rc<dyn Fn(CopilotMessage)>,
    pub on_regenerate: Rc<dyn Fn(CopilotMessage)>,
    pub on_continue: Rc<dyn Fn(CopilotMessage)>,
    pub on_approve: Rc<dyn Fn(String, bool, String)>,
    pub on_answer: Rc<dyn Fn(String, Vec<QuestionAnswerItem>, bool)>,
    pub on_cancel_tool: Rc<dyn Fn(String)>,
    pub on_rate: Rc<dyn Fn(i64, &'static str)>,
    pub on_load_older: Rc<dyn Fn()>,
    pub on_notice: Rc<dyn Fn(String)>,
    pub on_open_approval_window: Rc<dyn Fn(PendingApproval)>,
    pub on_open_question_window: Rc<dyn Fn(PendingQuestion)>,
}

struct Countdown {
    deadline: Instant,
    label: gtk4::Label,
    prefix: String,
    expired_text: String,
}

struct QuestionWidgets {
    spec: QuestionSpec,
    options: Vec<(String, gtk4::CheckButton)>,
    freeform: Option<gtk4::Entry>,
    comment: Option<gtk4::Entry>,
}

pub struct MessageList {
    pub root: gtk4::ScrolledWindow,
    view: gtk4::Box,
    ctx: Arc<AppContext>,
    callbacks: MessageCallbacks,
    fingerprint: RefCell<String>,
    expanded: Rc<RefCell<HashSet<String>>>,
    question_first_seen: Rc<RefCell<HashMap<String, Instant>>>,
    countdowns: Rc<RefCell<Vec<Countdown>>>,
}

impl MessageList {
    pub fn new(ctx: Arc<AppContext>, callbacks: MessageCallbacks) -> Self {
        let view = gtk4::Box::new(Orientation::Vertical, 8);
        view.set_valign(Align::Start);
        view.set_margin_top(8);
        view.set_margin_bottom(8);
        view.set_margin_start(12);
        view.set_margin_end(12);

        let root = gtk4::ScrolledWindow::new();
        root.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        root.set_vexpand(true);
        root.set_hexpand(true);
        root.set_child(Some(&view));

        Self {
            root,
            view,
            ctx,
            callbacks,
            fingerprint: RefCell::new(String::new()),
            expanded: Rc::new(RefCell::new(HashSet::new())),
            question_first_seen: Rc::new(RefCell::new(HashMap::new())),
            countdowns: Rc::new(RefCell::new(Vec::new())),
        }
    }

    /// Rebuild only when the snapshot digest changed.
    pub fn refresh(&self, draft_mode: bool, scope_label: &str) {
        let store = &self.ctx.store;
        let active = store.active_session_id();
        let messages = if draft_mode {
            Vec::new()
        } else {
            store.messages()
        };
        let approvals: Vec<PendingApproval> = if draft_mode {
            Vec::new()
        } else {
            store
                .approvals()
                .into_iter()
                .filter(|approval| match (&approval.session_id, &active) {
                    (Some(session_id), Some(active_id)) => session_id == active_id,
                    (None, _) => true,
                    _ => false,
                })
                .collect()
        };
        let questions: Vec<PendingQuestion> = if draft_mode {
            Vec::new()
        } else {
            store
                .questions()
                .into_iter()
                .filter(|question| active.as_deref() == Some(question.session_id.as_str()))
                .collect()
        };

        let digest = format!(
            "{}|older={}|nomore={}",
            build_digest(draft_mode, scope_label, &active, &messages, &approvals, &questions),
            self.ctx.store.is_loading_older(),
            self.ctx.store.no_more_history(),
        );
        if *self.fingerprint.borrow() == digest {
            return;
        }
        self.fingerprint.replace(digest);

        self.rebuild(draft_mode, scope_label, &messages, &approvals, &questions);
    }

    fn rebuild(
        &self,
        draft_mode: bool,
        scope_label: &str,
        messages: &[CopilotMessage],
        approvals: &[PendingApproval],
        questions: &[PendingQuestion],
    ) {
        while let Some(child) = self.view.first_child() {
            self.view.remove(&child);
        }
        self.countdowns.borrow_mut().clear();

        let show_empty = draft_mode || (messages.is_empty() && approvals.is_empty() && questions.is_empty());
        if show_empty {
            self.view.append(&self.empty_state(draft_mode, scope_label));
            return;
        }

        if !draft_mode && !self.ctx.store.no_more_history() {
            let load_more = gtk4::Button::with_label(if self.ctx.store.is_loading_older() {
                "正在加载更早消息…"
            } else {
                "加载更早的消息"
            });
            load_more.add_css_class("flat");
            load_more.set_halign(Align::Center);
            load_more.set_sensitive(!self.ctx.store.is_loading_older());
            let on_load_older = self.callbacks.on_load_older.clone();
            load_more.connect_clicked(move |_| on_load_older());
            self.view.append(&load_more);
        }

        for message in messages {
            let widget = match message.role {
                MessageRole::User => self.user_bubble(message),
                MessageRole::Assistant => self.assistant_bubble(message),
                MessageRole::Tool => self.tool_row(message),
            };
            self.view.append(&widget);
        }
        for approval in approvals {
            self.view.append(&self.approval_card(approval));
        }
        for question in questions {
            self.view.append(&self.question_card(question));
        }

        let adjustment = self.root.vadjustment();
        glib::idle_add_local_once(move || {
            let target = (adjustment.upper() - adjustment.page_size()).max(0.0);
            adjustment.set_value(target);
        });
    }

    /// Per-tick countdown refresh; touches labels only, never rebuilds cards.
    pub fn tick(&self) {
        let now = Instant::now();
        for countdown in self.countdowns.borrow().iter() {
            if countdown.deadline > now {
                let remaining = (countdown.deadline - now).as_secs().max(1);
                countdown
                    .label
                    .set_text(&format!("{}剩余 {remaining} 秒", countdown.prefix));
            } else {
                countdown.label.set_text(&countdown.expired_text);
            }
        }
    }

    fn empty_state(&self, draft_mode: bool, scope_label: &str) -> gtk4::Widget {
        let box_ = gtk4::Box::new(Orientation::Vertical, 8);
        box_.set_halign(Align::Center);
        box_.set_valign(Align::Center);
        box_.set_vexpand(true);
        box_.set_margin_top(80);
        let title = if draft_mode {
            format!("在「{scope_label}」中开始新对话")
        } else {
            "还没有消息".to_string()
        };
        let title_label = gtk4::Label::new(Some(&title));
        title_label.add_css_class("empty-state");
        title_label.set_wrap(true);
        title_label.set_justify(gtk4::Justification::Center);
        let hint = gtk4::Label::new(Some(
            "输入问题后按 Ctrl+Enter 发送 · @ 引用材料 · / 使用命令与技能",
        ));
        hint.add_css_class("dim-label");
        hint.set_wrap(true);
        hint.set_justify(gtk4::Justification::Center);
        box_.append(&title_label);
        box_.append(&hint);
        box_.upcast()
    }

    // MARK: - User bubble

    fn user_bubble(&self, message: &CopilotMessage) -> gtk4::Widget {
        let parsed = Transcript::user_bubble(&message.id, &message.content);
        let bubble = gtk4::Box::new(Orientation::Vertical, 4);
        bubble.add_css_class("bubble-user");
        bubble.set_halign(Align::End);
        bubble.set_margin_start(120);

        let mut meta_parts: Vec<String> = Vec::new();
        for reference in &parsed.refs {
            let kind = if reference.is_folder { "目录" } else { "文件" };
            meta_parts.push(format!("引用{kind}：{}", reference.name));
        }
        if let Some(quote) = &parsed.quote {
            meta_parts.push(format!(
                "选段：{}（{}）",
                truncate_chars(&quote.text.replace('\n', " "), 60),
                quote.name
            ));
        }
        if let Some(page_hint) = parsed.page_hint.as_deref().filter(|value| !value.is_empty()) {
            meta_parts.push(format!("当前页面：{page_hint}"));
        }
        if let Some(biz_hint) = &parsed.biz_hint {
            meta_parts.push(format!("当前业务：{}", biz_hint.title));
        }
        let attachments: Vec<String> = if parsed.attachment_names.is_empty() {
            message.attachment_names.clone()
        } else {
            parsed.attachment_names.clone()
        };
        if !attachments.is_empty() {
            meta_parts.push(format!("附件：{}", attachments.join("、")));
        }
        if !meta_parts.is_empty() {
            let meta = gtk4::Label::new(Some(&meta_parts.join("\n")));
            meta.add_css_class("dim-label");
            meta.set_wrap(true);
            meta.set_xalign(1.0);
            meta.set_max_width_chars(70);
            bubble.append(&meta);
        }

        let body_text = if parsed.content.is_empty() {
            "（空消息）".to_string()
        } else {
            parsed.content.clone()
        };
        let body = gtk4::Label::new(Some(&body_text));
        body.set_wrap(true);
        body.set_selectable(true);
        body.set_xalign(0.0);
        body.set_halign(Align::Fill);
        body.set_max_width_chars(70);
        bubble.append(&body);

        self.attach_message_menu(&bubble, message);
        bubble.upcast()
    }

    // MARK: - Assistant bubble

    fn assistant_bubble(&self, message: &CopilotMessage) -> gtk4::Widget {
        let bubble = gtk4::Box::new(Orientation::Vertical, 6);
        bubble.add_css_class("bubble-assistant");
        bubble.set_halign(Align::Start);
        bubble.set_margin_end(80);
        bubble.set_hexpand(true);

        let mut header_parts: Vec<String> = Vec::new();
        if let Some(agent) = message.agent_kind.as_deref().filter(|value| !value.is_empty()) {
            header_parts.push(agent.to_string());
        }
        if let Some(model) = message.model.as_deref().filter(|value| !value.is_empty()) {
            header_parts.push(model.to_string());
        }
        if !header_parts.is_empty() {
            let header = gtk4::Label::new(Some(&header_parts.join(" · ")));
            header.add_css_class("dim-label");
            header.set_xalign(0.0);
            bubble.append(&header);
        }

        if !message.thinking.is_empty() || message.streaming {
            if !message.thinking.is_empty() {
                let key = format!("thinking:{}", message.id);
                let thinking_label = gtk4::Label::new(Some(&message.thinking));
                thinking_label.add_css_class("thinking-text");
                thinking_label.set_wrap(true);
                thinking_label.set_selectable(true);
                thinking_label.set_xalign(0.0);
                thinking_label.set_max_width_chars(80);
                let expander = gtk4::Expander::new(Some("思考过程"));
                expander.set_child(Some(&thinking_label));
                expander.set_expanded(self.expanded.borrow().contains(&key));
                {
                    let expanded = self.expanded.clone();
                    let key = key.clone();
                    expander.connect_expanded_notify(move |expander| {
                        if expander.is_expanded() {
                            expanded.borrow_mut().insert(key.clone());
                        } else {
                            expanded.borrow_mut().remove(&key);
                        }
                    });
                }
                bubble.append(&expander);
            }
        }

        let content_box = gtk4::Box::new(Orientation::Vertical, 4);
        if message.content.is_empty() {
            let placeholder = if message.streaming { "…" } else { "（无回复内容）" };
            let label = gtk4::Label::new(Some(placeholder));
            label.add_css_class("dim-label");
            label.set_xalign(0.0);
            content_box.append(&label);
        } else if !message.citations.is_empty() {
            let known: HashSet<i32> = message.citations.iter().map(|c| c.cite_no).collect();
            let markup = citation_markup(&message.content, &known);
            let label = gtk4::Label::new(None);
            label.set_markup(&markup);
            label.set_wrap(true);
            label.set_selectable(true);
            label.set_xalign(0.0);
            label.set_halign(Align::Fill);
            label.set_max_width_chars(80);
            {
                let citations = message.citations.clone();
                label.connect_activate_link(move |widget, uri| {
                    let cite_no = uri
                        .strip_prefix("fachuan-citation://cite/")
                        .and_then(|raw| raw.parse::<i32>().ok());
                    if let Some(cite_no) = cite_no {
                        if let Some(citation) =
                            citations.iter().find(|citation| citation.cite_no == cite_no)
                        {
                            show_citation_popover(widget.upcast_ref::<gtk4::Widget>(), citation);
                        }
                    }
                    glib::Propagation::Stop
                });
            }
            content_box.append(&label);
        } else {
            let label = gtk4::Label::new(Some(&message.content));
            label.set_wrap(true);
            label.set_selectable(true);
            label.set_xalign(0.0);
            label.set_halign(Align::Fill);
            label.set_max_width_chars(80);
            content_box.append(&label);
        }
        bubble.append(&content_box);

        if !message.citations.is_empty() {
            let citation_box = gtk4::Box::new(Orientation::Vertical, 2);
            citation_box.set_margin_top(2);
            for citation in &message.citations {
                citation_box.append(&self.citation_chip(citation));
            }
            bubble.append(&citation_box);
        }

        let mut marks: Vec<String> = Vec::new();
        if message.streaming {
            marks.push("生成中…".to_string());
        }
        if message.failed {
            marks.push("失败".to_string());
        }
        if message.truncated {
            marks.push("已截断".to_string());
        }
        if let Some(reason) = message
            .finish_reason
            .as_deref()
            .filter(|value| !value.is_empty() && *value != "ok")
        {
            marks.push(format!("结束：{reason}"));
        }
        if !marks.is_empty() {
            let mark_label = gtk4::Label::new(Some(&marks.join(" · ")));
            mark_label.add_css_class("dim-label");
            mark_label.set_xalign(0.0);
            mark_label.set_wrap(true);
            bubble.append(&mark_label);
        }

        if !message.streaming {
            bubble.append(&self.assistant_actions(message));
        }
        bubble.upcast()
    }

    fn citation_chip(&self, citation: &Citation) -> gtk4::Widget {
        let label = format!(
            "[{}] {} · {}",
            citation.cite_no,
            fachuan_core::citation_view::CitationView::kind_label(&citation.kind),
            fachuan_core::citation_view::CitationView::location_note(citation.page, citation.clause.as_deref(), &citation.kind)
        );
        let button = gtk4::Button::with_label(&label);
        button.add_css_class("flat");
        button.add_css_class("chip");
        button.add_css_class("chip-cite");
        button.set_halign(Align::Start);
        button.set_tooltip_text(Some(&citation.name));
        {
            let citation = citation.clone();
            button.connect_clicked(move |button| {
                show_citation_popover(button.upcast_ref::<gtk4::Widget>(), &citation);
            });
        }
        button.upcast()
    }

    fn assistant_actions(&self, message: &CopilotMessage) -> gtk4::Widget {
        let row = gtk4::Box::new(Orientation::Horizontal, 4);
        row.set_margin_top(2);

        if let Some(server_id) = message.server_id {
            let current = message.rating.clone().unwrap_or_default();
            let up = gtk4::ToggleButton::with_label("👍");
            let down = gtk4::ToggleButton::with_label("👎");
            down.set_group(Some(&up));
            for (button, value, active) in [
                (&up, "up", current == "up"),
                (&down, "down", current == "down"),
            ] {
                button.add_css_class("flat");
                button.set_tooltip_text(Some(if value == "up" { "有帮助" } else { "没帮助" }));
                button.set_active(active);
                let on_rate = self.callbacks.on_rate.clone();
                let value = value.to_string();
                button.connect_clicked(move |button| {
                    let next = if button.is_active() { value.as_str() } else { "none" };
                    on_rate(server_id, if next == "up" { "up" } else if next == "down" { "down" } else { "none" });
                });
                row.append(button);
            }
        }

        let menu_button = gtk4::MenuButton::new();
        menu_button.set_icon_name("view-more-symbolic");
        menu_button.add_css_class("flat");
        menu_button.set_tooltip_text(Some("回答操作"));
        let popover = gtk4::Popover::new();
        let menu = gtk4::Box::new(Orientation::Vertical, 2);
        menu.set_margin_top(6);
        menu.set_margin_bottom(6);
        menu.set_margin_start(6);
        menu.set_margin_end(6);

        let mut items: Vec<(String, Box<dyn Fn()>)> = Vec::new();
        items.push((
            "重新生成".to_string(),
            {
                let on_regenerate = self.callbacks.on_regenerate.clone();
                let message = message.clone();
                let popover = popover.clone();
                Box::new(move || {
                    popover.popdown();
                    on_regenerate(message.clone());
                })
            },
        ));
        let can_continue = message
            .finish_reason
            .as_deref()
            .map(|reason| matches!(reason, "cancelled" | "truncated" | "length" | "max_tokens"))
            .unwrap_or(false)
            || !message.content.trim().is_empty();
        if can_continue {
            items.push((
                "继续写".to_string(),
                {
                    let on_continue = self.callbacks.on_continue.clone();
                    let message = message.clone();
                    let popover = popover.clone();
                    Box::new(move || {
                        popover.popdown();
                        on_continue(message.clone());
                    })
                },
            ));
        }
        items.push((
            "复制".to_string(),
            {
                let text = message.content.clone();
                let on_notice = self.callbacks.on_notice.clone();
                let popover = popover.clone();
                Box::new(move || {
                    popover.popdown();
                    copy_to_clipboard(&text);
                    on_notice("已复制回答".to_string());
                })
            },
        ));
        items.push((
            "取回到草稿".to_string(),
            {
                let on_edit = self.callbacks.on_edit_resend.clone();
                let message = message.clone();
                let popover = popover.clone();
                Box::new(move || {
                    popover.popdown();
                    on_edit(message.clone());
                })
            },
        ));
        items.push((
            "复制到新会话".to_string(),
            {
                let on_new = self.callbacks.on_copy_new_session.clone();
                let message = message.clone();
                let popover = popover.clone();
                Box::new(move || {
                    popover.popdown();
                    on_new(message.clone());
                })
            },
        ));
        for (label, action) in items {
            let button = gtk4::Button::with_label(&label);
            button.add_css_class("flat");
            button.set_halign(Align::Fill);
            if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
                inner.set_xalign(0.0);
            }
            button.connect_clicked(move |_| action());
            menu.append(&button);
        }
        popover.set_child(Some(&menu));
        menu_button.set_popover(Some(&popover));
        row.append(&menu_button);

        row.upcast()
    }

    /// Right-click context menu on a user bubble: 复制 / 编辑后另发 / 复制到新会话.
    fn attach_message_menu(&self, bubble: &gtk4::Box, message: &CopilotMessage) {
        let on_edit = self.callbacks.on_edit_resend.clone();
        let on_new = self.callbacks.on_copy_new_session.clone();
        let on_notice = self.callbacks.on_notice.clone();
        let message = message.clone();
        let widget = bubble.clone().upcast::<gtk4::Widget>();
        let click = gtk4::GestureClick::new();
        click.set_button(3);
        click.connect_pressed(move |_, _, x, y| {
            let text = message.content.clone();
            let items: Vec<(String, Box<dyn Fn()>)> = vec![
                (
                    "复制".to_string(),
                    {
                        let text = text.clone();
                        let on_notice = on_notice.clone();
                        Box::new(move || {
                            copy_to_clipboard(&text);
                            on_notice("已复制消息".to_string());
                        })
                    },
                ),
                (
                    "编辑后另发".to_string(),
                    {
                        let on_edit = on_edit.clone();
                        let message = message.clone();
                        Box::new(move || on_edit(message.clone()))
                    },
                ),
                (
                    "复制到新会话".to_string(),
                    {
                        let on_new = on_new.clone();
                        let message = message.clone();
                        Box::new(move || on_new(message.clone()))
                    },
                ),
            ];
            popup_menu_at(&widget, items, x, y);
        });
        bubble.add_controller(click);
    }

    // MARK: - Tool row

    fn tool_row(&self, message: &CopilotMessage) -> gtk4::Widget {
        let state = fachuan_core::tool_view::ToolView::state(message);
        let (state_text, tone) = fachuan_core::tool_view::ToolView::label(state);
        let short_name = fachuan_core::tool_view::ToolView::short_name(message.tool_name.as_deref());

        let row = gtk4::Box::new(Orientation::Vertical, 4);
        row.add_css_class("bubble-tool");
        row.set_halign(Align::Start);
        row.set_margin_end(60);

        let header = gtk4::Box::new(Orientation::Horizontal, 6);
        let name_label = gtk4::Label::new(Some(&short_name));
        name_label.add_css_class("heading");
        header.append(&name_label);
        let state_label = gtk4::Label::new(Some(state_text));
        state_label.add_css_class("chip");
        state_label.add_css_class(tone_css(tone));
        header.append(&state_label);

        let redacted = fachuan_core::tool_redaction::ToolRedaction::redact_args(message.tool_args.as_ref().unwrap_or(&serde_json::Value::Null));
        if let Some(summary) = fachuan_core::tool_view::ToolView::args_summary(Some(&redacted)) {
            let summary_label = gtk4::Label::new(Some(&summary));
            summary_label.add_css_class("dim-label");
            summary_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
            summary_label.set_max_width_chars(40);
            header.append(&summary_label);
        }
        if let Some(duration) = fachuan_core::tool_view::ToolView::duration_text(message) {
            let duration_label = gtk4::Label::new(Some(&duration));
            duration_label.add_css_class("dim-label");
            header.append(&duration_label);
        }
        row.append(&header);

        if matches!(state, ToolState::Running | ToolState::Paused) {
            if let Some(tool_call_id) = message.tool_call_id.clone().filter(|id| !id.is_empty()) {
                let cancel = gtk4::Button::with_label("取消工具");
                cancel.add_css_class("flat");
                cancel.add_css_class("destructive-action");
                let on_cancel = self.callbacks.on_cancel_tool.clone();
                cancel.connect_clicked(move |_| on_cancel(tool_call_id.clone()));
                let action_row = gtk4::Box::new(Orientation::Horizontal, 4);
                action_row.append(&cancel);
                row.append(&action_row);
            }
        }

        // Rewrite diff is shown inline so parameter changes are visible at a glance.
        if let Some(rewrite) = fachuan_core::diff_model::DiffModel::rewrite_args(message.tool_args.as_ref()) {
            if let Some(caption) = fachuan_core::tool_view::ToolView::rewrite_outcome(message).map(|o| o.caption()) {
                let caption_label = gtk4::Label::new(Some(&caption));
                caption_label.add_css_class("dim-label");
                caption_label.set_xalign(0.0);
                caption_label.set_wrap(true);
                row.append(&caption_label);
            }
            let diff = fachuan_core::diff_model::DiffModel::lines(&rewrite.original, &rewrite.replacement);
            if !diff.is_empty() {
                let diff_box = gtk4::Box::new(Orientation::Vertical, 0);
                for line in diff.iter().take(200) {
                    let (prefix, css) = match line.kind {
                        fachuan_core::diff_model::DiffLineKind::Equal => ("  ", "diff-eq"),
                        fachuan_core::diff_model::DiffLineKind::Insert => ("+ ", "diff-add"),
                        fachuan_core::diff_model::DiffLineKind::Delete => ("- ", "diff-del"),
                    };
                    let label = gtk4::Label::new(Some(&format!("{prefix}{}", line.text)));
                    label.add_css_class(css);
                    label.set_xalign(0.0);
                    label.set_selectable(true);
                    label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
                    label.set_max_width_chars(80);
                    diff_box.append(&label);
                }
                row.append(&diff_box);
            }
        }

        let output = fachuan_core::tool_content::ToolContent::format(Some(&message.content));
        if !output.trim().is_empty() {
            let key = format!("tool:{}", message.id);
            let output_label = gtk4::Label::new(Some(&output));
            output_label.add_css_class("code-label");
            output_label.set_xalign(0.0);
            output_label.set_yalign(0.0);
            output_label.set_wrap(true);
            output_label.set_selectable(true);
            output_label.set_max_width_chars(90);
            let scroll = gtk4::ScrolledWindow::new();
            scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
            scroll.set_max_content_height(280);
            scroll.set_propagate_natural_height(true);
            scroll.set_child(Some(&output_label));
            let expander = gtk4::Expander::new(Some("工具输出"));
            expander.set_child(Some(&scroll));
            expander.set_expanded(self.expanded.borrow().contains(&key));
            {
                let expanded = self.expanded.clone();
                let key = key.clone();
                expander.connect_expanded_notify(move |expander| {
                    if expander.is_expanded() {
                        expanded.borrow_mut().insert(key.clone());
                    } else {
                        expanded.borrow_mut().remove(&key);
                    }
                });
            }
            row.append(&expander);
        }

        row.upcast()
    }

    // MARK: - Approval card

    fn approval_card(&self, approval: &PendingApproval) -> gtk4::Widget {
        let card = gtk4::Box::new(Orientation::Vertical, 6);
        card.add_css_class("bubble-card-pending");
        card.set_halign(Align::Fill);
        card.set_margin_end(40);

        let header = gtk4::Box::new(Orientation::Horizontal, 6);
        let tool_label = gtk4::Label::new(Some(if approval.tool_name.is_empty() {
            "工具审批"
        } else {
            approval.tool_name.as_str()
        }));
        tool_label.add_css_class("heading");
        tool_label.set_xalign(0.0);
        header.append(&tool_label);
        let risk = approval.risk_level.as_deref().unwrap_or("");
        if !risk.is_empty() {
            let risk_label = gtk4::Label::new(Some(&format!("风险：{risk}")));
            risk_label.add_css_class("chip");
            risk_label.add_css_class(match risk.to_lowercase().as_str() {
                "high" | "critical" | "danger" => "chip-error",
                _ => "chip-warn",
            });
            header.append(&risk_label);
        }
        if let Some(agent) = approval.agent.as_deref().filter(|value| !value.is_empty()) {
            let agent_label = gtk4::Label::new(Some(agent));
            agent_label.add_css_class("dim-label");
            header.append(&agent_label);
        }
        let spacer = gtk4::Label::new(None);
        spacer.set_hexpand(true);
        header.append(&spacer);
        let open_window = gtk4::Button::with_label("独立窗口");
        open_window.add_css_class("flat");
        {
            let on_open = self.callbacks.on_open_approval_window.clone();
            let approval = approval.clone();
            open_window.connect_clicked(move |_| on_open(approval.clone()));
        }
        header.append(&open_window);
        card.append(&header);

        if approval.waiter_dead {
            let note = gtk4::Label::new(Some("等待者已断开，本次审批可能已失效；仍可提交，以服务端回执为准。"));
            note.add_css_class("tone-error");
            note.set_wrap(true);
            note.set_xalign(0.0);
            card.append(&note);
        }
        if !approval.message.is_empty() {
            let message = gtk4::Label::new(Some(&approval.message));
            message.set_wrap(true);
            message.set_selectable(true);
            message.set_xalign(0.0);
            card.append(&message);
        }

        let redacted = fachuan_core::tool_redaction::ToolRedaction::redact_args(&approval.tool_args);
        if let Some(summary) = fachuan_core::tool_view::ToolView::args_summary(Some(&redacted)) {
            let summary_label = gtk4::Label::new(Some(&format!("对象/动作：{summary}")));
            summary_label.add_css_class("dim-label");
            summary_label.set_xalign(0.0);
            summary_label.set_wrap(true);
            card.append(&summary_label);
        }
        let pretty = serde_json::to_string_pretty(&redacted)
            .unwrap_or_else(|_| redacted.to_string());
        let pretty = truncate_chars(&pretty, 2000);
        let args_label = gtk4::Label::new(Some(&pretty));
        args_label.add_css_class("code-label");
        args_label.set_xalign(0.0);
        args_label.set_yalign(0.0);
        args_label.set_wrap(true);
        args_label.set_selectable(true);
        args_label.set_max_width_chars(90);
        let args_scroll = gtk4::ScrolledWindow::new();
        args_scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        args_scroll.set_max_content_height(200);
        args_scroll.set_propagate_natural_height(true);
        args_scroll.set_child(Some(&args_label));
        card.append(&args_scroll);

        let reason_entry = gtk4::Entry::new();
        reason_entry.set_placeholder_text(Some("拒绝理由（可选）"));
        reason_entry.set_hexpand(true);
        card.append(&reason_entry);

        let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
        button_row.set_halign(Align::End);
        let deny_button = gtk4::Button::with_label("拒绝");
        deny_button.add_css_class("destructive-action");
        let approve_button = gtk4::Button::with_label("同意");
        approve_button.add_css_class("suggested-action");
        button_row.append(&deny_button);
        button_row.append(&approve_button);
        card.append(&button_row);

        {
            let on_approve = self.callbacks.on_approve.clone();
            let approval_id = approval.approval_id.clone();
            let reason_entry = reason_entry.clone();
            deny_button.connect_clicked(move |button| {
                let reason = reason_entry.text().trim().to_string();
                button.set_sensitive(false);
                on_approve(approval_id.clone(), false, reason);
            });
        }
        {
            let on_approve = self.callbacks.on_approve.clone();
            let approval_id = approval.approval_id.clone();
            let reason_entry = reason_entry.clone();
            let card_widget = card.clone().upcast::<gtk4::Widget>();
            let needs_second = approval.needs_second_confirmation;
            let tool_name = approval.tool_name.clone();
            approve_button.connect_clicked(move |button| {
                let reason = reason_entry.text().trim().to_string();
                if needs_second {
                    let on_approve = on_approve.clone();
                    let approval_id = approval_id.clone();
                    let tool_name = tool_name.clone();
                    let card_widget = card_widget.clone();
                    crate::dialogs::confirm_dialog(
                        widget_root(&card_widget),
                        "需要二次确认",
                        &format!("确定同意执行「{tool_name}」？该操作需要二次确认。"),
                        "确认同意",
                        move || on_approve(approval_id.clone(), true, reason.clone()),
                    );
                } else {
                    button.set_sensitive(false);
                    on_approve(approval_id.clone(), true, reason);
                }
            });
        }
        card.upcast()
    }

    // MARK: - Question card

    fn question_card(&self, pending: &PendingQuestion) -> gtk4::Widget {
        let card = gtk4::Box::new(Orientation::Vertical, 8);
        card.add_css_class("bubble-card-pending");
        card.set_halign(Align::Fill);
        card.set_margin_end(40);

        let header = gtk4::Box::new(Orientation::Horizontal, 6);
        let title = gtk4::Label::new(Some("需要确认"));
        title.add_css_class("heading");
        title.set_xalign(0.0);
        header.append(&title);
        if let Some(agent) = pending.agent_kind.as_deref().filter(|value| !value.is_empty()) {
            let agent_label = gtk4::Label::new(Some(agent));
            agent_label.add_css_class("dim-label");
            header.append(&agent_label);
        }
        let spacer = gtk4::Label::new(None);
        spacer.set_hexpand(true);
        header.append(&spacer);
        if let Some(timeout) = pending.timeout_seconds.filter(|value| *value > 0.0) {
            let first_seen = self
                .question_first_seen
                .borrow_mut()
                .entry(pending.question_id.clone())
                .or_insert_with(Instant::now)
                .to_owned();
            let deadline = first_seen + Duration::from_secs_f64(timeout);
            let countdown_label = gtk4::Label::new(None);
            countdown_label.add_css_class("dim-label");
            header.append(&countdown_label);
            self.countdowns.borrow_mut().push(Countdown {
                deadline,
                label: countdown_label,
                prefix: String::new(),
                expired_text: "已超时，仍可补答".to_string(),
            });
        }
        let open_window = gtk4::Button::with_label("独立窗口");
        open_window.add_css_class("flat");
        {
            let on_open = self.callbacks.on_open_question_window.clone();
            let pending = pending.clone();
            open_window.connect_clicked(move |_| on_open(pending.clone()));
        }
        header.append(&open_window);
        card.append(&header);

        let mut widgets: Vec<QuestionWidgets> = Vec::new();
        for spec in &pending.questions {
            let block = gtk4::Box::new(Orientation::Vertical, 4);
            let question_label = gtk4::Label::new(Some(&spec.question));
            question_label.set_wrap(true);
            question_label.set_selectable(true);
            question_label.set_xalign(0.0);
            block.append(&question_label);
            if let Some(context) = spec.context.as_deref().filter(|value| !value.is_empty()) {
                let context_label = gtk4::Label::new(Some(context));
                context_label.add_css_class("dim-label");
                context_label.set_wrap(true);
                context_label.set_selectable(true);
                context_label.set_xalign(0.0);
                block.append(&context_label);
            }
            let mut options: Vec<(String, gtk4::CheckButton)> = Vec::new();
            let mut group_anchor: Option<gtk4::CheckButton> = None;
            for option in &spec.options {
                let label = if option.label.is_empty() {
                    option.description.clone().unwrap_or_default()
                } else {
                    option.label.clone()
                };
                let check = gtk4::CheckButton::with_label(&label);
                if let Some(description) =
                    option.description.as_deref().filter(|value| !value.is_empty())
                {
                    check.set_tooltip_text(Some(description));
                }
                if !spec.allow_multiple {
                    match &group_anchor {
                        Some(anchor) => check.set_group(Some(anchor)),
                        None => group_anchor = Some(check.clone()),
                    }
                }
                block.append(&check);
                options.push((option.label.clone(), check));
            }
            let freeform = if spec.allow_freeform {
                let entry = gtk4::Entry::new();
                entry.set_placeholder_text(Some("自由输入"));
                entry.set_hexpand(true);
                block.append(&entry);
                Some(entry)
            } else {
                None
            };
            let comment = if spec.allow_comment {
                let entry = gtk4::Entry::new();
                entry.set_placeholder_text(Some("备注（可选）"));
                entry.set_hexpand(true);
                block.append(&entry);
                Some(entry)
            } else {
                None
            };
            card.append(&block);
            widgets.push(QuestionWidgets {
                spec: spec.clone(),
                options,
                freeform,
                comment,
            });
        }

        let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
        button_row.set_halign(Align::End);
        let skip_button = gtk4::Button::with_label("跳过");
        let submit_button = gtk4::Button::with_label("提交");
        submit_button.add_css_class("suggested-action");
        button_row.append(&skip_button);
        button_row.append(&submit_button);
        card.append(&button_row);

        let widgets = Rc::new(widgets);
        let question_id = pending.question_id.clone();
        {
            let on_answer = self.callbacks.on_answer.clone();
            let question_id = question_id.clone();
            skip_button.connect_clicked(move |button| {
                button.set_sensitive(false);
                on_answer(question_id.clone(), Vec::new(), true);
            });
        }
        {
            let on_answer = self.callbacks.on_answer.clone();
            let question_id = question_id.clone();
            let widgets = widgets.clone();
            submit_button.connect_clicked(move |button| {
                let mut answers: Vec<QuestionAnswerItem> = Vec::with_capacity(widgets.len());
                for question in widgets.iter() {
                    let selections = question
                        .options
                        .iter()
                        .filter(|(_, check)| check.is_active())
                        .map(|(label, _)| label.clone())
                        .collect::<Vec<_>>();
                    let text = question
                        .freeform
                        .as_ref()
                        .map(|entry| entry.text().trim().to_string())
                        .unwrap_or_default();
                    let comment = if question.spec.allow_comment {
                        question
                            .comment
                            .as_ref()
                            .map(|entry| entry.text().trim().to_string())
                            .unwrap_or_default()
                    } else {
                        String::new()
                    };
                    answers.push(QuestionAnswerItem {
                        id: question.spec.id.clone(),
                        selections,
                        text,
                        comment,
                    });
                }
                button.set_sensitive(false);
                on_answer(question_id.clone(), answers, false);
            });
        }
        card.upcast()
    }
}

// MARK: - Helpers

fn build_digest(
    draft_mode: bool,
    scope_label: &str,
    active: &Option<String>,
    messages: &[CopilotMessage],
    approvals: &[PendingApproval],
    questions: &[PendingQuestion],
) -> String {
    let mut out = String::new();
    out.push_str(if draft_mode { "draft|" } else { "chat|" });
    out.push_str(scope_label);
    out.push('|');
    out.push_str(active.as_deref().unwrap_or(""));
    for message in messages {
        out.push_str(&format!(
            "|{}:{}:{}:{}:{}:{}:{}:{}:{}:{}:{}:{}",
            message.id,
            message.content.len(),
            message.thinking.len(),
            message.streaming,
            message.failed,
            message.truncated,
            message.rating.as_deref().unwrap_or(""),
            message.finish_reason.as_deref().unwrap_or(""),
            message.tool_state.map(|state| format!("{state:?}")).unwrap_or_default(),
            message.tool_ended_at.is_some(),
            message.citations.len(),
            message.server_id.unwrap_or(0),
        ));
    }
    for approval in approvals {
        out.push_str(&format!(
            "|ap:{}:{}:{}:{}",
            approval.approval_id, approval.tool_name, approval.waiter_dead, approval.risk_level.as_deref().unwrap_or("")
        ));
    }
    for question in questions {
        out.push_str(&format!("|q:{}:{}", question.question_id, question.questions.len()));
    }
    out
}

fn escape_markup(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            other => out.push(other),
        }
    }
    out
}

/// Escape message text and turn known `[Kn]` citations into clickable links.
fn citation_markup(text: &str, known: &HashSet<i32>) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len() + 16);
    let mut index = 0usize;
    while index < chars.len() {
        if chars[index] == '[' && index + 2 < chars.len() && (chars[index + 1] == 'K' || chars[index + 1] == 'k') {
            let mut end = index + 2;
            let mut number = String::new();
            while end < chars.len() && chars[end].is_ascii_digit() && number.len() < 3 {
                number.push(chars[end]);
                end += 1;
            }
            if !number.is_empty()
                && end < chars.len()
                && chars[end] == ']'
                && number.parse::<i32>().map(|value| known.contains(&value)).unwrap_or(false)
            {
                let marker: String = chars[index..=end].iter().collect();
                out.push_str(&format!(
                    "<a href=\"fachuan-citation://cite/{number}\">{}</a>",
                    escape_markup(&marker)
                ));
                index = end + 1;
                continue;
            }
        }
        let mut single = String::new();
        single.push(chars[index]);
        out.push_str(&escape_markup(&single));
        index += 1;
    }
    out
}

fn show_citation_popover(anchor: &gtk4::Widget, citation: &Citation) {
    let popover = gtk4::Popover::new();
    popover.set_has_arrow(true);
    let content = gtk4::Box::new(Orientation::Vertical, 4);
    content.set_margin_top(8);
    content.set_margin_bottom(8);
    content.set_margin_start(8);
    content.set_margin_end(8);
    content.set_size_request(320, -1);

    let header = gtk4::Label::new(Some(&citation_headline(citation)));
    header.add_css_class("heading");
    header.set_wrap(true);
    header.set_xalign(0.0);
    content.append(&header);
    if let Some(text) = citation.text.as_deref().filter(|value| !value.trim().is_empty()) {
        let body = gtk4::Label::new(Some(&truncate_chars(text, 400)));
        body.set_wrap(true);
        body.set_selectable(true);
        body.set_xalign(0.0);
        body.set_max_width_chars(50);
        content.append(&body);
    }
    if let Some(keywords) = citation.keywords.as_ref().filter(|list| !list.is_empty()) {
        let keyword_label = gtk4::Label::new(Some(&format!("关键词：{}", keywords.join("、"))));
        keyword_label.add_css_class("dim-label");
        keyword_label.set_wrap(true);
        keyword_label.set_xalign(0.0);
        content.append(&keyword_label);
    }
    if let Some(page) = citation.page {
        let page_label = gtk4::Label::new(Some(&format!("页：{page}")));
        page_label.add_css_class("dim-label");
        page_label.set_xalign(0.0);
        content.append(&page_label);
    }
    popover.set_child(Some(&content));
    popover.set_parent(anchor);
    popover.connect_closed(|popover| popover.unparent());
    popover.popup();
}

fn copy_to_clipboard(text: &str) {
    if let Some(display) = gtk4::gdk::Display::default() {
        display.clipboard().set_text(text);
    }
}

/// Popup a button menu anchored to `widget` at (x, y).
pub fn popup_menu_at(
    widget: &gtk4::Widget,
    items: Vec<(String, Box<dyn Fn()>)>,
    x: f64,
    y: f64,
) {
    let popover = gtk4::Popover::new();
    let menu = gtk4::Box::new(Orientation::Vertical, 2);
    menu.set_margin_top(6);
    menu.set_margin_bottom(6);
    menu.set_margin_start(6);
    menu.set_margin_end(6);
    for (label, action) in items {
        let button = gtk4::Button::with_label(&label);
        button.add_css_class("flat");
        button.set_halign(Align::Fill);
        if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
            inner.set_xalign(0.0);
        }
        let popover_ref = popover.clone();
        button.connect_clicked(move |_| {
            popover_ref.popdown();
            action();
        });
        menu.append(&button);
    }
    popover.set_child(Some(&menu));
    popover.set_parent(widget);
    popover.set_pointing_to(Some(&gtk4::gdk::Rectangle::new(x as i32, y as i32, 1, 1)));
    popover.connect_closed(|popover| popover.unparent());
    popover.popup();
}

/// Walk up to the toplevel window for transient dialogs.
fn widget_root(widget: &gtk4::Widget) -> Option<gtk4::Window> {
    widget.root().and_downcast::<gtk4::Window>()
}

fn tone_css(tone: fachuan_core::tool_view::ToolStateTone) -> &'static str {
    match tone {
        fachuan_core::tool_view::ToolStateTone::Muted => "tone-muted",
        fachuan_core::tool_view::ToolStateTone::Ok => "tone-ok",
        fachuan_core::tool_view::ToolStateTone::Warn => "tone-warn",
        fachuan_core::tool_view::ToolStateTone::Error => "tone-error",
    }
}

fn citation_headline(citation: &Citation) -> String {
    let kind = fachuan_core::citation_view::CitationView::kind_label(&citation.kind);
    let location = fachuan_core::citation_view::CitationView::location_note(citation.page, citation.clause.as_deref(), &citation.kind);
    format!("[{kind}] {} · {location}", citation.name)
}

fn truncate_chars(text: &str, max: usize) -> String {
    if text.chars().count() <= max {
        text.to_string()
    } else {
        let mut out: String = text.chars().take(max).collect();
        out.push('…');
        out
    }
}
