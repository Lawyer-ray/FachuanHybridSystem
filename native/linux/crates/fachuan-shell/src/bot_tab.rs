//! Native Bot tab: orchestrates the session sidebar, message list and composer,
//! owns the draft state, and executes store/API actions.

use std::cell::RefCell;
use std::collections::HashSet;
use std::rc::Rc;
use std::sync::Arc;

use fachuan_core::{
    AgentSession, AgentSpec, CopilotMessage, PendingApproval, PendingQuestion, QuestionAnswerItem,
    ScopeKind, ScopeOption, SessionScope,
};
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};

use crate::app::AppContext;
use crate::composer::{Composer, ComposerCallbacks};
use crate::dialogs;
use crate::export_dialog::{self, ExportKind};
use crate::message_view::{MessageCallbacks, MessageList};
use crate::parity::{self, QuickFilter};
use crate::session_local::{self, SessionLocalState};
use crate::session_sidebar::{SessionSidebar, SidebarCallbacks};
use crate::skill_drawer;
use crate::task_center;

const SIDEBAR_WIDTH: i32 = 304;

/// Shared UI state for the Bot tab (owned by `BotTab`, mutated by children via
/// callbacks).
#[derive(Clone)]
pub struct BotState {
    pub selected_scope: SessionScope,
    pub draft_mode: bool,
    pub draft: DraftState,
    pub quick_filter: QuickFilter,
    pub search_query: String,
    pub local: SessionLocalState,
    pub account_key: String,
    pub account_display: String,
    pub scope_options: Vec<ScopeOption>,
    pub collapsed_groups: HashSet<String>,
    pub expanded_groups: HashSet<String>,
    pub archived_expanded: bool,
}

/// Composer run-config (backend / model / thinking level / background toggle).
/// Text, quote, mentions and attachments live in the core `DraftBook` (the
/// single source of truth) and are read back with `AppliedDraft::from_store`.
#[derive(Clone, Default)]
pub struct DraftState {
    pub backend: String,
    pub model: Option<String>,
    pub thinking: Option<String>,
    pub background: bool,
}

/// Snapshot of the core draft text for the current selection (chips are read
/// straight from the store by the composer).
#[derive(Clone, Default)]
pub struct AppliedDraft {
    pub text: String,
}

impl AppliedDraft {
    pub fn from_store(store: &fachuan_core::CopilotStore) -> Self {
        Self {
            text: store.draft().text,
        }
    }
}

impl BotState {
    fn new() -> Self {
        Self {
            selected_scope: SessionScope::chat(),
            draft_mode: true,
            draft: DraftState::default(),
            quick_filter: QuickFilter::Recent,
            search_query: String::new(),
            local: SessionLocalState::default(),
            account_key: String::new(),
            account_display: "未登录".to_string(),
            scope_options: Vec::new(),
            collapsed_groups: HashSet::new(),
            expanded_groups: HashSet::new(),
            archived_expanded: false,
        }
    }
}

/// Results of async actions that need to touch GTK widgets on the main thread.
#[allow(dead_code)]
enum BotOutcome {
    Notice(String),
    ClearComposer,
    Sent {
        session_id: String,
        scope: SessionScope,
        notice: Option<String>,
    },
    Failed(String),
}

#[derive(Clone)]
pub struct BotTab {
    pub root: gtk4::Paned,
    ctx: Arc<AppContext>,
    window: libadwaita::ApplicationWindow,
    state: Rc<RefCell<BotState>>,
    sidebar: Rc<SessionSidebar>,
    messages: Rc<MessageList>,
    composer: Composer,
    title_label: gtk4::Label,
    streaming_box: gtk4::Box,
    notice_label: gtk4::Label,
    notice_generation: Rc<RefCell<u64>>,
    approval_dialog: Rc<RefCell<Option<(String, gtk4::Window)>>>,
    question_dialog: Rc<RefCell<Option<(String, gtk4::Window)>>>,
    cached_title: Rc<RefCell<String>>,
    outcome_tx: async_channel::Sender<BotOutcome>,
    outcome_rx: async_channel::Receiver<BotOutcome>,
}

fn bot_cb<T: 'static>(
    slot: &Rc<RefCell<Option<BotTab>>>,
    handler: impl Fn(&BotTab, T) + 'static,
) -> Rc<dyn Fn(T)> {
    let slot = slot.clone();
    Rc::new(move |value: T| {
        let bot = slot.borrow().clone();
        if let Some(bot) = bot {
            handler(&bot, value);
        }
    })
}

fn bot_cb0(
    slot: &Rc<RefCell<Option<BotTab>>>,
    handler: impl Fn(&BotTab) + 'static,
) -> Rc<dyn Fn()> {
    let slot = slot.clone();
    Rc::new(move || {
        let bot = slot.borrow().clone();
        if let Some(bot) = bot {
            handler(&bot);
        }
    })
}

impl BotTab {
    pub fn clear_action_message(&self) {
        self.ctx.store.dismiss_error();
        self.notice_label.set_text("");
        self.notice_label.set_visible(false);
    }

    pub fn new(window: &libadwaita::ApplicationWindow, ctx: Arc<AppContext>) -> Self {
        let state = Rc::new(RefCell::new(BotState::new()));
        let slot: Rc<RefCell<Option<BotTab>>> = Rc::new(RefCell::new(None));
        let (outcome_tx, outcome_rx) = async_channel::unbounded::<BotOutcome>();

        let root = gtk4::Paned::new(Orientation::Horizontal);
        root.set_position(SIDEBAR_WIDTH);
        root.set_resize_start_child(false);
        root.set_shrink_start_child(false);
        root.set_hexpand(true);
        root.set_vexpand(true);

        // Chat column: session bar + notice + messages + composer.
        let chat_column = gtk4::Box::new(Orientation::Vertical, 0);
        chat_column.set_hexpand(true);
        chat_column.set_vexpand(true);

        let session_bar = gtk4::Box::new(Orientation::Horizontal, 8);
        session_bar.set_margin_top(6);
        session_bar.set_margin_bottom(6);
        session_bar.set_margin_start(10);
        session_bar.set_margin_end(10);

        let sidebar_toggle = gtk4::Button::with_label("☰");
        sidebar_toggle.add_css_class("flat");
        sidebar_toggle.set_tooltip_text(Some("折叠/展开会话列表"));
        session_bar.append(&sidebar_toggle);

        let title_label = gtk4::Label::new(Some("新对话"));
        title_label.add_css_class("heading");
        title_label.set_xalign(0.0);
        title_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        title_label.set_hexpand(true);
        session_bar.append(&title_label);

        let streaming_box = gtk4::Box::new(Orientation::Horizontal, 4);
        streaming_box.set_visible(false);
        let streaming_spinner = gtk4::Spinner::new();
        streaming_spinner.start();
        let streaming_label = gtk4::Label::new(Some("生成中"));
        streaming_label.add_css_class("dim-label");
        streaming_box.append(&streaming_spinner);
        streaming_box.append(&streaming_label);
        session_bar.append(&streaming_box);

        let export_button = gtk4::MenuButton::new();
        export_button.set_icon_name("document-save-symbolic");
        export_button.add_css_class("flat");
        export_button.set_tooltip_text(Some("导出 / 复制会话"));
        session_bar.append(&export_button);
        chat_column.append(&session_bar);

        let notice_label = gtk4::Label::new(None);
        notice_label.add_css_class("dim-label");
        notice_label.set_xalign(0.0);
        notice_label.set_margin_start(14);
        notice_label.set_margin_end(14);
        notice_label.set_wrap(true);
        notice_label.set_visible(false);
        chat_column.append(&notice_label);

        // Sidebar callbacks.
        let sidebar_callbacks = SidebarCallbacks {
            on_select_session: bot_cb(&slot, |bot, id: String| bot.select_session(&id)),
            on_new_draft: bot_cb(&slot, |bot, scope: SessionScope| bot.new_draft(scope)),
            on_changed: bot_cb0(&slot, BotTab::refresh_ui),
            on_logout: {
                let auth = ctx.auth.clone();
                let runtime = ctx.runtime.handle().clone();
                Rc::new(move || {
                    let auth = auth.clone();
                    runtime.spawn(async move {
                        auth.logout().await;
                    });
                })
            },
            on_rename: bot_cb(&slot, |bot, session: AgentSession| bot.rename_session(session)),
            on_delete: bot_cb(&slot, |bot, session: AgentSession| bot.delete_session(session)),
        };
        let sidebar = Rc::new(SessionSidebar::new(
            ctx.clone(),
            state.clone(),
            sidebar_callbacks,
        ));

        // Message list callbacks.
        let message_callbacks = MessageCallbacks {
            on_edit_resend: bot_cb(&slot, |bot, message: CopilotMessage| bot.edit_resend(message)),
            on_copy_new_session: bot_cb(&slot, |bot, message: CopilotMessage| {
                bot.copy_to_new_session(message)
            }),
            on_regenerate: bot_cb(&slot, |bot, message: CopilotMessage| bot.regenerate(message)),
            on_continue: bot_cb(&slot, |bot, message: CopilotMessage| bot.continue_answer(message)),
            on_approve: {
                let store = ctx.store.clone();
                let runtime = ctx.runtime.handle().clone();
                Rc::new(move |approval_id: String, approved: bool, reason: String| {
                    let store = store.clone();
                    let approval_id = approval_id.clone();
                    runtime.spawn(async move {
                        store.approve(&approval_id, approved, &reason).await;
                    });
                })
            },
            on_answer: {
                let store = ctx.store.clone();
                let runtime = ctx.runtime.handle().clone();
                Rc::new(
                    move |question_id: String, answers: Vec<QuestionAnswerItem>, skipped: bool| {
                        let store = store.clone();
                        let question_id = question_id.clone();
                        runtime.spawn(async move {
                            store.answer(&question_id, answers, skipped).await;
                        });
                    },
                )
            },
            on_cancel_tool: bot_cb(&slot, |bot, tool_call_id: String| {
                bot.cancel_tool(tool_call_id)
            }),
            on_rate: {
                let store = ctx.store.clone();
                let runtime = ctx.runtime.handle().clone();
                Rc::new(move |message_id: i64, rating: &'static str| {
                    let store = store.clone();
                    runtime.spawn(async move {
                        store.rate(message_id, rating).await;
                    });
                })
            },
            on_load_older: {
                let store = ctx.store.clone();
                let runtime = ctx.runtime.handle().clone();
                Rc::new(move || {
                    let store = store.clone();
                    runtime.spawn(async move {
                        store.load_older_history().await;
                    });
                })
            },
            on_notice: bot_cb(&slot, |bot, message: String| bot.show_notice(message)),
            on_open_approval_window: bot_cb(&slot, |bot, approval: PendingApproval| {
                bot.open_approval_dialog(approval)
            }),
            on_open_question_window: bot_cb(&slot, |bot, question: PendingQuestion| {
                bot.open_question_dialog(question)
            }),
        };
        let messages = Rc::new(MessageList::new(ctx.clone(), message_callbacks));

        // Composer callbacks.
        let composer_callbacks = ComposerCallbacks {
            on_send: bot_cb0(&slot, BotTab::send_draft),
            on_stop: {
                let store = ctx.store.clone();
                let runtime = ctx.runtime.handle().clone();
                Rc::new(move || {
                    let store = store.clone();
                    runtime.spawn(async move {
                        store.stop().await;
                    });
                })
            },
            on_steer: bot_cb(&slot, |bot, text: String| bot.steer(text, false)),
            on_follow_up: bot_cb(&slot, |bot, text: String| bot.steer(text, true)),
            on_compact: {
                let store = ctx.store.clone();
                let runtime = ctx.runtime.handle().clone();
                Rc::new(move || {
                    let store = store.clone();
                    runtime.spawn(async move {
                        store.compact().await;
                    });
                })
            },
            on_open_skills: bot_cb0(&slot, BotTab::open_skill_drawer),
            on_pick_mention: Rc::new(|_: fachuan_core::mention::MentionCandidate| {}),
            on_changed: bot_cb0(&slot, BotTab::refresh_ui),
            on_notice: bot_cb(&slot, |bot, message: String| bot.show_notice(message)),
        };
        let composer = Composer::new(ctx.clone(), state.clone(), window, composer_callbacks);

        let bot = Self {
            root: root.clone(),
            ctx,
            window: window.clone(),
            state,
            sidebar,
            messages,
            composer,
            title_label,
            streaming_box,
            notice_label,
            notice_generation: Rc::new(RefCell::new(0)),
            approval_dialog: Rc::new(RefCell::new(None)),
            question_dialog: Rc::new(RefCell::new(None)),
            cached_title: Rc::new(RefCell::new(String::new())),
            outcome_tx,
            outcome_rx,
        };
        *slot.borrow_mut() = Some(bot.clone());

        let messages_root = bot.messages.root.clone();
        chat_column.append(&messages_root);

        let clamp = libadwaita::Clamp::new();
        clamp.set_maximum_size(780);
        clamp.set_tightening_threshold(680);
        clamp.set_hexpand(true);
        clamp.set_margin_start(12);
        clamp.set_margin_end(12);
        clamp.set_margin_bottom(12);
        clamp.set_child(Some(&bot.composer.root));
        chat_column.append(&clamp);

        {
            let root = root.clone();
            sidebar_toggle.connect_clicked(move |_| {
                if root.position() > 0 {
                    root.set_position(0);
                } else {
                    root.set_position(SIDEBAR_WIDTH);
                }
            });
        }

        // Export menu.
        {
            let slot = slot.clone();
            let popover = gtk4::Popover::new();
            let menu = gtk4::Box::new(Orientation::Vertical, 2);
            menu.set_margin_top(6);
            menu.set_margin_bottom(6);
            menu.set_margin_start(6);
            menu.set_margin_end(6);
            for (label, kind) in [
                ("导出 Markdown…", Some(ExportKind::Markdown)),
                ("导出纯文本…", Some(ExportKind::PlainText)),
                ("复制纯文本", None),
            ] {
                let button = gtk4::Button::with_label(label);
                button.add_css_class("flat");
                button.set_halign(Align::Fill);
                if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
                    inner.set_xalign(0.0);
                }
                let popover_ref = popover.clone();
                let slot = slot.clone();
                button.connect_clicked(move |_| {
                    popover_ref.popdown();
                    let bot = slot.borrow().clone();
                    if let Some(bot) = bot {
                        bot.export_session(kind);
                    }
                });
                menu.append(&button);
            }
            popover.set_child(Some(&menu));
            export_button.set_popover(Some(&popover));
        }

        root.set_start_child(Some(&bot.sidebar.root));
        root.set_end_child(Some(&chat_column));

        bot.update_state();
        bot
    }

    // MARK: - Account / lifecycle

    pub fn set_account(&self, username: &str, display: &str) {
        {
            let mut state = self.state.borrow_mut();
            state.account_key = username.to_string();
            state.account_display = display.to_string();
            state.local = session_local::load(username);
            state.draft_mode = true;
            state.selected_scope = SessionScope::chat();
            state.draft = DraftState::default();
            state.collapsed_groups.clear();
            state.expanded_groups.clear();
            state.archived_expanded = false;
        }
        self.sync_composer_from_store();
        self.composer.refresh_controls();
        self.refresh_ui();
    }

    pub fn reset_on_logout(&self) {
        self.close_dialogs();
        {
            let mut state = self.state.borrow_mut();
            state.account_key.clear();
            state.account_display = "未登录".to_string();
            state.local = SessionLocalState::default();
            state.draft_mode = true;
            state.selected_scope = SessionScope::chat();
            state.draft = DraftState::default();
            state.scope_options.clear();
            state.quick_filter = QuickFilter::Recent;
            state.search_query = String::new();
        }
        self.composer.clear_text();
        self.sidebar.clear_search();
        self.cached_title.replace(String::new());
        self.refresh_ui();
    }

    pub fn close_dialogs(&self) {
        if let Some((_, dialog)) = self.approval_dialog.borrow_mut().take() {
            dialog.close();
        }
        if let Some((_, dialog)) = self.question_dialog.borrow_mut().take() {
            dialog.close();
        }
    }

    pub fn focus_search(&self) {
        self.sidebar.focus_search();
    }

    pub fn new_draft_in_current_scope(&self) {
        let scope = self.state.borrow().selected_scope.clone();
        self.new_draft(scope);
    }

    pub fn apply_scope_options(&self, options: Vec<ScopeOption>) {
        self.state.borrow_mut().scope_options = options;
        self.refresh_ui();
    }

    pub fn refresh_backends(&self) {
        self.composer.refresh_controls();
    }

    // MARK: - Store event hooks

    pub fn reload_sessions(&self) {
        self.refresh_ui();
    }

    pub fn reload_messages(&self) {
        self.update_state();
    }

    pub fn handle_approvals(&self) {
        let pending = self.active_approvals();
        if let Some((id, dialog)) = self.approval_dialog.borrow().as_ref() {
            if !pending.iter().any(|approval| &approval.approval_id == id) {
                dialog.close();
                self.approval_dialog.borrow_mut().take();
            }
        }
        self.update_state();
    }

    pub fn handle_questions(&self) {
        let pending = self.active_questions();
        if let Some((id, dialog)) = self.question_dialog.borrow().as_ref() {
            if !pending.iter().any(|question| &question.question_id == id) {
                dialog.close();
                self.question_dialog.borrow_mut().take();
            }
        }
        self.update_state();
    }

    /// Called from the 50ms UI poll: pushes store snapshots into the widgets.
    pub fn update_state(&self) {
        self.drain_outcomes();
        // A local draft that was just sent creates a session in the core store:
        // follow the selection so the UI leaves draft mode.
        {
            let active = self.ctx.store.active_session_id();
            let mut state = self.state.borrow_mut();
            if state.draft_mode && active.is_some() {
                state.draft_mode = false;
                if let Some(session) = active.and_then(|id| {
                    self.ctx
                        .store
                        .sessions()
                        .into_iter()
                        .find(|session| session.session_id == id)
                }) {
                    state.selected_scope = scope_of_session(&session);
                }
            } else if !state.draft_mode && active.is_none() {
                state.draft_mode = true;
            }
        }
        let (draft_mode, scope_label) = {
            let state = self.state.borrow();
            (state.draft_mode, parity::scope_label(&state.selected_scope))
        };
        self.messages.refresh(draft_mode, &scope_label);
        self.messages.tick();
        self.composer.update_state();
        self.refresh_title();
        self.refresh_sidebar();
        self.refresh_streaming_indicator();
    }

    fn drain_outcomes(&self) {
        while let Ok(outcome) = self.outcome_rx.try_recv() {
            match outcome {
                BotOutcome::Notice(message) => self.show_notice(message),
                BotOutcome::ClearComposer => self.composer.clear_text(),
                BotOutcome::Failed(message) => self.show_notice(message),
                BotOutcome::Sent {
                    session_id,
                    scope,
                    notice,
                } => {
                    self.enter_session(&session_id, &scope);
                    self.composer.clear_text();
                    self.after_send_clear();
                    if let Some(notice) = notice {
                        self.show_notice(notice);
                    }
                }
            }
        }
    }

    fn refresh_ui(&self) {
        self.refresh_sidebar();
        self.refresh_title();
        self.composer.update_state();
        let (draft_mode, scope_label) = {
            let state = self.state.borrow();
            (state.draft_mode, parity::scope_label(&state.selected_scope))
        };
        self.messages.refresh(draft_mode, &scope_label);
    }

    fn refresh_sidebar(&self) {
        let sessions = self.ctx.store.sessions();
        let draft_mode = self.state.borrow().draft_mode;
        let active = if draft_mode {
            None
        } else {
            self.ctx.store.active_session_id()
        };
        let mut pending_ids: HashSet<String> = HashSet::new();
        for approval in self.ctx.store.approvals() {
            if let Some(session_id) = approval.session_id {
                pending_ids.insert(session_id);
            }
        }
        for question in self.ctx.store.questions() {
            if !question.session_id.is_empty() {
                pending_ids.insert(question.session_id);
            }
        }
        let mut running_ids: HashSet<String> = HashSet::new();
        if self.ctx.store.is_streaming() {
            if let Some(active_id) = self.ctx.store.active_session_id() {
                running_ids.insert(active_id);
            }
        }
        self.sidebar
            .refresh(&sessions, active.as_deref(), &pending_ids, &running_ids);
    }

    fn refresh_title(&self) {
        let title = {
            let state = self.state.borrow();
            if state.draft_mode {
                format!("新对话 · {}", parity::scope_label(&state.selected_scope))
            } else {
                self.ctx
                    .store
                    .active_session_id()
                    .and_then(|id| {
                        self.ctx
                            .store
                            .sessions()
                            .into_iter()
                            .find(|session| session.session_id == id)
                    })
                    .map(|session| parity::display_title(&session))
                    .unwrap_or_else(|| "会话".to_string())
            }
        };
        if *self.cached_title.borrow() != title {
            self.cached_title.replace(title.clone());
            self.title_label.set_text(&title);
        }
    }

    fn refresh_streaming_indicator(&self) {
        self.streaming_box.set_visible(self.ctx.store.is_streaming());
    }

    fn active_approvals(&self) -> Vec<PendingApproval> {
        let active = self.ctx.store.active_session_id();
        self.ctx
            .store
            .approvals()
            .into_iter()
            .filter(|approval| match (&approval.session_id, &active) {
                (Some(session_id), Some(active_id)) => session_id == active_id,
                (None, _) => true,
                _ => false,
            })
            .collect()
    }

    fn active_questions(&self) -> Vec<PendingQuestion> {
        let active = self.ctx.store.active_session_id();
        self.ctx
            .store
            .questions()
            .into_iter()
            .filter(|question| active.as_deref() == Some(question.session_id.as_str()))
            .collect()
    }

    // MARK: - Notices

    pub fn show_notice(&self, message: impl Into<String>) {
        let text = message.into();
        self.notice_label.set_text(&text);
        self.notice_label.set_visible(true);
        let generation = {
            let mut generation = self.notice_generation.borrow_mut();
            *generation = generation.wrapping_add(1);
            *generation
        };
        let label = self.notice_label.clone();
        let counter = self.notice_generation.clone();
        glib::timeout_add_seconds_local_once(4, move || {
            if *counter.borrow() == generation {
                label.set_visible(false);
            }
        });
    }

    // MARK: - Session actions

    /// Flush the composer text into the core draft (debounced on edit, forced
    /// on switch/send/logout).
    fn save_current_text(&self) {
        let text = self.composer.text();
        let owner = self.ctx.store.draft_owner();
        if self.ctx.store.draft().text != text {
            self.ctx.store.set_draft_text(&text, &owner);
        }
        self.ctx.store.flush_drafts();
    }

    /// Pull the core draft (text + chips) into the composer widgets.
    fn sync_composer_from_store(&self) {
        let draft = AppliedDraft::from_store(&self.ctx.store);
        if self.composer.text() != draft.text {
            self.composer.set_text(&draft.text);
        }
        self.composer.refresh_mentions_display();
    }

    fn select_session(&self, session_id: &str) {
        self.save_current_text();
        {
            let mut state = self.state.borrow_mut();
            state.draft_mode = false;
            let session = self
                .ctx
                .store
                .sessions()
                .into_iter()
                .find(|session| session.session_id == session_id);
            if let Some(session) = session {
                state.selected_scope = scope_of_session(&session);
                let account = state.account_key.clone();
                state.local.mark_read(&session.session_id, &session.updated_at);
                if !account.is_empty() {
                    session_local::save(&account, &state.local);
                }
            }
        }
        // Synchronous selection first so the store draft switches immediately;
        // the history load follows on the tokio runtime.
        if self.ctx.store.begin_selection(session_id) {
            self.sync_composer_from_store();
            let store = self.ctx.store.clone();
            let session_id = session_id.to_string();
            self.ctx.runtime.spawn(async move {
                store.finish_selection(&session_id).await;
            });
        }
        self.refresh_ui();
    }

    fn new_draft(&self, scope: SessionScope) {
        self.save_current_text();
        {
            let mut state = self.state.borrow_mut();
            state.draft_mode = true;
            state.selected_scope = scope.clone();
        }
        self.ctx.store.start_draft(scope);
        self.sync_composer_from_store();
        self.composer.focus_input();
        self.refresh_ui();
    }

    fn rename_session(&self, session: AgentSession) {
        let store = self.ctx.store.clone();
        let runtime = self.ctx.runtime.handle().clone();
        dialogs::rename_dialog(&self.window, &parity::display_title(&session), move |title| {
            let store = store.clone();
            let session_id = session.session_id.clone();
            runtime.spawn(async move {
                store.rename_session(&session_id, &title).await;
            });
        });
    }

    fn delete_session(&self, session: AgentSession) {
        let store = self.ctx.store.clone();
        let runtime = self.ctx.runtime.handle().clone();
        let session_id = session.session_id.clone();
        let bot = self.clone();
        dialogs::confirm_dialog(
            Some(self.window.clone().upcast::<gtk4::Window>()),
            "删除会话",
            &format!(
                "确定删除会话「{}」？该操作不可恢复。",
                parity::display_title(&session)
            ),
            "删除",
            move || {
                let store = store.clone();
                let session_id_for_task = session_id.clone();
                runtime.spawn(async move {
                    store.delete_session(&session_id_for_task).await;
                });
                if bot.ctx.store.active_session_id().as_deref() == Some(session_id.as_str()) {
                    bot.new_draft_in_current_scope();
                }
            },
        );
    }

    // MARK: - Composer actions

    fn active_scope(&self) -> SessionScope {
        let state = self.state.borrow();
        if state.draft_mode {
            return state.selected_scope.clone();
        }
        self.ctx
            .store
            .active_session_id()
            .and_then(|id| {
                self.ctx
                    .store
                    .sessions()
                    .into_iter()
                    .find(|session| session.session_id == id)
            })
            .map(|session| scope_of_session(&session))
            .unwrap_or_else(|| state.selected_scope.clone())
    }

    fn send_draft(&self) {
        let text = self.composer.text().trim().to_string();
        if text.is_empty() {
            return;
        }
        if self.ctx.store.is_streaming() {
            self.show_notice("正在生成中，请等待完成或停止");
            return;
        }
        // Push the composer text and the run-config into the core store, then
        // let the core draft pipeline validate, freeze and send.
        let (draft_state, draft_mode) = {
            let state = self.state.borrow();
            (state.draft.clone(), state.draft_mode)
        };
        let owner = self.ctx.store.draft_owner();
        if self.ctx.store.draft().text != text {
            self.ctx.store.set_draft_text(&text, &owner);
        }
        // Scope: a session-bound selection resolves from the session list; a
        // local draft already carries its scope in the DraftBook.
        if !draft_mode && self.ctx.store.current_scope().is_none() {
            if let Some(session) = self
                .ctx
                .store
                .active_session_id()
                .and_then(|id| {
                    self.ctx
                        .store
                        .sessions()
                        .into_iter()
                        .find(|session| session.session_id == id)
                })
            {
                let scope = scope_of_session(&session);
                if scope.kind != ScopeKind::Chat {
                    // Selecting the session again through the store carries the
                    // scope; a chat session has no scope anchor to apply.
                    let _ = scope;
                }
            }
        }
        // Agent selection: multi-lane via selected_agents, else backend/model/thinking.
        if draft_state.backend.is_empty() {
            self.ctx.store.set_selected_agents(Vec::new());
        } else {
            self.ctx.store.set_selected_agents(vec![AgentSpec {
                kind: draft_state.backend.clone(),
                model: draft_state.model.clone(),
                thinking_level: draft_state.thinking.clone(),
            }]);
        }
        if draft_state.thinking.is_some() {
            self.ctx.store.set_selected_thinking_level(
                draft_state.thinking.as_deref().unwrap_or_default(),
            );
        } else {
            self.ctx.store.set_selected_thinking_level("");
        }
        self.ctx.store.set_selected_backend(
            (!draft_state.backend.is_empty()).then_some(draft_state.backend.as_str()),
        );
        self.ctx
            .store
            .set_selected_model(draft_state.model.as_deref());

        let mode = if draft_state.background {
            fachuan_core::draft::SendMode::Background
        } else {
            fachuan_core::draft::SendMode::Message
        };
        let intent = self.ctx.store.intent(Some(mode));
        let ok = self.ctx.store.submit_send(intent);
        if ok {
            self.composer.clear_text();
            self.refresh_ui();
        } else if let Some(error) = self.ctx.store.error_message() {
            self.show_notice(error);
        }
    }

    fn enter_session(&self, session_id: &str, scope: &SessionScope) {
        let mut state = self.state.borrow_mut();
        state.draft_mode = false;
        state.selected_scope = scope.clone();
        let _ = session_id;
    }

    fn after_send_clear(&self) {
        self.refresh_ui();
    }

    fn steer(&self, text: String, follow_up: bool) {
        if text.trim().is_empty() {
            return;
        }
        let store = self.ctx.store.clone();
        let tx = self.outcome_tx.clone();
        let bot = self.clone();
        self.ctx.runtime.spawn(async move {
            let ok = if follow_up {
                store.follow_up(text.trim()).await
            } else {
                store.steer(text.trim()).await
            };
            if ok {
                let _ = tx
                    .send(BotOutcome::Notice(if follow_up {
                        "已追加追问".to_string()
                    } else {
                        "已插话".to_string()
                    }))
                    .await;
            } else {
                let message = store
                    .error_message()
                    .unwrap_or_else(|| "插话未被接受，草稿已保留".to_string());
                let _ = tx.send(BotOutcome::Notice(message)).await;
            }
        });
        let _ = bot;
    }

    fn cancel_tool(&self, tool_call_id: String) {
        let store = self.ctx.store.clone();
        let tx = self.outcome_tx.clone();
        self.ctx.runtime.spawn(async move {
            store.cancel_tool(&tool_call_id).await;
            let _ = tx.send(BotOutcome::Notice("已请求取消工具".to_string())).await;
        });
    }

    fn edit_resend(&self, message: CopilotMessage) {
        let Some(draft) = fachuan_core::message_actions::MessageActions::retrieve_draft(&message)
        else {
            self.show_notice("这条回复没有可编辑另发的正文");
            return;
        };
        let current = self.ctx.store.draft();
        let plan = fachuan_core::message_actions::MessageActions::plan_insert_to_draft(
            &current.text,
            current.has_materials(),
            draft.insertion_text(),
        );
        match plan {
            fachuan_core::message_actions::DraftInsertPlan::Insert(text) => {
                let owner = self.ctx.store.draft_owner();
                self.ctx.store.set_draft_text(&text, &owner);
                self.composer.set_text(&text);
                self.composer.focus_input();
                self.show_notice("已填入输入框，可编辑后发送");
            }
            fachuan_core::message_actions::DraftInsertPlan::Blocked(reason) => {
                self.show_notice(reason);
            }
        }
    }

    fn copy_to_new_session(&self, message: CopilotMessage) {
        let Some(copy) =
            fachuan_core::message_actions::MessageActions::copy_to_new_session(&message)
        else {
            self.show_notice("这条回复没有可复制的内容");
            return;
        };
        let scope = self.active_scope();
        self.new_draft(scope);
        let owner = self.ctx.store.draft_owner();
        self.ctx.store.set_draft_text(&copy.seed_text, &owner);
        self.composer.set_text(&copy.seed_text);
        self.show_notice(copy.notice);
    }

    fn regenerate(&self, message: CopilotMessage) {
        let Some(server_id) = message.server_id.filter(|id| *id > 0) else {
            self.show_notice("这条回答还没落库，暂时不能重生成");
            return;
        };
        if self.ctx.store.is_streaming() {
            self.show_notice("正在生成中，请稍候");
            return;
        }
        self.ctx
            .store
            .regenerate(server_id, fachuan_core::models::RegenerateMode::Regenerate);
        self.refresh_ui();
    }

    fn continue_answer(&self, message: CopilotMessage) {
        let Some(server_id) = message.server_id.filter(|id| *id > 0) else {
            self.show_notice("这条回答还没落库，暂时不能续写");
            return;
        };
        if self.ctx.store.is_streaming() {
            self.show_notice("正在生成中，请稍候");
            return;
        }
        self.ctx
            .store
            .regenerate(server_id, fachuan_core::models::RegenerateMode::Continue);
        self.refresh_ui();
    }

    // MARK: - Export / drawers

    fn export_session(&self, kind: Option<ExportKind>) {
        let messages = self.ctx.store.messages();
        if messages.is_empty() {
            self.show_notice("当前会话还没有可导出的消息");
            return;
        }
        let title = self.title_label.text().to_string().trim().to_string();
        let title = if title.is_empty() {
            "法穿问答".to_string()
        } else {
            title
        };
        let bot = self.clone();
        let on_notice: Rc<dyn Fn(String)> = Rc::new(move |message| bot.show_notice(message));
        match kind {
            Some(kind) => {
                export_dialog::open_export_dialog(&self.window, messages, title, kind, on_notice)
            }
            None => export_dialog::copy_plain_text(&messages, &title, &on_notice),
        }
    }

    pub fn open_task_center(&self) {
        let bot = self.clone();
        task_center::open_task_center(
            &self.window,
            self.ctx.clone(),
            Rc::new(move |session_id| bot.select_session(&session_id)),
        );
    }

    pub fn open_skill_drawer(&self) {
        skill_drawer::open_skill_drawer(&self.window, self.ctx.clone());
    }

    pub fn open_usage(&self) {
        task_center::open_usage_dialog(&self.window, self.ctx.clone());
    }
}

impl BotTab {
    /// Modal approval fallback (same content as the inline card, non-deletable).
    fn open_approval_dialog(&self, approval: PendingApproval) {
        if let Some((id, dialog)) = self.approval_dialog.borrow().as_ref() {
            if id == &approval.approval_id {
                dialog.present();
                return;
            }
        }
        if let Some((_, dialog)) = self.approval_dialog.borrow_mut().take() {
            dialog.close();
        }
        let dialog = gtk4::Window::new();
        dialog.set_title(Some("工具审批"));
        dialog.set_transient_for(Some(&self.window));
        dialog.set_modal(true);
        dialog.set_default_size(560, 420);
        dialog.set_resizable(true);
        dialog.set_deletable(false);

        let root = gtk4::Box::new(Orientation::Vertical, 10);
        root.set_margin_top(16);
        root.set_margin_bottom(16);
        root.set_margin_start(16);
        root.set_margin_end(16);

        let name_label = gtk4::Label::new(Some(if approval.tool_name.is_empty() {
            "工具"
        } else {
            approval.tool_name.as_str()
        }));
        name_label.add_css_class("heading");
        name_label.set_xalign(0.0);
        name_label.set_wrap(true);
        root.append(&name_label);

        let risk = approval.risk_level.as_deref().unwrap_or("未知");
        let mut meta = format!("风险等级：{risk}");
        if approval.needs_second_confirmation {
            meta.push_str(" · 需要二次确认");
        }
        if approval.waiter_dead {
            meta.push_str(" · 等待者已断开");
        }
        let meta_label = gtk4::Label::new(Some(&meta));
        meta_label.add_css_class("dim-label");
        meta_label.set_xalign(0.0);
        meta_label.set_wrap(true);
        root.append(&meta_label);

        if !approval.message.is_empty() {
            let message_label = gtk4::Label::new(Some(&approval.message));
            message_label.set_xalign(0.0);
            message_label.set_wrap(true);
            message_label.set_selectable(true);
            root.append(&message_label);
        }

        let redacted = fachuan_core::tool_redaction::ToolRedaction::redact_args(&approval.tool_args);
        let args_text = serde_json::to_string_pretty(&redacted)
            .unwrap_or_else(|_| redacted.to_string());
        let args_text = truncate_chars(&args_text, 2000);
        let args_label = gtk4::Label::new(Some(&args_text));
        args_label.add_css_class("code-label");
        args_label.set_xalign(0.0);
        args_label.set_yalign(0.0);
        args_label.set_wrap(true);
        args_label.set_selectable(true);
        let args_scroll = gtk4::ScrolledWindow::new();
        args_scroll.set_policy(gtk4::PolicyType::Automatic, gtk4::PolicyType::Automatic);
        args_scroll.set_vexpand(true);
        args_scroll.set_hexpand(true);
        args_scroll.set_child(Some(&args_label));
        root.append(&args_scroll);

        let reason_entry = gtk4::Entry::new();
        reason_entry.set_placeholder_text(Some("拒绝理由（可选）"));
        reason_entry.set_hexpand(true);
        root.append(&reason_entry);

        let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
        button_row.set_halign(Align::End);
        let deny_button = gtk4::Button::with_label("拒绝");
        deny_button.add_css_class("destructive-action");
        let approve_button = gtk4::Button::with_label("同意");
        approve_button.add_css_class("suggested-action");
        button_row.append(&deny_button);
        button_row.append(&approve_button);
        root.append(&button_row);
        dialog.set_child(Some(&root));

        let approval_id = approval.approval_id.clone();
        {
            let store = self.ctx.store.clone();
            let runtime = self.ctx.runtime.handle().clone();
            let dialog = dialog.clone();
            let approval_id = approval_id.clone();
            let reason_entry = reason_entry.clone();
            deny_button.connect_clicked(move |_| {
                let reason = reason_entry.text().trim().to_string();
                dialog.close();
                let store = store.clone();
                let approval_id = approval_id.clone();
                runtime.spawn(async move {
                    store.approve(&approval_id, false, &reason).await;
                });
            });
        }
        {
            let store = self.ctx.store.clone();
            let runtime = self.ctx.runtime.handle().clone();
            let dialog = dialog.clone();
            let approval_id = approval_id.clone();
            let reason_entry = reason_entry.clone();
            approve_button.connect_clicked(move |_| {
                let reason = reason_entry.text().trim().to_string();
                dialog.close();
                let store = store.clone();
                let approval_id = approval_id.clone();
                runtime.spawn(async move {
                    store.approve(&approval_id, true, &reason).await;
                });
            });
        }

        self.approval_dialog
            .replace(Some((approval_id, dialog.clone())));
        dialog.present();
    }

    /// Modal question fallback (same fields as the inline card, non-deletable).
    fn open_question_dialog(&self, pending: PendingQuestion) {
        if let Some((id, dialog)) = self.question_dialog.borrow().as_ref() {
            if id == &pending.question_id {
                dialog.present();
                return;
            }
        }
        if let Some((_, dialog)) = self.question_dialog.borrow_mut().take() {
            dialog.close();
        }
        let dialog = gtk4::Window::new();
        dialog.set_title(Some("需要确认"));
        dialog.set_transient_for(Some(&self.window));
        dialog.set_modal(true);
        dialog.set_default_size(600, 480);
        dialog.set_resizable(true);
        dialog.set_deletable(false);

        let root = gtk4::Box::new(Orientation::Vertical, 10);
        root.set_margin_top(16);
        root.set_margin_bottom(16);
        root.set_margin_start(16);
        root.set_margin_end(16);

        let content = gtk4::Box::new(Orientation::Vertical, 12);
        content.set_valign(Align::Start);

        struct QuestionWidgets {
            spec: fachuan_core::QuestionSpec,
            options: Vec<(String, gtk4::CheckButton)>,
            freeform: Option<gtk4::Entry>,
            comment: Option<gtk4::Entry>,
        }

        let mut widgets: Vec<QuestionWidgets> = Vec::new();
        for spec in &pending.questions {
            let block = gtk4::Box::new(Orientation::Vertical, 6);
            block.set_margin_top(4);
            block.set_margin_bottom(4);
            let question_label = gtk4::Label::new(Some(&spec.question));
            question_label.add_css_class("heading");
            question_label.set_xalign(0.0);
            question_label.set_wrap(true);
            question_label.set_selectable(true);
            block.append(&question_label);
            if let Some(context) = spec.context.as_deref().filter(|value| !value.is_empty()) {
                let context_label = gtk4::Label::new(Some(context));
                context_label.add_css_class("dim-label");
                context_label.set_xalign(0.0);
                context_label.set_wrap(true);
                context_label.set_selectable(true);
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
            content.append(&block);
            widgets.push(QuestionWidgets {
                spec: spec.clone(),
                options,
                freeform,
                comment,
            });
        }

        let content_scroll = gtk4::ScrolledWindow::new();
        content_scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        content_scroll.set_vexpand(true);
        content_scroll.set_hexpand(true);
        content_scroll.set_child(Some(&content));
        root.append(&content_scroll);

        let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
        button_row.set_halign(Align::End);
        let skip_button = gtk4::Button::with_label("跳过");
        let submit_button = gtk4::Button::with_label("提交");
        submit_button.add_css_class("suggested-action");
        button_row.append(&skip_button);
        button_row.append(&submit_button);
        root.append(&button_row);
        dialog.set_child(Some(&root));

        let widgets = Rc::new(widgets);
        let question_id = pending.question_id.clone();
        {
            let store = self.ctx.store.clone();
            let runtime = self.ctx.runtime.handle().clone();
            let dialog = dialog.clone();
            let question_id = question_id.clone();
            skip_button.connect_clicked(move |_| {
                dialog.close();
                let store = store.clone();
                let question_id = question_id.clone();
                runtime.spawn(async move {
                    store.answer(&question_id, Vec::new(), true).await;
                });
            });
        }
        {
            let store = self.ctx.store.clone();
            let runtime = self.ctx.runtime.handle().clone();
            let dialog = dialog.clone();
            let question_id = question_id.clone();
            let widgets = widgets.clone();
            submit_button.connect_clicked(move |_| {
                let mut answers = Vec::with_capacity(widgets.len());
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
                        text,
                        selections,
                        comment,
                    });
                }
                dialog.close();
                let store = store.clone();
                let question_id = question_id.clone();
                runtime.spawn(async move {
                    store.answer(&question_id, answers, false).await;
                });
            });
        }

        self.question_dialog
            .replace(Some((question_id, dialog.clone())));
        dialog.present();
    }
}

/// Async send pipeline (Send-only inputs): create session if needed, upload
/// attachments, then stream-send or submit a background task.
fn scope_of_session(session: &AgentSession) -> SessionScope {
    if let Some(case_id) = session.case_id {
        return SessionScope {
            kind: ScopeKind::Case,
            ref_id: Some(case_id),
            title: session.scope_name.clone().unwrap_or_default(),
        };
    }
    if let Some(contract_id) = session.contract_id {
        return SessionScope {
            kind: ScopeKind::Contract,
            ref_id: Some(contract_id),
            title: session.scope_name.clone().unwrap_or_default(),
        };
    }
    SessionScope::chat()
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
