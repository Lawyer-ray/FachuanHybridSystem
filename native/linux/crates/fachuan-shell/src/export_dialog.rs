//! Export dialog (`AdwDialog`): range/sensitivity preflight, thinking/tool
//! toggles and portal-safe save-to-file (`gio::File::replace_contents_async`)
//! or copy-plain-text.

use std::rc::Rc;
use std::time::SystemTime;

use fachuan_core::session_export::{SessionExportOptions as ExportOptions, SessionExporter};
use fachuan_core::CopilotMessage;
use gtk4::prelude::*;
use gtk4::{Align, Orientation};
use libadwaita::prelude::*;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ExportKind {
    Markdown,
    PlainText,
}

/// 导出保存对话框的初始文件名：纯文本把 `.md` 换成 `.txt`（UX-211b）。
fn export_filename(kind: ExportKind, now_unix: i64) -> String {
    match kind {
        ExportKind::Markdown => SessionExporter::filename(now_unix),
        ExportKind::PlainText => {
            let base = SessionExporter::filename(now_unix);
            format!("{}.txt", base.strip_suffix(".md").unwrap_or(&base))
        }
    }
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
    let dialog = libadwaita::Dialog::new();
    dialog.set_title(match kind {
        ExportKind::Markdown => "导出 Markdown",
        ExportKind::PlainText => "导出纯文本",
    });
    dialog.set_content_width(540);

    let toolbar = libadwaita::ToolbarView::new();
    toolbar.add_top_bar(&libadwaita::HeaderBar::new());

    let root = gtk4::Box::new(Orientation::Vertical, 12);
    root.set_margin_top(16);
    root.set_margin_bottom(16);
    root.set_margin_start(16);
    root.set_margin_end(16);

    let range_notice = gtk4::Label::new(Some(&SessionExporter::range_notice(
        messages.len(),
        fachuan_core::message_actions::ExportCompleteness::Partial,
    )));
    range_notice.add_css_class("dim-label");
    range_notice.set_wrap(true);
    range_notice.set_xalign(0.0);
    root.append(&range_notice);

    let options_group = libadwaita::PreferencesGroup::new();
    let thinking_row = libadwaita::SwitchRow::new();
    thinking_row.set_title("包含思考过程（敏感）");
    let tools_row = libadwaita::SwitchRow::new();
    tools_row.set_title("包含工具调用记录（敏感）");
    options_group.add(&thinking_row);
    options_group.add(&tools_row);
    root.append(&options_group);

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

    toolbar.set_content(Some(&root));
    dialog.set_child(Some(&toolbar));

    let refresh_rc = Rc::new({
        let thinking_row = thinking_row.clone();
        let tools_row = tools_row.clone();
        let sensitivity_label = sensitivity_label.clone();
        move || {
            let notice = SessionExporter::sensitivity_notice(
                thinking_row.is_active(),
                tools_row.is_active(),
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
    });
    {
        let refresh = refresh_rc.clone();
        thinking_row.connect_active_notify(move |_| refresh());
    }
    {
        let refresh = refresh_rc.clone();
        tools_row.connect_active_notify(move |_| refresh());
    }
    {
        let dialog = dialog.clone();
        cancel_button.connect_clicked(move |_| {
            dialog.close();
        });
    }
    {
        let dialog = dialog.clone();
        let window = window.clone();
        let messages = Rc::new(messages);
        let title = title.clone();
        let on_notice = on_notice.clone();
        let thinking_row = thinking_row.clone();
        let tools_row = tools_row.clone();
        let refresh = refresh_rc.clone();
        save_button.connect_clicked(move |_| {
            refresh();
            let options = ExportOptions {
                include_thinking: thinking_row.is_active(),
                include_tools: tools_row.is_active(),
                title: title.clone(),
                ..ExportOptions::default()
            };
            let content = match kind {
                ExportKind::Markdown => SessionExporter::to_markdown(&messages, &options),
                ExportKind::PlainText => SessionExporter::to_plain_text(&messages, &options),
            };
            let now = SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map(|d| d.as_secs() as i64)
                .unwrap_or(0);
            // 扩展名兜底：`SessionExporter::filename` 恒定 `.md`，
            // 纯文本导出要换成 `.txt`，否则对话框会把存盘名建议成 `.md`（UX-211）。
            let filename = export_filename(kind, now);
            let file_dialog = gtk4::FileDialog::new();
            file_dialog.set_initial_name(Some(&filename));
            file_dialog.set_accept_label(Some("导出"));
            // 文件类型过滤器：按导出格式限定扩展名，避免存成其它后缀。
            // 用 `add_suffix` 而不是 `add_pattern`：后缀匹配大小写不敏感，`*.md` 会漏掉 `.MD`（UX-211b）。
            let (filter_name, filter_suffix) = match kind {
                ExportKind::Markdown => ("Markdown (*.md)", "md"),
                ExportKind::PlainText => ("纯文本 (*.txt)", "txt"),
            };
            let extension_filter = gtk4::FileFilter::new();
            extension_filter.set_name(Some(filter_name));
            extension_filter.add_suffix(filter_suffix);
            let filters = gtk4::gio::ListStore::new::<gtk4::FileFilter>();
            filters.append(&extension_filter);
            file_dialog.set_filters(Some(&filters));
            file_dialog.set_default_filter(Some(&extension_filter));
            let on_notice = on_notice.clone();
            let dialog_ref = dialog.clone();
            file_dialog.save(
                Some(&window),
                None::<&gtk4::gio::Cancellable>,
                move |result| {
                    let Ok(file) = result else {
                        return;
                    };
                    // Use GIO async write so Flatpak Document Portal and GVFS
                    // destinations work seamlessly without requiring a raw path.
                    let on_notice_write = on_notice.clone();
                    let dialog_close = dialog_ref.clone();
                    file.replace_contents_async(
                        content.into_bytes(),
                        None,
                        false,
                        gtk4::gio::FileCreateFlags::REPLACE_DESTINATION,
                        None::<&gtk4::gio::Cancellable>,
                        move |write_result| match write_result {
                            Ok(_) => {
                                on_notice_write("已导出到文件".to_string());
                                dialog_close.close();
                            }
                            Err(_) => {
                                on_notice_write("导出失败：无法写入目标文件".to_string());
                            }
                        },
                    );
                },
            );
        });
    }

    dialog.present(Some(window));
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 纯文本导出的建议文件名只能有一个扩展名，不能是 `x.md.txt`（UX-211b）。
    #[test]
    fn export_filename_swaps_md_to_txt() {
        let md = export_filename(ExportKind::Markdown, 1_700_000_000);
        assert!(md.ends_with(".md"));
        let txt = export_filename(ExportKind::PlainText, 1_700_000_000);
        assert!(txt.ends_with(".txt"));
        assert_eq!(txt, format!("{}.txt", md.trim_end_matches(".md")));
    }
}
