//! 按需多答的纯值模型：目录 / 校验问题 / 选择 / 发送计划。
//!
//! 对齐 Apple `FachuanKit/MultiLaneModel.swift`，与后端 `apps/agent/services/chat/multi.py`
//! 的契约对齐：
//! - [`MultiLaneSelection::MAX_LANES`] = 5 是硬上限，超过在发送前拦截（服务端同样 400，不静默截断）；
//! - 同一 kind 只保留第一项（`normalized`），不支持同 kind 多模型；
//! - 选择器只显式开放 1–3 栏：0 栏 = 会话默认单答，1 栏 = 单答该后端，2–3 栏 = 显式多答；
//! - 切后端时保留旧 model / thinking_level 并重新校验，不自动替换成新后端的默认模型。
//!
//! 职责边界：Apple 同文件里的逐栏运行态（`LaneKey` / `LaneStatus` / `MultiLaneRunTracker`）
//! 在 Linux 侧由 [`crate::run_registry`] 承担（`SessionRun` 已按 lane 记 bubble / run_id /
//! 关闭状态），本文件不再造第二套同类概念。
//!
//! 与 Apple 的差异（诚实声明）：Rust [`BackendOption`] 的 `models` / `thinking_levels` 是
//! 非可选 `Vec`，空列表一律按「不限制」处理（Apple 的非 nil 空数组会拒绝任何显式模型 / 档位）。

use crate::models::{AgentSpec, BackendOption};
use std::collections::HashSet;

fn tone(value: Option<&str>) -> Option<&str> {
    let trimmed = value.unwrap_or("").trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed)
    }
}

// MARK: - 目录

/// 本轮可用的后端清单 + 账号权限 + 单答默认后端。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct MultiLaneCatalog {
    pub backends: Vec<BackendOption>,
    /// 当前账号有权限使用的后端 kind；`None` = 不额外限制（以 `available` 为准）。
    pub permitted_kinds: Option<HashSet<String>>,
    /// 单答（未显式选栏）时使用的会话默认后端；`None` = 取清单第一项可用者。
    pub default_kind: Option<String>,
}

impl MultiLaneCatalog {
    pub fn new(
        backends: Vec<BackendOption>,
        permitted_kinds: Option<HashSet<String>>,
        default_kind: Option<&str>,
    ) -> Self {
        Self {
            backends,
            permitted_kinds,
            default_kind: tone(default_kind).map(|k| k.to_string()),
        }
    }

    pub fn backend(&self, kind: &str) -> Option<&BackendOption> {
        let key = tone(Some(kind))?;
        self.backends.iter().find(|backend| backend.kind == key)
    }

    pub fn is_permitted(&self, kind: &str) -> bool {
        match &self.permitted_kinds {
            None => true,
            Some(permitted) => tone(Some(kind)).is_some_and(|key| permitted.contains(key)),
        }
    }

    /// 单答时实际使用的后端：显式 `default_kind` 优先（即便不可用也要在发前报出原因），
    /// 否则取第一项可用且有权限的后端。
    pub fn resolved_default_kind(&self) -> Option<String> {
        if let Some(declared) = tone(self.default_kind.as_deref()) {
            return Some(declared.to_string());
        }
        self.backends
            .iter()
            .find(|backend| backend.available && self.is_permitted(&backend.kind))
            .map(|backend| backend.kind.clone())
    }
}

// MARK: - 校验问题

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MultiLaneIssue {
    DuplicateKind(String),
    TooManyLanes(usize),
    UnknownBackend(String),
    BackendUnavailable { kind: String, reason: String },
    NoPermission(String),
    ModelUnavailable { backend: String, model: String },
    ThinkingUnavailable { backend: String, level: String },
    NoDefaultBackend,
}

impl MultiLaneIssue {
    pub fn lane_kind(&self) -> Option<&str> {
        match self {
            MultiLaneIssue::DuplicateKind(kind)
            | MultiLaneIssue::UnknownBackend(kind)
            | MultiLaneIssue::NoPermission(kind) => Some(kind),
            MultiLaneIssue::BackendUnavailable { kind, .. } => Some(kind),
            MultiLaneIssue::ModelUnavailable { backend, .. }
            | MultiLaneIssue::ThinkingUnavailable { backend, .. } => Some(backend),
            MultiLaneIssue::TooManyLanes(_) | MultiLaneIssue::NoDefaultBackend => None,
        }
    }

    pub fn message(&self) -> String {
        match self {
            MultiLaneIssue::DuplicateKind(kind) if kind.is_empty() => "同一后端只能保留一栏".to_string(),
            MultiLaneIssue::DuplicateKind(kind) => {
                format!("同一后端只能保留一栏（{kind} 已选过），不支持同 kind 多模型")
            }
            MultiLaneIssue::TooManyLanes(limit) => format!("最多同时选择 {limit} 栏回答"),
            MultiLaneIssue::UnknownBackend(kind) if kind.is_empty() => "未选择后端".to_string(),
            MultiLaneIssue::UnknownBackend(kind) => format!("后端清单中没有 {kind}"),
            MultiLaneIssue::BackendUnavailable { kind, reason } if reason.is_empty() => {
                format!("{kind} 当前不可用")
            }
            MultiLaneIssue::BackendUnavailable { kind, reason } => {
                format!("{kind} 当前不可用：{reason}")
            }
            MultiLaneIssue::NoPermission(kind) => format!("当前账号无权限使用 {kind}"),
            MultiLaneIssue::ModelUnavailable { backend, model } => {
                format!("{backend} 不提供模型 {model}，请重新选择（不会自动替换）")
            }
            MultiLaneIssue::ThinkingUnavailable { backend, level } => {
                format!("{backend} 不支持思考档位 {level}，请重新选择（不会自动替换）")
            }
            MultiLaneIssue::NoDefaultBackend => "没有可用的默认后端".to_string(),
        }
    }
}

// MARK: - 选择

/// 一栏的选择：后端 + 可选模型 + 可选思考档位（`None` = 平台默认）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MultiLaneChoice {
    pub kind: String,
    pub model: Option<String>,
    pub thinking_level: Option<String>,
}

impl MultiLaneChoice {
    pub fn new(kind: &str, model: Option<&str>, thinking_level: Option<&str>) -> Self {
        Self {
            kind: tone(Some(kind)).unwrap_or("").to_string(),
            model: tone(model).map(|m| m.to_string()),
            thinking_level: tone(thinking_level).map(|l| l.to_string()),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MultiLaneEditResult {
    Added(MultiLaneChoice),
    Removed(MultiLaneChoice),
    Rejected(Vec<MultiLaneIssue>),
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MultiLaneSwitchOutcome {
    Switched { choice: MultiLaneChoice, issues: Vec<MultiLaneIssue> },
    Unchanged(MultiLaneChoice),
    Rejected(Vec<MultiLaneIssue>),
}

/// 本轮参与方的值驱动选择。空 `lanes` = 单答会话默认后端；显式选 1 栏 = 单答该后端；
/// 选 2–3 栏 = 按需多答。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct MultiLaneSelection {
    pub lanes: Vec<MultiLaneChoice>,
    pub default_kind: Option<String>,
}

impl MultiLaneSelection {
    /// 与后端 `services/chat/multi.py` 的 `MAX_ANSWERS` 同值：硬上限，超过发前拦截。
    pub const MAX_LANES: usize = 5;
    /// 原生按需多答选择器显式开放的栏数（值驱动 UI 的范围）。
    pub const PICKER_LANE_RANGE: (usize, usize) = (1, 3);
    /// 显式多答的栏数范围（1 栏是单答，不叫多答）。
    pub const EXPLICIT_MULTI_RANGE: (usize, usize) = (2, 3);

    pub fn new(lanes: Vec<MultiLaneChoice>, default_kind: Option<&str>) -> Self {
        Self { lanes, default_kind: tone(default_kind).map(|k| k.to_string()) }
    }

    /// 去重（同 kind 只保留第一项，含其模型与思考档位）并截到硬上限 5。
    pub fn normalized(&self) -> MultiLaneSelection {
        let mut seen: HashSet<String> = HashSet::new();
        let mut kept: Vec<MultiLaneChoice> = Vec::new();
        for lane in &self.lanes {
            let Some(kind) = tone(Some(&lane.kind)) else { continue };
            if !seen.insert(kind.to_string()) {
                continue;
            }
            kept.push(MultiLaneChoice::new(kind, lane.model.as_deref(), lane.thinking_level.as_deref()));
            if kept.len() == Self::MAX_LANES {
                break;
            }
        }
        MultiLaneSelection { lanes: kept, default_kind: self.default_kind.clone() }
    }

    pub fn is_multi(&self) -> bool {
        self.normalized().lanes.len() >= Self::EXPLICIT_MULTI_RANGE.0
    }

    fn index_of(&self, kind: &str) -> Option<usize> {
        let key = tone(Some(kind))?;
        self.lanes.iter().position(|lane| tone(Some(&lane.kind)) == Some(key))
    }

    /// 追加一栏：同 kind 拒绝并保留第一项；达到硬上限 5 拒绝。
    pub fn add(&mut self, choice: MultiLaneChoice) -> MultiLaneEditResult {
        let Some(kind) = tone(Some(&choice.kind)) else {
            return MultiLaneEditResult::Rejected(vec![MultiLaneIssue::UnknownBackend(String::new())]);
        };
        if self.index_of(kind).is_some() {
            return MultiLaneEditResult::Rejected(vec![MultiLaneIssue::DuplicateKind(kind.to_string())]);
        }
        if self.lanes.len() >= Self::MAX_LANES {
            return MultiLaneEditResult::Rejected(vec![MultiLaneIssue::TooManyLanes(Self::MAX_LANES)]);
        }
        let added = MultiLaneChoice::new(kind, choice.model.as_deref(), choice.thinking_level.as_deref());
        self.lanes.push(added.clone());
        MultiLaneEditResult::Added(added)
    }

    pub fn add_kind(&mut self, kind: &str, model: Option<&str>, thinking_level: Option<&str>) -> MultiLaneEditResult {
        self.add(MultiLaneChoice::new(kind, model, thinking_level))
    }

    /// 选择器勾选 / 取消：已选则移除，未选则追加（受同 kind 与上限约束）。
    pub fn toggle(&mut self, kind: &str) -> MultiLaneEditResult {
        let Some(key) = tone(Some(kind)) else {
            return MultiLaneEditResult::Rejected(vec![MultiLaneIssue::UnknownBackend(String::new())]);
        };
        if let Some(index) = self.index_of(key) {
            return MultiLaneEditResult::Removed(self.lanes.remove(index));
        }
        self.add(MultiLaneChoice::new(key, None, None))
    }

    pub fn set_model(&mut self, model: Option<&str>, for_kind: &str) -> bool {
        let Some(index) = self.index_of(for_kind) else { return false };
        self.lanes[index].model = tone(model).map(|m| m.to_string());
        true
    }

    pub fn set_thinking_level(&mut self, level: Option<&str>, for_kind: &str) -> bool {
        let Some(index) = self.index_of(for_kind) else { return false };
        self.lanes[index].thinking_level = tone(level).map(|l| l.to_string());
        true
    }

    /// 切换某栏后端：旧 model / thinking_level 原样保留并立即按新后端重校验。
    /// 不自动替换成新后端的默认模型——新默认可能更贵，必须由用户显式确认。
    pub fn switch_backend(&mut self, from_kind: &str, to_kind: &str, catalog: &MultiLaneCatalog) -> MultiLaneSwitchOutcome {
        let old = tone(Some(from_kind)).unwrap_or("");
        let Some(index) = self.index_of(old).filter(|_| !old.is_empty()) else {
            return MultiLaneSwitchOutcome::Rejected(vec![MultiLaneIssue::UnknownBackend(old.to_string())]);
        };
        let Some(next) = tone(Some(to_kind)) else {
            return MultiLaneSwitchOutcome::Rejected(vec![MultiLaneIssue::UnknownBackend(String::new())]);
        };
        if next == old {
            return MultiLaneSwitchOutcome::Unchanged(self.lanes[index].clone());
        }
        if self.index_of(next).is_some() {
            return MultiLaneSwitchOutcome::Rejected(vec![MultiLaneIssue::DuplicateKind(next.to_string())]);
        }
        let mut choice = self.lanes[index].clone();
        choice.kind = next.to_string();
        self.lanes[index] = choice.clone();
        let issues = choice_issues(&choice, catalog);
        MultiLaneSwitchOutcome::Switched { choice, issues }
    }

    /// 发送前校验：重复 kind / 超限 / 不可用 / 无权限 / 模型或档位缺失全部拦截。
    pub fn validation(&self, catalog: &MultiLaneCatalog) -> Vec<MultiLaneIssue> {
        if self.lanes.is_empty() {
            let kind = tone(self.default_kind.as_deref())
                .map(|k| k.to_string())
                .or_else(|| catalog.resolved_default_kind());
            return match kind {
                Some(kind) => backend_issues(&kind, catalog),
                None => vec![MultiLaneIssue::NoDefaultBackend],
            };
        }
        let mut issues: Vec<MultiLaneIssue> = Vec::new();
        if self.lanes.len() > Self::MAX_LANES {
            issues.push(MultiLaneIssue::TooManyLanes(Self::MAX_LANES));
        }
        let mut seen: HashSet<String> = HashSet::new();
        for lane in &self.lanes {
            let kind = tone(Some(&lane.kind)).unwrap_or("").to_string();
            if !seen.insert(kind.clone()) {
                issues.push(MultiLaneIssue::DuplicateKind(kind));
                continue;
            }
            issues.extend(choice_issues(lane, catalog));
        }
        issues
    }

    pub fn resolve(&self, catalog: &MultiLaneCatalog, has_materials: bool) -> MultiLaneResolution {
        let issues = self.validation(catalog);
        if !issues.is_empty() {
            return MultiLaneResolution { issues, plan: None };
        }
        let choices: Vec<MultiLaneChoice> = if self.lanes.is_empty() {
            let kind = tone(self.default_kind.as_deref())
                .map(|k| k.to_string())
                .or_else(|| catalog.resolved_default_kind());
            match kind {
                Some(kind) => vec![MultiLaneChoice::new(&kind, None, None)],
                None => {
                    return MultiLaneResolution { issues: vec![MultiLaneIssue::NoDefaultBackend], plan: None }
                }
            }
        } else {
            self.lanes.clone()
        };
        let participants: Vec<MultiLaneParticipant> = choices
            .iter()
            .map(|choice| {
                let kind = tone(Some(&choice.kind)).unwrap_or("").to_string();
                let label = catalog
                    .backend(&kind)
                    .map(|backend| backend.label.clone())
                    .filter(|label| !label.is_empty())
                    .unwrap_or_else(|| kind.clone());
                let spec = AgentSpec {
                    kind,
                    model: tone(choice.model.as_deref()).map(|m| m.to_string()),
                    thinking_level: tone(choice.thinking_level.as_deref()).map(|l| l.to_string()),
                };
                MultiLaneParticipant { spec, label }
            })
            .collect();
        MultiLaneResolution { issues: Vec::new(), plan: Some(MultiLanePlan::new(participants, has_materials)) }
    }

    /// 发前拦截入口：有任一问题就返回 `None`（不发送）。
    pub fn send_specs(&self, catalog: &MultiLaneCatalog) -> Option<Vec<AgentSpec>> {
        self.resolve(catalog, false).plan.map(|plan| plan.specs())
    }
}

fn backend_issues(kind: &str, catalog: &MultiLaneCatalog) -> Vec<MultiLaneIssue> {
    let Some(key) = tone(Some(kind)) else {
        return vec![MultiLaneIssue::UnknownBackend(String::new())];
    };
    let Some(backend) = catalog.backend(key) else {
        return vec![MultiLaneIssue::UnknownBackend(key.to_string())];
    };
    if !catalog.is_permitted(key) {
        return vec![MultiLaneIssue::NoPermission(key.to_string())];
    }
    if !backend.available {
        let reason = tone(Some(&backend.reason)).unwrap_or("后端未就绪").to_string();
        return vec![MultiLaneIssue::BackendUnavailable { kind: key.to_string(), reason }];
    }
    Vec::new()
}

fn choice_issues(choice: &MultiLaneChoice, catalog: &MultiLaneCatalog) -> Vec<MultiLaneIssue> {
    let mut issues = backend_issues(&choice.kind, catalog);
    if !issues.is_empty() {
        return issues;
    }
    let kind = tone(Some(&choice.kind)).unwrap_or("");
    let Some(backend) = catalog.backend(kind) else { return issues };
    // `models` / `thinking_levels` 为空 = 不限制（见模块文档的差异说明）。
    if let Some(model) = tone(choice.model.as_deref()) {
        if !backend.models.is_empty() && !backend.models.iter().any(|m| m == model) {
            issues.push(MultiLaneIssue::ModelUnavailable { backend: kind.to_string(), model: model.to_string() });
        }
    }
    if let Some(level) = tone(choice.thinking_level.as_deref()) {
        if !backend.thinking_levels.is_empty() && !backend.thinking_levels.iter().any(|l| l == level) {
            issues.push(MultiLaneIssue::ThinkingUnavailable { backend: kind.to_string(), level: level.to_string() });
        }
    }
    issues
}

// MARK: - 参与计划

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MultiLaneParticipant {
    pub spec: AgentSpec,
    pub label: String,
}

impl MultiLaneParticipant {
    pub fn new(spec: AgentSpec, label: &str) -> Self {
        Self { spec, label: label.to_string() }
    }

    pub fn kind(&self) -> &str {
        &self.spec.kind
    }

    pub fn summary(&self) -> String {
        let mut parts: Vec<String> = vec![self.label.clone()];
        if let Some(model) = tone(self.spec.model.as_deref()) {
            parts.push(model.to_string());
        }
        if let Some(level) = tone(self.spec.thinking_level.as_deref()) {
            parts.push(format!("思考 {level}"));
        }
        parts.join(" · ")
    }
}

/// 发前向律师展示的实际参与计划：实际参与者、真实请求数、材料外发提示与额外评审开销说明。
/// 额外评审开销只做定性提示，不编造金额 / 百分比 / token 数。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MultiLanePlan {
    pub participants: Vec<MultiLaneParticipant>,
    pub is_multi: bool,
    pub has_materials: bool,
    pub materials_notice: Option<String>,
    pub extra_review_notice: Option<String>,
}

impl MultiLanePlan {
    pub fn new(participants: Vec<MultiLaneParticipant>, has_materials: bool) -> Self {
        let is_multi = participants.len() > 1;
        let materials_notice = if is_multi && has_materials {
            let names: Vec<String> = participants.iter().map(|p| p.label.clone()).collect();
            Some(format!("本轮材料会同时发送给 {} 个后端：{}。", participants.len(), names.join("、")))
        } else {
            None
        };
        let extra_review_notice = is_multi.then(|| {
            "多答会增加额外评审开销：如需综合评审，评审批次会再调用模型，具体费用以实际用量为准。".to_string()
        });
        Self { participants, is_multi, has_materials, materials_notice, extra_review_notice }
    }

    pub fn specs(&self) -> Vec<AgentSpec> {
        self.participants.iter().map(|p| p.spec.clone()).collect()
    }

    /// 本轮实际会发出的后端请求数（每个参与后端各一次）。
    pub fn request_count(&self) -> usize {
        self.participants.len()
    }

    pub fn summary(&self) -> String {
        let descriptions: Vec<String> = self.participants.iter().map(|p| p.summary()).collect();
        match descriptions.len() {
            0 => "实际参与者：无".to_string(),
            1 => format!("实际参与者：{}", descriptions[0]),
            count => format!("实际参与者（{count} 个）：{}", descriptions.join("、")),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MultiLaneResolution {
    pub issues: Vec<MultiLaneIssue>,
    pub plan: Option<MultiLanePlan>,
}

impl MultiLaneResolution {
    pub fn can_send(&self) -> bool {
        self.issues.is_empty() && self.plan.is_some()
    }

    pub fn blocking_message(&self) -> Option<String> {
        if self.issues.is_empty() {
            return None;
        }
        Some(self.issues.iter().map(|issue| issue.message()).collect::<Vec<String>>().join("；"))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn backend(kind: &str, label: &str) -> BackendOption {
        BackendOption { kind: kind.to_string(), label: label.to_string(), available: true, ..Default::default() }
    }

    fn catalog() -> MultiLaneCatalog {
        let mut claude = backend("claude", "Claude");
        claude.models = vec!["m1".to_string(), "m2".to_string()];
        claude.thinking_levels = vec!["off".to_string(), "high".to_string()];
        let mut gpt = backend("gpt", "GPT");
        gpt.models = vec!["x".to_string()];
        let mut down = backend("down", "下线后端");
        down.available = false;
        MultiLaneCatalog::new(vec![claude, gpt, down, backend("gemini", "Gemini")], None, None)
    }

    fn issue_messages(issues: &[MultiLaneIssue]) -> Vec<String> {
        issues.iter().map(|issue| issue.message()).collect()
    }

    #[test]
    fn catalog_default_kind_prefers_declared_then_first_available_and_permitted() {
        let base = catalog();
        assert_eq!(base.resolved_default_kind().as_deref(), Some("claude"));
        assert!(base.is_permitted("whatever"));
        assert_eq!(base.backend(" gpt ").map(|b| b.label.as_str()), Some("GPT"));
        assert!(base.backend("ghost").is_none());

        let declared = MultiLaneCatalog::new(base.backends.clone(), None, Some("  down  "));
        assert_eq!(declared.default_kind.as_deref(), Some("down"));
        // 显式默认即便不可用也照原样返回（发前再报原因）。
        assert_eq!(declared.resolved_default_kind().as_deref(), Some("down"));

        let restricted = MultiLaneCatalog::new(base.backends.clone(), Some(HashSet::from(["gpt".to_string()])), None);
        assert_eq!(restricted.resolved_default_kind().as_deref(), Some("gpt"));
        assert!(!restricted.is_permitted("claude"));
        assert!(!restricted.is_permitted("  "));
    }

    #[test]
    fn add_toggle_and_hard_lane_limit() {
        let mut selection = MultiLaneSelection::default();
        assert!(matches!(selection.add_kind("claude", Some("m1"), Some("high")), MultiLaneEditResult::Added(_)));
        // 同 kind 再选：拒绝并保留第一项（含其模型与档位）。
        assert_eq!(
            selection.add_kind("claude", None, None),
            MultiLaneEditResult::Rejected(vec![MultiLaneIssue::DuplicateKind("claude".to_string())])
        );
        assert_eq!(selection.lanes[0].model.as_deref(), Some("m1"));

        // toggle：已选则移除，未选则追加（kind 去空白）。
        assert!(matches!(selection.toggle(" claude "), MultiLaneEditResult::Removed(_)));
        assert!(selection.lanes.is_empty());
        assert!(matches!(selection.toggle("gpt"), MultiLaneEditResult::Added(_)));
        // 空白 kind 拒绝。
        assert!(matches!(selection.toggle("   "), MultiLaneEditResult::Rejected(_)));

        let mut many = MultiLaneSelection::default();
        for kind in ["a", "b", "c", "d", "e"] {
            assert!(matches!(many.add_kind(kind, None, None), MultiLaneEditResult::Added(_)));
        }
        assert_eq!(
            many.add_kind("f", None, None),
            MultiLaneEditResult::Rejected(vec![MultiLaneIssue::TooManyLanes(MultiLaneSelection::MAX_LANES)])
        );
        assert_eq!(many.lanes.len(), 5);
    }

    #[test]
    fn model_and_thinking_edits_only_touch_the_named_lane() {
        let mut selection = MultiLaneSelection::new(vec![MultiLaneChoice::new("claude", None, None)], None);
        assert!(selection.set_model(Some(" m2 "), "claude"));
        assert!(selection.set_thinking_level(Some("high"), "claude"));
        assert_eq!(selection.lanes[0].model.as_deref(), Some("m2"));
        assert_eq!(selection.lanes[0].thinking_level.as_deref(), Some("high"));
        assert!(selection.set_thinking_level(None, "claude"));
        assert_eq!(selection.lanes[0].thinking_level, None);
        assert!(!selection.set_model(Some("m1"), "ghost"));
        assert!(!selection.set_thinking_level(Some("off"), "  "));
    }

    #[test]
    fn validation_reports_every_blocking_reason_in_user_wording() {
        let base = catalog();

        let bad = MultiLaneSelection::new(vec![MultiLaneChoice::new("claude", Some("m3"), Some("max"))], None);
        assert_eq!(
            issue_messages(&bad.validation(&base)),
            vec![
                "claude 不提供模型 m3，请重新选择（不会自动替换）".to_string(),
                "claude 不支持思考档位 max，请重新选择（不会自动替换）".to_string(),
            ]
        );

        // 不可用后端：空理由回落为「后端未就绪」。
        let down = MultiLaneSelection::new(vec![MultiLaneChoice::new("down", None, None)], None);
        let issues = down.validation(&base);
        assert_eq!(issues[0].message(), "down 当前不可用：后端未就绪");
        assert_eq!(issues[0].lane_kind(), Some("down"));

        let unknown = MultiLaneSelection::new(vec![MultiLaneChoice::new("ghost", None, None)], None);
        assert_eq!(issue_messages(&unknown.validation(&base)), vec!["后端清单中没有 ghost".to_string()]);
        let blank = MultiLaneSelection::new(vec![MultiLaneChoice::new("  ", None, None)], None);
        assert_eq!(blank.validation(&base)[0].message(), "未选择后端");

        // 无权限。
        let restricted = MultiLaneCatalog::new(base.backends.clone(), Some(HashSet::from(["claude".to_string()])), None);
        let gemini = MultiLaneSelection::new(vec![MultiLaneChoice::new("gemini", None, None)], None);
        assert_eq!(gemini.validation(&restricted)[0].message(), "当前账号无权限使用 gemini");

        // 空选择且没有可用默认 → 无默认后端；显式 default_kind 优先参与校验。
        let mut all_down = catalog();
        for item in all_down.backends.iter_mut() {
            item.available = false;
        }
        assert_eq!(MultiLaneSelection::default().validation(&all_down), vec![MultiLaneIssue::NoDefaultBackend]);
        assert_eq!(MultiLaneSelection::new(vec![], Some("down")).validation(&base).len(), 1);

        // 超限（绕过 add 直接构造）。
        let over = MultiLaneSelection::new(
            ["a", "b", "c", "d", "e", "f"].iter().map(|k| MultiLaneChoice::new(k, None, None)).collect(),
            None,
        );
        let issues = over.validation(&base);
        assert_eq!(issues[0], MultiLaneIssue::TooManyLanes(MultiLaneSelection::MAX_LANES));
        assert_eq!(issue_messages(&issues[0..1]), vec!["最多同时选择 5 栏回答".to_string()]);
    }

    #[test]
    fn switch_backend_keeps_model_and_revalidates_without_auto_replacement() {
        let base = catalog();
        let mut selection =
            MultiLaneSelection::new(vec![MultiLaneChoice::new("claude", Some("m1"), Some("high"))], None);
        match selection.switch_backend("claude", "gpt", &base) {
            MultiLaneSwitchOutcome::Switched { choice, issues } => {
                assert_eq!(choice.kind, "gpt");
                // 旧模型与档位原样保留，只给出原因，不自动换成新后端默认。
                assert_eq!(choice.model.as_deref(), Some("m1"));
                assert_eq!(choice.thinking_level.as_deref(), Some("high"));
                // gpt 的 thinking_levels 为空 → 按「不限制档位」处理（见模块文档差异说明），
                // 因此只报模型不可用一条。
                assert_eq!(
                    issue_messages(&issues),
                    vec!["gpt 不提供模型 m1，请重新选择（不会自动替换）".to_string()]
                );
            }
            other => panic!("预期 Switched，得到 {other:?}"),
        }
        assert_eq!(selection.lanes[0].kind, "gpt");
        assert!(matches!(selection.switch_backend("gpt", "gpt", &base), MultiLaneSwitchOutcome::Unchanged(_)));

        let mut two = MultiLaneSelection::new(
            vec![MultiLaneChoice::new("claude", None, None), MultiLaneChoice::new("gpt", None, None)],
            None,
        );
        assert_eq!(
            two.switch_backend("claude", "gpt", &base),
            MultiLaneSwitchOutcome::Rejected(vec![MultiLaneIssue::DuplicateKind("gpt".to_string())])
        );
        assert_eq!(
            two.switch_backend("ghost", "gpt", &base),
            MultiLaneSwitchOutcome::Rejected(vec![MultiLaneIssue::UnknownBackend("ghost".to_string())])
        );
        assert_eq!(two.lanes[0].kind, "claude");
    }

    #[test]
    fn resolve_plan_notices_requests_and_summary() {
        let base = catalog();

        let single = MultiLaneSelection::default().resolve(&base, true);
        assert!(single.can_send());
        let plan = single.plan.unwrap();
        assert!(!plan.is_multi);
        assert_eq!(plan.request_count(), 1);
        assert_eq!(plan.materials_notice, None);
        assert_eq!(plan.extra_review_notice, None);
        assert_eq!(plan.summary(), "实际参与者：Claude");

        let multi = MultiLaneSelection::new(
            vec![
                MultiLaneChoice::new("claude", Some("m1"), Some("high")),
                MultiLaneChoice::new("gpt", None, None),
            ],
            None,
        )
        .resolve(&base, true);
        let plan = multi.plan.unwrap();
        assert!(plan.is_multi);
        assert_eq!(plan.request_count(), 2);
        assert_eq!(plan.materials_notice.as_deref(), Some("本轮材料会同时发送给 2 个后端：Claude、GPT。"));
        assert!(plan.extra_review_notice.as_deref().unwrap().contains("多答会增加额外评审开销"));
        assert_eq!(plan.summary(), "实际参与者（2 个）：Claude · m1 · 思考 high、GPT");
        assert_eq!(plan.specs()[0].thinking_level.as_deref(), Some("high"));

        // 无材料时多答也不提示材料外发。
        let no_materials = MultiLaneSelection::new(
            vec![MultiLaneChoice::new("claude", None, None), MultiLaneChoice::new("gpt", None, None)],
            None,
        )
        .resolve(&base, false);
        assert_eq!(no_materials.plan.unwrap().materials_notice, None);
    }

    #[test]
    fn send_specs_blocks_on_issues_and_joins_messages() {
        let base = catalog();
        let blocked = MultiLaneSelection::new(vec![MultiLaneChoice::new("claude", Some("m9"), None)], None);
        assert!(blocked.send_specs(&base).is_none());
        let resolution = blocked.resolve(&base, false);
        assert!(!resolution.can_send());
        assert_eq!(
            resolution.blocking_message().as_deref(),
            Some("claude 不提供模型 m9，请重新选择（不会自动替换）")
        );

        let ok = MultiLaneSelection::new(
            vec![MultiLaneChoice::new("claude", Some("m1"), Some("off")), MultiLaneChoice::new("gpt", Some("x"), None)],
            None,
        );
        let specs = ok.send_specs(&base).unwrap();
        assert_eq!(specs.len(), 2);
        assert_eq!(specs[0].kind, "claude");
        assert_eq!(specs[1].model.as_deref(), Some("x"));
        assert_eq!(ok.resolve(&base, false).blocking_message(), None);
    }

    #[test]
    fn normalized_dedupes_truncates_and_picker_ranges_stay_one_to_three() {
        let messy = MultiLaneSelection::new(
            vec![
                MultiLaneChoice::new("claude", Some("m1"), None),
                MultiLaneChoice::new(" claude ", Some("m2"), None),
                MultiLaneChoice::new("gpt", None, None),
                MultiLaneChoice::new("a", None, None),
                MultiLaneChoice::new("b", None, None),
                MultiLaneChoice::new("c", None, None),
            ],
            None,
        );
        let normalized = messy.normalized();
        assert_eq!(normalized.lanes.len(), MultiLaneSelection::MAX_LANES);
        assert_eq!(normalized.lanes[0].model.as_deref(), Some("m1"));
        assert!(messy.is_multi());
        assert!(!MultiLaneSelection::new(vec![MultiLaneChoice::new("claude", None, None)], None).is_multi());
        assert_eq!(MultiLaneSelection::PICKER_LANE_RANGE, (1, 3));
        assert_eq!(MultiLaneSelection::EXPLICIT_MULTI_RANGE, (2, 3));

        assert_eq!(MultiLaneIssue::DuplicateKind(String::new()).message(), "同一后端只能保留一栏");
        assert_eq!(MultiLaneIssue::TooManyLanes(5).lane_kind(), None);
        assert_eq!(MultiLaneIssue::NoDefaultBackend.message(), "没有可用的默认后端");
        let participant = MultiLaneParticipant::new(
            AgentSpec { kind: "gpt".to_string(), model: Some("x".to_string()), thinking_level: None },
            "GPT",
        );
        assert_eq!(participant.kind(), "gpt");
        assert_eq!(participant.summary(), "GPT · x");
    }
}
