//! Native Bot tab: session list, message stream, composer and pending dialogs.

use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::sync::Arc;

use fachuan_core::{
    CopilotMessage, MessageRole, PendingApproval, PendingQuestion, QuestionAnswerItem, QuestionSpec,
    SessionScope, ToolState,
};
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};

use crate::app::AppContext;

#[derive(Clone)]
pub struct BotTab {
    pub root: gtk4::Paned,
    ctx: Arc<AppContext>,
    window: libadwaita::ApplicationWindow,
    session_list: gtk4::ListBox,
    messages_box: gtk4::Box,
    messages_scroll: gtk4::ScrolledWindow,
    context_label: gtk4::Label,
    input_view: gtk4::TextView,
    send_button: gtk4::Button,
    error_label: gtk4::Label,
    session_ids: Rc<RefCell<Vec<String>>>,
    rebuilding_sessions: Rc<Cell<bool>>,
    approval_dialog: Rc<RefCell<Option<(String, gtk4::Window)>>>,
    question_dialog: Rc<RefCell<Option<(String, gtk4::Window)>>>,
    cached_button: Rc<RefCell<String>>,
    cached_context: Rc<RefCell<String>>,
    cached_error: Rc<RefCell<Option<String>>>,
}

impl BotTab {
    pub fn new(window: &libadwaita::ApplicationWindow, ctx: Arc<AppContext>) -> Self {
        let root = gtk4::Paned::new(Orientation::Horizontal);
        root.set_position(280);
        root.set_resize_start_child(false);
        root.set_shrink_start_child(false);
        root.set_hexpand(true);
        root.set_vexpand(true);

        // Left: session sidebar.
        let sidebar = gtk4::Box::new(Orientation::Vertical, 8);
        sidebar.set_size_request(280, -1);

        let sidebar_header = gtk4::Box::new(Orientation::Horizontal, 8);
        sidebar_header.set_margin_top(8);
        sidebar_header.set_margin_bottom(8);
        sidebar_header.set_margin_start(10);
        sidebar_header.set_margin_end(10);
        let sessions_title = gtk4::Label::new(Some("会话"));
        sessions_title.add_css_class("heading");
        sessions_title.set_xalign(0.0);
        sessions_title.set_hexpand(true);
        let new_button = gtk4::Button::with_label("新对话");
        new_button.add_css_class("suggested-action");
        {
            let store = ctx.store.clone();
            let runtime = ctx.runtime.handle().clone();
            new_button.connect_clicked(move |_| {
                let store = store.clone();
                runtime.spawn(async move {
                    if let Some(session) =
                        store.create_session("", None, SessionScope::chat()).await
                    {
                        store.load_sessions().await;
                        store.select_session(&session.session_id).await;
                    }
                });
            });
        }
        sidebar_header.append(&sessions_title);
        sidebar_header.append(&new_button);
        sidebar.append(&sidebar_header);

        let session_list = gtk4::ListBox::new();
        session_list.set_selection_mode(gtk4::SelectionMode::Single);
        let session_scroll = gtk4::ScrolledWindow::new();
        session_scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        session_scroll.set_vexpand(true);
        session_scroll.set_child(Some(&session_list));
        sidebar.append(&session_scroll);
        root.set_start_child(Some(&sidebar));

        // Right: messages + composer.
        let right = gtk4::Box::new(Orientation::Vertical, 0);
        right.set_hexpand(true);
        right.set_vexpand(true);

        let context_label = gtk4::Label::new(None);
        context_label.add_css_class("dim-label");
        context_label.set_xalign(1.0);
        context_label.set_margin_top(8);
        context_label.set_margin_bottom(4);
        context_label.set_margin_start(12);
        context_label.set_margin_end(12);
        context_label.set_visible(false);
        right.append(&context_label);

        let messages_box = gtk4::Box::new(Orientation::Vertical, 6);
        messages_box.set_valign(Align::Start);
        let messages_scroll = gtk4::ScrolledWindow::new();
        messages_scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        messages_scroll.set_vexpand(true);
        messages_scroll.set_hexpand(true);
        messages_scroll.set_child(Some(&messages_box));
        right.append(&messages_scroll);

        let error_label = gtk4::Label::new(None);
        error_label.add_css_class("error");
        error_label.set_wrap(true);
        error_label.set_xalign(0.0);
        error_label.set_margin_start(12);
        error_label.set_margin_end(12);
        error_label.set_margin_top(4);
        error_label.set_visible(false);
        right.append(&error_label);

        let input_area = gtk4::Box::new(Orientation::Vertical, 6);
        input_area.set_margin_top(8);
        input_area.set_margin_bottom(12);
        input_area.set_margin_start(12);
        input_area.set_margin_end(12);

        let input_view = gtk4::TextView::new();
        input_view.set_wrap_mode(gtk4::WrapMode::WordChar);
        input_view.set_top_margin(8);
        input_view.set_bottom_margin(8);
        input_view.set_left_margin(10);
        input_view.set_right_margin(10);
        let input_scroll = gtk4::ScrolledWindow::new();
        input_scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        input_scroll.set_min_content_height(84);
        input_scroll.set_max_content_height(160);
        input_scroll.set_hexpand(true);
        input_scroll.set_child(Some(&input_view));
        input_area.append(&input_scroll);

        let input_row = gtk4::Box::new(Orientation::Horizontal, 8);
        let hint = gtk4::Label::new(Some("Ctrl+Enter 发送 · Enter 换行"));
        hint.add_css_class("dim-label");
        hint.set_xalign(0.0);
        hint.set_hexpand(true);
        let send_button = gtk4::Button::with_label("发送");
        send_button.add_css_class("suggested-action");
        input_row.append(&hint);
        input_row.append(&send_button);
        input_area.append(&input_row);
        right.append(&input_area);

        root.set_end_child(Some(&right));

        let bot = Self {
            root,
            ctx,
            window: window.clone(),
            session_list,
            messages_box,
            messages_scroll,
            context_label,
            input_view,
            send_button,
            error_label,
            session_ids: Rc::new(RefCell::new(Vec::new())),
            rebuilding_sessions: Rc::new(Cell::new(false)),
            approval_dialog: Rc::new(RefCell::new(None)),
            question_dialog: Rc::new(RefCell::new(None)),
            cached_button: Rc::new(RefCell::new(String::new())),
            cached_context: Rc::new(RefCell::new(String::new())),
            cached_error: Rc::new(RefCell::new(None)),
        };

        // Wire session selection.
        {
            let bot = bot.clone();
            bot.session_list.connect_row_selected(move |_, row| {
                if bot.rebuilding_sessions.get() {
                    return;
                }
                let Some(row) = row else {
                    return;
                };
                let index = row.index();
                if index < 0 {
                    return;
                }
                let session_id = {
                    let ids = bot.session_ids.borrow();
                    ids.get(index as usize).cloned()
                };
                if let Some(session_id) = session_id {
                    let store = bot.ctx.store.clone();
                    bot.ctx.runtime.spawn(async move {
                        store.select_session(&session_id).await;
                    });
                }
            });
        }

        // Wire send button and Ctrl+Enter.
        {
            let bot_click = bot.clone();
            bot.send_button.connect_clicked(move |_| {
                bot_click.send_clicked();
            });
            let key_controller = gtk4::EventControllerKey::new();
            key_controller.set_propagation_phase(gtk4::PropagationPhase::Capture);
            let bot_key = bot.clone();
            key_controller.connect_key_pressed(move |_, key, _, state| {
                if state.contains(gtk4::gdk::ModifierType::CONTROL_MASK)
                    && (key == gtk4::gdk::Key::Return || key == gtk4::gdk::Key::KP_Enter)
                {
                    bot_key.send_clicked();
                    return glib::Propagation::Stop;
                }
                glib::Propagation::Proceed
            });
            bot.input_view.add_controller(key_controller);
        }

        bot.update_state();
        bot
    }

    pub fn close_dialogs(&self) {
        if let Some((_, dialog)) = self.approval_dialog.borrow_mut().take() {
            dialog.close();
        }
        if let Some((_, dialog)) = self.question_dialog.borrow_mut().take() {
            dialog.close();
        }
    }

    fn send_clicked(&self) {
        if self.ctx.store.is_streaming() {
            let store = self.ctx.store.clone();
            self.ctx.runtime.spawn(async move {
                store.stop().await;
            });
            return;
        }
        let buffer = self.input_view.buffer();
        let (start, end) = buffer.bounds();
        let text = buffer.text(&start, &end, false).trim().to_string();
        if text.is_empty() {
            return;
        }
        buffer.set_text("");
        let store = self.ctx.store.clone();
        self.ctx.runtime.spawn(async move {
            let _ = store.send(text, Vec::new()).await;
        });
    }

    pub fn reload_sessions(&self) {
        let sessions = self.ctx.store.sessions();
        let active = self.ctx.store.active_session_id();

        self.rebuilding_sessions.set(true);
        self.session_list.remove_all();
        let mut ids = Vec::with_capacity(sessions.len());
        let mut active_row: Option<gtk4::ListBoxRow> = None;

        for session in sessions {
            let session_id = session.session_id.clone();
            ids.push(session_id.clone());

            let row = gtk4::ListBoxRow::new();
            let row_box = gtk4::Box::new(Orientation::Horizontal, 6);
            row_box.set_margin_top(6);
            row_box.set_margin_bottom(6);
            row_box.set_margin_start(8);
            row_box.set_margin_end(8);

            let text_box = gtk4::Box::new(Orientation::Vertical, 2);
            text_box.set_hexpand(true);

            let title_text = if session.title.trim().is_empty() {
                "新对话"
            } else {
                session.title.trim()
            };
            let title_label = gtk4::Label::new(Some(title_text));
            title_label.set_xalign(0.0);
            title_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
            title_label.set_max_width_chars(24);
            text_box.append(&title_label);

            let subtitle_text = if !session.updated_at.is_empty() {
                session.updated_at.clone()
            } else {
                session.status.clone()
            };
            if !subtitle_text.is_empty() {
                let subtitle_label = gtk4::Label::new(Some(&subtitle_text));
                subtitle_label.add_css_class("dim-label");
                subtitle_label.set_xalign(0.0);
                subtitle_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
                subtitle_label.set_max_width_chars(28);
                text_box.append(&subtitle_label);
            }

            let delete_button = gtk4::Button::with_label("×");
            delete_button.add_css_class("flat");
            delete_button.set_valign(Align::Center);
            delete_button.set_tooltip_text(Some("删除会话"));
            {
                let store = self.ctx.store.clone();
                let runtime = self.ctx.runtime.handle().clone();
                let session_id = session_id.clone();
                delete_button.connect_clicked(move |_| {
                    let store = store.clone();
                    let session_id = session_id.clone();
                    runtime.spawn(async move {
                        store.delete_session(&session_id).await;
                        store.load_sessions().await;
                    });
                });
            }

            row_box.append(&text_box);
            row_box.append(&delete_button);
            row.set_child(Some(&row_box));
            self.session_list.append(&row);

            if active.as_deref() == Some(session_id.as_str()) {
                active_row = Some(row);
            }
        }

        *self.session_ids.borrow_mut() = ids;
        if let Some(row) = active_row {
            self.session_list.select_row(Some(&row));
        }
        self.rebuilding_sessions.set(false);
    }

    pub fn reload_messages(&self) {
        while let Some(child) = self.messages_box.first_child() {
            self.messages_box.remove(&child);
        }
        for message in self.ctx.store.messages() {
            let widget = build_message_widget(&message);
            self.messages_box.append(&widget);
        }
        self.refresh_context_label();
        let adjustment = self.messages_scroll.vadjustment();
        glib::idle_add_local_once(move || {
            let target = (adjustment.upper() - adjustment.page_size()).max(0.0);
            adjustment.set_value(target);
        });
    }

    fn refresh_context_label(&self) {
        let (used, total) = self.ctx.store.context();
        let text = match (used, total) {
            (Some(used), Some(total)) => format!("上下文 {used} / {total}"),
            (Some(used), None) => format!("上下文 {used}"),
            _ => String::new(),
        };
        if *self.cached_context.borrow() != text {
            self.cached_context.replace(text.clone());
            self.context_label.set_text(&text);
            self.context_label.set_visible(!text.is_empty());
        }
    }

    pub fn update_state(&self) {
        let streaming = self.ctx.store.is_streaming();
        let button_text = if streaming { "停止" } else { "发送" };
        if *self.cached_button.borrow() != button_text {
            self.cached_button.replace(button_text.to_string());
            self.send_button.set_label(button_text);
            if streaming {
                self.send_button.remove_css_class("suggested-action");
                self.send_button.add_css_class("destructive-action");
            } else {
                self.send_button.remove_css_class("destructive-action");
                self.send_button.add_css_class("suggested-action");
            }
        }

        let error = self.ctx.store.last_error().filter(|value| !value.is_empty());
        if *self.cached_error.borrow() != error {
            self.cached_error.replace(error.clone());
            match error {
                Some(message) => {
                    self.error_label.set_text(&message);
                    self.error_label.set_visible(true);
                }
                None => {
                    self.error_label.set_text("");
                    self.error_label.set_visible(false);
                }
            }
        }

        self.refresh_context_label();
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
            .filter(|question| match &active {
                Some(active_id) => question.session_id == *active_id,
                None => false,
            })
            .collect()
    }

    pub fn handle_approvals(&self) {
        let pending = self.active_approvals();
        let Some(first) = pending.first() else {
            if let Some((_, dialog)) = self.approval_dialog.borrow_mut().take() {
                dialog.close();
            }
            return;
        };
        let already_open = self
            .approval_dialog
            .borrow()
            .as_ref()
            .map(|(id, _)| id == &first.approval_id)
            .unwrap_or(false);
        if already_open {
            return;
        }
        if let Some((_, dialog)) = self.approval_dialog.borrow_mut().take() {
            dialog.close();
        }
        self.open_approval_dialog(first);
    }

    fn open_approval_dialog(&self, approval: &PendingApproval) {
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

        let args_text = serde_json::to_string_pretty(&approval.tool_args)
            .unwrap_or_else(|_| approval.tool_args.to_string());
        let args_text = truncate_chars(&args_text, 2000);
        let args_label = gtk4::Label::new(Some(&args_text));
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
            let ctx = self.ctx.clone();
            let dialog = dialog.clone();
            let approval_id = approval_id.clone();
            let reason_entry = reason_entry.clone();
            let approval_dialog = self.approval_dialog.clone();
            deny_button.connect_clicked(move |_| {
                let reason = reason_entry.text().trim().to_string();
                dialog.close();
                if approval_dialog
                    .borrow()
                    .as_ref()
                    .map(|(id, _)| id == &approval_id)
                    .unwrap_or(false)
                {
                    approval_dialog.borrow_mut().take();
                }
                let store = ctx.store.clone();
                let approval_id = approval_id.clone();
                ctx.runtime.spawn(async move {
                    store.approve(&approval_id, false, &reason).await;
                });
            });
        }
        {
            let ctx = self.ctx.clone();
            let dialog = dialog.clone();
            let approval_id = approval_id.clone();
            let reason_entry = reason_entry.clone();
            let approval_dialog = self.approval_dialog.clone();
            approve_button.connect_clicked(move |_| {
                let reason = reason_entry.text().trim().to_string();
                dialog.close();
                if approval_dialog
                    .borrow()
                    .as_ref()
                    .map(|(id, _)| id == &approval_id)
                    .unwrap_or(false)
                {
                    approval_dialog.borrow_mut().take();
                }
                let store = ctx.store.clone();
                let approval_id = approval_id.clone();
                ctx.runtime.spawn(async move {
                    store.approve(&approval_id, true, &reason).await;
                });
            });
        }

        self.approval_dialog
            .replace(Some((approval_id, dialog.clone())));
        dialog.present();
    }

    pub fn handle_questions(&self) {
        let pending = self.active_questions();
        let Some(first) = pending.first() else {
            if let Some((_, dialog)) = self.question_dialog.borrow_mut().take() {
                dialog.close();
            }
            return;
        };
        let already_open = self
            .question_dialog
            .borrow()
            .as_ref()
            .map(|(id, _)| id == &first.question_id)
            .unwrap_or(false);
        if already_open {
            return;
        }
        if let Some((_, dialog)) = self.question_dialog.borrow_mut().take() {
            dialog.close();
        }
        self.open_question_dialog(first);
    }

    fn open_question_dialog(&self, pending: &PendingQuestion) {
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
            spec: QuestionSpec,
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
            let ctx = self.ctx.clone();
            let dialog = dialog.clone();
            let question_id = question_id.clone();
            let question_dialog = self.question_dialog.clone();
            skip_button.connect_clicked(move |_| {
                dialog.close();
                if question_dialog
                    .borrow()
                    .as_ref()
                    .map(|(id, _)| id == &question_id)
                    .unwrap_or(false)
                {
                    question_dialog.borrow_mut().take();
                }
                let store = ctx.store.clone();
                let question_id = question_id.clone();
                ctx.runtime.spawn(async move {
                    store.answer(&question_id, Vec::new(), true).await;
                });
            });
        }
        {
            let ctx = self.ctx.clone();
            let dialog = dialog.clone();
            let question_id = question_id.clone();
            let question_dialog = self.question_dialog.clone();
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
                    let comment = question
                        .comment
                        .as_ref()
                        .map(|entry| entry.text().trim().to_string())
                        .unwrap_or_default();
                    answers.push(QuestionAnswerItem {
                        id: question.spec.id.clone(),
                        selections,
                        text,
                        comment,
                    });
                }
                dialog.close();
                if question_dialog
                    .borrow()
                    .as_ref()
                    .map(|(id, _)| id == &question_id)
                    .unwrap_or(false)
                {
                    question_dialog.borrow_mut().take();
                }
                let store = ctx.store.clone();
                let question_id = question_id.clone();
                ctx.runtime.spawn(async move {
                    store.answer(&question_id, answers, false).await;
                });
            });
        }

        self.question_dialog
            .replace(Some((question_id, dialog.clone())));
        dialog.present();
    }
}

fn truncate_chars(text: &str, max: usize) -> String {
    if text.chars().count() <= max {
        text.to_string()
    } else {
        let mut result: String = text.chars().take(max).collect();
        result.push('…');
        result
    }
}

fn build_message_widget(message: &CopilotMessage) -> gtk4::Widget {
    match message.role {
        MessageRole::User => build_user_bubble(message),
        MessageRole::Assistant => build_assistant_bubble(message),
        MessageRole::Tool => build_tool_row(message),
    }
}

fn build_user_bubble(message: &CopilotMessage) -> gtk4::Widget {
    let bubble = gtk4::Box::new(Orientation::Vertical, 2);
    bubble.set_halign(Align::End);
    bubble.set_margin_top(4);
    bubble.set_margin_bottom(4);
    bubble.set_margin_start(140);
    bubble.set_margin_end(8);
    bubble.add_css_class("card");

    let mut meta_lines: Vec<String> = Vec::new();
    for reference in &message.refs {
        let kind = if reference.is_folder { "目录" } else { "文件" };
        meta_lines.push(format!("引用{kind}：{}", reference.name));
    }
    if let Some(quote) = &message.quote {
        meta_lines.push(format!("选段：{}", truncate_chars(&quote.text, 80)));
    }
    if let Some(page_hint) = &message.page_hint {
        meta_lines.push(format!("当前页面：{page_hint}"));
    }
    if let Some(biz_hint) = &message.biz_hint {
        meta_lines.push(format!("当前业务：{}", biz_hint.title));
    }
    if !message.attachment_names.is_empty() {
        meta_lines.push(format!("附件：{}", message.attachment_names.join("、")));
    }
    if !meta_lines.is_empty() {
        let meta = gtk4::Label::new(Some(&meta_lines.join("\n")));
        meta.add_css_class("dim-label");
        meta.set_wrap(true);
        meta.set_xalign(1.0);
        meta.set_max_width_chars(90);
        bubble.append(&meta);
    }

    let content = if message.content.is_empty() {
        "（空消息）"
    } else {
        message.content.as_str()
    };
    let label = gtk4::Label::new(Some(content));
    label.set_wrap(true);
    label.set_selectable(true);
    label.set_xalign(1.0);
    label.set_halign(Align::End);
    label.set_max_width_chars(90);
    bubble.append(&label);
    bubble.upcast()
}

fn build_assistant_bubble(message: &CopilotMessage) -> gtk4::Widget {
    let bubble = gtk4::Box::new(Orientation::Vertical, 2);
    bubble.set_halign(Align::Start);
    bubble.set_margin_top(4);
    bubble.set_margin_bottom(4);
    bubble.set_margin_start(8);
    bubble.set_margin_end(140);
    bubble.add_css_class("card");

    if !message.thinking.is_empty() {
        let thinking = gtk4::Label::new(Some(&format!(
            "思考：{}",
            truncate_chars(&message.thinking, 400)
        )));
        thinking.add_css_class("dim-label");
        thinking.set_wrap(true);
        thinking.set_xalign(0.0);
        thinking.set_max_width_chars(90);
        bubble.append(&thinking);
    }

    let content = if message.content.is_empty() && message.streaming {
        "…"
    } else if message.content.is_empty() {
        "（无回复内容）"
    } else {
        message.content.as_str()
    };
    let label = gtk4::Label::new(Some(content));
    label.set_wrap(true);
    label.set_selectable(true);
    label.set_xalign(0.0);
    label.set_halign(Align::Start);
    label.set_max_width_chars(90);
    bubble.append(&label);

    if !message.citations.is_empty() {
        let mut lines = Vec::new();
        for citation in &message.citations {
            let mut line = format!("[{}] {}", citation.cite_no, citation.name);
            if let Some(page) = citation.page {
                line.push_str(&format!("（第 {page} 页）"));
            }
            if let Some(clause) = citation.clause.as_deref().filter(|v| !v.is_empty()) {
                line.push_str(&format!(" {clause}"));
            }
            lines.push(line);
        }
        let citations = gtk4::Label::new(Some(&lines.join("\n")));
        citations.add_css_class("dim-label");
        citations.set_wrap(true);
        citations.set_selectable(true);
        citations.set_xalign(0.0);
        citations.set_max_width_chars(90);
        bubble.append(&citations);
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
    if let Some(agent) = message.agent_kind.as_deref().filter(|value| !value.is_empty()) {
        marks.push(agent.to_string());
    }
    if !marks.is_empty() {
        let mark_label = gtk4::Label::new(Some(&marks.join(" · ")));
        mark_label.add_css_class("dim-label");
        mark_label.set_xalign(0.0);
        mark_label.set_max_width_chars(90);
        mark_label.set_wrap(true);
        bubble.append(&mark_label);
    }

    bubble.upcast()
}

fn build_tool_row(message: &CopilotMessage) -> gtk4::Widget {
    let state_text = match message.tool_state {
        Some(ToolState::Preparing) => "准备中",
        Some(ToolState::Running) => "运行中",
        Some(ToolState::Paused) => "等待确认",
        Some(ToolState::Ok) => "完成",
        Some(ToolState::Error) => "失败",
        Some(ToolState::Stopped) => "已停止",
        None => "",
    };
    let name = message
        .tool_name
        .as_deref()
        .filter(|value| !value.is_empty())
        .unwrap_or("工具");
    let preview = truncate_chars(&message.content.replace('\n', " "), 500);
    let text = if state_text.is_empty() {
        format!("工具: {name} {preview}")
    } else {
        format!("工具: {name} [{state_text}] {preview}")
    };
    let label = gtk4::Label::new(Some(text.trim_end()));
    label.add_css_class("dim-label");
    label.set_wrap(true);
    label.set_selectable(true);
    label.set_xalign(0.0);
    label.set_halign(Align::Start);
    label.set_max_width_chars(100);
    label.set_margin_top(2);
    label.set_margin_bottom(2);
    label.set_margin_start(8);
    label.set_margin_end(8);
    label.upcast()
}
