//! 全局命令面板（⌘K Omnibar）纯值模型：6 大分组、拼音排序、命中高亮。
//!
//! 对齐 Apple 两个来源：
//! - `FachuanKit/SessionCommandPaletteModel.swift`：会话命令面板的模型与分组（`SessionCommandGroup`
//!   / `SessionCommandAction` / `SessionCommandItem` / `SessionCommandSection` 与 `commandSections`），
//!   在 Linux 侧已由 [`crate::session_filter`] 实现，这里原样再导出，避免同一概念两套拼写；
//! - `FachuanKitUI/SessionCommandPaletteView+Omnibar.swift`：与 SwiftUI 无关的纯值部分
//!   （`OmnibarGroupKind` / `OmnibarItem` / `OmnibarSection` / `OmnibarSnapshot` / `OmnibarRanker`）。
//!
//! 本文件不依赖任何业务状态仓库：宿主只负责组装快照，并在回调里分派真实动作；
//! 审批 / 删除 / 写回等破坏性动作不在此处执行。

use crate::pinyin::{PinyinMatchCandidate, PinyinMatcher};
use crate::session_find::find_ci;
use std::collections::HashMap;

pub use crate::session_filter::{
    SessionCommandAction, SessionCommandGroup, SessionCommandItem, SessionCommandSection,
    SessionCommandTarget, SessionFilter,
};

// MARK: - 分组与条目（纯值）

/// Omnibar 的 6 大固定分组；[`OmnibarGroupKind::ALL`] 顺序即展示顺序。
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum OmnibarGroupKind {
    QuickActions,
    ScopeSwitch,
    SessionSearch,
    CaseFiles,
    AgentOptions,
    Skills,
}

impl OmnibarGroupKind {
    pub const ALL: [OmnibarGroupKind; 6] = [
        OmnibarGroupKind::QuickActions,
        OmnibarGroupKind::ScopeSwitch,
        OmnibarGroupKind::SessionSearch,
        OmnibarGroupKind::CaseFiles,
        OmnibarGroupKind::AgentOptions,
        OmnibarGroupKind::Skills,
    ];

    pub fn raw_value(&self) -> &'static str {
        match self {
            OmnibarGroupKind::QuickActions => "quickActions",
            OmnibarGroupKind::ScopeSwitch => "scopeSwitch",
            OmnibarGroupKind::SessionSearch => "sessionSearch",
            OmnibarGroupKind::CaseFiles => "caseFiles",
            OmnibarGroupKind::AgentOptions => "agentOptions",
            OmnibarGroupKind::Skills => "skills",
        }
    }

    pub fn title(&self) -> &'static str {
        match self {
            OmnibarGroupKind::QuickActions => "快捷动作与页签跳转",
            OmnibarGroupKind::ScopeSwitch => "活跃案件与合同切换",
            OmnibarGroupKind::SessionSearch => "会话检索",
            OmnibarGroupKind::CaseFiles => "当前案卷文件直开",
            OmnibarGroupKind::AgentOptions => "切换 Agent / 模型 / 思考强度",
            OmnibarGroupKind::Skills => "执行 / 技能",
        }
    }

    pub fn system_image(&self) -> &'static str {
        match self {
            OmnibarGroupKind::QuickActions => "bolt",
            OmnibarGroupKind::ScopeSwitch => "folder",
            OmnibarGroupKind::SessionSearch => "bubble.left.and.bubble.right",
            OmnibarGroupKind::CaseFiles => "doc",
            OmnibarGroupKind::AgentOptions => "cpu",
            OmnibarGroupKind::Skills => "wand.and.stars",
        }
    }

    pub fn sort_order(&self) -> usize {
        Self::ALL.iter().position(|g| g == self).unwrap_or(0)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OmnibarItem {
    pub id: String,
    pub title: String,
    pub subtitle: String,
    pub group: OmnibarGroupKind,
    pub system_image: String,
    pub shortcut_hint: String,
    /// 额外拼音/英文检索词（如 `sms` / `claude`），只参与匹配、不直接展示。
    pub keywords: Vec<String>,
}

impl OmnibarItem {
    pub fn new(id: &str, title: &str, group: OmnibarGroupKind) -> Self {
        Self {
            id: id.to_string(),
            title: title.to_string(),
            subtitle: String::new(),
            group,
            system_image: "circle".to_string(),
            shortcut_hint: String::new(),
            keywords: Vec::new(),
        }
    }

    pub fn with_subtitle(mut self, subtitle: &str) -> Self {
        self.subtitle = subtitle.to_string();
        self
    }

    pub fn with_system_image(mut self, system_image: &str) -> Self {
        self.system_image = system_image.to_string();
        self
    }

    pub fn with_shortcut_hint(mut self, shortcut_hint: &str) -> Self {
        self.shortcut_hint = shortcut_hint.to_string();
        self
    }

    pub fn with_keywords(mut self, keywords: &[&str]) -> Self {
        self.keywords = keywords.iter().map(|k| k.to_string()).collect();
        self
    }

    pub fn pinyin_candidate(&self) -> PinyinMatchCandidate {
        let mut candidate = PinyinMatchCandidate::new(&self.id, &self.title)
            .with_subtitle(&self.subtitle);
        candidate.keywords = self.keywords.clone();
        candidate
    }

    /// 无障碍播报文案：「标题，副标题，分组，快捷键 X」。
    pub fn accessibility_text(&self) -> String {
        let mut parts: Vec<String> = vec![self.title.clone()];
        if !self.subtitle.is_empty() {
            parts.push(self.subtitle.clone());
        }
        parts.push(self.group.title().to_string());
        if !self.shortcut_hint.is_empty() {
            parts.push(format!("快捷键 {}", self.shortcut_hint));
        }
        parts.join("，")
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OmnibarSection {
    pub group: OmnibarGroupKind,
    pub items: Vec<OmnibarItem>,
}

impl OmnibarSection {
    pub fn new(group: OmnibarGroupKind, items: Vec<OmnibarItem>) -> Self {
        Self { group, items }
    }

    pub fn id(&self) -> &'static str {
        self.group.raw_value()
    }
}

/// 一次性聚合的纯值快照：按 [`OmnibarGroupKind::ALL`] 固定顺序分组并剔除空组。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct OmnibarSnapshot {
    sections: Vec<OmnibarSection>,
}

impl OmnibarSnapshot {
    pub fn empty() -> Self {
        Self {
            sections: Vec::new(),
        }
    }

    /// 从已有分组构造：空组剔除、同组条目合并、组序固定。
    pub fn from_sections(sections: Vec<OmnibarSection>) -> Self {
        let mut grouped: HashMap<OmnibarGroupKind, Vec<OmnibarItem>> = HashMap::new();
        for section in sections {
            if section.items.is_empty() {
                continue;
            }
            grouped
                .entry(section.group)
                .or_default()
                .extend(section.items);
        }
        Self::ordered(grouped)
    }

    pub fn from_items(items: Vec<OmnibarItem>) -> Self {
        let mut grouped: HashMap<OmnibarGroupKind, Vec<OmnibarItem>> = HashMap::new();
        for item in items {
            grouped.entry(item.group).or_default().push(item);
        }
        Self::ordered(grouped)
    }

    fn ordered(grouped: HashMap<OmnibarGroupKind, Vec<OmnibarItem>>) -> Self {
        let sections = OmnibarGroupKind::ALL
            .iter()
            .filter_map(|group| {
                let items = grouped.get(group)?;
                if items.is_empty() {
                    return None;
                }
                Some(OmnibarSection::new(*group, items.clone()))
            })
            .collect();
        Self { sections }
    }

    pub fn sections(&self) -> &[OmnibarSection] {
        &self.sections
    }

    pub fn items(&self) -> Vec<OmnibarItem> {
        self.sections
            .iter()
            .flat_map(|section| section.items.iter().cloned())
            .collect()
    }

    pub fn is_empty(&self) -> bool {
        self.sections.is_empty()
    }

    pub fn total_count(&self) -> usize {
        self.sections.iter().map(|section| section.items.len()).sum()
    }

    pub fn items_in(&self, group: OmnibarGroupKind) -> Vec<OmnibarItem> {
        self.sections
            .iter()
            .find(|section| section.group == group)
            .map(|section| section.items.clone())
            .unwrap_or_default()
    }
}

// MARK: - 排序与高亮（纯值）

pub struct OmnibarRanker;

impl OmnibarRanker {
    pub const DEFAULT_LIMIT_PER_GROUP: usize = 8;

    /// 空 query：按固定 6 组顺序返回全部条目（每组截断到 `limit_per_group`）。
    /// 非空 query：用 [`PinyinMatcher`]（全拼 / 首字母 / 子序列 / 关键词）全局打分，
    /// 组内按得分降序、组间保持固定顺序；只返回有命中的分组。
    pub fn rank_items(
        items: Vec<OmnibarItem>,
        query: &str,
        limit_per_group: usize,
    ) -> Vec<OmnibarSection> {
        Self::rank_snapshot(
            &OmnibarSnapshot::from_items(items),
            query,
            limit_per_group,
        )
    }

    pub fn rank_snapshot(
        snapshot: &OmnibarSnapshot,
        query: &str,
        limit_per_group: usize,
    ) -> Vec<OmnibarSection> {
        if limit_per_group == 0 {
            return Vec::new();
        }
        let trimmed = query.trim();
        if trimmed.is_empty() {
            return snapshot
                .sections()
                .iter()
                .filter_map(|section| {
                    let items: Vec<OmnibarItem> = section
                        .items
                        .iter()
                        .take(limit_per_group)
                        .cloned()
                        .collect();
                    if items.is_empty() {
                        None
                    } else {
                        Some(OmnibarSection::new(section.group, items))
                    }
                })
                .collect();
        }

        // 同 id 只保留首次出现（避免同一动作在多组重复占位）。
        let mut seen: Vec<String> = Vec::new();
        let mut ordered: Vec<OmnibarItem> = Vec::new();
        let mut by_id: HashMap<String, OmnibarItem> = HashMap::new();
        for item in snapshot.items() {
            if seen.contains(&item.id) {
                continue;
            }
            seen.push(item.id.clone());
            by_id.insert(item.id.clone(), item.clone());
            ordered.push(item);
        }
        if ordered.is_empty() {
            return Vec::new();
        }

        let candidates: Vec<PinyinMatchCandidate> =
            ordered.iter().map(OmnibarItem::pinyin_candidate).collect();
        let matcher = PinyinMatcher::new(&candidates);
        let results = matcher.search(trimmed, ordered.len());

        let mut grouped: HashMap<OmnibarGroupKind, Vec<OmnibarItem>> = HashMap::new();
        for result in results {
            let Some(item) = by_id.get(result.id()) else {
                continue;
            };
            let bucket = grouped.entry(item.group).or_default();
            if bucket.len() >= limit_per_group {
                continue;
            }
            bucket.push(item.clone());
        }
        OmnibarGroupKind::ALL
            .iter()
            .filter_map(|group| {
                let items = grouped.get(group)?;
                if items.is_empty() {
                    None
                } else {
                    Some(OmnibarSection::new(*group, items.clone()))
                }
            })
            .collect()
    }

    /// 直接文本子串高亮（中文 / 英文）；拼音首字母命中不做字符级高亮。
    /// 返回按字符下标、有序且不重叠（严格重叠会合并）的区间 `[start, end)`。
    pub fn highlight_ranges(title: &str, query: &str) -> Vec<(usize, usize)> {
        let tokens: Vec<&str> = query
            .split_whitespace()
            .filter(|token| !token.is_empty())
            .collect();
        if tokens.is_empty() || title.is_empty() {
            return Vec::new();
        }
        let characters: Vec<char> = title.chars().collect();
        let mut ranges: Vec<(usize, usize)> = Vec::new();
        for token in tokens {
            let needle: Vec<char> = token.chars().collect();
            let mut cursor = 0usize;
            while let Some((start, end)) = find_ci(&characters, &needle, cursor) {
                ranges.push((start, end));
                cursor = end;
            }
        }
        if ranges.is_empty() {
            return Vec::new();
        }
        ranges.sort_by_key(|range| range.0);
        let mut merged: Vec<(usize, usize)> = Vec::new();
        for range in ranges {
            match merged.last().copied() {
                Some(last) if range.0 < last.1 => {
                    if range.1 > last.1 {
                        let last_index = merged.len() - 1;
                        merged[last_index] = (last.0, range.1);
                    }
                }
                _ => merged.push(range),
            }
        }
        merged
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_items() -> Vec<OmnibarItem> {
        vec![
            OmnibarItem::new("action:new-session", "新建本案会话", OmnibarGroupKind::QuickActions)
                .with_shortcut_hint("⌘N"),
            OmnibarItem::new("scope:case", "采购合同纠纷", OmnibarGroupKind::ScopeSwitch)
                .with_subtitle("案件"),
            OmnibarItem::new("session:1", "合同审查会话", OmnibarGroupKind::SessionSearch),
            OmnibarItem::new("file:1", "采购合同.pdf", OmnibarGroupKind::CaseFiles),
            OmnibarItem::new("agent:claude", "Claude", OmnibarGroupKind::AgentOptions)
                .with_keywords(&["claude"]),
            OmnibarItem::new("skill:sms", "法院短信工作台", OmnibarGroupKind::Skills)
                .with_keywords(&["sms", "fydx"]),
        ]
    }

    #[test]
    fn snapshot_groups_in_fixed_order_and_drops_empty_groups() {
        let snapshot = OmnibarSnapshot::from_items(sample_items());
        let groups: Vec<OmnibarGroupKind> =
            snapshot.sections().iter().map(|s| s.group).collect();
        assert_eq!(groups, OmnibarGroupKind::ALL.to_vec());
        assert_eq!(snapshot.total_count(), 6);
        assert!(!snapshot.is_empty());
        assert_eq!(snapshot.items_in(OmnibarGroupKind::CaseFiles).len(), 1);

        // from_sections：空组被剔除，同组条目合并。
        let merged = OmnibarSnapshot::from_sections(vec![
            OmnibarSection::new(OmnibarGroupKind::Skills, vec![]),
            OmnibarSection::new(
                OmnibarGroupKind::Skills,
                vec![OmnibarItem::new("skill:a", "技能甲", OmnibarGroupKind::Skills)],
            ),
            OmnibarSection::new(
                OmnibarGroupKind::Skills,
                vec![OmnibarItem::new("skill:b", "技能乙", OmnibarGroupKind::Skills)],
            ),
        ]);
        assert_eq!(merged.sections().len(), 1);
        assert_eq!(merged.items_in(OmnibarGroupKind::Skills).len(), 2);
        assert!(OmnibarSnapshot::empty().is_empty());
    }

    #[test]
    fn empty_query_returns_all_groups_truncated_per_group() {
        let mut items = sample_items();
        for index in 0..10 {
            items.push(OmnibarItem::new(
                &format!("skill:extra-{}", index),
                &format!("附加技能 {}", index),
                OmnibarGroupKind::Skills,
            ));
        }
        let ranked = OmnibarRanker::rank_items(items, "   ", OmnibarRanker::DEFAULT_LIMIT_PER_GROUP);
        assert_eq!(ranked.len(), 6);
        let skills = ranked
            .iter()
            .find(|s| s.group == OmnibarGroupKind::Skills)
            .unwrap();
        assert_eq!(skills.items.len(), OmnibarRanker::DEFAULT_LIMIT_PER_GROUP);

        // limit_per_group == 0 → 空结果。
        assert!(OmnibarRanker::rank_items(sample_items(), "", 0).is_empty());
    }

    #[test]
    fn pinyin_query_filters_and_keeps_group_order() {
        // "cght" 首字母命中「采购合同纠纷」（案件切换组）与「采购合同.pdf」（案卷文件组）。
        let ranked = OmnibarRanker::rank_items(sample_items(), "cght", 8);
        let groups: Vec<OmnibarGroupKind> = ranked.iter().map(|s| s.group).collect();
        assert_eq!(
            groups,
            vec![OmnibarGroupKind::ScopeSwitch, OmnibarGroupKind::CaseFiles]
        );
        assert_eq!(ranked[0].items[0].id, "scope:case");
        assert_eq!(ranked[1].items[0].id, "file:1");
    }

    #[test]
    fn keyword_query_matches_hidden_terms() {
        let ranked = OmnibarRanker::rank_items(sample_items(), "fydx", 8);
        assert_eq!(ranked.len(), 1);
        assert_eq!(ranked[0].group, OmnibarGroupKind::Skills);
        assert_eq!(ranked[0].items[0].id, "skill:sms");
    }

    #[test]
    fn duplicate_ids_across_groups_only_keep_the_first() {
        // 快照先按固定组序聚合，因此「首次出现」= 组序更靠前的那个分组（CaseFiles 先于 Skills）。
        let items = vec![
            OmnibarItem::new("dup", "采购合同", OmnibarGroupKind::Skills),
            OmnibarItem::new("dup", "采购合同", OmnibarGroupKind::CaseFiles),
        ];
        let ranked = OmnibarRanker::rank_items(items, "采购合同", 8);
        assert_eq!(ranked.len(), 1);
        assert_eq!(ranked[0].group, OmnibarGroupKind::CaseFiles);
    }

    #[test]
    fn group_bucket_caps_hits_per_group() {
        let mut items = Vec::new();
        for index in 0..5 {
            items.push(OmnibarItem::new(
                &format!("session:{}", index),
                &format!("合同会话 {}", index),
                OmnibarGroupKind::SessionSearch,
            ));
        }
        let ranked = OmnibarRanker::rank_items(items, "合同", 2);
        assert_eq!(ranked.len(), 1);
        assert_eq!(ranked[0].items.len(), 2);
    }

    #[test]
    fn highlight_ranges_merge_strict_overlaps_and_ignore_misses() {
        assert_eq!(
            OmnibarRanker::highlight_ranges("采购合同.pdf", "合同"),
            vec![(2, 4)]
        );
        assert_eq!(
            OmnibarRanker::highlight_ranges("Claude Agent", "clau"),
            vec![(0, 4)]
        );
        // 多词：两段都高亮。
        assert_eq!(
            OmnibarRanker::highlight_ranges("采购合同.pdf", "采购 pdf"),
            vec![(0, 2), (5, 8)]
        );
        // 严格重叠合并成一段（"合同审查合同" 里 "合同审" 与 "审查合" 重叠）。
        let merged = OmnibarRanker::highlight_ranges("合同审查合同", "合同审 审查合");
        assert_eq!(merged, vec![(0, 5)]);
        // 未命中 / 空 query / 空标题。
        assert!(OmnibarRanker::highlight_ranges("合同", "zzzz").is_empty());
        assert!(OmnibarRanker::highlight_ranges("合同", "  ").is_empty());
        assert!(OmnibarRanker::highlight_ranges("", "合同").is_empty());
    }

    #[test]
    fn item_accessibility_text_and_pinyin_candidate_shape() {
        let item = OmnibarItem::new("skill:sms", "法院短信工作台", OmnibarGroupKind::Skills)
            .with_subtitle("执行")
            .with_shortcut_hint("⌘K")
            .with_keywords(&["sms"]);
        assert_eq!(
            item.accessibility_text(),
            "法院短信工作台，执行，执行 / 技能，快捷键 ⌘K"
        );
        let candidate = item.pinyin_candidate();
        assert_eq!(candidate.id, "skill:sms");
        assert_eq!(candidate.subtitle, "执行");
        assert_eq!(candidate.keywords, vec!["sms".to_string()]);
        assert_eq!(OmnibarGroupKind::Skills.sort_order(), 5);
        assert_eq!(OmnibarGroupKind::QuickActions.title(), "快捷动作与页签跳转");
    }

    #[test]
    fn session_palette_model_is_reexported_from_session_filter() {
        // 命令面板模型（SessionCommandPaletteModel.swift）在 session_filter 中实现，
        // 这里只验证再导出可用、分组与动作文案一致。
        assert_eq!(SessionCommandGroup::RecentSessions.title(), "最近会话");
        assert_eq!(SessionCommandGroup::Pending.raw_value(), "pending");
        assert_eq!(SessionCommandAction::NewSessionInScope.title(), "新建本案会话");
        assert_eq!(
            SessionCommandAction::OpenMaterials.subtitle(),
            "浏览当前案件 / 合同绑定文件夹"
        );
        let sections = SessionFilter::command_sections(
            &[],
            &[],
            &crate::models::SessionScope::chat(),
            &Default::default(),
            &Default::default(),
            &Default::default(),
            "任务中心",
            8,
            12,
            false,
        );
        assert_eq!(sections.len(), 1);
        assert_eq!(sections[0].group, SessionCommandGroup::Actions);
        assert_eq!(sections[0].items[0].id, "action:openTaskCenter");
    }
}
