//! 会话内查找（⌘F）的纯值逻辑：只查当前已加载消息并明确标注范围，不冒充服务端全文搜索。
//!
//! 对齐 Apple `FachuanKitUI/SessionFindSheet.swift` 里与 SwiftUI 无关的部分
//! （`SessionFindNavigation` / `SessionFindHighlightSegment` / `SessionFindLayout` 与命中收集）。
//! 视图层由 Linux 壳层自行实现；本文件不改动消息列表，只做纯值计算。

use crate::models::{CopilotMessage, MessageRole};

// MARK: - 命中与步进

/// 单条查找命中（消息 id + 上下文 snippet + 是否用户消息）。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SessionFindHit {
    pub id: String,
    pub snippet: String,
    pub is_user: bool,
}

/// 查找命中的高亮分段（保留原文大小写）。
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct SessionFindHighlightSegment {
    pub text: String,
    pub is_match: bool,
}

impl SessionFindHighlightSegment {
    pub fn new(text: &str, is_match: bool) -> Self {
        Self {
            text: text.to_string(),
            is_match,
        }
    }
}

/// 查找命中索引的纯步进逻辑：边界钳制，空列表恒为 0（按钮、↑↓ 与 ⌘G / ⇧⌘G 共用）。
pub struct SessionFindNavigation;

impl SessionFindNavigation {
    pub fn stepped(index: i32, delta: i32, count: usize) -> usize {
        if count == 0 {
            return 0;
        }
        let raw = index + delta;
        if raw < 0 {
            0
        } else {
            (raw as usize).min(count - 1)
        }
    }
}

// MARK: - 版式策略（纯值）

/// 查找浮层的版式策略（纯值，单测直接钉住几何与文案）。
/// 宽度/高度都是裸 `f64`（逻辑点），壳层按自己的 DPI 换算。
pub struct SessionFindLayout;

impl SessionFindLayout {
    /// macOS 浮层固定宽度区间：与命令面板同规格的紧凑搜索卡片。
    pub const MAC_WIDTH: f64 = 540.0;
    pub const MAC_MIN_WIDTH: f64 = 480.0;
    pub const MAC_MAX_WIDTH: f64 = 560.0;
    /// 顶部无框通栏搜索区高度。
    pub const SEARCH_BAR_HEIGHT: f64 = 44.0;
    /// 信息条行高（范围 + 命中序号 + 上下导航圆钮，上下各留 3pt 呼吸）。
    pub const INFO_ROW_HEIGHT: f64 = 32.0;
    /// 结果区单行高度（单行精准垂直居中，两行自然贴合）。
    pub const ROW_HEIGHT: f64 = 42.0;
    /// 结果行间距。
    pub const ROW_SPACING: f64 = 3.0;
    /// 紧凑空态高度：避免大块空白壳。
    pub const EMPTY_STATE_HEIGHT: f64 = 64.0;
    /// 结果列表最高高度，超过后内部滚动。
    pub const RESULTS_MAX_HEIGHT: f64 = 340.0;
    /// 底部快捷键提示 + 关闭按钮行高。
    pub const FOOTER_HEIGHT: f64 = 32.0;
    /// 内容区上下呼吸留白（乘 2 计入总高）。
    pub const PANEL_PADDING: f64 = 4.0;
    /// 分区发丝分隔线高度（3 道分隔线计入总高）。
    pub const SECTION_SPACING: f64 = 1.0;
    /// 上/下一个圆形图标按钮直径。
    pub const NAV_BUTTON_SIZE: f64 = 26.0;
    /// 命中高亮的上下文窗口（命中词前后字符数）。
    pub const CONTEXT_LEADING: usize = 24;
    pub const CONTEXT_TRAILING: usize = 36;
    /// 未输入时的常用检索词建议（仅作为输入快捷填词，不伪造业务数据）。
    pub const SUGGESTED_KEYWORDS: [&'static str; 3] = ["合同", "证据", "期限"];

    /// 用户可调字号区间的防御性钳制（对齐 Apple `FachuanTextScale.clampRange`）。
    pub const TEXT_SCALE_LOWER: f64 = 0.85;
    pub const TEXT_SCALE_UPPER: f64 = 1.65;
    /// 版式随字号放大的阻尼与上限（对齐 Apple `FachuanGeometryScale`）。
    pub const GEOMETRY_SCALE_DAMPING: f64 = 0.45;
    pub const GEOMETRY_SCALE_MAXIMUM: f64 = 1.25;

    /// 版式缩放系数：字号 ≤ 1 时不放大，> 1 时按阻尼线性放宽并夹到 1.25。
    pub fn geometry_scale(text_scale: f64) -> f64 {
        let applied = if text_scale.is_finite() {
            text_scale.clamp(Self::TEXT_SCALE_LOWER, Self::TEXT_SCALE_UPPER)
        } else {
            1.0
        };
        if applied <= 1.0 {
            return 1.0;
        }
        (1.0 + (applied - 1.0) * Self::GEOMETRY_SCALE_DAMPING).min(Self::GEOMETRY_SCALE_MAXIMUM)
    }

    /// 结果列表视口高度：随结果行数增长（含行距），最多夹到 `RESULTS_MAX_HEIGHT`。
    pub fn results_height(hit_count: usize) -> f64 {
        if hit_count == 0 {
            return 0.0;
        }
        let raw = hit_count as f64 * Self::ROW_HEIGHT
            + (hit_count - 1) as f64 * Self::ROW_SPACING;
        raw.min(Self::RESULTS_MAX_HEIGHT)
    }

    /// 整张浮层的精确高度：搜索头 + 信息条 + 内容（含上下呼吸）+ 底栏 + 3 道分隔线。
    pub fn sheet_height(hit_count: usize, text_scale: f64) -> f64 {
        let pad = Self::PANEL_PADDING * Self::geometry_scale(text_scale);
        let search = Self::SEARCH_BAR_HEIGHT * Self::geometry_scale(text_scale);
        let info = Self::INFO_ROW_HEIGHT * Self::geometry_scale(text_scale);
        let footer = Self::FOOTER_HEIGHT * Self::geometry_scale(text_scale);
        let spacing = Self::SECTION_SPACING * Self::geometry_scale(text_scale);
        let body_height = if hit_count > 0 {
            Self::results_height(hit_count)
        } else {
            Self::EMPTY_STATE_HEIGHT * Self::geometry_scale(text_scale)
        };
        pad * 2.0 + search + spacing + info + spacing + body_height + spacing + footer
    }

    /// 搜索范围说明文案（信息条左侧）。
    pub fn scope_text(loaded_count: usize) -> String {
        format!("已加载 {} 条 · 仅当前会话", loaded_count)
    }

    /// 命中数文案。
    pub fn hit_count_text(count: usize) -> String {
        format!("找到 {} 处", count)
    }

    /// 空态提示：未输入关键词 / 输入了但无匹配。
    pub fn empty_hint(has_keyword: bool) -> &'static str {
        if has_keyword {
            "当前已加载内容中没有找到匹配"
        } else {
            "输入关键词开始查找"
        }
    }

    /// 未输入时的副提示（说明搜索范围）。
    pub fn empty_hint_detail(loaded_count: usize) -> String {
        format!("在当前已加载的 {} 条消息中查找", loaded_count)
    }

    /// 命中序号文案（1 起）：「3 / 8」；无结果时 None。
    pub fn index_badge_text(index: i32, count: usize) -> Option<String> {
        if count == 0 {
            return None;
        }
        let clamped = if index < 0 {
            0
        } else {
            (index as usize).min(count - 1)
        };
        Some(format!("{} / {}", clamped + 1, count))
    }

    /// 无匹配时的信息条右侧文案。
    pub fn no_match_text() -> &'static str {
        "无匹配"
    }

    /// 在整段正文中截取命中词前后上下文（保留原文大小写，换行折成空格）。
    pub fn snippet(body: &str, keyword: &str) -> Option<String> {
        Self::snippet_window(body, keyword, Self::CONTEXT_LEADING, Self::CONTEXT_TRAILING)
    }

    /// `snippet` 的可调窗口版本（前后保留字符数可注入，便于单测钉住边界）。
    pub fn snippet_window(
        body: &str,
        keyword: &str,
        leading: usize,
        trailing: usize,
    ) -> Option<String> {
        let trimmed = keyword.trim();
        if trimmed.is_empty() {
            return None;
        }
        let characters: Vec<char> = body.chars().collect();
        let (start, end) = find_ci(&characters, &trimmed.chars().collect::<Vec<char>>(), 0)?;
        let from = start.saturating_sub(leading);
        let to = (end + trailing).min(characters.len());
        let window: String = characters[from..to].iter().collect();
        Some(window.replace('\n', " "))
    }

    /// 把 snippet 拆成普通/命中交替的高亮分段（大小写不敏感匹配，保留原文大小写）。
    pub fn highlighted_segments(snippet: &str, keyword: &str) -> Vec<SessionFindHighlightSegment> {
        let trimmed = keyword.trim();
        if snippet.is_empty() {
            return Vec::new();
        }
        let needle: Vec<char> = trimmed.chars().collect();
        if needle.is_empty() {
            return vec![SessionFindHighlightSegment::new(snippet, false)];
        }
        let characters: Vec<char> = snippet.chars().collect();
        let mut segments: Vec<SessionFindHighlightSegment> = Vec::new();
        let mut cursor = 0usize;
        while cursor < characters.len() {
            let Some((start, end)) = find_ci(&characters, &needle, cursor) else {
                break;
            };
            if cursor < start {
                let plain: String = characters[cursor..start].iter().collect();
                segments.push(SessionFindHighlightSegment::new(&plain, false));
            }
            let matched: String = characters[start..end].iter().collect();
            segments.push(SessionFindHighlightSegment::new(&matched, true));
            cursor = end;
        }
        if cursor < characters.len() {
            let tail: String = characters[cursor..].iter().collect();
            segments.push(SessionFindHighlightSegment::new(&tail, false));
        }
        segments
    }
}

// MARK: - 命中收集（只读已加载消息）

/// 在已加载消息里收集命中：每条消息最多命中一次（对齐 Swift `SessionFindSheet.hits`）。
pub fn hits(messages: &[CopilotMessage], query: &str) -> Vec<SessionFindHit> {
    let keyword = query.trim();
    if keyword.is_empty() {
        return Vec::new();
    }
    let mut out: Vec<SessionFindHit> = Vec::new();
    for message in messages {
        let Some(snippet) = SessionFindLayout::snippet(&message.content, keyword) else {
            continue;
        };
        out.push(SessionFindHit {
            id: message.id.clone(),
            snippet,
            is_user: message.role == MessageRole::User,
        });
    }
    out
}

/// 大小写不敏感的连续匹配：返回命中的字符区间（`[start, end)`），从 `from` 起找。
///
/// 只比较「按字符小写化后的窗口」，不做 locale 折叠；中文与 ASCII 的大小写语义与
/// Swift 的 `.caseInsensitive` 一致（例如 `İ` 一类会改变字符数的折叠在此不参与比较）。
/// `pub(crate)`：命令面板的命中高亮（`command_palette::OmnibarRanker::highlight_ranges`）共用同一套匹配。
pub(crate) fn find_ci(characters: &[char], needle: &[char], from: usize) -> Option<(usize, usize)> {
    let needle_len = needle.len();
    if needle_len == 0 || needle_len > characters.len() || from > characters.len() {
        return None;
    }
    let needle_lower: Vec<char> = needle
        .iter()
        .flat_map(|c| c.to_lowercase())
        .collect::<Vec<char>>();
    let last_start = characters.len() - needle_len;
    let mut start = from;
    while start <= last_start {
        let window_lower: Vec<char> = characters[start..start + needle_len]
            .iter()
            .flat_map(|c| c.to_lowercase())
            .collect::<Vec<char>>();
        if window_lower == needle_lower {
            return Some((start, start + needle_len));
        }
        start += 1;
    }
    None
}

#[cfg(test)]
mod tests {
    use super::*;

    fn message(id: &str, role: MessageRole, content: &str) -> CopilotMessage {
        CopilotMessage {
            id: id.to_string(),
            role,
            content: content.to_string(),
            ..Default::default()
        }
    }

    #[test]
    fn navigation_clamps_at_both_ends_and_on_empty_list() {
        assert_eq!(SessionFindNavigation::stepped(0, 1, 3), 1);
        assert_eq!(SessionFindNavigation::stepped(2, 1, 3), 2);
        assert_eq!(SessionFindNavigation::stepped(0, -1, 3), 0);
        assert_eq!(SessionFindNavigation::stepped(5, 0, 3), 2);
        assert_eq!(SessionFindNavigation::stepped(-4, 0, 3), 0);
        assert_eq!(SessionFindNavigation::stepped(7, 1, 0), 0);
    }

    #[test]
    fn snippet_trims_context_window_and_folds_newlines() {
        let body = format!("{}合同条款{}", "甲".repeat(30), "乙".repeat(40));
        let snippet = SessionFindLayout::snippet(&body, "合同").unwrap();
        assert_eq!(snippet.chars().count(), 24 + 2 + 36);
        assert!(snippet.contains("合同"));

        let multiline = "第一行\n第二行 违约责任 第三行\n第四行";
        let folded = SessionFindLayout::snippet(multiline, "违约责任").unwrap();
        assert!(!folded.contains('\n'));
        assert!(folded.contains("违约责任"));

        // 空白关键词与无命中都返回 None。
        assert_eq!(SessionFindLayout::snippet(multiline, "   "), None);
        assert_eq!(SessionFindLayout::snippet(multiline, "不存在的词"), None);
    }

    #[test]
    fn snippet_matches_case_insensitively_and_keeps_original_case() {
        let body = "Sample CONTRACT clause and contract terms";
        let snippet = SessionFindLayout::snippet(body, "Contract").unwrap();
        assert!(snippet.contains("CONTRACT") || snippet.contains("contract"));
        let narrow = SessionFindLayout::snippet_window(body, "CONTRACT", 3, 3).unwrap();
        assert_eq!(narrow, "le CONTRACT cl");
    }

    #[test]
    fn highlighted_segments_alternate_plain_and_match() {
        let segments = SessionFindLayout::highlighted_segments("合同纠纷与合同解除", "合同");
        assert_eq!(segments.len(), 4);
        assert_eq!(segments[0], SessionFindHighlightSegment::new("合同", true));
        assert_eq!(segments[1], SessionFindHighlightSegment::new("纠纷与", false));
        assert_eq!(segments[2], SessionFindHighlightSegment::new("合同", true));
        assert_eq!(segments[3], SessionFindHighlightSegment::new("解除", false));

        let all = SessionFindLayout::highlighted_segments("abc ABC", "abc");
        assert_eq!(all.len(), 3);
        assert_eq!(all[0], SessionFindHighlightSegment::new("abc", true));
        assert_eq!(all[1], SessionFindHighlightSegment::new(" ", false));
        assert_eq!(all[2], SessionFindHighlightSegment::new("ABC", true));

        // 空关键词整段为普通分段；空 snippet 无分段。
        assert_eq!(
            SessionFindLayout::highlighted_segments("正文", "  "),
            vec![SessionFindHighlightSegment::new("正文", false)]
        );
        assert!(SessionFindLayout::highlighted_segments("", "合同").is_empty());
    }

    #[test]
    fn copy_texts_for_scope_count_and_badge() {
        assert_eq!(
            SessionFindLayout::scope_text(12),
            "已加载 12 条 · 仅当前会话"
        );
        assert_eq!(SessionFindLayout::hit_count_text(3), "找到 3 处");
        assert_eq!(SessionFindLayout::empty_hint(true), "当前已加载内容中没有找到匹配");
        assert_eq!(SessionFindLayout::empty_hint(false), "输入关键词开始查找");
        assert_eq!(
            SessionFindLayout::empty_hint_detail(5),
            "在当前已加载的 5 条消息中查找"
        );
        assert_eq!(SessionFindLayout::no_match_text(), "无匹配");
        assert_eq!(
            SessionFindLayout::index_badge_text(2, 8),
            Some("3 / 8".to_string())
        );
        assert_eq!(
            SessionFindLayout::index_badge_text(-1, 8),
            Some("1 / 8".to_string())
        );
        assert_eq!(
            SessionFindLayout::index_badge_text(99, 8),
            Some("8 / 8".to_string())
        );
        assert_eq!(SessionFindLayout::index_badge_text(0, 0), None);
        assert_eq!(SessionFindLayout::SUGGESTED_KEYWORDS, ["合同", "证据", "期限"]);
    }

    #[test]
    fn results_and_sheet_height_grow_then_clamp() {
        assert_eq!(SessionFindLayout::results_height(0), 0.0);
        assert_eq!(SessionFindLayout::results_height(1), 42.0);
        assert_eq!(SessionFindLayout::results_height(2), 87.0);
        assert_eq!(SessionFindLayout::results_height(20), 340.0);

        // 无命中：8 + 44 + 1 + 32 + 1 + 64 + 1 + 32 = 183
        assert_eq!(SessionFindLayout::sheet_height(0, 1.0), 183.0);
        // 1 条命中：8 + 44 + 1 + 32 + 1 + 42 + 1 + 32 = 161
        assert_eq!(SessionFindLayout::sheet_height(1, 1.0), 161.0);
        assert!(SessionFindLayout::sheet_height(3, 1.0) > SessionFindLayout::sheet_height(1, 1.0));
    }

    #[test]
    fn geometry_scale_is_damped_and_ignores_sub_unit_and_non_finite_input() {
        assert_eq!(SessionFindLayout::geometry_scale(0.9), 1.0);
        assert_eq!(SessionFindLayout::geometry_scale(1.0), 1.0);
        assert_eq!(SessionFindLayout::geometry_scale(f64::NAN), 1.0);
        // 1.6 → 1 + 0.6 * 0.45 = 1.27 → 夹到 1.25
        assert_eq!(SessionFindLayout::geometry_scale(1.6), 1.25);
        // 1.2 → 1 + 0.2 * 0.45 = 1.09
        assert!((SessionFindLayout::geometry_scale(1.2) - 1.09).abs() < 1e-9);
        // 放大字号后整张浮层更高。
        assert!(SessionFindLayout::sheet_height(2, 1.2) > SessionFindLayout::sheet_height(2, 1.0));
    }

    #[test]
    fn hits_only_cover_loaded_messages_and_mark_user_role() {
        let messages = vec![
            message("m1", MessageRole::User, "请帮我审这份采购合同"),
            message("m2", MessageRole::Assistant, "好的，先看合同的付款条款"),
            message("m3", MessageRole::Tool, "无关内容"),
        ];
        let found = hits(&messages, " 合同 ");
        assert_eq!(found.len(), 2);
        assert_eq!(found[0].id, "m1");
        assert!(found[0].is_user);
        assert!(found[0].snippet.contains("合同"));
        assert_eq!(found[1].id, "m2");
        assert!(!found[1].is_user);

        assert!(hits(&messages, "").is_empty());
        assert!(hits(&messages, "无此关键词").is_empty());
    }
}
