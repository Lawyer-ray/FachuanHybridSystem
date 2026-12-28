//! Export dialog (`AdwDialog`): range/sensitivity preflight, thinking/tool
//! toggles and portal-safe save-to-file (`gio::File::replace_contents_async`)
//! or copy-plain-text.

use std::rc::Rc;
use std::time::SystemTime;

use fachuan_core::docx_export::{DocxTrackChangesExporter, DocxTrackChangesExporterError};
use fachuan_core::session_export::{SessionExportOptions as ExportOptions, SessionExporter};
use fachuan_core::{CopilotMessage, MessageRole};
use gtk4::prelude::*;
use gtk4::{Align, Orientation};
use libadwaita::prelude::*;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ExportKind {
    Markdown,
    PlainText,
    /// 最近一条助手回答 → `.docx`（Word 修订容器）：不进会话文本选项弹层。
    Docx,
}

/// 导出保存对话框的初始文件名：纯文本把 `.md` 换成 `.txt`（UX-211b）；
/// Word 走单篇回答命名 `回答-<时间戳>.docx`。
fn export_filename(kind: ExportKind, now_unix: i64) -> String {
    match kind {
        ExportKind::Markdown => SessionExporter::filename(now_unix),
        ExportKind::PlainText => {
            let base = SessionExporter::filename(now_unix);
            format!("{}.txt", base.strip_suffix(".md").unwrap_or(&base))
        }
        ExportKind::Docx => docx_filename(now_unix),
    }
}

/// `20240101-1430` 形式的时间戳，用作导出文件名后缀（与 `SessionExporter::filename` 同口径）。
pub(crate) fn filename_stamp(now_unix: i64) -> String {
    let days = now_unix.div_euclid(86400);
    let secs = now_unix.rem_euclid(86400);
    let (year, month, day) = civil_from_days(days);
    format!(
        "{year:04}{month:02}{day:02}-{:02}{:02}",
        secs / 3600,
        (secs % 3600) / 60
    )
}

/// `2024-01-01T14:30:00Z` 形式（`w:date` / `dcterms:created` 的 ISO-8601 UTC）。
pub(crate) fn iso8601_utc(now_unix: i64) -> String {
    let days = now_unix.div_euclid(86400);
    let secs = now_unix.rem_euclid(86400);
    let (year, month, day) = civil_from_days(days);
    format!(
        "{year:04}-{month:02}-{day:02}T{:02}:{:02}:{:02}Z",
        secs / 3600,
        (secs % 3600) / 60,
        secs % 60
    )
}

/// 自 1970-01-01 起的超天数 → (年, 月, 日)，与 `fachuan_core::session_export` 同算法。
fn civil_from_days(z: i64) -> (i64, i64, i64) {
    let z = z + 719468;
    let era = if z >= 0 { z } else { z - 146096 } / 146097;
    let doe = z - era * 146097;
    let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    let y = yoe + era * 400;
    let doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    let mp = (5 * doy + 2) / 153;
    let d = doy - (153 * mp + 2) / 5 + 1;
    let m = if mp < 10 { mp + 3 } else { mp - 9 };
    (if m <= 2 { y + 1 } else { y }, m, d)
}

fn docx_filename(now_unix: i64) -> String {
    format!("回答-{}.docx", filename_stamp(now_unix))
}

/// 最近一条可导出的助手回答（非空、非工具行）：`.docx` 只导这一篇。
fn latest_assistant_markdown(messages: &[CopilotMessage]) -> Option<String> {
    messages
        .iter()
        .rev()
        .filter(|message| message.role == MessageRole::Assistant)
        .map(|message| message.content.trim())
        .find(|content| !content.is_empty())
        .map(str::to_string)
}

/// 回答 Markdown → `.docx` 字节：模板正文 = 回答全文，本次不带修订条目（容器仍是 Word 修订形态）。
fn docx_bytes(
    markdown: &str,
    date_iso: &str,
) -> Result<Vec<u8>, DocxTrackChangesExporterError> {
    DocxTrackChangesExporter::export_with_body(
        None,
        markdown,
        &[],
        DocxTrackChangesExporter::DEFAULT_AUTHOR,
        date_iso,
    )
}

/// 把字节写进用户选定的文件（GIO 异步，兼容 Flatpak Document Portal 与 GVFS）。
pub fn save_bytes_via_dialog<P: IsA<gtk4::Window>>(
    parent: Option<&P>,
    initial_name: &str,
    filter_name: &str,
    suffix: &str,
    bytes: Vec<u8>,
    on_notice: Rc<dyn Fn(String)>,
) {
    let file_dialog = gtk4::FileDialog::new();
    file_dialog.set_initial_name(Some(initial_name));
    file_dialog.set_accept_label(Some("导出"));
    // 用 `add_suffix` 而不是 `add_pattern`：后缀匹配大小写不敏感（UX-211b）。
    let filter = gtk4::FileFilter::new();
    filter.set_name(Some(filter_name));
    filter.add_suffix(suffix);
    let filters = gtk4::gio::ListStore::new::<gtk4::FileFilter>();
    filters.append(&filter);
    file_dialog.set_filters(Some(&filters));
    file_dialog.set_default_filter(Some(&filter));
    file_dialog.save(
        parent,
        None::<&gtk4::gio::Cancellable>,
        move |result| {
            let Ok(file) = result else {
                return;
            };
            let on_notice_write = on_notice.clone();
            file.replace_contents_async(
                bytes,
                None,
                false,
                gtk4::gio::FileCreateFlags::REPLACE_DESTINATION,
                None::<&gtk4::gio::Cancellable>,
                move |write_result| match write_result {
                    Ok(_) => on_notice_write("已导出到文件".to_string()),
                    Err(_) => on_notice_write("导出失败：无法写入目标文件".to_string()),
                },
            );
        },
    );
}

/// 导出最近一条助手回答为 `.docx`；没有回答时只提示「当前没有可导出的回答」。
pub fn export_answer_docx(
    window: &libadwaita::ApplicationWindow,
    messages: &[CopilotMessage],
    on_notice: Rc<dyn Fn(String)>,
) {
    let Some(markdown) = latest_assistant_markdown(messages) else {
        on_notice("当前没有可导出的回答".to_string());
        return;
    };
    let now = unix_now();
    let bytes = match docx_bytes(&markdown, &iso8601_utc(now)) {
        Ok(bytes) => bytes,
        Err(error) => {
            on_notice(format!("导出失败：{error}"));
            return;
        }
    };
    save_bytes_via_dialog(
        Some(window),
        &docx_filename(now),
        "Word 文档 (*.docx)",
        "docx",
        bytes,
        on_notice,
    );
}

fn unix_now() -> i64 {
    SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0)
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

/// 会话级文本文档导出弹层覆盖的种类（`Docx` 走回答单篇导出，不进弹层）。
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum SessionDocumentKind {
    Markdown,
    PlainText,
}

impl SessionDocumentKind {
    fn from_export_kind(kind: ExportKind) -> Option<Self> {
        match kind {
            ExportKind::Markdown => Some(Self::Markdown),
            ExportKind::PlainText => Some(Self::PlainText),
            ExportKind::Docx => None,
        }
    }

    fn export_kind(self) -> ExportKind {
        match self {
            Self::Markdown => ExportKind::Markdown,
            Self::PlainText => ExportKind::PlainText,
        }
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
    // Word（修订）导出针对单篇回答，没有范围/敏感性选项，直接分流。
    let Some(kind) = SessionDocumentKind::from_export_kind(kind) else {
        export_answer_docx(window, &messages, on_notice);
        return;
    };
    open_session_export_dialog(window, messages, title, kind, on_notice);
}

/// 会话级文本文档导出弹层（范围/敏感性选项）：只服务 `Markdown` 与 `PlainText`。
fn open_session_export_dialog(
    window: &libadwaita::ApplicationWindow,
    messages: Vec<CopilotMessage>,
    title: String,
    kind: SessionDocumentKind,
    on_notice: Rc<dyn Fn(String)>,
) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title(match kind {
        SessionDocumentKind::Markdown => "导出 Markdown",
        SessionDocumentKind::PlainText => "导出纯文本",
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
                SessionDocumentKind::Markdown => SessionExporter::to_markdown(&messages, &options),
                SessionDocumentKind::PlainText => SessionExporter::to_plain_text(&messages, &options),
            };
            let now = unix_now();
            // 扩展名兜底：`SessionExporter::filename` 恒定 `.md`，
            // 纯文本导出要换成 `.txt`，否则对话框会把存盘名建议成 `.md`（UX-211）。
            let filename = export_filename(kind.export_kind(), now);
            let file_dialog = gtk4::FileDialog::new();
            file_dialog.set_initial_name(Some(&filename));
            file_dialog.set_accept_label(Some("导出"));
            // 文件类型过滤器：按导出格式限定扩展名，避免存成其它后缀。
            // 用 `add_suffix` 而不是 `add_pattern`：后缀匹配大小写不敏感，`*.md` 会漏掉 `.MD`（UX-211b）。
            let (filter_name, filter_suffix) = match kind {
                SessionDocumentKind::Markdown => ("Markdown (*.md)", "md"),
                SessionDocumentKind::PlainText => ("纯文本 (*.txt)", "txt"),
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

    /// 时间戳与 ISO-8601 UTC 均按 UTC 拆分（含跨年、闰日、零点边界）。
    #[test]
    fn timestamps_render_utc_calendar_values() {
        assert_eq!(filename_stamp(0), "19700101-0000");
        assert_eq!(iso8601_utc(0), "1970-01-01T00:00:00Z");
        assert_eq!(filename_stamp(1_700_000_000), "20231114-2213");
        assert_eq!(iso8601_utc(1_700_000_000), "2023-11-14T22:13:20Z");
        // 2024-02-29（闰日）与跨年最后一秒。
        assert_eq!(iso8601_utc(1_709_251_199), "2024-02-29T23:59:59Z");
        assert_eq!(iso8601_utc(1_735_689_599), "2024-12-31T23:59:59Z");
    }

    /// Word 导出只取最近一条非空助手回答：用户提问与工具行、空回答不参与。
    #[test]
    fn latest_assistant_markdown_picks_last_non_empty_answer() {
        let message = |role: MessageRole, content: &str| CopilotMessage {
            role,
            content: content.to_string(),
            ..CopilotMessage::default()
        };
        let messages = vec![
            message(MessageRole::User, "问题"),
            message(MessageRole::Assistant, "第一条回答"),
            message(MessageRole::Tool, "工具输出"),
            message(MessageRole::Assistant, "  第二条回答  "),
            message(MessageRole::Assistant, "   "),
            message(MessageRole::User, "追问"),
        ];
        assert_eq!(
            latest_assistant_markdown(&messages),
            Some("第二条回答".to_string())
        );
        assert_eq!(latest_assistant_markdown(&[]), None);
        assert_eq!(
            latest_assistant_markdown(&[message(MessageRole::User, "只有提问")]),
            None
        );
    }

    /// 回答 → `.docx` 是合法 STORE ZIP，正文进了 `word/document.xml`，文件名带 `.docx`。
    #[test]
    fn docx_bytes_packages_answer_markdown() {
        let bytes = docx_bytes("甲方应支付违约金\n第二段", "2024-01-01T00:00:00Z").expect("docx");
        assert_eq!(&bytes[..2], b"PK");
        let entries = DocxTrackChangesExporter::archive_entries(&bytes).expect("entries");
        let document = String::from_utf8(entries["word/document.xml"].clone()).expect("utf8");
        assert!(document.contains("甲方应支付违约金"));
        assert!(document.contains("第二段"));
        assert!(entries.contains_key("docProps/core.xml"));
        assert_eq!(docx_filename(1_700_000_000), "回答-20231114-2213.docx");
        assert_eq!(
            export_filename(ExportKind::Docx, 1_700_000_000),
            "回答-20231114-2213.docx"
        );
    }
}
