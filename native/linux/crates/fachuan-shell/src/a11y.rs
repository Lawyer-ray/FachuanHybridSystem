//! 无障碍状态播报：GTK4 `announce` 的统一入口，带同文案短时去重。

use std::cell::RefCell;
use std::time::{Duration, Instant};

use gtk4::prelude::{AccessibleExt, IsA};
use gtk4::{AccessibleAnnouncementPriority, Widget};

/// 同文案去重窗口：短时间内重复播报同一句文案时静默，避免读屏刷屏。
const DEDUP_WINDOW: Duration = Duration::from_millis(300);

thread_local! {
    static LAST_ANNOUNCEMENT: RefCell<Option<(String, Instant)>> = const { RefCell::new(None) };
}

/// 通过 `widget` 的无障碍通道播报状态文案；同文案 300ms 内重复则跳过。
pub fn announce_status(
    widget: &(impl IsA<Widget> + AccessibleExt),
    message: &str,
    priority: AccessibleAnnouncementPriority,
) {
    let text = message.trim();
    if text.is_empty() {
        return;
    }
    let now = Instant::now();
    let duplicated = LAST_ANNOUNCEMENT.with(|slot| {
        let mut slot = slot.borrow_mut();
        if let Some((last_text, last_at)) = slot.as_ref() {
            if last_text == text && now.duration_since(*last_at) < DEDUP_WINDOW {
                return true;
            }
        }
        *slot = Some((text.to_string(), now));
        false
    });
    if duplicated {
        return;
    }
    widget.announce(text, priority);
}
