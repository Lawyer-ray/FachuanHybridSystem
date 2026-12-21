//! Skill drawer: list skills grouped by scope source and toggle them on/off.

use std::rc::Rc;
use std::sync::Arc;
use std::time::Duration;

use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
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
    let dialog = gtk4::Window::new();
    dialog.set_title(Some("技能"));
    dialog.set_transient_for(Some(window));
    dialog.set_modal(true);
    dialog.set_default_size(720, 640);
    dialog.set_resizable(true);

    let root = gtk4::Box::new(Orientation::Vertical, 8);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let header_row = gtk4::Box::new(Orientation::Horizontal, 8);
    let heading = gtk4::Label::new(Some("技能"));
    heading.add_css_class("title-3");
    heading.set_xalign(0.0);
    heading.set_hexpand(true);
    header_row.append(&heading);
    let refresh_button = gtk4::Button::with_label("刷新");
    refresh_button.add_css_class("flat");
    header_row.append(&refresh_button);
    root.append(&header_row);

    let hint = gtk4::Label::new(Some("启用的技能可在输入框用 /skill:<名称> 使用；未生效的技能可能被上层同源技能覆盖。"));
    hint.add_css_class("dim-label");
    hint.set_xalign(0.0);
    hint.set_wrap(true);
    root.append(&hint);

    let list_box = gtk4::Box::new(Orientation::Vertical, 6);
    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_vexpand(true);
    scroll.set_hexpand(true);
    scroll.set_child(Some(&list_box));
    root.append(&scroll);
    dialog.set_child(Some(&root));

    let (tx, rx) = async_channel::unbounded::<Result<Vec<SkillRow>, String>>();
    let closed = Rc::new(std::cell::Cell::new(false));
    {
        let closed = closed.clone();
        dialog.connect_close_request(move |_| {
            closed.set(true);
            glib::Propagation::Proceed
        });
    }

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
    load();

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
                label.set_margin_top(16);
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
                let group_label = gtk4::Label::new(Some(source_label(&source)));
                group_label.add_css_class("heading");
                group_label.set_xalign(0.0);
                group_label.set_margin_top(6);
                list_box.append(&group_label);
                for row in rows.iter().filter(|row| row.source == source) {
                    list_box.append(&skill_row(row, &ctx, &load));
                }
            }
        })
    };

    {
        let closed = closed.clone();
        let rebuild = rebuild.clone();
        glib::timeout_add_local(Duration::from_millis(50), move || {
            if closed.get() {
                return glib::ControlFlow::Break;
            }
            while let Ok(result) = rx.try_recv() {
                match result {
                    Ok(rows) => rebuild(rows),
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
            glib::ControlFlow::Continue
        });
    }

    {
        let load = load.clone();
        refresh_button.connect_clicked(move |_| load());
    }

    dialog.present();
}

fn skill_row(row: &SkillRow, ctx: &Arc<AppContext>, load: &Rc<dyn Fn()>) -> gtk4::Widget {
    let box_ = gtk4::Box::new(Orientation::Horizontal, 8);
    box_.add_css_class("bubble-tool");
    box_.set_margin_top(2);
    box_.set_margin_bottom(2);

    let text_box = gtk4::Box::new(Orientation::Vertical, 2);
    text_box.set_hexpand(true);
    let title_row = gtk4::Box::new(Orientation::Horizontal, 6);
    let title_text = if row.title.trim().is_empty() {
        row.name.clone()
    } else {
        format!("{}（{}）", row.title.trim(), row.name)
    };
    let title = gtk4::Label::new(Some(&title_text));
    title.add_css_class("heading");
    title.set_xalign(0.0);
    title.set_ellipsize(gtk4::pango::EllipsizeMode::End);
    title_row.append(&title);

    let enabled_badge = gtk4::Label::new(Some(if row.enabled { "已启用" } else { "已停用" }));
    enabled_badge.add_css_class("chip");
    enabled_badge.add_css_class(if row.enabled { "chip-cite" } else { "chip-meta" });
    title_row.append(&enabled_badge);

    if row.enabled {
        let effective_badge = gtk4::Label::new(Some(if row.effective {
            "生效中"
        } else {
            "未生效（被覆盖）"
        }));
        effective_badge.add_css_class("chip");
        effective_badge.add_css_class(if row.effective {
            "chip-meta"
        } else {
            "chip-warn"
        });
        title_row.append(&effective_badge);
    }
    if !row.status.trim().is_empty() && row.status != "active" && row.status != "published" {
        let status_badge = gtk4::Label::new(Some(&row.status));
        status_badge.add_css_class("chip");
        status_badge.add_css_class("chip-meta");
        title_row.append(&status_badge);
    }
    text_box.append(&title_row);
    if !row.description.trim().is_empty() {
        let description = gtk4::Label::new(Some(&row.description));
        description.add_css_class("dim-label");
        description.set_xalign(0.0);
        description.set_wrap(true);
        description.set_max_width_chars(60);
        text_box.append(&description);
    }
    box_.append(&text_box);

    let switch = gtk4::Switch::new();
    switch.set_active(row.enabled);
    switch.set_valign(Align::Center);
    switch.set_tooltip_text(Some("启用 / 停用技能"));
    {
        let ctx = ctx.clone();
        let key = row.key.clone();
        let (done_tx, done_rx) = async_channel::unbounded::<()>();
        switch.connect_state_set(move |_, active| {
            let client = ctx.client.clone();
            let key = key.clone();
            let done_tx = done_tx.clone();
            ctx.runtime.spawn(async move {
                let _ = client
                    .patch::<Value, _>(
                        &format!("agent/skills/{key}"),
                        &json!({ "enabled": active }),
                    )
                    .await;
                let _ = done_tx.send(()).await;
            });
            glib::Propagation::Proceed
        });
        let load_for_poll = load.clone();
        glib::timeout_add_local(std::time::Duration::from_millis(200), move || {
            while done_rx.try_recv().is_ok() {
                (load_for_poll)();
            }
            glib::ControlFlow::Continue
        });
    }
    box_.append(&switch);
    box_.upcast()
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
