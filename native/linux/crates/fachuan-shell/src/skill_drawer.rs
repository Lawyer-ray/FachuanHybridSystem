//! 「技能与 MCP」统一管理抽屉（`AdwDialog`）：顶部 `AdwViewSwitcher` 分段切换
//! 「技能 ｜ MCP 服务」。技能页沿用 `GET agent/skills` 列表 + 逐条开关 / 删除；
//! MCP 页管全局审批模式、内置 MCP 只读概览与外部 MCP 的新增 / 编辑 / 测活 / 启停 / 删除。
//! 全程事件驱动 `glib::spawn_future_local`（零定时器），异步回调只持弱引用避免成环。

use std::cell::RefCell;
use std::collections::BTreeMap;
use std::rc::Rc;
use std::sync::Arc;

use fachuan_core::mcp::{
    BuiltinMcpServerOut, ExternalMcpServerOut, GlobalApprovalMode, McpApprovalMode, McpAuthType,
    McpServerCreateRequest, McpServerProbeOut, McpServerUpdateRequest, McpTransport,
};
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use libadwaita::prelude::*;
use serde_json::{json, Value};

use crate::app::AppContext;

/// 传输协议下拉项（顺序与 `McpTransport` 一致；单测盯住与 core 的 `as_str()` 同步）。
const TRANSPORT_IDS: [&str; 2] = ["streamable_http", "sse"];
const TRANSPORT_LABELS: [&str; 2] = ["Streamable HTTP", "SSE"];
/// 鉴权方式下拉项（口径同 `McpAuthType`）。
const AUTH_IDS: [&str; 3] = ["none", "bearer", "header"];
const AUTH_LABELS: [&str; 3] = ["无鉴权", "Bearer Token", "自定义请求头"];
/// 审批策略下拉项（口径同 `McpApprovalMode`）。
const APPROVAL_IDS: [&str; 3] = ["confirm_writes", "confirm_all", "allow_all"];
const APPROVAL_MODES: [McpApprovalMode; 3] = [
    McpApprovalMode::ConfirmWrites,
    McpApprovalMode::ConfirmAll,
    McpApprovalMode::AllowAll,
];

/// 抽屉入口：返回 `AdwDialog` 本体，调用方可在 `closed` 后刷新依赖全局审批模式的界面
/// （全局审批开关在抽屉里改过，输入框的审批按钮要跟着变）。
pub fn open_skill_drawer(
    window: &libadwaita::ApplicationWindow,
    ctx: Arc<AppContext>,
) -> libadwaita::Dialog {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("技能与 MCP");
    dialog.set_content_width(780);
    dialog.set_content_height(680);

    let toolbar = libadwaita::ToolbarView::new();
    let header = libadwaita::HeaderBar::new();

    let stack = libadwaita::ViewStack::new();
    let switcher = libadwaita::ViewSwitcher::new();
    switcher.set_policy(libadwaita::ViewSwitcherPolicy::Wide);
    switcher.set_stack(Some(&stack));
    header.set_title_widget(Some(&switcher));

    let refresh_button = gtk4::Button::from_icon_name("view-refresh-symbolic");
    refresh_button.set_tooltip_text(Some("刷新技能与 MCP 列表"));
    // 图标按钮无可见文字：补 a11y 名称，沿用 tooltip 文案。
    refresh_button.update_property(&[gtk4::accessible::Property::Label("刷新技能与 MCP 列表")]);
    header.pack_end(&refresh_button);
    toolbar.add_top_bar(&header);

    let (skills_page, refresh_skills) = build_skills_page(&dialog, &ctx);
    let (mcp_page, refresh_mcp) = build_mcp_page(&dialog, &ctx);
    let _ = stack.add_titled(&skills_page, Some("skills"), "技能");
    let _ = stack.add_titled(&mcp_page, Some("mcp"), "MCP 服务");
    toolbar.set_content(Some(&stack));
    dialog.set_child(Some(&toolbar));

    {
        let refresh_skills = refresh_skills.clone();
        let refresh_mcp = refresh_mcp.clone();
        refresh_button.connect_clicked(move |_| {
            refresh_skills();
            refresh_mcp();
        });
    }

    refresh_skills();
    refresh_mcp();
    dialog.present(Some(window));
    dialog
}

struct SkillRow {
    key: String,
    name: String,
    title: String,
    description: String,
    source: String,
    enabled: bool,
    effective: bool,
    status: String,
}

fn source_label(source: &str) -> &'static str {
    match source {
        "builtin" => "系统",
        "user" => "我的",
        "team" => "团队",
        "law_firm" => "所内",
        _ => "其他",
    }
}

/// 技能页：沿用既有 `GET agent/skills` 列表与逐条开关，补一条「删除」按钮
/// （`store.delete_skill`，先弹确认）。返回页面根节点与「重拉列表」闭包。
fn build_skills_page(
    dialog: &libadwaita::Dialog,
    ctx: &Arc<AppContext>,
) -> (gtk4::Box, Rc<dyn Fn()>) {
    let root = gtk4::Box::new(Orientation::Vertical, 10);
    root.set_margin_top(12);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let hint = gtk4::Label::new(Some(
        "启用的技能可在输入框用 /skill:<名称> 使用；未生效的技能可能被上层同源技能覆盖。",
    ));
    hint.add_css_class("dim-label");
    hint.set_xalign(0.0);
    hint.set_wrap(true);
    root.append(&hint);

    let list_box = gtk4::Box::new(Orientation::Vertical, 12);
    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_vexpand(true);
    scroll.set_hexpand(true);
    scroll.set_child(Some(&list_box));
    root.append(&scroll);

    let (tx, rx) = async_channel::unbounded::<Result<Vec<SkillRow>, String>>();

    let load: Rc<dyn Fn()> = {
        let ctx = ctx.clone();
        let tx = tx.clone();
        Rc::new(move || {
            let client = ctx.client.clone();
            let tx = tx.clone();
            ctx.runtime.spawn(async move {
                let result = client
                    .get::<Value>("agent/skills", &[])
                    .await
                    .map(|value| parse_skills(&value))
                    .map_err(|error| error.to_string());
                let _ = tx.send(result).await;
            });
        })
    };

    let rebuild: Rc<dyn Fn(Vec<SkillRow>)> = {
        let list_box = list_box.clone();
        let ctx = ctx.clone();
        let load = load.clone();
        Rc::new(move |rows: Vec<SkillRow>| {
            while let Some(child) = list_box.first_child() {
                list_box.remove(&child);
            }
            if rows.is_empty() {
                let label = gtk4::Label::new(Some("还没有技能"));
                label.add_css_class("dim-label");
                label.set_margin_top(24);
                list_box.append(&label);
                return;
            }
            let mut sources: Vec<String> = Vec::new();
            for row in &rows {
                if !sources.contains(&row.source) {
                    sources.push(row.source.clone());
                }
            }
            sources.sort_by_key(|source| match source.as_str() {
                "builtin" => 0,
                "user" => 1,
                "team" => 2,
                "law_firm" => 3,
                _ => 4,
            });
            for source in sources {
                let group = libadwaita::PreferencesGroup::new();
                group.set_title(source_label(&source));
                for row in rows.iter().filter(|row| row.source == source) {
                    group.add(&skill_row(row, &ctx, &load));
                }
                list_box.append(&group);
            }
        })
    };

    // Event-driven receiver: wakes only when a load response arrives and exits
    // automatically when the dialog is closed.
    let weak_list = list_box.downgrade();
    let weak_dialog = dialog.downgrade();
    let rebuild_for_rx = rebuild.clone();
    glib::spawn_future_local(async move {
        while let Ok(result) = rx.recv().await {
            if weak_dialog.upgrade().is_none() {
                break;
            }
            let Some(list_box) = weak_list.upgrade() else {
                break;
            };
            match result {
                Ok(rows) => rebuild_for_rx(rows),
                Err(error) => {
                    while let Some(child) = list_box.first_child() {
                        list_box.remove(&child);
                    }
                    let label = gtk4::Label::new(Some(&format!("加载技能失败：{error}")));
                    label.add_css_class("tone-error");
                    label.set_wrap(true);
                    label.set_xalign(0.0);
                    list_box.append(&label);
                }
            }
        }
    });

    let loading = gtk4::Label::new(Some("正在加载技能…"));
    loading.add_css_class("dim-label");
    loading.set_xalign(0.0);
    list_box.append(&loading);

    (root, load)
}

fn skill_row(row: &SkillRow, ctx: &Arc<AppContext>, load: &Rc<dyn Fn()>) -> libadwaita::ActionRow {
    let action_row = libadwaita::ActionRow::new();
    let title_text = if row.title.trim().is_empty() {
        row.name.clone()
    } else {
        format!("{}（{}）", row.title.trim(), row.name)
    };
    action_row.set_title(&title_text);
    if !row.description.trim().is_empty() {
        action_row.set_subtitle(row.description.trim());
    }

    let badges = gtk4::Box::new(Orientation::Horizontal, 4);
    badges.set_valign(Align::Center);
    if row.enabled && !row.effective {
        badges.append(&chip("被覆盖", "chip-warn"));
    }
    if !row.status.trim().is_empty() && row.status != "active" && row.status != "published" {
        badges.append(&chip(&row.status, "chip-meta"));
    }
    if badges.first_child().is_some() {
        action_row.add_suffix(&badges);
    }

    let switch = gtk4::Switch::new();
    switch.set_active(row.enabled);
    switch.set_valign(Align::Center);
    switch.set_tooltip_text(Some("启用 / 停用技能"));
    {
        let ctx = ctx.clone();
        let key = row.key.clone();
        let load = load.clone();
        switch.connect_state_set(move |sw, active| {
            sw.set_sensitive(false);
            let client = ctx.client.clone();
            let key = key.clone();
            let runtime = ctx.runtime.handle().clone();
            let load = load.clone();
            let (done_tx, done_rx) = async_channel::bounded::<()>(1);
            runtime.spawn(async move {
                let _ = client
                    .patch::<Value, _>(
                        &format!("agent/skills/{key}"),
                        &json!({ "enabled": active }),
                    )
                    .await;
                let _ = done_tx.send(()).await;
            });
            glib::spawn_future_local(async move {
                let _ = done_rx.recv().await;
                load();
            });
            glib::Propagation::Proceed
        });
    }
    action_row.add_suffix(&switch);

    // 删除：先弹确认，确认后走 `store.delete_skill`，回来后重拉列表。
    let delete_button = gtk4::Button::from_icon_name("user-trash-symbolic");
    delete_button.add_css_class("flat");
    delete_button.set_valign(Align::Center);
    delete_button.set_tooltip_text(Some("删除该技能"));
    delete_button.update_property(&[gtk4::accessible::Property::Label("删除该技能")]);
    {
        let ctx = ctx.clone();
        let key = row.key.clone();
        let load = load.clone();
        let display_name = title_text.clone();
        delete_button.connect_clicked(move |button| {
            let ctx = ctx.clone();
            let key = key.clone();
            let load = load.clone();
            let parent: gtk4::Widget = button.clone().upcast();
            crate::dialogs::confirm_dialog(
                Some(parent),
                "删除技能",
                &format!("确定删除技能「{display_name}」？删除后无法恢复。"),
                "删除",
                move || {
                    let store = ctx.store.clone();
                    let key = key.clone();
                    let load = load.clone();
                    let (done_tx, done_rx) = async_channel::bounded::<()>(1);
                    ctx.runtime.spawn(async move {
                        store.delete_skill(&key).await;
                        let _ = done_tx.send(()).await;
                    });
                    glib::spawn_future_local(async move {
                        let _ = done_rx.recv().await;
                        load();
                    });
                },
            );
        });
    }
    action_row.add_suffix(&delete_button);
    action_row.set_activatable_widget(Some(&switch));
    action_row
}

fn parse_skills(value: &Value) -> Vec<SkillRow> {
    let items = value
        .get("skills")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    items
        .iter()
        .filter_map(|item| {
            let key = item.get("key").and_then(Value::as_str)?.to_string();
            let name = item
                .get("name")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_string();
            Some(SkillRow {
                key,
                name,
                title: item
                    .get("title")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string(),
                description: item
                    .get("description")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string(),
                source: item
                    .get("source")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string(),
                enabled: item.get("enabled").and_then(Value::as_bool).unwrap_or(false),
                effective: item
                    .get("effective")
                    .and_then(Value::as_bool)
                    .unwrap_or(false),
                status: item
                    .get("status")
                    .and_then(Value::as_str)
                    .unwrap_or("")
                    .to_string(),
            })
        })
        .collect()
}

fn chip(text: &str, css_class: &str) -> gtk4::Label {
    let label = gtk4::Label::new(Some(text));
    label.add_css_class("chip");
    label.add_css_class(css_class);
    label.set_valign(Align::Center);
    label
}

/// 一次测活的结果提示（页面重绘后仍展示，直到下一次刷新/测活覆盖）。
struct ProbeNotice {
    text: String,
    ok: bool,
}

/// 测活结果文案：成功报工具数，失败报后端返回的原因（纯函数）。
fn probe_result_notice(server_title: &str, outcome: Option<&McpServerProbeOut>) -> ProbeNotice {
    match outcome {
        Some(probe) if probe.ok => ProbeNotice {
            text: format!("{server_title} 测活成功：发现 {} 个工具", probe.tool_count),
            ok: true,
        },
        Some(probe) => {
            let reason = probe.error.trim();
            ProbeNotice {
                text: if reason.is_empty() {
                    format!("{server_title} 测活失败")
                } else {
                    format!("{server_title} 测活失败：{reason}")
                },
                ok: false,
            }
        }
        None => ProbeNotice {
            text: format!("{server_title} 测活失败，请查看错误提示"),
            ok: false,
        },
    }
}

/// 服务展示名：title → name → id 依次兜底（纯函数）。
fn server_display_title(title: &str, name: &str, id: &str) -> String {
    for candidate in [title, name, id] {
        let trimmed = candidate.trim();
        if !trimmed.is_empty() {
            return trimmed.to_string();
        }
    }
    String::new()
}

/// 上次测活状态的中文口径（后端枚举未知值原样透出）。
fn probe_status_label(raw: &str) -> &str {
    match raw.trim() {
        "" => "",
        "ok" | "success" => "成功",
        "error" | "failed" => "失败",
        other => other,
    }
}

/// 外部 MCP 行副标题：地址 · 协议 · 鉴权 · 审批口径 · 工具数 · 上次测活。
fn external_server_subtitle(server: &ExternalMcpServerOut) -> String {
    let mut parts: Vec<String> = Vec::new();
    let url = server.url.trim();
    if !url.is_empty() {
        parts.push(url.to_string());
    }
    parts.push(server.resolved_transport().display_label().to_string());
    let auth = server.resolved_auth_type();
    if auth != McpAuthType::None {
        parts.push(auth.display_label().to_string());
    }
    parts.push(server.resolved_approval_mode().display_label().to_string());
    if server.tool_count > 0 {
        parts.push(format!("{} 个工具", server.tool_count));
    }
    let probe = probe_status_label(&server.last_probe_status);
    if !probe.is_empty() {
        parts.push(format!("上次测活：{probe}"));
    }
    parts.join(" · ")
}

/// MCP 页：全局审批模式 + 内置 MCP 只读概览 + 外部 MCP 管理。
/// 返回页面根节点与「重拉列表 + 重拉审批模式」闭包。
fn build_mcp_page(
    dialog: &libadwaita::Dialog,
    ctx: &Arc<AppContext>,
) -> (gtk4::Box, Rc<dyn Fn()>) {
    let root = gtk4::Box::new(Orientation::Vertical, 10);
    root.set_margin_top(8);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let content = gtk4::Box::new(Orientation::Vertical, 14);
    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_vexpand(true);
    scroll.set_hexpand(true);
    scroll.set_child(Some(&content));
    root.append(&scroll);

    // 测活提示与重绘信号：任一动作完成都发一次 `()`，主线程就地重绘整页（无定时器）。
    let notice: Rc<RefCell<Option<ProbeNotice>>> = Rc::new(RefCell::new(None));
    let (reload_tx, reload_rx) = async_channel::unbounded::<()>();

    let render: Rc<dyn Fn()> = {
        let content = content.clone();
        let ctx = ctx.clone();
        let dialog = dialog.clone();
        let notice = notice.clone();
        let reload_tx = reload_tx.clone();
        Rc::new(move || {
            render_mcp_page(&content, &ctx, &dialog, &notice, &reload_tx);
        })
    };

    let load: Rc<dyn Fn()> = {
        let ctx = ctx.clone();
        let reload_tx = reload_tx.clone();
        let notice = notice.clone();
        Rc::new(move || {
            notice.replace(None);
            let store = ctx.store.clone();
            let tx = reload_tx.clone();
            ctx.runtime.spawn(async move {
                store.load_mcp_servers().await;
                store.load_global_approval_mode().await;
                let _ = tx.send(()).await;
            });
        })
    };

    {
        let weak_dialog = dialog.downgrade();
        let render = render.clone();
        glib::spawn_future_local(async move {
            while reload_rx.recv().await.is_ok() {
                if weak_dialog.upgrade().is_none() {
                    break;
                }
                render();
            }
        });
    }

    render();
    (root, load)
}

/// 就地重绘 MCP 页：先铺全局审批行，再铺内置 / 外部 MCP 两组。
fn render_mcp_page(
    content: &gtk4::Box,
    ctx: &Arc<AppContext>,
    dialog: &libadwaita::Dialog,
    notice: &Rc<RefCell<Option<ProbeNotice>>>,
    reload_tx: &async_channel::Sender<()>,
) {
    while let Some(child) = content.first_child() {
        content.remove(&child);
    }
    let weak_dialog = dialog.downgrade();

    if let Some(current) = notice.borrow().as_ref() {
        let label = gtk4::Label::new(Some(&current.text));
        label.set_xalign(0.0);
        label.set_wrap(true);
        label.add_css_class(if current.ok { "tone-ok" } else { "tone-error" });
        content.append(&label);
    }

    // 全局审批模式（默认需审批 ↔ 一键放开全部权限）。
    let mode = ctx.store.global_approval_mode().resolved_mode();
    let global_group = libadwaita::PreferencesGroup::new();
    global_group.set_title("全局审批模式");
    let global_row = libadwaita::SwitchRow::new();
    global_row.set_title("全局免审批");
    global_row.set_subtitle(mode.detail_text());
    global_row.set_active(mode == GlobalApprovalMode::AllowAll);
    {
        let ctx = ctx.clone();
        let reload_tx = reload_tx.clone();
        global_row.connect_active_notify(move |row| {
            let next = if row.is_active() {
                GlobalApprovalMode::AllowAll
            } else {
                GlobalApprovalMode::Ask
            };
            row.set_sensitive(false);
            let store = ctx.store.clone();
            let tx = reload_tx.clone();
            ctx.runtime.spawn(async move {
                store.set_global_approval_mode(next).await;
                let _ = tx.send(()).await;
            });
        });
    }
    global_group.add(&global_row);
    content.append(&global_group);

    let list = ctx.store.mcp_servers();

    // 内置 MCP：自动懒加载的只读概览。
    let builtin_group = libadwaita::PreferencesGroup::new();
    builtin_group.set_title("内置 MCP 服务");
    builtin_group.set_description(Some("法穿后端自带的法律业务工具面，自动懒加载，只读概览。"));
    if list.builtin_servers.is_empty() {
        builtin_group.add(&placeholder_row("暂无内置 MCP 服务"));
    }
    for server in &list.builtin_servers {
        builtin_group.add(&builtin_server_row(server));
    }
    content.append(&builtin_group);

    // 外部 MCP：新增 / 编辑 / 测活 / 启停 / 删除。
    let external_group = libadwaita::PreferencesGroup::new();
    external_group.set_title("外部 MCP 服务");
    let add_button = gtk4::Button::with_label("新增 MCP 服务");
    add_button.add_css_class("flat");
    add_button.set_valign(Align::Center);
    {
        let ctx = ctx.clone();
        let reload_tx = reload_tx.clone();
        let weak_dialog = weak_dialog.clone();
        add_button.connect_clicked(move |_| {
            let Some(parent) = weak_dialog.upgrade() else {
                return;
            };
            open_mcp_editor_dialog(&parent, &ctx, None, reload_trigger(&reload_tx));
        });
    }
    external_group.set_header_suffix(Some(&add_button));
    if list.external_servers.is_empty() {
        external_group.add(&placeholder_row(
            "还没有配置外部 MCP 服务；点击右上角「新增 MCP 服务」接入远程 Streamable HTTP / SSE 服务。",
        ));
    }
    for server in &list.external_servers {
        external_group.add(&external_server_row(
            server,
            ctx,
            &weak_dialog,
            notice,
            reload_tx,
        ));
    }
    content.append(&external_group);
}

/// 空态占位行（不可点、灰显）。
fn placeholder_row(text: &str) -> libadwaita::ActionRow {
    let row = libadwaita::ActionRow::new();
    row.set_title(text);
    row.set_sensitive(false);
    row
}

/// 事后重绘触发器：闭包只发一次 `()`，由 MCP 页主循环重绘。
fn reload_trigger(reload_tx: &async_channel::Sender<()>) -> Rc<dyn Fn()> {
    let reload_tx = reload_tx.clone();
    Rc::new(move || {
        let _ = reload_tx.try_send(());
    })
}

/// 内置 MCP 行：标题 + 说明/审批口径 + 协议 / 启停 / 懒加载 / 直连工具数徽标（只读）。
fn builtin_server_row(server: &BuiltinMcpServerOut) -> libadwaita::ActionRow {
    let row = libadwaita::ActionRow::new();
    row.set_title(&server_display_title(
        &server.title,
        &server.name,
        &server.id,
    ));
    let subtitle = [server.description.trim(), server.approval_summary.trim()]
        .into_iter()
        .filter(|part| !part.is_empty())
        .collect::<Vec<_>>()
        .join(" · ");
    if !subtitle.is_empty() {
        row.set_subtitle(&subtitle);
    }
    let badges = gtk4::Box::new(Orientation::Horizontal, 4);
    badges.set_valign(Align::Center);
    badges.append(&chip(
        McpTransport::from_raw(&server.transport).short_badge(),
        "chip-meta",
    ));
    badges.append(&chip(
        if server.enabled { "已启用" } else { "未启用" },
        if server.enabled {
            "chip-cite"
        } else {
            "chip-meta"
        },
    ));
    if server.lazy_load {
        badges.append(&chip("懒加载", "chip-meta"));
    }
    if server.direct_tool_count > 0 {
        badges.append(&chip(
            &format!("直连 {}", server.direct_tool_count),
            "chip-meta",
        ));
    }
    row.add_suffix(&badges);
    row
}

/// 外部 MCP 行：逐台 Switch（`store.toggle_mcp_server`）+ 测活 + 编辑 + 删除。
/// 所有回调只持弱引用：`ctx` / `reload_tx` / 对话框 WeakRef，避免 widget → 闭包 → dialog 成环。
fn external_server_row(
    server: &ExternalMcpServerOut,
    ctx: &Arc<AppContext>,
    weak_dialog: &glib::WeakRef<libadwaita::Dialog>,
    notice: &Rc<RefCell<Option<ProbeNotice>>>,
    reload_tx: &async_channel::Sender<()>,
) -> libadwaita::ActionRow {
    let display_title = server_display_title(&server.title, &server.name, &server.id);
    let row = libadwaita::ActionRow::new();
    row.set_title(&display_title);
    let subtitle = external_server_subtitle(server);
    if !subtitle.is_empty() {
        row.set_subtitle(&subtitle);
    }

    let controls = gtk4::Box::new(Orientation::Horizontal, 6);
    controls.set_valign(Align::Center);

    let switch = gtk4::Switch::new();
    switch.set_active(server.enabled);
    switch.set_valign(Align::Center);
    switch.set_tooltip_text(Some("启用 / 停用该外部 MCP 服务"));
    switch.update_property(&[gtk4::accessible::Property::Label(
        "启用 / 停用该外部 MCP 服务",
    )]);
    {
        let ctx = ctx.clone();
        let reload_tx = reload_tx.clone();
        let id = server.id.clone();
        switch.connect_state_set(move |sw, active| {
            sw.set_sensitive(false);
            let store = ctx.store.clone();
            let reload_tx = reload_tx.clone();
            let id = id.clone();
            ctx.runtime.spawn(async move {
                store.toggle_mcp_server(&id, active).await;
                let _ = reload_tx.send(()).await;
            });
            glib::Propagation::Proceed
        });
    }
    controls.append(&switch);

    let probe_button = gtk4::Button::with_label("测活");
    probe_button.add_css_class("flat");
    probe_button.set_valign(Align::Center);
    probe_button.set_tooltip_text(Some("测试连通性并拉取该服务的工具清单"));
    probe_button.update_property(&[gtk4::accessible::Property::Label("测活")]);
    {
        let ctx = ctx.clone();
        let reload_tx = reload_tx.clone();
        let notice = notice.clone();
        let id = server.id.clone();
        let display_title = display_title.clone();
        probe_button.connect_clicked(move |button| {
            button.set_sensitive(false);
            button.set_label("测活中…");
            let store = ctx.store.clone();
            let id = id.clone();
            let display_title = display_title.clone();
            let notice = notice.clone();
            let reload_tx = reload_tx.clone();
            let (result_tx, result_rx) = async_channel::bounded::<Option<McpServerProbeOut>>(1);
            ctx.runtime.spawn(async move {
                let outcome = store.probe_mcp_server(&id).await;
                let _ = result_tx.send(outcome).await;
            });
            glib::spawn_future_local(async move {
                let outcome = result_rx.recv().await.ok().flatten();
                *notice.borrow_mut() = Some(probe_result_notice(&display_title, outcome.as_ref()));
                let _ = reload_tx.try_send(());
            });
        });
    }
    controls.append(&probe_button);

    let edit_button = gtk4::Button::with_label("编辑");
    edit_button.add_css_class("flat");
    edit_button.set_valign(Align::Center);
    edit_button.set_tooltip_text(Some("编辑该外部 MCP 服务配置"));
    edit_button.update_property(&[gtk4::accessible::Property::Label("编辑该外部 MCP 服务配置")]);
    {
        let ctx = ctx.clone();
        let reload_tx = reload_tx.clone();
        let weak_dialog = weak_dialog.clone();
        let server = server.clone();
        edit_button.connect_clicked(move |_| {
            let Some(parent) = weak_dialog.upgrade() else {
                return;
            };
            open_mcp_editor_dialog(&parent, &ctx, Some(&server), reload_trigger(&reload_tx));
        });
    }
    controls.append(&edit_button);

    let delete_button = gtk4::Button::with_label("删除");
    delete_button.add_css_class("flat");
    delete_button.add_css_class("destructive-action");
    delete_button.set_valign(Align::Center);
    delete_button.set_tooltip_text(Some("删除该外部 MCP 服务"));
    delete_button.update_property(&[gtk4::accessible::Property::Label("删除该外部 MCP 服务")]);
    {
        let ctx = ctx.clone();
        let reload_tx = reload_tx.clone();
        let weak_dialog = weak_dialog.clone();
        let id = server.id.clone();
        let display_title = display_title.clone();
        delete_button.connect_clicked(move |_| {
            let ctx = ctx.clone();
            let id = id.clone();
            let reload_tx = reload_tx.clone();
            let parent = weak_dialog
                .upgrade()
                .map(|dialog| dialog.upcast::<gtk4::Widget>());
            crate::dialogs::confirm_dialog(
                parent,
                "删除外部 MCP 服务",
                &format!("确定删除「{display_title}」？该服务的工具将立即下线。"),
                "删除",
                move || {
                    let store = ctx.store.clone();
                    let id = id.clone();
                    let reload_tx = reload_tx.clone();
                    ctx.runtime.spawn(async move {
                        store.delete_mcp_server(&id).await;
                        let _ = reload_tx.send(()).await;
                    });
                },
            );
        });
    }
    controls.append(&delete_button);

    row.add_suffix(&controls);
    row
}

/// 新增 / 编辑外部 MCP 服务表单（`AdwDialog`）：协议、地址、鉴权、密钥、附加请求头、
/// 启停、懒加载与三档审批。密钥框是密码输入，保存后不回显（只展示 has_secret / secret_hint）。
fn open_mcp_editor_dialog(
    parent: &libadwaita::Dialog,
    ctx: &Arc<AppContext>,
    existing: Option<&ExternalMcpServerOut>,
    on_saved: Rc<dyn Fn()>,
) {
    let is_editing = existing.is_some();
    let dialog = libadwaita::Dialog::new();
    dialog.set_title(if is_editing {
        "编辑外部 MCP 服务"
    } else {
        "新增 MCP 服务"
    });
    dialog.set_content_width(560);
    dialog.set_content_height(680);

    let toolbar = libadwaita::ToolbarView::new();
    toolbar.add_top_bar(&libadwaita::HeaderBar::new());

    let root = gtk4::Box::new(Orientation::Vertical, 10);
    root.set_margin_top(14);
    root.set_margin_bottom(14);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let form_box = gtk4::Box::new(Orientation::Vertical, 12);
    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_vexpand(true);
    scroll.set_hexpand(true);
    scroll.set_child(Some(&form_box));
    root.append(&scroll);

    let title_entry = gtk4::Entry::new();
    title_entry.set_placeholder_text(Some("例如：飞书知识库 MCP"));
    title_entry.set_text(existing.map(|server| server.title.as_str()).unwrap_or(""));
    title_entry.update_property(&[gtk4::accessible::Property::Label("显示名称")]);
    form_box.append(&form_field("显示名称", &title_entry));

    let url_entry = gtk4::Entry::new();
    url_entry.set_placeholder_text(Some("https://mcp.example.com/mcp"));
    url_entry.set_text(existing.map(|server| server.url.as_str()).unwrap_or(""));
    url_entry.update_property(&[gtk4::accessible::Property::Label("服务地址")]);
    form_box.append(&form_field("服务地址（HTTPS URL）", &url_entry));

    let transport_dropdown = gtk4::DropDown::from_strings(&TRANSPORT_LABELS);
    transport_dropdown.update_property(&[gtk4::accessible::Property::Label("传输协议")]);
    transport_dropdown.set_selected(dropdown_index(
        &TRANSPORT_IDS,
        existing
            .map(|server| server.resolved_transport().as_str())
            .unwrap_or(TRANSPORT_IDS[0]),
    ));
    form_box.append(&form_field("传输协议", &transport_dropdown));

    let auth_dropdown = gtk4::DropDown::from_strings(&AUTH_LABELS);
    auth_dropdown.update_property(&[gtk4::accessible::Property::Label("鉴权方式")]);
    auth_dropdown.set_selected(dropdown_index(
        &AUTH_IDS,
        existing
            .map(|server| server.resolved_auth_type().as_str())
            .unwrap_or(AUTH_IDS[0]),
    ));
    form_box.append(&form_field("鉴权方式", &auth_dropdown));

    let auth_header_entry = gtk4::Entry::new();
    auth_header_entry.set_placeholder_text(Some("请求头名称（如 X-API-Key）"));
    auth_header_entry.set_text(
        existing
            .map(|server| server.auth_header_name.as_str())
            .filter(|name| !name.trim().is_empty())
            .unwrap_or("X-API-Key"),
    );
    auth_header_entry.update_property(&[gtk4::accessible::Property::Label("鉴权请求头名称")]);
    form_box.append(&form_field("鉴权请求头名称", &auth_header_entry));

    let secret_entry = gtk4::Entry::new();
    secret_entry.set_visibility(false);
    secret_entry.set_input_purpose(gtk4::InputPurpose::Password);
    secret_entry.set_placeholder_text(Some(&secret_placeholder(existing)));
    secret_entry.update_property(&[gtk4::accessible::Property::Label("密钥")]);
    let secret_field = form_field("密钥（加密托管，不回显）", &secret_entry);
    let secret_hint = secret_hint_text(existing);
    if !secret_hint.is_empty() {
        let hint_label = gtk4::Label::new(Some(&secret_hint));
        hint_label.add_css_class("dim-label");
        hint_label.set_xalign(0.0);
        hint_label.set_wrap(true);
        secret_field.append(&hint_label);
    }
    form_box.append(&secret_field);

    let extra_headers_view = gtk4::TextView::new();
    extra_headers_view.set_wrap_mode(gtk4::WrapMode::WordChar);
    extra_headers_view.set_top_margin(6);
    extra_headers_view.set_bottom_margin(6);
    extra_headers_view.set_left_margin(8);
    extra_headers_view.set_right_margin(8);
    extra_headers_view.update_property(&[gtk4::accessible::Property::Label("附加请求头")]);
    let extra_headers_scroll = gtk4::ScrolledWindow::new();
    extra_headers_scroll.set_policy(gtk4::PolicyType::Automatic, gtk4::PolicyType::Automatic);
    extra_headers_scroll.set_min_content_height(84);
    extra_headers_scroll.set_max_content_height(140);
    extra_headers_scroll.set_propagate_natural_height(true);
    extra_headers_scroll.add_css_class("card");
    extra_headers_scroll.set_child(Some(&extra_headers_view));
    let headers_field = form_field("附加请求头（可选）", &extra_headers_scroll);
    let headers_hint = gtk4::Label::new(Some(&extra_headers_hint(existing)));
    headers_hint.add_css_class("dim-label");
    headers_hint.set_xalign(0.0);
    headers_hint.set_wrap(true);
    headers_field.append(&headers_hint);
    form_box.append(&headers_field);

    let enabled_switch = gtk4::Switch::new();
    enabled_switch.set_active(existing.map(|server| server.enabled).unwrap_or(true));
    enabled_switch.set_valign(Align::Center);
    enabled_switch.update_property(&[gtk4::accessible::Property::Label("启用该服务")]);
    form_box.append(&switch_field("启用该服务", &enabled_switch));

    let lazy_load_switch = gtk4::Switch::new();
    lazy_load_switch.set_active(existing.map(|server| server.lazy_load).unwrap_or(true));
    lazy_load_switch.set_valign(Align::Center);
    lazy_load_switch.update_property(&[gtk4::accessible::Property::Label("自动懒加载工具")]);
    form_box.append(&switch_field("自动懒加载工具（推荐）", &lazy_load_switch));

    let approval_labels = approval_mode_labels();
    let approval_dropdown = gtk4::DropDown::from_strings(&approval_labels);
    approval_dropdown.update_property(&[gtk4::accessible::Property::Label("权限与审批策略")]);
    approval_dropdown.set_selected(dropdown_index(
        &APPROVAL_IDS,
        existing
            .map(|server| server.resolved_approval_mode().as_str())
            .unwrap_or(APPROVAL_IDS[0]),
    ));
    form_box.append(&form_field("权限与审批策略", &approval_dropdown));

    let error_label = gtk4::Label::new(None);
    error_label.add_css_class("tone-error");
    error_label.set_xalign(0.0);
    error_label.set_wrap(true);
    error_label.set_visible(false);
    root.append(&error_label);

    let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
    button_row.set_halign(Align::End);
    let cancel_button = gtk4::Button::with_label("取消");
    let save_label = if is_editing { "保存更改" } else { "添加服务" };
    let save_button = gtk4::Button::with_label(save_label);
    save_button.add_css_class("suggested-action");
    button_row.append(&cancel_button);
    button_row.append(&save_button);
    root.append(&button_row);

    toolbar.set_content(Some(&root));
    dialog.set_child(Some(&toolbar));

    let form = Rc::new(McpEditorForm {
        title: title_entry,
        url: url_entry,
        transport: transport_dropdown,
        auth_type: auth_dropdown,
        auth_header_name: auth_header_entry,
        secret: secret_entry,
        extra_headers: extra_headers_view,
        enabled: enabled_switch,
        lazy_load: lazy_load_switch,
        approval_mode: approval_dropdown,
    });

    {
        let weak_dialog = dialog.downgrade();
        cancel_button.connect_clicked(move |_| {
            if let Some(dialog) = weak_dialog.upgrade() {
                dialog.close();
            }
        });
    }

    {
        let ctx = ctx.clone();
        let form = form.clone();
        let weak_dialog = dialog.downgrade();
        let weak_error = error_label.downgrade();
        let weak_save = save_button.downgrade();
        let existing_id = existing.map(|server| server.id.clone());
        save_button.connect_clicked(move |button| {
            let draft = form.draft();
            let request = match build_editor_request(&draft, existing_id.as_deref()) {
                Ok(request) => request,
                Err(message) => {
                    if let Some(error_label) = weak_error.upgrade() {
                        error_label.set_text(&message);
                        error_label.set_visible(true);
                    }
                    return;
                }
            };
            if let Some(error_label) = weak_error.upgrade() {
                error_label.set_visible(false);
            }
            button.set_sensitive(false);
            button.set_label("保存中…");
            let store = ctx.store.clone();
            let (done_tx, done_rx) = async_channel::bounded::<bool>(1);
            ctx.runtime.spawn(async move {
                let ok = match request {
                    McpEditorRequest::Create(payload) => {
                        store.create_mcp_server(payload).await.is_some()
                    }
                    McpEditorRequest::Update { id, payload } => {
                        store.update_mcp_server(&id, payload).await.is_some()
                    }
                };
                let _ = done_tx.send(ok).await;
            });
            let ctx = ctx.clone();
            let weak_dialog = weak_dialog.clone();
            let weak_error = weak_error.clone();
            let weak_save = weak_save.clone();
            let on_saved = on_saved.clone();
            glib::spawn_future_local(async move {
                let ok = done_rx.recv().await.unwrap_or(false);
                if ok {
                    if let Some(dialog) = weak_dialog.upgrade() {
                        dialog.close();
                    }
                    on_saved();
                    return;
                }
                if let Some(button) = weak_save.upgrade() {
                    button.set_sensitive(true);
                    button.set_label(save_label);
                }
                if let Some(error_label) = weak_error.upgrade() {
                    let message = ctx
                        .store
                        .error_message()
                        .unwrap_or_else(|| "保存失败，请稍后重试。".to_string());
                    error_label.set_text(&message);
                    error_label.set_visible(true);
                }
            });
        });
    }

    dialog.present(Some(parent));
}

/// 表单控件束：只在提交时一次性取值 → `McpEditorDraft`。
struct McpEditorForm {
    title: gtk4::Entry,
    url: gtk4::Entry,
    transport: gtk4::DropDown,
    auth_type: gtk4::DropDown,
    auth_header_name: gtk4::Entry,
    secret: gtk4::Entry,
    extra_headers: gtk4::TextView,
    enabled: gtk4::Switch,
    lazy_load: gtk4::Switch,
    approval_mode: gtk4::DropDown,
}

impl McpEditorForm {
    /// 读当前控件值 → 纯数据草稿（枚举落回后端 snake_case 字面量）。
    fn draft(&self) -> McpEditorDraft {
        let buffer = self.extra_headers.buffer();
        let extra_headers_text = buffer
            .text(&buffer.start_iter(), &buffer.end_iter(), false)
            .to_string();
        McpEditorDraft {
            title: self.title.text().to_string(),
            url: self.url.text().to_string(),
            transport: dropdown_id(&TRANSPORT_IDS, self.transport.selected()),
            auth_type: dropdown_id(&AUTH_IDS, self.auth_type.selected()),
            auth_header_name: self.auth_header_name.text().to_string(),
            secret: self.secret.text().to_string(),
            extra_headers_text,
            enabled: self.enabled.is_active(),
            lazy_load: self.lazy_load.is_active(),
            approval_mode: dropdown_id(&APPROVAL_IDS, self.approval_mode.selected()),
        }
    }
}

fn form_field(label_text: &str, widget: &impl IsA<gtk4::Widget>) -> gtk4::Box {
    let field = gtk4::Box::new(Orientation::Vertical, 4);
    let label = gtk4::Label::new(Some(label_text));
    label.add_css_class("caption-heading");
    label.set_xalign(0.0);
    field.append(&label);
    field.append(widget);
    field
}

fn switch_field(label_text: &str, switch: &gtk4::Switch) -> gtk4::Box {
    let row = gtk4::Box::new(Orientation::Horizontal, 8);
    let label = gtk4::Label::new(Some(label_text));
    label.set_xalign(0.0);
    label.set_hexpand(true);
    row.append(&label);
    row.append(switch);
    row
}

/// 密钥框占位文案：编辑且已有密钥时明确「留空保持原密钥（提示）」，永不回显明文。
fn secret_placeholder(existing: Option<&ExternalMcpServerOut>) -> String {
    match existing {
        Some(server) if server.has_secret => {
            let hint = server.secret_hint.trim();
            format!(
                "留空保持原密钥（{}）",
                if hint.is_empty() { "已保存" } else { hint }
            )
        }
        _ => "输入 Token 或密钥（加密托管，不回显）".to_string(),
    }
}

/// 密钥框下方的补充说明：只提已保存与否，不出现任何密文。
fn secret_hint_text(existing: Option<&ExternalMcpServerOut>) -> String {
    match existing {
        Some(server) if server.has_secret => {
            let hint = server.secret_hint.trim();
            if hint.is_empty() {
                "已保存密钥，不回显明文；留空保持不变。".to_string()
            } else {
                format!("已保存密钥（{hint}），不回显明文；留空保持不变。")
            }
        }
        _ => String::new(),
    }
}

/// 附加请求头多行框的说明：编辑态补一句已保存的请求头名字（后端只回名字不回值）。
fn extra_headers_hint(existing: Option<&ExternalMcpServerOut>) -> String {
    let base = "每行一个，格式 name: value；留空表示不设置（编辑时留空 = 保持原值）。";
    match existing {
        Some(server) if !server.extra_header_names.is_empty() => format!(
            "{base}已保存：{}。",
            server.extra_header_names.join("、")
        ),
        _ => base.to_string(),
    }
}

fn approval_mode_labels() -> Vec<&'static str> {
    APPROVAL_MODES
        .iter()
        .map(|mode| mode.display_label())
        .collect()
}

/// 表单草稿：纯数据，便于 `build_*_request` 单独单测（不碰任何 GTK 控件）。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
struct McpEditorDraft {
    title: String,
    url: String,
    transport: String,
    auth_type: String,
    auth_header_name: String,
    secret: String,
    extra_headers_text: String,
    enabled: bool,
    lazy_load: bool,
    approval_mode: String,
}

/// 表单提交请求体：新建 vs 更新（带目标 id）。
#[derive(Debug, Clone, PartialEq, Eq)]
enum McpEditorRequest {
    Create(McpServerCreateRequest),
    Update {
        id: String,
        payload: McpServerUpdateRequest,
    },
}

/// 下拉项 id 数组里的下标（未知值兜底 0，与 core 的 `from_raw` 同口径）。
fn dropdown_index(ids: &[&str], value: &str) -> u32 {
    ids.iter()
        .position(|id| *id == value)
        .unwrap_or(0)
        .try_into()
        .unwrap_or(0)
}

/// `DropDown::selected()` 下标 → 后端枚举字面量（越界兜底首项）。
fn dropdown_id(ids: &[&str], index: u32) -> String {
    ids.get(index as usize)
        .copied()
        .unwrap_or(ids.first().copied().unwrap_or(""))
        .to_string()
}

/// 附加请求头多行文本 → `extra_headers` map：每行 `name: value`，空行忽略，
/// 同一名字后写的覆盖先写的。格式不对时带着行号报错（不发出去、不静默丢行）。
fn parse_extra_headers(text: &str) -> Result<BTreeMap<String, String>, String> {
    let mut headers = BTreeMap::new();
    for (index, raw) in text.lines().enumerate() {
        let line = raw.trim();
        if line.is_empty() {
            continue;
        }
        let Some((name, value)) = line.split_once(':') else {
            return Err(format!(
                "附加请求头第 {} 行缺少「:」，应为 name: value",
                index + 1
            ));
        };
        let name = name.trim();
        let value = value.trim();
        if name.is_empty() {
            return Err(format!("附加请求头第 {} 行缺少名称", index + 1));
        }
        if value.is_empty() {
            return Err(format!("附加请求头第 {} 行缺少取值", index + 1));
        }
        headers.insert(name.to_string(), value.to_string());
    }
    Ok(headers)
}

/// 新建请求体（纯函数）：校验必填项，空的多行框 = `None`（不发该字段）。
fn build_create_request(draft: &McpEditorDraft) -> Result<McpServerCreateRequest, String> {
    let title = require_field(&draft.title, "请填写显示名称")?;
    let url = require_field(&draft.url, "请填写服务地址")?;
    let (auth_header_name, secret) = auth_fields(draft, true)?;
    let headers = parse_extra_headers(&draft.extra_headers_text)?;
    let mut request = McpServerCreateRequest::new(&title, &url);
    request.transport = draft.transport.clone();
    request.auth_type = draft.auth_type.clone();
    request.auth_header_name = auth_header_name;
    request.secret = secret;
    request.extra_headers = if headers.is_empty() {
        None
    } else {
        Some(headers)
    };
    request.enabled = draft.enabled;
    request.lazy_load = draft.lazy_load;
    request.approval_mode = draft.approval_mode.clone();
    Ok(request)
}

/// 更新请求体（纯函数）：密钥留空 = 不发（保持原值），附加请求头留空 = `None`（保持原值；
/// 后端只有显式收到 `{}` 才清空）。
fn build_update_request(draft: &McpEditorDraft) -> Result<McpServerUpdateRequest, String> {
    let title = require_field(&draft.title, "请填写显示名称")?;
    let url = require_field(&draft.url, "请填写服务地址")?;
    let (auth_header_name, secret) = auth_fields(draft, false)?;
    let headers = parse_extra_headers(&draft.extra_headers_text)?;
    Ok(McpServerUpdateRequest {
        title: Some(title),
        transport: Some(draft.transport.clone()),
        url: Some(url),
        auth_type: Some(draft.auth_type.clone()),
        auth_header_name: Some(auth_header_name),
        secret,
        extra_headers: if headers.is_empty() {
            None
        } else {
            Some(headers)
        },
        enabled: Some(draft.enabled),
        lazy_load: Some(draft.lazy_load),
        approval_mode: Some(draft.approval_mode.clone()),
        ..Default::default()
    })
}

/// 按是否编辑态选新建 / 更新请求体。
fn build_editor_request(
    draft: &McpEditorDraft,
    existing_id: Option<&str>,
) -> Result<McpEditorRequest, String> {
    match existing_id {
        Some(id) => build_update_request(draft).map(|payload| McpEditorRequest::Update {
            id: id.to_string(),
            payload,
        }),
        None => build_create_request(draft).map(McpEditorRequest::Create),
    }
}

fn require_field(value: &str, message: &str) -> Result<String, String> {
    let trimmed = value.trim();
    if trimmed.is_empty() {
        Err(message.to_string())
    } else {
        Ok(trimmed.to_string())
    }
}

/// 鉴权两项的归一化：仅 `header` 才发请求头名字（否则发空串清掉旧值）；
/// `require_secret` 为 true（新建）时，非 `none` 鉴权必须填密钥。
fn auth_fields(
    draft: &McpEditorDraft,
    require_secret: bool,
) -> Result<(String, Option<String>), String> {
    let is_header = draft.auth_type == "header";
    let header_name = if is_header {
        require_field(&draft.auth_header_name, "自定义请求头鉴权需填写请求头名称")?
    } else {
        String::new()
    };
    let secret = draft.secret.trim();
    if require_secret && draft.auth_type != "none" && secret.is_empty() {
        return Err("所选鉴权方式需填写密钥".to_string());
    }
    Ok((
        header_name,
        if secret.is_empty() {
            None
        } else {
            Some(secret.to_string())
        },
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 技能回执解析：缺 key 的条目丢弃，缺字段兜底空/假（沿用既有容错口径）。
    #[test]
    fn parse_skills_tolerates_missing_fields() {
        let rows = parse_skills(&json!({
            "skills": [
                { "key": "skill:1", "name": "deadline-queries", "title": "期限查询", "source": "builtin", "enabled": true, "effective": false, "status": "active" },
                { "name": "无 key 条目" },
                { "key": "skill:2" }
            ]
        }));
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[0].key, "skill:1");
        assert!(rows[0].enabled);
        assert!(!rows[0].effective);
        assert_eq!(rows[1].key, "skill:2");
        assert_eq!(rows[1].title, String::new());
        assert!(!rows[1].enabled);
        assert!(parse_skills(&json!({})).is_empty());
    }

    /// 全局审批开关文案：两个模式各有固定标签与切换目标（与核心 `short_label` 同口径）。
    #[test]
    fn global_approval_labels_map_both_modes() {
        assert_eq!(GlobalApprovalMode::Ask.short_label(), "需审批");
        assert_eq!(GlobalApprovalMode::AllowAll.short_label(), "免审批");
        // 抽屉里的标题与说明直接取核心文案，随枚举变更自动跟随。
        assert!(!GlobalApprovalMode::Ask.detail_text().is_empty());
        assert!(!GlobalApprovalMode::AllowAll.detail_text().is_empty());
        assert_eq!(
            dropdown_index(&APPROVAL_IDS, McpApprovalMode::AllowAll.as_str()),
            2
        );
        assert_eq!(dropdown_id(&APPROVAL_IDS, 1), "confirm_all");
        // 未知值兜底首项，不 panic 也不发非法枚举。
        assert_eq!(dropdown_id(&APPROVAL_IDS, 9), "confirm_writes");
        assert_eq!(dropdown_index(&AUTH_IDS, "mtls"), 0);
    }

    /// 上下拉项 id 与核心枚举 `as_str()` 逐个对齐（防两边漂移）。
    #[test]
    fn dropdown_id_tables_match_core_enums() {
        assert_eq!(TRANSPORT_IDS[0], McpTransport::StreamableHttp.as_str());
        assert_eq!(TRANSPORT_IDS[1], McpTransport::Sse.as_str());
        assert_eq!(AUTH_IDS[0], McpAuthType::None.as_str());
        assert_eq!(AUTH_IDS[1], McpAuthType::Bearer.as_str());
        assert_eq!(AUTH_IDS[2], McpAuthType::Header.as_str());
        for (index, mode) in APPROVAL_MODES.iter().enumerate() {
            assert_eq!(APPROVAL_IDS[index], mode.as_str());
        }
        let labels = approval_mode_labels();
        assert_eq!(labels.len(), APPROVAL_IDS.len());
        assert_eq!(labels[2], "放开全部权限（免审批）");
    }

    /// 附加请求头多行解析：空行忽略、首尾空白剪除、值里允许再出现冒号；格式错报行号。
    #[test]
    fn parse_extra_headers_reads_one_per_line() {
        let headers = parse_extra_headers("\n  X-Tenant: acme \nX-Trace: a:b:c\n\n")
            .expect("合法多行");
        assert_eq!(headers.get("X-Tenant").map(String::as_str), Some("acme"));
        assert_eq!(headers.get("X-Trace").map(String::as_str), Some("a:b:c"));
        assert_eq!(headers.len(), 2);

        // 空白 / 空 map。
        assert!(parse_extra_headers("   \n\n").unwrap().is_empty());

        // 缺冒号 / 缺名 / 缺值都报带行号的错，不静默丢行。
        assert!(parse_extra_headers("X-Tenant acme").unwrap_err().contains("第 1 行"));
        assert!(parse_extra_headers("ok: 1\n: acme").unwrap_err().contains("第 2 行"));
        assert!(parse_extra_headers("X-Tenant:").unwrap_err().contains("第 1 行"));
    }

    /// 新建请求体：枚举/开关直接落盘，空多行框不发 `extra_headers`，密钥不进空字段。
    #[test]
    fn build_create_request_fills_fields_and_skips_empty_parts() {
        let draft = McpEditorDraft {
            title: "  飞书知识库 MCP ".to_string(),
            url: " https://example.invalid/mcp ".to_string(),
            transport: McpTransport::Sse.as_str().to_string(),
            auth_type: McpAuthType::Header.as_str().to_string(),
            auth_header_name: " X-API-Key ".to_string(),
            secret: "secret-value".to_string(),
            extra_headers_text: "X-Tenant: acme".to_string(),
            enabled: false,
            lazy_load: false,
            approval_mode: McpApprovalMode::AllowAll.as_str().to_string(),
        };
        let request = build_create_request(&draft).expect("合法草稿");
        assert_eq!(request.title, "飞书知识库 MCP");
        assert_eq!(request.url, "https://example.invalid/mcp");
        assert_eq!(request.transport, "sse");
        assert_eq!(request.auth_type, "header");
        assert_eq!(request.auth_header_name, "X-API-Key");
        assert_eq!(request.secret.as_deref(), Some("secret-value"));
        assert_eq!(
            request
                .extra_headers
                .as_ref()
                .and_then(|headers| headers.get("X-Tenant"))
                .map(String::as_str),
            Some("acme")
        );
        assert!(!request.enabled);
        assert!(!request.lazy_load);
        assert_eq!(request.approval_mode, "allow_all");

        // 无鉴权 + 空附加头：secret / extra_headers 都不上线，请求头名字发空串。
        let bare = build_create_request(&McpEditorDraft {
            title: "虚构服务".to_string(),
            url: "https://example.invalid/mcp".to_string(),
            transport: "streamable_http".to_string(),
            auth_type: "none".to_string(),
            auth_header_name: "X-API-Key".to_string(),
            approval_mode: "confirm_writes".to_string(),
            ..Default::default()
        })
        .expect("合法草稿");
        assert_eq!(bare.secret, None);
        assert_eq!(bare.extra_headers, None);
        assert_eq!(bare.auth_header_name, String::new());

        // 必填校验。
        let missing_title = McpEditorDraft {
            url: "https://example.invalid/mcp".to_string(),
            ..Default::default()
        };
        assert!(build_create_request(&missing_title).is_err());
        let missing_secret = McpEditorDraft {
            title: "虚构服务".to_string(),
            url: "https://example.invalid/mcp".to_string(),
            auth_type: "bearer".to_string(),
            ..Default::default()
        };
        assert!(build_create_request(&missing_secret).is_err());
        let missing_header = McpEditorDraft {
            title: "虚构服务".to_string(),
            url: "https://example.invalid/mcp".to_string(),
            auth_type: "header".to_string(),
            secret: "secret-value".to_string(),
            ..Default::default()
        };
        assert!(build_create_request(&missing_header).is_err());
    }

    /// 更新请求体：密钥留空不发、附加头留空 = `None`（保持原值），只发已设置的字段。
    #[test]
    fn build_update_request_keeps_unspecified_secret_and_headers() {
        let draft = McpEditorDraft {
            title: "虚构服务".to_string(),
            url: "https://example.invalid/mcp".to_string(),
            transport: "streamable_http".to_string(),
            auth_type: "bearer".to_string(),
            auth_header_name: "X-API-Key".to_string(),
            secret: "  ".to_string(),
            extra_headers_text: String::new(),
            enabled: true,
            lazy_load: true,
            approval_mode: "confirm_all".to_string(),
        };
        let request = build_update_request(&draft).expect("合法草稿");
        assert_eq!(request.secret, None);
        assert_eq!(request.extra_headers, None);
        assert_eq!(request.title.as_deref(), Some("虚构服务"));
        assert_eq!(request.approval_mode.as_deref(), Some("confirm_all"));
        assert_eq!(request.auth_header_name.as_deref(), Some(""));
        assert_eq!(request.clear_secret, None);
        // 未设置的字段不上线（后端 exclude_unset 同口径）。
        let encoded = serde_json::to_value(&request).unwrap();
        assert!(encoded.get("secret").is_none());
        assert!(encoded.get("extra_headers").is_none());

        // 填了密钥 / 附加头就上线。
        let filled = build_update_request(&McpEditorDraft {
            secret: "secret-value".to_string(),
            extra_headers_text: "X-Tenant: acme".to_string(),
            ..draft
        })
        .expect("合法草稿");
        assert_eq!(filled.secret.as_deref(), Some("secret-value"));
        assert!(filled.extra_headers.is_some());
    }

    /// 测活提示文案：成功报工具数、失败带后端原因、无回执报通用提示。
    #[test]
    fn probe_result_notice_reports_count_or_reason() {
        let ok = probe_result_notice(
            "虚构服务",
            Some(&McpServerProbeOut {
                ok: true,
                tool_count: 7,
                ..Default::default()
            }),
        );
        assert!(ok.ok);
        assert!(ok.text.contains("7 个工具"));

        let failed = probe_result_notice(
            "虚构服务",
            Some(&McpServerProbeOut {
                ok: false,
                error: "连接超时".to_string(),
                ..Default::default()
            }),
        );
        assert!(!failed.ok);
        assert!(failed.text.contains("连接超时"));

        let no_receipt = probe_result_notice("虚构服务", None);
        assert!(!no_receipt.ok);
        assert!(no_receipt.text.contains("测活失败"));
    }

    /// 服务展示名 / 副标题 / 密钥与附加头提示的兜底与不回显。
    #[test]
    fn server_texts_fall_back_and_never_echo_secret() {
        assert_eq!(server_display_title(" 标题 ", "名字", "s1"), "标题");
        assert_eq!(server_display_title("", " 名字 ", "s1"), "名字");
        assert_eq!(server_display_title("", "", "s1"), "s1");
        assert_eq!(probe_status_label("ok"), "成功");
        assert_eq!(probe_status_label("failed"), "失败");
        assert_eq!(probe_status_label("搬运中"), "搬运中");

        let server = ExternalMcpServerOut {
            id: "s1".to_string(),
            title: "虚构服务".to_string(),
            url: "https://example.invalid/mcp".to_string(),
            transport: "sse".to_string(),
            auth_type: "bearer".to_string(),
            has_secret: true,
            secret_hint: "尾号 1234".to_string(),
            extra_header_names: vec!["X-Tenant".to_string()],
            enabled: true,
            lazy_load: true,
            approval_mode: "allow_all".to_string(),
            last_probe_status: "ok".to_string(),
            tool_count: 3,
            ..Default::default()
        };
        let subtitle = external_server_subtitle(&server);
        assert!(subtitle.contains("https://example.invalid/mcp"));
        assert!(subtitle.contains("SSE"));
        assert!(subtitle.contains("Bearer Token"));
        assert!(subtitle.contains("放开全部权限（免审批）"));
        assert!(subtitle.contains("3 个工具"));
        assert!(subtitle.contains("上次测活：成功"));

        // 密钥框只提提示串，不出现任何明文；附加头提示列出已保存的名字。
        assert!(secret_placeholder(Some(&server)).contains("留空保持原密钥"));
        assert!(secret_placeholder(Some(&server)).contains("尾号 1234"));
        assert!(secret_hint_text(Some(&server)).contains("不回显明文"));
        assert_eq!(secret_hint_text(None), String::new());
        assert!(extra_headers_hint(Some(&server)).contains("X-Tenant"));
        assert!(extra_headers_hint(None).contains("name: value"));

        // 没有密钥时占位文案不承诺「保持原密钥」。
        let plain = ExternalMcpServerOut::default();
        assert!(secret_placeholder(Some(&plain)).contains("不回显"));
        assert_eq!(secret_hint_text(Some(&plain)), String::new());
    }
}
