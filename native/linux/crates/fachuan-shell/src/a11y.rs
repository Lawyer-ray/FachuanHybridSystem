//! 无障碍状态播报：GTK4 `announce` 的统一入口，带「(文案, 优先级)」短时去重。

use std::cell::RefCell;
use std::time::{Duration, Instant};

use gtk4::prelude::{AccessibleExt, IsA};
use gtk4::{AccessibleAnnouncementPriority, Widget};

/// 去重窗口：300ms 内重复播报同一组「(文案, 优先级)」时静默，避免读屏刷屏。
/// 文案相同但优先级不同（如 High 错误与 Medium toast）不算重复。
const DEDUP_WINDOW: Duration = Duration::from_millis(300);

thread_local! {
    static LAST_ANNOUNCEMENT: RefCell<Option<(String, AccessibleAnnouncementPriority, Instant)>> =
        const { RefCell::new(None) };
}

/// 通过 `widget` 的无障碍通道播报状态文案；同文案且同优先级在 300ms 内重复则跳过。
///
/// 去重作用域为整个 UI 线程：键 = `(文案, 优先级)`，**不区分宿主 widget**，
/// 因此不同优先级（如 High 错误与 Medium toast）即使文案相同也各自播报。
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
        if let Some((last_text, last_priority, last_at)) = slot.as_ref() {
            if last_text == text
                && *last_priority == priority
                && now.duration_since(*last_at) < DEDUP_WINDOW
            {
                return true;
            }
        }
        *slot = Some((text.to_string(), priority, now));
        false
    });
    if duplicated {
        return;
    }
    widget.announce(text, priority);
}
