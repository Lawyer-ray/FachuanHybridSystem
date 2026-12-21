//! Folder browse sheet: list the contract/case binding folder entries and add a
//! picked document/folder as a `@` reference candidate.

use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::sync::Arc;
use std::time::Duration;

use fachuan_core::SessionScope;
use gtk4::prelude::*;
use gtk4::{glib, Align, Orientation};
use serde_json::Value;

use crate::app::AppContext;
use crate::composer::folder_entries_path;
use fachuan_core::mention::MentionCandidate;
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
    let dialog = gtk4::Window::new();
    dialog.set_title(Some("浏览材料"));
    dialog.set_transient_for(Some(window));
    dialog.set_modal(true);
    dialog.set_default_size(520, 520);
    dialog.set_resizable(true);

    let root = gtk4::Box::new(Orientation::Vertical, 8);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let header_row = gtk4::Box::new(Orientation::Horizontal, 8);
    let back_button = gtk4::Button::with_label("返回上级");
    back_button.add_css_class("flat");
    back_button.set_sensitive(false);
    let path_label = gtk4::Label::new(Some(&parity::scope_label(&scope)));
    path_label.add_css_class("heading");
    path_label.set_xalign(0.0);
    path_label.set_hexpand(true);
    path_label.set_ellipsize(gtk4::pango::EllipsizeMode::Start);
    header_row.append(&back_button);
    header_row.append(&path_label);
    root.append(&header_row);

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

    dialog.set_child(Some(&root));

    let (tx, rx) = async_channel::unbounded::<Result<FolderListing, String>>();
    let current_subpath = Rc::new(RefCell::new(String::new()));
    let closed = Rc::new(Cell::new(false));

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

    load(String::new());

    let set_entries = {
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
            back_button.set_sensitive(!listing.parent_subpath.is_empty() || !listing.subpath.is_empty());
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
                let prefix = if candidate.kind == "folder" { "📁 " } else { "📄 " };
                let button = gtk4::Button::with_label(&format!("{prefix}{}", candidate.label));
                button.add_css_class("flat");
                button.set_halign(Align::Fill);
                if let Some(inner) = button.child().and_downcast::<gtk4::Label>() {
                    inner.set_xalign(0.0);
                }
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
    };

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
    {
        let closed = closed.clone();
        dialog.connect_close_request(move |_| {
            closed.set(true);
            glib::Propagation::Proceed
        });
    }

    let set_entries = Rc::new(set_entries);
    {
        let closed = closed.clone();
        let set_entries = set_entries.clone();
        glib::timeout_add_local(Duration::from_millis(50), move || {
            if closed.get() {
                return glib::ControlFlow::Break;
            }
            while let Ok(result) = rx.try_recv() {
                match result {
                    Ok(listing) => set_entries(listing),
                    Err(error) => {
                        while let Some(child) = list_box.first_child() {
                            list_box.remove(&child);
                        }
                        let label = gtk4::Label::new(Some(&format!("加载失败：{error}")));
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

    dialog.present();
}

fn parse_listing(scope: &SessionScope, value: &Value, requested_subpath: &str) -> FolderListing {
    let subpath = value
        .get("subpath")
        .and_then(Value::as_str)
        .unwrap_or(requested_subpath)
        .to_string();
    let parent_subpath = value
        .get("parent_subpath")
        .and_then(Value::as_str)
        .map(str::to_string)
        .unwrap_or_else(|| {
            subpath
                .rsplit_once('/')
                .map(|(parent, _)| parent.to_string())
                .unwrap_or_default()
        });
    let path_display = value
        .get("path_display")
        .and_then(Value::as_str)
        .filter(|text| !text.trim().is_empty())
        .map(str::to_string)
        .unwrap_or_else(|| parity::scope_label(scope));
    FolderListing {
        subpath,
        parent_subpath,
        path_display,
        browsable: value
            .get("browsable")
            .and_then(Value::as_bool)
            .unwrap_or(true),
        message: value
            .get("message")
            .and_then(Value::as_str)
            .map(str::to_string),
        candidates: folder_entry_candidates(scope, value),
    }
}

fn folder_entry_candidates(scope: &SessionScope, value: &serde_json::Value) -> Vec<MentionCandidate> {
    let owner_kind = if scope.kind == fachuan_core::ScopeKind::Case { "case" } else { "contract" };
    let owner_id = scope.ref_id.unwrap_or(0);
    let mut out = Vec::new();
    for key in ["folders", "files"] {
        if let Some(items) = value.get(key).and_then(|v| v.as_array()) {
            for item in items {
                let name = item.get("name").and_then(|v| v.as_str()).unwrap_or("");
                let subpath = item.get("subpath").and_then(|v| v.as_str()).unwrap_or("");
                if name.is_empty() || subpath.is_empty() {
                    continue;
                }
                out.push(MentionCandidate {
                    kind: if key == "folders" { "folder".to_string() } else { "document".to_string() },
                    ref_id: None,
                    label: name.to_string(),
                    sublabel: Some(subpath.to_string()),
                    subpath: Some(subpath.to_string()),
                    owner_kind: owner_kind.to_string(),
                    owner_id,
                });
            }
        }
    }
    out
}
