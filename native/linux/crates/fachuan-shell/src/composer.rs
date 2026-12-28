//! Composer: growing text input, drag-and-drop files & clipboard image paste,
//! draft chips, modern GTK4 `DropDown` selectors (agent / model / thinking),
//! `@` mention and `/` slash menus, and event-driven async channels.

use std::cell::{Cell, RefCell};
use std::ops::Deref;
use std::path::PathBuf;
use std::rc::Rc;
use std::sync::Arc;
use std::time::{SystemTime, UNIX_EPOCH};

use fachuan_core::mcp::GlobalApprovalMode;
use fachuan_core::mention::{Mention, MentionCandidate, MentionMenuStatus, MentionToken};
use fachuan_core::pseudonym::{
    LocalPseudonymizer, PseudonymCategory, PseudonymSessionMap, StreamingDePseudonymizer,
};
use fachuan_core::slash_command::{SlashCommand, SlashItem};
use fachuan_core::SessionScope;
use gtk4::prelude::*;
use gtk4::{gdk, glib, Align, Orientation};
use serde_json::Value;

use crate::app::AppContext;
use crate::bot_tab::BotState;

const MAX_ATTACHMENT_BYTES: usize = 20 * 1024 * 1024;
const ALLOWED_EXTENSIONS: [&str; 8] = ["pdf", "docx", "doc", "png", "jpg", "jpeg", "tif", "tiff"];
// 输入框高度基线（100% 界面字号）。字号倍率非 1.0 时由 `input_height_metrics` 一起放大：
// `.composer-text` 属内容域，按完整倍率长，高度不跟着长的话 160% 字号的文字会被裁掉。
const INPUT_MIN_HEIGHT: i32 = 36;
const INPUT_MAX_HEIGHT: i32 = 140;
/// 单行行高基线（像素）。
const INPUT_LINE_HEIGHT: i32 = 22;
/// 上下内边距合计基线（像素）。
const INPUT_PADDING: i32 = 14;

pub struct ComposerCallbacks {
    pub on_send: Rc<dyn Fn()>,
    pub on_stop: Rc<dyn Fn()>,
    pub on_steer: Rc<dyn Fn(String)>,
    pub on_follow_up: Rc<dyn Fn(String)>,
    pub on_compact: Rc<dyn Fn()>,
    pub on_open_skills: Rc<dyn Fn()>,
    pub on_pick_mention: Rc<dyn Fn(MentionCandidate)>,
    pub on_changed: Rc<dyn Fn()>,
    /// 草稿发生用户可见变更（打字/粘贴/删除，或附件、@ 提及、引用等材料变化）
    /// ——供草稿去抖自动保存（UX-232；材料变更 UX-237）。
    /// 注意：程序化 `set_text`/`clear_text` 因 `updating` 守卫**不触发** `on_text_changed`，
    /// 需调用方显式补排（accept_attachment / add_mention（pick_mention 成功路径经它排）/
    /// pick_slash / chips 回调）；bot_tab 侧程序化换稿走 `spawn_flush_if_dirty()` 直刷，
    /// 登出与发送成功则故意不排（review/UX-242 低-3）。
    pub on_text_edited: Rc<dyn Fn()>,
    pub on_notice: Rc<dyn Fn(String)>,
    /// 从「本地草稿」菜单选中一条本地草稿（UX-226b）。
    pub on_select_local_draft: Rc<dyn Fn(fachuan_core::draft::DraftKey)>,
    /// 打开发送预览弹层（对齐 Apple `onPreview`，UX-249）。
    pub on_preview: Rc<dyn Fn()>,
}

pub use fachuan_core::draft::DraftAttachment;

/// `@` 候选异步结果：票据、候选列表、以及「空结果/无权限/离线」提示文案。
type MentionCandidatesMessage = (u64, Vec<MentionCandidate>, Option<String>);

/// 当前打开的补全弹层：`@` 提及 / `/` 命令与技能。两者共用同一套键盘导航
/// （Up/Down 移动高亮、Enter/Tab 选中、Esc 关闭）与 Low 序数播报（审计 P1-4）。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum CompletionMenu {
    Mention,
    Slash,
}

pub struct ComposerInner {
    pub root: gtk4::Box,
    composer_box: gtk4::Box,
    ctx: Arc<AppContext>,
    state: Rc<RefCell<BotState>>,
    callbacks: ComposerCallbacks,
    input_view: gtk4::TextView,
    input_scroll: gtk4::ScrolledWindow,
    /// 空输入框上的占位提示（对齐 Apple `placeholder`，按流式/后台/归属变化，UX-248）。
    placeholder_label: gtk4::Label,
    send_button: gtk4::Button,
    steer_button: gtk4::Button,
    follow_up_button: gtk4::Button,
    chips_scroll: gtk4::ScrolledWindow,
    chips_row: gtk4::Box,
    status_row: gtk4::Box,
    status_spinner: gtk4::Spinner,
    status_label: gtk4::Label,
    revoke_button: gtk4::Button,
    local_drafts_button: gtk4::MenuButton,
    local_drafts_popover: gtk4::Popover,
    local_drafts_list: gtk4::Box,
    agent_dropdown: gtk4::DropDown,
    agent_ids: RefCell<Vec<String>>,
    model_dropdown: gtk4::DropDown,
    model_ids: RefCell<Vec<String>>,
    thinking_dropdown: gtk4::DropDown,
    thinking_ids: RefCell<Vec<String>>,
    /// 全局审批模式开关（需审批 ↔ 免审批，对齐 Apple `ComposerToolbar.globalApprovalPill`）。
    approval_button: gtk4::Button,
    /// 是否已经发起过一次全局审批模式的惰性拉取（首次刷新只拉一次）。
    approval_mode_requested: Cell<bool>,
    /// 审批按钮当前 tooltip（两态切换，变化才写）。
    approval_tooltip: RefCell<String>,
    context_button: gtk4::Button,
    /// 「预览」按钮：非流式且正文非空时显示（Apple `onPreview`，UX-249）。
    preview_button: gtk4::Button,
    background_check: gtk4::CheckButton,
    /// 「假名化」开关：发送前把公司/自然人/证件号/手机号换成本机占位符。
    pseudonym_toggle: gtk4::ToggleButton,
    /// 当前会话的原文 ↔ 占位符映射。**只在内存里**（不落盘、不写日志），
    /// 进程退出即丢；开关布尔本身另存 `pseudonym.json`。
    pseudonym_map: RefCell<PseudonymSessionMap>,
    attach_button: gtk4::Button,
    folder_button: gtk4::Button,
    mention_popover: gtk4::Popover,
    mention_list: gtk4::Box,
    slash_popover: gtk4::Popover,
    slash_list: gtk4::Box,
    attachment_tx: async_channel::Sender<DraftAttachment>,
    candidate_tx: async_channel::Sender<MentionCandidatesMessage>,
    mention_ticket: Cell<u64>,
    /// 待触发的 `@` 查询去抖计时器；重复调度/离开 token、含外部 set_text 换稿时取消。
    mention_debounce: Cell<Option<glib::SourceId>>,
    /// 待触发的状态条 spinner 延迟显示定时器（短回答不闪，UX-217）。
    status_spinner_timer: Cell<Option<glib::SourceId>>,
    /// 补全弹层（`@`/`/` 共用）序数播报的尾缘补播定时器（长按方向键松手后补播最终项，UX-241）。
    menu_announce_timer: Cell<Option<glib::SourceId>>,
    /// 上一次真的播出去过的序数 (0-based 高亮, 候选数)：尾缘补播据此避免重复念同一句
    /// （250ms 内若有 Medium/High 刷新去重槽，单靠 300ms 去重拦不住，UX-241c）。
    menu_announce_last: Cell<Option<(usize, usize)>>,
    /// `@` 浮层里当前键盘高亮的候选下标。
    mention_highlight: Cell<usize>,
    /// `/` 浮层里当前键盘高亮的项下标。
    slash_highlight: Cell<usize>,
    /// 上一次 `/` 过滤查询：查询变化时高亮回到第一项（审计 P1-4）。
    slash_query: RefCell<String>,
    updating: Cell<bool>,
    controls_fingerprint: RefCell<String>,
    send_label: RefCell<String>,
    context_text: RefCell<String>,
    /// 上下文按钮当前 tooltip（压缩中/平常两态，变化才写，UX-254b）。
    context_tooltip: RefCell<String>,
    chips_fingerprint: RefCell<String>,
    /// 本地草稿菜单的上次渲染指纹，相同就不拆建菜单项（UX-229）。
    local_drafts_fingerprint: RefCell<String>,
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

        // Run status row (streaming / queued steers / ui_action).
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
        // 本地草稿入口：状态行末端的「本地草稿 (N)」菜单（UX-226b，对标 Apple BotChatView 的 draftStatus）。
        let local_drafts_button = gtk4::MenuButton::new();
        local_drafts_button.add_css_class("flat");
        local_drafts_button.set_visible(false);
        local_drafts_button
            .set_tooltip_text(Some("切换到本账号下未选中的本地草稿"));
        let local_drafts_popover = gtk4::Popover::new();
        let local_drafts_list = gtk4::Box::new(Orientation::Vertical, 2);
        local_drafts_list.set_margin_top(6);
        local_drafts_list.set_margin_bottom(6);
        local_drafts_list.set_margin_start(6);
        local_drafts_list.set_margin_end(6);
        // 草稿多时限高 320px 并纵向滚动，避免菜单撑出屏幕（UX-229）。
        let local_drafts_scroll = gtk4::ScrolledWindow::new();
        local_drafts_scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        local_drafts_scroll.set_propagate_natural_height(true);
        local_drafts_scroll.set_max_content_height(320);
        local_drafts_scroll.set_child(Some(&local_drafts_list));
        local_drafts_popover.set_child(Some(&local_drafts_scroll));
        local_drafts_button.set_popover(Some(&local_drafts_popover));
        status_row.append(&status_spinner);
        status_row.append(&status_label);
        status_row.append(&revoke_button);
        status_row.append(&local_drafts_button);
        root.append(&status_row);

        // Draft chips row inside a horizontal scroller so many chips never widen the window.
        let chips_row = gtk4::Box::new(Orientation::Horizontal, 6);
        let chips_scroll = gtk4::ScrolledWindow::new();
        chips_scroll.set_policy(gtk4::PolicyType::Automatic, gtk4::PolicyType::Never);
        chips_scroll.set_propagate_natural_height(true);
        chips_scroll.set_child(Some(&chips_row));
        chips_scroll.set_visible(false);
        root.append(&chips_scroll);

        // Input box (also acts as Drag-and-Drop target for attachments).
        let composer_box = gtk4::Box::new(Orientation::Vertical, 4);
        composer_box.add_css_class("composer-box");

        let input_view = gtk4::TextView::new();
        // 输入框无可见 Label：补 a11y 名称，读屏聚焦时知道这是「消息输入框」（UX-244）。
        input_view.update_property(&[gtk4::accessible::Property::Label("消息输入框")]);
        input_view.set_wrap_mode(gtk4::WrapMode::WordChar);
        input_view.set_top_margin(6);
        input_view.set_bottom_margin(6);
        input_view.set_left_margin(8);
        input_view.set_right_margin(8);
        input_view.add_css_class("composer-text");
        let input_scroll = gtk4::ScrolledWindow::new();
        input_scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        let input_metrics = input_height_metrics(ctx.settings.borrow().text_scale);
        input_scroll.set_min_content_height(input_metrics.min);
        input_scroll.set_max_content_height(input_metrics.max);
        input_scroll.set_propagate_natural_height(true);
        input_scroll.set_hexpand(true);
        input_scroll.set_child(Some(&input_view));
        // 空输入框占位提示（对齐 Apple `placeholder`）：不接鼠标、不进无障碍树（输入框已有
        // Label「消息输入框」），只作视觉提示（UX-248）。
        let placeholder_label = gtk4::Label::new(None);
        placeholder_label.add_css_class("dim-label");
        placeholder_label.set_halign(Align::Start);
        placeholder_label.set_valign(Align::Start);
        placeholder_label.set_margin_top(6);
        placeholder_label.set_margin_start(10);
        placeholder_label.set_margin_end(8);
        placeholder_label.set_xalign(0.0);
        placeholder_label.set_hexpand(true);
        // 空态输入区只有 36px 高：换行会被裁掉第二行，改用单行末尾省略号（review/UX-248 低-1）。
        placeholder_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        placeholder_label.set_can_target(false);
        placeholder_label.update_state(&[gtk4::accessible::State::Hidden(true)]);
        let input_overlay = gtk4::Overlay::new();
        input_overlay.set_child(Some(&input_scroll));
        input_overlay.add_overlay(&placeholder_label);
        composer_box.append(&input_overlay);

        // Bottom control row.
        let controls = gtk4::Box::new(Orientation::Horizontal, 6);
        controls.set_margin_start(4);
        controls.set_margin_end(4);
        controls.set_margin_bottom(4);

        let attach_button = gtk4::Button::new();
        attach_button.set_icon_name("mail-attachment-symbolic");
        attach_button.add_css_class("flat");
        attach_button.set_tooltip_text(Some("添加附件（PDF/Word/图片，单件 ≤20MB，或直接拖入）"));
        // 图标按钮无可见文字：补 a11y 名称，沿用 tooltip 文案。
        attach_button.update_property(&[gtk4::accessible::Property::Label(
            "添加附件（PDF/Word/图片，单件 ≤20MB，或直接拖入）",
        )]);
        let folder_button = gtk4::Button::new();
        folder_button.set_icon_name("folder-symbolic");
        folder_button.add_css_class("flat");
        folder_button.set_tooltip_text(Some("浏览本案/本项目材料"));
        folder_button.update_property(&[gtk4::accessible::Property::Label(
            "浏览本案/本项目材料",
        )]);

        let agent_dropdown = gtk4::DropDown::from_strings(&[]);
        agent_dropdown.set_tooltip_text(Some("Agent 后端"));
        // GtkDropDown 的 accessible name 只认作者显式设置（NAME_FROM_AUTHOR），当前值不参与命名，
        // tooltip 只是名称兜底；显式补 Label，免得 tooltip 调整时读屏名称漂移（UX-245，review/UX-245 低-1）。
        agent_dropdown.update_property(&[gtk4::accessible::Property::Label("Agent 后端")]);
        let model_dropdown = gtk4::DropDown::from_strings(&["默认模型"]);
        model_dropdown.set_tooltip_text(Some("模型"));
        model_dropdown.update_property(&[gtk4::accessible::Property::Label("模型")]);
        let thinking_dropdown = gtk4::DropDown::from_strings(&["默认思考档位"]);
        thinking_dropdown.set_tooltip_text(Some("思考档位"));
        thinking_dropdown.update_property(&[gtk4::accessible::Property::Label("思考档位")]);
        let approval_button =
            gtk4::Button::with_label(approval_button_label(GlobalApprovalMode::Ask));
        approval_button.add_css_class("flat");
        approval_button.set_tooltip_text(Some(approval_button_tooltip(GlobalApprovalMode::Ask)));
        approval_button.update_property(&[gtk4::accessible::Property::Label("全局审批模式")]);

        let background_check = gtk4::CheckButton::with_label("后台");
        background_check.set_tooltip_text(Some("后台模式发送：任务在服务端持续运行"));

        // 本机假名化开关（对齐 Apple `LocalPseudonymizer`）：布尔按账号落盘，映射只留内存。
        let pseudonym_toggle = gtk4::ToggleButton::with_label("假名化");
        pseudonym_toggle.add_css_class("flat");
        pseudonym_toggle.set_tooltip_text(Some(
            "发送前本机假名化：公司/自然人/证件号/手机号替换为占位符，回复自动还原",
        ));
        pseudonym_toggle.update_property(&[gtk4::accessible::Property::Label("本机假名化")]);
        {
            let account = state.borrow().account_key.clone();
            pseudonym_toggle.set_active(load_pseudonym_enabled(&account));
            // 账号在运行中才确定（`set_account`）：开关落盘时现读账号，不写死在闭包里。
            let state_for_toggle = state.clone();
            pseudonym_toggle.connect_toggled(move |button| {
                let account = state_for_toggle.borrow().account_key.clone();
                save_pseudonym_enabled(&account, button.is_active());
            });
        }

        let context_button = gtk4::Button::with_label("");
        context_button.add_css_class("flat");
        context_button.set_visible(false);
        context_button.set_tooltip_text(Some("点击压缩上下文"));

        let preview_button = gtk4::Button::with_label("预览");
        preview_button.add_css_class("flat");
        preview_button.set_visible(false);
        preview_button.set_tooltip_text(Some("发送前预览本次要发出的内容"));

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
        controls.append(&agent_dropdown);
        controls.append(&model_dropdown);
        controls.append(&thinking_dropdown);
        controls.append(&approval_button);
        controls.append(&background_check);
        controls.append(&pseudonym_toggle);
        controls.append(&context_button);
        controls.append(&spacer);
        controls.append(&follow_up_button);
        controls.append(&steer_button);
        controls.append(&preview_button);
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
        let (candidate_tx, candidate_rx) = async_channel::unbounded::<MentionCandidatesMessage>();

        let composer = Self {
            inner: Rc::new(ComposerInner {
                root,
                composer_box,
                ctx,
                state,
                callbacks,
                input_view,
                input_scroll,
                placeholder_label,
                send_button,
                steer_button,
                follow_up_button,
                chips_scroll,
                chips_row,
                status_row,
                status_spinner,
                status_label,
                revoke_button,
                local_drafts_button,
                local_drafts_popover,
                local_drafts_list,
                agent_dropdown,
                agent_ids: RefCell::new(Vec::new()),
                model_dropdown,
                model_ids: RefCell::new(vec![String::new()]),
                thinking_dropdown,
                thinking_ids: RefCell::new(vec![String::new()]),
                approval_button,
                approval_mode_requested: Cell::new(false),
                approval_tooltip: RefCell::new(
                    approval_button_tooltip(GlobalApprovalMode::Ask).to_string(),
                ),
                context_button,
                preview_button,
                background_check,
                pseudonym_toggle,
                pseudonym_map: RefCell::new(PseudonymSessionMap::new()),
                attach_button,
                folder_button,
                mention_popover,
                mention_list,
                slash_popover,
                slash_list,
                attachment_tx,
                candidate_tx,
                mention_ticket: Cell::new(0),
                mention_debounce: Cell::new(None),
                status_spinner_timer: Cell::new(None),
                menu_announce_timer: Cell::new(None),
                menu_announce_last: Cell::new(None),
                mention_highlight: Cell::new(0),
                slash_highlight: Cell::new(0),
                slash_query: RefCell::new(String::new()),
                updating: Cell::new(false),
                controls_fingerprint: RefCell::new(String::new()),
                send_label: RefCell::new(String::new()),
                context_text: RefCell::new(String::new()),
                context_tooltip: RefCell::new("点击压缩上下文".to_string()),
                chips_fingerprint: RefCell::new(String::new()),
                local_drafts_fingerprint: RefCell::new(String::new()),
                mention_token: RefCell::new(None),
                status_text: RefCell::new(String::new()),
            }),
        };
        composer.wire_input();
        composer.wire_drop_target();
        composer.wire_controls(window);
        composer.spawn_async_receivers(attachment_rx, candidate_rx);
        composer
    }

    fn spawn_async_receivers(
        &self,
        attachment_rx: async_channel::Receiver<DraftAttachment>,
        candidate_rx: async_channel::Receiver<MentionCandidatesMessage>,
    ) {
        {
            let weak = Rc::downgrade(&self.inner);
            glib::spawn_future_local(async move {
                while let Ok(attachment) = attachment_rx.recv().await {
                    let Some(inner) = weak.upgrade() else {
                        break;
                    };
                    let composer = Composer { inner };
                    composer.accept_attachment(attachment);
                }
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            glib::spawn_future_local(async move {
                while let Ok((ticket, candidates, notice)) = candidate_rx.recv().await {
                    let Some(inner) = weak.upgrade() else {
                        break;
                    };
                    if inner.mention_ticket.get() != ticket || !inner.mention_popover.is_visible() {
                        continue;
                    }
                    let composer = Composer { inner };
                    composer.rebuild_mention_list(&candidates, notice.as_deref());
                }
            });
        }
    }

    fn accept_attachment(&self, attachment: DraftAttachment) {
        if attachment
            .data
            .as_ref()
            .map(|data| data.is_empty())
            .unwrap_or(true)
            && attachment.mime.is_empty()
        {
            (self.callbacks.on_notice)(attachment.filename);
            return;
        }
        let owner = self.ctx.store.draft_owner();
        let duplicate = self
            .ctx
            .store
            .draft()
            .attachments
            .iter()
            .any(|existing| existing.filename == attachment.filename);
        let added = !duplicate;
        if added {
            self.ctx.store.add_attachment(attachment, &owner);
        } else {
            (self.callbacks.on_notice)("已添加同名附件".to_string());
        }
        self.refresh_chips();
        (self.callbacks.on_changed)();
        // 附件只存在 store 草稿里（mark_dirty），不排去抖定时器则崩溃即丢（UX-237）。
        if added {
            (self.callbacks.on_text_edited)();
        }
    }

    // MARK: - Public text API

    pub fn text(&self) -> String {
        let buffer = self.input_view.buffer();
        let (start, end) = buffer.bounds();
        buffer.text(&start, &end, false).to_string()
    }

    pub fn set_text(&self, text: &str) {
        // 外部换稿（切换会话/新建草稿/恢复）也要撤掉挂起的 @ 去抖，并让在途响应票据作废（UX-110c）。
        self.cancel_mention_debounce();
        self.mention_ticket.set(self.mention_ticket.get().wrapping_add(1));
        // 换稿后旧 token 与旧浮层都失效：Loading 占位的响应已被票据作废，不主动 popdown 会残留（UX-110d）。
        self.mention_popover.popdown();
        // `/` 命令浮层同理：换稿后旧命令列表不应残留（UX-110d 中-2）。
        self.slash_popover.popdown();
        self.slash_query.replace(String::new());
        self.slash_highlight.set(0);
        self.mention_token.replace(None);
        self.updating.set(true);
        self.input_view.buffer().set_text(text);
        self.updating.set(false);
        self.adjust_input_height();
        let text = self.text();
        self.refresh_send_state(&text);
    }

    pub fn clear_text(&self) {
        self.set_text("");
        self.cancel_mention_debounce();
        self.mention_popover.popdown();
        self.slash_popover.popdown();
        self.mention_token.replace(None);
    }

    pub fn focus_input(&self) {
        self.input_view.grab_focus();
    }

    // MARK: - 本机假名化

    /// 假名化开关是否打开（底部「假名化」按钮）。
    pub fn pseudonymize_enabled(&self) -> bool {
        self.pseudonym_toggle.is_active()
    }

    /// 换账号/换会话后重读该账号的开关，并丢掉上一份占位符映射（原文不跨账号留存）。
    pub fn reset_pseudonym_state(&self) {
        self.pseudonym_map.replace(PseudonymSessionMap::new());
        let enabled = load_pseudonym_enabled(&self.state.borrow().account_key);
        if self.pseudonym_toggle.is_active() != enabled {
            self.pseudonym_toggle.set_active(enabled);
        }
    }

    /// 输入框原文 → 线上文本：开关打开时把公司/自然人/证件号/手机号换成占位符，
    /// 并把本次新增的映射记进会话映射（内存）。开关关闭或空文本原样返回。
    /// 原文不落盘、不写日志：映射只在内存，进程退出即丢。
    pub fn pseudonymize_outgoing(&self, text: &str) -> String {
        if !self.pseudonym_toggle.is_active() || text.trim().is_empty() {
            return text.to_string();
        }
        let map = self.pseudonym_map.borrow().clone();
        let result = LocalPseudonymizer.pseudonymize(text, &[], &map, &[]);
        self.pseudonym_map.replace(result.updated_map);
        result.outgoing_text
    }

    /// 回答里的占位符 → 本机原文。映射为空（本次会话没假名化过）时原样返回；
    /// 尾部可能是被流式切半的占位符（`[公司_`），先扣住不显示，下次刷新再补齐。
    pub fn restore_incoming(&self, text: &str) -> String {
        let map = self.pseudonym_map.borrow();
        if map.reverse().is_empty() {
            return text.to_string();
        }
        let (visible, _pending) = split_incomplete_placeholder(text);
        map.restore(visible)
    }

    // MARK: - Wiring

    fn wire_input(&self) {
        let buffer = self.input_view.buffer();
        {
            let weak = Rc::downgrade(&self.inner);
            buffer.connect_changed(move |_| {
                if let Some(inner) = weak.upgrade() {
                    Composer { inner }.on_text_changed();
                }
            });
        }

        let key_controller = gtk4::EventControllerKey::new();
        key_controller.set_propagation_phase(gtk4::PropagationPhase::Capture);
        {
            let weak = Rc::downgrade(&self.inner);
            key_controller.connect_key_pressed(move |_, key, _, state| {
                let Some(inner) = weak.upgrade() else {
                    return glib::Propagation::Proceed;
                };
                let composer = Composer { inner };
                if key == gdk::Key::Escape {
                    composer.escape();
                    return glib::Propagation::Stop;
                }
                // `@` 或 `/` 浮层可见时拦下上下键与 Tab/Enter 做候选导航（Ctrl+Enter 发送继续往下走）。
                if let Some(menu) = composer.active_completion_menu() {
                    if !state.contains(gdk::ModifierType::CONTROL_MASK)
                        && !state.contains(gdk::ModifierType::ALT_MASK)
                    {
                        let delta = match key {
                            gdk::Key::Up | gdk::Key::KP_Up => Some(-1isize),
                            gdk::Key::Down | gdk::Key::KP_Down => Some(1isize),
                            _ => None,
                        };
                        if let Some(delta) = delta {
                            if composer.move_menu_highlight(menu, delta) {
                                return glib::Propagation::Stop;
                            }
                        }
                        // 候选选中只在无 Shift 时生效：Shift+Enter 要继续能换行，Shift+Tab 保持反走。
                        let accept = (matches!(key, gdk::Key::Return | gdk::Key::KP_Enter)
                            && !state.contains(gdk::ModifierType::SHIFT_MASK))
                            || (key == gdk::Key::Tab
                                && !state.contains(gdk::ModifierType::SHIFT_MASK));
                        if accept && composer.pick_highlighted_menu_item(menu) {
                            return glib::Propagation::Stop;
                        }
                    }
                }
                if state.contains(gdk::ModifierType::CONTROL_MASK)
                    && (key == gdk::Key::Return || key == gdk::Key::KP_Enter)
                {
                    composer.submit();
                    return glib::Propagation::Stop;
                }
                if state.contains(gdk::ModifierType::CONTROL_MASK)
                    && !state.contains(gdk::ModifierType::ALT_MASK)
                    && (key == gdk::Key::v || key == gdk::Key::V)
                    && composer.try_paste_clipboard_image()
                {
                    return glib::Propagation::Stop;
                }
                glib::Propagation::Proceed
            });
        }
        self.input_view.add_controller(key_controller);
    }

    /// If the clipboard currently holds an image (and no text), read it as PNG
    /// and attach it directly to the draft.
    fn try_paste_clipboard_image(&self) -> bool {
        let Some(display) = gdk::Display::default() else {
            return false;
        };
        let clipboard = display.clipboard();
        let formats = clipboard.formats();
        if formats.contains_type(glib::Type::STRING)
            || !formats.contains_type(gdk::Texture::static_type())
        {
            return false;
        }
        let tx = self.attachment_tx.clone();
        clipboard.read_texture_async(None::<&gtk4::gio::Cancellable>, move |result| {
            let Ok(Some(texture)) = result else {
                return;
            };
            let png_bytes = texture.save_to_png_bytes();
            let data = png_bytes.to_vec();
            if data.is_empty() || data.len() > MAX_ATTACHMENT_BYTES {
                return;
            }
            let ts = SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .map(|d| d.as_secs())
                .unwrap_or(0);
            let filename = format!("clipboard-{ts}.png");
            let attachment = DraftAttachment {
                id: uuid_like(&filename),
                mime: "image/png".to_string(),
                size: data.len() as i64,
                filename,
                data: Some(data),
            };
            let _ = tx.try_send(attachment);
        });
        true
    }

    /// Drag-and-drop files onto the composer to add them as attachments.
    fn wire_drop_target(&self) {
        let target = gtk4::DropTarget::new(gdk::FileList::static_type(), gdk::DragAction::COPY);
        {
            let box_ref = self.composer_box.clone();
            target.connect_enter(move |_, _, _| {
                box_ref.add_css_class("drop-active");
                gdk::DragAction::COPY
            });
        }
        {
            let box_ref = self.composer_box.clone();
            target.connect_leave(move |_| {
                box_ref.remove_css_class("drop-active");
            });
        }
        {
            let box_ref = self.composer_box.clone();
            let tx = self.attachment_tx.clone();
            let runtime = self.ctx.runtime.handle().clone();
            target.connect_drop(move |_, value, _, _| {
                box_ref.remove_css_class("drop-active");
                let Ok(file_list) = value.get::<gdk::FileList>() else {
                    return false;
                };
                let paths: Vec<PathBuf> = file_list
                    .files()
                    .into_iter()
                    .filter_map(|f| f.path())
                    .collect();
                if paths.is_empty() {
                    return false;
                }
                enqueue_attachment_paths(paths, tx.clone(), &runtime);
                true
            });
        }
        self.composer_box.add_controller(target);
    }

    fn wire_controls(&self, window: &libadwaita::ApplicationWindow) {
        {
            let weak = Rc::downgrade(&self.inner);
            self.send_button.connect_clicked(move |_| {
                let Some(inner) = weak.upgrade() else { return };
                let composer = Composer { inner };
                if composer.ctx.store.is_streaming() {
                    (composer.callbacks.on_stop)();
                } else {
                    composer.submit();
                }
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            self.steer_button.connect_clicked(move |_| {
                let Some(inner) = weak.upgrade() else { return };
                let composer = Composer { inner };
                let text = composer.text().trim().to_string();
                if !text.is_empty() {
                    (composer.callbacks.on_steer)(text);
                }
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            self.follow_up_button.connect_clicked(move |_| {
                let Some(inner) = weak.upgrade() else { return };
                let composer = Composer { inner };
                let text = composer.text().trim().to_string();
                if !text.is_empty() {
                    (composer.callbacks.on_follow_up)(text);
                }
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            self.agent_dropdown.connect_selected_notify(move |dropdown| {
                let Some(inner) = weak.upgrade() else { return };
                let composer = Composer { inner };
                if composer.updating.get() {
                    return;
                }
                let idx = dropdown.selected() as usize;
                let Some(kind) = composer.agent_ids.borrow().get(idx).cloned() else {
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
            let weak = Rc::downgrade(&self.inner);
            self.model_dropdown.connect_selected_notify(move |dropdown| {
                let Some(inner) = weak.upgrade() else { return };
                let composer = Composer { inner };
                if composer.updating.get() {
                    return;
                }
                let idx = dropdown.selected() as usize;
                let value = composer
                    .model_ids
                    .borrow()
                    .get(idx)
                    .cloned()
                    .unwrap_or_default();
                composer.state.borrow_mut().draft.model =
                    if value.is_empty() { None } else { Some(value) };
                (composer.callbacks.on_changed)();
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            self.thinking_dropdown
                .connect_selected_notify(move |dropdown| {
                    let Some(inner) = weak.upgrade() else { return };
                    let composer = Composer { inner };
                    if composer.updating.get() {
                        return;
                    }
                    let idx = dropdown.selected() as usize;
                    let value = composer
                        .thinking_ids
                        .borrow()
                        .get(idx)
                        .cloned()
                        .unwrap_or_default();
                    composer.state.borrow_mut().draft.thinking =
                        if value.is_empty() { None } else { Some(value) };
                    (composer.callbacks.on_changed)();
                });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            self.approval_button.connect_clicked(move |_| {
                let Some(inner) = weak.upgrade() else { return };
                let composer = Composer { inner };
                let next = approval_toggle_target(
                    composer.ctx.store.global_approval_mode().resolved_mode(),
                );
                composer.approval_button.set_sensitive(false);
                let store = composer.ctx.store.clone();
                let (done_tx, done_rx) = async_channel::bounded::<()>(1);
                composer.ctx.runtime.spawn(async move {
                    store.set_global_approval_mode(next).await;
                    let _ = done_tx.send(()).await;
                });
                // 后端回执为准：回来后重刷按钮文案与置灰状态。
                let weak = Rc::downgrade(&composer.inner);
                glib::spawn_future_local(async move {
                    let _ = done_rx.recv().await;
                    if let Some(inner) = weak.upgrade() {
                        Composer { inner }.refresh_controls();
                    }
                });
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            self.background_check.connect_toggled(move |check| {
                let Some(inner) = weak.upgrade() else { return };
                if inner.updating.get() {
                    return;
                }
                inner.state.borrow_mut().draft.background = check.is_active();
                // 占位提示随后台模式切换（UX-248）。
                let composer = Composer { inner };
                let text = composer.text();
                let streaming = composer.ctx.store.is_streaming();
                composer.refresh_placeholder(&text, streaming);
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            self.context_button.connect_clicked(move |_| {
                if let Some(inner) = weak.upgrade() {
                    (inner.callbacks.on_compact)();
                }
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            self.revoke_button.connect_clicked(move |_| {
                let Some(inner) = weak.upgrade() else { return };
                let store = inner.ctx.store.clone();
                inner.ctx.runtime.spawn(async move {
                    store.revoke_queued_steers().await;
                });
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            let window = window.clone();
            self.attach_button.connect_clicked(move |_| {
                if let Some(inner) = weak.upgrade() {
                    Composer { inner }.pick_attachments(&window);
                }
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            let window = window.clone();
            self.folder_button.connect_clicked(move |_| {
                if let Some(inner) = weak.upgrade() {
                    Composer { inner }.open_folder_sheet(&window);
                }
            });
        }
        {
            let weak = Rc::downgrade(&self.inner);
            self.preview_button.connect_clicked(move |_| {
                if let Some(inner) = weak.upgrade() {
                    (inner.callbacks.on_preview)();
                }
            });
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
            // 浮层提示只有视觉变化、读屏不会主动播报：统一入口补一次 Medium 播报（UX-110c）。
            crate::a11y::announce_status(
                &self.input_view,
                notice,
                gtk4::AccessibleAnnouncementPriority::Medium,
            );
            // 无候选时提示就是全部内容；有候选时提示只做首行，仍渲染候选。
            if candidates.is_empty() {
                self.mention_highlight.set(0);
                return;
            }
        }
        if candidates.is_empty() {
            let empty = MentionMenuStatus::Empty {
                query: String::new(),
            };
            let label = gtk4::Label::new(empty.notice());
            label.add_css_class("dim-label");
            label.set_xalign(0.0);
            self.mention_list.append(&label);
            // 浮层提示只有视觉变化、读屏不会主动播报：统一入口补一次 Medium 播报（UX-110c）。
            if let Some(notice) = empty.notice() {
                crate::a11y::announce_status(
                    &self.input_view,
                    notice,
                    gtk4::AccessibleAnnouncementPriority::Medium,
                );
            }
            self.mention_highlight.set(0);
            return;
        }
        let highlight = self.mention_highlight.get().min(candidates.len() - 1);
        self.mention_highlight.set(highlight);
        for (index, candidate) in candidates.iter().enumerate() {
            let label = match candidate.sublabel.as_deref() {
                Some(sublabel) if !sublabel.is_empty() => {
                    format!("{} · {}", candidate.label, sublabel)
                }
                _ => candidate.label.clone(),
            };
            let button = gtk4::Button::with_label(&label);
            button.add_css_class("flat");
            button.set_halign(Align::Fill);
            if index == highlight {
                button.add_css_class("suggested-action");
                // 高亮只体现为配色变化，同步给读屏选中态（其余按钮不写 Selected）。
                button.update_state(&[gtk4::accessible::State::Selected(Some(true))]);
            }
            if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
                inner.set_xalign(0.0);
            }
            let weak = Rc::downgrade(&self.inner);
            let candidate = candidate.clone();
            button.connect_clicked(move |_| {
                if let Some(inner) = weak.upgrade() {
                    Composer { inner }.pick_mention(&candidate);
                }
            });
            self.mention_list.append(&button);
        }
    }

    /// 当前可见的补全弹层（`/` 与 `@` 互斥，`/` 优先——on_text_changed 在进 `/` 分支时会先收 `@`）。
    fn active_completion_menu(&self) -> Option<CompletionMenu> {
        if self.slash_popover.is_visible() {
            Some(CompletionMenu::Slash)
        } else if self.mention_popover.is_visible() {
            Some(CompletionMenu::Mention)
        } else {
            None
        }
    }

    fn menu_popover(&self, menu: CompletionMenu) -> &gtk4::Popover {
        match menu {
            CompletionMenu::Mention => &self.mention_popover,
            CompletionMenu::Slash => &self.slash_popover,
        }
    }

    fn menu_list(&self, menu: CompletionMenu) -> &gtk4::Box {
        match menu {
            CompletionMenu::Mention => &self.mention_list,
            CompletionMenu::Slash => &self.slash_list,
        }
    }

    fn menu_highlight(&self, menu: CompletionMenu) -> &Cell<usize> {
        match menu {
            CompletionMenu::Mention => &self.mention_highlight,
            CompletionMenu::Slash => &self.slash_highlight,
        }
    }

    /// 某个弹层里可点击的候选项按钮（跳过提示 label）。
    fn menu_buttons(&self, menu: CompletionMenu) -> Vec<gtk4::Button> {
        buttons_in(self.menu_list(menu))
    }

    /// 上下键移动当前弹层的高亮；无候选项时返回 false，把按键交回默认处理。
    fn move_menu_highlight(&self, menu: CompletionMenu, delta: isize) -> bool {
        let buttons = self.menu_buttons(menu);
        if buttons.is_empty() {
            return false;
        }
        let highlight = self.menu_highlight(menu);
        let previous = highlight.get();
        let next = Mention::next_highlight(previous, buttons.len(), delta);
        highlight.set(next);
        for (index, button) in buttons.iter().enumerate() {
            if index == next {
                button.add_css_class("suggested-action");
                // 高亮只体现为配色变化：切换时同步读屏选中态（UX-110c）。
                button.update_state(&[gtk4::accessible::State::Selected(Some(true))]);
            } else {
                button.remove_css_class("suggested-action");
                button.update_state(&[gtk4::accessible::State::Selected(None)]);
            }
        }
        // 按钮不取焦点，Selected 状态读屏不一定播报；补一条 Low 序数提示（UX-110d）。
        // 文案用口语化的「第 N 项，共 M 项」：中文读屏不会把「/」念成「斜杠」（UX-222）。
        // 仅高亮真的变化且多候选时播：按住方向键的连发与单候选不灌读屏（UX-110e）。
        if next != previous && buttons.len() > 1 {
            let spoken = crate::a11y::announce_status(
                &self.input_view,
                &format!("第 {} 项，共 {} 项", next + 1, buttons.len()),
                gtk4::AccessibleAnnouncementPriority::Low,
            );
            if spoken {
                self.menu_announce_last.set(Some((next, buttons.len())));
            }
            // 前缘被 250ms 节流拦下时读屏会停在旧序号：排尾缘补播，松手后念最终项。
            self.schedule_menu_announce(menu, next, buttons.len());
        }
        true
    }

    /// Enter/Tab 选中当前弹层里高亮的项；无候选项时返回 false。
    ///
    /// `/` 里的禁用项（如没有会话时的 `/compact`）不可选中：消费按键并 Medium 播报禁用原因，
    /// 不把 Return 漏给输入框换行（审计 P1-4）。
    fn pick_highlighted_menu_item(&self, menu: CompletionMenu) -> bool {
        let buttons = self.menu_buttons(menu);
        let Some(button) = buttons.get(self.menu_highlight(menu).get()) else {
            return false;
        };
        if !button.is_sensitive() {
            let hint = button
                .tooltip_text()
                .map(|text| text.to_string())
                .filter(|text| !text.is_empty())
                .unwrap_or_else(|| "该项当前不可用".to_string());
            crate::a11y::announce_status(
                &self.input_view,
                &hint,
                gtk4::AccessibleAnnouncementPriority::Medium,
            );
            return true;
        }
        button.emit_clicked();
        true
    }

    fn rebuild_slash_list(&self, items: &[SlashItem]) {
        while let Some(child) = self.slash_list.first_child() {
            self.slash_list.remove(&child);
        }
        if items.is_empty() {
            self.slash_highlight.set(0);
            let label = gtk4::Label::new(Some("没有匹配的命令或技能"));
            label.add_css_class("dim-label");
            label.set_xalign(0.0);
            self.slash_list.append(&label);
            return;
        }
        let highlight =
            slash_highlight_after_filter(self.slash_highlight.get(), false, items.len());
        self.slash_highlight.set(highlight);
        for (index, item) in items.iter().enumerate() {
            let label = if item.kind == "skill" {
                format!("/skill:{} · {}", item.id, item.label)
            } else {
                format!("/{} · {}", item.id, item.label)
            };
            let button = gtk4::Button::with_label(&label);
            button.add_css_class("flat");
            button.set_halign(Align::Fill);
            if index == highlight {
                button.add_css_class("suggested-action");
                // 高亮只体现为配色变化，同步给读屏选中态（其余按钮不写 Selected）。
                button.update_state(&[gtk4::accessible::State::Selected(Some(true))]);
            }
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
            let weak = Rc::downgrade(&self.inner);
            let item = item.clone();
            button.connect_clicked(move |_| {
                if let Some(inner) = weak.upgrade() {
                    Composer { inner }.pick_slash(&item);
                }
            });
            self.slash_list.append(&button);
        }
    }

    // MARK: - Text change / trigger detection

    fn on_text_changed(&self) {
        if self.updating.get() {
            return;
        }
        self.adjust_input_height();
        // 先通知外部「用户改过正文」（草稿去抖自动保存，UX-232）：必须在下面 `/` 与 `@`
        // 分支提前 return 之前调用，否则带触发符的输入会漏掉通知。
        (self.callbacks.on_text_edited)();
        let text = self.text();
        self.refresh_send_state(&text);

        if let Some(query) = SlashCommand::query(&text) {
            self.cancel_mention_debounce();
            self.mention_popover.popdown();
            self.mention_token.replace(None);
            // 查询变了就把 `/` 高亮回到第一项，免得旧下标落在新列表的别的命令上（审计 P1-4）。
            let query_changed = *self.slash_query.borrow() != query;
            if query_changed {
                self.slash_query.replace(query.clone());
            }
            let skills = self.ctx.store.skills();
            let items =
                SlashCommand::items(&skills, self.ctx.store.active_session_id().is_some(), true);
            let filtered = SlashCommand::filter(&items, &query);
            self.slash_highlight
                .set(slash_highlight_after_filter(self.slash_highlight.get(), query_changed, filtered.len()));
            self.rebuild_slash_list(&filtered);
            if !self.slash_popover.is_visible() {
                self.slash_popover.popup();
            }
            return;
        }
        if self.slash_popover.is_visible() {
            self.slash_popover.popdown();
        }
        if !self.slash_query.borrow().is_empty() {
            self.slash_query.replace(String::new());
            self.slash_highlight.set(0);
        }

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
                    self.mention_highlight.set(0);
                    self.schedule_mention_candidates(&token.query);
                    // 仅在浮层从隐藏→显示时播报「正在搜索…」，逐键连续输入不再重复播（UX-110d）。
                    let announce = !self.mention_popover.is_visible();
                    self.mention_list_fill_placeholder(announce);
                } else if changed {
                    // 同一 query 下光标挪位会重走这里：先撤掉挂起的去抖定时器，避免请求发两次。
                    self.cancel_mention_debounce();
                    self.request_mention_candidates(&token.query);
                }
                if !self.mention_popover.is_visible() {
                    self.mention_popover.popup();
                }
            }
            None => {
                if self.mention_token.borrow().is_some() {
                    self.cancel_mention_debounce();
                    self.mention_token.replace(None);
                    self.mention_popover.popdown();
                }
            }
        }
    }

    /// 取消还在等待的 `@` 去抖计时器（重复输入、离开 token、关闭浮层时）。
    /// 顺手撤掉挂起的序数尾缘补播并清掉「已播序号」记录：收合/换稿后不该再念过期序号（UX-241）。
    fn cancel_mention_debounce(&self) {
        if let Some(source) = self.mention_debounce.take() {
            source.remove();
        }
        self.cancel_menu_announce();
        self.menu_announce_last.set(None);
    }

    /// 取消待触发的补全弹层序数尾缘补播定时器。
    fn cancel_menu_announce(&self) {
        if let Some(source) = self.menu_announce_timer.take() {
            source.remove();
        }
    }

    /// 序数播报尾缘补播：长按方向键时 `a11y::announce_status` 的 Low 同宿主节流只放行
    /// 前缘（每 250ms 一条），松手后可能停在过期序号；这里在最后一次移动 250ms 后
    /// 若高亮未再变化则补播最终项（review/UX-241 中-1；`@` 与 `/` 共用）。
    ///
    /// 去重不靠隐式前提：前缘真的播出去过（`announce_status` 返回 true）就记在
    /// `menu_announce_last`，补播前发现同一 `(highlight, total)` 已念过直接跳过——
    /// 即便这 250ms 内有 Medium/High 刷新了 a11y 的去重槽也不会重复念（UX-241c）。
    fn schedule_menu_announce(&self, menu: CompletionMenu, highlight: usize, total: usize) {
        self.cancel_menu_announce();
        let weak = Rc::downgrade(&self.inner);
        let source = glib::timeout_add_local_once(
            crate::a11y::LOW_HOST_THROTTLE,
            move || {
                let Some(inner) = weak.upgrade() else {
                    return;
                };
                inner.menu_announce_timer.take();
                let composer = Composer { inner };
                if !composer.menu_popover(menu).is_visible() {
                    return;
                }
                let buttons = composer.menu_buttons(menu).len();
                if buttons <= 1
                    || buttons != total
                    || composer.menu_highlight(menu).get() != highlight
                    || composer.menu_announce_last.get() == Some((highlight, buttons))
                {
                    return;
                }
                let spoken = crate::a11y::announce_status(
                    &composer.input_view,
                    &format!("第 {} 项，共 {} 项", highlight + 1, buttons),
                    gtk4::AccessibleAnnouncementPriority::Low,
                );
                if spoken {
                    composer.menu_announce_last.set(Some((highlight, buttons)));
                }
            },
        );
        self.menu_announce_timer.set(Some(source));
    }

    /// 去抖后发起 `@` 查询：输入连续变化时只保留最后一次请求。
    fn schedule_mention_candidates(&self, query: &str) {
        self.cancel_mention_debounce();
        let weak = Rc::downgrade(&self.inner);
        let query = query.to_string();
        let source = glib::timeout_add_local_once(
            std::time::Duration::from_millis(fachuan_core::mention::QUERY_DEBOUNCE_MILLIS),
            move || {
                let Some(inner) = weak.upgrade() else {
                    return;
                };
                // 计时器已在触发，只需清空 Cell，不能再 remove。
                inner.mention_debounce.take();
                Composer { inner }.request_mention_candidates(&query);
            },
        );
        self.mention_debounce.set(Some(source));
    }

    /// 填 Loading 占位；`announce` 为真时才播报「正在搜索…」（仅浮层首次弹出时，UX-110d）。
    fn mention_list_fill_placeholder(&self, announce: bool) {
        while let Some(child) = self.mention_list.first_child() {
            self.mention_list.remove(&child);
        }
        let loading = MentionMenuStatus::Loading {
            query: String::new(),
        };
        let label = gtk4::Label::new(loading.notice());
        label.add_css_class("dim-label");
        label.set_xalign(0.0);
        self.mention_list.append(&label);
        // 浮层提示只有视觉变化、读屏不会主动播报：统一入口补一次 Medium 播报（UX-110c）。
        if announce {
            if let Some(notice) = loading.notice() {
                crate::a11y::announce_status(
                    &self.input_view,
                    notice,
                    gtk4::AccessibleAnnouncementPriority::Medium,
                );
            }
        }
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
        // 每次重算都读当前界面字号：快捷键改字号后用户一敲字（或刷新）就跟上。
        let metrics = input_height_metrics(self.ctx.settings.borrow().text_scale);
        let buffer = self.input_view.buffer();
        let lines = buffer.line_count().clamp(1, 7) as i32;
        let height = (lines * metrics.line + metrics.padding).clamp(metrics.min, metrics.max);
        self.input_scroll.set_min_content_height(height);
        self.input_scroll.set_max_content_height(metrics.max);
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
            // 只记第一个错误：后续请求成功时不再覆盖，空结果类文案交给 core 归类。
            let mut error_text: Option<String> = None;
            if let Some(path) = folder_entries_path(&scope) {
                let params: Vec<(&str, String)> = Vec::new();
                match client.get::<Value>(&path, &params).await {
                    Ok(value) => {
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
                    Err(err) => error_text = Some(err.to_string()),
                }
            }
            if !query.is_empty() {
                match client
                    .get::<Value>(
                        "search",
                        &[("q", query.clone()), ("limit", "8".to_string())],
                    )
                    .await
                {
                    Ok(value) => out.extend(global_search_candidates(&value)),
                    Err(err) => {
                        if error_text.is_none() {
                            error_text = Some(err.to_string());
                        }
                    }
                }
            }
            // 当前案件/合同的材料排最前（对齐 Apple ComposerView 的 Mention.prioritize 调用，
            // UX-246）：此前 core 的 prioritize 只有单测、生产路径从未调用，全局搜索出来的
            // 「其他案件/合同」可能压在当前归属材料前面。
            let out = Mention::prioritize(out, Some(&scope));
            // 离线 / 无权限 / 空结果的提示统一由 core 判定，避免两侧文案漂移。
            let status = Mention::menu_status(&out, false, error_text.as_deref(), &query);
            let notice = status.notice().map(str::to_string);
            let _ = tx.send((ticket, out, notice)).await;
        });
    }

    fn pick_mention(&self, candidate: &MentionCandidate) {
        let text = self.text();
        let token = self.mention_token.borrow().clone();
        let insert = mention_insert_token(candidate);
        let (next, cursor_utf16) = match token {
            Some(ref token) => Mention::insert(&text, token, &insert),
            None => {
                let next = format!("{text}{insert} ");
                (
                    next,
                    text.encode_utf16().count() + insert.encode_utf16().count() + 1,
                )
            }
        };
        // 先校验并入 store，成功后才改正文（UX-242，review/UX-240 低-2）：原来的顺序
        // 在 add_mention 校验失败 / store 拒绝早退时，输入框已换成 `@label ` 却没有对应的
        // 提及 chip（发送时引用块丢失、重启后正文与提及不一致）。
        let stored = self.add_mention(candidate);
        if !stored {
            self.cancel_mention_debounce();
            self.mention_popover.popdown();
            self.mention_token.replace(None);
            return;
        }
        self.set_text(&next);
        let buffer = self.input_view.buffer();
        let mut iter = buffer.start_iter();
        let mut consumed = 0usize;
        while consumed < cursor_utf16 && !iter.is_end() {
            iter.forward_char();
            consumed += iter.char().len_utf16();
        }
        buffer.place_cursor(&iter);
        self.cancel_mention_debounce();
        self.mention_popover.popdown();
        self.mention_token.replace(None);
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
                // 程序化 set_text 不触发 on_text_changed，这里补排自动保存，免得选完技能候选
                // 后的 `/skill:x ` 只留在输入框、崩溃时与 store 脱节（UX-238，review/UX-237 低-1）。
                (self.callbacks.on_text_edited)();
                self.input_view.grab_focus();
            }
            _ => {
                match item.id.as_str() {
                    "compact" => (self.callbacks.on_compact)(),
                    "manage-skills" => (self.callbacks.on_open_skills)(),
                    _ => {}
                }
                // clear_text 也是程序化 set_text：不补排就会让 store 里留着已清空的 `/com`
                // 旧稿，崩溃重启后错恢复进输入框（UX-239，review/UX-238 低-1）。
                (self.callbacks.on_text_edited)();
            }
        }
    }

    fn escape(&self) {
        self.cancel_mention_debounce();
        self.mention_popover.popdown();
        self.slash_popover.popdown();
        self.slash_query.replace(String::new());
        self.slash_highlight.set(0);
        self.mention_token.replace(None);
    }

    fn submit(&self) {
        // 加载历史期间整 composer 不可发（对齐 Apple canSend 的 isEnabled，UX-253b，review/UX-253 低-2）：
        // 按钮已置灰，但 Ctrl+Enter 仍走这里，不拦会被 core 拒并弹一次多余错误。
        if self.ctx.store.is_loading_history() {
            return;
        }
        let text = self.text();
        if text.trim().is_empty() {
            return;
        }
        if self.ctx.store.is_streaming() {
            (self.callbacks.on_steer)(text.trim().to_string());
            return;
        }
        (self.callbacks.on_send)();
    }

    // MARK: - Attachments / folder sheet

    fn pick_attachments(&self, window: &libadwaita::ApplicationWindow) {
        let filter = gtk4::FileFilter::new();
        filter.set_name(Some("支持的附件（PDF/Word/图片）"));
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
                let mut paths: Vec<PathBuf> = Vec::new();
                for index in 0..files.n_items() {
                    if let Some(file) = files.item(index).and_downcast::<gtk4::gio::File>() {
                        if let Some(path) = file.path() {
                            paths.push(path);
                        }
                    }
                }
                enqueue_attachment_paths(paths, tx.clone(), &runtime);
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
        let weak = Rc::downgrade(&self.inner);
        crate::folder_sheet::open_folder_sheet(
            window,
            self.ctx.clone(),
            scope,
            Rc::new(move |candidate| {
                if let Some(inner) = weak.upgrade() {
                    let _ = Composer { inner }.add_mention(&candidate);
                }
            }),
        );
    }

    /// 校验并入 store；返回是否真的加入（校验失败 / store 拒绝时返回 false 并提示）。
    fn add_mention(&self, candidate: &MentionCandidate) -> bool {
        let scope = self.state.borrow().selected_scope.clone();
        if let Some(issue) = Mention::validation_issue(candidate, Some(&scope)) {
            (self.callbacks.on_notice)(issue);
            return false;
        }
        let owner = self.ctx.store.draft_owner();
        if !self.ctx.store.pick_mention(candidate.clone(), &owner) {
            // core 现在对所有拒绝分支都写了 error_message（UX-243）；万一为空也别静默。
            let message = self
                .ctx
                .store
                .error_message()
                .unwrap_or_else(|| "未能加入引用，请重新选择。".to_string());
            (self.callbacks.on_notice)(message);
            return false;
        }
        (self.callbacks.on_changed)();
        // pick_mention 走程序化 set_text（不触发 on_text_changed），正文与提及都得靠这里排自动保存（UX-237）。
        (self.callbacks.on_text_edited)();
        true
    }

    // MARK: - State refresh

    pub fn update_state(&self) {
        self.refresh_chips();
        self.refresh_controls();
        let text = self.text();
        self.refresh_send_state(&text);
        self.refresh_context();
        // 先刷新本地草稿菜单：refresh_status 用它的可见性决定状态行是否展开（UX-226b）。
        self.refresh_local_drafts();
        self.refresh_status();
    }

    /// 刷新「本地草稿 (N)」菜单：列出当前账号下未选中的本地草稿，点击切换（UX-226b）。
    fn refresh_local_drafts(&self) {
        let drafts = self.ctx.store.local_drafts();
        // 指纹：条数 + 每条 (kind, 正文前 24 字, 有无附件)；相同就不拆建菜单项（UX-229）。
        let mut fingerprint = drafts.len().to_string();
        for draft in &drafts {
            fingerprint.push('|');
            fingerprint.push_str(draft.key.kind.map(|k| k.origin()).unwrap_or(""));
            fingerprint.push(':');
            fingerprint.push_str(&draft.text.chars().take(24).collect::<String>());
            fingerprint.push(':');
            fingerprint.push_str(if draft.attachments.is_empty() { "0" } else { "1" });
        }
        if *self.local_drafts_fingerprint.borrow() == fingerprint {
            return;
        }
        self.local_drafts_fingerprint.replace(fingerprint);
        if drafts.is_empty() {
            self.local_drafts_button.set_visible(false);
            return;
        }
        let label = format!("本地草稿 ({})", drafts.len());
        if self.local_drafts_button.label().as_deref() != Some(label.as_str()) {
            self.local_drafts_button.set_label(&label);
        }
        self.local_drafts_button.set_visible(true);
        while let Some(child) = self.local_drafts_list.first_child() {
            self.local_drafts_list.remove(&child);
        }
        for draft in drafts {
            // 菜单项文案：归属名 · 草稿正文前 24 字（对标 Apple draftLabel）。
            let scope_label = match draft.key.kind {
                Some(fachuan_core::ScopeKind::Chat) => "通用对话",
                Some(fachuan_core::ScopeKind::Case) => "案件",
                Some(fachuan_core::ScopeKind::Contract) => "合同",
                None => "草稿",
            };
            let text = if draft.text.trim().is_empty() {
                "材料或待发消息".to_string()
            } else {
                draft.text.trim().chars().take(24).collect::<String>()
            };
            let button = gtk4::Button::with_label(&format!("{scope_label} · {text}"));
            button.add_css_class("flat");
            button.set_halign(Align::Fill);
            // 闭包只持 weak，避免 popover → list → 按钮 → 闭包 → popover 的强引用环（UX-229）。
            let weak = Rc::downgrade(&self.inner);
            let key = draft.key.clone();
            button.connect_clicked(move |_| {
                if let Some(inner) = weak.upgrade() {
                    let composer = Composer { inner };
                    composer.local_drafts_popover.popdown();
                    (composer.callbacks.on_select_local_draft)(key.clone());
                }
            });
            self.local_drafts_list.append(&button);
        }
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
        // 加载历史期间整体不可发：对齐 Apple `isEnabled = !isLoadingHistory && scopeConfirmed`
        // 的 !isLoadingHistory 一项；scopeConfirmed 未接入（core 有只读 `is_scope_confirmed`，
        // 发送路径由 core `check_destination` 兜底拒发；UX-253，review/UX-253b 低-4）。
        let loading_history = self.ctx.store.is_loading_history();
        // 发送按钮：非流式且无正文时置灰（对齐 Apple canSend 的 .disabled(!canSend)），
        // 免得空输入框上亮着「发送」、点了却静默无反应（UX-247）；流式时按钮是「停止」，始终可点。
        self.send_button
            .set_sensitive(send_button_sensitive(loading_history, streaming, has_text));
        self.steer_button.set_visible(streaming && has_text);
        self.steer_button.set_sensitive(has_text);
        self.follow_up_button.set_visible(streaming);
        self.follow_up_button.set_sensitive(has_text);
        // 预览按钮：可见性对齐 Apple `if onPreview, !isStreaming, !trimmedText.isEmpty`，
        // 加载历史时保持可见但置灰（Apple 是 .disabled(!canSend) 而非隐藏，UX-249/UX-253b）。
        self.preview_button
            .set_visible(preview_button_visible(streaming, has_text));
        self.preview_button
            .set_sensitive(preview_button_available(loading_history, streaming, has_text));
        // 流式/插话在途/加载历史时禁用会改动本次发送配置的控件（附件/材料/后台/下拉框），对齐 Apple
        // `controlsDisabled = !isEnabled || isStreaming || isSteering`（UX-250/UX-250c；
        // Linux 只映射 isStreaming || isSteering || isLoadingHistory，submitting/creating/
        // blocksSend 未映射）。复用上面已读的 streaming，免得同一次刷新里读两遍出现一帧错位
        // （review/UX-250c 低-2）。
        let busy = loading_history || streaming || self.ctx.store.is_steering();
        self.attach_button.set_sensitive(!busy);
        self.folder_button.set_sensitive(!busy);
        self.background_check.set_sensitive(!busy);
        self.refresh_placeholder(text, streaming);
    }

    /// 空输入框占位提示：文案按 Apple `placeholder` 的优先级——流式（可插话/生成中）→
    /// 后台模式 → 归属（本案/本委托）→ 默认；仅正文为空时显示（UX-248）。
    /// 文案与优先级在纯函数 `placeholder_text` 里，便于表驱动单测（review/UX-248 低-2）。
    fn refresh_placeholder(&self, text: &str, streaming: bool) {
        let (background, kind) = {
            let state = self.state.borrow();
            (state.draft.background, state.selected_scope.kind)
        };
        let placeholder = placeholder_text(
            streaming,
            streaming && self.ctx.store.can_steer(),
            background,
            kind,
        );
        if self.placeholder_label.text().as_str() != placeholder {
            self.placeholder_label.set_text(placeholder);
        }
        self.placeholder_label.set_visible(text.is_empty());
    }

    fn refresh_context(&self) {
        let (used, total) = self.ctx.store.context();
        let compacting = self.ctx.store.is_compacting();
        let has_session = self.ctx.store.active_session_id().is_some();
        let text = context_label(used, total, compacting);
        if *self.context_text.borrow() != text {
            self.context_text.replace(text.clone());
            self.context_button.set_label(&text);
        }
        self.context_button
            .set_visible(!text.is_empty() && has_session);
        // 压缩中按钮已被禁用，tooltip 也要跟着换，免得悬停仍提示「点击压缩上下文」
        // （review/UX-254 低-4）。
        let tooltip = if compacting {
            "正在压缩上下文…"
        } else {
            "点击压缩上下文"
        };
        if self.context_tooltip.borrow().as_str() != tooltip {
            self.context_tooltip.replace(tooltip.to_string());
            self.context_button.set_tooltip_text(Some(tooltip));
        }
        // 流式/插话在途/压缩中时压缩无意义且 Apple 同样 .disabled(… || isCompacting || isStreaming)
        // （UX-250/250c/UX-254）。注：has_session 与 composer_busy()（1–2 次读锁）是多次独立读读锁，
        // 仅相邻读取收缩窗口，非原子（review/UX-250c 低-1）。
        self.context_button
            .set_sensitive(has_session && !compacting && !self.composer_busy());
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
        // 草稿菜单常驻在状态行里：无状态文案但有本地草稿时，状态行仍需展开（UX-226b）。
        // 注意用 `get_visible()`（自身可见标志）而非 `is_visible()`：后者要求祖先全可见，
        // status_row 自身隐藏时恒为 false，导致状态行永远展不开（UX-226c）。
        self.status_row
            .set_visible(!text.is_empty() || self.local_drafts_button.get_visible());
        self.revoke_button
            .set_visible(!self.ctx.store.queued_steers().is_empty());
        if streaming {
            // 已显示就什么都不做；已排队则保留（放回）定时器。
            // 流式期间每次状态刷新都会走到这里，重排会把 200ms 期限一再推后，spinner 永远不出现（UX-217）。
            // 同 status_row：判自身标志，不要求祖先可见。
            if self.status_spinner.get_visible() {
                return;
            }
            if let Some(pending) = self.status_spinner_timer.take() {
                self.status_spinner_timer.set(Some(pending));
                return;
            }
            // 200ms 后才显示 spinner：本地缓存与短回答等快路径不闪（UX-217）。
            let weak = Rc::downgrade(&self.inner);
            let source =
                glib::timeout_add_local_once(std::time::Duration::from_millis(200), move || {
                    let Some(inner) = weak.upgrade() else {
                        return;
                    };
                    // 计时器已在触发，只需清空 Cell，不能再 remove。
                    inner.status_spinner_timer.take();
                    if inner.ctx.store.is_streaming() {
                        inner.status_spinner.start();
                        inner.status_spinner.set_visible(true);
                    }
                });
            self.status_spinner_timer.set(Some(source));
        } else {
            self.cancel_status_spinner_timer();
            self.status_spinner.stop();
            self.status_spinner.set_visible(false);
        }
    }

    /// 取消还在等待的状态条 spinner 延迟定时器（流式结束时）。
    fn cancel_status_spinner_timer(&self) {
        if let Some(source) = self.status_spinner_timer.take() {
            source.remove();
        }
    }

    /// 三个选单的敏感度：流式、插话/追问提交中或加载历史时一律置灰（对齐 Apple
    /// `controlsDisabled` 的 `isStreaming || isSteering` 与 `isEnabled` 的
    /// `!isLoadingHistory`，UX-250/UX-250c/UX-253）；提前 return 与重建尾两条分支共用，
    /// 避免一处漏设导致永久置灰（review/UX-250 中-1）。
    /// 注：`context_button` 也经 `composer_busy()` 在加载期置灰，比 Apple `onCompact == nil
    /// || isCompacting || isStreaming` 更严（方向更保守，review/UX-253b 低-5）。
    fn apply_control_sensitivity(
        &self,
        has_backend: bool,
        backend_selected: bool,
        busy: bool,
    ) {
        self.agent_dropdown.set_sensitive(has_backend && !busy);
        self.model_dropdown.set_sensitive(backend_selected && !busy);
        self.thinking_dropdown.set_sensitive(backend_selected && !busy);
    }

    /// 发送配置类控件是否该置灰：流式、插话/追问在途或正在加载历史
    /// （对齐 Apple controlsDisabled 的 isStreaming || isSteering 与 isEnabled 的
    /// !isLoadingHistory，UX-250c/UX-253）。
    fn composer_busy(&self) -> bool {
        self.ctx.store.is_streaming()
            || self.ctx.store.is_steering()
            || self.ctx.store.is_loading_history()
    }

    /// 全局审批按钮：文案与 tooltip 跟 store 模式走，流式/插话/加载历史时置灰。
    /// 首次刷新时模式未知（store 默认值不可区分）——惰性拉一次，回来后自己再刷一遍。
    fn refresh_approval_button(&self) {
        if !self.approval_mode_requested.replace(true) {
            let store = self.ctx.store.clone();
            let weak = Rc::downgrade(&self.inner);
            let (done_tx, done_rx) = async_channel::bounded::<()>(1);
            self.ctx.runtime.spawn(async move {
                store.load_global_approval_mode().await;
                let _ = done_tx.send(()).await;
            });
            glib::spawn_future_local(async move {
                let _ = done_rx.recv().await;
                if let Some(inner) = weak.upgrade() {
                    Composer { inner }.refresh_controls();
                }
            });
        }
        let mode = self.ctx.store.global_approval_mode().resolved_mode();
        let label = approval_button_label(mode);
        if self.approval_button.label().as_deref() != Some(label) {
            self.approval_button.set_label(label);
        }
        let tooltip = approval_button_tooltip(mode);
        if self.approval_tooltip.borrow().as_str() != tooltip {
            self.approval_tooltip.replace(tooltip.to_string());
            self.approval_button.set_tooltip_text(Some(tooltip));
        }
        // 免审批态给一个可见的弱提醒：按钮加 warn 色调（需审批回归平态）。
        if mode == GlobalApprovalMode::AllowAll {
            self.approval_button.add_css_class("chip-warn");
        } else {
            self.approval_button.remove_css_class("chip-warn");
        }
        self.approval_button.set_sensitive(!self.composer_busy());
    }

    /// Rebuild agent/model/thinking `DropDown` models when backends or selection changed.
    pub fn refresh_controls(&self) {
        self.refresh_approval_button();
        let backends = self.ctx.store.backends();
        let default_backend = self.ctx.settings.borrow().default_backend.clone();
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

        let busy = self.composer_busy();
        if *self.controls_fingerprint.borrow() == fingerprint {
            self.apply_control_sensitivity(
                !backends.is_empty(),
                !selected.0.is_empty(),
                busy,
            );
            return;
        }
        self.controls_fingerprint.replace(fingerprint);
        self.updating.set(true);

        // Agent dropdown
        let mut agent_ids = Vec::with_capacity(backends.len());
        let mut agent_labels = Vec::with_capacity(backends.len());
        for backend in &backends {
            let label = if backend.label.is_empty() {
                backend.kind.clone()
            } else if backend.available {
                backend.label.clone()
            } else {
                format!("{}（不可用）", backend.label)
            };
            agent_ids.push(backend.kind.clone());
            agent_labels.push(label);
        }
        set_dropdown_items(&self.agent_dropdown, &agent_labels, &agent_ids, &selected.0);
        *self.agent_ids.borrow_mut() = agent_ids;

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

        // Model dropdown
        let mut model_ids = vec![String::new()];
        let mut model_labels = vec!["默认模型".to_string()];
        for model in &models {
            model_ids.push(model.clone());
            model_labels.push(model.clone());
        }
        if let Some(model) = selected.1.as_deref() {
            if !model.is_empty() && !model_ids.iter().any(|existing| existing == model) {
                model_ids.push(model.to_string());
                model_labels.push(model.to_string());
            }
        }
        set_dropdown_items(
            &self.model_dropdown,
            &model_labels,
            &model_ids,
            selected.1.as_deref().unwrap_or(""),
        );
        *self.model_ids.borrow_mut() = model_ids;

        // Thinking dropdown
        let mut thinking_ids = vec![String::new()];
        let mut thinking_labels = vec!["默认思考档位".to_string()];
        for level in &thinking_levels {
            thinking_ids.push(level.clone());
            thinking_labels.push(level.clone());
        }
        if let Some(thinking) = selected.2.as_deref() {
            if !thinking.is_empty() && !thinking_ids.iter().any(|existing| existing == thinking) {
                thinking_ids.push(thinking.to_string());
                thinking_labels.push(thinking.to_string());
            }
        }
        set_dropdown_items(
            &self.thinking_dropdown,
            &thinking_labels,
            &thinking_ids,
            selected.2.as_deref().unwrap_or(""),
        );
        *self.thinking_ids.borrow_mut() = thinking_ids;

        self.background_check.set_active(selected.3);
        self.updating.set(false);

        self.apply_control_sensitivity(
            !backends.is_empty(),
            !selected.0.is_empty(),
            busy,
        );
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
        self.chips_scroll.set_visible(!fingerprint.is_empty());

        if let Some(quote) = quote {
            let label = format!("选段：{}", quote.name);
            let store = self.ctx.store.clone();
            let on_changed = self.callbacks.on_changed.clone();
            let on_edited = self.callbacks.on_text_edited.clone();
            self.chips_row.append(&removable_chip(
                &label,
                "chip-meta",
                "移除选段引用",
                Rc::new(move || {
                    let owner = store.draft_owner();
                    store.set_pending_quote(None, &owner);
                    on_changed();
                    on_edited();
                }),
            ));
        }
        for (index, mention) in mentions.iter().enumerate() {
            let label = format!("@{}", mention.label);
            let store = self.ctx.store.clone();
            let on_changed = self.callbacks.on_changed.clone();
            let on_edited = self.callbacks.on_text_edited.clone();
            self.chips_row.append(&removable_chip(
                &label,
                "chip-cite",
                mention.sublabel.as_deref().unwrap_or("移除引用"),
                Rc::new(move || {
                    let owner = store.draft_owner();
                    store.remove_mention(index, &owner);
                    on_changed();
                    on_edited();
                }),
            ));
        }
        for attachment in attachments.iter() {
            let label = format!("📎 {}", attachment.filename);
            let store = self.ctx.store.clone();
            let on_changed = self.callbacks.on_changed.clone();
            let on_edited = self.callbacks.on_text_edited.clone();
            let id = attachment.id.clone();
            self.chips_row.append(&removable_chip(
                &label,
                "chip-meta",
                "移除附件",
                Rc::new(move || {
                    let owner = store.draft_owner();
                    store.remove_attachment(&id, &owner);
                    on_changed();
                    on_edited();
                }),
            ));
        }
    }
}

/// `/` 过滤结果变化后的高亮下标：换了查询回到第一项，否则夹在新列表范围内（空列表归 0）。
/// 抽成纯函数便于单测（审计 P1-4）。
fn slash_highlight_after_filter(previous: usize, query_changed: bool, len: usize) -> usize {
    if len == 0 || query_changed {
        0
    } else {
        previous.min(len - 1)
    }
}

/// 弹层列表里的按钮（跳过提示 label），保持文档顺序。
fn buttons_in(list: &gtk4::Box) -> Vec<gtk4::Button> {
    let mut buttons = Vec::new();
    let mut child = list.first_child();
    while let Some(node) = child {
        if let Some(button) = node.downcast_ref::<gtk4::Button>() {
            buttons.push(button.clone());
        }
        child = node.next_sibling();
    }
    buttons
}

fn set_dropdown_items(dropdown: &gtk4::DropDown, labels: &[String], ids: &[String], active_id: &str) {
    let refs: Vec<&str> = labels.iter().map(String::as_str).collect();
    let model = gtk4::StringList::new(&refs);
    dropdown.set_model(Some(&model));
    if !ids.is_empty() {
        let idx = ids.iter().position(|id| id == active_id).unwrap_or(0) as u32;
        dropdown.set_selected(idx);
    }
}

fn enqueue_attachment_paths(
    paths: Vec<PathBuf>,
    tx: async_channel::Sender<DraftAttachment>,
    runtime: &tokio::runtime::Handle,
) {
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
            if filename.is_empty() || !ALLOWED_EXTENSIONS.contains(&extension.as_str()) {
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

fn folder_entry_candidates(scope: &SessionScope, value: &Value) -> Vec<MentionCandidate> {
    let owner_kind = if scope.kind == fachuan_core::ScopeKind::Case {
        "case"
    } else {
        "contract"
    };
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

fn global_search_candidates(value: &Value) -> Vec<MentionCandidate> {
    let mut out = Vec::new();
    for (key, kind) in [("cases", "case"), ("contracts", "contract")] {
        if let Some(items) = value.get(key).and_then(|v| v.as_array()) {
            for item in items {
                let Some(id) = item.get("id").and_then(|v| v.as_i64()) else {
                    continue;
                };
                let title = item
                    .get("title")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string();
                let subtitle = item
                    .get("subtitle")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .to_string();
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

/// 上下文控件文案（对齐 Apple `isCompacting` 分支，UX-254）：
/// - 压缩中 → 「正在压缩上下文…」（无视用量）；
/// - 否则 `total > 0` → `上下文 u / t · p%`；`total <= 0` → `上下文 u / t`；
///   无 total → `上下文 u`；其余 → 空串。
fn context_label(used: Option<i64>, total: Option<i64>, compacting: bool) -> String {
    if compacting {
        return "正在压缩上下文…".to_string();
    }
    match (used, total) {
        (Some(used), Some(total)) if total > 0 => {
            let percent = (used as f64 / total as f64 * 100.0).round() as i64;
            format!("上下文 {used} / {total} · {percent}%")
        }
        (Some(used), Some(total)) => format!("上下文 {used} / {total}"),
        (Some(used), None) => format!("上下文 {used}"),
        _ => String::new(),
    }
}

/// 发送按钮是否可点（对齐 Apple `canSend = isEnabled && !isStreaming && !trimmedText.isEmpty
/// && !isSteering` 的 isEnabled/isStreaming/文本三项，UX-253）。流式时按钮是「停止」。
fn send_button_sensitive(loading_history: bool, streaming: bool, has_text: bool) -> bool {
    !loading_history && (streaming || has_text)
}

/// 全局审批开关文案：需审批 / 免审批（同核心 `GlobalApprovalMode::short_label`）。
fn approval_button_label(mode: GlobalApprovalMode) -> &'static str {
    mode.short_label()
}

/// 全局审批开关 tooltip：说清当前态与点一下会发生什么（对齐 Apple `.help`）。
fn approval_button_tooltip(mode: GlobalApprovalMode) -> &'static str {
    match mode {
        GlobalApprovalMode::Ask => {
            "当前默认需审批（高危操作会弹窗确认）；点击一键放开全部权限（免审批）"
        }
        GlobalApprovalMode::AllowAll => {
            "已放开全部常规审批（紧急操作仍保留二次确认）；点击恢复默认需审批"
        }
    }
}

/// 点一下要切到的模式：需审批 ↔ 免审批（两态互斥，无第三态）。
fn approval_toggle_target(current: GlobalApprovalMode) -> GlobalApprovalMode {
    match current {
        GlobalApprovalMode::Ask => GlobalApprovalMode::AllowAll,
        GlobalApprovalMode::AllowAll => GlobalApprovalMode::Ask,
    }
}

/// 预览按钮是否可见（对齐 Apple `if onPreview, !isStreaming, !trimmedText.isEmpty`，UX-249/UX-253b）。
fn preview_button_visible(streaming: bool, has_text: bool) -> bool {
    !streaming && has_text
}

/// 预览按钮是否可点（在可见基础上再叠 isEnabled = !isLoadingHistory，UX-253/UX-253b）。
fn preview_button_available(loading_history: bool, streaming: bool, has_text: bool) -> bool {
    !loading_history && preview_button_visible(streaming, has_text)
}

/// 输入框高度参数（像素）：空态最小高度 / 单行行高 / 上下内边距合计 / 自动长高上限。
/// 默认 100% 时逐项等于旧常量（36 / 22 / 14 / 140）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct InputHeightMetrics {
    min: i32,
    line: i32,
    padding: i32,
    max: i32,
}

/// 输入框高度推演（纯函数）：按界面字号倍率（内容域完整倍率）放大输入区高度，
/// 保证放大字号后文字不被基线 36px 的行高裁掉。倍率统一走 `settings::text_scale::clamped`。
fn input_height_metrics(text_scale: f64) -> InputHeightMetrics {
    let factor = crate::settings::text_scale::clamped(text_scale);
    InputHeightMetrics {
        min: scaled_px(INPUT_MIN_HEIGHT, factor),
        line: scaled_px(INPUT_LINE_HEIGHT, factor),
        padding: scaled_px(INPUT_PADDING, factor),
        max: scaled_px(INPUT_MAX_HEIGHT, factor),
    }
}

/// 基线像素 × 倍率，四舍五入到整像素。
fn scaled_px(base: i32, factor: f64) -> i32 {
    (f64::from(base) * factor).round() as i32
}

/// 空输入框占位文案（对齐 Apple `ComposerView.placeholder` 的优先级）：
/// 流式（可插话 / 生成中）→ 后台模式 → 归属（本案 / 本委托）→ 默认（UX-248）。
fn placeholder_text(
    streaming: bool,
    can_steer: bool,
    background: bool,
    kind: fachuan_core::ScopeKind,
) -> &'static str {
    if streaming {
        return if can_steer {
            "插话：本轮下一段生效…"
        } else {
            "生成中…"
        };
    }
    if background {
        return "后台运行：提交后可离开页面，跑完会在会话里通知你…";
    }
    match kind {
        fachuan_core::ScopeKind::Case => "在本案中提问…",
        fachuan_core::ScopeKind::Contract => "在本委托中提问…",
        fachuan_core::ScopeKind::Chat => "发消息给法穿 Bot…",
    }
}

// MARK: - 假名化：尾部占位符扣留与开关落盘

/// 切出尾部「未闭合占位符」片段（`[公司_甲`）：无 `]`、长度 ≤ [`StreamingDePseudonymizer::MAX_TOKEN_LENGTH`]
/// 且形似占位符开头（含 `_` 或是某个类别标签的前缀）。
/// 返回 `(可见部分, 被扣住的尾巴)`；不像占位符时原样返回全文。
fn split_incomplete_placeholder(text: &str) -> (&str, &str) {
    let Some(open) = text.rfind('[') else {
        return (text, "");
    };
    let tail = &text[open..];
    if tail.contains(']') || tail.len() > StreamingDePseudonymizer::MAX_TOKEN_LENGTH {
        return (text, "");
    }
    let body = &tail[1..];
    if body.is_empty() {
        return (text, "");
    }
    let looks_like_placeholder = body.contains('_')
        || PseudonymCategory::ALL
            .iter()
            .any(|category| category.label().starts_with(body));
    if looks_like_placeholder {
        (&text[..open], tail)
    } else {
        (text, "")
    }
}

/// 假名化开关落盘文件：`$XDG_STATE_HOME/top.xlaw.fachuan/pseudonym.json`（0600）。
/// 只存「哪个账号开着开关」这一个布尔，占位符映射本身只留内存。
fn pseudonym_pref_path() -> Option<PathBuf> {
    crate::logging::state_dir().map(|dir| dir.join("pseudonym.json"))
}

/// 纯解析：某账号是否开着假名化；文件缺失/损坏/字段异常一律当关闭。
fn parse_pseudonym_enabled(text: &str, account: &str) -> bool {
    serde_json::from_str::<Value>(text)
        .ok()
        .and_then(|value| {
            value
                .get("enabled")
                .and_then(|accounts| accounts.get(account))
                .and_then(Value::as_bool)
        })
        .unwrap_or(false)
}

/// 纯合并：把某账号的开关写回 `pseudonym.json` 文本，其它账号保持不变。
fn with_pseudonym_enabled(text: &str, account: &str, enabled: bool) -> String {
    let mut root = serde_json::from_str::<Value>(text)
        .ok()
        .filter(Value::is_object)
        .unwrap_or_else(|| Value::Object(serde_json::Map::new()));
    if let Some(object) = root.as_object_mut() {
        let accounts = object
            .entry("enabled".to_string())
            .or_insert_with(|| Value::Object(serde_json::Map::new()));
        if !accounts.is_object() {
            *accounts = Value::Object(serde_json::Map::new());
        }
        if let Some(accounts) = accounts.as_object_mut() {
            accounts.insert(account.to_string(), Value::Bool(enabled));
        }
    }
    serde_json::to_string_pretty(&root).unwrap_or_default()
}

fn load_pseudonym_enabled(account: &str) -> bool {
    let Some(path) = pseudonym_pref_path() else {
        return false;
    };
    let Ok(text) = std::fs::read_to_string(path) else {
        return false;
    };
    parse_pseudonym_enabled(&text, account)
}

fn save_pseudonym_enabled(account: &str, enabled: bool) {
    let Some(path) = pseudonym_pref_path() else {
        return;
    };
    let existing = std::fs::read_to_string(&path).unwrap_or_default();
    let text = with_pseudonym_enabled(&existing, account, enabled);
    if let Some(parent) = path.parent() {
        let _ = std::fs::create_dir_all(parent);
    }
    let _ = write_private_file(&path, text.as_bytes());
}

/// 以 `0600` 写文件：新建即私密（`OpenOptionsExt::mode`），写完再显式收紧一次权限。
#[cfg(unix)]
fn write_private_file(path: &std::path::Path, data: &[u8]) -> std::io::Result<()> {
    use std::io::Write;
    use std::os::unix::fs::OpenOptionsExt;
    use std::os::unix::fs::PermissionsExt;
    let mut file = std::fs::OpenOptions::new()
        .write(true)
        .create(true)
        .truncate(true)
        .mode(0o600)
        .open(path)?;
    let _ = file.set_permissions(std::fs::Permissions::from_mode(0o600));
    file.write_all(data)?;
    file.sync_all()
}

#[cfg(not(unix))]
fn write_private_file(path: &std::path::Path, data: &[u8]) -> std::io::Result<()> {
    std::fs::write(path, data)
}

#[cfg(test)]
mod tests {
    use super::{
        input_height_metrics, parse_pseudonym_enabled, placeholder_text, split_incomplete_placeholder,
        with_pseudonym_enabled, InputHeightMetrics,
    };
    use fachuan_core::ScopeKind;

    /// 全局审批开关：两态各对应固定文案与 tooltip，且切换目标是彼此（对齐 Apple pill）。
    #[test]
    fn approval_button_label_and_tooltip_follow_mode() {
        use super::{approval_button_label, approval_button_tooltip};
        use fachuan_core::mcp::GlobalApprovalMode;
        assert_eq!(approval_button_label(GlobalApprovalMode::Ask), "需审批");
        assert_eq!(approval_button_label(GlobalApprovalMode::AllowAll), "免审批");
        // tooltip 两态必须不同：否则用户看不出点一下会发生什么。
        assert!(approval_button_tooltip(GlobalApprovalMode::Ask).contains("免审批"));
        assert!(approval_button_tooltip(GlobalApprovalMode::AllowAll).contains("恢复默认需审批"));
        assert_ne!(
            approval_button_tooltip(GlobalApprovalMode::Ask),
            approval_button_tooltip(GlobalApprovalMode::AllowAll)
        );
    }

    /// 点一下在两态间互切（来回两次回到原态），不会落在第三态。
    #[test]
    fn approval_toggle_target_flips_between_two_modes() {
        use super::approval_toggle_target;
        use fachuan_core::mcp::GlobalApprovalMode;
        assert_eq!(
            approval_toggle_target(GlobalApprovalMode::Ask),
            GlobalApprovalMode::AllowAll
        );
        assert_eq!(
            approval_toggle_target(GlobalApprovalMode::AllowAll),
            GlobalApprovalMode::Ask
        );
        // 未知枚举字面量先兜底到 ask（核心 from_raw 同口径），再切才会到 allow_all。
        let fallback = GlobalApprovalMode::from_raw("future_mode");
        assert_eq!(fallback, GlobalApprovalMode::Ask);
        assert_eq!(approval_toggle_target(fallback), GlobalApprovalMode::AllowAll);
    }

    /// 输入框高度随界面字号放大：100% 严格等于旧常量，160% 各项 ×1.6（四舍五入）。
    #[test]
    fn input_height_metrics_follow_text_scale() {
        let base = input_height_metrics(1.0);
        assert_eq!(
            base,
            InputHeightMetrics {
                min: 36,
                line: 22,
                padding: 14,
                max: 140,
            }
        );

        // 160%：36 × 1.6 = 57.6 → 58，140 × 1.6 = 224，22 × 1.6 → 35，14 × 1.6 → 22。
        let large = input_height_metrics(1.6);
        assert_eq!(large.min, 58);
        assert_eq!(large.line, 35);
        assert_eq!(large.padding, 22);
        assert_eq!(large.max, 224);

        // 90%：36 × 0.9 = 32.4 → 32。
        assert_eq!(input_height_metrics(0.9).min, 32);
        // 越界 / 非有限值先走 settings::text_scale::clamped（9.0 → 1.65，NaN → 100%）。
        assert_eq!(input_height_metrics(9.0), input_height_metrics(1.65));
        assert_eq!(input_height_metrics(f64::NAN), base);

        // 任一档位下：上限必须大于下限，且单行高度 + 内边距不被上限吃掉。
        for scale in [0.9, 1.0, 1.3, 1.6, 1.65] {
            let metrics = input_height_metrics(scale);
            assert!(
                metrics.max > metrics.min,
                "倍率 {scale} 下 max {} 未大于 min {}",
                metrics.max,
                metrics.min
            );
            assert!(
                metrics.line + metrics.padding < metrics.max,
                "倍率 {scale} 下单行高度 {}+{} 超过上限 {}",
                metrics.line,
                metrics.padding,
                metrics.max
            );
        }
    }

    #[test]
    fn placeholder_text_follows_apple_priority() {
        // 流式最高优先：can_steer 才有「插话」，否则「生成中」。
        assert_eq!(
            placeholder_text(true, true, true, ScopeKind::Case),
            "插话：本轮下一段生效…"
        );
        assert_eq!(
            placeholder_text(true, false, true, ScopeKind::Contract),
            "生成中…"
        );
        // 后台模式压过归属。
        assert_eq!(
            placeholder_text(false, false, true, ScopeKind::Case),
            "后台运行：提交后可离开页面，跑完会在会话里通知你…"
        );
        assert_eq!(
            placeholder_text(false, true, true, ScopeKind::Chat),
            "后台运行：提交后可离开页面，跑完会在会话里通知你…"
        );
        // 归属三分支。
        assert_eq!(
            placeholder_text(false, false, false, ScopeKind::Case),
            "在本案中提问…"
        );
        assert_eq!(
            placeholder_text(false, false, false, ScopeKind::Contract),
            "在本委托中提问…"
        );
        assert_eq!(
            placeholder_text(false, false, false, ScopeKind::Chat),
            "发消息给法穿 Bot…"
        );
    }

    /// 加载历史期间发送/预览都不可用；其余按 canSend/onPreview 原条件（UX-253）。
    #[test]
    fn send_and_preview_disabled_while_loading_history() {
        use super::{preview_button_available, preview_button_visible, send_button_sensitive};
        // 加载历史中：一律不可发、不可预览（即使有正文）——但预览按钮仍「可见仅置灰」
        // （UX-253b 低-2：visible 与 loading_history 正交）。
        assert!(!send_button_sensitive(true, false, true));
        assert!(!preview_button_available(true, false, true));
        assert!(preview_button_visible(false, true));
        assert!(!preview_button_visible(true, true));
        // 正常：非流式 + 有正文 → 可发可预览；无正文 → 不可发不可预览。
        assert!(send_button_sensitive(false, false, true));
        assert!(preview_button_available(false, false, true));
        assert!(!send_button_sensitive(false, false, false));
        assert!(!preview_button_available(false, false, false));
        // 流式：发送按钮是「停止」仍可点；预览不可用。
        assert!(send_button_sensitive(false, true, false));
        assert!(!preview_button_available(false, true, true));
    }

    /// `/` 弹层高亮：换查询回第一项、结果变短时夹到末项、空列表归 0（审计 P1-4）。
    #[test]
    fn slash_highlight_resets_on_query_change_and_clamps() {
        use super::slash_highlight_after_filter;
        assert_eq!(slash_highlight_after_filter(2, true, 5), 0);
        assert_eq!(slash_highlight_after_filter(3, false, 5), 3);
        assert_eq!(slash_highlight_after_filter(4, false, 2), 1);
        assert_eq!(slash_highlight_after_filter(3, false, 0), 0);
        assert_eq!(slash_highlight_after_filter(0, true, 0), 0);
    }

    /// 尾部的未闭合占位符（`[公司_`）扣住不显；闭合了的、不像占位符的 `[` 原样保留。
    #[test]
    fn split_incomplete_placeholder_holds_only_placeholder_like_tail() {
        assert_eq!(
            split_incomplete_placeholder("甲方为[公司_"),
            ("甲方为", "[公司_")
        );
        assert_eq!(
            split_incomplete_placeholder("甲方为[公司_甲]"),
            ("甲方为[公司_甲]", "")
        );
        // 括号后跟普通文本（引用标记 `[注`）不是占位符，不能扣。
        assert_eq!(split_incomplete_placeholder("依据[注"), ("依据[注", ""));
        // 单个 `[`、无括号、超长尾巴都不扣。
        assert_eq!(split_incomplete_placeholder("依据["), ("依据[", ""));
        assert_eq!(split_incomplete_placeholder("无括号"), ("无括号", ""));
        assert_eq!(
            split_incomplete_placeholder("[公司_甲_乙_丙_丁_戊_己_庚_辛_壬_癸_子_丑"),
            ("[公司_甲_乙_丙_丁_戊_己_庚_辛_壬_癸_子_丑", "")
        );
        // 多段文字：只看最后一个 `[`。
        assert_eq!(
            split_incomplete_placeholder("依据[1]，被告[自然人_"),
            ("依据[1]，被告", "[自然人_")
        );
    }

    /// 开关按账号存：其它账号互不影响，重写后再读回一致。
    #[test]
    fn pseudonym_preference_round_trips_per_account() {
        let text = with_pseudonym_enabled("", "alice", true);
        assert!(parse_pseudonym_enabled(&text, "alice"));
        assert!(!parse_pseudonym_enabled(&text, "bob"));
        let text = with_pseudonym_enabled(&text, "bob", true);
        assert!(parse_pseudonym_enabled(&text, "alice"));
        let text = with_pseudonym_enabled(&text, "alice", false);
        assert!(!parse_pseudonym_enabled(&text, "alice"));
        assert!(parse_pseudonym_enabled(&text, "bob"));
        // 旧文件损坏 / 字段类型不对时不能崩，一律当关闭。
        assert!(!parse_pseudonym_enabled("not json", "alice"));
        assert!(!parse_pseudonym_enabled("{\"enabled\":true}", "alice"));
        let repaired = with_pseudonym_enabled("{\"enabled\":true}", "alice", true);
        assert!(parse_pseudonym_enabled(&repaired, "alice"));
    }

    /// 压缩中上下文控件显示「正在压缩上下文…」，其余按用量；空用量 + 非压缩为空串（UX-254）。
    #[test]
    fn context_label_shows_compacting_then_usage() {
        use super::context_label;
        assert_eq!(
            context_label(Some(100), Some(200), true),
            "正在压缩上下文…"
        );
        assert_eq!(context_label(None, None, true), "正在压缩上下文…");
        assert_eq!(
            context_label(Some(100), Some(200), false),
            "上下文 100 / 200 · 50%"
        );
        assert_eq!(context_label(Some(100), None, false), "上下文 100");
        assert_eq!(context_label(None, None, false), "");
        // total <= 0 是除法保护分支（不出现百分比）；只有 total 无 used 时也没有文案。
        assert_eq!(context_label(Some(100), Some(0), false), "上下文 100 / 0");
        assert_eq!(context_label(None, Some(200), false), "");
    }
}
