//! Message list: incremental per-message updates (no full tree teardown during
//! streaming), full block + inline Markdown rendering, PIT-007 smooth streaming
//! pacing, smart stick-to-bottom scrolling with floating jump button, tool rows
//! (redaction + rewrite diff), and inline approval / question cards.

use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::rc::Rc;
use std::sync::Arc;
use std::time::{Duration, Instant};

use fachuan_core::device_tool::{LocalDeviceToolScope, PendingDeviceToolCall};
use fachuan_core::markdown::{
    first_changed_block, inline_to_pango_markup, is_safe_link_href, parse_blocks, table_to_tsv,
    MarkdownBlock,
};
use fachuan_core::{
    smooth_stream, Citation, CopilotMessage, MessageRole, PendingApproval, PendingQuestion,
    QuestionAnswerItem, QuestionSpec, ToolState, Transcript,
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
    /// 本机白名单工具确认条的决定：`(call_id, allow)`，壳层转
    /// `store.resolve_device_tool_call`（拒绝 = 回执 `denied`，允许 = 在授权目录内执行）。
    pub on_resolve_device_tool: Rc<dyn Fn(String, bool)>,
    pub on_rate: Rc<dyn Fn(i64, &'static str)>,
    pub on_load_older: Rc<dyn Fn()>,
    pub on_notice: Rc<dyn Fn(String)>,
    pub on_open_approval_window: Rc<dyn Fn(PendingApproval)>,
    pub on_open_question_window: Rc<dyn Fn(PendingQuestion)>,
    /// 空态快捷卡点击（参数为要插入/发送的提示词，对齐 Apple `quickPrompt`，UX-251）。
    pub on_quick_prompt: Rc<dyn Fn(String)>,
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

/// Live widget handles for a streaming assistant bubble so incoming SSE deltas
/// update only this single bubble in-place without touching earlier messages.
struct AssistantLiveHandles {
    thinking_box: gtk4::Box,
    thinking_label: gtk4::Label,
    thinking_expander: gtk4::Expander,
    content_box: gtk4::Box,
    citations_box: gtk4::Box,
    marks_label: gtk4::Label,
    actions_box: gtk4::Box,
    rendered_text: RefCell<String>,
    /// 上一次渲染出的块序列，供块级增量渲染计算可复用前缀（UX-113）。
    rendered_blocks: RefCell<Vec<MarkdownBlock>>,
    target_text: RefCell<String>,
    rendered_thinking: RefCell<String>,
    citations: RefCell<Vec<Citation>>,
    streaming: Cell<bool>,
}

struct RenderedRow {
    id: String,
    digest: String,
    widget: gtk4::Widget,
    live: Option<Rc<AssistantLiveHandles>>,
}

struct RenderedPending {
    key: String,
    digest: String,
}

pub struct MessageList {
    pub root: gtk4::Overlay,
    scroll: gtk4::ScrolledWindow,
    load_more_holder: gtk4::Box,
    messages_box: gtk4::Box,
    pending_box: gtk4::Box,
    empty_holder: gtk4::Box,
    jump_button: gtk4::Button,
    ctx: Arc<AppContext>,
    callbacks: MessageCallbacks,
    context_key: RefCell<String>,
    /// 空态占位当前是「加载历史」还是「空态」（切两者时要重建 empty_holder，UX-252）。
    empty_mode: RefCell<String>,
    load_more_digest: RefCell<String>,
    rows: RefCell<Vec<RenderedRow>>,
    pending_rows: RefCell<Vec<RenderedPending>>,
    expanded: Rc<RefCell<HashSet<String>>>,
    question_first_seen: Rc<RefCell<HashMap<String, Instant>>>,
    countdowns: Rc<RefCell<Vec<Countdown>>>,
    countdown_timer_active: Rc<Cell<bool>>,
    smooth_timer_active: Rc<Cell<bool>>,
    active_live: Rc<RefCell<Option<Rc<AssistantLiveHandles>>>>,
    stick_to_bottom: Rc<Cell<bool>>,
    programmatic_scroll: Rc<Cell<bool>>,
}

impl MessageList {
    pub fn new(ctx: Arc<AppContext>, callbacks: MessageCallbacks) -> Self {
        let view = gtk4::Box::new(Orientation::Vertical, 10);
        view.set_valign(Align::Start);
        view.set_margin_top(12);
        view.set_margin_bottom(16);
        view.set_margin_start(16);
        view.set_margin_end(16);

        let load_more_holder = gtk4::Box::new(Orientation::Vertical, 0);
        let empty_holder = gtk4::Box::new(Orientation::Vertical, 0);
        empty_holder.set_vexpand(true);
        let messages_box = gtk4::Box::new(Orientation::Vertical, 10);
        let pending_box = gtk4::Box::new(Orientation::Vertical, 10);

        view.append(&load_more_holder);
        view.append(&empty_holder);
        view.append(&messages_box);
        view.append(&pending_box);

        let clamp = libadwaita::Clamp::new();
        clamp.set_maximum_size(840);
        clamp.set_tightening_threshold(720);
        clamp.set_child(Some(&view));

        let scroll = gtk4::ScrolledWindow::new();
        scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        scroll.set_vexpand(true);
        scroll.set_hexpand(true);
        scroll.set_child(Some(&clamp));

        let jump_button = gtk4::Button::with_label("↓ 回到底部");
        jump_button.add_css_class("suggested-action");
        jump_button.add_css_class("scroll-bottom-fab");
        jump_button.set_halign(Align::End);
        jump_button.set_valign(Align::End);
        jump_button.set_margin_end(20);
        jump_button.set_margin_bottom(14);
        jump_button.set_visible(false);

        let root = gtk4::Overlay::new();
        root.set_vexpand(true);
        root.set_hexpand(true);
        root.set_child(Some(&scroll));
        root.add_overlay(&jump_button);

        let stick_to_bottom = Rc::new(Cell::new(true));
        let programmatic_scroll = Rc::new(Cell::new(false));

        // Track user scroll position so we never force-scroll while the user
        // is reading earlier messages.
        let vadj = scroll.vadjustment();
        {
            let stick = stick_to_bottom.clone();
            let prog = programmatic_scroll.clone();
            let jump = jump_button.clone();
            vadj.connect_value_changed(move |adj| {
                if prog.get() {
                    return;
                }
                let max_val = (adj.upper() - adj.page_size()).max(0.0);
                let dist = (max_val - adj.value()).max(0.0);
                let near_bottom = dist <= 72.0;
                stick.set(near_bottom);
                jump.set_visible(!near_bottom && max_val > 120.0);
            });
        }
        {
            let stick = stick_to_bottom.clone();
            let prog = programmatic_scroll.clone();
            let jump = jump_button.clone();
            vadj.connect_upper_notify(move |adj| {
                let max_val = (adj.upper() - adj.page_size()).max(0.0);
                if stick.get() {
                    prog.set(true);
                    adj.set_value(max_val);
                    prog.set(false);
                    jump.set_visible(false);
                } else {
                    let dist = (max_val - adj.value()).max(0.0);
                    jump.set_visible(dist > 72.0 && max_val > 120.0);
                }
            });
        }
        {
            let adj = vadj.clone();
            let stick = stick_to_bottom.clone();
            let prog = programmatic_scroll.clone();
            let jump = jump_button.clone();
            jump_button.connect_clicked(move |_| {
                stick.set(true);
                let target = (adj.upper() - adj.page_size()).max(0.0);
                prog.set(true);
                adj.set_value(target);
                prog.set(false);
                jump.set_visible(false);
            });
        }

        Self {
            root,
            scroll,
            load_more_holder,
            messages_box,
            pending_box,
            empty_holder,
            jump_button,
            ctx,
            callbacks,
            context_key: RefCell::new(String::new()),
            empty_mode: RefCell::new(String::new()),
            load_more_digest: RefCell::new(String::new()),
            rows: RefCell::new(Vec::new()),
            pending_rows: RefCell::new(Vec::new()),
            expanded: Rc::new(RefCell::new(HashSet::new())),
            question_first_seen: Rc::new(RefCell::new(HashMap::new())),
            countdowns: Rc::new(RefCell::new(Vec::new())),
            countdown_timer_active: Rc::new(Cell::new(false)),
            smooth_timer_active: Rc::new(Cell::new(false)),
            active_live: Rc::new(RefCell::new(None)),
            stick_to_bottom,
            programmatic_scroll,
        }
    }

    /// Incrementally reconcile visible messages, load-older button and pending
    /// cards without destroying unchanged widgets.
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
        // 本机白名单工具（Local MCP）待确认请求：只展示当前会话的，贴在待确认区顶部。
        let device_calls: Vec<PendingDeviceToolCall> = if draft_mode {
            Vec::new()
        } else {
            store
                .device_tool_pending()
                .into_iter()
                .filter(|call| active.as_deref() == Some(call.session_id.as_str()))
                .collect()
        };
        let device_scope_name = store.device_tool_scope_name();

        // 快捷卡按 scope 分组：把 scope 也放进空态重建键，切归属时卡片跟着换（UX-251）。
        let ctx_key = format!(
            "{}|{}|{}",
            if draft_mode { "draft" } else { "chat" },
            active.as_deref().unwrap_or(""),
            scope_label
        );
        let session_switched = *self.context_key.borrow() != ctx_key;
        if session_switched {
            self.context_key.replace(ctx_key);
            self.clear_all_rows();
            self.stick_to_bottom.set(true);
            self.jump_button.set_visible(false);
        }

        let show_empty = draft_mode
            || (messages.is_empty()
                && approvals.is_empty()
                && questions.is_empty()
                && device_calls.is_empty());
        if show_empty {
            self.clear_all_rows();
            clear_box(&self.load_more_holder);
            self.load_more_digest.replace(String::new());
            // 首次选会话加载历史时显示「正在加载历史…」而不是空态（对标 Apple
            // `isLoadingHistory && messages.isEmpty`，UX-252）。此处已在 show_empty 分支内，
            // 非草稿时 messages/approvals/questions 必为空，无需再传（review/UX-252 低-4）。
            let show_loading = shows_loading_history(draft_mode, store.is_loading_history());
            let mode_key = if show_loading { "loading" } else { "empty" };
            let mode_changed = *self.empty_mode.borrow() != mode_key;
            if self.empty_holder.first_child().is_none() || session_switched || mode_changed {
                clear_box(&self.empty_holder);
                self.empty_mode.replace(mode_key.to_string());
                if show_loading {
                    self.empty_holder.append(&self.loading_history_state());
                } else {
                    self.empty_holder
                        .append(&self.empty_state(draft_mode, scope_label));
                }
            }
            self.empty_holder.set_visible(true);
            return;
        }

        // 用 get_visible()（自身标志）：is_visible() 要求祖先全可见，Bot 页不在前台时会被误判，
        // 导致空态占位没被清掉而与新消息并存（UX-227）。
        if self.empty_holder.get_visible() {
            clear_box(&self.empty_holder);
            self.empty_holder.set_visible(false);
        }

        self.refresh_load_more(draft_mode);
        self.reconcile_messages(&messages);
        self.reconcile_pending(&device_calls, &approvals, &questions, device_scope_name.as_deref());

        if session_switched {
            self.scroll_to_bottom_if_stuck();
        }
    }

    fn clear_all_rows(&self) {
        clear_box(&self.messages_box);
        clear_box(&self.pending_box);
        self.rows.borrow_mut().clear();
        self.pending_rows.borrow_mut().clear();
        self.countdowns.borrow_mut().clear();
        self.active_live.replace(None);
    }

    fn refresh_load_more(&self, draft_mode: bool) {
        let show = !draft_mode && !self.ctx.store.no_more_history();
        let loading = self.ctx.store.is_loading_older();
        let digest = format!("{show}:{loading}");
        if *self.load_more_digest.borrow() == digest {
            return;
        }
        self.load_more_digest.replace(digest);
        clear_box(&self.load_more_holder);
        if show {
            let load_more = gtk4::Button::with_label(if loading {
                "正在加载更早消息…"
            } else {
                "加载更早的消息"
            });
            load_more.add_css_class("flat");
            load_more.set_halign(Align::Center);
            load_more.set_sensitive(!loading);
            let on_load_older = self.callbacks.on_load_older.clone();
            load_more.connect_clicked(move |_| on_load_older());
            self.load_more_holder.append(&load_more);
        }
    }

    fn reconcile_messages(&self, messages: &[CopilotMessage]) {
        let mut rows = self.rows.borrow_mut();

        // Fast path: check if existing rows form a prefix with matching IDs.
        let prefix_matches = rows.len() <= messages.len()
            && rows
                .iter()
                .zip(messages.iter())
                .all(|(row, msg)| row.id == msg.id);

        if !prefix_matches {
            // Preserve scroll distance from bottom when older messages are
            // prepended at the top.
            let adj = self.scroll.vadjustment();
            let old_from_bottom = (adj.upper() - adj.value()).max(0.0);
            let was_stuck = self.stick_to_bottom.get();

            // Rebuild message list cleanly while reusing nothing stale.
            clear_box(&self.messages_box);
            rows.clear();
            self.active_live.replace(None);

            for message in messages {
                let row = self.build_message_row(message);
                self.messages_box.append(&row.widget);
                if let Some(live) = &row.live {
                    if message.streaming {
                        self.active_live.replace(Some(live.clone()));
                    }
                }
                rows.push(row);
            }

            if !was_stuck {
                let prog = self.programmatic_scroll.clone();
                let adj = adj.clone();
                glib::idle_add_local_once(move || {
                    let target = (adj.upper() - old_from_bottom).max(0.0);
                    prog.set(true);
                    adj.set_value(target);
                    prog.set(false);
                });
            }
            drop(rows);
            self.ensure_smooth_timer();
            return;
        }

        // Prefix matches: update only rows whose digest changed (in-place for
        // live assistant bubbles!), then append any brand-new tail messages.
        let mut live_found: Option<Rc<AssistantLiveHandles>> = None;
        for (idx, message) in messages.iter().enumerate() {
            let digest = message_digest(message);
            if idx < rows.len() {
                if rows[idx].digest == digest {
                    if message.streaming {
                        if let Some(live) = &rows[idx].live {
                            live_found = Some(live.clone());
                        }
                    }
                    continue;
                }
                if message.role == MessageRole::Assistant {
                    if let Some(live) = rows[idx].live.clone() {
                        self.update_assistant_live(&live, message);
                        rows[idx].digest = digest;
                        if message.streaming {
                            live_found = Some(live);
                        }
                        continue;
                    }
                }
                // Non-streaming role changed (e.g. tool finished or rating toggled):
                // replace just this one row in-place.
                let replacement = self.build_message_row(message);
                let prev_sibling = rows[idx].widget.prev_sibling();
                self.messages_box.remove(&rows[idx].widget);
                self.messages_box
                    .insert_child_after(&replacement.widget, prev_sibling.as_ref());
                if message.streaming {
                    if let Some(live) = &replacement.live {
                        live_found = Some(live.clone());
                    }
                }
                rows[idx] = replacement;
            } else {
                let new_row = self.build_message_row(message);
                self.messages_box.append(&new_row.widget);
                if message.streaming {
                    if let Some(live) = &new_row.live {
                        live_found = Some(live.clone());
                    }
                }
                rows.push(new_row);
            }
        }

        self.active_live.replace(live_found);
        drop(rows);
        self.ensure_smooth_timer();
        self.scroll_to_bottom_if_stuck();
    }

    fn reconcile_pending(
        &self,
        device_calls: &[PendingDeviceToolCall],
        approvals: &[PendingApproval],
        questions: &[PendingQuestion],
        device_scope_name: Option<&str>,
    ) {
        let desired = pending_entries(device_calls, approvals, questions, device_scope_name);

        let unchanged = {
            let existing = self.pending_rows.borrow();
            existing.len() == desired.len()
                && existing
                    .iter()
                    .zip(desired.iter())
                    .all(|(row, entry)| row.key == entry.key && row.digest == entry.digest)
        };
        if unchanged {
            return;
        }

        clear_box(&self.pending_box);
        self.pending_rows.borrow_mut().clear();
        self.countdowns.borrow_mut().clear();

        let mut next_rows = Vec::with_capacity(desired.len());
        for entry in desired {
            let widget = match entry.item {
                PendingItem::DeviceTool(call) => self.device_tool_card(call, device_scope_name),
                PendingItem::Approval(approval) => self.approval_card(approval),
                PendingItem::Question(question) => self.question_card(question),
            };
            self.pending_box.append(&widget);
            next_rows.push(RenderedPending {
                key: entry.key,
                digest: entry.digest,
            });
        }
        *self.pending_rows.borrow_mut() = next_rows;
        self.ensure_countdown_timer();
        self.scroll_to_bottom_if_stuck();
    }

    fn ensure_smooth_timer(&self) {
        if self.active_live.borrow().is_none() || self.smooth_timer_active.get() {
            return;
        }
        self.smooth_timer_active.set(true);
        let active_live = self.active_live.clone();
        let flag = self.smooth_timer_active.clone();
        let on_notice = self.callbacks.on_notice.clone();
        // 定时器只重建流式块，代码块/表格卡菜单的启停判据只看内容与隐私遮罩，不随登录态变。
        let block_capabilities = menu_capabilities(&self.ctx, false);
        glib::timeout_add_local(Duration::from_millis(33), move || {
            let maybe_live = active_live.borrow().clone();
            let Some(live) = maybe_live else {
                flag.set(false);
                return glib::ControlFlow::Break;
            };
            let target = live.target_text.borrow().clone();
            let current = live.rendered_text.borrow().clone();
            if current == target {
                if !live.streaming.get() {
                    active_live.replace(None);
                    flag.set(false);
                    return glib::ControlFlow::Break;
                }
                return glib::ControlFlow::Continue;
            }
            let next = if should_pace_stream(live.streaming.get(), animations_enabled()) {
                smooth_stream::next_visible(&target, &current).to_string()
            } else {
                target.clone()
            };
            if next != current {
                live.rendered_text.replace(next.clone());
                let citations = live.citations.borrow().clone();
                let streaming_now = live.streaming.get();
                let mut prev = live.rendered_blocks.borrow_mut();
                render_markdown_blocks_incremental(
                    &live.content_box,
                    &mut prev,
                    &next,
                    &citations,
                    streaming_now,
                    &on_notice,
                    block_capabilities,
                );
            }
            if !live.streaming.get() && *live.rendered_text.borrow() == target {
                active_live.replace(None);
                flag.set(false);
                return glib::ControlFlow::Break;
            }
            glib::ControlFlow::Continue
        });
    }

    fn ensure_countdown_timer(&self) {
        if self.countdowns.borrow().is_empty() || self.countdown_timer_active.get() {
            return;
        }
        self.countdown_timer_active.set(true);
        let countdowns = self.countdowns.clone();
        let flag = self.countdown_timer_active.clone();
        glib::timeout_add_seconds_local(1, move || {
            let list = countdowns.borrow();
            if list.is_empty() {
                flag.set(false);
                return glib::ControlFlow::Break;
            }
            let now = Instant::now();
            for countdown in list.iter() {
                if countdown.deadline > now {
                    let remaining = (countdown.deadline - now).as_secs().max(1);
                    countdown
                        .label
                        .set_text(&format!("{}剩余 {remaining} 秒", countdown.prefix));
                } else {
                    countdown.label.set_text(&countdown.expired_text);
                }
            }
            glib::ControlFlow::Continue
        });
    }

    fn scroll_to_bottom_if_stuck(&self) {
        if !self.stick_to_bottom.get() {
            return;
        }
        let adjustment = self.scroll.vadjustment();
        let prog = self.programmatic_scroll.clone();
        glib::idle_add_local_once(move || {
            let target = (adjustment.upper() - adjustment.page_size()).max(0.0);
            prog.set(true);
            adjustment.set_value(target);
            prog.set(false);
        });
    }

    fn build_message_row(&self, message: &CopilotMessage) -> RenderedRow {
        let digest = message_digest(message);
        match message.role {
            MessageRole::User => RenderedRow {
                id: message.id.clone(),
                digest,
                widget: self.user_bubble(message),
                live: None,
            },
            MessageRole::Assistant => {
                let (widget, live) = self.assistant_bubble(message);
                RenderedRow {
                    id: message.id.clone(),
                    digest,
                    widget,
                    live: Some(live),
                }
            }
            MessageRole::Tool => RenderedRow {
                id: message.id.clone(),
                digest,
                widget: self.tool_row(message),
                live: None,
            },
        }
    }

    /// 首次加载会话历史时的占位（对标 Apple `ProgressView + "正在加载历史…"`，UX-252）。
    fn loading_history_state(&self) -> gtk4::Widget {
        let box_ = gtk4::Box::new(Orientation::Vertical, 8);
        box_.set_halign(Align::Center);
        box_.set_valign(Align::Center);
        box_.set_vexpand(true);
        box_.set_margin_top(80);
        let spinner = gtk4::Spinner::new();
        spinner.set_spinning(true);
        // 不另设 a11y Label：相邻可见 Label「正在加载历史…」已承载语义，重复会让读屏连念两遍
        // （review/UX-252 低-2；其余 3 处 Spinner 同样不设）。
        let label = gtk4::Label::new(Some("正在加载历史…"));
        label.add_css_class("dim-label");
        box_.append(&spinner);
        box_.append(&label);
        box_.upcast()
    }

    fn empty_state(&self, draft_mode: bool, scope_label: &str) -> gtk4::Widget {
        let box_ = gtk4::Box::new(Orientation::Vertical, 10);
        box_.set_halign(Align::Center);
        box_.set_valign(Align::Center);
        box_.set_vexpand(true);
        box_.set_margin_top(96);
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
            "Ctrl+Enter 发送 · Enter 换行 · @ 引用材料 · / 命令与技能 · 支持拖放附件与粘贴图片",
        ));
        hint.add_css_class("dim-label");
        hint.set_wrap(true);
        hint.set_justify(gtk4::Justification::Center);
        box_.append(&title_label);
        box_.append(&hint);
        // 空态快捷卡（对齐 Apple QuickPromptCard，UX-251）：有业务归属时给 3 张本案/本委托卡，
        // 否则给 2 张通用卡。点一下把提示词交给 bot_tab（空稿直接发，非空/后台模式只插入）。
        let scope = self.ctx.store.selected_scope();
        let cards: &[QuickPromptCard] = if scope.kind == fachuan_core::ScopeKind::Chat {
            GENERAL_QUICK_PROMPTS
        } else {
            SCOPE_QUICK_PROMPTS
        };
        let grid = gtk4::Box::new(Orientation::Vertical, 6);
        grid.set_halign(Align::Center);
        grid.set_margin_top(8);
        for card in cards {
            let button = gtk4::Button::with_label(card.label);
            button.add_css_class("flat");
            button.set_tooltip_text(Some(card.prompt));
            button.update_property(&[gtk4::accessible::Property::Label(card.label)]);
            let on_prompt = self.callbacks.on_quick_prompt.clone();
            let prompt = card.prompt.to_string();
            button.connect_clicked(move |_| on_prompt(prompt.clone()));
            grid.append(&button);
        }
        box_.append(&grid);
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

    // MARK: - Assistant bubble (incremental live updates)

    fn assistant_bubble(&self, message: &CopilotMessage) -> (gtk4::Widget, Rc<AssistantLiveHandles>) {
        let bubble = gtk4::Box::new(Orientation::Vertical, 6);
        bubble.add_css_class("bubble-assistant");
        bubble.set_halign(Align::Fill);
        bubble.set_margin_end(40);
        bubble.set_hexpand(true);

        let mut header_parts: Vec<String> = Vec::new();
        if let Some(agent) = message
            .agent_kind
            .as_deref()
            .filter(|value| !value.is_empty())
        {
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

        // Collapsible thinking block.
        let thinking_box = gtk4::Box::new(Orientation::Vertical, 0);
        let thinking_key = format!("thinking:{}", message.id);
        let thinking_label = gtk4::Label::new(Some(&message.thinking));
        thinking_label.add_css_class("thinking-text");
        thinking_label.set_wrap(true);
        thinking_label.set_selectable(true);
        thinking_label.set_xalign(0.0);
        thinking_label.set_max_width_chars(88);
        let thinking_expander = gtk4::Expander::new(Some("思考过程"));
        thinking_expander.set_child(Some(&thinking_label));
        thinking_expander.set_expanded(self.expanded.borrow().contains(&thinking_key));
        {
            let expanded = self.expanded.clone();
            let key = thinking_key;
            thinking_expander.connect_expanded_notify(move |expander| {
                if expander.is_expanded() {
                    expanded.borrow_mut().insert(key.clone());
                } else {
                    expanded.borrow_mut().remove(&key);
                }
            });
        }
        thinking_box.append(&thinking_expander);
        thinking_box.set_visible(!message.thinking.is_empty());
        bubble.append(&thinking_box);

        let content_box = gtk4::Box::new(Orientation::Vertical, 6);
        let initial_visible = if should_pace_stream(message.streaming, animations_enabled()) {
            smooth_stream::next_visible(&message.content, "").to_string()
        } else {
            message.content.clone()
        };
        let initial_blocks = parse_blocks(&initial_visible, message.streaming);
        render_markdown_into(
            &content_box,
            &initial_visible,
            &message.citations,
            message.streaming,
            &self.callbacks.on_notice,
            menu_capabilities(&self.ctx, false),
        );
        bubble.append(&content_box);

        let citations_box = gtk4::Box::new(Orientation::Vertical, 2);
        citations_box.set_margin_top(2);
        self.fill_citations(&citations_box, &message.citations);
        bubble.append(&citations_box);

        let marks_label = gtk4::Label::new(None);
        marks_label.add_css_class("dim-label");
        marks_label.set_xalign(0.0);
        marks_label.set_wrap(true);
        update_marks_label(&marks_label, message);
        bubble.append(&marks_label);

        let actions_box = gtk4::Box::new(Orientation::Horizontal, 0);
        if !message.streaming {
            actions_box.append(&self.assistant_actions(message));
        }
        actions_box.set_visible(!message.streaming);
        bubble.append(&actions_box);

        let handles = Rc::new(AssistantLiveHandles {
            thinking_box,
            thinking_label,
            thinking_expander,
            content_box,
            citations_box,
            marks_label,
            actions_box,
            rendered_text: RefCell::new(initial_visible),
            rendered_blocks: RefCell::new(initial_blocks),
            target_text: RefCell::new(message.content.clone()),
            rendered_thinking: RefCell::new(message.thinking.clone()),
            citations: RefCell::new(message.citations.clone()),
            streaming: Cell::new(message.streaming),
        });

        (bubble.upcast(), handles)
    }

    fn update_assistant_live(&self, live: &AssistantLiveHandles, message: &CopilotMessage) {
        if *live.rendered_thinking.borrow() != message.thinking {
            live.rendered_thinking.replace(message.thinking.clone());
            live.thinking_label.set_text(&message.thinking);
            live.thinking_box.set_visible(!message.thinking.is_empty());
            if message.streaming && !message.thinking.is_empty() && message.content.is_empty() {
                live.thinking_expander.set_label(Some("正在思考…"));
            } else {
                live.thinking_expander.set_label(Some("思考过程"));
            }
        }

        // 整段比较（Citation 已实现 PartialEq）：同长度换引用也算变化，chip 与块基线才会刷新（UX-221）。
        let citations_changed = *live.citations.borrow() != message.citations;
        if citations_changed {
            live.citations.replace(message.citations.clone());
            self.fill_citations(&live.citations_box, &message.citations);
            // 引用集变化会让已渲染块里的 `[Kn]` 是否算引用发生变化：清空块基线后，
            // 下一次 tick/渲染 first_changed_block 得到 keep=0，全体块按新引用集重建、
            // `[Kn]` 随之重解析（UX-113b）。
            live.rendered_blocks.borrow_mut().clear();
        }

        let was_streaming = live.streaming.replace(message.streaming);
        live.target_text.replace(message.content.clone());

        // 流式期间不逐字播报，只在「流式中 → 结束」这一刻播报完成/中断。
        if let Some(text) =
            fachuan_core::message_actions::MessageActions::streaming_completion_announcement(
                was_streaming,
                message.streaming,
                message.failed,
                message.truncated,
            )
        {
            crate::a11y::announce_status(
                &live.content_box,
                text,
                gtk4::AccessibleAnnouncementPriority::Medium,
            );
        }

        if !message.streaming {
            // Stream settled: flush full final Markdown immediately.
            let needs_final = *live.rendered_text.borrow() != message.content
                || was_streaming
                || citations_changed;
            if needs_final {
                live.rendered_text.replace(message.content.clone());
                render_markdown_into(
                    &live.content_box,
                    &message.content,
                    &message.citations,
                    false,
                    &self.callbacks.on_notice,
                    menu_capabilities(&self.ctx, false),
                );
                // 最终全量重建后同步块基准，避免后续增量 diff 错位（UX-113）。
                live.rendered_blocks
                    .replace(parse_blocks(&message.content, false));
            }
            clear_box(&live.actions_box);
            live.actions_box.append(&self.assistant_actions(message));
            live.actions_box.set_visible(true);
        } else if live.rendered_text.borrow().is_empty() && !message.content.is_empty() {
            // First delta arrives: render immediately so TTFT feels instant.
            // 减少动态效果时整段直出（不再逐字）。
            let first = if should_pace_stream(true, animations_enabled()) {
                smooth_stream::next_visible(&message.content, "").to_string()
            } else {
                message.content.clone()
            };
            live.rendered_text.replace(first.clone());
            let mut prev = live.rendered_blocks.borrow_mut();
            render_markdown_blocks_incremental(
                &live.content_box,
                &mut prev,
                &first,
                &message.citations,
                true,
                &self.callbacks.on_notice,
                menu_capabilities(&self.ctx, false),
            );
        }

        update_marks_label(&live.marks_label, message);
    }

    fn fill_citations(&self, container: &gtk4::Box, citations: &[Citation]) {
        clear_box(container);
        for citation in citations {
            container.append(&self.citation_chip(citation));
        }
        container.set_visible(!citations.is_empty());
    }

    fn citation_chip(&self, citation: &Citation) -> gtk4::Widget {
        let label = format!(
            "[K{}] {} · {}",
            citation.cite_no,
            fachuan_core::citation_view::CitationView::kind_label(&citation.kind),
            fachuan_core::citation_view::CitationView::location_note(
                citation.page,
                citation.clause.as_deref(),
                &citation.kind
            )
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
        // 右键菜单：复制标准法律引注（启停判据见 `context_menu::citation_chip`）。
        {
            let citation = citation.clone();
            let ctx = self.ctx.clone();
            let on_notice = self.callbacks.on_notice.clone();
            let click = gtk4::GestureClick::new();
            click.set_propagation_phase(context_menu_gesture_phase());
            click.set_button(3);
            click.connect_pressed(move |gesture, _, x, y| {
                gesture.set_state(gtk4::EventSequenceState::Claimed);
                let Some(widget) = gesture.widget() else {
                    return;
                };
                let items = context_menu::citation_chip(&citation, menu_capabilities(&ctx, true));
                let text = context_menu::legal_citation(&citation);
                let on_notice = on_notice.clone();
                let actions: Vec<(&'static str, Box<dyn Fn()>)> = vec![(
                    "citation.copyLegalCitation",
                    Box::new(move || {
                        if let Some(text) = text.as_ref() {
                            copy_to_clipboard(text);
                            on_notice("已复制标准法律引注".to_string());
                        }
                    }),
                )];
                popup_menu_at(&widget, pair_menu_entries(items, actions), x, y);
            });
            button.add_controller(click);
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
                    let next = if button.is_active() {
                        value.as_str()
                    } else {
                        "none"
                    };
                    on_rate(
                        server_id,
                        if next == "up" {
                            "up"
                        } else if next == "down" {
                            "down"
                        } else {
                            "none"
                        },
                    );
                });
                row.append(button);
            }
        }

        let menu_button = gtk4::MenuButton::new();
        menu_button.set_icon_name("view-more-symbolic");
        menu_button.add_css_class("flat");
        menu_button.set_tooltip_text(Some("回答操作"));
        // 图标菜单按钮无可见文字：补 a11y 名称，沿用 tooltip 文案。
        menu_button.update_property(&[gtk4::accessible::Property::Label("回答操作")]);
        let popover = gtk4::Popover::new();
        let menu = gtk4::Box::new(Orientation::Vertical, 2);
        menu.set_margin_top(6);
        menu.set_margin_bottom(6);
        menu.set_margin_start(6);
        menu.set_margin_end(6);

        let server_id = message.server_id.filter(|id| *id > 0);
        // 菜单项与启停判据全部来自纯值规划器；这里只提供「本界面提供哪些动作」的闭包。
        // 助手行的取回通道只有「取回到草稿」，所以 `can_edit_and_resend` 传 false，
        // 「编辑后另发」留在原位但置灰并给出原因，不与「取回到草稿」重复。
        let items = context_menu::assistant_row(
            !message.content.trim().is_empty(),
            server_id.is_some(),
            true,
            context_menu::can_continue_answer(message),
            true,
            true,
            menu_capabilities(&self.ctx, false),
        );
        let actions: Vec<(&'static str, Box<dyn Fn()>)> = vec![
            (
                "assistant.copyMarkdown",
                {
                    let text = message.content.clone();
                    let on_notice = self.callbacks.on_notice.clone();
                    Box::new(move || {
                        copy_to_clipboard(&text);
                        on_notice("已复制 Markdown".to_string());
                    })
                },
            ),
            (
                "assistant.copyPlainText",
                {
                    let text = fachuan_core::plain_text::MarkdownPlainText::render(&message.content);
                    let on_notice = self.callbacks.on_notice.clone();
                    Box::new(move || {
                        copy_to_clipboard(&text);
                        on_notice("已复制纯文本".to_string());
                    })
                },
            ),
            (
                "assistant.insertToDraft",
                {
                    let on_edit = self.callbacks.on_edit_resend.clone();
                    let message = message.clone();
                    Box::new(move || on_edit(message.clone()))
                },
            ),
            (
                "assistant.copyToNewSession",
                {
                    let on_new = self.callbacks.on_copy_new_session.clone();
                    let message = message.clone();
                    Box::new(move || on_new(message.clone()))
                },
            ),
            (
                "assistant.regenerate",
                {
                    let on_regenerate = self.callbacks.on_regenerate.clone();
                    let message = message.clone();
                    Box::new(move || on_regenerate(message.clone()))
                },
            ),
            (
                "assistant.continueWriting",
                {
                    let on_continue = self.callbacks.on_continue.clone();
                    let message = message.clone();
                    Box::new(move || on_continue(message.clone()))
                },
            ),
            (
                "assistant.rateUp",
                {
                    let on_rate = self.callbacks.on_rate.clone();
                    Box::new(move || {
                        if let Some(server_id) = server_id {
                            on_rate(server_id, "up");
                        }
                    })
                },
            ),
            (
                "assistant.rateDown",
                {
                    let on_rate = self.callbacks.on_rate.clone();
                    Box::new(move || {
                        if let Some(server_id) = server_id {
                            on_rate(server_id, "down");
                        }
                    })
                },
            ),
        ];
        for (item, action) in pair_menu_entries(items, actions) {
            menu.append(&menu_item_button(&item, action, &popover));
        }
        popover.set_child(Some(&menu));
        menu_button.set_popover(Some(&popover));
        row.append(&menu_button);

        row.upcast()
    }

    /// Right-click context menu on a user bubble: 复制提问正文 / 编辑后另发 /
    /// 复制引用材料清单 / 复制到新会话（启停判据见 `context_menu::user_bubble`）。
    fn attach_message_menu(&self, bubble: &gtk4::Box, message: &CopilotMessage) {
        let on_edit = self.callbacks.on_edit_resend.clone();
        let on_new = self.callbacks.on_copy_new_session.clone();
        let on_notice = self.callbacks.on_notice.clone();
        let message = message.clone();
        let widget = bubble.clone().upcast::<gtk4::Widget>();
        let materials = context_menu::materials_text(&message);
        let ctx = self.ctx.clone();
        let click = gtk4::GestureClick::new();
        // 右键落在可选文本 Label 上时，GtkLabel 自带的右键菜单（剪切/复制/粘贴）会先吞掉事件：
        // 必须在 Capture 阶段（自根向叶，先于子 Label 的 Bubble 阶段）拿到并 Claim 事件序列，
        // 自定义菜单才能覆盖整个气泡而不是只剩边缘可点（R1 P1①）。
        click.set_propagation_phase(context_menu_gesture_phase());
        click.set_button(3);
        click.connect_pressed(move |gesture, _, x, y| {
            // 抢占事件序列：子 Label 的文本菜单 / 手势收到 Denied 后不再弹原生菜单。
            gesture.set_state(gtk4::EventSequenceState::Claimed);
            // 登录态/流式态在右键当下现算，不用气泡构建时的快照，避免挂着一个过期菜单。
            let items = context_menu::user_bubble(
                !message.content.trim().is_empty(),
                materials.is_some(),
                true,
                menu_capabilities(&ctx, true),
            );
            let text = message.content.clone();
            let actions: Vec<(&'static str, Box<dyn Fn()>)> = vec![
                (
                    "user.copyText",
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
                    "user.editAndResend",
                    {
                        let on_edit = on_edit.clone();
                        let message = message.clone();
                        Box::new(move || on_edit(message.clone()))
                    },
                ),
                (
                    "user.copyMaterials",
                    {
                        let materials = materials.clone();
                        let on_notice = on_notice.clone();
                        Box::new(move || {
                            if let Some(materials) = materials.as_ref() {
                                copy_to_clipboard(materials);
                                on_notice("已复制引用材料清单".to_string());
                            }
                        })
                    },
                ),
                (
                    "user.copyToNewSession",
                    {
                        let on_new = on_new.clone();
                        let message = message.clone();
                        Box::new(move || on_new(message.clone()))
                    },
                ),
            ];
            popup_menu_at(&widget, pair_menu_entries(items, actions), x, y);
        });
        bubble.add_controller(click);
    }

    // MARK: - Tool row

    fn tool_row(&self, message: &CopilotMessage) -> gtk4::Widget {
        let state = fachuan_core::tool_view::ToolView::state(message);
        let (state_text, tone) = fachuan_core::tool_view::ToolView::label(state);
        let short_name =
            fachuan_core::tool_view::ToolView::short_name(message.tool_name.as_deref());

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

        let redacted = fachuan_core::tool_redaction::ToolRedaction::redact_args(
            message.tool_args.as_ref().unwrap_or(&serde_json::Value::Null),
        );
        if let Some(summary) = fachuan_core::tool_view::ToolView::args_summary(Some(&redacted)) {
            let summary_label = gtk4::Label::new(Some(&summary));
            summary_label.add_css_class("dim-label");
            summary_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
            summary_label.set_max_width_chars(44);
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

        if let Some(rewrite) =
            fachuan_core::diff_model::DiffModel::rewrite_args(message.tool_args.as_ref())
        {
            if let Some(caption) =
                fachuan_core::tool_view::ToolView::rewrite_outcome(message).map(|o| o.caption())
            {
                let caption_label = gtk4::Label::new(Some(&caption));
                caption_label.add_css_class("dim-label");
                caption_label.set_xalign(0.0);
                caption_label.set_wrap(true);
                row.append(&caption_label);
            }
            let diff = fachuan_core::diff_model::DiffModel::lines(
                &rewrite.original,
                &rewrite.replacement,
            );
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

    // MARK: - Local device tool approval bar

    /// 本机白名单工具确认条（对齐 Apple `DeviceToolApprovalBar`）：工具显示名 + 操作摘要 +
    /// 授权目录状态 + [拒绝] [允许执行]（未授权目录时禁用，store 侧同样 fail-closed）。
    fn device_tool_card(
        &self,
        call: &PendingDeviceToolCall,
        scope_name: Option<&str>,
    ) -> gtk4::Widget {
        let text = device_tool_bar_text(call, scope_name);
        let card = gtk4::Box::new(Orientation::Vertical, 6);
        card.add_css_class("bubble-card-pending");
        card.set_halign(Align::Fill);
        card.set_margin_end(40);

        let header = gtk4::Box::new(Orientation::Horizontal, 6);
        let title = gtk4::Label::new(Some("本地工具请求待确认"));
        title.add_css_class("heading");
        title.set_xalign(0.0);
        header.append(&title);
        let tool_label = gtk4::Label::new(Some(&text.tool_display_name));
        tool_label.add_css_class("dim-label");
        tool_label.set_xalign(0.0);
        header.append(&tool_label);
        card.append(&header);

        let summary_label = gtk4::Label::new(Some(&text.operation_summary));
        summary_label.set_wrap(true);
        summary_label.set_xalign(0.0);
        summary_label.set_selectable(true);
        card.append(&summary_label);

        let scope_label = gtk4::Label::new(Some(&text.scope_line));
        scope_label.set_wrap(true);
        scope_label.set_xalign(0.0);
        if text.scope_authorized {
            scope_label.add_css_class("dim-label");
        } else {
            scope_label.add_css_class("tone-error");
        }
        card.append(&scope_label);

        let scope_row = gtk4::Box::new(Orientation::Horizontal, 8);
        scope_row.set_halign(Align::Start);
        let authorize_button = gtk4::Button::with_label("授权参考目录…");
        authorize_button.add_css_class("flat");
        scope_row.append(&authorize_button);
        if text.scope_authorized {
            let revoke_button = gtk4::Button::with_label("撤销授权");
            revoke_button.add_css_class("flat");
            let store = self.ctx.store.clone();
            let ctx = self.ctx.clone();
            revoke_button.connect_clicked(move |_| {
                store.set_device_tool_scope(None);
                ctx.notify("已撤销本机参考目录授权");
                resync_pending_after_scope_change(&ctx);
            });
            scope_row.append(&revoke_button);
        }
        card.append(&scope_row);

        {
            let store = self.ctx.store.clone();
            let ctx = self.ctx.clone();
            let card_widget = card.clone().upcast::<gtk4::Widget>();
            authorize_button.connect_clicked(move |_| {
                let file_dialog = gtk4::FileDialog::new();
                file_dialog.set_title("选择本机参考目录");
                // 未找到父窗口时仍可弹出（GTK 允许 parent = NULL）。
                let parent = card_widget.root().and_downcast::<gtk4::Window>();
                let store = store.clone();
                let ctx = ctx.clone();
                file_dialog.select_folder(
                    parent.as_ref(),
                    None::<&gtk4::gio::Cancellable>,
                    move |result| {
                        let Ok(folder) = result else {
                            return;
                        };
                        let Some(path) = folder.path() else {
                            return;
                        };
                        let scope = LocalDeviceToolScope::new(&path, None);
                        let name = scope.display_name.clone();
                        store.set_device_tool_scope(Some(scope));
                        ctx.notify(format!("已授权本机参考目录：{name}"));
                        resync_pending_after_scope_change(&ctx);
                    },
                );
            });
        }

        let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
        button_row.set_halign(Align::End);
        let deny_button = gtk4::Button::with_label("拒绝");
        deny_button.add_css_class("destructive-action");
        let allow_button = gtk4::Button::with_label("允许执行");
        allow_button.add_css_class("suggested-action");
        allow_button.set_sensitive(text.can_allow());
        if !text.can_allow() {
            allow_button.set_tooltip_text(Some("先授权本机参考目录再执行"));
        }
        button_row.append(&deny_button);
        button_row.append(&allow_button);
        card.append(&button_row);

        {
            let on_resolve = self.callbacks.on_resolve_device_tool.clone();
            let call_id = call.call_id.clone();
            deny_button.connect_clicked(move |button| {
                button.set_sensitive(false);
                on_resolve(call_id.clone(), false);
            });
        }
        {
            let on_resolve = self.callbacks.on_resolve_device_tool.clone();
            let call_id = call.call_id.clone();
            allow_button.connect_clicked(move |button| {
                button.set_sensitive(false);
                on_resolve(call_id.clone(), true);
            });
        }
        card.upcast()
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
            let note = gtk4::Label::new(Some(
                "等待者已断开，本次审批可能已失效；仍可提交，以服务端回执为准。",
            ));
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

        let redacted =
            fachuan_core::tool_redaction::ToolRedaction::redact_args(&approval.tool_args);
        if let Some(summary) = fachuan_core::tool_view::ToolView::args_summary(Some(&redacted)) {
            let summary_label = gtk4::Label::new(Some(&format!("对象/动作：{summary}")));
            summary_label.add_css_class("dim-label");
            summary_label.set_xalign(0.0);
            summary_label.set_wrap(true);
            card.append(&summary_label);
        }
        let pretty =
            serde_json::to_string_pretty(&redacted).unwrap_or_else(|_| redacted.to_string());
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
        // 仅有 placeholder、无可见 Label：补 a11y 名称，沿用 placeholder 文案。
        reason_entry.update_property(&[gtk4::accessible::Property::Label("拒绝理由（可选）")]);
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
                        Some(card_widget),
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
        if let Some(agent) = pending
            .agent_kind
            .as_deref()
            .filter(|value| !value.is_empty())
        {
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
            let now = Instant::now();
            let initial_text = if deadline > now {
                format!("剩余 {} 秒", (deadline - now).as_secs().max(1))
            } else {
                "已超时，仍可补答".to_string()
            };
            let countdown_label = gtk4::Label::new(Some(&initial_text));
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
                if let Some(description) = option
                    .description
                    .as_deref()
                    .filter(|value| !value.is_empty())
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
                // 仅有 placeholder、无可见 Label：补 a11y 名称，沿用 placeholder 文案。
                entry.update_property(&[gtk4::accessible::Property::Label("自由输入")]);
                entry.set_hexpand(true);
                block.append(&entry);
                Some(entry)
            } else {
                None
            };
            let comment = if spec.allow_comment {
                let entry = gtk4::Entry::new();
                entry.set_placeholder_text(Some("备注（可选）"));
                // 仅有 placeholder、无可见 Label：补 a11y 名称，沿用 placeholder 文案。
                entry.update_property(&[gtk4::accessible::Property::Label("备注（可选）")]);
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

// MARK: - Block Markdown renderer

/// 单个 Markdown 块 → GTK widget（块级增量与全量构建共用，UX-113）。
///
/// 不变量：一个 `MarkdownBlock` 恰好产出一个 widget，增量渲染依赖这个一一对应。
fn block_widget(
    block: &MarkdownBlock,
    known_opt: Option<&HashSet<i32>>,
    citations: &[Citation],
    on_notice: &Rc<dyn Fn(String)>,
    capabilities: context_menu::ContextMenuCapabilities,
) -> gtk4::Widget {
    match block {
        MarkdownBlock::Heading { level, text } => {
            let label = rich_label(text, known_opt, citations);
            label.add_css_class(match *level {
                1 => "md-h1",
                2 => "md-h2",
                3 => "md-h3",
                _ => "md-h4",
            });
            label.upcast()
        }
        MarkdownBlock::Paragraph(para) => rich_label(para, known_opt, citations).upcast(),
        MarkdownBlock::Quote(quote) => {
            let box_ = gtk4::Box::new(Orientation::Vertical, 4);
            box_.add_css_class("md-quote");
            let label = rich_label(quote, known_opt, citations);
            box_.append(&label);
            box_.upcast()
        }
        MarkdownBlock::Bullet(items) => {
            let list = gtk4::Box::new(Orientation::Vertical, 3);
            for item in items {
                let row = gtk4::Box::new(Orientation::Horizontal, 6);
                let bullet = gtk4::Label::new(Some("•"));
                bullet.set_yalign(0.0);
                let content = rich_label(item, known_opt, citations);
                content.set_hexpand(true);
                row.append(&bullet);
                row.append(&content);
                list.append(&row);
            }
            list.upcast()
        }
        MarkdownBlock::Numbered(items) => {
            let list = gtk4::Box::new(Orientation::Vertical, 3);
            for (i, item) in items.iter().enumerate() {
                let row = gtk4::Box::new(Orientation::Horizontal, 6);
                let num = gtk4::Label::new(Some(&format!("{}.", i + 1)));
                num.add_css_class("dim-label");
                num.set_yalign(0.0);
                let content = rich_label(item, known_opt, citations);
                content.set_hexpand(true);
                row.append(&num);
                row.append(&content);
                list.append(&row);
            }
            list.upcast()
        }
        MarkdownBlock::Code { language, text } => {
            code_block_widget(language, text, on_notice, capabilities)
        }
        MarkdownBlock::Table { header, rows } => {
            table_block_widget(header, rows, known_opt, citations, on_notice, capabilities)
        }
        MarkdownBlock::Divider => {
            let sep = gtk4::Separator::new(Orientation::Horizontal);
            sep.set_margin_top(4);
            sep.set_margin_bottom(4);
            sep.upcast()
        }
    }
}

fn render_markdown_into(
    container: &gtk4::Box,
    text: &str,
    citations: &[Citation],
    streaming: bool,
    on_notice: &Rc<dyn Fn(String)>,
    capabilities: context_menu::ContextMenuCapabilities,
) {
    clear_box(container);
    if text.is_empty() {
        let placeholder = if streaming { "…" } else { "（无回复内容）" };
        let label = gtk4::Label::new(Some(placeholder));
        label.add_css_class("dim-label");
        label.set_xalign(0.0);
        container.append(&label);
        return;
    }

    let known: HashSet<i32> = citations.iter().map(|c| c.cite_no).collect();
    let known_opt = (!known.is_empty()).then_some(&known);
    let blocks = parse_blocks(text, streaming);

    for block in &blocks {
        container.append(&block_widget(block, known_opt, citations, on_notice, capabilities));
    }
}

/// 流式增量渲染：保留与上次相同的前缀块 widget，只重建 `first_changed_block` 之后的块（UX-113）。
///
/// 不变量：每个 MarkdownBlock 恰好对应 container 里的一个直接子 widget（见 `block_widget`），
/// 所以「复用前 keep 个块」等价于「container 只保留前 keep 个子 widget」。
/// 空文本占位 label 不进 `prev_blocks`；需要全量重建的场景（如引用集变化）由调用方清空 `prev_blocks`
/// 使 keep=0 达成，不另设强制全量开关（UX-113b）。
fn render_markdown_blocks_incremental(
    container: &gtk4::Box,
    prev_blocks: &mut Vec<MarkdownBlock>,
    text: &str,
    citations: &[Citation],
    streaming: bool,
    on_notice: &Rc<dyn Fn(String)>,
    capabilities: context_menu::ContextMenuCapabilities,
) {
    if text.is_empty() {
        clear_box(container);
        prev_blocks.clear();
        let placeholder = if streaming { "…" } else { "（无回复内容）" };
        let label = gtk4::Label::new(Some(placeholder));
        label.add_css_class("dim-label");
        label.set_xalign(0.0);
        container.append(&label);
        return;
    }

    let known: HashSet<i32> = citations.iter().map(|c| c.cite_no).collect();
    let known_opt = (!known.is_empty()).then_some(&known);
    let blocks = parse_blocks(text, streaming);
    let keep = first_changed_block(prev_blocks, &blocks).min(prev_blocks.len());

    // 从尾部删掉 keep 之后的旧 widget（每个 block 恰一个 widget）。
    let mut children = 0usize;
    let mut child = container.first_child();
    while let Some(node) = child {
        children += 1;
        child = node.next_sibling();
    }
    for _ in keep..children {
        if let Some(last) = container.last_child() {
            container.remove(&last);
        }
    }

    for block in &blocks[keep..] {
        container.append(&block_widget(block, known_opt, citations, on_notice, capabilities));
    }
    *prev_blocks = blocks;
}

fn rich_label(
    text: &str,
    known: Option<&HashSet<i32>>,
    citations: &[Citation],
) -> gtk4::Label {
    let markup = inline_to_pango_markup(text, known);
    let label = gtk4::Label::new(None);
    label.set_markup(&markup);
    label.set_wrap(true);
    label.set_wrap_mode(gtk4::pango::WrapMode::WordChar);
    label.set_selectable(true);
    label.set_xalign(0.0);
    label.set_halign(Align::Fill);

    let citations_owned = citations.to_vec();
    label.connect_activate_link(move |widget, uri| {
        if let Some(raw_no) = uri.strip_prefix("fachuan-citation://cite/") {
            if let Ok(cite_no) = raw_no.parse::<i32>() {
                if let Some(citation) = citations_owned.iter().find(|c| c.cite_no == cite_no) {
                    show_citation_popover(widget.upcast_ref::<gtk4::Widget>(), citation);
                }
            }
            return glib::Propagation::Stop;
        }
        if is_safe_link_href(uri) {
            let launcher = gtk4::UriLauncher::new(uri);
            launcher.launch(
                None::<&gtk4::Window>,
                None::<&gtk4::gio::Cancellable>,
                |_| {},
            );
            return glib::Propagation::Stop;
        }
        glib::Propagation::Stop
    });
    label
}

fn code_block_widget(
    language: &str,
    code: &str,
    on_notice: &Rc<dyn Fn(String)>,
    capabilities: context_menu::ContextMenuCapabilities,
) -> gtk4::Widget {
    let card = gtk4::Box::new(Orientation::Vertical, 0);
    card.add_css_class("md-code-block");

    let header = gtk4::Box::new(Orientation::Horizontal, 6);
    header.add_css_class("md-code-header");
    let lang_label = gtk4::Label::new(Some(if language.trim().is_empty() {
        "text"
    } else {
        language.trim()
    }));
    lang_label.add_css_class("dim-label");
    lang_label.set_xalign(0.0);
    lang_label.set_hexpand(true);
    header.append(&lang_label);

    let copy_item = context_menu::code_block(!code.trim().is_empty(), capabilities)
        .into_iter()
        .next();
    let copy_btn = gtk4::Button::with_label("复制代码");
    copy_btn.add_css_class("flat");
    if let Some(item) = &copy_item {
        // 空代码块也能看出为什么点不了（对齐右键菜单的禁用原因口径）。
        copy_btn.set_sensitive(item.is_enabled);
        let label = item.a11y_label();
        copy_btn.set_tooltip_text(Some(&label));
        copy_btn.update_property(&[gtk4::accessible::Property::Label(&label)]);
    }
    {
        let code_owned = code.to_string();
        let on_notice = on_notice.clone();
        copy_btn.connect_clicked(move |_| {
            copy_to_clipboard(&code_owned);
            on_notice("已复制代码".to_string());
        });
    }
    header.append(&copy_btn);
    card.append(&header);

    let body = gtk4::Label::new(Some(code));
    body.add_css_class("md-code-body");
    body.set_xalign(0.0);
    body.set_yalign(0.0);
    body.set_selectable(true);

    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Automatic, gtk4::PolicyType::Never);
    scroll.set_child(Some(&body));
    card.append(&scroll);

    card.upcast()
}

fn table_block_widget(
    header: &[String],
    rows: &[Vec<String>],
    known: Option<&HashSet<i32>>,
    citations: &[Citation],
    on_notice: &Rc<dyn Fn(String)>,
    capabilities: context_menu::ContextMenuCapabilities,
) -> gtk4::Widget {
    let wrap = gtk4::Box::new(Orientation::Vertical, 0);
    wrap.add_css_class("md-table-wrap");

    let bar = gtk4::Box::new(Orientation::Horizontal, 6);
    bar.add_css_class("md-code-header");
    let title = gtk4::Label::new(Some(&format!("表格（{} 行）", rows.len())));
    title.add_css_class("dim-label");
    title.set_xalign(0.0);
    title.set_hexpand(true);
    bar.append(&title);

    let tsv = table_to_tsv(header, rows);
    let copy_item = context_menu::table_card(&tsv, capabilities)
        .into_iter()
        .next();
    let copy_tsv = gtk4::Button::with_label("复制表格");
    copy_tsv.add_css_class("flat");
    if let Some(item) = &copy_item {
        copy_tsv.set_sensitive(item.is_enabled);
        let label = item.a11y_label();
        copy_tsv.set_tooltip_text(Some(&label));
        copy_tsv.update_property(&[gtk4::accessible::Property::Label(&label)]);
    }
    {
        let tsv = tsv.clone();
        let on_notice = on_notice.clone();
        copy_tsv.connect_clicked(move |_| {
            copy_to_clipboard(&tsv);
            on_notice("已复制表格（TSV，可直接粘贴到 Excel）".to_string());
        });
    }
    bar.append(&copy_tsv);
    wrap.append(&bar);

    let grid = gtk4::Grid::new();
    grid.set_column_spacing(0);
    grid.set_row_spacing(0);
    let col_count = header
        .len()
        .max(rows.iter().map(Vec::len).max().unwrap_or(0));

    for col in 0..col_count {
        let cell_text = header.get(col).map(String::as_str).unwrap_or("");
        let label = rich_label(cell_text, known, citations);
        label.add_css_class("md-table-header");
        label.set_hexpand(true);
        grid.attach(&label, col as i32, 0, 1, 1);
    }
    for (r_idx, row) in rows.iter().enumerate() {
        for col in 0..col_count {
            let cell_text = row.get(col).map(String::as_str).unwrap_or("");
            let label = rich_label(cell_text, known, citations);
            label.add_css_class("md-table-cell");
            label.set_hexpand(true);
            grid.attach(&label, col as i32, (r_idx + 1) as i32, 1, 1);
        }
    }

    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Automatic, gtk4::PolicyType::Never);
    scroll.set_child(Some(&grid));
    wrap.append(&scroll);
    wrap.upcast()
}

// MARK: - Helpers

fn clear_box(container: &gtk4::Box) {
    while let Some(child) = container.first_child() {
        container.remove(&child);
    }
}

fn update_marks_label(label: &gtk4::Label, message: &CopilotMessage) {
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
    if marks.is_empty() {
        label.set_visible(false);
    } else {
        label.set_text(&marks.join(" · "));
        label.set_visible(true);
    }
}

// MARK: - Pending row planning / device tool bar (pure)

/// 待确认区里的一张卡片来源（确认条 / 工具审批 / 待答提问）。
enum PendingItem<'a> {
    DeviceTool(&'a PendingDeviceToolCall),
    Approval(&'a PendingApproval),
    Question(&'a PendingQuestion),
}

/// 待确认区的一行规划结果：`key` + `digest` 决定是否重建，`item` 决定渲染哪张卡。
struct PendingEntry<'a> {
    item: PendingItem<'a>,
    key: String,
    digest: String,
}

/// 本机白名单工具确认条的目标文本（纯值，可单测）。
struct DeviceToolBarText {
    tool_display_name: String,
    operation_summary: String,
    /// 已授权：`已授权参考目录：<名>`；未授权：固定告警，绝不展示本机绝对路径。
    scope_line: String,
    scope_authorized: bool,
}

impl DeviceToolBarText {
    /// 「允许执行」是否可用：未授权目录时禁用（store 侧同样 fail-closed 拒绝）。
    fn can_allow(&self) -> bool {
        self.scope_authorized
    }
}

/// 确认条文案：工具显示名 + 操作摘要 + **当前**授权目录状态。
///
/// 授权状态只看实时 scope（`store.device_tool_scope_name()`），不看入队时的快照：
/// 入队后被收权时，允许执行必失败，界面必须显示未授权。
fn device_tool_bar_text(
    call: &PendingDeviceToolCall,
    live_scope_name: Option<&str>,
) -> DeviceToolBarText {
    let authorized = live_scope_name.map(str::trim).filter(|name| !name.is_empty());
    DeviceToolBarText {
        tool_display_name: call.request.tool.display_name().to_string(),
        operation_summary: call.request.operation_summary(),
        scope_line: match authorized {
            Some(name) => format!("已授权参考目录：{name}"),
            None => "未授权本机参考目录".to_string(),
        },
        scope_authorized: authorized.is_some(),
    }
}

/// 待确认区的行规划：确认条贴顶（一次一条，按到达顺序），然后审批，最后提问。
///
/// digest 带上实时授权目录名，否则用户在确认条上授权 / 撤销后不会重建卡片。
fn pending_entries<'a>(
    device_calls: &'a [PendingDeviceToolCall],
    approvals: &'a [PendingApproval],
    questions: &'a [PendingQuestion],
    live_scope_name: Option<&str>,
) -> Vec<PendingEntry<'a>> {
    let scope_key = live_scope_name.map(str::trim).unwrap_or_default();
    let mut entries = Vec::with_capacity(device_calls.len() + approvals.len() + questions.len());
    for call in device_calls {
        entries.push(PendingEntry {
            item: PendingItem::DeviceTool(call),
            key: format!("dt:{}", call.call_id),
            digest: format!(
                "{}:{}:{}:{}",
                call.session_id,
                call.request.tool.raw(),
                call.request.operation_summary(),
                scope_key
            ),
        });
    }
    for approval in approvals {
        entries.push(PendingEntry {
            item: PendingItem::Approval(approval),
            key: format!("ap:{}", approval.approval_id),
            digest: format!(
                "{}:{}:{}",
                approval.tool_name,
                approval.waiter_dead,
                approval.risk_level.as_deref().unwrap_or("")
            ),
        });
    }
    for question in questions {
        entries.push(PendingEntry {
            item: PendingItem::Question(question),
            key: format!("q:{}", question.question_id),
            digest: format!(
                "{}:{}",
                question.questions.len(),
                question.timeout_seconds.unwrap_or(0.0)
            ),
        });
    }
    entries
}

/// 改完授权目录后刷新待确认区。
///
/// `set_device_tool_scope` 不发 `StoreEvent`，又不想新增变体（壳层对 `StoreEvent` 穷举匹配）；
/// 直接复用 `load_pending()` 的重同步（它一定会 emit `StoreEvent::Approvals`）。
fn resync_pending_after_scope_change(ctx: &Arc<AppContext>) {
    let store = ctx.store.clone();
    ctx.runtime.spawn(async move {
        store.load_pending().await;
    });
}

/// 内容指纹（FNV-1a 64-bit）：同长度替换也能区分，避免 `message_digest` 漏判（UX-220）。
fn content_fingerprint(text: &str) -> u64 {
    let mut hash: u64 = 0xcbf29ce484222325;
    for byte in text.as_bytes() {
        hash ^= *byte as u64;
        hash = hash.wrapping_mul(0x100000001b3);
    }
    hash
}

fn message_digest(message: &CopilotMessage) -> String {
    // 引用按整结构 Debug 拼串取指纹（含 text/keywords 等全部字段），与 PartialEq 口径一致
    // （UX-220 / UX-221 / UX-224）。
    let citations_fingerprint = content_fingerprint(
        &message
            .citations
            .iter()
            .map(|citation| format!("{citation:?};"))
            .collect::<String>(),
    );
    format!(
        "{}:{}:{}:{}:{}:{}:{}:{}:{}:{}:{}:{}",
        message.id,
        content_fingerprint(&message.content),
        content_fingerprint(&message.thinking),
        message.streaming,
        message.failed,
        message.truncated,
        message.rating.as_deref().unwrap_or(""),
        message.finish_reason.as_deref().unwrap_or(""),
        message
            .tool_state
            .map(|state| format!("{state:?}"))
            .unwrap_or_default(),
        message.tool_ended_at.is_some(),
        citations_fingerprint,
        message.server_id.unwrap_or(0),
    )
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
    if let Some(text) = citation
        .text
        .as_deref()
        .filter(|value| !value.trim().is_empty())
    {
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

/// 右键菜单能力开关：登录态取「本地是否还有可恢复会话」（`refresh_token` 只读本地缓存，
/// 不发网络请求），流式态取 store；隐私遮罩是 Apple 端机制，Linux 壳层暂无，恒 false。
/// `can_edit_and_resend` 由调用方传：用户气泡沿用「编辑后另发」；助手行只提供「取回到草稿」。
fn menu_capabilities(
    ctx: &AppContext,
    can_edit_and_resend: bool,
) -> context_menu::ContextMenuCapabilities {
    context_menu::ContextMenuCapabilities {
        is_logged_in: ctx.auth.refresh_token().is_some(),
        is_streaming: ctx.store.is_streaming(),
        is_privacy_shielded: false,
        can_edit_and_resend,
    }
}

/// 渲染单个右键菜单项：禁用项不静默消失，而是留在原位、置灰，并把原因写进悬停提示与
/// 读屏名称（对齐 Apple `FachuanContextMenuContent` 的 `.disabled` + `.help`）。
fn menu_item_button(
    item: &context_menu::ContextActionItem,
    action: Box<dyn Fn()>,
    popover: &gtk4::Popover,
) -> gtk4::Button {
    let button = gtk4::Button::with_label(item.title);
    button.add_css_class("flat");
    button.set_halign(Align::Fill);
    if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
        inner.set_xalign(0.0);
    }
    button.set_sensitive(item.is_enabled);
    if !item.is_enabled {
        let label = item.a11y_label();
        button.set_tooltip_text(Some(&label));
        button.update_property(&[gtk4::accessible::Property::Label(&label)]);
    }
    // 弱引用：闭包挂在按钮上，按钮是 popover 子树 → 强持有 popover 会成环（审计 P2-1）。
    let popover_ref = popover.downgrade();
    button.connect_clicked(move |_| {
        if let Some(popover) = popover_ref.upgrade() {
            popover.popdown();
        }
        action();
    });
    button
}

/// 把规划出的菜单项与执行闭包按 `id` 配对：渲染顺序仍取规划顺序，规划器没给的动作不渲染。
fn pair_menu_entries(
    items: Vec<context_menu::ContextActionItem>,
    mut actions: Vec<(&'static str, Box<dyn Fn()>)>,
) -> Vec<(context_menu::ContextActionItem, Box<dyn Fn()>)> {
    items
        .into_iter()
        .filter_map(|item| {
            let index = actions.iter().position(|(id, _)| *id == item.id)?;
            let (_, action) = actions.remove(index);
            Some((item, action))
        })
        .collect()
}

/// Popup a button menu anchored to `widget` at (x, y).
pub fn popup_menu_at(
    widget: &gtk4::Widget,
    items: Vec<(context_menu::ContextActionItem, Box<dyn Fn()>)>,
    x: f64,
    y: f64,
) {
    let popover = gtk4::Popover::new();
    let menu = gtk4::Box::new(Orientation::Vertical, 2);
    menu.set_margin_top(6);
    menu.set_margin_bottom(6);
    menu.set_margin_start(6);
    menu.set_margin_end(6);
    for (item, action) in items {
        menu.append(&menu_item_button(&item, action, &popover));
    }
    popover.set_child(Some(&menu));
    popover.set_parent(widget);
    popover.set_pointing_to(Some(&gtk4::gdk::Rectangle::new(x as i32, y as i32, 1, 1)));
    popover.connect_closed(|popover| popover.unparent());
    popover.popup();
}

/// 消息气泡右键菜单的手势传播阶段：必须是 `Capture`，这样挂在气泡 `Box` 上的手势会先于
/// 内部 selectable `GtkLabel` 的 Bubble 阶段原生菜单处理器拿到事件并 Claim（R1 P1①）。
/// 抽成纯函数便于单测钉住这条约束（改成 Bubble 就会静默退回「只有气泡边缘可出菜单」）。
fn context_menu_gesture_phase() -> gtk4::PropagationPhase {
    gtk4::PropagationPhase::Capture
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
    let location = fachuan_core::citation_view::CitationView::location_note(
        citation.page,
        citation.clause.as_deref(),
        &citation.kind,
    );
    format!("[{kind}] {} · {location}", citation.name)
}

/// 空态快捷卡（对齐 Apple `QuickPromptCard`，UX-251）：`label` 是卡面文字，`prompt` 是给模型的完整问法。
struct QuickPromptCard {
    label: &'static str,
    prompt: &'static str,
}

/// 通用归属下的两张卡（对齐 Apple `generalQuickPrompts`）。
const GENERAL_QUICK_PROMPTS: &[QuickPromptCard] = &[
    QuickPromptCard {
        label: "今日待跟进",
        prompt: "我今天有哪些需要跟进的事项？",
    },
    QuickPromptCard {
        label: "到期期限",
        prompt: "近两周有哪些到期的期限？按紧急程度排一下。",
    },
];

/// 本案/本委托下的三张卡（对齐 Apple `scopeQuickPrompts`）。
const SCOPE_QUICK_PROMPTS: &[QuickPromptCard] = &[
    QuickPromptCard {
        label: "核对证据缺口",
        prompt: "结合本案已绑定材料核对证据链缺口，列出还需要补充的证据与材料。",
    },
    QuickPromptCard {
        label: "整理时间线",
        prompt: "根据本案材料整理关键事件时间线，并标注对应证据。",
    },
    QuickPromptCard {
        label: "起草条款",
        prompt: "结合本案材料，起草一段可直接使用的条款或文书段落，并标明依据。",
    },
];

/// 空占位该显示「正在加载历史…」还是正常空态（对标 Apple
/// `isLoadingHistory && messages.isEmpty`，UX-252）。调用点位于 show_empty 分支内：
/// 非草稿时 messages/approvals/questions 必为空，草稿页则不算加载。
fn shows_loading_history(draft_mode: bool, loading_history: bool) -> bool {
    !draft_mode && loading_history
}

/// 流式正文是否走逐字放字（PIT-007 smooth pacing）：仅在「正在流式」且系统未开
/// 「减少动态效果」时启用；关闭动画时整段直出（R1 P2⑤ / 审计 P2）。
fn should_pace_stream(streaming: bool, animations_enabled: bool) -> bool {
    streaming && animations_enabled
}

/// 系统是否开启动画：读 GTK `gtk-enable-animations`（GNOME `org.gnome.desktop.interface
/// enable-animations` / 「减少动态效果」会把它置 false）。无 display/Settings 时按默认 true。
fn animations_enabled() -> bool {
    gtk4::Settings::default()
        .map(|settings| settings.is_gtk_enable_animations())
        .unwrap_or(true)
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

/// 右键菜单能力矩阵（对齐 Apple `FachuanKit.ContextMenuPlanner`）：业务启停判据全部在这里
/// 按纯值规划，GTK 侧只负责渲染、禁用原因提示与执行动作。
///
/// 与 Apple 的差别只来自 Linux 侧可得数据：`CopilotMessage` / `Citation` 没有来源编号冲突、
/// 附件原件、代码块另存脚本等字段，对应动作就不进矩阵，而不是留一个永远点不动的占位项。
pub mod context_menu {
    use fachuan_core::{Citation, CopilotMessage, Transcript};

    /// 禁用但没给原因时的兜底文案（对齐 Apple `disabledReason ?? "当前不可用"`）。
    pub const DISABLED_FALLBACK_REASON: &str = "当前不可用";
    /// 未登录时非本地只读动作的统一禁用原因。
    pub const LOGIN_BLOCKER: &str = "请先登录";
    /// 流式生成中时写入类动作的统一禁用原因。
    pub const STREAMING_BLOCKER: &str = "回答生成中，完成后可用";

    /// 单个右键菜单项（纯值）：禁用时 `disabled_reason` 必为 `Some`。
    #[derive(Debug, Clone, PartialEq, Eq)]
    pub struct ContextActionItem {
        pub id: &'static str,
        pub title: &'static str,
        pub is_enabled: bool,
        pub disabled_reason: Option<&'static str>,
    }

    impl ContextActionItem {
        /// 禁用态把原因并进名称，读屏与悬停提示都不会只剩一个点不动的标题
        /// （对齐 Apple `FachuanContextMenuContent` 的 `.help` / `.accessibilityLabel`）。
        pub fn a11y_label(&self) -> String {
            match (self.is_enabled, self.disabled_reason) {
                (false, Some(reason)) => format!("{}（{reason}）", self.title),
                _ => self.title.to_string(),
            }
        }
    }

    /// 右键菜单能力开关（壳层按运行态组装，全部规划器共用）：
    /// - `is_privacy_shielded == true`：规划器一律返回空数组（菜单隐藏），绝不暴露案名/正文相关动作；
    /// - 复制文字类本地只读动作离线可用，其余动作按登录/流式/能力开关禁用并给出原因。
    #[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
    pub struct ContextMenuCapabilities {
        pub is_logged_in: bool,
        pub is_streaming: bool,
        pub is_privacy_shielded: bool,
        pub can_edit_and_resend: bool,
    }

    // MARK: - 1. 用户提问气泡

    /// 用户提问气泡：复制提问正文 / 编辑后另发 / 复制引用材料清单 / 复制到新会话。
    ///
    /// `has_materials` 与 [`materials_text`] 同源解析，`Some` 即表示清单可复制。
    pub fn user_bubble(
        has_text: bool,
        has_materials: bool,
        can_copy_to_new_session: bool,
        capabilities: ContextMenuCapabilities,
    ) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let streaming = streaming_blocker(capabilities);
        vec![
            item(
                "user.copyText",
                "复制提问正文",
                has_text,
                Some("没有可复制的提问正文"),
                &[],
            ),
            item(
                "user.editAndResend",
                "编辑后另发",
                has_text && capabilities.can_edit_and_resend,
                Some("当前提问不可编辑重发"),
                &[login, streaming],
            ),
            item(
                "user.copyMaterials",
                "复制引用材料清单",
                has_materials,
                Some("这条提问没有引用材料"),
                &[],
            ),
            item(
                "user.copyToNewSession",
                "复制到新会话",
                has_text && can_copy_to_new_session,
                Some("当前界面未提供复制到新会话"),
                &[login, streaming],
            ),
        ]
    }

    /// 提问引用材料清单文本：与气泡 meta 行同源（`Transcript::user_bubble` 解析出的引用文件 /
    /// 选段 / 附件，附件空时回落到消息自带名单）；没有任何材料时返回 `None`。
    pub fn materials_text(message: &CopilotMessage) -> Option<String> {
        let parsed = Transcript::user_bubble(&message.id, &message.content);
        let attachments: Vec<String> = if parsed.attachment_names.is_empty() {
            message.attachment_names.clone()
        } else {
            parsed.attachment_names.clone()
        };
        let mut lines: Vec<String> = Vec::new();
        for reference in &parsed.refs {
            let kind = if reference.is_folder { "目录" } else { "文件" };
            lines.push(format!("引用{kind}：{}", reference.name));
        }
        if let Some(quote) = &parsed.quote {
            let excerpt = super::truncate_chars(&quote.text.replace('\n', " "), 60);
            lines.push(format!("选段：{excerpt}（{}）", quote.name));
        }
        if !attachments.is_empty() {
            lines.push(format!("附件：{}", attachments.join("、")));
        }
        (!lines.is_empty()).then(|| lines.join("\n"))
    }

    // MARK: - 2. 助手整行

    /// 助手整行：复制 Markdown / 复制纯文本 / 取回到草稿 / 编辑后另发 / 复制到新会话 /
    /// 重新生成 / 继续写 / 有帮助 / 没帮助。
    ///
    /// `has_server_id` 是「已落库」判据：未落库的回答不能重生成 / 续写 / 评价，与
    /// `BotTab::regenerate` 等运行期守卫同一口径。
    #[allow(clippy::too_many_arguments)]
    pub fn assistant_row(
        has_content: bool,
        has_server_id: bool,
        can_regenerate: bool,
        can_continue: bool,
        can_insert_to_draft: bool,
        can_copy_to_new_session: bool,
        capabilities: ContextMenuCapabilities,
    ) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        let login = login_blocker(capabilities);
        let streaming = streaming_blocker(capabilities);
        let copy_reason = "这条回答没有可复制的正文";
        let regenerate_reason = if has_server_id {
            "当前回答不可重新生成"
        } else {
            "这条回答还没落库，暂时不能重新生成"
        };
        let continue_reason = if has_server_id {
            "当前回答不可继续写"
        } else {
            "这条回答还没落库，暂时不能续写"
        };
        vec![
            item(
                "assistant.copyMarkdown",
                "复制 Markdown",
                has_content,
                Some(copy_reason),
                &[],
            ),
            item(
                "assistant.copyPlainText",
                "复制纯文本",
                has_content,
                Some(copy_reason),
                &[],
            ),
            item(
                "assistant.insertToDraft",
                "取回到草稿",
                has_content && can_insert_to_draft,
                Some("当前界面未提供取回到草稿"),
                &[login, streaming],
            ),
            item(
                "assistant.editAndResend",
                "编辑后另发",
                has_content && capabilities.can_edit_and_resend,
                Some("当前界面未提供编辑后另发"),
                &[login, streaming],
            ),
            item(
                "assistant.copyToNewSession",
                "复制到新会话",
                has_content && can_copy_to_new_session,
                Some("当前界面未提供复制到新会话"),
                &[login, streaming],
            ),
            item(
                "assistant.regenerate",
                "重新生成",
                has_server_id && can_regenerate,
                Some(regenerate_reason),
                &[login, streaming],
            ),
            item(
                "assistant.continueWriting",
                "继续写",
                has_server_id && can_continue,
                Some(continue_reason),
                &[login, streaming],
            ),
            item(
                "assistant.rateUp",
                "👍 有帮助",
                has_server_id,
                Some("当前回答不可评价"),
                &[login],
            ),
            item(
                "assistant.rateDown",
                "👎 没帮助",
                has_server_id,
                Some("当前回答不可评价"),
                &[login],
            ),
        ]
    }

    /// 回答是否满足「继续写」前置条件：结束原因为截断/取消，或已有正文。
    pub fn can_continue_answer(message: &CopilotMessage) -> bool {
        message
            .finish_reason
            .as_deref()
            .map(|reason| matches!(reason, "cancelled" | "truncated" | "length" | "max_tokens"))
            .unwrap_or(false)
            || !message.content.trim().is_empty()
    }

    // MARK: - 3. 代码块

    /// 代码块：复制代码（Linux 暂不支持另存为脚本文件，对应项不进矩阵）。
    pub fn code_block(
        has_code: bool,
        capabilities: ContextMenuCapabilities,
    ) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        vec![item(
            "code.copy",
            "复制代码",
            has_code,
            Some("这个代码块没有可复制的代码"),
            &[],
        )]
    }

    // MARK: - 4. 表格卡

    /// 表格卡：复制整表（TSV）。
    pub fn table_card(
        tsv_text: &str,
        capabilities: ContextMenuCapabilities,
    ) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        vec![item(
            "table.copyTSV",
            "复制表格（TSV）",
            !tsv_text.trim().is_empty(),
            Some("表格为空"),
            &[],
        )]
    }

    // MARK: - 5. [Kn] 引用胶囊

    /// 引用胶囊：复制标准法律引注（`Citation` 没有冲突/原件标记，这两类门禁不进矩阵）。
    pub fn citation_chip(
        citation: &Citation,
        capabilities: ContextMenuCapabilities,
    ) -> Vec<ContextActionItem> {
        if capabilities.is_privacy_shielded {
            return Vec::new();
        }
        vec![item(
            "citation.copyLegalCitation",
            "复制标准法律引注",
            legal_citation(citation).is_some(),
            Some("这条来源没有可复制的引注"),
            &[],
        )]
    }

    /// 标准法律引注文本（对齐 Apple `LegalCitationFormatter.format(citation:)`）：
    /// `见证据3《购销合同》第12.2条`。条款优先于页码（Linux `Citation` 没有 Apple 的 PDF 页锚，
    /// 故无「第 N 页第 X 条」这种组合）；仅 statute / judgment 的页码
    /// 是打印页（第 N 页），其余 kind 的页码是解析分段（第 N 段）；没有可信定位时只列编号与名称。
    pub fn legal_citation(citation: &Citation) -> Option<String> {
        let number = citation.cite_no.max(0);
        let name = sanitized_inline(&citation.name, MAX_NAME_LENGTH);
        if number == 0 && name.is_none() {
            return None;
        }
        let prefix = if number > 0 {
            format!("见证据{number}")
        } else {
            "见证据".to_string()
        };
        let titled = name.map(|name| format!("《{name}》")).unwrap_or_default();
        let location = citation_location_text(
            &citation.kind,
            citation.page,
            citation.clause.as_deref(),
        );
        Some(format!("{prefix}{titled}{location}"))
    }

    /// 引用名称最大长度（超出以省略号截断，对齐 Apple `LegalCitationFormatter.maxNameLength`）。
    pub const MAX_NAME_LENGTH: usize = 80;
    /// 条款最大长度（超出以省略号截断，对齐 Apple `LegalCitationFormatter` 的条款口径）。
    pub const MAX_CLAUSE_LENGTH: usize = 24;

    fn citation_location_text(kind: &str, page: Option<i32>, clause: Option<&str>) -> String {
        if let Some(clause) = sanitized_inline(clause.unwrap_or(""), MAX_CLAUSE_LENGTH) {
            return clause_text(&clause);
        }
        let Some(page) = page.filter(|page| *page > 0) else {
            return String::new();
        };
        if is_printed_page_kind(kind) {
            format!("第{page}页")
        } else {
            format!("第{page}段")
        }
    }

    fn is_printed_page_kind(kind: &str) -> bool {
        let normalized = kind.trim().to_lowercase();
        normalized == "statute" || normalized == "judgment"
    }

    fn clause_text(cleaned: &str) -> String {
        if cleaned.starts_with('第') {
            return cleaned.to_string();
        }
        if cleaned.ends_with('条') {
            return format!("第{cleaned}");
        }
        format!("第{cleaned}条")
    }

    /// 单行化清洗 + 控制字符过滤 + 超长截断（含省略号，总长不超过 `max_length`）。
    fn sanitized_inline(raw: &str, max_length: usize) -> Option<String> {
        let collapsed = raw
            .split_whitespace()
            .collect::<Vec<_>>()
            .join(" ");
        let cleaned: String = collapsed
            .chars()
            .filter(|ch| !ch.is_control())
            .collect();
        if cleaned.is_empty() {
            return None;
        }
        let limit = max_length.max(1);
        if cleaned.chars().count() <= limit {
            return Some(cleaned);
        }
        if limit == 1 {
            return Some("…".to_string());
        }
        let mut truncated: String = cleaned.chars().take(limit - 1).collect();
        truncated.push('…');
        Some(truncated)
    }

    // MARK: - 共用门禁

    /// 组装单个菜单项：`enabled` 与各 `blockers` 全部通过才可点；禁用原因先取第一个 blocker，
    /// 再落到 `reason`，最后落到兜底文案（对齐 Apple `ContextMenuPlanner.item`）。
    fn item(
        id: &'static str,
        title: &'static str,
        enabled: bool,
        reason: Option<&'static str>,
        blockers: &[Option<&'static str>],
    ) -> ContextActionItem {
        let blocker = blockers.iter().flatten().copied().next();
        let is_enabled = enabled && blocker.is_none();
        ContextActionItem {
            id,
            title,
            is_enabled,
            disabled_reason: (!is_enabled).then(|| blocker.or(reason).unwrap_or(DISABLED_FALLBACK_REASON)),
        }
    }

    fn login_blocker(capabilities: ContextMenuCapabilities) -> Option<&'static str> {
        (!capabilities.is_logged_in).then_some(LOGIN_BLOCKER)
    }

    fn streaming_blocker(capabilities: ContextMenuCapabilities) -> Option<&'static str> {
        capabilities.is_streaming.then_some(STREAMING_BLOCKER)
    }
}

#[cfg(test)]
mod tests {
    use super::{
        context_menu, context_menu_gesture_phase, content_fingerprint, device_tool_bar_text,
        message_digest, pending_entries, should_pace_stream, shows_loading_history,
    };
    use fachuan_core::device_tool::{LocalDeviceToolRequest, PendingDeviceToolCall};
    use fachuan_core::{Citation, CopilotMessage, PendingApproval};

    /// 白名单内的本机工具请求（参数同后端 `device_tool_call` 帧）。
    fn device_call(call_id: &str, tool: &str, args: serde_json::Value) -> PendingDeviceToolCall {
        let map = args.as_object().cloned().unwrap_or_default();
        PendingDeviceToolCall {
            call_id: call_id.to_string(),
            request: LocalDeviceToolRequest::new(call_id, tool, map, true).expect("白名单工具"),
            session_id: "s-1".to_string(),
            scope_name: String::new(),
        }
    }

    /// 已授权目录时，确认条展示「已授权参考目录：<名>」且允许执行可用。
    #[test]
    fn device_tool_bar_shows_scope_name_when_authorized() {
        let call = device_call(
            "call-1",
            "local_folder_list_and_grep",
            serde_json::json!({"subpath": "参考", "keyword": "条款"}),
        );
        let text = device_tool_bar_text(&call, Some("参考"));
        assert_eq!(text.tool_display_name, "本地目录检索");
        assert_eq!(text.operation_summary, "在「参考」内检索关键词「条款」");
        assert_eq!(text.scope_line, "已授权参考目录：参考");
        assert!(text.scope_authorized);
        assert!(text.can_allow());
    }

    /// 未授权（或入队后被收权）时只给固定告警，不允许执行；快照里的旧目录名不算授权。
    #[test]
    fn device_tool_bar_warns_when_scope_missing() {
        let mut call = device_call(
            "call-2",
            "local_vision_ocr_extract",
            serde_json::json!({"path": "材料/a.pdf", "page": 2}),
        );
        call.scope_name = "参考".to_string();
        for scope in [None, Some(""), Some("   ")] {
            let text = device_tool_bar_text(&call, scope);
            assert_eq!(text.scope_line, "未授权本机参考目录", "scope={scope:?}");
            assert!(!text.scope_authorized);
            assert!(!text.can_allow());
            assert_eq!(text.operation_summary, "识别「材料/a.pdf」第 2 页文字");
        }
    }

    /// 确认条贴在待确认区顶部，审批/提问依次排后；未授权状态下不渲染旧的目录名。
    #[test]
    fn pending_entries_puts_device_bar_first() {
        let calls = vec![device_call(
            "call-1",
            "local_folder_list_and_grep",
            serde_json::json!({"keyword": "条款"}),
        )];
        let approvals = vec![PendingApproval {
            approval_id: "ap-1".to_string(),
            ..PendingApproval::default()
        }];
        let entries = pending_entries(&calls, &approvals, &[], None);
        let keys: Vec<&str> = entries.iter().map(|entry| entry.key.as_str()).collect();
        assert_eq!(keys, vec!["dt:call-1", "ap:ap-1"]);
        assert!(matches!(entries[0].item, super::PendingItem::DeviceTool(_)));
        // 未授权时 digest 的授权目录位为空（末尾 `:`），不得夹带任何目录名。
        assert!(entries[0].digest.ends_with(':'));
    }

    /// 授权 / 撤销目录后 digest 必须变化，否则 reconcile 会跳过重建，确认条仍显示旧状态。
    #[test]
    fn pending_entries_digest_changes_when_scope_authorized() {
        let calls = vec![device_call(
            "call-1",
            "local_folder_list_and_grep",
            serde_json::json!({"keyword": "条款"}),
        )];
        let unauthorized = pending_entries(&calls, &[], &[], None);
        let authorized = pending_entries(&calls, &[], &[], Some("参考"));
        assert_ne!(unauthorized[0].digest, authorized[0].digest);
        assert!(authorized[0].digest.ends_with("参考"));
    }

    /// 队列变化（新增请求 / 参数变化）时 digest 必须变化，确认条跟着刷新。
    #[test]
    fn pending_entries_digest_tracks_queue_changes() {
        let single = vec![device_call(
            "call-1",
            "local_folder_list_and_grep",
            serde_json::json!({"keyword": "条款"}),
        )];
        let deeper = vec![
            device_call(
                "call-1",
                "local_folder_list_and_grep",
                serde_json::json!({"keyword": "条款"}),
            ),
            device_call(
                "call-2",
                "local_docx_export_with_template",
                serde_json::json!({"template_path": "t.docx", "output_path": "out.docx"}),
            ),
        ];
        let other_args = vec![device_call(
            "call-1",
            "local_folder_list_and_grep",
            serde_json::json!({"keyword": "违约金"}),
        )];
        let single_entries = pending_entries(&single, &[], &[], Some("参考"));
        let deeper_entries = pending_entries(&deeper, &[], &[], Some("参考"));
        let other_entries = pending_entries(&other_args, &[], &[], Some("参考"));
        assert_eq!(deeper_entries.len(), 2);
        assert_ne!(single_entries[0].digest, other_entries[0].digest);
        assert_eq!(deeper_entries[0].digest, single_entries[0].digest);
        assert_eq!(deeper_entries[1].key, "dt:call-2");
    }

    /// 已登录、空闲、可编辑重发的能力基准；各用例只改自己关心的位。
    fn signed_in() -> context_menu::ContextMenuCapabilities {
        context_menu::ContextMenuCapabilities {
            is_logged_in: true,
            is_streaming: false,
            is_privacy_shielded: false,
            can_edit_and_resend: true,
        }
    }

    fn item<'a>(
        items: &'a [context_menu::ContextActionItem],
        id: &str,
    ) -> &'a context_menu::ContextActionItem {
        items
            .iter()
            .find(|item| item.id == id)
            .unwrap_or_else(|| panic!("菜单里没有 {id}"))
    }

    /// 隐私遮罩下所有规划器一律返回空（菜单隐藏），绝不暴露案名/正文相关动作（对齐 Apple）。
    #[test]
    fn privacy_shield_hides_every_menu() {
        let caps = context_menu::ContextMenuCapabilities {
            is_privacy_shielded: true,
            ..signed_in()
        };
        assert!(context_menu::user_bubble(true, true, true, caps).is_empty());
        assert!(context_menu::assistant_row(true, true, true, true, true, true, caps).is_empty());
        assert!(context_menu::code_block(true, caps).is_empty());
        assert!(context_menu::table_card("a\tb", caps).is_empty());
        let citation = Citation {
            cite_no: 1,
            name: "民法典".to_string(),
            ..Citation::default()
        };
        assert!(context_menu::citation_chip(&citation, caps).is_empty());
    }

    /// 用户气泡：本地只读的复制不靠登录；写入类动作未登录一律禁用并给出「请先登录」，
    /// 没有引用材料 / 没有正文时各自给出具体原因。
    #[test]
    fn user_bubble_menu_reasons_and_login_gate() {
        let items = context_menu::user_bubble(true, false, true, signed_in());
        assert!(item(&items, "user.copyText").is_enabled);
        assert!(item(&items, "user.editAndResend").is_enabled);
        assert!(item(&items, "user.copyToNewSession").is_enabled);
        let materials = item(&items, "user.copyMaterials");
        assert!(!materials.is_enabled);
        assert_eq!(materials.disabled_reason, Some("这条提问没有引用材料"));

        let logged_out = context_menu::ContextMenuCapabilities {
            is_logged_in: false,
            ..signed_in()
        };
        let items = context_menu::user_bubble(false, false, true, logged_out);
        let copy = item(&items, "user.copyText");
        assert!(!copy.is_enabled);
        assert_eq!(copy.disabled_reason, Some("没有可复制的提问正文"));
        let edit = item(&items, "user.editAndResend");
        assert_eq!(edit.disabled_reason, Some(context_menu::LOGIN_BLOCKER));
        assert_eq!(
            item(&items, "user.copyToNewSession").disabled_reason,
            Some(context_menu::LOGIN_BLOCKER)
        );

        // 流式生成中 blocker 优先于「当前界面未提供」类原因（对齐 Apple blockers 顺序）。
        let streaming = context_menu::ContextMenuCapabilities {
            is_streaming: true,
            ..signed_in()
        };
        let items = context_menu::user_bubble(true, true, true, streaming);
        assert_eq!(
            item(&items, "user.editAndResend").disabled_reason,
            Some(context_menu::STREAMING_BLOCKER)
        );
    }

    /// 助手行：未落库（无 server_id）的回答不能重生成 / 续写 / 评价，禁用原因是
    /// 与 `BotTab::regenerate` 守卫同一口径的「还没落库」而不是笼统的不可用。
    #[test]
    fn assistant_row_gates_on_server_id_and_capabilities() {
        let local = context_menu::assistant_row(true, false, true, true, true, true, signed_in());
        assert!(item(&local, "assistant.copyMarkdown").is_enabled);
        assert!(item(&local, "assistant.copyPlainText").is_enabled);
        assert!(item(&local, "assistant.insertToDraft").is_enabled);
        assert!(item(&local, "assistant.copyToNewSession").is_enabled);
        for id in [
            "assistant.regenerate",
            "assistant.continueWriting",
            "assistant.rateUp",
            "assistant.rateDown",
        ] {
            assert!(!item(&local, id).is_enabled, "{id} 未落库不应可点");
        }
        assert_eq!(
            item(&local, "assistant.regenerate").disabled_reason,
            Some("这条回答还没落库，暂时不能重新生成")
        );
        assert_eq!(
            item(&local, "assistant.continueWriting").disabled_reason,
            Some("这条回答还没落库，暂时不能续写")
        );

        // 落库后：重生成 / 继续写看能力开关，「继续写」不可用时留在原位并给出原因（不再默默消失）。
        let settled =
            context_menu::assistant_row(true, true, false, false, true, true, signed_in());
        assert!(!item(&settled, "assistant.regenerate").is_enabled);
        assert_eq!(
            item(&settled, "assistant.regenerate").disabled_reason,
            Some("当前回答不可重新生成")
        );
        assert_eq!(
            item(&settled, "assistant.continueWriting").disabled_reason,
            Some("当前回答不可继续写")
        );
        assert!(item(&settled, "assistant.rateUp").is_enabled);

        // 助手行不提供「编辑后另发」通道：留在原位、置灰、原因写进 a11y 文案。
        let no_edit = context_menu::ContextMenuCapabilities {
            can_edit_and_resend: false,
            ..signed_in()
        };
        let items = context_menu::assistant_row(true, true, true, true, true, true, no_edit);
        let edit = item(&items, "assistant.editAndResend");
        assert!(!edit.is_enabled);
        assert_eq!(edit.a11y_label(), "编辑后另发（当前界面未提供编辑后另发）");
        assert_eq!(item(&items, "assistant.insertToDraft").a11y_label(), "取回到草稿");
    }

    /// 空代码块 / 空表格的复制项禁用并给出具体原因；有内容则可用。
    #[test]
    fn code_block_and_table_copy_items_explain_empty_content() {
        let empty_code = context_menu::code_block(false, signed_in());
        let copy = item(&empty_code, "code.copy");
        assert!(!copy.is_enabled);
        assert_eq!(copy.disabled_reason, Some("这个代码块没有可复制的代码"));
        assert!(item(&context_menu::code_block(true, signed_in()), "code.copy").is_enabled);

        let blank_table = context_menu::table_card("  \n\t ", signed_in());
        let copy_tsv = item(&blank_table, "table.copyTSV");
        assert!(!copy_tsv.is_enabled);
        assert_eq!(copy_tsv.disabled_reason, Some("表格为空"));
        assert!(
            item(&context_menu::table_card("列\t值", signed_in()), "table.copyTSV").is_enabled
        );
    }

    /// 引用胶囊：标准法律引注按 Apple `LegalCitationFormatter` 的口径格式化；
    /// 没有编号也没有名称的引用没有可复制引注，禁用并给出原因。
    #[test]
    fn citation_chip_formats_legal_citation_and_explains_empty() {
        let statute = Citation {
            cite_no: 3,
            kind: "statute".to_string(),
            name: "购销合同".to_string(),
            page: Some(4),
            clause: Some("12.2".to_string()),
            ..Citation::default()
        };
        assert_eq!(
            context_menu::legal_citation(&statute).as_deref(),
            Some("见证据3《购销合同》第12.2条")
        );
        assert!(item(
            &context_menu::citation_chip(&statute, signed_in()),
            "citation.copyLegalCitation"
        )
        .is_enabled);

        // 无条款时：statute / judgment 的页码是打印页，其余 kind 是解析分段。
        let printed = Citation {
            cite_no: 2,
            kind: "judgment".to_string(),
            name: "判决书".to_string(),
            page: Some(7),
            ..Citation::default()
        };
        assert_eq!(
            context_menu::legal_citation(&printed).as_deref(),
            Some("见证据2《判决书》第7页")
        );
        let excerpt = Citation {
            cite_no: 2,
            kind: "excerpt".to_string(),
            name: "笔录".to_string(),
            page: Some(7),
            ..Citation::default()
        };
        assert_eq!(
            context_menu::legal_citation(&excerpt).as_deref(),
            Some("见证据2《笔录》第7段")
        );

        let blank = Citation::default();
        assert_eq!(context_menu::legal_citation(&blank), None);
        let items = context_menu::citation_chip(&blank, signed_in());
        let copy = item(&items, "citation.copyLegalCitation");
        assert!(!copy.is_enabled);
        assert_eq!(copy.disabled_reason, Some("这条来源没有可复制的引注"));
    }

    /// 提问引用材料清单与气泡 meta 行同源：引用块、选段、附件各自成行；无材料返回 None。
    #[test]
    fn materials_text_matches_bubble_metadata() {
        let plain = CopilotMessage {
            id: "u1".to_string(),
            content: "请帮我总结".to_string(),
            ..CopilotMessage::default()
        };
        assert_eq!(context_menu::materials_text(&plain), None);

        let with_materials = CopilotMessage {
            id: "u2".to_string(),
            content: "请帮我总结\n[已引用文件：虚构材料.txt (attachment_id=att-1, contract_id=7, subpath=\"dir/a.txt\")]\n[已上传附件：虚构附件.docx (attachment_id=att-2)]"
                .to_string(),
            ..CopilotMessage::default()
        };
        let text = context_menu::materials_text(&with_materials).expect("materials");
        assert!(text.contains("引用文件：虚构材料.txt"), "{text}");
        assert!(text.contains("附件：虚构附件.docx"), "{text}");
    }

    /// 「继续写」前置条件：截断/取消结束原因或已有正文；空回答且正常结束不可续写。
    #[test]
    fn can_continue_answer_reads_finish_reason_and_content() {
        let empty = CopilotMessage::default();
        assert!(!context_menu::can_continue_answer(&empty));
        let truncated = CopilotMessage {
            finish_reason: Some("truncated".to_string()),
            ..CopilotMessage::default()
        };
        assert!(context_menu::can_continue_answer(&truncated));
        let with_content = CopilotMessage {
            content: "结论".to_string(),
            finish_reason: Some("ok".to_string()),
            ..CopilotMessage::default()
        };
        assert!(context_menu::can_continue_answer(&with_content));
    }

    /// 正在加载历史时显示加载占位；草稿页不算加载（UX-252/252b）。
    #[test]
    fn shows_loading_history_matches_apple_condition() {
        assert!(shows_loading_history(false, true));
        assert!(!shows_loading_history(true, true), "草稿页不是加载历史");
        assert!(!shows_loading_history(false, false), "未在加载");
        assert!(!shows_loading_history(true, false), "草稿页且未加载");
    }

    /// Reduce Motion：gtk-enable-animations=false 时流式不再逐字放字（R1 P2⑤）。
    #[test]
    fn smooth_pacing_respects_reduced_motion() {
        assert!(should_pace_stream(true, true), "流式 + 动画开启 → 逐字放字");
        assert!(!should_pace_stream(true, false), "流式 + 减少动态效果 → 整段直出");
        assert!(!should_pace_stream(false, true), "非流式不逐字");
        assert!(!should_pace_stream(false, false));
    }

    /// 气泡右键菜单必须在 Capture 阶段抢占，否则会被 selectable Label 的原生右键菜单吞掉（R1 P1①）。
    #[test]
    fn bubble_context_menu_gesture_runs_in_capture_phase() {
        assert_eq!(
            context_menu_gesture_phase(),
            gtk4::PropagationPhase::Capture,
            "右键手势必须是 Capture 阶段，不能退回 Bubble"
        );
        assert_ne!(
            context_menu_gesture_phase(),
            gtk4::PropagationPhase::Bubble
        );
    }

    /// 指纹确定性 + 空串等于 FNV-1a 初始常量 + 同长度异内容可区分（UX-220）。
    #[test]
    fn content_fingerprint_distinguishes_same_length_text() {
        assert_eq!(content_fingerprint(""), 0xcbf29ce484222325);
        assert_eq!(content_fingerprint("abc"), content_fingerprint("abc"));
        assert_ne!(content_fingerprint("否"), content_fingerprint("是"));
    }

    /// 同长度替换内容 / 同长度换一条引用，digest 必须变化，否则 `refresh` 会跳过重绘（UX-220）。
    #[test]
    fn message_digest_changes_when_same_length_content_changes() {
        let base = CopilotMessage {
            id: "m1".to_string(),
            content: "合同有效".to_string(),
            ..CopilotMessage::default()
        };
        let content_replaced = CopilotMessage {
            content: "合同无效".to_string(),
            ..base.clone()
        };
        assert_eq!(base.content.len(), content_replaced.content.len());
        assert_ne!(message_digest(&base), message_digest(&content_replaced));

        let citation = |cite_no: i32| Citation {
            cite_no,
            name: "民法典".to_string(),
            ..Citation::default()
        };
        let with_citation = CopilotMessage {
            citations: vec![citation(1)],
            ..base.clone()
        };
        let citation_replaced = CopilotMessage {
            citations: vec![citation(2)],
            ..base.clone()
        };
        assert_ne!(
            message_digest(&with_citation),
            message_digest(&citation_replaced)
        );

        // 同 cite_no / name，只换定位信息（page）也必须让 digest 变化（UX-221）。
        let citation_page = |page: Option<i32>| Citation {
            cite_no: 1,
            name: "民法典".to_string(),
            page,
            ..Citation::default()
        };
        let page_one = CopilotMessage {
            citations: vec![citation_page(Some(1))],
            ..base.clone()
        };
        let page_two = CopilotMessage {
            citations: vec![citation_page(Some(2))],
            ..base.clone()
        };
        assert_ne!(message_digest(&page_one), message_digest(&page_two));

        // 指纹改为整结构 Debug 后，只改 `text` 这类非定位字段也必须让 digest 变化（UX-224）。
        let citation_text = |text: &str| Citation {
            cite_no: 1,
            name: "民法典".to_string(),
            text: Some(text.to_string()),
            ..Citation::default()
        };
        let text_one = CopilotMessage {
            citations: vec![citation_text("合同有效")],
            ..base.clone()
        };
        let text_two = CopilotMessage {
            citations: vec![citation_text("合同无效")],
            ..base.clone()
        };
        assert_ne!(message_digest(&text_one), message_digest(&text_two));

        // 无变化时 digest 保持稳定，避免无谓重绘。
        assert_eq!(message_digest(&base), message_digest(&base.clone()));
    }
}
