//! 后台任务状态徽标与审批等待窗口（对齐 Apple `FachuanKit/BackgroundModel.swift`）。

/// 任务状态徽标（文案 + 色调）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TaskBadge {
    pub label: &'static str,
    pub tone: &'static str,
}

pub struct TaskBadgeModel;

impl TaskBadgeModel {
    /// 任务状态 → 徽标；未知状态返回 None。
    pub fn badge(state: Option<&str>) -> Option<TaskBadge> {
        match state {
            Some("queued") => Some(TaskBadge { label: "排队中", tone: "yellow" }),
            Some("running") => Some(TaskBadge { label: "运行中", tone: "blue" }),
            Some("succeeded") => Some(TaskBadge { label: "已完成", tone: "green" }),
            Some("failed") => Some(TaskBadge { label: "失败", tone: "red" }),
            Some("cancelled") => Some(TaskBadge { label: "已取消", tone: "neutral" }),
            _ => None,
        }
    }
}

/// 审批等待窗口：离线 7200s；紧急 900s；其余 300s。
pub struct ApprovalWindow;

impl ApprovalWindow {
    pub fn seconds(risk_level: Option<&str>, offline: bool) -> i64 {
        if offline {
            return 7200;
        }
        if risk_level == Some("critical") {
            return 900;
        }
        300
    }

    /// 离线待审批是否已超窗（`now - created > 7200`）；时间解析失败一律不判超时。
    pub fn is_expired_offline(created_at: Option<&str>, now_unix: i64) -> bool {
        let Some(raw) = created_at else { return false };
        let Some(created) = parse_timestamp(raw) else { return false };
        now_unix - created > 7200
    }
}

/// 解析 ISO8601 / RFC3339 时间戳为 Unix 秒（小数秒截断）。
/// 支持 `YYYY-MM-DDTHH:MM:SS(.frac)?(Z|±HH:MM|±HHMM)`（带时区）、
/// `YYYY-MM-DDTHH:MM:SS(.frac)?`（按 UTC）与 `YYYY-MM-DD HH:MM:SS`（按 UTC）。
pub fn parse_timestamp(raw: &str) -> Option<i64> {
    let text = raw.trim();
    if text.is_empty() {
        return None;
    }
    let bytes = text.as_bytes();
    let sep = bytes.get(10)?;
    if *sep != b'T' && *sep != b' ' && *sep != b't' {
        return None;
    }
    let date_part = &text[..10];
    let rest = &text[11..];

    let (year, month, day) = parse_date(date_part)?;

    // 时间部分：HH:MM:SS(.frac)?
    let time_len = rest
        .char_indices()
        .take_while(|(_, c)| c.is_ascii_digit() || *c == ':')
        .last()
        .map(|(i, c)| i + c.len_utf8())
        .unwrap_or(0);
    if time_len < 8 {
        return None;
    }
    let time_part = &rest[..time_len];
    let mut parts = time_part.split(':');
    let hour: i64 = parts.next()?.parse().ok()?;
    let minute: i64 = parts.next()?.parse().ok()?;
    let second: i64 = parts.next()?.parse().ok()?;
    if parts.next().is_some() {
        return None;
    }
    if !(0..=23).contains(&hour) || !(0..=59).contains(&minute) || !(0..=60).contains(&second) {
        return None;
    }

    let mut tail = &rest[time_len..];
    if let Some(after_dot) = tail.strip_prefix('.') {
        let frac_len = after_dot
            .bytes()
            .take_while(|b| b.is_ascii_digit())
            .count();
        if frac_len == 0 {
            return None;
        }
        tail = &after_dot[frac_len..];
    }

    let offset_seconds = parse_zone(tail)?;

    let days = days_from_civil(year, month, day)?;
    Some(days * 86400 + hour * 3600 + minute * 60 + second - offset_seconds)
}

fn parse_date(text: &str) -> Option<(i64, i64, i64)> {
    let bytes = text.as_bytes();
    if bytes.len() != 10 || bytes[4] != b'-' || bytes[7] != b'-' {
        return None;
    }
    let year: i64 = text[0..4].parse().ok()?;
    let month: i64 = text[5..7].parse().ok()?;
    let day: i64 = text[8..10].parse().ok()?;
    if !(1..=12).contains(&month) || day < 1 || day > days_in_month(year, month) {
        return None;
    }
    Some((year, month, day))
}

fn days_in_month(year: i64, month: i64) -> i64 {
    match month {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 => {
            if (year % 4 == 0 && year % 100 != 0) || year % 400 == 0 {
                29
            } else {
                28
            }
        }
        _ => 0,
    }
}

/// 空串 → UTC；否则必须是 `Z`/`z` 或 `±HH:MM` / `±HHMM`。
fn parse_zone(tail: &str) -> Option<i64> {
    if tail.is_empty() {
        return Some(0);
    }
    if tail.eq_ignore_ascii_case("z") {
        return Some(0);
    }
    let bytes = tail.as_bytes();
    let sign = match bytes[0] {
        b'+' => 1,
        b'-' => -1,
        _ => return None,
    };
    let body = &tail[1..];
    let (hh, mm) = if body.len() == 5 && body.as_bytes()[2] == b':' {
        (&body[0..2], &body[3..5])
    } else if body.len() == 4 {
        (&body[0..2], &body[2..4])
    } else {
        return None;
    };
    let hours: i64 = hh.parse().ok()?;
    let minutes: i64 = mm.parse().ok()?;
    if hours > 23 || minutes > 59 {
        return None;
    }
    Some(sign * (hours * 3600 + minutes * 60))
}

/// 公历日期 → 自 1970-01-01 起的天数（Howard Hinnant 算法）。
fn days_from_civil(year: i64, month: i64, day: i64) -> Option<i64> {
    let y = if month <= 2 { year - 1 } else { year };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let mp = (month + 9) % 12;
    let doy = (153 * mp + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    Some(era * 146097 + doe - 719468)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn badge_maps_known_task_states() {
        assert_eq!(
            TaskBadgeModel::badge(Some("running")),
            Some(TaskBadge { label: "运行中", tone: "blue" })
        );
        assert_eq!(
            TaskBadgeModel::badge(Some("succeeded")),
            Some(TaskBadge { label: "已完成", tone: "green" })
        );
        assert_eq!(TaskBadgeModel::badge(Some("mystery")), None);
        assert_eq!(TaskBadgeModel::badge(None), None);
    }

    #[test]
    fn approval_window_seconds_prefers_offline_then_risk() {
        assert_eq!(ApprovalWindow::seconds(Some("critical"), true), 7200);
        assert_eq!(ApprovalWindow::seconds(Some("critical"), false), 900);
        assert_eq!(ApprovalWindow::seconds(Some("low"), false), 300);
        assert_eq!(ApprovalWindow::seconds(None, false), 300);
    }

    #[test]
    fn parses_rfc3339_variants_to_unix_seconds() {
        // 2023-11-14T22:13:20Z
        assert_eq!(parse_timestamp("2023-11-14T22:13:20Z"), Some(1_700_000_000));
        assert_eq!(
            parse_timestamp("2023-11-14T22:13:20.123456Z"),
            Some(1_700_000_000)
        );
        assert_eq!(parse_timestamp("2023-11-14T22:13:20"), Some(1_700_000_000));
        assert_eq!(parse_timestamp("2023-11-14 22:13:20"), Some(1_700_000_000));
        // +08:00 偏移：同一时刻写作 2023-11-15T06:13:20+08:00
        assert_eq!(
            parse_timestamp("2023-11-15T06:13:20+08:00"),
            Some(1_700_000_000)
        );
        assert_eq!(parse_timestamp("not-a-time"), None);
        assert_eq!(parse_timestamp("2023-13-01T00:00:00Z"), None);
    }

    #[test]
    fn is_expired_offline_only_fires_past_window() {
        let created = Some("2023-11-14T22:13:20Z");
        // 7200 秒整：不超窗（严格大于）。
        assert!(!ApprovalWindow::is_expired_offline(created, 1_700_000_000 + 7200));
        assert!(ApprovalWindow::is_expired_offline(created, 1_700_000_000 + 7201));
        assert!(!ApprovalWindow::is_expired_offline(created, 1_700_000_000 + 100));
        assert!(!ApprovalWindow::is_expired_offline(Some("garbage"), 1_700_000_000 + 99999));
        assert!(!ApprovalWindow::is_expired_offline(None, 1_700_000_000 + 99999));
    }
}
