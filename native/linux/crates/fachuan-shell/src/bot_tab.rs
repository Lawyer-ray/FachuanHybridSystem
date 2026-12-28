//! Native Bot tab: `AdwOverlaySplitView` hosting the session sidebar, incremental
//! message list and modern composer. Uses `Weak<BotTabInner>` in child callbacks
//! (no reference cycles) and `glib::spawn_future_local` (no polling).

use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::ops::Deref;
use std::rc::{Rc, Weak};
use std::sync::Arc;

use fachuan_core::case_deadline::{
    CaseDeadline, CaseDeadlineBuilder, CaseDeadlineTone, ReminderWire,
};
use fachuan_core::multi_lane::{
    MultiLaneCatalog, MultiLaneChoice, MultiLaneEditResult, MultiLaneSelection,
};
use fachuan_core::{
    AgentSession, AgentSpec, BackendOption, CopilotMessage, PendingApproval, PendingQuestion,
    QuestionAnswerItem, ScopeKind, ScopeOption, SessionScope,
};
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use libadwaita::prelude::*;

use crate::actions::SIDEBAR_KEY_SHORTCUTS;
use crate::app::{AppContext, ToastAction};
use crate::composer::{Composer, ComposerCallbacks};
use crate::dialogs;
use crate::export_dialog::{self, ExportKind};
use crate::message_view::{MessageCallbacks, MessageList};
use crate::parity::{self, QuickFilter};
use crate::session_local::{self, SessionLocalState};
use crate::session_sidebar::{SessionSidebar, SidebarCallbacks};
use crate::skill_drawer;
use crate::task_center;

/// 输入停顿时长：到点后自动把输入框正文同步进 store 并异步落盘（UX-232）。
/// rnote 侧用 ~5s；聊天输入用 1.5s 更稳，同时因为计时器随输入重置，不会每键写盘。
const DRAFT_AUTOSAVE_DEBOUNCE_MS: u64 = 1500;

/// 按需多答的一栏：`(后端 kind, 模型, 思考档位)`。与 `MultiLaneChoice` 一一对应，
/// 但不把 core 类型存进 UI 状态（状态只存三值，还原时再转）。
pub type LaneChoice = (String, Option<String>, Option<String>);

/// Shared UI state for the Bot tab (owned by `BotTab`, mutated by children via callbacks).
#[derive(Clone)]
pub struct BotState {
    pub selected_scope: SessionScope,
    pub draft_mode: bool,
    pub draft: DraftState,
    /// 按需多答的栏位选择：空 = 会话默认单答（走既有单栏逻辑），1–3 栏 = 显式选择。
    pub lanes: Vec<LaneChoice>,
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

#[derive(Clone, Default)]
pub struct DraftState {
    pub backend: String,
    pub model: Option<String>,
    pub thinking: Option<String>,
    pub background: bool,
}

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
            lanes: Vec::new(),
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

enum BotOutcome {
    Notice(String),
    /// 本案期限条的异步结果（与请求时的 case_id 一起回来，迟到响应直接丢弃）。
    Deadlines {
        case_id: i64,
        wires: Vec<ReminderWire>,
    },
}

/// 「多栏」选择器的控件句柄（与 `BotState::lanes` 同步）。
struct LanePicker {
    /// 会话栏里的「多栏」按钮（popover 就是它展开的后端清单）。
    button: gtk4::MenuButton,
    /// popover 里的清单容器（后端清单变了才重建）。
    list: gtk4::Box,
    /// 后端 kind → 勾选框（同步勾选态用）。
    checks: RefCell<Vec<(String, gtk4::CheckButton)>>,
    /// 上次重建清单时的摘要。
    digest: RefCell<String>,
}

/// 期限条最多展示的胶囊数（对齐 Apple `CaseDeadlineStrip` 的 `prefix(3)`），其余折成一行提示。
const DEADLINE_CHIP_LIMIT: usize = 3;

pub struct BotTabInner {
    pub root: libadwaita::OverlaySplitView,
    ctx: Arc<AppContext>,
    window: libadwaita::ApplicationWindow,
    state: Rc<RefCell<BotState>>,
    /// 子回调拿 BotTab 用的弱引用槽（多栏勾选框在后续重建时要重新挂回调）。
    slot: Rc<RefCell<Weak<BotTabInner>>>,
    sidebar: Rc<SessionSidebar>,
    messages: Rc<MessageList>,
    composer: Composer,
    title_label: gtk4::Label,
    /// 「多栏」选择器（对齐 Apple `MultiLanePickerView`：勾选 1–3 栏）。
    lane_picker: Rc<LanePicker>,
    /// 会话栏的多栏徐标（当前栏位名 + 清除）。
    lane_chip: gtk4::Box,
    lane_chip_label: gtk4::Label,
    /// 同步勾选态时屏蔽 `toggled` 回调，防递归改状态。
    lane_suppress: Rc<Cell<bool>>,
    streaming_box: gtk4::Box,
    streaming_spinner: gtk4::Spinner,
    /// 待触发的「生成中」spinner 延迟显示定时器（短回答不闪，UX-217）。
    streaming_timer: Cell<Option<glib::SourceId>>,
    /// 「未确认发送 / 上次退出不完整」恢复条（见 refresh_recovery_banner）。
    recovery_banner: libadwaita::Banner,
    /// 本案期限条（只读）：当前会话绑了案件才有内容，否则隐藏。
    deadline_strip: gtk4::Box,
    /// 期限条当前展示的案件 id（`None` = 未展示）；变一次才发一次请求。
    deadline_case_id: Cell<Option<i64>>,
    /// 上一次渲染的期限指纹，避免同一批期限重复重建子控件。
    deadline_signature: RefCell<String>,
    /// 上一次已播报的恢复条文案，用于「已显示但条数变了」时仍能播报。
    last_announced_recovery: RefCell<Option<String>>,
    approval_dialog: RefCell<Option<(String, libadwaita::Dialog)>>,
    question_dialog: RefCell<Option<(String, libadwaita::Dialog)>>,
    cached_title: RefCell<String>,
    outcome_tx: async_channel::Sender<BotOutcome>,
    /// 是否有草稿落盘任务在后台线程执行（single-flight，UX-109b）。
    draft_flush_in_flight: Cell<bool>,
    /// 在途期间又有新编辑：完成后补刷一次（latest-wins）。
    draft_flush_pending: Cell<bool>,
    /// 待触发的草稿自动保存定时器（输入停顿 `DRAFT_AUTOSAVE_DEBOUNCE_MS` 后落盘，UX-232）。
    draft_autosave_timer: Cell<Option<glib::SourceId>>,
}

#[derive(Clone)]
pub struct BotTab {
    inner: Rc<BotTabInner>,
}

impl Deref for BotTab {
    type Target = BotTabInner;
    fn deref(&self) -> &BotTabInner {
        &self.inner
    }
}

fn weak_cb<T: 'static>(
    slot: &Rc<RefCell<Weak<BotTabInner>>>,
    handler: impl Fn(&BotTab, T) + 'static,
) -> Rc<dyn Fn(T)> {
    let slot = slot.clone();
    Rc::new(move |value: T| {
        if let Some(inner) = slot.borrow().upgrade() {
            handler(&BotTab { inner }, value);
        }
    })
}

fn weak_cb0(
    slot: &Rc<RefCell<Weak<BotTabInner>>>,
    handler: impl Fn(&BotTab) + 'static,
) -> Rc<dyn Fn()> {
    let slot = slot.clone();
    Rc::new(move || {
        if let Some(inner) = slot.borrow().upgrade() {
            handler(&BotTab { inner });
        }
    })
}

impl BotTab {
    pub fn clear_action_message(&self) {
        self.ctx.store.dismiss_error();
    }

    pub fn new(window: &libadwaita::ApplicationWindow, ctx: Arc<AppContext>) -> Self {
        let state = Rc::new(RefCell::new(BotState::new()));
        let slot: Rc<RefCell<Weak<BotTabInner>>> = Rc::new(RefCell::new(Weak::new()));
        let (outcome_tx, outcome_rx) = async_channel::unbounded::<BotOutcome>();

        let root = libadwaita::OverlaySplitView::new();
        root.set_min_sidebar_width(268.0);
        root.set_max_sidebar_width(356.0);
        root.set_sidebar_width_fraction(0.24);
        root.set_show_sidebar(ctx.settings.borrow().sidebar_visible);
        root.set_hexpand(true);
        root.set_vexpand(true);

        // Chat column: session bar + messages + composer.
        let chat_column = gtk4::Box::new(Orientation::Vertical, 0);
        chat_column.set_hexpand(true);
        chat_column.set_vexpand(true);

        let session_bar = gtk4::Box::new(Orientation::Horizontal, 8);
        session_bar.set_margin_top(6);
        session_bar.set_margin_bottom(6);
        session_bar.set_margin_start(10);
        session_bar.set_margin_end(10);

        let sidebar_toggle = gtk4::ToggleButton::new();
        sidebar_toggle.set_icon_name("sidebar-show-symbolic");
        sidebar_toggle.add_css_class("flat");
        sidebar_toggle.set_tooltip_text(Some("折叠 / 展开会话列表（Ctrl+B / F9）"));
        // 图标按钮无可见文字：补 a11y 名称与快捷键属性。Label 不带快捷键括号
        // （快捷键只放 KeyShortcuts），否则读屏会把同一组合键念两遍。
        // KeyShortcuts 属性只有一个值：两组键位合并成空格分隔的单串，写两条会互相覆盖。
        sidebar_toggle.update_property(&[
            gtk4::accessible::Property::Label("折叠 / 展开会话列表"),
            gtk4::accessible::Property::KeyShortcuts(SIDEBAR_KEY_SHORTCUTS),
        ]);
        sidebar_toggle.set_active(root.shows_sidebar());
        session_bar.append(&sidebar_toggle);

        let title_label = gtk4::Label::new(Some("新对话"));
        title_label.add_css_class("heading");
        title_label.set_xalign(0.0);
        title_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        title_label.set_hexpand(true);
        session_bar.append(&title_label);

        // 「多栏」入口（按需多答）：popover 里列出可用后端，勾选 1–3 栏。
        let lane_button = gtk4::MenuButton::new();
        lane_button.set_label("多栏");
        lane_button.add_css_class("flat");
        lane_button.set_tooltip_text(Some("按需多答：勾选 1–3 个后端并排回答"));
        lane_button.update_property(&[gtk4::accessible::Property::Label("按需多答")]);
        let lane_list = gtk4::Box::new(Orientation::Vertical, 2);
        lane_list.set_margin_top(6);
        lane_list.set_margin_bottom(6);
        lane_list.set_margin_start(6);
        lane_list.set_margin_end(6);
        let lane_popover = gtk4::Popover::new();
        lane_popover.set_child(Some(&lane_list));
        lane_button.set_popover(Some(&lane_popover));
        session_bar.append(&lane_button);
        let lane_picker = Rc::new(LanePicker {
            button: lane_button,
            list: lane_list,
            checks: RefCell::new(Vec::new()),
            digest: RefCell::new(String::new()),
        });

        // 多栏徐标：有栏位选择时在会话栏里展示当前栏名，并给一个清除按钮。
        let lane_chip = gtk4::Box::new(Orientation::Horizontal, 4);
        lane_chip.add_css_class("chip");
        lane_chip.add_css_class("chip-meta");
        lane_chip.set_visible(false);
        let lane_chip_label = gtk4::Label::new(None);
        lane_chip.append(&lane_chip_label);
        let lane_clear = gtk4::Button::with_label("清除");
        lane_clear.add_css_class("flat");
        lane_clear.add_css_class("chip");
        lane_clear.set_tooltip_text(Some("清除多栏选择，回到会话默认单答"));
        lane_chip.append(&lane_clear);
        session_bar.append(&lane_chip);
        let lane_suppress = Rc::new(Cell::new(false));
        {
            let slot_clear = slot.clone();
            lane_clear.connect_clicked(move |_| {
                if let Some(inner) = slot_clear.borrow().upgrade() {
                    BotTab { inner }.clear_lanes();
                }
            });
        }

        let streaming_box = gtk4::Box::new(Orientation::Horizontal, 4);
        streaming_box.set_visible(false);
        // 不在构造时启动：流式开始的 200ms 后才显示并转动，短回答不闪「生成中」（UX-217）。
        let streaming_spinner = gtk4::Spinner::new();
        let streaming_label = gtk4::Label::new(Some("生成中"));
        streaming_label.add_css_class("dim-label");
        streaming_box.append(&streaming_spinner);
        streaming_box.append(&streaming_label);
        session_bar.append(&streaming_box);

        // 会话内查找入口：Ctrl+F 已被侧栏「搜索会话」占用，这里给一个只读按钮（对齐 Mac ⌘F）。
        let find_button = gtk4::Button::from_icon_name("edit-find-symbolic");
        find_button.add_css_class("flat");
        find_button.set_tooltip_text(Some("在当前会话中查找"));
        find_button.update_property(&[gtk4::accessible::Property::Label("在当前会话中查找")]);
        {
            let on_find = weak_cb0(&slot, |bot| bot.messages.open_find());
            find_button.connect_clicked(move |_| on_find());
        }
        session_bar.append(&find_button);

        let export_button = gtk4::MenuButton::new();
        export_button.set_icon_name("document-save-symbolic");
        export_button.add_css_class("flat");
        export_button.set_tooltip_text(Some("导出 / 复制会话"));
        export_button.update_property(&[gtk4::accessible::Property::Label("导出 / 复制会话")]);
        session_bar.append(&export_button);
        chat_column.append(&session_bar);

        // Sidebar callbacks (all Weak — zero strong reference cycles).
        let sidebar_callbacks = SidebarCallbacks {
            on_select_session: weak_cb(&slot, |bot, id: String| bot.select_session(&id)),
            on_new_draft: weak_cb(&slot, |bot, scope: SessionScope| bot.new_draft(scope)),
            on_changed: weak_cb0(&slot, BotTab::refresh_ui),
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
            on_rename: weak_cb(&slot, |bot, session: AgentSession| {
                bot.rename_session(session)
            }),
            on_delete: weak_cb(&slot, |bot, session: AgentSession| {
                bot.delete_session(session)
            }),
            on_toggle_pinned: weak_cb(&slot, |bot, session_id: String| {
                bot.toggle_pinned(&session_id)
            }),
            on_toggle_archived: weak_cb(&slot, |bot, session_id: String| {
                bot.toggle_archived(&session_id)
            }),
        };
        let sidebar = Rc::new(SessionSidebar::new(
            ctx.clone(),
            state.clone(),
            sidebar_callbacks,
        ));

        let message_callbacks = MessageCallbacks {
            on_edit_resend: weak_cb(&slot, |bot, message: CopilotMessage| {
                bot.edit_resend(message)
            }),
            on_copy_new_session: weak_cb(&slot, |bot, message: CopilotMessage| {
                bot.copy_to_new_session(message)
            }),
            on_regenerate: weak_cb(&slot, |bot, message: CopilotMessage| {
                bot.regenerate(message)
            }),
            on_continue: weak_cb(&slot, |bot, message: CopilotMessage| {
                bot.continue_answer(message)
            }),
            on_approve: {
                let store = ctx.store.clone();
                let runtime = ctx.runtime.handle().clone();
                Rc::new(move |approval_id: String, approved: bool, reason: String| {
                    let store = store.clone();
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
                        runtime.spawn(async move {
                            store.answer(&question_id, answers, skipped).await;
                        });
                    },
                )
            },
            on_cancel_tool: weak_cb(&slot, |bot, tool_call_id: String| {
                bot.cancel_tool(tool_call_id)
            }),
            on_resolve_device_tool: {
                let store = ctx.store.clone();
                let runtime = ctx.runtime.handle().clone();
                Rc::new(move |call_id: String, allow: bool| {
                    let store = store.clone();
                    runtime.spawn(async move {
                        store.resolve_device_tool_call(&call_id, allow).await;
                    });
                })
            },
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
            on_notice: weak_cb(&slot, |bot, message: String| bot.show_notice(message)),
            on_open_approval_window: weak_cb(&slot, |bot, approval: PendingApproval| {
                bot.open_approval_dialog(approval)
            }),
            on_open_question_window: weak_cb(&slot, |bot, question: PendingQuestion| {
                bot.open_question_dialog(question)
            }),
            on_quick_prompt: weak_cb(&slot, |bot, prompt: String| bot.quick_prompt(prompt)),
            // 本机假名化还原：回答进渲染前把占位符换回原文（映射在 composer 里，只在内存）。
            restore_text: {
                let slot = slot.clone();
                Rc::new(move |text: &str| {
                    slot.borrow()
                        .upgrade()
                        .map(|inner| BotTab { inner }.composer.restore_incoming(text))
                        .unwrap_or_else(|| text.to_string())
                })
            },
        };
        let messages = Rc::new(MessageList::new(ctx.clone(), message_callbacks));

        let composer_callbacks = ComposerCallbacks {
            on_send: weak_cb0(&slot, BotTab::send_draft),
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
            on_steer: weak_cb(&slot, |bot, text: String| bot.steer(text, false)),
            on_follow_up: weak_cb(&slot, |bot, text: String| bot.steer(text, true)),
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
            on_open_skills: weak_cb0(&slot, BotTab::open_skill_drawer),
            on_pick_mention: Rc::new(|_: fachuan_core::mention::MentionCandidate| {}),
            on_changed: weak_cb0(&slot, BotTab::refresh_ui),
            on_text_edited: weak_cb0(&slot, BotTab::schedule_draft_autosave),
            on_notice: weak_cb(&slot, |bot, message: String| bot.show_notice(message)),
            on_select_local_draft: weak_cb(&slot, |bot, key: fachuan_core::draft::DraftKey| {
                bot.select_local_draft(key)
            }),
            on_preview: weak_cb0(&slot, BotTab::preview_draft),
        };
        let composer = Composer::new(ctx.clone(), state.clone(), window, composer_callbacks);

        // 恢复条：默认收起，仅在当前稿位有可恢复的未确认发送时由 refresh_recovery_banner 展开。
        let recovery_banner = libadwaita::Banner::new("");
        recovery_banner.set_button_label(Some("恢复上一稿"));
        recovery_banner.set_revealed(false);

        // 本案期限条（只读）：夹在恢复条与消息列表之间，无期限时隐藏。
        let deadline_strip = gtk4::Box::new(Orientation::Vertical, 0);
        deadline_strip.set_margin_start(12);
        deadline_strip.set_margin_end(12);
        deadline_strip.set_margin_bottom(4);
        deadline_strip.set_visible(false);

        let inner = Rc::new(BotTabInner {
            root: root.clone(),
            ctx: ctx.clone(),
            window: window.clone(),
            state,
            slot: slot.clone(),
            sidebar,
            messages,
            composer,
            title_label,
            lane_picker,
            lane_chip,
            lane_chip_label,
            lane_suppress,
            streaming_box,
            streaming_spinner,
            streaming_timer: Cell::new(None),
            recovery_banner,
            deadline_strip,
            deadline_case_id: Cell::new(None),
            deadline_signature: RefCell::new(String::new()),
            last_announced_recovery: RefCell::new(None),
            approval_dialog: RefCell::new(None),
            question_dialog: RefCell::new(None),
            cached_title: RefCell::new(String::new()),
            outcome_tx,
            draft_flush_in_flight: Cell::new(false),
            draft_flush_pending: Cell::new(false),
            draft_autosave_timer: Cell::new(None),
        });
        *slot.borrow_mut() = Rc::downgrade(&inner);
        let bot = Self { inner };

        // 恢复条夹在标题栏与消息列表之间。
        chat_column.append(&bot.recovery_banner);
        {
            // 点击「恢复上一稿」：把最近一条可恢复快照回填到输入框。
            let weak = Rc::downgrade(&bot.inner);
            bot.recovery_banner.connect_button_clicked(move |_| {
                if let Some(inner) = weak.upgrade() {
                    BotTab { inner }.restore_recoverable_send();
                }
            });
        }

        chat_column.append(&bot.deadline_strip);

        let messages_root = bot.messages.root.clone();
        chat_column.append(&messages_root);

        let clamp = libadwaita::Clamp::new();
        clamp.set_maximum_size(840);
        clamp.set_tightening_threshold(720);
        clamp.set_hexpand(true);
        clamp.set_margin_start(12);
        clamp.set_margin_end(12);
        clamp.set_margin_bottom(12);
        clamp.set_child(Some(&bot.composer.root));
        chat_column.append(&clamp);

        // Two-way sync between toggle button, OverlaySplitView and Settings.
        // 折叠态（窄窗断点自动 collapsed）下开合侧栏是瞬态，不得写回偏好（UX-210）。
        let suppress_persist = Rc::new(Cell::new(false));
        {
            let root_ref = root.clone();
            let ctx_ref = ctx.clone();
            let suppress_persist = suppress_persist.clone();
            sidebar_toggle.connect_toggled(move |btn| {
                // 下面是程序同步 toggle 状态，不是用户操作：不反推侧栏也不写偏好。
                if suppress_persist.get() {
                    return;
                }
                let visible = btn.is_active();
                if root_ref.shows_sidebar() != visible {
                    root_ref.set_show_sidebar(visible);
                }
                // collapsed 时侧栏是覆盖层：开合状态不持久化，避免拖窄窗口改掉偏好。
                let mut settings = ctx_ref.settings.borrow_mut();
                if crate::settings::sidebar_persist_needed(
                    root_ref.is_collapsed(),
                    settings.sidebar_visible,
                    visible,
                ) {
                    settings.sidebar_visible = visible;
                    settings.save();
                }
            });
        }
        {
            let toggle = sidebar_toggle.clone();
            let suppress_persist_ref = suppress_persist.clone();
            root.connect_show_sidebar_notify(move |split| {
                let visible = split.shows_sidebar();
                if toggle.is_active() != visible {
                    suppress_persist_ref.set(true);
                    toggle.set_active(visible);
                    suppress_persist_ref.set(false);
                }
            });
        }
        {
            let ctx_ref = ctx.clone();
            root.connect_collapsed_notify(move |split| {
                // 取消折叠（回到并排布局）时 libadwaita 会默认打开侧栏；按持久化偏好修正。
                if !split.is_collapsed() {
                    let want = ctx_ref.settings.borrow().sidebar_visible;
                    if split.shows_sidebar() != want {
                        split.set_show_sidebar(want);
                    }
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
                ("导出 Word（修订）…", Some(ExportKind::Docx)),
                ("复制纯文本", None),
            ] {
                let button = gtk4::Button::with_label(label);
                button.add_css_class("flat");
                button.set_halign(Align::Fill);
                if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
                    inner.set_xalign(0.0);
                }
                // 弱引用：闭包挂在按钮上，按钮是 popover 子树 → 强持有 popover 会成环（审计 P2-1）。
                let popover_ref = popover.downgrade();
                let slot = slot.clone();
                button.connect_clicked(move |_| {
                    if let Some(popover) = popover_ref.upgrade() {
                        popover.popdown();
                    }
                    if let Some(inner) = slot.borrow().upgrade() {
                        BotTab { inner }.export_session(kind);
                    }
                });
                menu.append(&button);
            }
            popover.set_child(Some(&menu));
            export_button.set_popover(Some(&popover));
        }

        root.set_sidebar(Some(&bot.sidebar.root));
        root.set_content(Some(&chat_column));

        // Event-driven async outcomes (zero polling).
        {
            let weak = Rc::downgrade(&bot.inner);
            glib::spawn_future_local(async move {
                while let Ok(outcome) = outcome_rx.recv().await {
                    let Some(inner) = weak.upgrade() else {
                        break;
                    };
                    let bot = BotTab { inner };
                    match outcome {
                        BotOutcome::Deadlines { case_id, wires } => {
                            bot.apply_deadlines(case_id, wires);
                        }
                        BotOutcome::Notice(message) => {
                            bot.show_notice(message);
                            // 插话/追问 POST 返回后 core 清 `is_steering` 但不发 StoreEvent
                            // （store.rs:2250）：不顺手刷新一遍，流式先结束时被 composer_busy()
                            // 置灰的 5 个控件会灰住不恢复（review/UX-250c 中-1）。
                            bot.update_state();
                        }
                    }
                }
            });
        }

        bot.update_state();
        bot
    }

    // MARK: - Account / lifecycle

    pub fn set_account(&self, username: &str, display: &str) {
        // 换账号后旧自动保存定时器会把新输入框文本写进旧上下文，先撤掉。
        self.cancel_draft_autosave();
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
        // 换账号：重读该账号的假名化开关，丢掉上一账号的占位符映射。
        self.composer.reset_pseudonym_state();
        // 登录/重启后按 last_draft_key 恢复上次本地草稿（UX-226；对标 Apple AppModel.swift:520-529）。
        // 仅当该 key 是本地草稿（session_id 为 None）且确实在 local_drafts 里（非当前新空书）才恢复；
        // `select_local_draft` 内部已校验 active/存在/scope 可解析，失败静默保持新草稿。
        if let Some(preferred) = self.ctx.store.last_draft_key() {
            if preferred.session_id().is_none()
                && self
                    .ctx
                    .store
                    .local_drafts()
                    .iter()
                    .any(|draft| draft.key == preferred)
            {
                self.ctx.store.select_local_draft(&preferred);
            }
        }
        // 恢复成功（或未恢复）后把 shell 侧归属同步到 store 的当前 selection（UX-227，UX-226 复核 M1）。
        self.state.borrow_mut().selected_scope = self.ctx.store.selected_scope();
        self.sync_composer_from_store();
        self.composer.refresh_controls();
        self.refresh_ui();
        // 登录/换账号后拉一次 MCP 概览与全局审批模式：输入框审批按钮与「技能与 MCP」抽屉要用。
        let store = self.ctx.store.clone();
        self.ctx.runtime.spawn(async move {
            store.load_mcp_servers().await;
            store.load_global_approval_mode().await;
        });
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
        // 登出后不许再有挂起的自动保存定时器（否则会把空文本写回去）。
        self.cancel_draft_autosave();
        self.sidebar.clear_search();
        self.cached_title.replace(String::new());
        // 登出立即收起「生成中」指示并取消待触发的延迟定时器（UX-217b）。
        self.cancel_streaming_spinner();
        self.streaming_spinner.stop();
        self.streaming_box.set_visible(false);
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

    /// 同步落盘：关窗 / 重启路径必须等写完再退出（UX-109b）。
    /// 若后台任务已写成功（`dirty == false`）或草稿本仅内存（无 storage），`begin_flush` 返回 None，
    /// 本次不写盘。`CopilotStore::flush_drafts()` 丢弃 `job.run()` 的 bool：失败只留在 `DraftBook`
    /// 状态（`memory_only = true` 且保留 `dirty`），仅后台单飞路径另记一条 `tracing::warn!`。
    pub fn flush_drafts(&self) {
        // 下面已经同步落盘，挂起的自动保存定时器没意义。
        self.cancel_draft_autosave();
        self.save_current_text_to_store();
        self.ctx.store.flush_drafts();
    }

    /// 宽窗/并排布局下把侧栏开合写入偏好；折叠态（断点）下开合只是覆盖层瞬态，不写（UX-210b）。
    fn persist_sidebar_if_wide(&self, visible: bool) {
        let mut settings = self.ctx.settings.borrow_mut();
        if crate::settings::sidebar_persist_needed(
            self.root.is_collapsed(),
            settings.sidebar_visible,
            visible,
        ) {
            settings.sidebar_visible = visible;
            settings.save();
        }
    }

    pub fn toggle_sidebar(&self) {
        let next = !self.root.shows_sidebar();
        self.root.set_show_sidebar(next);
        // `show_sidebar_notify` 同步 toggle 时被 suppress_persist 包住，不会走 toggled 里的持久化；
        // 宽窗键盘/动作开合在此显式落盘（UX-210b）。
        self.persist_sidebar_if_wide(next);
    }

    pub fn focus_search(&self) {
        if !self.root.shows_sidebar() {
            self.root.set_show_sidebar(true);
            self.persist_sidebar_if_wide(true);
        }
        self.sidebar.focus_search();
    }

    pub fn new_draft_in_current_scope(&self) {
        let scope = self.state.borrow().selected_scope.clone();
        self.new_draft(scope);
    }

    /// 在指定归属下新建草稿（命令面板「案件与合同」选用）。
    pub fn new_draft_in_scope(&self, scope: SessionScope) {
        self.new_draft(scope);
    }

    /// 打开「本案材料」：只读浏览当前归属绑定的文件夹（不往输入框插引用）。
    pub fn open_materials(&self) {
        let scope = self.active_scope();
        if scope.kind == ScopeKind::Chat || scope.ref_id.is_none() {
            self.show_notice("当前归属没有绑定文件夹，请在案件或项目下浏览材料");
            return;
        }
        let weak = Rc::downgrade(&self.inner);
        crate::folder_sheet::open_folder_sheet(
            &self.window,
            self.ctx.clone(),
            scope,
            Rc::new(move |candidate: fachuan_core::mention::MentionCandidate| {
                if let Some(inner) = weak.upgrade() {
                    BotTab { inner }.show_notice(format!("材料：{}", candidate.label));
                }
            }),
        );
    }

    /// 命令面板输入快照：会话 / 归属 / 待处理与运行中 id，全部从 store 现算。
    pub fn palette_inputs(&self) -> crate::command_palette::PaletteInputs {
        let (pending_session_ids, running_session_ids) = pending_and_running_ids(&self.ctx);
        crate::command_palette::PaletteInputs {
            sessions: self.ctx.store.sessions(),
            scope_options: self.ctx.store.scope_options(),
            selected_scope: self.active_scope(),
            pending_session_ids,
            running_session_ids,
        }
    }

    pub fn apply_scope_options(&self, options: Vec<ScopeOption>) {
        self.state.borrow_mut().scope_options = options;
        self.refresh_ui();
    }

    pub fn refresh_backends(&self) {
        self.composer.refresh_controls();
        self.refresh_lane_picker();
    }

    // MARK: - 按需多答（多栏）

    /// 刷新「多栏」选择器与会话栏徐标：后端清单变了才重建勾选框，
    /// 勾选态与徐标永远按当前状态同步。
    fn refresh_lane_picker(&self) {
        let backends = self.ctx.store.backends();
        let digest: String = backends
            .iter()
            .map(|backend| {
                format!(
                    "{}:{}:{}:{};",
                    backend.kind, backend.label, backend.available, backend.reason
                )
            })
            .collect();
        let changed = *self.lane_picker.digest.borrow() != digest;
        if changed {
            self.lane_picker.digest.replace(digest);
            self.rebuild_lane_picker(&backends);
        }
        let catalog = lane_catalog(backends);
        // 勾选态同步：`set_active` 会触发 `toggled`，用 suppress 屏蔽回去改状态。
        self.lane_suppress.set(true);
        {
            let state = self.state.borrow();
            for (kind, check) in self.lane_picker.checks.borrow().iter() {
                let selected = state.lanes.iter().any(|(chosen, _, _)| chosen == kind);
                if check.is_active() != selected {
                    check.set_active(selected);
                }
            }
        }
        self.lane_suppress.set(false);
        let lanes = self.state.borrow().lanes.clone();
        // 按钮文案带上已选栏数，popover 收起后也能看出本轮是多答。
        let button_label = if lanes.is_empty() {
            "多栏".to_string()
        } else {
            format!("多栏 · {}", lanes.len())
        };
        if self.lane_picker.button.label().as_deref() != Some(button_label.as_str()) {
            self.lane_picker.button.set_label(&button_label);
        }
        match lane_chip_text(&lanes, &catalog) {
            Some(text) => {
                self.lane_chip_label.set_text(&text);
                self.lane_chip.set_visible(true);
            }
            None => self.lane_chip.set_visible(false),
        }
    }

    /// 重建 popover 里的后端清单（每个后端一个勾选框；不可用的置灰并给出原因）。
    fn rebuild_lane_picker(&self, backends: &[BackendOption]) {
        while let Some(child) = self.lane_picker.list.first_child() {
            self.lane_picker.list.remove(&child);
        }
        self.lane_picker.checks.borrow_mut().clear();
        let hint = gtk4::Label::new(Some(&format!(
            "按需多答（最多 {} 栏；不选则用会话默认后端）",
            MultiLaneSelection::PICKER_LANE_RANGE.1
        )));
        hint.add_css_class("dim-label");
        hint.set_xalign(0.0);
        self.lane_picker.list.append(&hint);
        if backends.is_empty() {
            let empty = gtk4::Label::new(Some("后端清单为空"));
            empty.add_css_class("dim-label");
            empty.set_xalign(0.0);
            self.lane_picker.list.append(&empty);
            return;
        }
        for backend in backends {
            let label = if backend.label.is_empty() {
                backend.kind.clone()
            } else {
                backend.label.clone()
            };
            let check = gtk4::CheckButton::with_label(&label);
            check.set_sensitive(backend.available);
            if !backend.available {
                let reason = if backend.reason.is_empty() {
                    "当前不可用".to_string()
                } else {
                    format!("当前不可用：{}", backend.reason)
                };
                check.set_tooltip_text(Some(&reason));
            }
            let on_toggle = weak_cb(&self.slot, |bot, kind: String| bot.toggle_lane(&kind));
            let kind = backend.kind.clone();
            let suppress = self.lane_suppress.clone();
            check.connect_toggled(move |_| {
                if suppress.get() {
                    return;
                }
                on_toggle(kind.clone());
            });
            self.lane_picker.list.append(&check);
            self.lane_picker
                .checks
                .borrow_mut()
                .push((backend.kind.clone(), check));
        }
    }

    /// 勾选 / 取消一栏：超过 3 栏或非法 kind 时只提示、不改状态（不静默截断）。
    fn toggle_lane(&self, kind: &str) {
        let outcome = {
            let mut state = self.state.borrow_mut();
            toggle_lane_choice(&mut state.lanes, kind)
        };
        self.refresh_lane_picker();
        if let Some(notice) = outcome {
            self.show_notice(notice);
        }
    }

    /// 清除多栏选择，回到会话默认单答。
    fn clear_lanes(&self) {
        self.state.borrow_mut().lanes.clear();
        self.refresh_lane_picker();
        self.show_notice("已清除多栏选择");
    }

    pub fn select_session_by_id(&self, session_id: &str) {
        self.select_session(session_id);
    }

    // MARK: - Store event hooks

    pub fn reload_sessions(&self) {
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

    /// Push current store snapshots into the widgets (event-driven, no polling).
    pub fn update_state(&self) {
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
        self.composer.update_state();
        self.refresh_title();
        self.refresh_sidebar();
        self.refresh_streaming_indicator();
        self.refresh_recovery_banner();
        self.refresh_lane_picker();
        self.refresh_deadline_strip();
    }

    fn refresh_ui(&self) {
        self.refresh_sidebar();
        self.refresh_title();
        self.composer.update_state();
        self.refresh_lane_picker();
        let (draft_mode, scope_label) = {
            let state = self.state.borrow();
            (state.draft_mode, parity::scope_label(&state.selected_scope))
        };
        self.messages.refresh(draft_mode, &scope_label);
        self.refresh_recovery_banner();
        self.refresh_deadline_strip();
    }

    // MARK: - 本案期限条（只读）

    /// 当前会话绑定的案件 id；草稿态与非案件会话返回 `None`。
    fn active_case_id(&self) -> Option<i64> {
        if self.state.borrow().draft_mode {
            return None;
        }
        let active_id = self.ctx.store.active_session_id()?;
        self.ctx
            .store
            .sessions()
            .into_iter()
            .find(|session| session.session_id == active_id)
            .and_then(|session| session.case_id)
    }

    /// 当前会话换了案件才拉一次期限（零定时器、零轮询）；切走案件时旧胶囊直接收起。
    ///
    /// 拉取失败只记日志并收起期限条：期限是只读辅助提示，不应变成新的报错源。
    fn refresh_deadline_strip(&self) {
        let case_id = self.active_case_id();
        if self.deadline_case_id.get() == case_id {
            return;
        }
        self.deadline_case_id.set(case_id);
        clear_box(&self.deadline_strip);
        self.deadline_signature.replace(String::new());
        let Some(case_id) = case_id else {
            self.deadline_strip.set_visible(false);
            return;
        };
        let client = self.ctx.client.clone();
        let outcome_tx = self.outcome_tx.clone();
        self.ctx.runtime.spawn(async move {
            let params = reminders_list_query(case_id);
            let wires = match client
                .get::<Vec<ReminderWire>>("reminders/list", &params)
                .await
            {
                Ok(wires) => wires,
                Err(error) => {
                    tracing::warn!(case_id, error = %error, "本案期限条拉取失败");
                    Vec::new()
                }
            };
            let _ = outcome_tx
                .send(BotOutcome::Deadlines { case_id, wires })
                .await;
        });
    }

    /// 应用一次期限拉取结果；迟到响应（已切走案件）直接丢弃。
    fn apply_deadlines(&self, case_id: i64, wires: Vec<ReminderWire>) {
        if self.deadline_case_id.get() != Some(case_id) {
            return;
        }
        let now_unix = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|elapsed| elapsed.as_secs() as i64)
            .unwrap_or(0);
        let deadlines = CaseDeadlineBuilder::make_deadlines(&wires, now_unix);
        self.render_deadlines(&deadlines);
    }

    fn render_deadlines(&self, deadlines: &[CaseDeadline]) {
        let signature = deadline_strip_signature(deadlines);
        if *self.deadline_signature.borrow() == signature {
            return;
        }
        self.deadline_signature.replace(signature);
        clear_box(&self.deadline_strip);
        if deadlines.is_empty() {
            self.deadline_strip.set_visible(false);
            return;
        }
        let row = gtk4::Box::new(Orientation::Horizontal, 6);
        let header = gtk4::Label::new(Some("本案期限"));
        header.add_css_class("heading");
        header.set_valign(Align::Center);
        row.append(&header);
        for deadline in deadlines.iter().take(DEADLINE_CHIP_LIMIT) {
            let chip = gtk4::Label::new(Some(&deadline_chip_text(deadline)));
            chip.add_css_class("chip");
            chip.add_css_class("chip-meta");
            chip.add_css_class(deadline_tone_class(deadline.tone));
            chip.set_valign(Align::Center);
            chip.set_tooltip_text(Some(&deadline.content));
            row.append(&chip);
        }
        if let Some(overflow) = deadline_overflow_text(deadlines.len()) {
            let label = gtk4::Label::new(Some(&overflow));
            label.add_css_class("dim-label");
            label.set_valign(Align::Center);
            row.append(&label);
        }
        self.deadline_strip.append(&row);
        self.deadline_strip.set_visible(true);
    }

    /// 刷新恢复条：当前稿位有可恢复的「未确认发送」快照就展开，否则收起。
    ///
    /// 只看可恢复快照是否非空（崩溃 / 强杀都可能留下快照），因此文案保持中性、不提退出原因。
    /// 展开或条数变化时通过 a11y 播报一次；`refresh_ui` 每次事件都会调到这里，靠文案比较去重。
    pub fn refresh_recovery_banner(&self) {
        let count = self.ctx.store.recoverable_sends().len();
        if count == 0 {
            self.recovery_banner.set_revealed(false);
            // 清掉已播报记录，便于下次重新出现时再播一次。
            self.last_announced_recovery.replace(None);
            return;
        }
        // 按钮只恢复最近一条快照，标题就按「最近一条」口径，不能承诺全部恢复（UX-107c）。
        let title = format!("有 {count} 条消息可能未发出，是否恢复最近一条？");
        let was_revealed = self.recovery_banner.is_revealed();
        // 文案未变时不重设标题，避免每次 refresh_ui 都触发一次属性通知（UX-107c）。
        if self.recovery_banner.title().as_str() != title.as_str() {
            self.recovery_banner.set_title(&title);
        }
        self.recovery_banner.set_revealed(true);
        // banner 由隐藏变显示，或显示中但条数（文案）变了，都要播报；重复 refresh 不打扰。
        let announced = self.last_announced_recovery.borrow().clone();
        if !was_revealed || announced.as_deref() != Some(title.as_str()) {
            crate::a11y::announce_status(
                &self.recovery_banner,
                &format!("{title}，按「恢复上一稿」可恢复"),
                gtk4::AccessibleAnnouncementPriority::Medium,
            );
            self.last_announced_recovery.replace(Some(title));
        }
    }

    /// 把最近一条可恢复快照回填到输入框。
    ///
    /// 先把输入框现状写回 store：这样已有新稿时由 core 拒绝恢复并报错，不会覆盖刚输入的文字。
    fn restore_recoverable_send(&self) {
        // 恢复前先取消挂起的自动保存定时器：避免旧定时器在恢复后把恢复前的输入写回 store（review/UX-232 低-1）。
        self.cancel_draft_autosave();
        self.save_current_text_to_store();
        let owner = self.ctx.store.draft_owner();
        let Some(snapshot) = self.ctx.store.recoverable_sends().last().cloned() else {
            // 无快照也不留下脏状态：刚才写回 store 的文字仍落盘（UX-109c）。
            self.spawn_flush_if_dirty();
            self.refresh_recovery_banner();
            return;
        };
        self.ctx.store.restore_send(&snapshot.id, &owner);
        // restore_send 已在锁外补投递落盘；这里再投递只为覆盖它早退或写盘失败的情形（UX-109c）。
        self.spawn_flush_if_dirty();
        // restore_send 只改 store 状态、不 emit 事件，需手动把文本回填输入框再整体刷新。
        self.sync_composer_from_store();
        self.refresh_ui();
    }

    fn refresh_sidebar(&self) {
        let sessions = self.ctx.store.sessions();
        let draft_mode = self.state.borrow().draft_mode;
        let active = if draft_mode {
            None
        } else {
            self.ctx.store.active_session_id()
        };
        let (pending_ids, running_ids) = pending_and_running_ids(&self.ctx);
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

    /// 同步「生成中」指示：流式开始 200ms 后才显示 spinner，结束时立即收起（UX-217）。
    fn refresh_streaming_indicator(&self) {
        if !self.ctx.store.is_streaming() {
            self.cancel_streaming_spinner();
            self.streaming_spinner.stop();
            self.streaming_box.set_visible(false);
            return;
        }
        // 用 `get_visible()`（自身标志）而非 `is_visible()`（要求祖先全可见）：UX-217 的
        // 200ms 定时器按自身标志判断是否已显示，祖先暂时不可见也不应重复排定时器（UX-226c）。
        if self.streaming_box.get_visible() {
            return;
        }
        // 已有排队的定时器就保留：流式期间每个消息增量都会走到这里，重排会把 200ms 期限
        // 一再推后，spinner 反而永远不出现。
        if let Some(pending) = self.streaming_timer.take() {
            self.streaming_timer.set(Some(pending));
            return;
        }
        let weak = Rc::downgrade(&self.inner);
        let source = glib::timeout_add_local_once(std::time::Duration::from_millis(200), move || {
            let Some(inner) = weak.upgrade() else {
                return;
            };
            // 计时器已在触发，只需清空 Cell，不能再 remove。
            inner.streaming_timer.take();
            if inner.ctx.store.is_streaming() {
                inner.streaming_spinner.start();
                inner.streaming_box.set_visible(true);
            }
        });
        self.streaming_timer.set(Some(source));
    }

    /// 取消还在等待的「生成中」延迟定时器（流式结束时）。
    fn cancel_streaming_spinner(&self) {
        if let Some(source) = self.streaming_timer.take() {
            source.remove();
        }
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

    // MARK: - Notices (native AdwToast via AppContext)

    pub fn show_notice(&self, message: impl Into<String>) {
        self.ctx.notify(message);
    }

    // MARK: - Session actions

    /// 把输入框文本同步进 store（不落盘；落盘由调用方选同步或异步路径，UX-109b）。
    fn save_current_text_to_store(&self) {
        let text = self.composer.text();
        let owner = self.ctx.store.draft_owner();
        if self.ctx.store.draft().text != text {
            self.ctx.store.set_draft_text(&text, &owner);
        }
    }

    /// 先同步当前输入框文本到 store，再投递后台落盘；现在只剩 1.5s 自动保存定时器一个
    /// 调用点（交互路径直调 `spawn_flush_if_dirty`，完成回调也不回读输入框，UX-109d/UX-232c）。
    fn schedule_flush_drafts(&self) {
        self.save_current_text_to_store();
        self.spawn_flush_if_dirty();
    }

    /// 输入停顿 1.5s 后自动把输入框文本同步进 store 并异步落盘（UX-232）。
    /// 单次 oneshot 定时器，非轮询（符合 CONTRACT §2.1）；连续打字时旧定时器被撤掉重排。
    fn schedule_draft_autosave(&self) {
        self.cancel_draft_autosave();
        let weak = Rc::downgrade(&self.inner);
        let source = glib::timeout_add_local_once(
            std::time::Duration::from_millis(DRAFT_AUTOSAVE_DEBOUNCE_MS),
            move || {
                let Some(inner) = weak.upgrade() else {
                    return;
                };
                // 计时器已在触发：只清 Cell，不要再 remove（同 mention_debounce 模式）。
                inner.draft_autosave_timer.take();
                BotTab { inner }.schedule_flush_drafts();
            },
        );
        self.draft_autosave_timer.set(Some(source));
    }

    /// 取消还在等待的草稿自动保存定时器（切会话/落盘/登出时）。
    fn cancel_draft_autosave(&self) {
        if let Some(source) = self.draft_autosave_timer.take() {
            source.remove();
        }
    }

    /// 只投递当前 store 快照（不再把输入框文本写回 store）：用于 store 已在锁外补投递之后兜底（UX-109c）。
    fn spawn_flush_if_dirty(&self) {
        if self.draft_flush_in_flight.get() {
            self.draft_flush_pending.set(true);
            return;
        }
        let Some(job) = self.ctx.store.begin_flush_drafts() else {
            return;
        };
        self.draft_flush_in_flight.set(true);
        // `tokio::runtime::Runtime` 不是 Clone：与仓内既有写法一致，用 `handle().clone()`。
        let handle = self.ctx.runtime.handle().clone();
        let ui_tx = self.ctx.ui_tx.clone();
        handle.spawn_blocking(move || {
            // 任务 panic 也要把 `ok == false` 发回主线程复位 in-flight（UX-109c）。
            let outcome = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| job.run()));
            let ok = matches!(outcome, Ok(true));
            if ui_tx
                .try_send(crate::app::UiEvent::DraftFlushFinished { ok })
                .is_err()
            {
                tracing::warn!("草稿落盘完成事件无法回传 UI（通道已关闭）");
            }
        });
    }

    /// 后台落盘完成（主线程）：清 in-flight；若期间又有编辑则再刷一次（UX-109b）。
    ///
    /// 这里只投递 store 里已有的脏快照（`spawn_flush_if_dirty`），不再从输入框回读文本：
    /// 发送成功清空输入框、core 用 `finish(false)` 把原文恢复回 store 时，字符串输入框是空的，
    /// 回读会把刚恢复的草稿覆成 ""（review/UX-232b 低-2）。输入框的新编辑由 1.5s
    /// 自动保存定时器负责同步。
    pub fn on_draft_flush_finished(&self) {
        self.draft_flush_in_flight.set(false);
        if self.draft_flush_pending.get() {
            self.draft_flush_pending.set(false);
            self.spawn_flush_if_dirty();
        }
    }

    fn sync_composer_from_store(&self) {
        let draft = AppliedDraft::from_store(&self.ctx.store);
        if self.composer.text() != draft.text {
            self.composer.set_text(&draft.text);
        }
        self.composer.refresh_mentions_display();
    }

    fn select_session(&self, session_id: &str) {
        // 切换后旧自动保存定时器会把新对话的文本重复调度，先撤掉。
        self.cancel_draft_autosave();
        // 先把旧会话文本写进旧草稿，再切选中：切选中后 Store 会在锁外补投递落盘（UX-109c）。
        self.save_current_text_to_store();
        let session = self
            .ctx
            .store
            .sessions()
            .into_iter()
            .find(|session| session.session_id == session_id);
        let accepted = self.ctx.store.begin_selection(session_id);
        {
            let mut state = self.state.borrow_mut();
            // 与 select_local_draft / new_draft 同口径：draft_mode 按 store 真值推导。
            // begin_selection 可能早退（空 id / 草稿本已封存 / 同一会话正在流式），
            // 无条件写 false 会让 UI 与 store 脱钩（UX-231，review/UX-230 低-4）。
            state.draft_mode = self.ctx.store.active_session_id().is_none();
            if let Some(session) = session {
                state.selected_scope = scope_of_session(&session);
                let account = state.account_key.clone();
                state.local.mark_read(&session.session_id, &session.updated_at);
                if !account.is_empty() {
                    session_local::save(&account, &state.local);
                }
            }
        }
        if accepted {
            self.sync_composer_from_store();
            let store = self.ctx.store.clone();
            let session_id = session_id.to_string();
            self.ctx.runtime.spawn(async move {
                store.finish_selection(&session_id).await;
            });
        }
        // begin_selection 已在锁外补投递落盘；这里补投递只为覆盖它早退或写盘失败的情形（UX-109c）。
        self.spawn_flush_if_dirty();
        self.refresh_ui();
    }

    /// 切换到另一条本地草稿：先把当前输入写回旧草稿，再切选中并同步输入框（UX-226b）。
    fn select_local_draft(&self, key: fachuan_core::draft::DraftKey) {
        self.cancel_draft_autosave();
        self.save_current_text_to_store();
        self.ctx.store.select_local_draft(&key);
        // 切换成功时 store 会把 current_scope 设为该草稿的 scope（非 chat 的 case/contract）：
        // 同步回 BotState，避免归属芯片/引用候选仍按旧 scope（UX-227）。
        // draft_mode 不再无条件置 true：store.select_local_draft 有三条静默 early return
        //（not active / key 不在 local_drafts / local_scope_for 解析失败），此时置 true 会让
        // UI 按草稿态渲染真实会话（清空消息）直到下一个 StoreEvent 才自愈（review/UX-228 M1）。
        // 改为按 store 真值推导，与 update_state 的不变量同构（UX-228b）。
        let draft_mode = self.ctx.store.active_session_id().is_none();
        let selected_scope = self.ctx.store.selected_scope();
        {
            let mut state = self.state.borrow_mut();
            state.draft_mode = draft_mode;
            state.selected_scope = selected_scope;
        }
        // 与 new_draft 同口径：store.select_local_draft 已在锁外补投递；早退（!is_active /
        // key 不在 local_drafts / local_scope_for 解析失败）或写盘失败时由这里补刷（UX-236，
        // review/UX-235 低-2）。
        self.spawn_flush_if_dirty();
        self.sync_composer_from_store();
        self.refresh_ui();
    }

    fn new_draft(&self, scope: SessionScope) {
        self.cancel_draft_autosave();
        // 先把旧草稿的输入文本写回 store，再新建草稿（Store 会在锁外补投递落盘，UX-109c）。
        self.save_current_text_to_store();
        self.ctx.store.start_draft(scope.clone());
        // 与 select_local_draft 同口径：draft_mode 按 store 真值推导，start_draft 早退
        //（草稿本已封存 !is_active）时不把 UI 切到草稿态（UX-230，review/UX-228b 低-1）。
        let draft_mode = self.ctx.store.active_session_id().is_none();
        let selected_scope = self.ctx.store.selected_scope();
        {
            let mut state = self.state.borrow_mut();
            state.draft_mode = draft_mode;
            state.selected_scope = selected_scope;
        }
        // start_draft 已在锁外补投递落盘；早退（草稿本已封存）或写盘失败时由这里补刷（UX-109c）。
        self.spawn_flush_if_dirty();
        self.sync_composer_from_store();
        self.composer.focus_input();
        self.refresh_ui();
    }

    fn rename_session(&self, session: AgentSession) {
        let store = self.ctx.store.clone();
        let runtime = self.ctx.runtime.handle().clone();
        dialogs::rename_dialog(
            &self.window,
            &parity::display_title(&session),
            move |title| {
                let store = store.clone();
                let session_id = session.session_id.clone();
                runtime.spawn(async move {
                    store.rename_session(&session_id, &title).await;
                });
            },
        );
    }

    fn delete_session(&self, session: AgentSession) {
        let store = self.ctx.store.clone();
        let runtime = self.ctx.runtime.handle().clone();
        let session_id = session.session_id.clone();
        let weak = Rc::downgrade(&self.inner);
        dialogs::confirm_dialog(
            Some(self.window.clone().upcast::<gtk4::Widget>()),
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
                if let Some(inner) = weak.upgrade() {
                    let bot = BotTab { inner };
                    if bot.ctx.store.active_session_id().as_deref() == Some(session_id.as_str()) {
                        bot.new_draft_in_current_scope();
                    }
                }
            },
        );
    }

    /// 置顶 / 取消置顶：本地偏好落盘后刷新侧栏。菜单点击与 Toast 「撤销」共用。
    pub fn toggle_pinned(&self, session_id: &str) {
        let (local, account) = {
            let mut state = self.state.borrow_mut();
            state.local.toggle_pinned(session_id);
            (state.local.clone(), state.account_key.clone())
        };
        session_local::save(&account, &local);
        self.refresh_ui();
    }

    /// 归档 / 取消归档：本地偏好落盘后刷新侧栏。菜单点击与 Toast 「撤销」共用。
    pub fn toggle_archived(&self, session_id: &str) {
        let (local, account) = {
            let mut state = self.state.borrow_mut();
            state.local.toggle_archived(session_id);
            (state.local.clone(), state.account_key.clone())
        };
        session_local::save(&account, &local);
        self.refresh_ui();
    }

    /// 执行 Toast 动作按钮：撤销即对同一会话再切换一次本地置顶/归档状态。
    ///
    /// 隐式前提：撤销依赖「toggle 取反 + 新 toast 顶掉旧 toast（单入口）」才成立；
    /// 旧 toast 可见期间若新增不发 toast 的置顶/归档入口，撤销会翻到相反状态。
    pub fn apply_toast_action(&self, action: ToastAction) {
        match action {
            ToastAction::TogglePinned(session_id) => self.toggle_pinned(&session_id),
            ToastAction::ToggleArchived(session_id) => self.toggle_archived(&session_id),
        }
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

    /// 把输入框正文与底部选项同步进 store，返回本次发送的 intent。
    /// 发送与预览共用同一份同步逻辑（UX-249，对齐 Apple 的 send intent）。
    fn prepare_send_intent(&self) -> Option<fachuan_core::draft::SendIntent> {
        let plain_text = self.composer.text().trim().to_string();
        if plain_text.is_empty() {
            return None;
        }
        if self.ctx.store.is_streaming() {
            self.show_notice("正在生成中，请等待完成或停止");
            return None;
        }
        let state = self.state.borrow().clone();
        // 草稿文本边界 = 线上文本边界：假名化开着时写进 store 的是占位符版
        // （store 从草稿正文拼线上文本，无其它改写钩子）。
        let text = self.composer.pseudonymize_outgoing(&plain_text);
        let draft_state = state.draft.clone();
        let owner = self.ctx.store.draft_owner();
        if self.ctx.store.draft().text != text {
            self.ctx.store.set_draft_text(&text, &owner);
        }
        // 显式多栏（1–3 栏）优先：用 core 的 `MultiLaneSelection::resolve` 校验并产出实际
        // 参与方，有阻塞问题就发前拦截；空选择回落到既有单栏逻辑（后端 / 模型 / 思考档位）。
        let catalog = lane_catalog(self.ctx.store.backends());
        match resolve_lane_specs(&state.lanes, &catalog, self.ctx.store.draft().has_materials()) {
            Ok(Some(specs)) => self.ctx.store.set_selected_agents(specs),
            Ok(None) => {
                if draft_state.backend.is_empty() {
                    self.ctx.store.set_selected_agents(Vec::new());
                } else {
                    self.ctx.store.set_selected_agents(vec![AgentSpec {
                        kind: draft_state.backend.clone(),
                        model: draft_state.model.clone(),
                        thinking_level: draft_state.thinking.clone(),
                    }]);
                }
            }
            Err(message) => {
                self.show_notice(message);
                return None;
            }
        }
        self.ctx.store.set_selected_thinking_level(
            draft_state.thinking.as_deref().unwrap_or_default(),
        );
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
        Some(self.ctx.store.intent(Some(mode)))
    }

    /// 空态快捷卡（对齐 Apple `CopilotStore.quickPrompt`，UX-251）：
    /// 输入框为空且无材料、非后台模式 → 填入提示词后直接发送；否则只插入到草稿尾部
    /// （不覆盖已有文字、不自动发送）。
    fn quick_prompt(&self, prompt: String) {
        if self.ctx.store.is_loading_history()
            || self.ctx.store.is_streaming()
            || self.ctx.store.is_steering()
        {
            return;
        }
        // 以输入框真值为基线：store 里的草稿文本最多晚 1.5s（打字去抖），拿它当判据会把
        // 用户刚打的字覆盖掉、甚至在 Apple 只预填的场景直接发出（review/UX-251 中-1）。
        let current_text = self.composer.text();
        let has_materials = self.ctx.store.draft().has_materials();
        let background = self.state.borrow().draft.background;
        let (next, prefill_only) =
            quick_prompt_plan(&current_text, has_materials, background, &prompt);
        // composer.set_text 自带 refresh_send_state；程序化换稿不触发 on_text_edited，
        // 这里手动同步 store 并投递落盘（与 UX-237 同口径）。
        self.composer.set_text(&next);
        self.save_current_text_to_store();
        self.spawn_flush_if_dirty();
        if prefill_only {
            // 预填是「只插入不发送」：把焦点交给输入框，用户可以直接接着编辑（review/UX-251 低-1）。
            self.composer.focus_input();
            self.refresh_ui();
        } else {
            self.send_draft();
        }
    }

    fn send_draft(&self) {
        let Some(intent) = self.prepare_send_intent() else {
            return;
        };
        let plain_text = self.composer.text().trim().to_string();
        let pseudonymized = self.composer.pseudonymize_enabled();
        let ok = self.ctx.store.submit_send(intent);
        if ok {
            // 发送成功：清空输入框并取消挂起的自动保存定时器。否则 1.5s 后它会把 "" 写回 store，
            // 抹掉「发送失败、core 用 finish(false) 把原文恢复回 store」的草稿（review/UX-232 中-1）。
            self.cancel_draft_autosave();
            self.composer.clear_text();
            self.refresh_ui();
        } else {
            // submit_send 失败 ⇔ validate_intent 拒绝，core 保证每次都写了本次原因
            // （UX-249e，validate_intent 所有分支均 set_error）；仍兜底一句防极端情况。
            let message = self
                .ctx
                .store
                .error_message()
                .unwrap_or_else(|| "当前无法发送，请稍后重试".to_string());
            self.show_notice(message);
            // 发送被拒：把 store 草稿改回用户原文，免得下一次「从 store 同步草稿」
            // 把输入框里的原文换成占位符版。
            if pseudonymized && !plain_text.is_empty() {
                let owner = self.ctx.store.draft_owner();
                self.ctx.store.set_draft_text(&plain_text, &owner);
            }
        }
    }

    /// 打开发送预览弹层（对齐 Apple `onPreview` → `SendReview`，UX-249）：
    /// 先 `preview_send` 冻结快照，点「确认发送」才走 `confirm_send`（会再校验草稿未变）。
    fn preview_draft(&self) {
        let Some(intent) = self.prepare_send_intent() else {
            return;
        };
        // preview_send 失败 ⇔ validate_intent 拒绝，core 现在所有拒绝分支（含 owner 失配）
        // 都会写本次原因（UX-249e），直接读 + 兜底即可，不再用前后文本比对猜新旧
        // （review/UX-249d 中-1）。也不先 dismiss_error：它只清 store 不发事件，界面横幅会停在
        // 空内容上（review/UX-249c 低-2）。
        let Some(snapshot) = self.ctx.store.preview_send(intent) else {
            let message = self
                .ctx
                .store
                .error_message()
                .unwrap_or_else(|| "当前无法预览，请稍后重试".to_string());
            self.show_notice(message);
            return;
        };
        let store = self.ctx.store.clone();
        let weak = Rc::downgrade(&self.inner);
        let snapshot_for_confirm = snapshot.clone();
        dialogs::send_preview_dialog(&self.window, &snapshot, move || {
            let ok = store.confirm_send(&snapshot_for_confirm);
            let Some(inner) = weak.upgrade() else {
                return;
            };
            let bot = BotTab { inner };
            if ok {
                bot.cancel_draft_autosave();
                bot.composer.clear_text();
                bot.refresh_ui();
            } else {
                // confirm_send 失败同样保证有本次原因（validate_intent 拒绝或「内容已更改」）
                // ——第三个入口收口，不再可能静默或弹旧错（review/UX-249d 低-1）。
                let message = store
                    .error_message()
                    .unwrap_or_else(|| "当前无法发送，请稍后重试".to_string());
                bot.show_notice(message);
            }
        });
    }

    fn steer(&self, text: String, follow_up: bool) {
        if text.trim().is_empty() {
            return;
        }
        let store = self.ctx.store.clone();
        let tx = self.outcome_tx.clone();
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
    }

    fn cancel_tool(&self, tool_call_id: String) {
        let store = self.ctx.store.clone();
        let tx = self.outcome_tx.clone();
        self.ctx.runtime.spawn(async move {
            store.cancel_tool(&tool_call_id).await;
            let _ = tx
                .send(BotOutcome::Notice("已请求取消工具".to_string()))
                .await;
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
                // 程序化 set_text 不触发 on_text_edited（updating 守卫），这里补投递落盘，
                // 免得刚填入的正文在崩溃时丢失（UX-109c review 低-7 / UX-235）。
                self.spawn_flush_if_dirty();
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
        // 同上：new_draft 的补投递发生在 set_draft_text 之前，这里再刷一次（UX-235）。
        self.spawn_flush_if_dirty();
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
        let mut messages = self.ctx.store.messages();
        // 与消息渲染同口径：假名化过的回答在导出前还原回本机原文。
        for message in &mut messages {
            if message.role == fachuan_core::MessageRole::Assistant && !message.content.is_empty() {
                message.content = self.composer.restore_incoming(&message.content);
            }
        }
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
        let weak = Rc::downgrade(&self.inner);
        let on_notice: Rc<dyn Fn(String)> = Rc::new(move |message| {
            if let Some(inner) = weak.upgrade() {
                BotTab { inner }.show_notice(message);
            }
        });
        match kind {
            Some(kind) => {
                export_dialog::open_export_dialog(&self.window, messages, title, kind, on_notice)
            }
            None => export_dialog::copy_plain_text(&messages, &title, &on_notice),
        }
    }

    pub fn open_task_center(&self) {
        let weak = Rc::downgrade(&self.inner);
        task_center::open_task_center(
            &self.window,
            self.ctx.clone(),
            Rc::new(move |session_id| {
                if let Some(inner) = weak.upgrade() {
                    BotTab { inner }.select_session(&session_id);
                }
            }),
        );
    }

    pub fn open_skill_drawer(&self) {
        let dialog = skill_drawer::open_skill_drawer(&self.window, self.ctx.clone());
        // 抽屉里可能改过全局审批模式：关窗后重刷输入框控件，免得审批按钮停在旧文案。
        let weak = Rc::downgrade(&self.inner);
        dialog.connect_closed(move |_| {
            if let Some(inner) = weak.upgrade() {
                BotTab { inner }.composer.refresh_controls();
            }
        });
    }

    pub fn open_usage(&self) {
        task_center::open_usage_dialog(&self.window, self.ctx.clone());
    }

    // MARK: - Modal approval & question dialogs (`AdwDialog`)

    fn open_approval_dialog(&self, approval: PendingApproval) {
        if let Some((id, dialog)) = self.approval_dialog.borrow().as_ref() {
            if id == &approval.approval_id {
                dialog.present(Some(&self.window));
                return;
            }
        }
        if let Some((_, dialog)) = self.approval_dialog.borrow_mut().take() {
            dialog.close();
        }
        let dialog = libadwaita::Dialog::new();
        dialog.set_title("工具审批");
        dialog.set_content_width(560);
        dialog.set_content_height(440);
        dialog.set_can_close(false);

        let toolbar = libadwaita::ToolbarView::new();
        let header = libadwaita::HeaderBar::new();
        header.set_show_end_title_buttons(false);
        toolbar.add_top_bar(&header);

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

        let redacted =
            fachuan_core::tool_redaction::ToolRedaction::redact_args(&approval.tool_args);
        let args_text =
            serde_json::to_string_pretty(&redacted).unwrap_or_else(|_| redacted.to_string());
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
        // 仅有 placeholder、无可见 Label：补 a11y 名称，沿用 placeholder 文案。
        reason_entry.update_property(&[gtk4::accessible::Property::Label("拒绝理由（可选）")]);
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

        toolbar.set_content(Some(&root));
        dialog.set_child(Some(&toolbar));

        let approval_id = approval.approval_id.clone();
        {
            let store = self.ctx.store.clone();
            let runtime = self.ctx.runtime.handle().clone();
            let dialog = dialog.clone();
            let approval_id = approval_id.clone();
            let reason_entry = reason_entry.clone();
            deny_button.connect_clicked(move |_| {
                let reason = reason_entry.text().trim().to_string();
                dialog.force_close();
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
                dialog.force_close();
                let store = store.clone();
                let approval_id = approval_id.clone();
                runtime.spawn(async move {
                    store.approve(&approval_id, true, &reason).await;
                });
            });
        }

        self.approval_dialog
            .replace(Some((approval_id, dialog.clone())));
        dialog.present(Some(&self.window));
    }

    fn open_question_dialog(&self, pending: PendingQuestion) {
        if let Some((id, dialog)) = self.question_dialog.borrow().as_ref() {
            if id == &pending.question_id {
                dialog.present(Some(&self.window));
                return;
            }
        }
        if let Some((_, dialog)) = self.question_dialog.borrow_mut().take() {
            dialog.close();
        }
        let dialog = libadwaita::Dialog::new();
        dialog.set_title("需要确认");
        dialog.set_content_width(600);
        dialog.set_content_height(480);
        dialog.set_can_close(false);

        let toolbar = libadwaita::ToolbarView::new();
        let header = libadwaita::HeaderBar::new();
        header.set_show_end_title_buttons(false);
        toolbar.add_top_bar(&header);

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

        toolbar.set_content(Some(&root));
        dialog.set_child(Some(&toolbar));

        let widgets = Rc::new(widgets);
        let question_id = pending.question_id.clone();
        {
            let store = self.ctx.store.clone();
            let runtime = self.ctx.runtime.handle().clone();
            let dialog = dialog.clone();
            let question_id = question_id.clone();
            skip_button.connect_clicked(move |_| {
                dialog.force_close();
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
                dialog.force_close();
                let store = store.clone();
                let question_id = question_id.clone();
                runtime.spawn(async move {
                    store.answer(&question_id, answers, false).await;
                });
            });
        }

        self.question_dialog
            .replace(Some((question_id, dialog.clone())));
        dialog.present(Some(&self.window));
    }
}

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

fn clear_box(container: &gtk4::Box) {
    while let Some(child) = container.first_child() {
        container.remove(&child);
    }
}

/// 侧栏与命令面板共用的「待处理 / 运行中」会话 id 集合：
/// 待处理 = 有审批 / 提问挂着的会话；运行中 = 当前流式的会话。
fn pending_and_running_ids(ctx: &AppContext) -> (HashSet<String>, HashSet<String>) {
    let mut pending_ids: HashSet<String> = HashSet::new();
    for approval in ctx.store.approvals() {
        if let Some(session_id) = approval.session_id {
            pending_ids.insert(session_id);
        }
    }
    for question in ctx.store.questions() {
        if !question.session_id.is_empty() {
            pending_ids.insert(question.session_id);
        }
    }
    let mut running_ids: HashSet<String> = HashSet::new();
    if ctx.store.is_streaming() {
        if let Some(active_id) = ctx.store.active_session_id() {
            running_ids.insert(active_id);
        }
    }
    (pending_ids, running_ids)
}

/// `reminders/list` 的查询参数：只拉当前案件的期限（服务端已给 `due_at`，客户端不推算规则）。
fn reminders_list_query(case_id: i64) -> Vec<(&'static str, String)> {
    vec![("case_id", case_id.to_string())]
}

/// 期限胶囊文案：分桶标题 + 倒计时（例：「3 日内 · 剩 3 天」）。只读，不改期限语义。
fn deadline_chip_text(deadline: &CaseDeadline) -> String {
    format!(
        "{} · {}",
        deadline.bucket.title(),
        deadline.countdown_text
    )
}

/// 期限配色 → 主题 CSS 类：红色只给已逾期 / 3 日内法定期限（`tone-error`），
/// 开庭蓝与琥珀共用 `tone-warn`（主题里没有蓝色语义类），其余中性 `tone-muted`。
fn deadline_tone_class(tone: CaseDeadlineTone) -> &'static str {
    match tone {
        CaseDeadlineTone::Red => "tone-error",
        CaseDeadlineTone::Blue | CaseDeadlineTone::Amber => "tone-warn",
        CaseDeadlineTone::Neutral => "tone-muted",
    }
}

/// 超过胶囊上限时的溢出提示（对齐 Apple 的「另有 N 条」）；不溢出返回 `None`。
fn deadline_overflow_text(total: usize) -> Option<String> {
    if total <= DEADLINE_CHIP_LIMIT {
        return None;
    }
    Some(format!("另有 {} 条，去 Web 查看", total - DEADLINE_CHIP_LIMIT))
}

/// 期限指纹：id + 分桶 + 倒计时，用来避免同一批期限重复重建胶囊。
fn deadline_strip_signature(deadlines: &[CaseDeadline]) -> String {
    deadlines
        .iter()
        .map(|deadline| {
            format!(
                "{}:{}:{}",
                deadline.id,
                deadline.bucket.raw_value(),
                deadline.countdown_text
            )
        })
        .collect::<Vec<_>>()
        .join("|")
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

// MARK: - 按需多答（纯值）

/// 后端清单 → 多栏目录。权限不在这里另设（`BackendOption::available` 已表达可用性）；
/// 单答默认后端仍走既有单栏逻辑，所以目录不声明默认 kind。
fn lane_catalog(backends: Vec<BackendOption>) -> MultiLaneCatalog {
    MultiLaneCatalog::new(backends, None, None)
}

/// 状态里的栏位选择 → core 的选择模型（默认后端不在这里填：单栏走既有路径）。
fn lane_selection(lanes: &[LaneChoice]) -> MultiLaneSelection {
    MultiLaneSelection::new(
        lanes
            .iter()
            .map(|(kind, model, thinking)| {
                MultiLaneChoice::new(kind, model.as_deref(), thinking.as_deref())
            })
            .collect(),
        None,
    )
}

/// core 的选择模型 → 状态里的栏位（只留 kind / 模型 / 思考档位三个值）。
fn lane_choices(selection: &MultiLaneSelection) -> Vec<LaneChoice> {
    selection
        .lanes
        .iter()
        .map(|lane| {
            (
                lane.kind.clone(),
                lane.model.clone(),
                lane.thinking_level.clone(),
            )
        })
        .collect()
}

/// 选择器勾选/取消一栏：上限是选择器开放的 1–3 栏（`MultiLaneSelection::PICKER_LANE_RANGE`），
/// 达到上限或 kind 非法时返回展示给用户的原因，不静默截断。
fn toggle_lane_choice(lanes: &mut Vec<LaneChoice>, kind: &str) -> Option<String> {
    let limit = MultiLaneSelection::PICKER_LANE_RANGE.1;
    let key = kind.trim();
    let already = lanes.iter().any(|(selected, _, _)| selected == key);
    if !already && lanes.len() >= limit {
        return Some(format!("最多同时选择 {limit} 栏回答"));
    }
    let mut selection = lane_selection(lanes);
    match selection.toggle(key) {
        MultiLaneEditResult::Rejected(issues) => Some(
            issues
                .first()
                .map(|issue| issue.message())
                .unwrap_or_else(|| "这一栏无法选择".to_string()),
        ),
        _ => {
            *lanes = lane_choices(&selection);
            None
        }
    }
}

/// 发送前把显式栏位解析成实际参与方：空选择返回 `Ok(None)`（调用方回落既有单栏逻辑）；
/// 有阻塞问题返回 `Err(原因)`（发前拦截，不发送）。
fn resolve_lane_specs(
    lanes: &[LaneChoice],
    catalog: &MultiLaneCatalog,
    has_materials: bool,
) -> Result<Option<Vec<AgentSpec>>, String> {
    if lanes.is_empty() {
        return Ok(None);
    }
    let resolution = lane_selection(lanes).resolve(catalog, has_materials);
    match resolution.plan {
        Some(plan) => Ok(Some(plan.specs())),
        None => Err(resolution
            .blocking_message()
            .unwrap_or_else(|| "当前无法发送，请稍后重试".to_string())),
    }
}

/// 会话栏徐标文案：`多栏：Claude、GPT`（后端 label 优先，缺 label 用 kind）；没选栏返回 `None`。
fn lane_chip_text(lanes: &[LaneChoice], catalog: &MultiLaneCatalog) -> Option<String> {
    if lanes.is_empty() {
        return None;
    }
    let names: Vec<String> = lanes
        .iter()
        .map(|(kind, _, _)| {
            catalog
                .backend(kind)
                .map(|backend| backend.label.clone())
                .filter(|label| !label.is_empty())
                .unwrap_or_else(|| kind.clone())
        })
        .collect();
    Some(format!("多栏：{}", names.join("、")))
}

/// 快捷卡的下一步（对齐 Apple `QuickPromptAction` + `CopilotStore.quickPrompt`，UX-251/251b）：
/// 返回 `(填入后的正文, 是否只预填不发送)`。`current_text` 必须是**输入框真值**（不是 1.5s
/// 去抖后才落进 store 的草稿文本），否则会吞掉用户刚打的字（review/UX-251 中-1）。
fn quick_prompt_plan(
    current_text: &str,
    has_materials: bool,
    background: bool,
    prompt: &str,
) -> (String, bool) {
    let prefill_only = !current_text.is_empty() || has_materials || background;
    let next = if current_text.is_empty() {
        prompt.to_string()
    } else {
        format!("{current_text}\n{prompt}")
    };
    (next, prefill_only)
}

#[cfg(test)]
mod tests {
    use super::{
        deadline_chip_text, deadline_overflow_text, deadline_strip_signature,
        deadline_tone_class, lane_catalog, lane_choices, lane_chip_text, lane_selection,
        quick_prompt_plan, reminders_list_query, resolve_lane_specs, toggle_lane_choice,
        LaneChoice, DEADLINE_CHIP_LIMIT,
    };
    use fachuan_core::case_deadline::{
        CaseDeadline, CaseDeadlineBucket, CaseDeadlineBuilder, CaseDeadlineTone,
    };
    use fachuan_core::BackendOption;

    fn backend(kind: &str, label: &str) -> BackendOption {
        BackendOption {
            kind: kind.to_string(),
            label: label.to_string(),
            available: true,
            ..BackendOption::default()
        }
    }

    fn catalog() -> fachuan_core::multi_lane::MultiLaneCatalog {
        let mut down = backend("down", "下线后端");
        down.available = false;
        down.reason = "维护中".to_string();
        lane_catalog(vec![
            backend("claude", "Claude"),
            backend("gpt", "GPT"),
            backend("gemini", "Gemini"),
            backend("qoder", "Qoder"),
            down,
        ])
    }

    fn kinds(lanes: &[LaneChoice]) -> Vec<&str> {
        lanes.iter().map(|(kind, _, _)| kind.as_str()).collect()
    }

    /// 选择器勾选/取消：上限 3 栏（超限只提示不改状态）、取消是移除而不是新增、空白拒绝。
    #[test]
    fn lane_toggle_enforces_picker_limit_and_unselects() {
        let mut lanes: Vec<LaneChoice> = Vec::new();
        assert!(toggle_lane_choice(&mut lanes, "claude").is_none());
        assert!(toggle_lane_choice(&mut lanes, "gpt").is_none());
        assert!(toggle_lane_choice(&mut lanes, "gemini").is_none());
        assert_eq!(kinds(&lanes), vec!["claude", "gpt", "gemini"]);

        let notice = toggle_lane_choice(&mut lanes, "qoder").expect("第四栏被拦截");
        assert_eq!(notice, "最多同时选择 3 栏回答");
        assert_eq!(lanes.len(), 3, "拦截后不静默截断、也不新增");

        // 已选中的栏可以正常取消（不受上限影响）。
        assert!(toggle_lane_choice(&mut lanes, "gpt").is_none());
        assert_eq!(kinds(&lanes), vec!["claude", "gemini"]);
        // kind 去空白后判重：重复勾选是取消。
        assert!(toggle_lane_choice(&mut lanes, " claude ").is_none());
        assert_eq!(kinds(&lanes), vec!["gemini"]);
        // 空白 kind 拒绝并给出原因。
        assert_eq!(
            toggle_lane_choice(&mut lanes, "   "),
            Some("未选择后端".to_string())
        );
        assert_eq!(kinds(&lanes), vec!["gemini"]);
    }

    /// 状态 ↔ core 选择模型往返不丢模型与思考档位（切后端时它们必须原样保留）。
    #[test]
    fn lane_selection_roundtrip_preserves_model_and_thinking() {
        let lanes: Vec<LaneChoice> = vec![
            (
                "claude".to_string(),
                Some("m1".to_string()),
                Some("high".to_string()),
            ),
            ("gpt".to_string(), None, None),
        ];
        let selection = lane_selection(&lanes);
        assert_eq!(selection.lanes.len(), 2);
        assert!(selection.is_multi());
        assert_eq!(lane_choices(&selection), lanes);
        assert!(lane_selection(&[]).lanes.is_empty());
    }

    /// 发前解析：空选择回落单栏（`Ok(None)`）；选栏则产出实际参与方；不可用后端发前拦截。
    #[test]
    fn resolve_lane_specs_maps_selection_and_blocks_bad_lane() {
        let catalog = catalog();
        assert_eq!(resolve_lane_specs(&[], &catalog, false), Ok(None), "空选择回落单栏");

        let lanes: Vec<LaneChoice> = vec![
            (
                "claude".to_string(),
                Some("m1".to_string()),
                Some("high".to_string()),
            ),
            ("gpt".to_string(), None, None),
        ];
        let specs = resolve_lane_specs(&lanes, &catalog, true)
            .expect("能发")
            .expect("有计划");
        assert_eq!(specs.len(), 2);
        assert_eq!(specs[0].kind, "claude");
        assert_eq!(specs[0].model.as_deref(), Some("m1"));
        assert_eq!(specs[0].thinking_level.as_deref(), Some("high"));
        assert_eq!(specs[1].kind, "gpt");
        assert_eq!(specs[1].model, None);

        // 一栏也可以：1 栏 = 单答该后端（不叫多答，但同样走显式选择）。
        let single: Vec<LaneChoice> = vec![("gemini".to_string(), None, None)];
        let specs = resolve_lane_specs(&single, &catalog, false)
            .expect("能发")
            .expect("有计划");
        assert_eq!(specs.len(), 1);
        assert_eq!(specs[0].kind, "gemini");

        // 不可用 / 不在清单里的后端：发前拦截并给出原因（不静默换成别的后端）。
        let down: Vec<LaneChoice> = vec![("down".to_string(), None, None)];
        assert_eq!(
            resolve_lane_specs(&down, &catalog, false),
            Err("down 当前不可用：维护中".to_string())
        );
        let ghost: Vec<LaneChoice> = vec![("ghost".to_string(), None, None)];
        assert_eq!(
            resolve_lane_specs(&ghost, &catalog, false),
            Err("后端清单中没有 ghost".to_string())
        );
    }

    /// 会话栏徐标：列出已选后端的 label（缺 label 用 kind），没选栏就整段隐藏。
    #[test]
    fn lane_chip_text_lists_selected_backend_labels() {
        let catalog = catalog();
        assert_eq!(lane_chip_text(&[], &catalog), None);
        let lanes: Vec<LaneChoice> = vec![
            ("claude".to_string(), None, None),
            ("gpt".to_string(), None, None),
        ];
        assert_eq!(lane_chip_text(&lanes, &catalog).as_deref(), Some("多栏：Claude、GPT"));
        // 清单里没有的 kind（如后端已下线）：原样用 kind，不丢栏。
        let orphan: Vec<LaneChoice> = vec![("gone".to_string(), None, None)];
        assert_eq!(lane_chip_text(&orphan, &catalog).as_deref(), Some("多栏：gone"));
    }

    fn deadline(id: i64, days_left: i32, tone: CaseDeadlineTone) -> CaseDeadline {
        CaseDeadline {
            id,
            content: format!("样例期限 {id}"),
            reminder_type: "evidence_deadline".to_string(),
            type_label: "举证到期日".to_string(),
            due_at_unix: 0,
            days_left,
            bucket: CaseDeadlineBucket::Within3,
            tone,
            countdown_text: CaseDeadlineBuilder::countdown_text(days_left),
        }
    }

    /// 胶囊文案 = 分桶标题 + 倒计时；倒计时口径完全来自 `CaseDeadlineBuilder`。
    #[test]
    fn deadline_chip_text_uses_bucket_title_and_countdown() {
        assert_eq!(
            deadline_chip_text(&deadline(1, 0, CaseDeadlineTone::Red)),
            "3 日内 · 今天到期"
        );
        assert_eq!(
            deadline_chip_text(&deadline(2, -2, CaseDeadlineTone::Red)),
            "3 日内 · 逾期 2 天"
        );
        let later = CaseDeadline {
            bucket: CaseDeadlineBucket::Later,
            ..deadline(3, 8, CaseDeadlineTone::Neutral)
        };
        assert_eq!(deadline_chip_text(&later), "之后 · 剩 8 天");
    }

    /// 红色纪律：只有 Red 用 `tone-error`；开庭蓝 / 琥珀用 `tone-warn`；其余 `tone-muted`。
    #[test]
    fn deadline_tone_class_maps_red_before_warn_and_muted() {
        assert_eq!(deadline_tone_class(CaseDeadlineTone::Red), "tone-error");
        assert_eq!(deadline_tone_class(CaseDeadlineTone::Blue), "tone-warn");
        assert_eq!(deadline_tone_class(CaseDeadlineTone::Amber), "tone-warn");
        assert_eq!(deadline_tone_class(CaseDeadlineTone::Neutral), "tone-muted");
    }

    /// 胶囊上限 3 条：超过才出「另有 N 条」提示，恰好 3 条不提示。
    #[test]
    fn deadline_overflow_text_only_appears_past_the_chip_limit() {
        assert_eq!(deadline_overflow_text(0), None);
        assert_eq!(deadline_overflow_text(DEADLINE_CHIP_LIMIT), None);
        assert_eq!(
            deadline_overflow_text(DEADLINE_CHIP_LIMIT + 2),
            Some("另有 2 条，去 Web 查看".to_string())
        );
    }

    /// 指纹只跟期限内容走：同批不重建，倒计时变了才重建。
    #[test]
    fn deadline_strip_signature_changes_only_when_deadlines_change() {
        let first = vec![deadline(1, 2, CaseDeadlineTone::Red)];
        let second = vec![deadline(1, 3, CaseDeadlineTone::Red)];
        assert_eq!(
            deadline_strip_signature(&first),
            deadline_strip_signature(&first.clone())
        );
        assert_ne!(
            deadline_strip_signature(&first),
            deadline_strip_signature(&second)
        );
        assert!(deadline_strip_signature(&[]).is_empty());
    }

    /// 拉取参数：只带 case_id，不拉全量提醒（避免把别的案子期限摆到本案条上）。
    #[test]
    fn reminders_list_query_is_scoped_to_one_case() {
        assert_eq!(
            reminders_list_query(42),
            vec![("case_id", "42".to_string())]
        );
    }

    /// 空稿 + 无材料 + 非后台 → 直接发送；其余一律只预填（对齐 Apple quickPrompt）。
    #[test]
    fn quick_prompt_plan_matches_apple_semantics() {
        // 1) 完全空白：填入 prompt 并发送。
        assert_eq!(
            quick_prompt_plan("", false, false, "今天要跟进什么？"),
            ("今天要跟进什么？".to_string(), false)
        );
        // 2) 已有文字（哪怕 store 还没同步）：只预填，追加到尾部，保留原文。
        assert_eq!(
            quick_prompt_plan("帮我看看合同", false, false, "整理时间线"),
            ("帮我看看合同\n整理时间线".to_string(), true)
        );
        // 3) 只有附件/引用（正文空）：只预填，正文只填 prompt。
        assert_eq!(
            quick_prompt_plan("", true, false, "核对证据缺口"),
            ("核对证据缺口".to_string(), true)
        );
        // 4) 后台模式：即使空白也只预填，不自动发送。
        assert_eq!(
            quick_prompt_plan("", false, true, "到期期限"),
            ("到期期限".to_string(), true)
        );
        // 5) 已有文字 + 后台：追加并预填。
        assert_eq!(
            quick_prompt_plan("已有草稿", false, true, "p"),
            ("已有草稿\np".to_string(), true)
        );
    }
}
