//! Folder browse sheet (`AdwDialog`): list the contract/case binding folder
//! entries and add a picked document/folder as a `@` reference candidate.
//! Pure event-driven async via `glib::spawn_future_local`.

use std::cell::RefCell;
use std::rc::Rc;
use std::sync::Arc;

use fachuan_core::mention::MentionCandidate;
use fachuan_core::SessionScope;
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use libadwaita::prelude::*;
use serde_json::Value;

use crate::app::AppContext;
use crate::composer::folder_entries_path;
use crate::parity;

struct FolderListing {
    subpath: String,
    parent_subpath: String,
    path_display: String,
    browsable: bool,
    message: Option<String>,
    candidates: Vec<MentionCandidate>,
}

pub fn open_folder_sheet(
    window: &libadwaita::ApplicationWindow,
    ctx: Arc<AppContext>,
    scope: SessionScope,
    on_pick: Rc<dyn Fn(MentionCandidate)>,
) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("浏览材料");
    dialog.set_content_width(540);
    dialog.set_content_height(520);

    let toolbar = libadwaita::ToolbarView::new();
    let header = libadwaita::HeaderBar::new();
    let back_button = gtk4::Button::from_icon_name("go-previous-symbolic");
    back_button.set_tooltip_text(Some("返回上级"));
    // 图标按钮无可见文字：补 a11y 名称，沿用 tooltip 文案。
    back_button.update_property(&[gtk4::accessible::Property::Label("返回上级")]);
    back_button.set_sensitive(false);
    header.pack_start(&back_button);
    toolbar.add_top_bar(&header);

    let root = gtk4::Box::new(Orientation::Vertical, 8);
    root.set_margin_top(12);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let path_label = gtk4::Label::new(Some(&parity::scope_label(&scope)));
    path_label.add_css_class("heading");
    path_label.set_xalign(0.0);
    path_label.set_ellipsize(gtk4::pango::EllipsizeMode::Start);
    root.append(&path_label);

    let hint = gtk4::Label::new(Some("点击文件将添加到输入框引用；点击文件夹继续浏览。"));
    hint.add_css_class("dim-label");
    hint.set_xalign(0.0);
    hint.set_wrap(true);
    root.append(&hint);

    let list_box = gtk4::Box::new(Orientation::Vertical, 2);
    let scroll = gtk4::ScrolledWindow::new();
    scroll.set_policy(gtk4::PolicyType::Never, gtk4::PolicyType::Automatic);
    scroll.set_vexpand(true);
    scroll.set_hexpand(true);
    scroll.set_child(Some(&list_box));
    root.append(&scroll);

    toolbar.set_content(Some(&root));
    dialog.set_child(Some(&toolbar));

    let (tx, rx) = async_channel::unbounded::<Result<FolderListing, String>>();
    let current_subpath = Rc::new(RefCell::new(String::new()));

    let load: Rc<dyn Fn(String)> = {
        let ctx = ctx.clone();
        let scope = scope.clone();
        let tx = tx.clone();
        Rc::new(move |subpath: String| {
            let Some(path) = folder_entries_path(&scope) else {
                return;
            };
            let client = ctx.client.clone();
            let tx = tx.clone();
            let scope_for_task = scope.clone();
            ctx.runtime.spawn(async move {
                let mut params: Vec<(&str, String)> = Vec::new();
                if !subpath.is_empty() {
                    params.push(("subpath", subpath.clone()));
                }
                let result = match client.get::<Value>(&path, &params).await {
                    Ok(value) => Ok(parse_listing(&scope_for_task, &value, &subpath)),
                    Err(error) => Err(error.to_string()),
                };
                let _ = tx.send(result).await;
            });
        })
    };

    let set_entries = Rc::new({
        let list_box = list_box.clone();
        let path_label = path_label.clone();
        let back_button = back_button.clone();
        let current_subpath = current_subpath.clone();
        let on_pick = on_pick.clone();
        let dialog = dialog.clone();
        let load = load.clone();
        move |listing: FolderListing| {
            while let Some(child) = list_box.first_child() {
                list_box.remove(&child);
            }
            if !listing.path_display.is_empty() {
                path_label.set_text(&listing.path_display);
            }
            *current_subpath.borrow_mut() = listing.subpath.clone();
            back_button
                .set_sensitive(!listing.parent_subpath.is_empty() || !listing.subpath.is_empty());
            if !listing.browsable {
                let message = listing
                    .message
                    .clone()
                    .filter(|value| !value.trim().is_empty())
                    .unwrap_or_else(|| "该归属没有可浏览的文件夹".to_string());
                let label = gtk4::Label::new(Some(&message));
                label.add_css_class("dim-label");
                label.set_wrap(true);
                label.set_xalign(0.0);
                label.set_margin_top(12);
                list_box.append(&label);
                return;
            }
            if listing.candidates.is_empty() {
                let label = gtk4::Label::new(Some("此目录为空"));
                label.add_css_class("dim-label");
                label.set_xalign(0.0);
                label.set_margin_top(12);
                list_box.append(&label);
                return;
            }
            for candidate in listing.candidates {
                let row_box = gtk4::Box::new(Orientation::Horizontal, 8);
                let icon_name = if candidate.kind == "folder" {
                    "folder-symbolic"
                } else {
                    "text-x-generic-symbolic"
                };
                let icon = gtk4::Image::from_icon_name(icon_name);
                let label = gtk4::Label::new(Some(&candidate.label));
                label.set_xalign(0.0);
                label.set_hexpand(true);
                label.set_ellipsize(gtk4::pango::EllipsizeMode::End);
                row_box.append(&icon);
                row_box.append(&label);

                let button = gtk4::Button::new();
                button.set_child(Some(&row_box));
                button.add_css_class("flat");
                button.set_halign(Align::Fill);
                if candidate.kind == "folder" {
                    let subpath = candidate.subpath.clone().unwrap_or_default();
                    let load = load.clone();
                    button.connect_clicked(move |_| load(subpath.clone()));
                } else {
                    let on_pick = on_pick.clone();
                    let dialog = dialog.clone();
                    button.connect_clicked(move |_| {
                        on_pick(candidate.clone());
                        dialog.close();
                    });
                }
                list_box.append(&button);
            }
        }
    });

    {
        let load = load.clone();
        let current_subpath = current_subpath.clone();
        back_button.connect_clicked(move |_| {
            let subpath = current_subpath.borrow().clone();
            let parent = subpath
                .rsplit_once('/')
                .map(|(parent, _)| parent.to_string())
                .unwrap_or_default();
            load(parent);
        });
    }

    let weak_list = list_box.downgrade();
    let weak_dialog = dialog.downgrade();
    glib::spawn_future_local(async move {
        while let Ok(result) = rx.recv().await {
            if weak_dialog.upgrade().is_none() {
                break;
            }
            match result {
                Ok(listing) => set_entries(listing),
                Err(error) => {
                    if let Some(list_box) = weak_list.upgrade() {
                        while let Some(child) = list_box.first_child() {
                            list_box.remove(&child);
                        }
                        let label = gtk4::Label::new(Some(&format!("读取目录失败：{error}")));
                        label.add_css_class("tone-error");
                        label.set_wrap(true);
                        label.set_xalign(0.0);
                        list_box.append(&label);
                    }
                }
            }
        }
    });

    load(String::new());
    dialog.present(Some(window));
}

fn parse_listing(scope: &SessionScope, value: &Value, requested_subpath: &str) -> FolderListing {
    let browsable = value
        .get("browsable")
        .and_then(Value::as_bool)
        .unwrap_or(true);
    let subpath = value
        .get("subpath")
        .and_then(Value::as_str)
        .unwrap_or(requested_subpath)
        .to_string();
    let parent_subpath = value
        .get("parent_subpath")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let path_display = value
        .get("path_display")
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_string();
    let message = value
        .get("message")
        .and_then(Value::as_str)
        .map(str::to_string);
    let owner_kind = if scope.kind == fachuan_core::ScopeKind::Case {
        "case"
    } else {
        "contract"
    };
    let owner_id = scope.ref_id.unwrap_or(0);
    let mut candidates = Vec::new();
    if let Some(folders) = value.get("folders").and_then(Value::as_array) {
        for folder in folders {
            let name = folder.get("name").and_then(Value::as_str).unwrap_or("");
            let sp = folder.get("subpath").and_then(Value::as_str).unwrap_or("");
            if name.is_empty() || sp.is_empty() {
                continue;
            }
            candidates.push(MentionCandidate {
                kind: "folder".to_string(),
                ref_id: None,
                label: name.to_string(),
                sublabel: Some(sp.to_string()),
                subpath: Some(sp.to_string()),
                owner_kind: owner_kind.to_string(),
                owner_id,
            });
        }
    }
    if let Some(files) = value.get("files").and_then(Value::as_array) {
        for file in files {
            let name = file.get("name").and_then(Value::as_str).unwrap_or("");
            let sp = file.get("subpath").and_then(Value::as_str).unwrap_or("");
            if name.is_empty() || sp.is_empty() {
                continue;
            }
            candidates.push(MentionCandidate {
                kind: "document".to_string(),
                ref_id: None,
                label: name.to_string(),
                sublabel: Some(sp.to_string()),
                subpath: Some(sp.to_string()),
                owner_kind: owner_kind.to_string(),
                owner_id,
            });
        }
    }
    FolderListing {
        subpath,
        parent_subpath,
        path_display,
        browsable,
        message,
        candidates,
    }
}
