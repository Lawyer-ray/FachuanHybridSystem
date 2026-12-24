//! Skill drawer (`AdwDialog`): list skills grouped by scope source and toggle
//! them on/off using event-driven `glib::spawn_future_local` (zero timer leaks).

use std::rc::Rc;
use std::sync::Arc;

use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use libadwaita::prelude::*;
use serde_json::{json, Value};

use crate::app::AppContext;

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

pub fn open_skill_drawer(window: &libadwaita::ApplicationWindow, ctx: Arc<AppContext>) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("技能");
    dialog.set_content_width(720);
    dialog.set_content_height(640);

    let toolbar = libadwaita::ToolbarView::new();
    let header = libadwaita::HeaderBar::new();
    let refresh_button = gtk4::Button::from_icon_name("view-refresh-symbolic");
    refresh_button.set_tooltip_text(Some("刷新技能列表"));
    // 图标按钮无可见文字：补 a11y 名称，沿用 tooltip 文案。
    refresh_button.update_property(&[gtk4::accessible::Property::Label("刷新技能列表")]);
    header.pack_end(&refresh_button);
    toolbar.add_top_bar(&header);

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

    toolbar.set_content(Some(&root));
    dialog.set_child(Some(&toolbar));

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

    {
        let load = load.clone();
        refresh_button.connect_clicked(move |_| load());
    }

    let loading = gtk4::Label::new(Some("正在加载技能…"));
    loading.add_css_class("dim-label");
    loading.set_xalign(0.0);
    list_box.append(&loading);

    load();
    dialog.present(Some(window));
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
        let badge = gtk4::Label::new(Some("被覆盖"));
        badge.add_css_class("chip");
        badge.add_css_class("chip-warn");
        badges.append(&badge);
    }
    if !row.status.trim().is_empty() && row.status != "active" && row.status != "published" {
        let status_badge = gtk4::Label::new(Some(&row.status));
        status_badge.add_css_class("chip");
        status_badge.add_css_class("chip-meta");
        badges.append(&status_badge);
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
