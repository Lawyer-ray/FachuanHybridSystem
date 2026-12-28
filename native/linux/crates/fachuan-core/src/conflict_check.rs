//! Three-color conflict-check verdicts for the quick-ask `/cc` command.
//!
//! Port of Apple's `ConflictCheckModels.swift`. The backend
//! `/api/v1/contracts/conflicts/check` answers five levels
//! (`block / approve / review / none / unknown`); the quick-ask panel collapses
//! them into a traffic light:
//! * `block` → red (direct conflict of interest);
//! * `review` / `approve` / `unknown` / degraded → yellow (needs manual review;
//!   **a failed check must never light green**);
//! * `none` → green (no hit among current/historical clients, opposing parties or affiliates).

use serde::{Deserialize, Deserializer, Serialize};
use serde_json::Value;

// MARK: - Three-color verdict

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum ConflictCheckVerdict {
    Green,
    Yellow,
    Red,
}

impl ConflictCheckVerdict {
    pub const ALL: [ConflictCheckVerdict; 3] = [Self::Green, Self::Yellow, Self::Red];

    /// Card headline (one plain-language sentence per color).
    pub fn title(&self) -> &'static str {
        match self {
            Self::Green => "无记录",
            Self::Yellow => "潜在关联需核查",
            Self::Red => "直接利益冲突",
        }
    }

    /// Short badge/audit label.
    pub fn short_label(&self) -> &'static str {
        match self {
            Self::Green => "绿灯",
            Self::Yellow => "黄灯",
            Self::Red => "红灯",
        }
    }

    /// Card fallback advice when the backend `advice` is empty.
    pub fn default_advice(&self) -> &'static str {
        match self {
            Self::Green => {
                "现存及历史委托人、对方当事人、关联方均未命中；正式结论仍以 OA 利冲审批为准。"
            }
            Self::Yellow => "命中历史已结案主体或存在同名 / 关联线索，请人工核对后再决定是否承接。",
            Self::Red => {
                "该公司正处本所代理案件的对方当事人席位或存在未结冲突面，未获利冲审批前不得签约。"
            }
        }
    }

    pub fn symbol_name(&self) -> &'static str {
        match self {
            Self::Green => "checkmark.circle.fill",
            Self::Yellow => "exclamationmark.triangle.fill",
            Self::Red => "xmark.octagon.fill",
        }
    }

    /// Severity order when merging multiple entities (`red > yellow > green`).
    pub fn severity_rank(&self) -> u8 {
        match self {
            Self::Green => 0,
            Self::Yellow => 1,
            Self::Red => 2,
        }
    }

    /// Backend five levels (or a locally encoded color) → traffic light; degraded/unknown is yellow.
    pub fn from_backend_verdict(raw: &str, degraded: bool) -> Self {
        if degraded {
            return Self::Yellow;
        }
        match raw.trim().to_lowercase().as_str() {
            "block" | "red" => Self::Red,
            "none" | "green" => Self::Green,
            "review" | "approve" | "unknown" | "yellow" => Self::Yellow,
            _ => Self::Yellow,
        }
    }

    /// Merge several entity verdicts: the strictest one wins.
    pub fn worst(verdicts: &[ConflictCheckVerdict]) -> Self {
        verdicts
            .iter()
            .max_by_key(|verdict| verdict.severity_rank())
            .copied()
            .unwrap_or(Self::Green)
    }
}

// MARK: - `/cc` slash command parsing

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ConflictCheckSlashCommand {
    pub entities: Vec<String>,
}

impl ConflictCheckSlashCommand {
    pub fn new(entities: Vec<String>) -> Self {
        Self { entities }
    }

    pub fn primary_entity(&self) -> &str {
        self.entities.first().map(String::as_str).unwrap_or("")
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum ConflictCheckCommandOutcome {
    NotCommand,
    MissingEntity,
    EntityTooLong,
    TooManyEntities,
    Command(ConflictCheckSlashCommand),
}

pub struct ConflictCheckCommandParser;

impl ConflictCheckCommandParser {
    pub const PREFIX: &'static str = "/cc";
    /// Max single entity length (longer reads as a pasted case body).
    pub const MAX_ENTITY_LENGTH: usize = 60;
    /// Max entities per quick ask (backend caps at 20; 1–5 is enough here).
    pub const MAX_ENTITY_COUNT: usize = 5;

    /// Only `/cc` followed by whitespace or end-of-input is a command (`/compact`, `/ccc` are not).
    pub fn parse(text: &str) -> ConflictCheckCommandOutcome {
        let trimmed = text.trim();
        let Some(remainder) = trimmed.strip_prefix(Self::PREFIX) else {
            return ConflictCheckCommandOutcome::NotCommand;
        };
        // `/cc某公司` (no space) and `/ccx …` are rejected to avoid eating other `/cc*` commands.
        if let Some(first) = remainder.chars().next() {
            if !Self::is_separator(first) {
                return ConflictCheckCommandOutcome::NotCommand;
            }
        }
        if remainder.contains('\n') || remainder.contains('\r') {
            return ConflictCheckCommandOutcome::NotCommand;
        }
        let entities = Self::entity_candidates(remainder);
        if entities.is_empty() {
            return ConflictCheckCommandOutcome::MissingEntity;
        }
        if entities.len() > Self::MAX_ENTITY_COUNT {
            return ConflictCheckCommandOutcome::TooManyEntities;
        }
        if entities
            .iter()
            .any(|entity| entity.chars().count() > Self::MAX_ENTITY_LENGTH)
        {
            return ConflictCheckCommandOutcome::EntityTooLong;
        }
        ConflictCheckCommandOutcome::Command(ConflictCheckSlashCommand::new(entities))
    }

    /// Split entities on whitespace and list punctuation (、,，;；), dropping empties and dupes in order.
    pub fn entity_candidates(raw: &str) -> Vec<String> {
        let mut seen = std::collections::BTreeSet::new();
        let mut result = Vec::new();
        for piece in raw.split(Self::is_separator) {
            let entity = piece.trim();
            if entity.is_empty() || !seen.insert(entity.to_string()) {
                continue;
            }
            result.push(entity.to_string());
        }
        result
    }

    fn is_separator(character: char) -> bool {
        character.is_whitespace() || matches!(character, '、' | ',' | '，' | ';' | '；')
    }
}

// MARK: - Hits, results and audit records

fn pick<'a>(map: &'a serde_json::Map<String, Value>, keys: &[&str]) -> Option<&'a Value> {
    keys.iter().find_map(|key| map.get(*key))
}

fn pick_string(map: &serde_json::Map<String, Value>, keys: &[&str]) -> String {
    pick(map, keys)
        .and_then(|value| value.as_str())
        .unwrap_or("")
        .to_string()
}

fn pick_bool(map: &serde_json::Map<String, Value>, keys: &[&str]) -> bool {
    match pick(map, keys) {
        Some(Value::Bool(flag)) => *flag,
        Some(Value::String(text)) => text.eq_ignore_ascii_case("true"),
        _ => false,
    }
}

fn pick_i64(map: &serde_json::Map<String, Value>, keys: &[&str]) -> Option<i64> {
    match pick(map, keys) {
        Some(Value::Number(number)) => number.as_i64(),
        Some(Value::String(text)) => text.trim().parse().ok(),
        _ => None,
    }
}

fn as_object(value: Value) -> serde_json::Map<String, Value> {
    match value {
        Value::Object(map) => map,
        _ => serde_json::Map::new(),
    }
}

/// One hit OA case (mirrors the backend `hits[]` snake_case wire fields).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ConflictCheckHit {
    pub project_name: String,
    pub project_no: String,
    pub customer_name: String,
    pub status: String,
    pub status_open: bool,
    pub manager_name: String,
    pub relation: String,
    #[serde(rename = "apptype")]
    pub app_type: String,
    pub card_no: String,
    /// Verdict label: `本所客户` / `案中他方`.
    pub role: String,
    /// Original ruling basis from OA party-type annotation, e.g. `对方当事人`.
    pub party_type: String,
    pub manager_is_me: bool,
}

impl Default for ConflictCheckHit {
    fn default() -> Self {
        Self {
            project_name: String::new(),
            project_no: String::new(),
            customer_name: String::new(),
            status: String::new(),
            status_open: false,
            manager_name: String::new(),
            relation: String::new(),
            app_type: String::new(),
            card_no: String::new(),
            role: String::new(),
            party_type: String::new(),
            manager_is_me: false,
        }
    }
}

impl ConflictCheckHit {
    pub fn id(&self) -> String {
        format!(
            "{}|{}|{}|{}",
            self.project_no, self.project_name, self.status, self.role
        )
    }
}

impl<'de> Deserialize<'de> for ConflictCheckHit {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let map = as_object(Value::deserialize(deserializer)?);
        Ok(Self {
            project_name: pick_string(&map, &["project_name", "projectName"]),
            project_no: pick_string(&map, &["project_no", "projectNo"]),
            customer_name: pick_string(&map, &["customer_name", "customerName"]),
            status: pick_string(&map, &["status"]),
            status_open: pick_bool(&map, &["status_open", "statusOpen"]),
            manager_name: pick_string(&map, &["manager_name", "managerName"]),
            relation: pick_string(&map, &["relation"]),
            app_type: pick_string(&map, &["apptype", "app_type", "appType"]),
            card_no: pick_string(&map, &["card_no", "cardNo"]),
            role: pick_string(&map, &["role"]),
            party_type: pick_string(&map, &["party_type", "partyType"]),
            manager_is_me: pick_bool(&map, &["manager_is_me", "managerIsMe"]),
        })
    }
}

/// One `/cc` conflict-check verdict (decodable directly from the backend check response).
#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct ConflictCheckResult {
    /// Checked entity (local field; wire decode leaves it empty for the caller to fill).
    pub entity: String,
    /// Traffic-light verdict mapped from the backend five levels.
    pub verdict: ConflictCheckVerdict,
    /// Original backend five-level value (`block / approve / review / none / unknown`).
    pub backend_verdict: String,
    pub advice: String,
    pub hits: Vec<ConflictCheckHit>,
    pub total: i64,
    pub degraded_reason: Option<String>,
    pub checked_at: String,
}

impl ConflictCheckResult {
    #[allow(clippy::too_many_arguments)]
    pub fn new(
        entity: &str,
        verdict: ConflictCheckVerdict,
        backend_verdict: &str,
        advice: &str,
        hits: Vec<ConflictCheckHit>,
        total: Option<i64>,
        degraded_reason: Option<String>,
        checked_at: &str,
    ) -> Self {
        let total = total.unwrap_or(hits.len() as i64);
        Self {
            entity: entity.to_string(),
            verdict,
            backend_verdict: backend_verdict.to_string(),
            advice: advice.to_string(),
            hits,
            total,
            degraded_reason,
            checked_at: checked_at.to_string(),
        }
    }

    /// Whether the check failed / degraded; such a result must never be treated as "no conflict".
    pub fn is_degraded(&self) -> bool {
        let raw = self.backend_verdict.trim().to_lowercase();
        raw.is_empty()
            || raw == "unknown"
            || self
                .degraded_reason
                .as_deref()
                .map(|reason| !reason.is_empty())
                .unwrap_or(false)
    }

    /// Advice to display: backend text first, falling back to the color's default sentence.
    pub fn display_advice(&self) -> &str {
        let trimmed = self.advice.trim();
        if trimmed.is_empty() {
            self.verdict.default_advice()
        } else {
            trimmed
        }
    }

    /// Assemble a verdict from the backend five-level result (degraded or `unknown` → yellow).
    #[allow(clippy::too_many_arguments)]
    pub fn from_backend(
        entity: &str,
        backend_verdict: &str,
        advice: &str,
        hits: Vec<ConflictCheckHit>,
        total: Option<i64>,
        degraded_reason: Option<String>,
        checked_at: &str,
    ) -> Self {
        let raw = backend_verdict.trim().to_lowercase();
        let degraded = degraded_reason
            .as_deref()
            .map(|reason| !reason.is_empty())
            .unwrap_or(false)
            || raw.is_empty()
            || raw == "unknown";
        let verdict = ConflictCheckVerdict::from_backend_verdict(&raw, degraded);
        Self::new(
            entity,
            verdict,
            &raw,
            advice,
            hits,
            total,
            degraded_reason,
            checked_at,
        )
    }

    /// Build the 《利冲初筛核查留痕记录》 carrier.
    pub fn make_record(
        &self,
        operator_name: &str,
        note: &str,
        saved_at: &str,
    ) -> ConflictCheckRecord {
        ConflictCheckRecord {
            id: uuid::Uuid::new_v4().to_string(),
            entity: self.entity.clone(),
            verdict: self.verdict,
            backend_verdict: self.backend_verdict.clone(),
            advice: self.display_advice().to_string(),
            hit_count: self.hits.len() as i64,
            is_degraded: self.is_degraded(),
            checked_at: self.checked_at.clone(),
            saved_at: saved_at.to_string(),
            operator_name: operator_name.to_string(),
            note: note.to_string(),
        }
    }
}

impl<'de> Deserialize<'de> for ConflictCheckResult {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let map = as_object(Value::deserialize(deserializer)?);
        let entity = pick_string(&map, &["entity"]);
        let raw_verdict = pick(&map, &["verdict"])
            .and_then(|value| value.as_str())
            .unwrap_or("unknown")
            .to_string();
        let reason = pick(&map, &["degraded_reason", "degradedReason"])
            .and_then(|value| value.as_str())
            .map(str::to_string);
        let degraded = reason
            .as_deref()
            .map(|value| !value.is_empty())
            .unwrap_or(false)
            || raw_verdict.to_lowercase() == "unknown";
        let verdict = ConflictCheckVerdict::from_backend_verdict(&raw_verdict, degraded);
        let backend_verdict = pick(&map, &["backend_verdict", "backendVerdict"])
            .and_then(|value| value.as_str())
            .map(str::to_string)
            .unwrap_or_else(|| raw_verdict.clone());
        let advice = pick_string(&map, &["advice"]);
        let hits: Vec<ConflictCheckHit> = match pick(&map, &["hits"]) {
            Some(Value::Array(items)) => items
                .clone()
                .into_iter()
                .filter_map(|item| serde_json::from_value(item).ok())
                .collect(),
            _ => Vec::new(),
        };
        let total = pick_i64(&map, &["total"]).unwrap_or(hits.len() as i64);
        let checked_at = pick(&map, &["checked_at", "checkedAt"])
            .map(|value| match value {
                Value::String(text) => text.clone(),
                other => other.to_string(),
            })
            .unwrap_or_default();
        Ok(Self {
            entity,
            verdict,
            backend_verdict,
            advice,
            hits,
            total,
            degraded_reason: reason,
            checked_at,
        })
    }
}

/// 《利冲初筛核查留痕记录》 carrier for audit ledger / export.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ConflictCheckRecord {
    pub id: String,
    pub entity: String,
    pub verdict: ConflictCheckVerdict,
    pub backend_verdict: String,
    pub advice: String,
    pub hit_count: i64,
    pub is_degraded: bool,
    pub checked_at: String,
    pub saved_at: String,
    pub operator_name: String,
    pub note: String,
}

impl ConflictCheckRecord {
    /// One-line audit summary (list / export first line).
    pub fn summary_line(&self) -> String {
        let degrade = if self.is_degraded {
            "（含降级，请人工核查）"
        } else {
            ""
        };
        format!(
            "{} · {} {}{} · 命中 {} 条",
            self.entity,
            self.verdict.short_label(),
            self.verdict.title(),
            degrade,
            self.hit_count
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn command_parser_accepts_chinese_entities_and_dedupes() {
        assert_eq!(
            ConflictCheckCommandParser::parse("/cc 示例甲公司"),
            ConflictCheckCommandOutcome::Command(ConflictCheckSlashCommand::new(vec![
                "示例甲公司".to_string()
            ]))
        );
        assert_eq!(
            ConflictCheckCommandParser::parse("  /cc   示例甲科技有限公司  "),
            ConflictCheckCommandOutcome::Command(ConflictCheckSlashCommand::new(vec![
                "示例甲科技有限公司".to_string()
            ]))
        );
        let separated = ConflictCheckCommandParser::parse("/cc 示例甲公司、示例乙公司，示例丙公司");
        let ConflictCheckCommandOutcome::Command(command) = separated else {
            panic!("expected command");
        };
        assert_eq!(command.entities, vec!["示例甲公司", "示例乙公司", "示例丙公司"]);
        assert_eq!(command.primary_entity(), "示例甲公司");

        assert_eq!(
            ConflictCheckCommandParser::parse("/cc\t示例甲公司\u{3000}示例乙公司"),
            ConflictCheckCommandOutcome::Command(ConflictCheckSlashCommand::new(vec![
                "示例甲公司".to_string(),
                "示例乙公司".to_string()
            ]))
        );
        // Duplicate entities collapse in order.
        assert_eq!(
            ConflictCheckCommandParser::parse("/cc 示例甲公司 示例甲公司 示例乙公司"),
            ConflictCheckCommandOutcome::Command(ConflictCheckSlashCommand::new(vec![
                "示例甲公司".to_string(),
                "示例乙公司".to_string()
            ]))
        );
        assert!(ConflictCheckCommandParser::entity_candidates(" 、 ,，;； ").is_empty());
        assert_eq!(
            ConflictCheckCommandParser::parse("/cc"),
            ConflictCheckCommandOutcome::MissingEntity
        );
        assert_eq!(
            ConflictCheckCommandParser::parse("/cc    "),
            ConflictCheckCommandOutcome::MissingEntity
        );
    }

    #[test]
    fn command_parser_rejects_other_commands_multiline_and_overlong() {
        for raw in [
            "示例甲公司",
            "cc 示例甲公司",
            "/c 示例甲公司",
            "/compact",
            "/ccc 示例甲公司",
            "/cc示例甲公司",
            "/cc 示例甲公司\n再帮我写一份起诉状",
            "",
        ] {
            assert_eq!(
                ConflictCheckCommandParser::parse(raw),
                ConflictCheckCommandOutcome::NotCommand,
                "must not parse: {raw:?}"
            );
        }

        let max = ConflictCheckCommandParser::MAX_ENTITY_LENGTH;
        let at_limit = "案".repeat(max);
        assert_eq!(
            ConflictCheckCommandParser::parse(&format!("/cc {at_limit}")),
            ConflictCheckCommandOutcome::Command(ConflictCheckSlashCommand::new(vec![at_limit.clone()]))
        );
        assert_eq!(
            ConflictCheckCommandParser::parse(&format!("/cc {}案", at_limit)),
            ConflictCheckCommandOutcome::EntityTooLong
        );

        let five: Vec<String> = (1..=5).map(|index| format!("示例{index}公司")).collect();
        assert_eq!(
            ConflictCheckCommandParser::parse(&format!("/cc {}", five.join(" "))),
            ConflictCheckCommandOutcome::Command(ConflictCheckSlashCommand::new(five))
        );
        let six: Vec<String> = (1..=6).map(|index| format!("示例{index}公司")).collect();
        assert_eq!(
            ConflictCheckCommandParser::parse(&format!("/cc {}", six.join(" "))),
            ConflictCheckCommandOutcome::TooManyEntities
        );
    }

    #[test]
    fn verdict_maps_backend_five_levels_to_traffic_light() {
        assert_eq!(ConflictCheckVerdict::from_backend_verdict("block", false), ConflictCheckVerdict::Red);
        assert_eq!(ConflictCheckVerdict::from_backend_verdict("review", false), ConflictCheckVerdict::Yellow);
        assert_eq!(ConflictCheckVerdict::from_backend_verdict("approve", false), ConflictCheckVerdict::Yellow);
        assert_eq!(ConflictCheckVerdict::from_backend_verdict("none", false), ConflictCheckVerdict::Green);
        assert_eq!(ConflictCheckVerdict::from_backend_verdict("unknown", false), ConflictCheckVerdict::Yellow);
        assert_eq!(ConflictCheckVerdict::from_backend_verdict("", false), ConflictCheckVerdict::Yellow);
        assert_eq!(ConflictCheckVerdict::from_backend_verdict(" BLOCK ", false), ConflictCheckVerdict::Red);
        // A degraded check never lights green.
        assert_eq!(ConflictCheckVerdict::from_backend_verdict("none", true), ConflictCheckVerdict::Yellow);
        assert_eq!(
            ConflictCheckVerdict::worst(&[
                ConflictCheckVerdict::Green,
                ConflictCheckVerdict::Yellow,
                ConflictCheckVerdict::Red
            ]),
            ConflictCheckVerdict::Red
        );
        assert_eq!(
            ConflictCheckVerdict::worst(&[ConflictCheckVerdict::Green, ConflictCheckVerdict::Yellow]),
            ConflictCheckVerdict::Yellow
        );
        assert_eq!(ConflictCheckVerdict::worst(&[]), ConflictCheckVerdict::Green);
        assert!(ConflictCheckVerdict::Red.severity_rank() > ConflictCheckVerdict::Yellow.severity_rank());
        assert_eq!(ConflictCheckVerdict::Green.title(), "无记录");
        assert_eq!(ConflictCheckVerdict::Yellow.title(), "潜在关联需核查");
        assert_eq!(ConflictCheckVerdict::Red.title(), "直接利益冲突");
        for verdict in ConflictCheckVerdict::ALL {
            assert!(!verdict.symbol_name().is_empty());
            assert!(!verdict.default_advice().is_empty());
        }
    }

    #[test]
    fn result_decodes_backend_wire_payload_and_degrades_to_yellow() {
        let wire = r#"{
          "verdict": "block",
          "advice": "命中的未结案件与本次立项构成直接冲突面",
          "total": 1,
          "hits": [{
            "role": "案中他方",
            "project_name": "示例项目",
            "project_no": "P-001",
            "customer_name": "示例甲公司",
            "status": "在办中",
            "status_open": true,
            "manager_name": "示例律师",
            "relation": "",
            "apptype": "诉讼",
            "card_no": "",
            "party_type": "对方当事人",
            "manager_is_me": false
          }],
          "degraded_reason": null
        }"#;
        let decoded: ConflictCheckResult = serde_json::from_str(wire).expect("decode");
        assert_eq!(decoded.verdict, ConflictCheckVerdict::Red);
        assert_eq!(decoded.backend_verdict, "block");
        assert_eq!(decoded.total, 1);
        assert_eq!(decoded.hits.len(), 1);
        assert_eq!(decoded.hits[0].project_name, "示例项目");
        assert_eq!(decoded.hits[0].project_no, "P-001");
        assert!(decoded.hits[0].status_open);
        assert_eq!(decoded.hits[0].party_type, "对方当事人");
        assert!(!decoded.is_degraded());
        assert_eq!(decoded.display_advice(), "命中的未结案件与本次立项构成直接冲突面");

        let degraded_wire =
            r#"{"verdict": "unknown", "advice": "", "total": 0, "hits": [], "degraded_reason": "OA 登录态失效"}"#;
        let degraded: ConflictCheckResult = serde_json::from_str(degraded_wire).expect("decode");
        assert_eq!(degraded.verdict, ConflictCheckVerdict::Yellow);
        assert!(degraded.is_degraded());
        assert_eq!(
            degraded.display_advice(),
            ConflictCheckVerdict::Yellow.default_advice()
        );

        let none = ConflictCheckResult::from_backend(
            "示例甲公司",
            "none",
            "",
            Vec::new(),
            None,
            None,
            "",
        );
        assert_eq!(none.verdict, ConflictCheckVerdict::Green);
        assert!(!none.is_degraded());
        assert_eq!(none.total, 0);
        let round_tripped: ConflictCheckResult =
            serde_json::from_str(&serde_json::to_string(&none).expect("encode")).expect("decode");
        assert_eq!(round_tripped.verdict, ConflictCheckVerdict::Green);
        assert_eq!(round_tripped.entity, "示例甲公司");
        assert_eq!(round_tripped.backend_verdict, "none");
    }

    #[test]
    fn hit_deserialization_is_tolerant_to_missing_and_null_fields() {
        let sparse: ConflictCheckHit =
            serde_json::from_str(r#"{"project_name":"示例项目","status_open":null,"extra":1}"#)
                .expect("decode");
        assert_eq!(sparse.project_name, "示例项目");
        assert_eq!(sparse.project_no, "");
        assert!(!sparse.status_open);
        assert_eq!(sparse.id(), "|示例项目||");

        let garbled: ConflictCheckHit = serde_json::from_str("null").expect("tolerant");
        assert_eq!(garbled, ConflictCheckHit::default());
    }

    #[test]
    fn record_carries_audit_trail_and_summary_line() {
        let hit = ConflictCheckHit {
            project_name: "示例项目".to_string(),
            project_no: "P-001".to_string(),
            customer_name: "示例甲公司".to_string(),
            status: "在办中".to_string(),
            status_open: true,
            role: "案中他方".to_string(),
            party_type: "对方当事人".to_string(),
            ..ConflictCheckHit::default()
        };
        let result = ConflictCheckResult::new(
            "示例甲公司",
            ConflictCheckVerdict::Red,
            "block",
            "示例建议",
            vec![hit],
            None,
            None,
            "2026-12-20T10:00:00Z",
        );
        assert_eq!(result.total, 1);
        let record = result.make_record("示例律师", "已复核", "2026-12-20T10:05:00Z");
        assert_eq!(record.entity, "示例甲公司");
        assert_eq!(record.hit_count, 1);
        assert!(!record.is_degraded);
        assert_eq!(record.advice, "示例建议");
        assert_eq!(record.operator_name, "示例律师");
        assert_eq!(record.note, "已复核");
        assert!(!record.id.is_empty());
        assert!(record
            .summary_line()
            .contains("示例甲公司 · 红灯 直接利益冲突 · 命中 1 条"));

        let degraded = ConflictCheckResult::from_backend(
            "示例乙公司",
            "unknown",
            "",
            Vec::new(),
            Some(0),
            Some("OA 超时".to_string()),
            "2026-12-20T10:00:00Z",
        );
        let degraded_record = degraded.make_record("", "", "2026-12-20T10:06:00Z");
        assert!(degraded_record.is_degraded);
        assert!(degraded_record.summary_line().contains("含降级，请人工核查"));
        assert!(degraded_record.summary_line().contains("黄灯"));

        let encoded = serde_json::to_string(&degraded_record).expect("encode");
        let decoded: ConflictCheckRecord = serde_json::from_str(&encoded).expect("decode");
        assert_eq!(decoded, degraded_record);
    }
}
