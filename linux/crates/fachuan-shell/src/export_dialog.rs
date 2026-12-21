//! Export dialog: range/sensitivity preflight, thinking/tool toggles and
//! save-to-file (Markdown or plain text) or copy-plain-text.

use std::rc::Rc;
use std::time::SystemTime;

use fachuan_core::CopilotMessage;
use gtk4::prelude::*;
use gtk4::{Align, Orientation};

use fachuan_core::session_export::{SessionExportOptions as ExportOptions, SessionExporter};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ExportKind {
    Markdown,
    PlainText,
}

/// Copy the plain-text rendering (default options: no thinking, no tools).
pub fn copy_plain_text(messages: &[CopilotMessage], title: &str, on_notice: &Rc<dyn Fn(String)>) {
    let options = ExportOptions {
        include_thinking: false,
        include_tools: false,
        title: title.to_string(),
        ..ExportOptions::default()
    };
    let text = SessionExporter::to_plain_text(messages, &options);
    if let Some(display) = gtk4::gdk::Display::default() {
        display.clipboard().set_text(&text);
        on_notice("已复制纯文本".to_string());
    }
}

/// Open the export dialog for `messages`.
pub fn open_export_dialog(
    window: &libadwaita::ApplicationWindow,
    messages: Vec<CopilotMessage>,
    title: String,
    kind: ExportKind,
    on_notice: Rc<dyn Fn(String)>,
) {
    let dialog = gtk4::Window::new();
    dialog.set_title(Some("导出会话"));
    dialog.set_transient_for(Some(window));
    dialog.set_modal(true);
    dialog.set_default_size(560, 420);
    dialog.set_resizable(true);

    let root = gtk4::Box::new(Orientation::Vertical, 10);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let heading = gtk4::Label::new(Some(match kind {
        ExportKind::Markdown => "导出 Markdown",
        ExportKind::PlainText => "导出纯文本",
    }));
    heading.add_css_class("title-3");
    heading.set_xalign(0.0);
    root.append(&heading);

    let range_notice = gtk4::Label::new(Some(&SessionExporter::range_notice(messages.len(), fachuan_core::message_actions::ExportCompleteness::Partial)));
    range_notice.add_css_class("dim-label");
    range_notice.set_wrap(true);
    range_notice.set_xalign(0.0);
    root.append(&range_notice);

    let thinking_check = gtk4::CheckButton::with_label("包含思考过程（敏感）");
    let tools_check = gtk4::CheckButton::with_label("包含工具调用记录（敏感）");
    root.append(&thinking_check);
    root.append(&tools_check);

    let sensitivity_label = gtk4::Label::new(None);
    sensitivity_label.add_css_class("tone-warn");
    sensitivity_label.set_wrap(true);
    sensitivity_label.set_xalign(0.0);
    sensitivity_label.set_visible(false);
    root.append(&sensitivity_label);

    let preview_note = gtk4::Label::new(Some(
        "导出不包含界面按钮名、隐藏业务协议块与工具参数详情；文件头会再次标注导出范围与敏感性。",
    ));
    preview_note.add_css_class("dim-label");
    preview_note.set_wrap(true);
    preview_note.set_xalign(0.0);
    root.append(&preview_note);

    let button_row = gtk4::Box::new(Orientation::Horizontal, 8);
    button_row.set_halign(Align::End);
    let cancel_button = gtk4::Button::with_label("取消");
    let save_button = gtk4::Button::with_label("保存到文件…");
    save_button.add_css_class("suggested-action");
    button_row.append(&cancel_button);
    button_row.append(&save_button);
    root.append(&button_row);

    dialog.set_child(Some(&root));

    let refresh_notice = {
        let thinking_check = thinking_check.clone();
        let tools_check = tools_check.clone();
        let sensitivity_label = sensitivity_label.clone();
        move || {
            let notice = SessionExporter::sensitivity_notice(
                thinking_check.is_active(),
                tools_check.is_active(),
            );
            match notice {
                Some(text) => {
                    sensitivity_label.set_text(&text);
                    sensitivity_label.set_visible(true);
                }
                None => {
                    sensitivity_label.set_text("");
                    sensitivity_label.set_visible(false);
                }
            }
        }
    };
    let refresh_rc = Rc::new(refresh_notice);
    {
        let refresh = refresh_rc.clone();
        thinking_check.connect_toggled(move |_| refresh());
    }
    {
        let refresh = refresh_rc.clone();
        tools_check.connect_toggled(move |_| refresh());
    }

    {
        let dialog = dialog.clone();
        cancel_button.connect_clicked(move |_| dialog.close());
    }
    {
        let dialog = dialog.clone();
        let window = window.clone();
        let messages = Rc::new(messages);
        let title = title.clone();
        let on_notice = on_notice.clone();
        let thinking_check = thinking_check.clone();
        let tools_check = tools_check.clone();
        let refresh = refresh_rc.clone();
        save_button.connect_clicked(move |_| {
            refresh();
            let options = ExportOptions {
                include_thinking: thinking_check.is_active(),
                include_tools: tools_check.is_active(),
                title: title.clone(),
                ..ExportOptions::default()
            };
            let content = match kind {
                ExportKind::Markdown => SessionExporter::to_markdown(&messages, &options),
                ExportKind::PlainText => SessionExporter::to_plain_text(&messages, &options),
            };
            let filename = SessionExporter::filename(SystemTime::now().duration_since(std::time::UNIX_EPOCH).map(|d| d.as_secs() as i64).unwrap_or(0));
            let file_dialog = gtk4::FileDialog::new();
            file_dialog.set_initial_name(Some(&filename));
            let on_notice = on_notice.clone();
            let dialog_ref = dialog.clone();
            file_dialog.save(
                Some(&window),
                None::<&gtk4::gio::Cancellable>,
                move |result| {
                    let Ok(file) = result else {
                        return;
                    };
                    let Some(path) = file.path() else {
                        on_notice("导出失败：无法写入目标路径".to_string());
                        return;
                    };
                    match std::fs::write(&path, content.as_bytes()) {
                        Ok(_) => on_notice("已导出到文件".to_string()),
                        Err(_) => on_notice("导出失败：无法写入目标文件".to_string()),
                    }
                    dialog_ref.close();
                },
            );
        });
    }

    dialog.present();
}

