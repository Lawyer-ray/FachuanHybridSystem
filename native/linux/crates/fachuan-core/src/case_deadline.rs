//! Parity module `case_deadline` (ported from native/apple FachuanKit).
//!
//! 期限预警条（只读，对齐 Apple `CaseDeadlineModel.swift`）：后端 `ReminderOut` 最小子集 +
//! 纯函数分桶/红色纪律。口径：日差按 `Asia/Shanghai` 日历日计算（不信任设备本地时区），
//! 客户端不做任何期限规则推算——服务端已给出 `due_at`，这里只做展示分桶。

use crate::background_model::parse_timestamp;
use serde::Deserialize;
use std::collections::HashSet;

/// `Asia/Shanghai` 的固定 UTC 偏移（无夏令时，故可用固定偏移算日历日）。
pub const SHANGHAI_UTC_OFFSET_SECONDS: i64 = 8 * 3600;

/// 法定期限 / 裁判期限类型：仅这些类型在 ≤3 天时用红色（其余类型 ≤7 天用琥珀）。
pub const LEGAL_DEADLINE_TYPES: [&str; 6] = [
    "evidence_deadline",
    "appeal_deadline",
    "statute_limitations",
    "asset_preservation_expires",
    "submission_deadline",
    "payment_deadline",
];

/// `GET /api/v1/reminders/list?case_id=` 返回的 `ReminderOut` 最小只读子集。
/// 后端 `case` 字段与 Rust 关键字无冲突，但为保持线协议一致显式映射为 `case_id`。
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct ReminderWire {
    pub id: i64,
    #[serde(rename = "case", default)]
    pub case_id: Option<i64>,
    #[serde(default)]
    pub reminder_type: String,
    #[serde(default)]
    pub reminder_type_label: String,
    #[serde(default)]
    pub content: String,
    /// 服务端 `Asia/Shanghai` 本地时间 ISO 字符串（可能带 `+08:00`、微秒或 `Z`）。
    #[serde(rename = "due_at", default)]
    pub due_at: String,
    #[serde(rename = "is_completed", default)]
    pub is_completed: bool,
}

/// 期限分桶：已逾期 / 3 日内 / 7 日内 / 之后（对齐 Web 紧迫度阶梯）。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CaseDeadlineBucket {
    Overdue,
    Within3,
    Within7,
    Later,
}

impl CaseDeadlineBucket {
    pub fn raw_value(&self) -> &'static str {
        match self {
            CaseDeadlineBucket::Overdue => "overdue",
            CaseDeadlineBucket::Within3 => "within3",
            CaseDeadlineBucket::Within7 => "within7",
            CaseDeadlineBucket::Later => "later",
        }
    }

    pub fn title(&self) -> &'static str {
        match self {
            CaseDeadlineBucket::Overdue => "已逾期",
            CaseDeadlineBucket::Within3 => "3 日内",
            CaseDeadlineBucket::Within7 => "7 日内",
            CaseDeadlineBucket::Later => "之后",
        }
    }
}

/// 风险色纪律：红色只属于「已逾期」与「3 日内法定期限」；开庭蓝、其余琥珀、7 日后中性。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CaseDeadlineTone {
    Red,
    Blue,
    Amber,
    Neutral,
}

impl CaseDeadlineTone {
    pub fn raw_value(&self) -> &'static str {
        match self {
            CaseDeadlineTone::Red => "red",
            CaseDeadlineTone::Blue => "blue",
            CaseDeadlineTone::Amber => "amber",
            CaseDeadlineTone::Neutral => "neutral",
        }
    }
}

/// 一条期限预警的展示值（分桶、配色与倒计时文案都已算好）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CaseDeadline {
    pub id: i64,
    pub content: String,
    pub reminder_type: String,
    pub type_label: String,
    /// `due_at` 解析后的 Unix 秒（UTC）。
    pub due_at_unix: i64,
    pub days_left: i32,
    pub bucket: CaseDeadlineBucket,
    pub tone: CaseDeadlineTone,
    pub countdown_text: String,
}

pub struct CaseDeadlineBuilder;

impl CaseDeadlineBuilder {
    /// 解析 `due_at`：兼容带/不带小数秒的 ISO8601、`Z` 与 `±HH:MM` 偏移，以及无偏移的
    /// 服务端本地时间（按 `Asia/Shanghai` 解释）。解析失败返回 `None`（调用方跳过该条，
    /// 绝不显示推测日期）。小数秒截断到秒。
    pub fn parse_due_at(raw: &str) -> Option<i64> {
        let text = raw.trim();
        if text.is_empty() {
            return None;
        }
        let parsed = parse_timestamp(text)?;
        Some(if has_explicit_offset(text) {
            parsed
        } else {
            parsed - SHANGHAI_UTC_OFFSET_SECONDS
        })
    }

    /// 上海日历日的日序号：`2026-12-23T10:00:00+08:00` 与 `2026-12-23T23:59:59+08:00` 同序号。
    pub fn shanghai_day(unix: i64) -> i64 {
        (unix + SHANGHAI_UTC_OFFSET_SECONDS).div_euclid(86_400)
    }

    /// 按同一日历的「日界」算相差天数：今天 = 0，昨天 = -1，明天 = 1。
    pub fn calendar_days_left(now_unix: i64, due_unix: i64) -> i32 {
        (Self::shanghai_day(due_unix) - Self::shanghai_day(now_unix)) as i32
    }

    pub fn bucket(days_left: i32) -> CaseDeadlineBucket {
        if days_left < 0 {
            return CaseDeadlineBucket::Overdue;
        }
        if days_left <= 3 {
            return CaseDeadlineBucket::Within3;
        }
        if days_left <= 7 {
            return CaseDeadlineBucket::Within7;
        }
        CaseDeadlineBucket::Later
    }

    pub fn tone(reminder_type: &str, days_left: i32) -> CaseDeadlineTone {
        if days_left < 0 {
            return CaseDeadlineTone::Red;
        }
        if reminder_type == "hearing" {
            return CaseDeadlineTone::Blue;
        }
        if LEGAL_DEADLINE_TYPES.contains(&reminder_type) && days_left <= 3 {
            return CaseDeadlineTone::Red;
        }
        if days_left <= 7 {
            return CaseDeadlineTone::Amber;
        }
        CaseDeadlineTone::Neutral
    }

    pub fn countdown_text(days_left: i32) -> String {
        if days_left < 0 {
            return format!("逾期 {} 天", days_left.abs());
        }
        if days_left == 0 {
            return "今天到期".to_string();
        }
        format!("剩 {days_left} 天")
    }

    /// 纯函数：剔除已完成与无法解析日期的条目 → 同 id 去重 → 按 `due_at` 升序
    /// （同刻按 id 稳定）→ 分桶/配色。
    pub fn make_deadlines(wires: &[ReminderWire], now_unix: i64) -> Vec<CaseDeadline> {
        let mut seen: HashSet<i64> = HashSet::new();
        let mut deadlines: Vec<CaseDeadline> = Vec::new();
        for wire in wires {
            if wire.is_completed {
                continue;
            }
            // 同 id 先去重再解析：与 Apple 同序，坏日期条目仍会占掉它的 id。
            if !seen.insert(wire.id) {
                continue;
            }
            let Some(due_unix) = Self::parse_due_at(&wire.due_at) else {
                continue;
            };
            let days = Self::calendar_days_left(now_unix, due_unix);
            let label = wire.reminder_type_label.trim();
            deadlines.push(CaseDeadline {
                id: wire.id,
                content: wire.content.clone(),
                reminder_type: wire.reminder_type.clone(),
                type_label: if label.is_empty() {
                    wire.reminder_type.clone()
                } else {
                    label.to_string()
                },
                due_at_unix: due_unix,
                days_left: days,
                bucket: Self::bucket(days),
                tone: Self::tone(&wire.reminder_type, days),
                countdown_text: Self::countdown_text(days),
            });
        }
        deadlines.sort_by(|lhs, rhs| {
            lhs.due_at_unix
                .cmp(&rhs.due_at_unix)
                .then_with(|| lhs.id.cmp(&rhs.id))
        });
        deadlines
    }
}

/// 是否带显式时区偏移（`Z` 或 `±HH:MM` / `±HHMM`）；无偏移按服务端上海本地时间解释。
fn has_explicit_offset(text: &str) -> bool {
    if text.ends_with('Z') || text.ends_with('z') {
        return true;
    }
    text.as_bytes()
        .get(11..)
        .map(|tail| tail.iter().any(|byte| *byte == b'+' || *byte == b'-'))
        .unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// 上海本地时间 → Unix 秒（测试夹具用，固定 +08:00）。
    fn shanghai(local: &str) -> i64 {
        CaseDeadlineBuilder::parse_due_at(&format!("{local}+08:00")).expect("fixture timestamp")
    }

    fn wire(id: i64, reminder_type: &str, label: &str, content: &str, due_at: &str) -> ReminderWire {
        ReminderWire {
            id,
            case_id: Some(42),
            reminder_type: reminder_type.to_string(),
            reminder_type_label: label.to_string(),
            content: content.to_string(),
            due_at: due_at.to_string(),
            is_completed: false,
        }
    }

    #[test]
    fn buckets_countdown_and_tone_boundaries() {
        let now = shanghai("2026-12-23T10:00:00");
        let wires = vec![
            wire(1, "hearing", "开庭", "样例开庭", "2026-12-21T09:30:00+08:00"),
            wire(2, "evidence_deadline", "举证到期日", "样例今天", "2026-12-23T23:00:00+08:00"),
            wire(3, "evidence_deadline", "举证到期日", "样例三日", "2026-12-26T09:00:00+08:00"),
            wire(4, "other", "其他", "样例四日", "2026-12-27T09:00:00+08:00"),
            wire(5, "other", "其他", "样例七日", "2026-12-30T09:00:00+08:00"),
            wire(6, "other", "其他", "样例八日", "2026-12-31T09:00:00+08:00"),
        ];
        let result = CaseDeadlineBuilder::make_deadlines(&wires, now);
        assert_eq!(result.iter().map(|item| item.id).collect::<Vec<_>>(), vec![1, 2, 3, 4, 5, 6]);
        assert_eq!(
            result.iter().map(|item| item.days_left).collect::<Vec<_>>(),
            vec![-2, 0, 3, 4, 7, 8]
        );
        assert_eq!(
            result.iter().map(|item| item.bucket).collect::<Vec<_>>(),
            vec![
                CaseDeadlineBucket::Overdue,
                CaseDeadlineBucket::Within3,
                CaseDeadlineBucket::Within3,
                CaseDeadlineBucket::Within7,
                CaseDeadlineBucket::Within7,
                CaseDeadlineBucket::Later,
            ]
        );
        assert_eq!(
            result.iter().map(|item| item.countdown_text.as_str()).collect::<Vec<_>>(),
            vec!["逾期 2 天", "今天到期", "剩 3 天", "剩 4 天", "剩 7 天", "剩 8 天"]
        );
        assert_eq!(
            result.iter().map(|item| item.tone).collect::<Vec<_>>(),
            vec![
                CaseDeadlineTone::Red,
                CaseDeadlineTone::Red,
                CaseDeadlineTone::Red,
                CaseDeadlineTone::Amber,
                CaseDeadlineTone::Amber,
                CaseDeadlineTone::Neutral,
            ]
        );
    }

    #[test]
    fn hearing_stays_blue_until_overdue() {
        let now = shanghai("2026-12-23T10:00:00");
        let result = CaseDeadlineBuilder::make_deadlines(
            &[
                wire(1, "hearing", "开庭", "样例开庭", "2026-12-25T09:00:00+08:00"),
                wire(2, "other", "所内提醒", "样例提醒", "2026-12-25T09:00:00+08:00"),
            ],
            now,
        );
        assert_eq!(
            result.iter().map(|item| item.tone).collect::<Vec<_>>(),
            vec![CaseDeadlineTone::Blue, CaseDeadlineTone::Amber]
        );

        let overdue = CaseDeadlineBuilder::make_deadlines(
            &[wire(3, "hearing", "开庭", "样例过期开庭", "2026-12-22T09:00:00+08:00")],
            now,
        );
        assert_eq!(overdue[0].tone, CaseDeadlineTone::Red);
    }

    #[test]
    fn legal_deadline_beyond_three_days_is_amber_not_red() {
        let now = shanghai("2026-12-23T10:00:00");
        let result = CaseDeadlineBuilder::make_deadlines(
            &[
                wire(1, "appeal_deadline", "上诉期到期日", "样例上诉期", "2026-12-28T09:00:00+08:00"),
                wire(2, "statute_limitations", "诉讼时效到期日", "样例时效", "2027-01-20T09:00:00+08:00"),
            ],
            now,
        );
        assert_eq!(
            result.iter().map(|item| item.tone).collect::<Vec<_>>(),
            vec![CaseDeadlineTone::Amber, CaseDeadlineTone::Neutral]
        );
    }

    #[test]
    fn completed_invalid_and_duplicate_rows_are_dropped() {
        let now = shanghai("2026-12-23T10:00:00");
        let mut completed = wire(1, "other", "其他", "样例已完成", "2026-12-24T09:00:00+08:00");
        completed.is_completed = true;
        let wires = vec![
            completed,
            wire(2, "hearing", "", "样例坏日期", "not-a-date"),
            wire(3, "other", "其他", "样例重复", "2026-12-24T09:00:00+08:00"),
            wire(3, "other", "其他", "样例重复副本", "2026-12-25T09:00:00+08:00"),
        ];
        let result = CaseDeadlineBuilder::make_deadlines(&wires, now);
        assert_eq!(result.iter().map(|item| item.id).collect::<Vec<_>>(), vec![3]);
        assert_eq!(result[0].content, "样例重复");
    }

    #[test]
    fn empty_label_falls_back_to_raw_type_and_sort_is_stable_by_id() {
        let now = shanghai("2026-12-23T10:00:00");
        let labelled = CaseDeadlineBuilder::make_deadlines(
            &[wire(1, "hearing", "  ", "样例开庭", "2026-12-24T09:00:00+08:00")],
            now,
        );
        assert_eq!(labelled[0].type_label, "hearing");

        let sorted = CaseDeadlineBuilder::make_deadlines(
            &[
                wire(9, "other", "其他", "样例九", "2026-12-26T09:00:00+08:00"),
                wire(7, "other", "其他", "样例七", "2026-12-24T09:00:00+08:00"),
                wire(3, "other", "其他", "样例三", "2026-12-24T09:00:00+08:00"),
            ],
            now,
        );
        assert_eq!(sorted.iter().map(|item| item.id).collect::<Vec<_>>(), vec![3, 7, 9]);
        assert!(CaseDeadlineBuilder::make_deadlines(&[], now).is_empty());
    }

    #[test]
    fn zulu_and_local_timestamps_use_shanghai_calendar_day() {
        // 上海 2026-12-30 23:30；UTC 2026-12-30 16:30 = 上海 2026-12-31 00:30 → 剩 1 天。
        let now = shanghai("2026-12-30T23:30:00");
        let result = CaseDeadlineBuilder::make_deadlines(
            &[
                wire(1, "other", "其他", "样例跨年Z", "2026-12-30T16:30:00Z"),
                wire(2, "other", "其他", "样例跨年加八", "2027-01-05T09:00:00+08:00"),
            ],
            now,
        );
        assert_eq!(result.iter().map(|item| item.days_left).collect::<Vec<_>>(), vec![1, 6]);
        assert_eq!(
            result.iter().map(|item| item.bucket).collect::<Vec<_>>(),
            vec![CaseDeadlineBucket::Within3, CaseDeadlineBucket::Within7]
        );
        assert_eq!(
            result.iter().map(|item| item.countdown_text.as_str()).collect::<Vec<_>>(),
            vec!["剩 1 天", "剩 6 天"]
        );
    }

    #[test]
    fn parse_due_at_accepts_fractional_offsets_and_naive_local_but_rejects_garbage() {
        // 小数秒被截断到秒，与无小数秒写法等价。
        let plain = CaseDeadlineBuilder::parse_due_at("2026-12-31T09:00:00+08:00").expect("plain");
        assert_eq!(
            CaseDeadlineBuilder::parse_due_at("2026-12-31T09:00:00.123456+08:00"),
            Some(plain)
        );
        assert_eq!(
            CaseDeadlineBuilder::parse_due_at("2026-12-31T09:00:00.123+08:00"),
            Some(plain)
        );
        // 无偏移按上海本地时间解释：与显式 +08:00 同刻。
        assert_eq!(CaseDeadlineBuilder::parse_due_at("2026-12-31T09:00:00"), Some(plain));
        assert_eq!(CaseDeadlineBuilder::parse_due_at("2026-12-31T01:00:00Z"), Some(plain));
        assert_eq!(CaseDeadlineBuilder::parse_due_at("2026-13-40"), None);
        assert_eq!(CaseDeadlineBuilder::parse_due_at("   "), None);
        assert_eq!(CaseDeadlineBuilder::parse_due_at("not-a-date"), None);
    }

    #[test]
    fn reminder_wire_decodes_snake_case_and_case_key() {
        let json = r#"[{
            "id": 101,
            "contract": null,
            "case": 42,
            "case_log": null,
            "reminder_type": "evidence_deadline",
            "reminder_type_label": "举证到期日",
            "content": "样例：提交证据清单",
            "metadata": {"k": "v"},
            "due_at": "2026-12-26T09:00:00+08:00",
            "is_completed": false,
            "completed_at": null
        }]"#;
        let wires: Vec<ReminderWire> = serde_json::from_str(json).expect("decode reminder wires");
        assert_eq!(wires.len(), 1);
        assert_eq!(wires[0].id, 101);
        assert_eq!(wires[0].case_id, Some(42));
        assert_eq!(wires[0].reminder_type, "evidence_deadline");
        assert_eq!(wires[0].reminder_type_label, "举证到期日");
        assert_eq!(wires[0].content, "样例：提交证据清单");
        assert_eq!(wires[0].due_at, "2026-12-26T09:00:00+08:00");
        assert!(!wires[0].is_completed);
    }
}
