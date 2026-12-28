//! MAC-21 客户端主动态势（Proactive Counsel Nudge）纯值模型与「三次静音熔断器」。
//!
//! 对齐 Apple `FachuanKit/NudgeCircuitBreaker.swift`。契约来源：后端
//! `GET /api/v1/insight/nudges`（`NudgeOut`，snake_case，纯规则零 LLM）。
//! 本文件只依赖 `serde_json`：不触碰 UI、网络或磁盘；壳层负责真实请求与落盘。

use serde::{Deserialize, Deserializer, Serialize};
use std::collections::{HashMap, HashSet};

// MARK: - 类别 / 严重度

/// 规则类别（后端 `NudgeOut.category`）。
/// 未知类别按 rawValue 原样保留：新规则上线时仍可墓碑/静音，不会与已知类别误合并。
#[derive(Debug, Clone, PartialEq, Eq, Hash)]
pub struct NudgeCategory {
    raw_value: String,
}

impl NudgeCategory {
    pub fn new(raw_value: &str) -> Self {
        Self {
            raw_value: raw_value.trim().to_string(),
        }
    }

    pub fn raw_value(&self) -> &str {
        &self.raw_value
    }

    pub fn filing_correction() -> Self {
        Self::new("filing_correction")
    }

    pub fn reminder_conflict() -> Self {
        Self::new("reminder_conflict")
    }

    pub fn reminder_due() -> Self {
        Self::new("reminder_due")
    }

    pub fn repeated_action() -> Self {
        Self::new("repeated_action")
    }

    /// 后端 `nudge_rules.py` 当前已启用的 4 个类别（设置页恢复静音按此顺序展示）。
    pub fn known() -> [NudgeCategory; 4] {
        [
            Self::filing_correction(),
            Self::reminder_conflict(),
            Self::reminder_due(),
            Self::repeated_action(),
        ]
    }

    pub fn is_known(&self) -> bool {
        Self::known().contains(self)
    }

    /// 设置页 / 静音提示展示用中文名；未知类别退回原始 wire 值。
    pub fn title(&self) -> String {
        match self.raw_value.as_str() {
            "filing_correction" => "立案退回补正".to_string(),
            "reminder_conflict" => "开庭时间撞期".to_string(),
            "reminder_due" => "提醒临期或逾期".to_string(),
            "repeated_action" => "重复机械操作".to_string(),
            "" => "其他提醒".to_string(),
            other => other.to_string(),
        }
    }
}

impl Serialize for NudgeCategory {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&self.raw_value)
    }
}

impl<'de> Deserialize<'de> for NudgeCategory {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let raw = String::deserialize(deserializer)?;
        Ok(Self::new(&raw))
    }
}

/// 严重度（后端 `NudgeOut.severity`：high / medium / low）。
/// 未知/空值收敛为 `Low`：克制表达，不把未知档位当成高优提醒。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum NudgeSeverity {
    High,
    Medium,
    Low,
}

impl NudgeSeverity {
    pub fn from_wire_value(wire_value: &str) -> Self {
        match wire_value.trim().to_lowercase().as_str() {
            "high" => NudgeSeverity::High,
            "medium" => NudgeSeverity::Medium,
            _ => NudgeSeverity::Low,
        }
    }

    pub fn raw_value(&self) -> &'static str {
        match self {
            NudgeSeverity::High => "high",
            NudgeSeverity::Medium => "medium",
            NudgeSeverity::Low => "low",
        }
    }

    pub fn rank(&self) -> u8 {
        match self {
            NudgeSeverity::High => 3,
            NudgeSeverity::Medium => 2,
            NudgeSeverity::Low => 1,
        }
    }

    pub fn title(&self) -> &'static str {
        match self {
            NudgeSeverity::High => "高",
            NudgeSeverity::Medium => "中",
            NudgeSeverity::Low => "低",
        }
    }
}

impl Serialize for NudgeSeverity {
    fn serialize<S: serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(self.raw_value())
    }
}

impl<'de> Deserialize<'de> for NudgeSeverity {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let raw = String::deserialize(deserializer)?;
        Ok(Self::from_wire_value(&raw))
    }
}

fn default_severity() -> NudgeSeverity {
    NudgeSeverity::Low
}

// MARK: - 后端契约模型

/// `GET /api/v1/insight/nudges` 的单条 Nudge（字段与 `NudgeOut` 一一对应）。
/// 解码同时接受后端 snake_case 与 Swift camelCase 键名（`serde` 的 `alias` 与 Swift
/// `NudgeWireKey` 的「两个键名都试」语义一致）；编码统一写 snake_case。
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ProactiveNudge {
    #[serde(rename = "nudge_dedupe_key", alias = "nudgeDedupeKey")]
    pub nudge_dedupe_key: String,
    pub category: NudgeCategory,
    #[serde(default = "default_severity")]
    pub severity: NudgeSeverity,
    pub title: String,
    pub body: String,
    #[serde(rename = "action_label", alias = "actionLabel")]
    pub action_label: String,
    #[serde(default, rename = "case_id", alias = "caseId")]
    pub case_id: Option<i64>,
    #[serde(default, rename = "created_at", alias = "createdAt")]
    pub created_at: String,
}

impl ProactiveNudge {
    pub fn new(
        nudge_dedupe_key: &str,
        category: NudgeCategory,
        severity: NudgeSeverity,
        title: &str,
        body: &str,
        action_label: &str,
    ) -> Self {
        Self {
            nudge_dedupe_key: nudge_dedupe_key.to_string(),
            category,
            severity,
            title: title.to_string(),
            body: body.to_string(),
            action_label: action_label.to_string(),
            case_id: None,
            created_at: String::new(),
        }
    }

    pub fn id(&self) -> &str {
        &self.nudge_dedupe_key
    }
}

/// `NudgeListOut` 外壳：`{ "items": [NudgeOut...], "count": n }`。
/// `count` 缺失时回落为 `items.len()`。
#[derive(Debug, Clone, PartialEq, Serialize)]
pub struct ProactiveNudgeList {
    pub items: Vec<ProactiveNudge>,
    pub count: usize,
}

impl ProactiveNudgeList {
    pub fn new(items: Vec<ProactiveNudge>, count: Option<usize>) -> Self {
        let resolved = count.unwrap_or(items.len());
        Self {
            items,
            count: resolved,
        }
    }
}

impl<'de> Deserialize<'de> for ProactiveNudgeList {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        #[derive(Deserialize)]
        struct Wire {
            #[serde(default)]
            items: Vec<ProactiveNudge>,
            #[serde(default)]
            count: Option<usize>,
        }
        let wire = Wire::deserialize(deserializer)?;
        Ok(Self::new(wire.items, wire.count))
    }
}

// MARK: - 忽略结果

/// 手动忽略一条 Nudge 的纯值结果。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum NudgeIgnoreOutcome {
    /// 新墓碑：本次忽略把 `nudge_dedupe_key` 写入永久墓碑；该类别连续忽略次数尚未触发静音。
    Tombstoned,
    /// 本次忽略令该类别连续忽略达到 3 次，类别已自动降为静音归档。
    MutedCategory,
    /// 幂等记录：该 key 已在墓碑中，或该类别已经静音；不改计数、不再提示。
    Recorded,
}

impl NudgeIgnoreOutcome {
    /// 是否应在气泡底部展示自动静音轻提示（仅触发静音的那一次为 true）。
    pub fn should_show_mute_hint(&self) -> bool {
        *self == NudgeIgnoreOutcome::MutedCategory
    }

    /// 自动静音轻提示文案；未触发静音时为 `None`。
    pub fn mute_hint_text(&self) -> Option<&'static str> {
        if self.should_show_mute_hint() {
            Some(NudgeCircuitBreaker::MUTE_HINT_TEXT)
        } else {
            None
        }
    }
}

// MARK: - 三次静音熔断器

/// MAC-21 防骚扰熔断器（纯值、可编码持久化）：
/// - 同一 `nudge_dedupe_key` 被忽略后永久墓碑，不再重弹；
/// - 同一 `category` 连续手动忽略达 3 次 → 自动静音该类别；
/// - `accept` 重置该类别连续计数；`restore(category)` 解静音并清零计数（不复活已墓碑 key）；
/// - 隐私锁开启时 `should_present` 恒为 false。
#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub struct NudgeCircuitBreaker {
    /// 已忽略的 `nudge_dedupe_key` 永久墓碑。
    #[serde(rename = "tombstonedKeys", default)]
    tombstoned_keys: HashSet<String>,
    /// 已自动静音归档的规则类别（设置页可恢复）。
    #[serde(rename = "mutedCategories", default)]
    muted_categories: HashSet<NudgeCategory>,
    /// 每类别连续手动忽略次数（key 为 `NudgeCategory.raw_value`，落盘为 JSON 对象）。
    #[serde(rename = "consecutiveIgnoreCounts", default)]
    consecutive_ignore_counts: HashMap<String, u32>,
    /// 隐私锁运行时态：不持久化，启动时由主控注入。
    #[serde(skip)]
    is_privacy_shielded: bool,
}

impl NudgeCircuitBreaker {
    /// 连续忽略阈值（产品规格：3 次）。
    pub const MUTE_THRESHOLD: u32 = 3;
    /// 触发静音时气泡底部展示的统一文案。
    pub const MUTE_HINT_TEXT: &'static str = "已为您自动静音此类提醒（可在设置恢复）";

    pub fn new() -> Self {
        Self::default()
    }

    pub fn tombstoned_keys(&self) -> &HashSet<String> {
        &self.tombstoned_keys
    }

    pub fn muted_categories(&self) -> &HashSet<NudgeCategory> {
        &self.muted_categories
    }

    pub fn is_privacy_shielded(&self) -> bool {
        self.is_privacy_shielded
    }

    /// 该条 Nudge 是否应当展示：隐私锁 / 已墓碑 key / 已静音类别一律不展示。
    pub fn should_present(&self, nudge: &ProactiveNudge) -> bool {
        if self.is_privacy_shielded {
            return false;
        }
        if self.tombstoned_keys.contains(&nudge.nudge_dedupe_key) {
            return false;
        }
        !self.muted_categories.contains(&nudge.category)
    }

    /// 某类别当前连续手动忽略次数（纯值只读，供设置页 / 单测观察）。
    pub fn consecutive_ignores(&self, category: &NudgeCategory) -> u32 {
        self.consecutive_ignore_counts
            .get(category.raw_value())
            .copied()
            .unwrap_or(0)
    }

    /// 手动忽略：立永久墓碑并累计类别连续忽略；第 3 次连续忽略触发类别静音。
    pub fn ignore(&mut self, nudge: &ProactiveNudge) -> NudgeIgnoreOutcome {
        if self.tombstoned_keys.contains(&nudge.nudge_dedupe_key) {
            return NudgeIgnoreOutcome::Recorded;
        }
        self.tombstoned_keys.insert(nudge.nudge_dedupe_key.clone());
        if self.muted_categories.contains(&nudge.category) {
            return NudgeIgnoreOutcome::Recorded;
        }
        let next_count = self.consecutive_ignores(&nudge.category) + 1;
        if next_count >= Self::MUTE_THRESHOLD {
            self.muted_categories.insert(nudge.category.clone());
            self.consecutive_ignore_counts
                .insert(nudge.category.raw_value().to_string(), 0);
            return NudgeIgnoreOutcome::MutedCategory;
        }
        self.consecutive_ignore_counts
            .insert(nudge.category.raw_value().to_string(), next_count);
        NudgeIgnoreOutcome::Tombstoned
    }

    /// 律师接受了该类别的提醒（或执行了有法律效果的动作）：清零该类别连续忽略计数。
    pub fn accept(&mut self, nudge: &ProactiveNudge) {
        self.reset_consecutive(&nudge.category);
    }

    /// 设置页恢复入口：解除类别静音并清零连续忽略计数；已墓碑的 dedupeKey 仍永久静默。
    pub fn restore(&mut self, category: &NudgeCategory) {
        self.muted_categories.remove(category);
        self.reset_consecutive(category);
    }

    /// 隐私锁状态变化时由主控注入；隐私锁期间气泡收起、不展示任何 Nudge 正文。
    pub fn set_privacy_shielded(&mut self, shielded: bool) {
        self.is_privacy_shielded = shielded;
    }

    fn reset_consecutive(&mut self, category: &NudgeCategory) {
        self.consecutive_ignore_counts
            .insert(category.raw_value().to_string(), 0);
    }
}

// MARK: - 持久化

/// `NudgeCircuitBreaker` 的本机存取（对齐 Swift `NudgeCircuitBreakerStore` 的键名与 JSON 形态）。
/// 按账号隔离，key 前缀固定 `fachuan.nudgeBreaker`；壳层用 `storage_key()` 决定真正的落盘位置。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct NudgeCircuitBreakerStore {
    pub account_key: String,
}

impl NudgeCircuitBreakerStore {
    pub const KEY_PREFIX: &'static str = "fachuan.nudgeBreaker";
    pub const SCHEMA_VERSION: u32 = 1;

    pub fn new(account_key: &str) -> Self {
        let trimmed = account_key.trim();
        Self {
            account_key: if trimmed.is_empty() {
                "anonymous".to_string()
            } else {
                trimmed.to_string()
            },
        }
    }

    /// 例：`fachuan.nudgeBreaker.v1.<accountKey>`。
    pub fn storage_key(&self) -> String {
        format!(
            "{}.v{}.{}",
            Self::KEY_PREFIX,
            Self::SCHEMA_VERSION,
            self.account_key
        )
    }

    /// 解析 JSON；非法或缺失一律回落到空熔断器（与 Swift `load()` 一致，不抛错）。
    pub fn load_json(&self, json: &str) -> NudgeCircuitBreaker {
        serde_json::from_str(json).unwrap_or_default()
    }

    pub fn save_json(&self, breaker: &NudgeCircuitBreaker) -> String {
        serde_json::to_string(breaker).unwrap_or_else(|_| "{}".to_string())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn nudge(key: &str, category: &NudgeCategory) -> ProactiveNudge {
        ProactiveNudge::new(
            key,
            category.clone(),
            NudgeSeverity::Medium,
            "样例提醒标题",
            "样例提醒正文",
            "查看详情",
        )
    }

    #[test]
    fn decodes_snake_case_nudge_out() {
        let raw = r#"{
            "nudge_dedupe_key": "filing:demo-1",
            "category": "filing_correction",
            "severity": "high",
            "title": "补正材料",
            "body": "缺一份主体资格证明",
            "action_label": "去补正",
            "case_id": 42,
            "created_at": "2024-05-01T10:00:00Z"
        }"#;
        let parsed: ProactiveNudge = serde_json::from_str(raw).unwrap();
        assert_eq!(parsed.nudge_dedupe_key, "filing:demo-1");
        assert_eq!(parsed.id(), "filing:demo-1");
        assert_eq!(parsed.category, NudgeCategory::filing_correction());
        assert_eq!(parsed.severity, NudgeSeverity::High);
        assert_eq!(parsed.case_id, Some(42));
        assert_eq!(parsed.created_at, "2024-05-01T10:00:00Z");
    }

    #[test]
    fn decodes_camel_case_and_defaults_optional_fields() {
        let raw = r#"{
            "nudgeDedupeKey": "conflict:demo-2",
            "category": "reminder_conflict",
            "title": "开庭撞期",
            "body": "两场庭审同一时段",
            "actionLabel": "重排提醒",
            "caseId": 7
        }"#;
        let parsed: ProactiveNudge = serde_json::from_str(raw).unwrap();
        assert_eq!(parsed.nudge_dedupe_key, "conflict:demo-2");
        assert_eq!(parsed.action_label, "重排提醒");
        assert_eq!(parsed.case_id, Some(7));
        // 缺失 severity 收敛为低档，缺失 created_at 为空串。
        assert_eq!(parsed.severity, NudgeSeverity::Low);
        assert_eq!(parsed.created_at, "");
    }

    #[test]
    fn required_field_missing_is_a_decode_error() {
        let raw = r#"{ "category": "reminder_due", "title": "临期", "body": "3 天后到期", "action_label": "查看" }"#;
        assert!(serde_json::from_str::<ProactiveNudge>(raw).is_err());
    }

    #[test]
    fn list_count_falls_back_to_items_len() {
        let raw = r#"{ "items": [
            { "nudge_dedupe_key": "k1", "category": "reminder_due", "title": "t", "body": "b", "action_label": "a" }
        ] }"#;
        let list: ProactiveNudgeList = serde_json::from_str(raw).unwrap();
        assert_eq!(list.items.len(), 1);
        assert_eq!(list.count, 1);

        let empty: ProactiveNudgeList = serde_json::from_str("{}").unwrap();
        assert!(empty.items.is_empty());
        assert_eq!(empty.count, 0);
    }

    #[test]
    fn category_and_severity_titles_and_unknowns() {
        assert_eq!(NudgeCategory::filing_correction().title(), "立案退回补正");
        assert_eq!(NudgeCategory::reminder_conflict().title(), "开庭时间撞期");
        assert_eq!(NudgeCategory::reminder_due().title(), "提醒临期或逾期");
        assert_eq!(NudgeCategory::repeated_action().title(), "重复机械操作");
        let unknown = NudgeCategory::new(" brand_new_rule ");
        assert!(!unknown.is_known());
        assert_eq!(unknown.title(), "brand_new_rule");
        assert_eq!(NudgeCategory::new("   ").title(), "其他提醒");
        assert_eq!(NudgeSeverity::from_wire_value(" HIGH "), NudgeSeverity::High);
        assert_eq!(NudgeSeverity::from_wire_value("medium").rank(), 2);
        assert_eq!(NudgeSeverity::from_wire_value("nope"), NudgeSeverity::Low);
        assert_eq!(NudgeSeverity::High.title(), "高");
    }

    #[test]
    fn three_consecutive_ignores_mute_the_category() {
        let category = NudgeCategory::repeated_action();
        let mut breaker = NudgeCircuitBreaker::new();

        assert_eq!(breaker.ignore(&nudge("k1", &category)), NudgeIgnoreOutcome::Tombstoned);
        assert_eq!(breaker.consecutive_ignores(&category), 1);
        assert_eq!(breaker.ignore(&nudge("k2", &category)), NudgeIgnoreOutcome::Tombstoned);
        assert_eq!(breaker.consecutive_ignores(&category), 2);

        let third = breaker.ignore(&nudge("k3", &category));
        assert_eq!(third, NudgeIgnoreOutcome::MutedCategory);
        assert!(third.should_show_mute_hint());
        assert_eq!(third.mute_hint_text(), Some(NudgeCircuitBreaker::MUTE_HINT_TEXT));
        assert_eq!(breaker.consecutive_ignores(&category), 0);
        assert!(breaker.muted_categories().contains(&category));
        assert!(!breaker.should_present(&nudge("k4", &category)));

        // 已静音后继续忽略：只补墓碑，不再累计计数、不再提示。
        let fourth = breaker.ignore(&nudge("k4", &category));
        assert_eq!(fourth, NudgeIgnoreOutcome::Recorded);
        assert_eq!(fourth.mute_hint_text(), None);
        assert!(breaker.tombstoned_keys().contains("k4"));
    }

    #[test]
    fn accept_resets_streak_and_restore_unmutes() {
        let category = NudgeCategory::reminder_due();
        let mut breaker = NudgeCircuitBreaker::new();
        for key in ["a1", "a2"] {
            breaker.ignore(&nudge(key, &category));
        }
        breaker.accept(&nudge("a3", &category));
        assert_eq!(breaker.consecutive_ignores(&category), 0);
        // 连续计数已清零，再忽略两次也只到 2，不会静音。
        assert_eq!(breaker.ignore(&nudge("b1", &category)), NudgeIgnoreOutcome::Tombstoned);
        assert_eq!(breaker.ignore(&nudge("b2", &category)), NudgeIgnoreOutcome::Tombstoned);
        assert!(!breaker.muted_categories().contains(&category));

        breaker.ignore(&nudge("b3", &category));
        assert!(breaker.muted_categories().contains(&category));
        breaker.restore(&category);
        assert!(!breaker.muted_categories().contains(&category));
        assert_eq!(breaker.consecutive_ignores(&category), 0);
        // 已墓碑 key 不因恢复复活。
        assert!(!breaker.should_present(&nudge("b3", &category)));
    }

    #[test]
    fn tombstoned_key_is_idempotent() {
        let category = NudgeCategory::filing_correction();
        let mut breaker = NudgeCircuitBreaker::new();
        let first = nudge("dup", &category);
        assert_eq!(breaker.ignore(&first), NudgeIgnoreOutcome::Tombstoned);
        assert_eq!(breaker.ignore(&first), NudgeIgnoreOutcome::Recorded);
        assert_eq!(breaker.consecutive_ignores(&category), 1);
    }

    #[test]
    fn privacy_shield_hides_everything_and_is_not_persisted() {
        let category = NudgeCategory::reminder_conflict();
        let mut breaker = NudgeCircuitBreaker::new();
        let item = nudge("p1", &category);
        assert!(breaker.should_present(&item));
        breaker.set_privacy_shielded(true);
        assert!(!breaker.should_present(&item));
        let json = serde_json::to_string(&breaker).unwrap();
        assert!(!json.contains("privacy"));
        let restored: NudgeCircuitBreaker = serde_json::from_str(&json).unwrap();
        assert!(!restored.is_privacy_shielded());
        assert!(restored.should_present(&item));
    }

    #[test]
    fn store_round_trips_state_per_account() {
        let store = NudgeCircuitBreakerStore::new("  ");
        assert_eq!(store.account_key, "anonymous");
        assert_eq!(store.storage_key(), "fachuan.nudgeBreaker.v1.anonymous");

        let account_store = NudgeCircuitBreakerStore::new("demo-account");
        assert_eq!(
            account_store.storage_key(),
            "fachuan.nudgeBreaker.v1.demo-account"
        );

        let category = NudgeCategory::repeated_action();
        let mut breaker = NudgeCircuitBreaker::new();
        breaker.ignore(&nudge("s1", &category));
        let json = account_store.save_json(&breaker);
        let loaded = account_store.load_json(&json);
        assert_eq!(loaded, breaker);
        assert_eq!(loaded.consecutive_ignores(&category), 1);

        // 非法 JSON 回落到空熔断器。
        assert_eq!(account_store.load_json("not json"), NudgeCircuitBreaker::new());
    }
}
