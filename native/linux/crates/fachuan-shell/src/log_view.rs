//! 应用内「运行日志」只读查看器（UX-215）：读 `fachuan.log` 尾部，可刷新 / 复制。
//!
//! 只读、不改日志、不把内容打到 stderr；日志本身已脱敏，查看器也不额外解释或上传。

use std::io::{Read, Seek};

use gtk4::prelude::*;
use libadwaita::prelude::*;

/// 日志文件名：与 `crate::logging::init` 写盘的文件一致。
const LOG_FILE_NAME: &str = "fachuan.log";
/// 查看器只读最后 64 KiB：轮转前的日志最大 5 MiB，整份塞进 TextView 太重。
const LOG_TAIL_BYTES: usize = 64 * 1024;
/// 日志尚未生成时的占位文案。
const EMPTY_LOG_TEXT: &str = "暂无日志（fachuan.log 尚未生成）";
/// `read_log_tail` 所有错误返回共用的前缀（供刷新/复制分支判定，UX-205d）。
const READ_ERROR_PREFIX: &str = "无法读取日志：";

/// 打开「运行日志」对话框：只读查看 `fachuan.log` 尾部，头部有「刷新」「复制」。
pub fn open_log_dialog(window: &libadwaita::ApplicationWindow) {
    let dialog = libadwaita::Dialog::new();
    dialog.set_title("运行日志");
    dialog.set_content_width(760);
    dialog.set_content_height(560);

    let toolbar = libadwaita::ToolbarView::new();
    let header = libadwaita::HeaderBar::new();
    let refresh_button = gtk4::Button::with_label("刷新");
    refresh_button.add_css_class("flat");
    let copy_button = gtk4::Button::with_label("复制");
    copy_button.add_css_class("flat");
    header.pack_end(&copy_button);
    header.pack_end(&refresh_button);
    toolbar.add_top_bar(&header);

    let text_view = gtk4::TextView::new();
    // 只读日志正文无可见 Label：补 a11y 名称（UX-244）。
    text_view.update_property(&[gtk4::accessible::Property::Label("运行日志内容")]);
    text_view.set_editable(false);
    text_view.set_monospace(true);
    text_view.set_wrap_mode(gtk4::WrapMode::Char);
    text_view.set_cursor_visible(false);
    text_view.add_css_class("monospace");
    let buffer = text_view.buffer();
    buffer.set_text(&read_log_tail());

    let scrolled = gtk4::ScrolledWindow::new();
    scrolled.set_hexpand(true);
    scrolled.set_vexpand(true);
    scrolled.set_child(Some(&text_view));

    let root = gtk4::Box::new(gtk4::Orientation::Vertical, 0);
    root.append(&scrolled);
    // 底部一行小字：日志文件位置 + 只读范围与脱敏说明。
    let footer = gtk4::Label::new(Some(&footer_text()));
    footer.add_css_class("dim-label");
    footer.set_wrap(true);
    footer.set_xalign(0.0);
    footer.set_margin_top(6);
    footer.set_margin_bottom(10);
    footer.set_margin_start(12);
    footer.set_margin_end(12);
    root.append(&footer);

    toolbar.set_content(Some(&root));
    dialog.set_child(Some(&toolbar));

    {
        let buffer = buffer.clone();
        refresh_button.connect_clicked(move |button| {
            // 日志是只读快照：重读后整份替换文本，不做增量对账；两个按钮都没有可见变化，
            // 靠读屏播报确认动作已生效（UX-215b）。
            let text = read_log_tail();
            buffer.set_text(&text);
            if text.starts_with(READ_ERROR_PREFIX) {
                // 读失败时可见区是错误文案，不能宣称「已刷新」（UX-215c/205d）。
                crate::a11y::announce_status(
                    button,
                    &text,
                    gtk4::AccessibleAnnouncementPriority::High,
                );
            } else if text.trim() == EMPTY_LOG_TEXT {
                // 日志尚未生成：播报占位文案本身，而不是「已刷新」（UX-205d）。
                crate::a11y::announce_status(
                    button,
                    &text,
                    gtk4::AccessibleAnnouncementPriority::Medium,
                );
            } else {
                crate::a11y::announce_status(
                    button,
                    "日志已刷新",
                    gtk4::AccessibleAnnouncementPriority::Medium,
                );
            }
        });
    }
    {
        let buffer = buffer.clone();
        copy_button.connect_clicked(move |button| {
            let text = buffer.text(&buffer.start_iter(), &buffer.end_iter(), false);
            // 没有可复制的日志（空白、占位文案或读失败错误文案）就不写剪贴板、不播报「已复制」（UX-215c）。
            if text.trim().is_empty()
                || text.trim() == EMPTY_LOG_TEXT
                || text.starts_with(READ_ERROR_PREFIX)
            {
                crate::a11y::announce_status(
                    button,
                    "暂无可复制的日志",
                    gtk4::AccessibleAnnouncementPriority::Medium,
                );
                return;
            }
            // 拿不到显示器（无剪贴板）也播报一句，不静默失败；失败优先级升高。
            let Some(display) = gtk4::gdk::Display::default() else {
                crate::a11y::announce_status(
                    button,
                    "无法访问剪贴板",
                    gtk4::AccessibleAnnouncementPriority::High,
                );
                return;
            };
            display.clipboard().set_text(&text);
            crate::a11y::announce_status(
                button,
                "已复制日志（最近 64 KB）",
                gtk4::AccessibleAnnouncementPriority::Medium,
            );
        });
    }

    dialog.present(Some(window));
}

/// 读日志尾部：文件不存在给占位文案，其它错误只给人话错误（不打印内容）。
fn read_log_tail() -> String {
    let Some(dir) = crate::logging::state_dir() else {
        return format!("{READ_ERROR_PREFIX}无法解析应用状态目录");
    };
    let mut file = match std::fs::File::open(dir.join(LOG_FILE_NAME)) {
        Ok(file) => file,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
            return EMPTY_LOG_TEXT.to_string()
        }
        Err(error) => return format!("{READ_ERROR_PREFIX}{error}"),
    };
    // 多读 1 字节：让 `tail_bytes` 能把截断点所在的首行残片判掉。
    let want = LOG_TAIL_BYTES as u64 + 1;
    match file.metadata() {
        Ok(meta) if meta.len() > want => {
            if let Err(error) = file.seek(std::io::SeekFrom::Start(meta.len() - want)) {
                return format!("{READ_ERROR_PREFIX}{error}");
            }
        }
        Ok(_) => {}
        Err(error) => return format!("{READ_ERROR_PREFIX}{error}"),
    }
    let mut raw = Vec::new();
    if let Err(error) = file.read_to_end(&mut raw) {
        return format!("{READ_ERROR_PREFIX}{error}");
    }
    // 截断后的字节可能劈开多字节字符：交给 `from_utf8_lossy` 兜底。
    tail_bytes(&String::from_utf8_lossy(&raw), LOG_TAIL_BYTES).to_string()
}

/// 取文本尾部：只保留最后 `max` 字节，并丢弃截断点所在的首行残片。
///
/// 纯函数（供单测）：不碰文件系统，也不假设输入是日志格式。
pub fn tail_bytes(text: &str, max: usize) -> &str {
    if text.len() <= max {
        return text;
    }
    let mut start = text.len() - max;
    // 截断点可能落在多字节字符中间：向后对齐到字符边界，残字不进结果。
    while start < text.len() && !text.is_char_boundary(start) {
        start += 1;
    }
    // 前一个字节不是换行 → 首行是被截断的半行，整行丢弃。
    if start > 0 && text.as_bytes()[start - 1] != b'\n' {
        match text[start..].find('\n') {
            Some(offset) => start += offset + 1,
            // 整段没有换行（超长单行日志）：宁可保留，也不返回空内容。
            None => return &text[start..],
        }
    }
    &text[start..]
}

/// 底部提示：日志文件路径 + 只读范围与脱敏说明。
fn footer_text() -> String {
    let path = crate::logging::state_dir()
        .map(|dir| dir.join(LOG_FILE_NAME).to_string_lossy().into_owned())
        .unwrap_or_else(|| "（无法解析应用状态目录）".to_string());
    format!("{path}　仅显示最近 64 KB；日志已脱敏，不含 token 与正文")
}

#[cfg(test)]
mod tests {
    use super::tail_bytes;

    /// 未超过上限时原样返回；超过时从整行边界开始，丢掉首行残片。
    #[test]
    fn tail_bytes_truncates_at_line_boundary() {
        let text = "第一行\n第二行\n第三行\n";
        assert_eq!(tail_bytes(text, text.len()), text);
        // 上限落在「第二行」中间（18 字节处，字符内）：残行整行丢弃，从「第三行」起。
        assert_eq!(tail_bytes(text, 12), "第三行\n");
    }

    /// 截断点落在多字节字符中间时向后对齐，不产生乱码或半行。
    #[test]
    fn tail_bytes_aligns_to_char_boundary_and_drops_partial_line() {
        let text = "前一行\n脱敏日志\n";
        let tail = tail_bytes(text, 16);
        assert_eq!(tail, "脱敏日志\n");
        assert!(!tail.contains('\u{FFFD}'), "不应出现替换符：{tail:?}");
    }
}
