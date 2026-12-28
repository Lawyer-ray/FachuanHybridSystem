//! 全局命令面板（Ctrl+P）：代码绘制的 `AdwDialog` + 纯值组装/排序。
//!
//! 对齐 Apple `FachuanKitUI/SessionCommandPaletteView.swift` 与
//! `SessionCommandPaletteView+Omnibar.swift`：纯值部分（分组、拼音打分、命中高亮）全部来自
//! core 的 [`fachuan_core::command_palette`]，这里只做「把 store 快照组装成面板条目」与 GTK 视图。
//!
//! 分组映射：`OmnibarGroupKind` 的 6 档里没有「待处理」档，且它的 `ALL` 固定顺序排不出
//! 「最近会话」在首位的展示顺序，所以这里只把 `OmnibarGroupKind` 当**打分桶键**用
//! （最近会话 → `SessionSearch`、案件与合同 → `ScopeSwitch`、待处理与运行中 → `CaseFiles`、
//! 动作 → `QuickActions`），展示顺序与中文标题由本模块的 [`SECTION_ORDER`] 决定；
//! 不要把它读成对 `group.title()` 语义的引用。
//!
//! 动作只做导航/发起（新建会话、开面板），不执行审批 / 删除 / 写回。

use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::rc::Rc;

use fachuan_core::command_palette::{OmnibarGroupKind, OmnibarItem, OmnibarRanker, OmnibarSnapshot};
use fachuan_core::session_filter::{SessionCommandAction, SessionFilter};
use fachuan_core::session_find::SessionFindNavigation;
use fachuan_core::{AgentSession, ScopeOption, SessionScope};
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use libadwaita::prelude::*;

use crate::parity;

/// 条目 id 前缀：`session:` 最近会话、`active:` 待处理与运行中、`scope:` 归属、`action:` 动作。
pub const SESSION_PREFIX: &str = "session:";
pub const ACTIVE_PREFIX: &str = "active:";
pub const SCOPE_PREFIX: &str = "scope:";
pub const ACTION_PREFIX: &str = "action:";

/// 面板展示的四个分组（顺序即渲染顺序）：最近会话 / 案件与合同 / 待处理与运行中 / 动作。
pub const SECTION_ORDER: [(OmnibarGroupKind, &str); 4] = [
    (OmnibarGroupKind::SessionSearch, "最近会话"),
    (OmnibarGroupKind::ScopeSwitch, "案件与合同"),
    (OmnibarGroupKind::CaseFiles, "待处理与运行中"),
    (OmnibarGroupKind::QuickActions, "动作"),
];

/// 面板输入：全部来自 store / `BotState` 的快照，组装期不发请求。
#[derive(Debug, Clone, Default)]
pub struct PaletteInputs {
    pub sessions: Vec<AgentSession>,
    pub scope_options: Vec<ScopeOption>,
    pub selected_scope: SessionScope,
    pub pending_session_ids: HashSet<String>,
    pub running_session_ids: HashSet<String>,
}

/// 面板动作：只做导航/发起。前三条与 core `SessionCommandAction` 同名同文案（单一真源）。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum PaletteAction {
    NewSessionInScope,
    OpenTaskCenter,
    OpenMaterials,
    OpenSettings,
    ShowShortcuts,
}

impl PaletteAction {
    pub const ALL: [PaletteAction; 5] = [
        PaletteAction::NewSessionInScope,
        PaletteAction::OpenTaskCenter,
        PaletteAction::OpenMaterials,
        PaletteAction::OpenSettings,
        PaletteAction::ShowShortcuts,
    ];

    pub fn raw_value(&self) -> &'static str {
        match self {
            PaletteAction::NewSessionInScope => "new-session",
            PaletteAction::OpenTaskCenter => "task-center",
            PaletteAction::OpenMaterials => "materials",
            PaletteAction::OpenSettings => "settings",
            PaletteAction::ShowShortcuts => "shortcuts",
        }
    }

    pub fn from_raw_value(raw: &str) -> Option<PaletteAction> {
        PaletteAction::ALL
            .into_iter()
            .find(|action| action.raw_value() == raw)
    }

    pub fn title(&self) -> &'static str {
        match self {
            PaletteAction::NewSessionInScope => SessionCommandAction::NewSessionInScope.title(),
            PaletteAction::OpenTaskCenter => SessionCommandAction::OpenTaskCenter.title(),
            PaletteAction::OpenMaterials => SessionCommandAction::OpenMaterials.title(),
            PaletteAction::OpenSettings => "打开设置",
            PaletteAction::ShowShortcuts => "显示快捷键",
        }
    }

    pub fn subtitle(&self) -> &'static str {
        match self {
            PaletteAction::NewSessionInScope => SessionCommandAction::NewSessionInScope.subtitle(),
            PaletteAction::OpenTaskCenter => SessionCommandAction::OpenTaskCenter.subtitle(),
            PaletteAction::OpenMaterials => SessionCommandAction::OpenMaterials.subtitle(),
            PaletteAction::OpenSettings => "调整服务器地址与界面字号",
            PaletteAction::ShowShortcuts => "查看全部窗口级快捷键",
        }
    }

    pub fn system_image(&self) -> &'static str {
        match self {
            PaletteAction::NewSessionInScope => {
                SessionCommandAction::NewSessionInScope.system_image()
            }
            PaletteAction::OpenTaskCenter => SessionCommandAction::OpenTaskCenter.system_image(),
            PaletteAction::OpenMaterials => SessionCommandAction::OpenMaterials.system_image(),
            PaletteAction::OpenSettings => "emblem-system",
            PaletteAction::ShowShortcuts => "input-keyboard",
        }
    }

    /// 与 `actions::ACCELS` 一致的键位提示；无窗口级键位的动作返回 `None`。
    pub fn shortcut_hint(&self) -> Option<&'static str> {
        match self {
            PaletteAction::NewSessionInScope => Some("Ctrl + N"),
            PaletteAction::OpenSettings => Some("Ctrl + ,"),
            PaletteAction::ShowShortcuts => Some("F1"),
            PaletteAction::OpenTaskCenter | PaletteAction::OpenMaterials => None,
        }
    }
}

/// 选中一条面板条目后的去向。
#[derive(Debug, Clone, PartialEq)]
pub enum PaletteTarget {
    Session(String),
    Scope(ScopeOption),
    Action(PaletteAction),
}

#[derive(Debug, Clone, PartialEq)]
pub struct PaletteSection {
    pub group: OmnibarGroupKind,
    pub title: &'static str,
    pub items: Vec<OmnibarItem>,
}

/// 把 store 快照组装成面板条目（不含排序与截断，那是 [`rank_sections`] 的事）。
pub fn build_items(inputs: &PaletteInputs) -> Vec<OmnibarItem> {
    let mut items: Vec<OmnibarItem> = Vec::new();

    // 最近会话：按 updated_at 倒序，与侧栏「最近」同口径。
    let mut sessions: Vec<&AgentSession> = inputs
        .sessions
        .iter()
        .filter(|session| !session.session_id.is_empty())
        .collect();
    sessions.sort_by(|lhs, rhs| rhs.updated_at.cmp(&lhs.updated_at));
    for session in &sessions {
        items.push(
            OmnibarItem::new(
                &format!("{SESSION_PREFIX}{}", session.session_id),
                &parity::display_title(session),
                OmnibarGroupKind::SessionSearch,
            )
            .with_subtitle(&parity::scope_subtitle(session))
            .with_system_image("bubble.left"),
        );
    }

    // 案件与合同（只收能解析成归属的选项，与 Apple `commandSections` 同门槛）。
    let mut scope_options: Vec<&ScopeOption> = inputs
        .scope_options
        .iter()
        .filter(|option| parity::scope_from_option(option).is_some())
        .collect();
    scope_options.sort_by(|lhs, rhs| {
        lhs.name
            .to_lowercase()
            .cmp(&rhs.name.to_lowercase())
            .then_with(|| lhs.id.cmp(&rhs.id))
    });
    for option in scope_options {
        let kind_label = if option.kind == "case" { "案件" } else { "合同" };
        items.push(
            OmnibarItem::new(
                &format!("{SCOPE_PREFIX}{}", option.id),
                &option.name,
                OmnibarGroupKind::ScopeSwitch,
            )
            .with_subtitle(&format!("{kind_label} · 新建会话"))
            .with_system_image("folder"),
        );
    }

    // 待处理与运行中：优先「待处理」（等待审批 / 输入），运行中不重复占位。
    for session in &sessions {
        let pending = SessionFilter::is_pending(session, &inputs.pending_session_ids);
        let running =
            SessionFilter::is_running(session, &inputs.running_session_ids) && !pending;
        if !pending && !running {
            continue;
        }
        let status = if pending { "待处理" } else { "运行中" };
        items.push(
            OmnibarItem::new(
                &format!("{ACTIVE_PREFIX}{}", session.session_id),
                &parity::display_title(session),
                OmnibarGroupKind::CaseFiles,
            )
            .with_subtitle(&format!("{status} · {}", parity::scope_subtitle(session)))
            .with_system_image("bell.badge"),
        );
    }

    // 动作：新建本案会话的副标题带上当前归属，避免律师在别的案子里误按。
    let scope_label = parity::scope_label(&inputs.selected_scope);
    for action in PaletteAction::ALL {
        let subtitle = if action == PaletteAction::NewSessionInScope {
            format!("在「{scope_label}」下新建会话")
        } else {
            action.subtitle().to_string()
        };
        let mut item = OmnibarItem::new(
            &format!("{ACTION_PREFIX}{}", action.raw_value()),
            action.title(),
            OmnibarGroupKind::QuickActions,
        )
        .with_subtitle(&subtitle)
        .with_system_image(action.system_image());
        if let Some(hint) = action.shortcut_hint() {
            item = item.with_shortcut_hint(hint);
        }
        items.push(item);
    }

    items
}

/// 组装 + 排序：拼音打分与每组截断都由 core 的
/// [`OmnibarRanker::rank_snapshot`]（内部构造 `PinyinMatcher`，全拼 / 首字母 / 子序列）负责，
/// 这里只按 [`SECTION_ORDER`] 重排并补上中文分组标题。
pub fn rank_sections(inputs: &PaletteInputs, query: &str) -> Vec<PaletteSection> {
    let snapshot = OmnibarSnapshot::from_items(build_items(inputs));
    let ranked = OmnibarRanker::rank_snapshot(
        &snapshot,
        query,
        OmnibarRanker::DEFAULT_LIMIT_PER_GROUP,
    );
    SECTION_ORDER
        .iter()
        .filter_map(|(group, title)| {
            let items = ranked
                .iter()
                .find(|section| section.group == *group)?
                .items
                .clone();
            if items.is_empty() {
                None
            } else {
                Some(PaletteSection {
                    group: *group,
                    title,
                    items,
                })
            }
        })
        .collect()
}

/// 选中条目 → 去向（纯值）：`session:` / `active:` 都能定位到会话，`scope:` 回到原 `ScopeOption`。
pub fn dispatch_item(inputs: &PaletteInputs, item: &OmnibarItem) -> Option<PaletteTarget> {
    if let Some(session_id) = item
        .id
        .strip_prefix(SESSION_PREFIX)
        .or_else(|| item.id.strip_prefix(ACTIVE_PREFIX))
    {
        if session_id.is_empty() {
            return None;
        }
        return Some(PaletteTarget::Session(session_id.to_string()));
    }
    if let Some(scope_id) = item.id.strip_prefix(SCOPE_PREFIX) {
        let option = inputs
            .scope_options
            .iter()
            .find(|option| option.id == scope_id)?;
        return Some(PaletteTarget::Scope(option.clone()));
    }
    if let Some(raw) = item.id.strip_prefix(ACTION_PREFIX) {
        return PaletteAction::from_raw_value(raw).map(PaletteTarget::Action);
    }
    None
}

/// 行标题的 Pango 标记：命中区间套 `<b>`，其余文本按 Pango 规则转义。
/// 拼音首字母命中不做字符级高亮（与 Apple `highlightRanges` 同口径）。
pub fn title_markup(title: &str, query: &str) -> String {
    let ranges = OmnibarRanker::highlight_ranges(title, query);
    let characters: Vec<char> = title.chars().collect();
    if ranges.is_empty() {
        return glib::markup_escape_text(title).to_string();
    }
    let mut out = String::new();
    let mut cursor = 0usize;
    for (start, end) in ranges {
        let start = start.min(characters.len());
        let end = end.min(characters.len());
        if start > cursor {
            let plain: String = characters[cursor..start].iter().collect();
            out.push_str(&glib::markup_escape_text(&plain));
        }
        if end > start {
            let matched: String = characters[start..end].iter().collect();
            out.push_str("<b>");
            out.push_str(&glib::markup_escape_text(&matched));
            out.push_str("</b>");
        }
        cursor = end.max(cursor);
    }
    if cursor < characters.len() {
        let tail: String = characters[cursor..].iter().collect();
        out.push_str(&glib::markup_escape_text(&tail));
    }
    out
}

// MARK: - AdwDialog 视图

/// 面板三个回调：会话 → 选中该会话；归属 → 在该归属下新建草稿；动作 → 执行导航/设置。
pub struct PaletteCallbacks {
    pub on_select_session: Rc<dyn Fn(String)>,
    pub on_pick_scope: Rc<dyn Fn(ScopeOption)>,
    pub on_action: Rc<dyn Fn(PaletteAction)>,
}

/// 打开命令面板（模态 `AdwDialog`，代码绘制、无 `.ui` 文件）。
/// ↑ / ↓ 移动、Enter 打开、Esc 关闭；没有匹配时显示空态文案而不是空白面板。
pub fn open_command_palette(
    window: &libadwaita::ApplicationWindow,
    inputs: PaletteInputs,
    callbacks: Rc<PaletteCallbacks>,
) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("命令面板");
    dialog.set_content_width(560);
    dialog.set_content_height(520);

    let root = gtk4::Box::new(Orientation::Vertical, 8);
    root.set_margin_top(10);
    root.set_margin_bottom(10);
    root.set_margin_start(10);
    root.set_margin_end(10);

    let entry = gtk4::SearchEntry::new();
    entry.set_placeholder_text(Some("搜索会话、案件合同或动作（支持拼音首字母）"));
    entry.update_property(&[gtk4::accessible::Property::Label("命令面板搜索")]);
    root.append(&entry);

    let list_box = gtk4::Box::new(Orientation::Vertical, 2);
    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_vexpand(true);
    scroll.set_child(Some(&list_box));
    root.append(&scroll);

    dialog.set_child(Some(&root));

    let items: Rc<RefCell<Vec<OmnibarItem>>> = Rc::new(RefCell::new(Vec::new()));
    let rows: Rc<RefCell<Vec<gtk4::Button>>> = Rc::new(RefCell::new(Vec::new()));
    let selected: Rc<Cell<usize>> = Rc::new(Cell::new(0));

    // 选中一行：关闭面板再回调（回调里可能弹别的对话框，先关干净）。
    let activate: Rc<dyn Fn(usize)> = {
        let items = items.clone();
        let inputs = inputs.clone();
        let callbacks = callbacks.clone();
        let dialog_weak = dialog.downgrade();
        Rc::new(move |index: usize| {
            let Some(item) = items.borrow().get(index).cloned() else {
                return;
            };
            let target = dispatch_item(&inputs, &item);
            if let Some(dialog) = dialog_weak.upgrade() {
                dialog.close();
            }
            match target {
                Some(PaletteTarget::Session(session_id)) => {
                    (callbacks.on_select_session)(session_id)
                }
                Some(PaletteTarget::Scope(option)) => (callbacks.on_pick_scope)(option),
                Some(PaletteTarget::Action(action)) => (callbacks.on_action)(action),
                None => {}
            }
        })
    };

    let apply_selection: Rc<dyn Fn(usize)> = {
        let rows = rows.clone();
        Rc::new(move |index: usize| {
            for (i, row) in rows.borrow().iter().enumerate() {
                if i == index {
                    row.add_css_class("suggested-action");
                } else {
                    row.remove_css_class("suggested-action");
                }
            }
        })
    };

    let step: Rc<dyn Fn(i32)> = {
        let items = items.clone();
        let selected = selected.clone();
        let apply_selection = apply_selection.clone();
        Rc::new(move |delta: i32| {
            let count = items.borrow().len();
            if count == 0 {
                return;
            }
            // 与会话内查找共用同一套边界钳制，空列表恒为 0。
            let next = SessionFindNavigation::stepped(selected.get() as i32, delta, count);
            selected.set(next);
            apply_selection(next);
        })
    };

    let rebuild: Rc<dyn Fn(&str)> = {
        let inputs = inputs.clone();
        let items = items.clone();
        let rows = rows.clone();
        let selected = selected.clone();
        let apply_selection = apply_selection.clone();
        let activate = activate.clone();
        Rc::new(move |query: &str| {
            while let Some(child) = list_box.first_child() {
                list_box.remove(&child);
            }
            rows.borrow_mut().clear();
            let mut flat: Vec<OmnibarItem> = Vec::new();
            for section in rank_sections(&inputs, query) {
                let header = gtk4::Label::new(Some(section.title));
                header.add_css_class("heading");
                header.set_xalign(0.0);
                header.set_margin_top(8);
                header.set_margin_start(4);
                list_box.append(&header);
                for item in section.items {
                    let index = flat.len();
                    let button = palette_row(&item, query);
                    {
                        let activate = activate.clone();
                        button.connect_clicked(move |_| activate(index));
                    }
                    list_box.append(&button);
                    rows.borrow_mut().push(button);
                    flat.push(item);
                }
            }
            if flat.is_empty() {
                let empty = gtk4::Label::new(Some("没有匹配的会话、案件或动作"));
                empty.add_css_class("dim-label");
                empty.set_margin_top(24);
                list_box.append(&empty);
            }
            *items.borrow_mut() = flat;
            selected.set(0);
            apply_selection(0);
        })
    };

    {
        let rebuild = rebuild.clone();
        entry.connect_search_changed(move |entry| rebuild(&entry.text()));
    }

    // 键盘：↑ / ↓ 移动、Enter 打开、Esc 关闭。放在 Capture 阶段，先于 `SearchEntry`
    // 自己的按键处理（否则 ↑↓ 会被输入框吃掉）。
    {
        let step = step.clone();
        let activate = activate.clone();
        let selected = selected.clone();
        let dialog_weak = dialog.downgrade();
        let controller = gtk4::EventControllerKey::new();
        controller.set_propagation_phase(gtk4::PropagationPhase::Capture);
        controller.connect_key_pressed(move |_, key, _, _| match key {
            gtk4::gdk::Key::Down | gtk4::gdk::Key::KP_Down => {
                step(1);
                glib::Propagation::Stop
            }
            gtk4::gdk::Key::Up | gtk4::gdk::Key::KP_Up => {
                step(-1);
                glib::Propagation::Stop
            }
            gtk4::gdk::Key::Return | gtk4::gdk::Key::KP_Enter => {
                activate(selected.get());
                glib::Propagation::Stop
            }
            gtk4::gdk::Key::Escape => {
                if let Some(dialog) = dialog_weak.upgrade() {
                    dialog.close();
                }
                glib::Propagation::Stop
            }
            _ => glib::Propagation::Proceed,
        });
        entry.add_controller(controller);
    }

    rebuild("");
    dialog.present(Some(window));
    entry.grab_focus();
}

/// 单行条目：标题（命中高亮）+ 副标题 + 键位提示。
fn palette_row(item: &OmnibarItem, query: &str) -> gtk4::Button {
    let button = gtk4::Button::new();
    button.add_css_class("flat");
    button.set_halign(Align::Fill);

    let row = gtk4::Box::new(Orientation::Horizontal, 8);
    row.set_margin_start(6);
    row.set_margin_end(6);

    let texts = gtk4::Box::new(Orientation::Vertical, 0);
    texts.set_hexpand(true);
    let title = gtk4::Label::new(None);
    title.set_markup(&title_markup(&item.title, query));
    title.set_xalign(0.0);
    title.set_ellipsize(gtk4::pango::EllipsizeMode::End);
    texts.append(&title);
    if !item.subtitle.is_empty() {
        let subtitle = gtk4::Label::new(Some(&item.subtitle));
        subtitle.add_css_class("dim-label");
        subtitle.set_xalign(0.0);
        subtitle.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        texts.append(&subtitle);
    }
    row.append(&texts);

    if !item.shortcut_hint.is_empty() {
        let hint = gtk4::Label::new(Some(&item.shortcut_hint));
        hint.add_css_class("dim-label");
        hint.set_valign(Align::Center);
        row.append(&hint);
    }

    button.set_child(Some(&row));
    button.update_property(&[gtk4::accessible::Property::Label(&item.accessibility_text())]);
    button
}

#[cfg(test)]
mod tests {
    use super::*;
    use fachuan_core::pinyin::{PinyinMatchCandidate, PinyinMatcher};

    fn session(id: &str, title: &str, updated_at: &str) -> AgentSession {
        AgentSession {
            session_id: id.to_string(),
            title: title.to_string(),
            updated_at: updated_at.to_string(),
            origin: Some("chat".to_string()),
            ..Default::default()
        }
    }

    fn scope_option(id: &str, kind: &str, name: &str) -> ScopeOption {
        ScopeOption {
            id: id.to_string(),
            kind: kind.to_string(),
            name: name.to_string(),
            contract_id: None,
            status: None,
        }
    }

    fn inputs() -> PaletteInputs {
        PaletteInputs {
            sessions: vec![
                session("s-1", "合同审查会话", "2024-05-02T10:00:00Z"),
                session("s-2", "证据清单核对", "2024-05-01T10:00:00Z"),
            ],
            scope_options: vec![
                scope_option("case:9", "case", "样例案件九号"),
                scope_option("contract:5", "contract", "样例合同五号"),
                scope_option("unknown:1", "unknown", "不可解析归属"),
            ],
            selected_scope: SessionScope::chat(),
            pending_session_ids: HashSet::new(),
            running_session_ids: HashSet::new(),
        }
    }

    fn section_titles(sections: &[PaletteSection]) -> Vec<&'static str> {
        sections.iter().map(|section| section.title).collect()
    }

    #[test]
    fn empty_query_lists_groups_in_apple_order() {
        // 没有任何待处理 / 运行中会话时，该分组完全不出现（不摆空标题）。
        let sections = rank_sections(&inputs(), "");
        assert_eq!(
            section_titles(&sections),
            vec!["最近会话", "案件与合同", "动作"]
        );
        // 四组齐备时展示顺序固定：最近会话 → 案件与合同 → 待处理与运行中 → 动作。
        let mut with_pending = inputs();
        with_pending.pending_session_ids.insert("s-1".to_string());
        assert_eq!(
            section_titles(&rank_sections(&with_pending, "")),
            vec!["最近会话", "案件与合同", "待处理与运行中", "动作"]
        );
        // 最近会话按 updated_at 倒序；归属按名称排序且剔除不可解析的选项。
        let recent = &sections[0].items;
        assert_eq!(recent.len(), 2);
        assert_eq!(recent[0].id, "session:s-1");
        assert_eq!(recent[0].title, "合同审查会话");
        let scopes = &sections[1].items;
        assert_eq!(scopes.len(), 2);
        assert_eq!(scopes[0].id, "scope:contract:5");
        assert_eq!(scopes[0].subtitle, "合同 · 新建会话");
        // 动作 5 条，与 `PaletteAction::ALL` 同序。
        let actions = &sections[2].items;
        assert_eq!(actions.len(), PaletteAction::ALL.len());
        assert_eq!(actions[0].title, "新建本案会话");
        // 没有待处理/运行中会话时该组整体不出现。
        assert!(sections
            .iter()
            .all(|section| section.group != OmnibarGroupKind::CaseFiles));
    }

    #[test]
    fn pending_and_running_sessions_land_in_their_own_group() {
        let mut inputs = inputs();
        inputs.pending_session_ids.insert("s-1".to_string());
        inputs.running_session_ids.insert("s-2".to_string());
        let sections = rank_sections(&inputs, "");
        let active = sections
            .iter()
            .find(|section| section.group == OmnibarGroupKind::CaseFiles)
            .expect("待处理与运行中分组");
        assert_eq!(active.title, "待处理与运行中");
        assert_eq!(active.items.len(), 2);
        assert_eq!(active.items[0].id, "active:s-1");
        assert!(active.items[0].subtitle.starts_with("待处理 · "));
        assert_eq!(active.items[1].id, "active:s-2");
        assert!(active.items[1].subtitle.starts_with("运行中 · "));

        // 待处理优先：同时挂着两个标记的会话只出现在待处理，不重复占位。
        let mut both = inputs.clone();
        both.running_session_ids.insert("s-1".to_string());
        let sections = rank_sections(&both, "");
        let active = sections
            .iter()
            .find(|section| section.group == OmnibarGroupKind::CaseFiles)
            .expect("待处理与运行中分组");
        assert_eq!(active.items.len(), 2);
        assert!(active.items[0].subtitle.starts_with("待处理 · "));
    }

    /// 拼音口径由 core 保证：面板按首字母/全拼搜到的会话，与直接构造
    /// `PinyinMatcher` 得到的结果一致（防止壳层另起一套匹配）。
    #[test]
    fn pinyin_initials_query_matches_core_pinyin_matcher() {
        let inputs = inputs();
        let sections = rank_sections(&inputs, "htsc");
        let ids: Vec<String> = sections
            .iter()
            .flat_map(|section| section.items.iter().map(|item| item.id.clone()))
            .collect();
        assert_eq!(ids, vec!["session:s-1".to_string()], "首字母 htsc 应命中合同审查会话");

        // 同一批候选直接喂给 core 的 PinyinMatcher：命中顺序一致。
        let candidates: Vec<PinyinMatchCandidate> = build_items(&inputs)
            .iter()
            .map(OmnibarItem::pinyin_candidate)
            .collect();
        let matcher = PinyinMatcher::new(&candidates);
        let direct: Vec<String> = matcher
            .search("htsc", candidates.len())
            .into_iter()
            .map(|result| result.id().to_string())
            .collect();
        assert_eq!(direct.first().map(String::as_str), Some("session:s-1"));

        // 全拼同样能命中，且无关查询返回空分组。
        let full = rank_sections(&inputs, "hetong");
        assert!(full
            .iter()
            .flat_map(|section| section.items.iter())
            .any(|item| item.id == "session:s-1"));
        assert!(rank_sections(&inputs, "zzzz").is_empty());
    }

    #[test]
    fn action_titles_match_core_command_actions_and_shortcut_hints_match_actions_accels() {
        assert_eq!(
            PaletteAction::NewSessionInScope.title(),
            SessionCommandAction::NewSessionInScope.title()
        );
        assert_eq!(
            PaletteAction::OpenTaskCenter.title(),
            SessionCommandAction::OpenTaskCenter.title()
        );
        assert_eq!(
            PaletteAction::OpenMaterials.title(),
            SessionCommandAction::OpenMaterials.title()
        );
        assert_eq!(PaletteAction::OpenSettings.title(), "打开设置");
        assert_eq!(PaletteAction::ShowShortcuts.title(), "显示快捷键");
        // 键位提示取 `actions::ACCELS` 里的同一套文本，不在面板另写一份。
        for action in PaletteAction::ALL {
            let Some(hint) = action.shortcut_hint() else {
                continue;
            };
            let tick = hint.replace(" + ", "");
            assert!(
                crate::actions::ACCELS
                    .iter()
                    .any(|accel| accel.keys.replace(" + ", "") == tick),
                "{:?} 的键位提示 {hint} 不在 ACCELS 里",
                action
            );
        }
        assert_eq!(
            PaletteAction::from_raw_value("settings"),
            Some(PaletteAction::OpenSettings)
        );
        assert_eq!(PaletteAction::from_raw_value("nope"), None);
    }

    #[test]
    fn dispatch_item_resolves_all_four_item_kinds() {
        let inputs = inputs();
        let item = |id: &str| OmnibarItem::new(id, "样例", OmnibarGroupKind::SessionSearch);

        assert_eq!(
            dispatch_item(&inputs, &item("session:s-1")),
            Some(PaletteTarget::Session("s-1".to_string()))
        );
        assert_eq!(
            dispatch_item(&inputs, &item("active:s-2")),
            Some(PaletteTarget::Session("s-2".to_string()))
        );
        assert_eq!(
            dispatch_item(&inputs, &item("scope:case:9")),
            Some(PaletteTarget::Scope(scope_option("case:9", "case", "样例案件九号")))
        );
        assert_eq!(
            dispatch_item(&inputs, &item("action:task-center")),
            Some(PaletteTarget::Action(PaletteAction::OpenTaskCenter))
        );
        // 空会话 id / 不存在的归属 / 未知动作都不产出去向。
        assert_eq!(dispatch_item(&inputs, &item("session:")), None);
        assert_eq!(dispatch_item(&inputs, &item("scope:case:404")), None);
        assert_eq!(dispatch_item(&inputs, &item("action:unknown")), None);
        assert_eq!(dispatch_item(&inputs, &item("misc")), None);
    }

    #[test]
    fn new_session_action_subtitle_names_the_current_scope() {
        let mut inputs = inputs();
        inputs.selected_scope = SessionScope {
            kind: fachuan_core::ScopeKind::Case,
            ref_id: Some(9),
            title: "样例案件九号".to_string(),
        };
        let sections = rank_sections(&inputs, "新建");
        let actions = sections
            .iter()
            .find(|section| section.group == OmnibarGroupKind::QuickActions)
            .expect("动作分组");
        assert_eq!(actions.items[0].id, "action:new-session");
        assert_eq!(actions.items[0].subtitle, "在「样例案件九号」下新建会话");
    }

    #[test]
    fn title_markup_bolds_matches_and_escapes_pango_markup() {
        assert_eq!(
            title_markup("合同审查会话", "合同"),
            "<b>合同</b>审查会话"
        );
        // 多个命中各自成段，大小写不敏感。
        assert_eq!(title_markup("abc ABC", "abc"), "<b>abc</b> <b>ABC</b>");
        // 查询为空或无命中时整段原样（但仍转义 Pango 保留字符）。
        assert_eq!(title_markup("合同审查会话", "  "), "合同审查会话");
        assert_eq!(title_markup("合同审查", "证据"), "合同审查");
        assert_eq!(title_markup("A&B <tag>", ""), "A&amp;B &lt;tag&gt;");
        assert_eq!(title_markup("<b>x</b> 合同", "合同"), "&lt;b&gt;x&lt;/b&gt; <b>合同</b>");
    }
}
