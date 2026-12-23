//! 无障碍状态播报：GTK4 `announce` 的统一入口，带「(文案, 优先级)」短时去重
//! 与 Low 优先级的「同宿主」节流（UX-241）。

use std::cell::RefCell;
use std::time::{Duration, Instant};

use gtk4::prelude::{AccessibleExt, IsA};
use gtk4::{AccessibleAnnouncementPriority, Widget};

/// 去重窗口：300ms 内重复播报同一组「(文案, 优先级)」时静默，避免读屏刷屏。
/// 文案相同但优先级不同（如 High 错误与 Medium toast）不算重复。
const DEDUP_WINDOW: Duration = Duration::from_millis(300);

/// Low 优先级的同宿主节流窗口：`@` 候选序数类播报每步文案都不同，去重键拦不住；
/// 按住方向键（GTK key-repeat 约 25–33 次/秒）时每个宿主 120ms 内只放行一条（UX-241）。
const LOW_HOST_THROTTLE: Duration = Duration::from_millis(120);

/// 播报闸门：状态与判定分离，便于单测（不依赖 GTK 初始化）。
#[derive(Default)]
struct AnnouncementGate {
    /// 上一枚被放行的 (文案, 优先级, 时间)：300ms 内同键去重。
    last: Option<(String, AccessibleAnnouncementPriority, Instant)>,
    /// Low 优先级上一枚被放行的 (宿主指针, 时间)：120ms 同宿主节流。
    low_host: Option<(usize, Instant)>,
}

impl AnnouncementGate {
    fn allow(
        &mut self,
        host: usize,
        text: &str,
        priority: AccessibleAnnouncementPriority,
        now: Instant,
    ) -> bool {
        if priority == AccessibleAnnouncementPriority::Low {
            if let Some((last_host, last_at)) = self.low_host {
                if last_host == host && now.duration_since(last_at) < LOW_HOST_THROTTLE {
                    return false;
                }
            }
        }
        if let Some((last_text, last_priority, last_at)) = self.last.as_ref() {
            if last_text == text
                && *last_priority == priority
                && now.duration_since(*last_at) < DEDUP_WINDOW
            {
                return false;
            }
        }
        self.last = Some((text.to_string(), priority, now));
        if priority == AccessibleAnnouncementPriority::Low {
            self.low_host = Some((host, now));
        }
        true
    }
}

thread_local! {
    static GATE: RefCell<AnnouncementGate> = RefCell::new(AnnouncementGate::default());
}

/// 通过 `widget` 的无障碍通道播报状态文案。
///
/// 两条闸门（都只作用于 UI 线程、全局作用域）：
/// 1. 同文案且同优先级在 300ms 内重复则跳过（不同优先级各自播报）；
/// 2. `Low` 优先级在同一宿主上 120ms 内至多播一条（序数连发不灌读屏）。
pub fn announce_status(
    widget: &(impl IsA<Widget> + AccessibleExt),
    message: &str,
    priority: AccessibleAnnouncementPriority,
) {
    let text = message.trim();
    if text.is_empty() {
        return;
    }
    let host = glib::prelude::ObjectType::as_ptr(widget) as usize;
    let now = Instant::now();
    let allowed = GATE.with(|gate| gate.borrow_mut().allow(host, text, priority, now));
    if allowed {
        widget.announce(text, priority);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn t(ms: u64) -> Instant {
        let base = Instant::now();
        base + Duration::from_millis(ms)
    }

    #[test]
    fn dedup_blocks_same_text_and_priority_within_window() {
        let mut gate = AnnouncementGate::default();
        let now = t(0);
        assert!(gate.allow(1, "草稿已保存", AccessibleAnnouncementPriority::Medium, now));
        assert!(
            !gate.allow(1, "草稿已保存", AccessibleAnnouncementPriority::Medium, now + Duration::from_millis(299)),
            "同文案同优先级 300ms 内必须跳过"
        );
        assert!(
            gate.allow(1, "草稿已保存", AccessibleAnnouncementPriority::Medium, now + Duration::from_millis(300)),
            "窗口过后可再次播报"
        );
    }

    #[test]
    fn dedup_keeps_different_priority_independent() {
        let mut gate = AnnouncementGate::default();
        let now = t(0);
        assert!(gate.allow(1, "同样文案", AccessibleAnnouncementPriority::High, now));
        assert!(
            gate.allow(1, "同样文案", AccessibleAnnouncementPriority::Medium, now + Duration::from_millis(10)),
            "文案相同但优先级不同不算重复"
        );
    }

    #[test]
    fn low_priority_is_throttled_per_host_even_with_different_text() {
        let mut gate = AnnouncementGate::default();
        let now = t(0);
        assert!(gate.allow(7, "第 1 项，共 5 项", AccessibleAnnouncementPriority::Low, now));
        assert!(
            !gate.allow(7, "第 2 项，共 5 项", AccessibleAnnouncementPriority::Low, now + Duration::from_millis(40)),
            "Low 同宿主 120ms 内必须节流（序数每步文案不同，去重键拦不住）"
        );
        assert!(
            !gate.allow(7, "第 3 项，共 5 项", AccessibleAnnouncementPriority::Low, now + Duration::from_millis(119)),
            "节流窗口边界内仍跳过"
        );
        assert!(
            gate.allow(7, "第 4 项，共 5 项", AccessibleAnnouncementPriority::Low, now + Duration::from_millis(120)),
            "窗口过后放行"
        );
    }

    #[test]
    fn low_priority_throttle_does_not_cross_hosts() {
        let mut gate = AnnouncementGate::default();
        let now = t(0);
        assert!(gate.allow(7, "第 1 项，共 5 项", AccessibleAnnouncementPriority::Low, now));
        // 换文案避开 300ms 同键去重，只考同宿主节流：host 7 刚放行不影响 host 9。
        assert!(
            gate.allow(9, "第 1 项，共 3 项", AccessibleAnnouncementPriority::Low, now + Duration::from_millis(10)),
            "不同宿主各自计窗口"
        );
    }

    #[test]
    fn medium_priority_is_not_host_throttled() {
        let mut gate = AnnouncementGate::default();
        let now = t(0);
        assert!(gate.allow(7, "第一条", AccessibleAnnouncementPriority::Medium, now));
        assert!(
            gate.allow(7, "第二条", AccessibleAnnouncementPriority::Medium, now + Duration::from_millis(10)),
            "Medium 不节流（只受 300ms 同键去重约束）"
        );
    }
}
