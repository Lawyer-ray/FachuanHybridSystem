//! Left session sidebar: new draft + scope selector, search entry, quick filter
//! chips with counts, grouped session tree (通用对话 / 项目→案件 / 后台任务),
//! archived section and the account footer.

use std::cell::{Cell, RefCell};
use std::collections::HashSet;
use std::rc::Rc;
use std::sync::Arc;

use fachuan_core::{AgentSession, ScopeOption, SessionScope};
use gtk4::prelude::*;
use gtk4::{Align, Orientation};

use crate::actions::SEARCH_KEY_SHORTCUTS;
use crate::app::{AppContext, ToastAction};
use crate::bot_tab::BotState;
use fachuan_core::session_tree::{SessionGroupNode};
use crate::parity::{self, QuickFilter};

const GROUP_PAGE_SIZE: usize = 8;

pub struct SidebarCallbacks {
    pub on_select_session: Rc<dyn Fn(String)>,
    pub on_new_draft: Rc<dyn Fn(SessionScope)>,
    pub on_changed: Rc<dyn Fn()>,
    pub on_logout: Rc<dyn Fn()>,
    pub on_rename: Rc<dyn Fn(AgentSession)>,
    pub on_delete: Rc<dyn Fn(AgentSession)>,
    pub on_toggle_pinned: Rc<dyn Fn(String)>,
    pub on_toggle_archived: Rc<dyn Fn(String)>,
}

pub struct SessionSidebar {
    pub root: gtk4::Box,
    ctx: Arc<AppContext>,
    state: Rc<RefCell<BotState>>,
    callbacks: SidebarCallbacks,
    search_entry: gtk4::SearchEntry,
    scope_button: gtk4::MenuButton,
    #[allow(dead_code)]
    new_button: gtk4::Button,
    chips_row: gtk4::Box,
    list_box: gtk4::Box,
    footer_label: gtk4::Label,
    updating_chips: Rc<Cell<bool>>,
    scope_fingerprint: RefCell<String>,
    list_fingerprint: RefCell<String>,
}

impl SessionSidebar {
    pub fn new(
        ctx: Arc<AppContext>,
        state: Rc<RefCell<BotState>>,
        callbacks: SidebarCallbacks,
    ) -> Self {
        let root = gtk4::Box::new(Orientation::Vertical, 6);
        root.add_css_class("sidebar-root");
        root.set_size_request(272, -1);
        root.set_margin_top(0);
        root.set_margin_bottom(0);

        // Top row: 新对话 + scope selector.
        let top_row = gtk4::Box::new(Orientation::Horizontal, 6);
        top_row.set_margin_top(8);
        top_row.set_margin_start(8);
        top_row.set_margin_end(8);

        let new_button = gtk4::Button::with_label("新对话");
        new_button.add_css_class("suggested-action");
        new_button.set_tooltip_text(Some("在当前归属下开始新对话（Ctrl+N）"));
        new_button.set_hexpand(true);
        {
            let state = state.clone();
            let on_new = callbacks.on_new_draft.clone();
            new_button.connect_clicked(move |_| {
                let scope = state.borrow().selected_scope.clone();
                on_new(scope);
            });
        }

        let scope_button = gtk4::MenuButton::new();
        scope_button.set_tooltip_text(Some("选择会话归属"));
        scope_button.add_css_class("flat");
        top_row.append(&new_button);
        top_row.append(&scope_button);
        root.append(&top_row);

        // Search entry.
        let search_entry = gtk4::SearchEntry::new();
        search_entry.set_placeholder_text(Some("搜索会话（Ctrl+K / Ctrl+F）"));
        // 仅有 placeholder、无可见 Label：补 a11y 名称与快捷键（Ctrl+K / Ctrl+F 都在 app.rs
        // 聚焦搜索框）。Label 不带快捷键括号：快捷键只放 KeyShortcuts，否则读屏会念两遍。
        // KeyShortcuts 属性只有一个值：两组键位合并成空格分隔的单串，写两条会互相覆盖。
        search_entry.update_property(&[
            gtk4::accessible::Property::Label("搜索会话"),
            gtk4::accessible::Property::KeyShortcuts(SEARCH_KEY_SHORTCUTS),
        ]);
        search_entry.set_margin_start(8);
        search_entry.set_margin_end(8);
        {
            let state = state.clone();
            let on_changed = callbacks.on_changed.clone();
            search_entry.connect_search_changed(move |entry| {
                state.borrow_mut().search_query = entry.text().to_string();
                on_changed();
            });
        }
        root.append(&search_entry);

        // Quick filter chips.
        let chips_row = gtk4::Box::new(Orientation::Horizontal, 4);
        chips_row.set_margin_start(8);
        chips_row.set_margin_end(8);
        chips_row.add_css_class("linked");
        root.append(&chips_row);

        // Session tree.
        let list_box = gtk4::Box::new(Orientation::Vertical, 2);
        list_box.set_margin_start(6);
        list_box.set_margin_end(6);
        list_box.set_margin_bottom(6);
        let scroll = gtk4::ScrolledWindow::new();
        scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        scroll.set_vexpand(true);
        scroll.set_hexpand(true);
        scroll.set_child(Some(&list_box));
        root.append(&scroll);

        // Footer: account row + logout.
        let footer = gtk4::Box::new(Orientation::Horizontal, 6);
        footer.set_margin_start(10);
        footer.set_margin_end(8);
        footer.set_margin_top(4);
        footer.set_margin_bottom(8);
        let footer_label = gtk4::Label::new(Some("未登录"));
        footer_label.add_css_class("dim-label");
        footer_label.set_xalign(0.0);
        footer_label.set_hexpand(true);
        footer_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        let logout_button = gtk4::Button::with_label("退出登录");
        logout_button.add_css_class("flat");
        {
            let on_logout = callbacks.on_logout.clone();
            logout_button.connect_clicked(move |_| on_logout());
        }
        footer.append(&footer_label);
        footer.append(&logout_button);
        root.append(&footer);

        Self {
            root,
            ctx,
            state,
            callbacks,
            search_entry,
            scope_button,
            new_button,
            chips_row,
            list_box,
            footer_label,
            updating_chips: Rc::new(Cell::new(false)),
            scope_fingerprint: RefCell::new(String::new()),
            list_fingerprint: RefCell::new(String::new()),
        }
    }

    pub fn focus_search(&self) {
        self.search_entry.grab_focus();
    }

    pub fn clear_search(&self) {
        self.search_entry.set_text("");
    }

    /// Rebuild the visible model from the store snapshots.
    #[allow(clippy::too_many_arguments)]
    pub fn refresh(
        &self,
        sessions: &[AgentSession],
        active_id: Option<&str>,
        pending_ids: &HashSet<String>,
        running_ids: &HashSet<String>,
    ) {
        let state: BotState = BotState::clone(&self.state.borrow());
        self.footer_label.set_text(&state.account_display);

        self.refresh_scope_menu(&state);
        self.refresh_chips(sessions, pending_ids, running_ids, &state);

        let filtered = parity::filter_sessions(
            sessions,
            state.quick_filter,
            &state.local.pinned_ids,
            &state.local.archived_ids,
            pending_ids,
            running_ids,
        );
        let built = fachuan_core::session_tree::SessionTreeBuilder::build(&filtered, &state.scope_options);
        let tree = fachuan_core::session_tree::SessionTreeBuilder::filter(&built, &state.search_query);
        let archived = parity::archived_sessions(sessions, &state.local.archived_ids, &state.search_query);

        // Fingerprint guards against rebuilding widgets on every 50ms poll.
        let mut fingerprint = String::new();
        fingerprint.push_str(active_id.unwrap_or(""));
        fingerprint.push('|');
        fingerprint.push_str(&state.search_query);
        fingerprint.push_str(&state.quick_filter.title());
        fingerprint.push_str(&format!(
            "|{}|{}|{}",
            state.collapsed_groups.len(),
            state.expanded_groups.len(),
            state.archived_expanded
        ));
        for node in &tree {
            fingerprint.push_str(&node.id);
            fingerprint.push_str(&node.label);
            for session in &node.sessions {
                fingerprint.push_str(&session.session_id);
                fingerprint.push_str(&session.updated_at);
                fingerprint.push_str(&session.title);
            }
            for child in &node.children {
                fingerprint.push_str(&child.id);
                for session in &child.sessions {
                    fingerprint.push_str(&session.session_id);
                    fingerprint.push_str(&session.updated_at);
                }
            }
        }
        for session in &archived {
            fingerprint.push_str(&session.session_id);
            fingerprint.push_str(&session.updated_at);
        }
        for id in state.local.pinned_ids.iter().chain(state.local.archived_ids.iter()) {
            fingerprint.push_str(id);
        }
        if *self.list_fingerprint.borrow() == fingerprint {
            return;
        }
        self.list_fingerprint.replace(fingerprint);

        while let Some(child) = self.list_box.first_child() {
            self.list_box.remove(&child);
        }
        if tree.is_empty() && archived.is_empty() {
            let empty = gtk4::Label::new(Some(if state.search_query.trim().is_empty() {
                "还没有会话"
            } else {
                "没有匹配的会话"
            }));
            empty.add_css_class("dim-label");
            empty.set_margin_top(24);
            self.list_box.append(&empty);
        }
        for node in &tree {
            self.render_group(node, 0, active_id, pending_ids, running_ids, &state);
        }
        if !archived.is_empty() {
            self.render_archived(&archived, active_id, pending_ids, running_ids, &state);
        }
    }

    fn refresh_scope_menu(&self, state: &BotState) {
        let current_label = parity::scope_label(&state.selected_scope);
        let mut fingerprint = current_label.clone();
        for option in &state.scope_options {
            fingerprint.push_str(&option.kind);
            fingerprint.push_str(&option.id);
            fingerprint.push_str(&option.name);
        }
        if *self.scope_fingerprint.borrow() == fingerprint {
            return;
        }
        self.scope_fingerprint.replace(fingerprint);
        self.scope_button.set_label(&current_label);

        let popover = gtk4::Popover::new();
        let list = gtk4::Box::new(Orientation::Vertical, 2);
        list.set_margin_top(6);
        list.set_margin_bottom(6);
        list.set_margin_start(6);
        list.set_margin_end(6);

        let add_item = |label: &str, scope: Option<SessionScope>| {
            let button = gtk4::Button::with_label(label);
            button.add_css_class("flat");
            button.set_halign(Align::Fill);
            if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
                inner.set_xalign(0.0);
            }
            match scope {
                Some(scope) => {
                    let on_new = self.callbacks.on_new_draft.clone();
                    let popover = popover.downgrade();
                    button.connect_clicked(move |_| {
                        if let Some(popover) = popover.upgrade() {
                            popover.popdown();
                        }
                        on_new(scope.clone());
                    });
                }
                None => {
                    button.set_sensitive(false);
                    button.set_tooltip_text(Some("未选择归属"));
                }
            }
            list.append(&button);
        };

        add_item("通用对话", Some(SessionScope::chat()));
        let mut contracts: Vec<&ScopeOption> = state
            .scope_options
            .iter()
            .filter(|option| option.kind == "contract")
            .collect();
        let mut cases: Vec<&ScopeOption> = state
            .scope_options
            .iter()
            .filter(|option| option.kind == "case")
            .collect();
        contracts.sort_by(|left, right| left.name.cmp(&right.name));
        cases.sort_by(|left, right| left.name.cmp(&right.name));
        for option in contracts {
            let label = format!("项目 · {}", option.name);
            add_item(&label, parity::scope_from_option(option));
        }
        for option in cases {
            let label = format!("案件 · {}", option.name);
            add_item(&label, parity::scope_from_option(option));
        }
        let scroll = gtk4::ScrolledWindow::new();
        scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
        scroll.set_max_content_height(420);
        scroll.set_propagate_natural_height(true);
        scroll.set_child(Some(&list));
        popover.set_child(Some(&scroll));
        self.scope_button.set_popover(Some(&popover));
    }

    fn refresh_chips(
        &self,
        sessions: &[AgentSession],
        pending_ids: &HashSet<String>,
        running_ids: &HashSet<String>,
        state: &BotState,
    ) {
        let counts: Vec<(QuickFilter, usize)> = [QuickFilter::Recent, QuickFilter::Pinned, QuickFilter::Pending, QuickFilter::Running]
            .iter()
            .map(|filter| {
                let count = parity::filter_sessions(
                    sessions,
                    *filter,
                    &state.local.pinned_ids,
                    &state.local.archived_ids,
                    pending_ids,
                    running_ids,
                )
                .len();
                (*filter, count)
            })
            .collect();

        let mut signature = String::new();
        for (filter, count) in &counts {
            signature.push_str(filter.title());
            signature.push_str(&count.to_string());
        }
        signature.push_str(state.quick_filter.title());

        let current = self
            .chips_row
            .first_child()
            .and_then(|child| child.downcast::<gtk4::ToggleButton>().ok());
        let matches = current
            .as_ref()
            .and_then(|first| first.tooltip_text())
            .map(|text| text.starts_with(&signature))
            .unwrap_or(false);
        if matches {
            return;
        }

        while let Some(child) = self.chips_row.first_child() {
            self.chips_row.remove(&child);
        }
        self.updating_chips.set(true);
        let mut group_anchor: Option<gtk4::ToggleButton> = None;
        for (filter, count) in counts {
            let label = format!("{} {}", filter.title(), count);
            let chip = gtk4::ToggleButton::with_label(&label);
            chip.add_css_class("flat");
            chip.add_css_class("quick-chip");
            chip.set_tooltip_text(Some(&format!("{signature}")));
            if let Some(anchor) = &group_anchor {
                chip.set_group(Some(anchor));
            } else {
                group_anchor = Some(chip.clone());
            }
            if filter == state.quick_filter {
                chip.set_active(true);
            }
            {
                let state = self.state.clone();
                let on_changed = self.callbacks.on_changed.clone();
                let updating = self.updating_chips.clone();
                chip.connect_toggled(move |button| {
                    if updating.get() {
                        return;
                    }
                    if button.is_active() {
                        state.borrow_mut().quick_filter = filter;
                        on_changed();
                    }
                });
            }
            self.chips_row.append(&chip);
        }
        self.updating_chips.set(false);
    }

    fn render_group(
        &self,
        node: &SessionGroupNode,
        depth: usize,
        active_id: Option<&str>,
        pending_ids: &HashSet<String>,
        running_ids: &HashSet<String>,
        state: &BotState,
    ) {
        let collapsed = state.collapsed_groups.contains(&node.id);
        let count = node.flattened_session_count();
        let header = gtk4::Button::new();
        header.add_css_class("flat");
        header.add_css_class("group-header");
        header.set_halign(Align::Fill);
        let header_box = gtk4::Box::new(Orientation::Horizontal, 6);
        header_box.set_margin_start(4 + (depth as i32) * 12);
        let arrow = gtk4::Label::new(Some(if collapsed { "▸" } else { "▾" }));
        arrow.add_css_class("dim-label");
        let label = gtk4::Label::new(Some(&node.label));
        label.add_css_class("heading");
        label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        label.set_xalign(0.0);
        let count_label = gtk4::Label::new(Some(&count.to_string()));
        count_label.add_css_class("dim-label");
        header_box.append(&arrow);
        header_box.append(&label);
        header_box.append(&count_label);
        header.set_child(Some(&header_box));
        {
            let state = self.state.clone();
            let on_changed = self.callbacks.on_changed.clone();
            let node_id = node.id.clone();
            header.connect_clicked(move |_| {
                let mut state = state.borrow_mut();
                if !state.collapsed_groups.remove(&node_id) {
                    state.collapsed_groups.insert(node_id.clone());
                }
                drop(state);
                on_changed();
            });
        }

        let header_row = gtk4::Box::new(Orientation::Horizontal, 2);
        header_row.append(&header);
        if let Some(scope) = group_scope(node) {
            let add_button = gtk4::Button::with_label("+");
            add_button.add_css_class("flat");
            add_button.set_tooltip_text(Some("在该归属下开始新对话"));
            let on_new = self.callbacks.on_new_draft.clone();
            add_button.connect_clicked(move |_| on_new(scope.clone()));
            header_row.append(&add_button);
        }
        self.list_box.append(&header_row);

        if collapsed {
            return;
        }

        let show_all = state.expanded_groups.contains(&node.id);
        let limit = if show_all {
            node.sessions.len()
        } else {
            GROUP_PAGE_SIZE
        };
        for session in node.sessions.iter().take(limit) {
            let row = self.session_row(
                session,
                depth + 1,
                active_id,
                pending_ids,
                running_ids,
                state,
            );
            self.list_box.append(&row);
        }
        if node.sessions.len() > limit {
            let more = gtk4::Button::with_label(&format!(
                "显示更多（还有 {} 个）",
                node.sessions.len() - limit
            ));
            more.add_css_class("flat");
            more.add_css_class("dim-label");
            more.set_halign(Align::Start);
            more.set_margin_start(8 + ((depth + 1) as i32) * 12);
            {
                let state = self.state.clone();
                let on_changed = self.callbacks.on_changed.clone();
                let node_id = node.id.clone();
                more.connect_clicked(move |_| {
                    state.borrow_mut().expanded_groups.insert(node_id.clone());
                    on_changed();
                });
            }
            self.list_box.append(&more);
        }
        for child in &node.children {
            self.render_group(child, depth + 1, active_id, pending_ids, running_ids, state);
        }
    }

    fn render_archived(
        &self,
        archived: &[AgentSession],
        active_id: Option<&str>,
        pending_ids: &HashSet<String>,
        running_ids: &HashSet<String>,
        state: &BotState,
    ) {
        let header = gtk4::Button::new();
        header.add_css_class("flat");
        header.add_css_class("group-header");
        header.set_halign(Align::Fill);
        let header_box = gtk4::Box::new(Orientation::Horizontal, 6);
        let arrow = gtk4::Label::new(Some(if state.archived_expanded { "▾" } else { "▸" }));
        arrow.add_css_class("dim-label");
        let label = gtk4::Label::new(Some(&format!("已归档（{}）", archived.len())));
        label.set_xalign(0.0);
        label.add_css_class("dim-label");
        header_box.append(&arrow);
        header_box.append(&label);
        header.set_child(Some(&header_box));
        {
            let state = self.state.clone();
            let on_changed = self.callbacks.on_changed.clone();
            header.connect_clicked(move |_| {
                let mut state = state.borrow_mut();
                state.archived_expanded = !state.archived_expanded;
                drop(state);
                on_changed();
            });
        }
        self.list_box.append(&header);
        if !state.archived_expanded {
            return;
        }
        for session in archived {
            let row = self.session_row(session, 1, active_id, pending_ids, running_ids, state);
            self.list_box.append(&row);
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn session_row(
        &self,
        session: &AgentSession,
        depth: usize,
        active_id: Option<&str>,
        pending_ids: &HashSet<String>,
        running_ids: &HashSet<String>,
        state: &BotState,
    ) -> gtk4::Widget {
        let row = gtk4::Box::new(Orientation::Horizontal, 4);
        row.set_tooltip_text(Some(&parity::display_title(session)));
        row.add_css_class("session-row");
        row.set_margin_start(4 + (depth as i32) * 12);
        let is_active = active_id == Some(session.session_id.as_str());
        if is_active {
            row.add_css_class("active");
        }

        let text_box = gtk4::Box::new(Orientation::Vertical, 1);
        text_box.set_hexpand(true);

        let title_row = gtk4::Box::new(Orientation::Horizontal, 4);
        let title_label = gtk4::Label::new(Some(&parity::display_title(session)));
        title_label.set_xalign(0.0);
        title_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
        title_label.set_hexpand(true);
        title_row.append(&title_label);

        if state.local.is_unread(&session.session_id, &session.updated_at) {
            let dot = gtk4::Label::new(Some("•"));
            dot.add_css_class("tone-warn");
            title_row.append(&dot);
        }
        let pending = fachuan_core::session_filter::SessionFilter::is_pending(session, pending_ids);
        let running = fachuan_core::session_filter::SessionFilter::is_running(session, running_ids) && !pending;
        if running {
            let badge = gtk4::Label::new(Some("运行中"));
            badge.add_css_class("badge-dot");
            badge.add_css_class("badge-running");
            title_row.append(&badge);
        } else if pending {
            let badge = gtk4::Label::new(Some("待处理"));
            badge.add_css_class("badge-dot");
            badge.add_css_class("badge-pending");
            title_row.append(&badge);
        }
        text_box.append(&title_row);

        let timestamp = parity::short_timestamp(&session.updated_at);
        if !timestamp.is_empty() {
            let time_label = gtk4::Label::new(Some(&timestamp));
            time_label.add_css_class("dim-label");
            time_label.set_xalign(0.0);
            time_label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
            text_box.append(&time_label);
        }
        let select_button = gtk4::Button::new();
        select_button.add_css_class("flat");
        select_button.add_css_class("session-select");
        select_button.set_hexpand(true);
        select_button.set_tooltip_text(Some(&parity::display_title(session)));
        select_button.set_child(Some(&text_box));
        select_button.update_property(&[gtk4::accessible::Property::Label(&parity::display_title(session))]);
        // 选中态同步给读屏：与行 active 样式同源（is_active），刷新时整行重建故此处赋值即可。
        // 非 active 行不写 selected，避免每行都在 AT-SPI 上报 selectable。
        select_button.update_state(&[gtk4::accessible::State::Selected(if is_active {
            Some(true)
        } else {
            None
        })]);
        if is_active {
            // push button 角色下 Orca 只对 radio 播报 selected，靠 Description 兜底让读屏听出当前会话。
            select_button
                .update_property(&[gtk4::accessible::Property::Description("当前会话")]);
        }
        {
            let on_select = self.callbacks.on_select_session.clone();
            let session_id = session.session_id.clone();
            select_button.connect_clicked(move |_| on_select(session_id.clone()));
        }
        row.append(&select_button);

        // Hover menu: rename / pin / archive / delete.
        let menu_button = gtk4::MenuButton::new();
        menu_button.set_icon_name("view-more-symbolic");
        menu_button.add_css_class("flat");
        menu_button.set_valign(Align::Center);
        menu_button.set_tooltip_text(Some("会话操作"));
        // 图标菜单按钮无可见文字：补 a11y 名称，沿用 tooltip 文案。
        menu_button.update_property(&[gtk4::accessible::Property::Label("会话操作")]);
        menu_button.set_visible(false);
        let menu_open = Rc::new(Cell::new(false));
        let popover = gtk4::Popover::new();
        let menu = gtk4::Box::new(Orientation::Vertical, 2);
        menu.set_margin_top(6);
        menu.set_margin_bottom(6);
        menu.set_margin_start(6);
        menu.set_margin_end(6);

        let pinned = state.local.is_pinned(&session.session_id);
        let archived = state.local.is_archived(&session.session_id);
        let items: Vec<(&str, Box<dyn Fn()>)> = vec![
            (
                "重命名…",
                {
                    let on_rename = self.callbacks.on_rename.clone();
                    let session = session.clone();
                    let popover = popover.downgrade();
                    Box::new(move || {
                        if let Some(popover) = popover.upgrade() {
                            popover.popdown();
                        }
                        on_rename(session.clone());
                    })
                },
            ),
            (
                if pinned { "取消置顶" } else { "置顶" },
                {
                    let on_toggle = self.callbacks.on_toggle_pinned.clone();
                    let ctx = self.ctx.clone();
                    let session_id = session.session_id.clone();
                    let popover = popover.downgrade();
                    Box::new(move || {
                        if let Some(popover) = popover.upgrade() {
                            popover.popdown();
                        }
                        on_toggle(session_id.clone());
                        // 变更后给带「撤销」的 toast：撤销 = 再切换一次，回到原状态。
                        ctx.notify_action(
                            if pinned { "已取消置顶" } else { "已置顶" },
                            "撤销",
                            ToastAction::TogglePinned(session_id.clone()),
                        );
                    })
                },
            ),
            (
                if archived { "取消归档" } else { "归档" },
                {
                    let on_toggle = self.callbacks.on_toggle_archived.clone();
                    let ctx = self.ctx.clone();
                    let session_id = session.session_id.clone();
                    let popover = popover.downgrade();
                    Box::new(move || {
                        if let Some(popover) = popover.upgrade() {
                            popover.popdown();
                        }
                        on_toggle(session_id.clone());
                        // 变更后给带「撤销」的 toast：撤销 = 再切换一次，回到原位置。
                        ctx.notify_action(
                            if archived { "已取消归档" } else { "已归档" },
                            "撤销",
                            ToastAction::ToggleArchived(session_id.clone()),
                        );
                    })
                },
            ),
            (
                "删除…",
                {
                    let on_delete = self.callbacks.on_delete.clone();
                    let session = session.clone();
                    let popover = popover.downgrade();
                    Box::new(move || {
                        if let Some(popover) = popover.upgrade() {
                            popover.popdown();
                        }
                        on_delete(session.clone());
                    })
                },
            ),
        ];
        for (label, action) in items {
            let button = gtk4::Button::with_label(label);
            button.add_css_class("flat");
            button.set_halign(Align::Fill);
            if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
                inner.set_xalign(0.0);
            }
            button.connect_clicked(move |_| action());
            menu.append(&button);
        }
        popover.set_child(Some(&menu));
        // 菜单按钮显隐：悬停 / 行内键盘焦点 / 菜单已打开 三者取并集，键盘与读屏用户才够得着菜单。
        let hover = Rc::new(Cell::new(false));
        let focused = Rc::new(Cell::new(false));
        // 弱引用：闭包由 row/popover 持有，强引用 menu_button 会与「popover 挂在 menu_button 下」成环。
        let sync_menu_visible = {
            let menu_button_weak = menu_button.downgrade();
            let hover = hover.clone();
            let focused = focused.clone();
            let menu_open = menu_open.clone();
            move || {
                if let Some(menu_button) = menu_button_weak.upgrade() {
                    menu_button.set_visible(hover.get() || focused.get() || menu_open.get());
                }
            }
        };
        {
            let menu_open = menu_open.clone();
            let sync_menu_visible = sync_menu_visible.clone();
            popover.connect_visible_notify(move |popover| {
                menu_open.set(popover.is_visible());
                if !popover.is_visible() {
                    // 关闭时清掉右键设置的锚点，否则下次点「⋯」会锚到旧坐标。
                    popover.set_pointing_to(None);
                }
                sync_menu_visible();
            });
        }
        menu_button.set_popover(Some(&popover));
        row.append(&menu_button);

        {
            let hover = hover.clone();
            let sync_menu_visible = sync_menu_visible.clone();
            let motion = gtk4::EventControllerMotion::new();
            motion.connect_enter(move |_, _, _| {
                hover.set(true);
                sync_menu_visible();
            });
            row.add_controller(motion);
        }
        {
            let hover = hover.clone();
            let sync_menu_visible = sync_menu_visible.clone();
            let motion = gtk4::EventControllerMotion::new();
            motion.connect_leave(move |_| {
                hover.set(false);
                sync_menu_visible();
            });
            row.add_controller(motion);
        }
        {
            // 键盘 Tab 焦点进入行内任意控件（select_button / menu_button / 弹出菜单）即保持按钮可见。
            let focus = gtk4::EventControllerFocus::new();
            {
                let focused = focused.clone();
                let sync_menu_visible = sync_menu_visible.clone();
                focus.connect_enter(move |_| {
                    focused.set(true);
                    sync_menu_visible();
                });
            }
            {
                let focused = focused.clone();
                let sync_menu_visible = sync_menu_visible.clone();
                focus.connect_leave(move |_| {
                    focused.set(false);
                    sync_menu_visible();
                });
            }
            row.add_controller(focus);
        }
        {
            // 键盘入口：Menu / ContextMenu 键或 Shift+F10 打开会话操作菜单（GNOME HIG）。
            // 走 menu_button.popup() 才会下发 EXPANDED 状态（popover.popup() 绕过了 MenuButton toggle）。
            let menu_button_weak = menu_button.downgrade();
            let key = gtk4::EventControllerKey::new();
            key.connect_key_pressed(move |_, keyval, _, state| {
                let open_menu = keyval == gtk4::gdk::Key::Menu
                    || keyval == gtk4::gdk::Key::ContextMenu
                    || (keyval == gtk4::gdk::Key::F10
                        && state.contains(gtk4::gdk::ModifierType::SHIFT_MASK)
                        && !state.contains(gtk4::gdk::ModifierType::CONTROL_MASK)
                        && !state.contains(gtk4::gdk::ModifierType::ALT_MASK));
                if !open_menu {
                    return glib::Propagation::Proceed;
                }
                let Some(menu_button) = menu_button_weak.upgrade() else {
                    return glib::Propagation::Proceed;
                };
                menu_button.set_visible(true);
                menu_button.popup();
                glib::Propagation::Stop
            });
            row.add_controller(key);
        }
        {
            // 右键入口：在会话行任意位置右键弹出同一操作菜单，锚点跟随指针。
            let menu_button_weak = menu_button.downgrade();
            let popover_weak = popover.downgrade();
            let click = gtk4::GestureClick::new();
            click.set_button(gtk4::gdk::BUTTON_SECONDARY);
            click.connect_pressed(move |gesture, _, x, y| {
                let (Some(menu_button), Some(popover)) =
                    (menu_button_weak.upgrade(), popover_weak.upgrade())
                else {
                    return;
                };
                menu_button.set_visible(true);
                // pointing-to 相对 popover 的父级（menu_button），需把行内坐标换算过去。
                if let Some(row) = gesture.widget() {
                    if let Some(point) = row.compute_point(
                        &menu_button,
                        &gtk4::graphene::Point::new(x as f32, y as f32),
                    ) {
                        popover.set_pointing_to(Some(&gtk4::gdk::Rectangle::new(
                            point.x() as i32,
                            point.y() as i32,
                            1,
                            1,
                        )));
                    }
                }
                menu_button.popup();
            });
            row.add_controller(click);
        }
        row.upcast()
    }

    /// Update just the account label (called on login/logout).
    #[allow(dead_code)]
    pub fn set_account_label(&self, text: &str) {
        self.footer_label.set_text(text);
    }
}

fn group_scope(node: &SessionGroupNode) -> Option<SessionScope> {
    match node.kind {
        fachuan_core::session_tree::SessionGroupKind::Chat => Some(SessionScope::chat()),
        fachuan_core::session_tree::SessionGroupKind::Contract => Some(SessionScope {
            kind: fachuan_core::ScopeKind::Contract,
            ref_id: node.ref_id,
            title: node.label.clone(),
        }),
        fachuan_core::session_tree::SessionGroupKind::CaseGroup => Some(SessionScope {
            kind: fachuan_core::ScopeKind::Case,
            ref_id: node.ref_id,
            title: node.label.clone(),
        }),
        fachuan_core::session_tree::SessionGroupKind::Task => None,
    }
}
