//! Message list: incremental per-message updates (no full tree teardown during
//! streaming), full block + inline Markdown rendering, PIT-007 smooth streaming
//! pacing, smart stick-to-bottom scrolling with floating jump button, tool rows
//! (redaction + rewrite diff), and inline approval / question cards.

use std::cell::{Cell, RefCell};
use std::collections::{HashMap, HashSet};
use std::rc::Rc;
use std::sync::Arc;
use std::time::{Duration, Instant};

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
            || (messages.is_empty() && approvals.is_empty() && questions.is_empty());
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
        self.reconcile_pending(&approvals, &questions);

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
        approvals: &[PendingApproval],
        questions: &[PendingQuestion],
    ) {
        let mut desired: Vec<(String, String)> = Vec::with_capacity(approvals.len() + questions.len());
        for a in approvals {
            desired.push((
                format!("ap:{}", a.approval_id),
                format!(
                    "{}:{}:{}",
                    a.tool_name,
                    a.waiter_dead,
                    a.risk_level.as_deref().unwrap_or("")
                ),
            ));
        }
        for q in questions {
            desired.push((
                format!("q:{}", q.question_id),
                format!("{}:{}", q.questions.len(), q.timeout_seconds.unwrap_or(0.0)),
            ));
        }

        let unchanged = {
            let existing = self.pending_rows.borrow();
            existing.len() == desired.len()
                && existing
                    .iter()
                    .zip(desired.iter())
                    .all(|(row, (k, d))| row.key == *k && row.digest == *d)
        };
        if unchanged {
            return;
        }

        clear_box(&self.pending_box);
        self.pending_rows.borrow_mut().clear();
        self.countdowns.borrow_mut().clear();

        let mut next_rows = Vec::with_capacity(desired.len());
        for approval in approvals {
            let widget = self.approval_card(approval);
            self.pending_box.append(&widget);
            next_rows.push(RenderedPending {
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
            let widget = self.question_card(question);
            self.pending_box.append(&widget);
            next_rows.push(RenderedPending {
                key: format!("q:{}", question.question_id),
                digest: format!(
                    "{}:{}",
                    question.questions.len(),
                    question.timeout_seconds.unwrap_or(0.0)
                ),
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

        let mut items: Vec<(String, Box<dyn Fn()>)> = Vec::new();
        items.push((
            "重新生成".to_string(),
            {
                let on_regenerate = self.callbacks.on_regenerate.clone();
                let message = message.clone();
                let popover = popover.downgrade();
                Box::new(move || {
                    if let Some(popover) = popover.upgrade() {
                        popover.popdown();
                    }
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
                    let popover = popover.downgrade();
                    Box::new(move || {
                        if let Some(popover) = popover.upgrade() {
                            popover.popdown();
                        }
                        on_continue(message.clone());
                    })
                },
            ));
        }
        items.push((
            "复制 Markdown".to_string(),
            {
                let text = message.content.clone();
                let on_notice = self.callbacks.on_notice.clone();
                let popover = popover.downgrade();
                Box::new(move || {
                    if let Some(popover) = popover.upgrade() {
                        popover.popdown();
                    }
                    copy_to_clipboard(&text);
                    on_notice("已复制 Markdown".to_string());
                })
            },
        ));
        items.push((
            "复制纯文本".to_string(),
            {
                let text = fachuan_core::plain_text::MarkdownPlainText::render(&message.content);
                let on_notice = self.callbacks.on_notice.clone();
                let popover = popover.downgrade();
                Box::new(move || {
                    if let Some(popover) = popover.upgrade() {
                        popover.popdown();
                    }
                    copy_to_clipboard(&text);
                    on_notice("已复制纯文本".to_string());
                })
            },
        ));
        items.push((
            "取回到草稿".to_string(),
            {
                let on_edit = self.callbacks.on_edit_resend.clone();
                let message = message.clone();
                let popover = popover.downgrade();
                Box::new(move || {
                    if let Some(popover) = popover.upgrade() {
                        popover.popdown();
                    }
                    on_edit(message.clone());
                })
            },
        ));
        items.push((
            "复制到新会话".to_string(),
            {
                let on_new = self.callbacks.on_copy_new_session.clone();
                let message = message.clone();
                let popover = popover.downgrade();
                Box::new(move || {
                    if let Some(popover) = popover.upgrade() {
                        popover.popdown();
                    }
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
        // 右键落在可选文本 Label 上时，GtkLabel 自带的右键菜单（剪切/复制/粘贴）会先吞掉事件：
        // 必须在 Capture 阶段（自根向叶，先于子 Label 的 Bubble 阶段）拿到并 Claim 事件序列，
        // 自定义菜单才能覆盖整个气泡而不是只剩边缘可点（R1 P1①）。
        click.set_propagation_phase(context_menu_gesture_phase());
        click.set_button(3);
        click.connect_pressed(move |gesture, _, x, y| {
            // 抢占事件序列：子 Label 的文本菜单 / 手势收到 Denied 后不再弹原生菜单。
            gesture.set_state(gtk4::EventSequenceState::Claimed);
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
        MarkdownBlock::Code { language, text } => code_block_widget(language, text, on_notice),
        MarkdownBlock::Table { header, rows } => {
            table_block_widget(header, rows, known_opt, citations, on_notice)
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
        container.append(&block_widget(block, known_opt, citations, on_notice));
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
        container.append(&block_widget(block, known_opt, citations, on_notice));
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

    let copy_btn = gtk4::Button::with_label("复制代码");
    copy_btn.add_css_class("flat");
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

    let copy_tsv = gtk4::Button::with_label("复制表格");
    copy_tsv.add_css_class("flat");
    {
        let tsv = table_to_tsv(header, rows);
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
        // 弱引用：闭包挂在按钮上，按钮是 popover 子树 → 强持有 popover 会成环（审计 P2-1）。
        let popover_ref = popover.downgrade();
        button.connect_clicked(move |_| {
            if let Some(popover) = popover_ref.upgrade() {
                popover.popdown();
            }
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

#[cfg(test)]
mod tests {
    use super::{
        context_menu_gesture_phase, content_fingerprint, message_digest, should_pace_stream,
        shows_loading_history,
    };
    use fachuan_core::{Citation, CopilotMessage};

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
