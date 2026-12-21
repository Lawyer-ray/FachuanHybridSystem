//! Composer: growing text input, draft chips, control row (agent / model /
//! thinking / context usage / background mode / attach / folder browse),
//! `@` mention and `/` slash menus, and the streaming run-status bar.

#![allow(deprecated)]

use std::cell::{Cell, RefCell};
use std::ops::Deref;
use std::rc::Rc;
use std::sync::Arc;

use fachuan_core::SessionScope;
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use serde_json::Value;

use crate::app::AppContext;
use crate::bot_tab::BotState;
use fachuan_core::mention::{Mention, MentionCandidate, MentionToken};
use fachuan_core::slash_command::{SlashCommand, SlashItem};

const MAX_ATTACHMENT_BYTES: usize = 20 * 1024 * 1024;
const ALLOWED_EXTENSIONS: [&str; 8] = ["pdf", "docx", "doc", "png", "jpg", "jpeg", "tif", "tiff"];
const INPUT_MIN_HEIGHT: i32 = 36;
const INPUT_MAX_HEIGHT: i32 = 140;

pub struct ComposerCallbacks {
    pub on_send: Rc<dyn Fn()>,
    pub on_stop: Rc<dyn Fn()>,
    pub on_steer: Rc<dyn Fn(String)>,
    pub on_follow_up: Rc<dyn Fn(String)>,
    pub on_compact: Rc<dyn Fn()>,
    pub on_open_skills: Rc<dyn Fn()>,
    pub on_pick_mention: Rc<dyn Fn(MentionCandidate)>,
    pub on_changed: Rc<dyn Fn()>,
    pub on_notice: Rc<dyn Fn(String)>,
}

pub use fachuan_core::draft::DraftAttachment;

pub struct ComposerInner {
    pub root: gtk4::Box,
    ctx: Arc<AppContext>,
    state: Rc<RefCell<BotState>>,
    callbacks: ComposerCallbacks,
    input_view: gtk4::TextView,
    input_scroll: gtk4::ScrolledWindow,
    send_button: gtk4::Button,
    steer_button: gtk4::Button,
    follow_up_button: gtk4::Button,
    chips_row: gtk4::Box,
    status_row: gtk4::Box,
    status_spinner: gtk4::Spinner,
    status_label: gtk4::Label,
    #[allow(dead_code)]
    revoke_button: gtk4::Button,
    agent_combo: gtk4::ComboBoxText,
    model_combo: gtk4::ComboBoxText,
    thinking_combo: gtk4::ComboBoxText,
    context_button: gtk4::Button,
    background_check: gtk4::CheckButton,
    attach_button: gtk4::Button,
    folder_button: gtk4::Button,
    mention_popover: gtk4::Popover,
    mention_list: gtk4::Box,
    slash_popover: gtk4::Popover,
    slash_list: gtk4::Box,
    attachment_tx: async_channel::Sender<DraftAttachment>,
    attachment_rx: async_channel::Receiver<DraftAttachment>,
    candidate_tx: async_channel::Sender<MentionCandidate>,
    candidate_rx: async_channel::Receiver<MentionCandidate>,
    mention_ticket: Cell<u64>,
    updating: Cell<bool>,
    controls_fingerprint: RefCell<String>,
    send_label: RefCell<String>,
    context_text: RefCell<String>,
    chips_fingerprint: RefCell<String>,
    mention_token: RefCell<Option<MentionToken>>,
    status_text: RefCell<String>,
}

#[derive(Clone)]
pub struct Composer {
    inner: Rc<ComposerInner>,
}

impl Deref for Composer {
    type Target = ComposerInner;
    fn deref(&self) -> &ComposerInner {
        &self.inner
    }
}

impl Composer {
    pub fn new(
        ctx: Arc<AppContext>,
        state: Rc<RefCell<BotState>>,
        window: &libadwaita::ApplicationWindow,
        callbacks: ComposerCallbacks,
    ) -> Self {
        let root = gtk4::Box::new(Orientation::Vertical, 6);

        // Run status row (streaming / stop requested).
        let status_row = gtk4::Box::new(Orientation::Horizontal, 6);
        status_row.set_visible(false);
        let status_spinner = gtk4::Spinner::new();
        status_spinner.set_visible(false);
        let status_label = gtk4::Label::new(None);
        status_label.add_css_class("dim-label");
        status_label.set_xalign(0.0);
        status_label.set_hexpand(true);
        let revoke_button = gtk4::Button::with_label("撤回排队");
        revoke_button.add_css_class("flat");
        revoke_button.set_visible(false);
        status_row.append(&status_spinner);
        status_row.append(&status_label);
        status_row.append(&revoke_button);
        root.append(&status_row);

        // Draft chips row (quote / mentions / attachments).
        let chips_row = gtk4::Box::new(Orientation::Horizontal, 6);
        chips_row.set_visible(false);
        root.append(&chips_row);

        // Input box.
        let composer_box = gtk4::Box::new(Orientation::Vertical, 4);
        composer_box.add_css_class("composer-box");

        let input_view = gtk4::TextView::new();
        input_view.set_wrap_mode(gtk4::WrapMode::WordChar);
        input_view.set_top_margin(6);
        input_view.set_bottom_margin(6);
        input_view.set_left_margin(8);
        input_view.set_right_margin(8);
        input_view.add_css_class("composer-text");
        let input_scroll = gtk4::ScrolledWindow::new();
        input_scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        input_scroll.set_min_content_height(INPUT_MIN_HEIGHT);
        input_scroll.set_max_content_height(INPUT_MAX_HEIGHT);
        input_scroll.set_propagate_natural_height(true);
        input_scroll.set_hexpand(true);
        input_scroll.set_child(Some(&input_view));
        composer_box.append(&input_scroll);

        // Bottom control row.
        let controls = gtk4::Box::new(Orientation::Horizontal, 6);
        controls.set_margin_start(4);
        controls.set_margin_end(4);
        controls.set_margin_bottom(4);

        let attach_button = gtk4::Button::new();
        attach_button.set_icon_name("mail-attachment-symbolic");
        attach_button.add_css_class("flat");
        attach_button.set_tooltip_text(Some("添加附件（PDF/Word/图片，单件 ≤20MB）"));
        let folder_button = gtk4::Button::new();
        folder_button.set_icon_name("folder-symbolic");
        folder_button.add_css_class("flat");
        folder_button.set_tooltip_text(Some("浏览本案/本项目材料"));

        let agent_combo = gtk4::ComboBoxText::new();
        agent_combo.set_tooltip_text(Some("Agent 后端"));
        let model_combo = gtk4::ComboBoxText::new();
        model_combo.set_tooltip_text(Some("模型"));
        let thinking_combo = gtk4::ComboBoxText::new();
        thinking_combo.set_tooltip_text(Some("思考档位"));

        let background_check = gtk4::CheckButton::with_label("后台");
        background_check.set_tooltip_text(Some("后台模式发送：任务在服务端持续运行"));

        let context_button = gtk4::Button::with_label("");
        context_button.add_css_class("flat");
        context_button.set_visible(false);
        context_button.set_tooltip_text(Some("点击压缩上下文"));

        let spacer = gtk4::Box::new(Orientation::Horizontal, 0);
        spacer.set_hexpand(true);

        let steer_button = gtk4::Button::with_label("插话");
        steer_button.add_css_class("suggested-action");
        steer_button.set_visible(false);
        steer_button.set_tooltip_text(Some("在生成过程中插话（Ctrl+Enter）"));
        let follow_up_button = gtk4::Button::with_label("追问");
        follow_up_button.set_visible(false);
        follow_up_button.set_tooltip_text(Some("当前回答结束后继续追问"));
        let send_button = gtk4::Button::with_label("发送");
        send_button.add_css_class("suggested-action");
        send_button.set_tooltip_text(Some("Ctrl+Enter 发送"));

        controls.append(&attach_button);
        controls.append(&folder_button);
        controls.append(&agent_combo);
        controls.append(&model_combo);
        controls.append(&thinking_combo);
        controls.append(&background_check);
        controls.append(&context_button);
        controls.append(&spacer);
        controls.append(&follow_up_button);
        controls.append(&steer_button);
        controls.append(&send_button);
        composer_box.append(&controls);
        root.append(&composer_box);

        // Mention and slash popovers anchored to the input area.
        let mention_popover = gtk4::Popover::new();
        let mention_list = gtk4::Box::new(Orientation::Vertical, 2);
        mention_list.set_margin_top(6);
        mention_list.set_margin_bottom(6);
        mention_list.set_margin_start(6);
        mention_list.set_margin_end(6);
        mention_popover.set_child(Some(&mention_list));
        mention_popover.set_parent(&input_scroll);

        let slash_popover = gtk4::Popover::new();
        let slash_list = gtk4::Box::new(Orientation::Vertical, 2);
        slash_list.set_margin_top(6);
        slash_list.set_margin_bottom(6);
        slash_list.set_margin_start(6);
        slash_list.set_margin_end(6);
        slash_popover.set_child(Some(&slash_list));
        slash_popover.set_parent(&input_scroll);

        let (attachment_tx, attachment_rx) = async_channel::unbounded::<DraftAttachment>();
        let (candidate_tx, candidate_rx) = async_channel::unbounded::<MentionCandidate>();

        let composer = Self {
            inner: Rc::new(ComposerInner {
                root,
                ctx,
                state,
                callbacks,
                input_view,
                input_scroll,
                send_button,
                steer_button,
                follow_up_button,
                chips_row,
                status_row,
                status_spinner,
                status_label,
                revoke_button,
                agent_combo,
                model_combo,
                thinking_combo,
                context_button,
                background_check,
                attach_button,
                folder_button,
                mention_popover,
                mention_list,
                slash_popover,
                slash_list,
                attachment_tx,
                attachment_rx,
                candidate_tx,
                candidate_rx,
                mention_ticket: Cell::new(0),
                updating: Cell::new(false),
                controls_fingerprint: RefCell::new(String::new()),
                send_label: RefCell::new(String::new()),
                context_text: RefCell::new(String::new()),
                chips_fingerprint: RefCell::new(String::new()),
                mention_token: RefCell::new(None),
                status_text: RefCell::new(String::new()),
            }),
        };
        composer.wire_input();
        composer.wire_controls(window);
        composer
    }

    // MARK: - Public text API

    pub fn text(&self) -> String {
        let buffer = self.input_view.buffer();
        let (start, end) = buffer.bounds();
        buffer.text(&start, &end, false).to_string()
    }

    pub fn set_text(&self, text: &str) {
        self.updating.set(true);
        self.input_view.buffer().set_text(text);
        self.updating.set(false);
        self.adjust_input_height();
        let text = self.text();
        self.refresh_send_state(&text);
    }

    pub fn clear_text(&self) {
        self.set_text("");
        self.mention_popover.popdown();
        self.slash_popover.popdown();
        self.mention_token.replace(None);
    }

    pub fn focus_input(&self) {
        self.input_view.grab_focus();
    }

    // MARK: - Wiring

    fn wire_input(&self) {
        let buffer = self.input_view.buffer();
        {
            let composer = self.clone();
            buffer.connect_changed(move |_| composer.on_text_changed());
        }

        let key_controller = gtk4::EventControllerKey::new();
        key_controller.set_propagation_phase(gtk4::PropagationPhase::Capture);
        {
            let composer = self.clone();
            key_controller.connect_key_pressed(move |_, key, _, state| {
                if key == gtk4::gdk::Key::Escape {
                    composer.escape();
                    return glib::Propagation::Stop;
                }
                if state.contains(gtk4::gdk::ModifierType::CONTROL_MASK)
                    && (key == gtk4::gdk::Key::Return || key == gtk4::gdk::Key::KP_Enter)
                {
                    composer.submit();
                    return glib::Propagation::Stop;
                }
                glib::Propagation::Proceed
            });
        }
        self.input_view.add_controller(key_controller);
    }

    fn wire_controls(&self, window: &libadwaita::ApplicationWindow) {
        {
            let composer = self.clone();
            self.send_button.connect_clicked(move |_| {
                if composer.ctx.store.is_streaming() {
                    (composer.callbacks.on_stop)();
                } else {
                    composer.submit();
                }
            });
        }
        {
            let composer = self.clone();
            self.steer_button.connect_clicked(move |_| {
                let text = composer.text().trim().to_string();
                if !text.is_empty() {
                    (composer.callbacks.on_steer)(text);
                }
            });
        }
        {
            let composer = self.clone();
            self.follow_up_button.connect_clicked(move |_| {
                let text = composer.text().trim().to_string();
                if !text.is_empty() {
                    (composer.callbacks.on_follow_up)(text);
                }
            });
        }
        {
            let composer = self.clone();
            self.agent_combo.connect_changed(move |combo| {
                if composer.updating.get() {
                    return;
                }
                let Some(kind) = combo.active_id().map(|id| id.to_string()) else {
                    return;
                };
                {
                    let mut state = composer.state.borrow_mut();
                    state.draft.backend = kind.clone();
                    let default_model = composer
                        .ctx
                        .store
                        .backends()
                        .into_iter()
                        .find(|backend| backend.kind == kind)
                        .and_then(|backend| backend.default_model);
                    state.draft.model = default_model;
                    state.draft.thinking = None;
                }
                composer.refresh_controls();
                (composer.callbacks.on_changed)();
            });
        }
        {
            let composer = self.clone();
            self.model_combo.connect_changed(move |combo| {
                if composer.updating.get() {
                    return;
                }
                let value = combo.active_id().map(|id| id.to_string()).unwrap_or_default();
                composer.state.borrow_mut().draft.model = if value.is_empty() {
                    None
                } else {
                    Some(value)
                };
                (composer.callbacks.on_changed)();
            });
        }
        {
            let composer = self.clone();
            self.thinking_combo.connect_changed(move |combo| {
                if composer.updating.get() {
                    return;
                }
                let value = combo.active_id().map(|id| id.to_string()).unwrap_or_default();
                composer.state.borrow_mut().draft.thinking = if value.is_empty() {
                    None
                } else {
                    Some(value)
                };
                (composer.callbacks.on_changed)();
            });
        }
        {
            let composer = self.clone();
            self.background_check.connect_toggled(move |check| {
                if composer.updating.get() {
                    return;
                }
                composer.state.borrow_mut().draft.background = check.is_active();
            });
        }
        {
            let composer = self.clone();
            self.context_button.connect_clicked(move |_| {
                (composer.callbacks.on_compact)();
            });
        }
        {
            let composer = self.clone();
            self.revoke_button.connect_clicked(move |_| {
                let store = composer.ctx.store.clone();
                composer.ctx.runtime.spawn(async move {
                    store.revoke_queued_steers().await;
                });
            });
        }
        {
            let composer = self.clone();
            let window = window.clone();
            self.attach_button
                .connect_clicked(move |_| composer.pick_attachments(&window));
        }
        {
            let composer = self.clone();
            let window = window.clone();
            self.folder_button
                .connect_clicked(move |_| composer.open_folder_sheet(&window));
        }
    }

    // MARK: - Menu rebuilds

    fn rebuild_mention_list(&self, candidates: &[MentionCandidate], notice: Option<&str>) {
        while let Some(child) = self.mention_list.first_child() {
            self.mention_list.remove(&child);
        }
        if let Some(notice) = notice {
            let label = gtk4::Label::new(Some(notice));
            label.add_css_class("dim-label");
            label.set_xalign(0.0);
            self.mention_list.append(&label);
            return;
        }
        if candidates.is_empty() {
            let label = gtk4::Label::new(Some("没有匹配的引用对象 · 试试案件名或文件名"));
            label.add_css_class("dim-label");
            label.set_xalign(0.0);
            self.mention_list.append(&label);
            return;
        }
        for candidate in candidates {
            let label = match candidate.sublabel.as_deref() {
                Some(sublabel) if !sublabel.is_empty() => {
                    format!("{} · {}", candidate.label, sublabel)
                }
                _ => candidate.label.clone(),
            };
            let button = gtk4::Button::with_label(&label);
            button.add_css_class("flat");
            button.set_halign(Align::Fill);
            if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
                inner.set_xalign(0.0);
            }
            let composer = self.clone();
            let candidate = candidate.clone();
            button.connect_clicked(move |_| composer.pick_mention(&candidate));
            self.mention_list.append(&button);
        }
    }

    fn rebuild_slash_list(&self, items: &[SlashItem]) {
        while let Some(child) = self.slash_list.first_child() {
            self.slash_list.remove(&child);
        }
        if items.is_empty() {
            let label = gtk4::Label::new(Some("没有匹配的命令或技能"));
            label.add_css_class("dim-label");
            label.set_xalign(0.0);
            self.slash_list.append(&label);
            return;
        }
        for item in items {
            let label = if item.kind == "skill" {
                format!("/skill:{} · {}", item.id, item.label)
            } else {
                format!("/{} · {}", item.id, item.label)
            };
            let button = gtk4::Button::with_label(&label);
            button.add_css_class("flat");
            button.set_halign(Align::Fill);
            if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
                inner.set_xalign(0.0);
            }
            button.set_tooltip_text(Some(if item.disabled {
                item.disabled_hint
                    .as_deref()
                    .unwrap_or(item.description.as_str())
            } else {
                item.description.as_str()
            }));
            button.set_sensitive(!item.disabled);
            let composer = self.clone();
            let item = item.clone();
            button.connect_clicked(move |_| composer.pick_slash(&item));
            self.slash_list.append(&button);
        }
    }

    // MARK: - Text change / trigger detection

    fn on_text_changed(&self) {
        if self.updating.get() {
            return;
        }
        self.adjust_input_height();
        let text = self.text();
        self.refresh_send_state(&text);

        // Slash menu: single-line text starting with `/`.
        if let Some(query) = SlashCommand::query(&text) {
            self.mention_popover.popdown();
            self.mention_token.replace(None);
            let skills = self.ctx.store.skills();
            let items = SlashCommand::items(&skills, self.ctx.store.active_session_id().is_some(), true);
            let filtered = SlashCommand::filter(&items, &query);
            self.rebuild_slash_list(&filtered);
            if !self.slash_popover.is_visible() {
                self.slash_popover.popup();
            }
            return;
        }
        if self.slash_popover.is_visible() {
            self.slash_popover.popdown();
        }

        // Mention menu: `@` token ending at the caret.
        let cursor = self.caret_text_offset();
        match Mention::detect_token(&text, cursor) {
            Some(token) => {
                if token.trigger != "@" {
                    return;
                }
                let changed = self
                    .mention_token
                    .borrow()
                    .as_ref()
                    .map(|previous| previous.query != token.query || previous.start != token.start)
                    .unwrap_or(true);
                let query_changed = self
                    .mention_token
                    .borrow()
                    .as_ref()
                    .map(|previous| previous.query != token.query)
                    .unwrap_or(true);
                self.mention_token.replace(Some(token.clone()));
                if query_changed {
                    self.request_mention_candidates(&token.query);
                    self.mention_list_fill_placeholder();
                } else if changed {
                    self.request_mention_candidates(&token.query);
                }
                if !self.mention_popover.is_visible() {
                    self.mention_popover.popup();
                }
            }
            None => {
                if self.mention_token.borrow().is_some() {
                    self.mention_token.replace(None);
                    self.mention_popover.popdown();
                }
            }
        }
    }

    fn mention_list_fill_placeholder(&self) {
        while let Some(child) = self.mention_list.first_child() {
            self.mention_list.remove(&child);
        }
        let label = gtk4::Label::new(Some("正在搜索案件、合同与本案材料…"));
        label.add_css_class("dim-label");
        label.set_xalign(0.0);
        self.mention_list.append(&label);
    }

    fn caret_text_offset(&self) -> usize {
        let buffer = self.input_view.buffer();
        let insert = buffer.iter_at_mark(&buffer.get_insert());
        buffer
            .text(&buffer.start_iter(), &insert, false)
            .encode_utf16()
            .count()
    }

    fn adjust_input_height(&self) {
        let buffer = self.input_view.buffer();
        let lines = buffer.line_count().clamp(1, 7) as i32;
        let height = (lines * 22 + 14).clamp(INPUT_MIN_HEIGHT, INPUT_MAX_HEIGHT);
        self.input_scroll.set_min_content_height(height);
    }

    fn request_mention_candidates(&self, query: &str) {
        let ticket = self.mention_ticket.get().wrapping_add(1);
        self.mention_ticket.set(ticket);
        let scope = self.state.borrow().selected_scope.clone();
        let client = self.ctx.client.clone();
        let tx = self.candidate_tx.clone();
        let query = query.trim().to_string();
        self.ctx.runtime.spawn(async move {
            let mut out: Vec<MentionCandidate> = Vec::new();
            // Bound folder entries of the current scope come first.
            if let Some(path) = folder_entries_path(&scope) {
                let params: Vec<(&str, String)> = Vec::new();
                if let Ok(value) = client.get::<Value>(&path, &params).await {
                    let mut entries = folder_entry_candidates(&scope, &value);
                    if !query.is_empty() {
                        let needle = query.to_lowercase();
                        entries.retain(|entry| {
                            entry.label.to_lowercase().contains(&needle)
                                || entry
                                    .sublabel
                                    .as_deref()
                                    .unwrap_or("")
                                    .to_lowercase()
                                    .contains(&needle)
                        });
                    }
                    out.extend(entries);
                }
            }
            if !query.is_empty() {
                if let Ok(value) = client
                    .get::<Value>(
                        "search",
                        &[("q", query.clone()), ("limit", "8".to_string())],
                    )
                    .await
                {
                    out.extend(global_search_candidates(&value));
                }
            }
            for candidate in out {
                if tx.send(candidate).await.is_err() {
                    break;
                }
            }
        });
    }

    fn pick_mention(&self, candidate: &MentionCandidate) {
        let text = self.text();
        let token = self.mention_token.borrow().clone();
        let insert = mention_insert_token(candidate);
        let (next, cursor_utf16) = match token {
            Some(token) => {
                let (text, caret) = Mention::insert(&text, &token, &insert);
                (text, caret)
            }
            None => {
                let next = format!("{text}{insert} ");
                (next, text.encode_utf16().count() + insert.encode_utf16().count() + 1)
            }
        };
        self.set_text(&next);
        let buffer = self.input_view.buffer();
        let mut iter = buffer.start_iter();
        let mut consumed = 0usize;
        while consumed < cursor_utf16 && !iter.is_end() {
            iter.forward_char();
            consumed += iter.char().len_utf16();
        }
        buffer.place_cursor(&iter);
        self.mention_popover.popdown();
        self.mention_token.replace(None);
        self.add_mention(candidate);
        (self.callbacks.on_pick_mention)(candidate.clone());
        self.input_view.grab_focus();
        self.adjust_input_height();
    }

    fn pick_slash(&self, item: &SlashItem) {
        self.slash_popover.popdown();
        self.clear_text();
        match item.kind.as_str() {
            "skill" => {
                self.set_text(&format!("/skill:{} ", item.id));
                self.input_view.grab_focus();
            }
            _ => match item.id.as_str() {
                "compact" => (self.callbacks.on_compact)(),
                "manage-skills" => (self.callbacks.on_open_skills)(),
                _ => {}
            },
        }
    }

    fn escape(&self) {
        self.mention_popover.popdown();
        self.slash_popover.popdown();
        self.mention_token.replace(None);
    }

    fn submit(&self) {
        let text = self.text();
        if text.trim().is_empty() {
            return;
        }
        if self.ctx.store.is_streaming() {
            // Ctrl+Enter while streaming steers the running turn.
            (self.callbacks.on_steer)(text.trim().to_string());
            return;
        }
        (self.callbacks.on_send)();
    }

    // MARK: - Attachments / folder sheet

    fn pick_attachments(&self, window: &libadwaita::ApplicationWindow) {
        let filter = gtk4::FileFilter::new();
        filter.set_name(Some("支持的附件（PDF/Word/图片/文本）"));
        for extension in ALLOWED_EXTENSIONS {
            filter.add_suffix(extension);
        }
        let filters = gtk4::gio::ListStore::new::<gtk4::FileFilter>();
        filters.append(&filter);
        let file_dialog = gtk4::FileDialog::new();
        file_dialog.set_title("选择附件");
        file_dialog.set_filters(Some(&filters));
        let tx = self.attachment_tx.clone();
        let runtime = self.ctx.runtime.handle().clone();
        file_dialog.open_multiple(
            Some(window),
            None::<&gtk4::gio::Cancellable>,
            move |result| {
                let Ok(files) = result else {
                    return;
                };
                let mut paths: Vec<std::path::PathBuf> = Vec::new();
                for index in 0..files.n_items() {
                    if let Some(file) = files.item(index).and_downcast::<gtk4::gio::File>() {
                        if let Some(path) = file.path() {
                            paths.push(path);
                        }
                    }
                }
                let tx = tx.clone();
                runtime.spawn(async move {
                    for path in paths {
                        let filename = path
                            .file_name()
                            .map(|name| name.to_string_lossy().to_string())
                            .unwrap_or_default();
                        let extension = path
                            .extension()
                            .map(|ext| ext.to_string_lossy().to_lowercase())
                            .unwrap_or_default();
                        if filename.is_empty() || !ALLOWED_EXTENSIONS.contains(&extension.as_str())
                        {
                            let _ = tx
                                .send(DraftAttachment {
                                    id: format!("notice:{filename}"),
                                    filename: format!("附件格式不支持：{filename}"),
                                    mime: String::new(),
                                    size: 0,
                                    data: None,
                                })
                                .await;
                            continue;
                        }
                        let size = std::fs::metadata(&path).map(|meta| meta.len()).unwrap_or(0);
                        if size as usize > MAX_ATTACHMENT_BYTES {
                            let _ = tx
                                .send(DraftAttachment {
                                    id: format!("notice:{filename}"),
                                    filename: format!("附件超过 20MB 上限：{filename}"),
                                    mime: String::new(),
                                    size: 0,
                                    data: None,
                                })
                                .await;
                            continue;
                        }
                        match std::fs::read(&path) {
                            Ok(data) if !data.is_empty() => {
                                let attachment = DraftAttachment {
                                    id: uuid_like(&filename),
                                    mime: mime_for_extension(&extension).to_string(),
                                    filename,
                                    size: data.len() as i64,
                                    data: Some(data),
                                };
                                if tx.send(attachment).await.is_err() {
                                    break;
                                }
                            }
                            _ => {
                                let _ = tx
                                    .send(DraftAttachment {
                                        id: format!("notice:{filename}"),
                                        filename: format!("无法读取附件：{filename}"),
                                        mime: String::new(),
                                        size: 0,
                                        data: None,
                                    })
                                    .await;
                            }
                        }
                    }
                });
            },
        );
    }

    fn open_folder_sheet(&self, window: &libadwaita::ApplicationWindow) {
        let scope = {
            let state = self.state.borrow();
            if state.draft_mode {
                state.selected_scope.clone()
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
                    .map(|session| scope_of_session(&session))
                    .unwrap_or_else(|| state.selected_scope.clone())
            }
        };
        if scope.kind == fachuan_core::ScopeKind::Chat || scope.ref_id.is_none() {
            (self.callbacks.on_notice)(
                "当前归属没有绑定文件夹，请在案件或项目下浏览材料".to_string(),
            );
            return;
        }
        let composer = self.clone();
        crate::folder_sheet::open_folder_sheet(
            window,
            self.ctx.clone(),
            scope,
            Rc::new(move |candidate| {
                composer.add_mention(&candidate);
            }),
        );
    }

    fn add_mention(&self, candidate: &MentionCandidate) {
        let scope = self.state.borrow().selected_scope.clone();
        if let Some(issue) = Mention::validation_issue(candidate, Some(&scope)) {
            (self.callbacks.on_notice)(issue);
            return;
        }
        let owner = self.ctx.store.draft_owner();
        if !self.ctx.store.pick_mention(candidate.clone(), &owner) {
            if let Some(error) = self.ctx.store.error_message() {
                (self.callbacks.on_notice)(error);
            }
            return;
        }
        (self.callbacks.on_changed)();
    }

    // MARK: - State refresh

    /// Drain async results (attachments, mention candidates) and refresh the
    /// button/control/context/status widgets from the store snapshots.
    pub fn update_state(&self) {
        let mut attachments_dirty = false;
        while let Ok(attachment) = self.attachment_rx.try_recv() {
            if attachment.data.as_ref().map(|data| data.is_empty()).unwrap_or(true)
                && attachment.mime.is_empty()
            {
                // Validation notice encoded by the picker task.
                (self.callbacks.on_notice)(attachment.filename);
                continue;
            }
            let owner = self.ctx.store.draft_owner();
            let duplicate = self
                .ctx
                .store
                .draft()
                .attachments
                .iter()
                .any(|existing| existing.filename == attachment.filename);
            if !duplicate {
                self.ctx.store.add_attachment(attachment, &owner);
            } else {
                (self.callbacks.on_notice)("已添加同名附件".to_string());
            }
            attachments_dirty = true;
        }
        if attachments_dirty {
            (self.callbacks.on_changed)();
        }

        if self.mention_popover.is_visible() {
            let mut candidates: Vec<MentionCandidate> = Vec::new();
            while let Ok(candidate) = self.candidate_rx.try_recv() {
                candidates.push(candidate);
            }
            if !candidates.is_empty() {
                self.rebuild_mention_list(&candidates, None);
            }
        } else {
            while self.candidate_rx.try_recv().is_ok() {}
        }

        self.refresh_chips();
        self.refresh_controls();
        let text = self.text();
        self.refresh_send_state(&text);
        self.refresh_context();
        self.refresh_status();
    }

    fn refresh_send_state(&self, text: &str) {
        let streaming = self.ctx.store.is_streaming();
        let has_text = !text.trim().is_empty();
        let label = if streaming { "停止" } else { "发送" };
        if *self.send_label.borrow() != label {
            self.send_label.replace(label.to_string());
            self.send_button.set_label(label);
            if streaming {
                self.send_button.remove_css_class("suggested-action");
                self.send_button.add_css_class("destructive-action");
            } else {
                self.send_button.remove_css_class("destructive-action");
                self.send_button.add_css_class("suggested-action");
            }
        }
        self.steer_button.set_visible(streaming && has_text);
        self.steer_button.set_sensitive(has_text);
        self.follow_up_button.set_visible(streaming);
        self.follow_up_button.set_sensitive(has_text);
    }

    fn refresh_context(&self) {
        let (used, total) = self.ctx.store.context();
        let text = match (used, total) {
            (Some(used), Some(total)) if total > 0 => {
                let percent = (used as f64 / total as f64 * 100.0).round() as i64;
                format!("上下文 {used} / {total} · {percent}%")
            }
            (Some(used), Some(total)) => format!("上下文 {used} / {total}"),
            (Some(used), None) => format!("上下文 {used}"),
            _ => String::new(),
        };
        let has_session = self.ctx.store.active_session_id().is_some();
        if *self.context_text.borrow() != text {
            self.context_text.replace(text.clone());
            self.context_button.set_label(&text);
        }
        self.context_button
            .set_visible(!text.is_empty() && has_session);
        self.context_button.set_sensitive(has_session);
    }

    fn refresh_status(&self) {
        let streaming = self.ctx.store.is_streaming();
        let mut parts: Vec<String> = Vec::new();
        if streaming {
            parts.push("正在生成…".to_string());
        }
        let queued = self.ctx.store.queued_steers();
        if !queued.is_empty() {
            parts.push(format!("已排队 {} 条插话 / 追问", queued.len()));
        }
        if let Some((action, state)) = self.ctx.store.ui_action_banner() {
            let label = match state.as_str() {
                "ok" => "已完成",
                "error" => "无法执行",
                _ => "处理中",
            };
            parts.push(format!("页面动作 {action}：{label}"));
        }
        let text = parts.join(" · ");
        if *self.status_text.borrow() != text {
            self.status_text.replace(text.clone());
            self.status_label.set_text(&text);
        }
        self.status_row.set_visible(!text.is_empty());
        self.revoke_button.set_visible(!self.ctx.store.queued_steers().is_empty());
        if streaming {
            if !self.status_spinner.is_spinning() {
                self.status_spinner.start();
            }
            self.status_spinner.set_visible(true);
        } else {
            self.status_spinner.stop();
            self.status_spinner.set_visible(false);
        }
    }

    /// Rebuild agent/model/thinking combos when backends or selection changed.
    pub fn refresh_controls(&self) {
        let backends = self.ctx.store.backends();
        let default_backend = self.ctx.settings.borrow().default_backend.clone();
        // Ensure a backend is selected (settings default → first available).
        {
            let mut state = self.state.borrow_mut();
            let known = backends
                .iter()
                .any(|backend| backend.kind == state.draft.backend);
            if !known {
                let preferred = backends
                    .iter()
                    .find(|backend| backend.kind == default_backend && backend.available)
                    .or_else(|| backends.iter().find(|backend| backend.available))
                    .or_else(|| backends.first());
                if let Some(backend) = preferred {
                    state.draft.backend = backend.kind.clone();
                    state.draft.model = backend.default_model.clone();
                }
            }
        }

        let selected = {
            let state = self.state.borrow();
            (
                state.draft.backend.clone(),
                state.draft.model.clone(),
                state.draft.thinking.clone(),
                state.draft.background,
            )
        };

        let mut fingerprint = String::new();
        for backend in &backends {
            fingerprint.push_str(&backend.kind);
            fingerprint.push_str(&backend.label);
            fingerprint.push_str(&backend.default_model.clone().unwrap_or_default());
            for model in &backend.models {
                fingerprint.push_str(model);
            }
            for level in &backend.thinking_levels {
                fingerprint.push_str(level);
            }
            fingerprint.push_str(&backend.available.to_string());
        }
        fingerprint.push_str(&format!("{selected:?}"));

        if *self.controls_fingerprint.borrow() == fingerprint {
            self.agent_combo.set_sensitive(!backends.is_empty());
            return;
        }
        self.controls_fingerprint.replace(fingerprint);
        self.updating.set(true);
        self.agent_combo.remove_all();
        for backend in &backends {
            let label = if backend.label.is_empty() {
                backend.kind.clone()
            } else if backend.available {
                backend.label.clone()
            } else {
                format!("{}（不可用）", backend.label)
            };
            self.agent_combo.append(Some(&backend.kind), &label);
        }
        if !selected.0.is_empty() {
            self.agent_combo.set_active_id(Some(&selected.0));
        }

        let chosen = backends
            .iter()
            .find(|backend| backend.kind == selected.0)
            .cloned();
        let models: Vec<String> = chosen
            .as_ref()
            .map(|backend| backend.models.clone())
            .unwrap_or_default();
        let thinking_levels: Vec<String> = chosen
            .as_ref()
            .map(|backend| backend.thinking_levels.clone())
            .unwrap_or_default();

        self.model_combo.remove_all();
        self.model_combo.append(Some(""), "默认模型");
        for model in &models {
            self.model_combo.append(Some(model), model);
        }
        if let Some(model) = selected.1.as_deref() {
            if !models.iter().any(|existing| existing == model) {
                self.model_combo.append(Some(model), model);
            }
            self.model_combo.set_active_id(Some(model));
        } else {
            self.model_combo.set_active_id(Some(""));
        }

        self.thinking_combo.remove_all();
        self.thinking_combo.append(Some(""), "默认思考档位");
        for level in &thinking_levels {
            self.thinking_combo.append(Some(level), level);
        }
        if let Some(thinking) = selected.2.as_deref() {
            if !thinking_levels.iter().any(|existing| existing == thinking) {
                self.thinking_combo.append(Some(thinking), thinking);
            }
            self.thinking_combo.set_active_id(Some(thinking));
        } else {
            self.thinking_combo.set_active_id(Some(""));
        }
        self.background_check.set_active(selected.3);
        self.updating.set(false);

        self.agent_combo.set_sensitive(!backends.is_empty());
        self.model_combo.set_sensitive(!selected.0.is_empty());
        self.thinking_combo.set_sensitive(!selected.0.is_empty());
    }

    pub fn refresh_mentions_display(&self) {
        self.refresh_chips();
    }

    fn refresh_chips(&self) {
        let draft = self.ctx.store.draft();
        let quote = draft.quote.clone();
        let mentions = draft.mentions.clone();
        let attachments = draft.attachments.clone();
        let mut fingerprint = String::new();
        if let Some(quote) = &quote {
            fingerprint.push_str(&quote.name);
            fingerprint.push_str(&quote.subpath);
        }
        for mention in &mentions {
            fingerprint.push_str(&mention.label);
        }
        for attachment in &attachments {
            fingerprint.push_str(&attachment.filename);
            fingerprint.push_str(&format!("{}:", attachment.size));
        }
        if *self.chips_fingerprint.borrow() == fingerprint {
            return;
        }
        self.chips_fingerprint.replace(fingerprint.clone());
        while let Some(child) = self.chips_row.first_child() {
            self.chips_row.remove(&child);
        }
        self.chips_row.set_visible(!fingerprint.is_empty());

        if let Some(quote) = quote {
            let label = format!("选段：{}", quote.name);
            let store = self.ctx.store.clone();
            let on_changed = self.callbacks.on_changed.clone();
            self.chips_row.append(&removable_chip(
                &label,
                "chip-meta",
                "移除选段引用",
                Rc::new(move || {
                    let owner = store.draft_owner();
                    store.set_pending_quote(None, &owner);
                    on_changed();
                }),
            ));
        }
        for (index, mention) in mentions.iter().enumerate() {
            let label = format!("@{}", mention.label);
            let store = self.ctx.store.clone();
            let on_changed = self.callbacks.on_changed.clone();
            self.chips_row.append(&removable_chip(
                &label,
                "chip-cite",
                mention.sublabel.as_deref().unwrap_or("移除引用"),
                Rc::new(move || {
                    let owner = store.draft_owner();
                    store.remove_mention(index, &owner);
                    on_changed();
                }),
            ));
        }
        for attachment in attachments.iter() {
            let label = format!("📎 {}", attachment.filename);
            let store = self.ctx.store.clone();
            let on_changed = self.callbacks.on_changed.clone();
            let id = attachment.id.clone();
            self.chips_row.append(&removable_chip(
                &label,
                "chip-meta",
                "移除附件",
                Rc::new(move || {
                    let owner = store.draft_owner();
                    store.remove_attachment(&id, &owner);
                    on_changed();
                }),
            ));
        }
    }
}

fn removable_chip(
    label: &str,
    css_class: &str,
    tooltip: &str,
    on_remove: Rc<dyn Fn()>,
) -> gtk4::Widget {
    let chip = gtk4::Box::new(Orientation::Horizontal, 4);
    chip.add_css_class("chip");
    chip.add_css_class(css_class);
    let text = gtk4::Label::new(Some(label));
    text.set_tooltip_text(Some(tooltip));
    chip.append(&text);
    let remove = gtk4::Button::with_label("×");
    remove.add_css_class("flat");
    remove.set_tooltip_text(Some("移除"));
    remove.connect_clicked(move |_| on_remove());
    chip.append(&remove);
    chip.upcast()
}

/// Folder-entries endpoint for contract/case scopes; `None` for chat.
pub fn folder_entries_path(scope: &SessionScope) -> Option<String> {
    match scope.kind {
        fachuan_core::ScopeKind::Contract => scope
            .ref_id
            .map(|id| format!("contracts/{id}/folder-entries")),
        fachuan_core::ScopeKind::Case => {
            scope.ref_id.map(|id| format!("cases/{id}/folder-entries"))
        }
        fachuan_core::ScopeKind::Chat => None,
    }
}

fn scope_of_session(session: &fachuan_core::AgentSession) -> SessionScope {
    if let Some(case_id) = session.case_id {
        return SessionScope {
            kind: fachuan_core::ScopeKind::Case,
            ref_id: Some(case_id),
            title: session.scope_name.clone().unwrap_or_default(),
        };
    }
    if let Some(contract_id) = session.contract_id {
        return SessionScope {
            kind: fachuan_core::ScopeKind::Contract,
            ref_id: Some(contract_id),
            title: session.scope_name.clone().unwrap_or_default(),
        };
    }
    SessionScope::chat()
}

fn mime_for_extension(extension: &str) -> &'static str {
    match extension {
        "pdf" => "application/pdf",
        "docx" => "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "doc" => "application/msword",
        "png" => "image/png",
        "jpg" | "jpeg" => "image/jpeg",
        "tif" | "tiff" => "image/tiff",
        _ => "application/octet-stream",
    }
}

fn mention_insert_token(candidate: &MentionCandidate) -> String {
    format!("@{}", candidate.label.replace(char::is_whitespace, "_"))
}

fn folder_entry_candidates(scope: &SessionScope, value: &serde_json::Value) -> Vec<MentionCandidate> {
    let owner_kind = if scope.kind == fachuan_core::ScopeKind::Case { "case" } else { "contract" };
    let owner_id = scope.ref_id.unwrap_or(0);
    let mut out = Vec::new();
    if let Some(folders) = value.get("folders").and_then(|v| v.as_array()) {
        for folder in folders {
            let name = folder.get("name").and_then(|v| v.as_str()).unwrap_or("");
            let subpath = folder.get("subpath").and_then(|v| v.as_str()).unwrap_or("");
            if name.is_empty() || subpath.is_empty() {
                continue;
            }
            out.push(MentionCandidate {
                kind: "folder".to_string(),
                ref_id: None,
                label: name.to_string(),
                sublabel: Some(subpath.to_string()),
                subpath: Some(subpath.to_string()),
                owner_kind: owner_kind.to_string(),
                owner_id,
            });
        }
    }
    if let Some(files) = value.get("files").and_then(|v| v.as_array()) {
        for file in files {
            let name = file.get("name").and_then(|v| v.as_str()).unwrap_or("");
            let subpath = file.get("subpath").and_then(|v| v.as_str()).unwrap_or("");
            if name.is_empty() || subpath.is_empty() {
                continue;
            }
            out.push(MentionCandidate {
                kind: "document".to_string(),
                ref_id: None,
                label: name.to_string(),
                sublabel: Some(subpath.to_string()),
                subpath: Some(subpath.to_string()),
                owner_kind: owner_kind.to_string(),
                owner_id,
            });
        }
    }
    out
}

fn global_search_candidates(value: &serde_json::Value) -> Vec<MentionCandidate> {
    let mut out = Vec::new();
    for (key, kind) in [("cases", "case"), ("contracts", "contract")] {
        if let Some(items) = value.get(key).and_then(|v| v.as_array()) {
            for item in items {
                let Some(id) = item.get("id").and_then(|v| v.as_i64()) else { continue };
                let title = item.get("title").and_then(|v| v.as_str()).unwrap_or("").to_string();
                let subtitle = item.get("subtitle").and_then(|v| v.as_str()).unwrap_or("").to_string();
                out.push(MentionCandidate {
                    kind: kind.to_string(),
                    ref_id: Some(id),
                    label: title,
                    sublabel: Some(subtitle),
                    subpath: Some(".".to_string()),
                    owner_kind: kind.to_string(),
                    owner_id: id,
                });
            }
        }
    }
    out
}

fn uuid_like(seed: &str) -> String {
    use std::hash::{Hash, Hasher};
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let mut hasher = std::collections::hash_map::DefaultHasher::new();
    seed.hash(&mut hasher);
    COUNTER.fetch_add(1, Ordering::Relaxed).hash(&mut hasher);
    format!("att-{:016x}", hasher.finish())
}
