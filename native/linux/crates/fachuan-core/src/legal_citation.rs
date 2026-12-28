//! Parity module `legal_citation` (ported from native/apple FachuanKit).
//!
//! 标准中国法律文书引注与摘录格式器（对齐 Apple `LegalCitationFormatter.swift`）：
//! 供 `[Kn]` 引用胶囊、PDF 选区右键与来源弹层共用，只做纯字符串格式化。
//!
//! 引注口径：`见证据3《购销合同》第4页第12.2条`
//! - 页锚（[`CitationPageAnchor`]，1 基且 > 0）优先于引用自身页码；
//! - 无页锚时：条款优先；仅 `statute` / `judgment` 的引用页码是打印页（第 N 页），
//!   其余 kind 的页码是解析分段（第 N 段）；
//! - 无任何可信定位时降级为只列证据编号与名称，不伪造页码。

use crate::models::Citation;

/// 摘录正文最大长度（超出以省略号截断）。
pub const MAX_EXCERPT_LENGTH: usize = 120;
/// 引用名称最大长度（超出以省略号截断）。
pub const MAX_NAME_LENGTH: usize = 80;
/// 引注里条款文本最大长度（超出以省略号截断）。
pub const MAX_CLAUSE_LENGTH: usize = 24;

/// 引用在原件里的物理页锚（1 基）。对齐 Swift `EvidencePageAnchor.physicalPage`：
/// 只有 `statute` / `judgment` 且引用版本与已核验版本页映射一致时才成立；`None` 表示无页锚。
pub type CitationPageAnchor = i32;

pub struct LegalCitationFormatter;

impl LegalCitationFormatter {
    /// 引用 → 标准引注（无冲突标记）。
    pub fn format_citation(citation: &Citation, page_anchor: Option<CitationPageAnchor>) -> String {
        Self::format(
            citation.cite_no,
            &citation.kind,
            &citation.name,
            citation.page,
            citation.clause.as_deref(),
            page_anchor,
            false,
        )
    }

    /// 证据条目 → 标准引注；`conflict == true` 时只报冲突，不伪造名称与定位。
    pub fn format_evidence(
        citation: &Citation,
        conflict: bool,
        page_anchor: Option<CitationPageAnchor>,
    ) -> String {
        Self::format(
            citation.cite_no,
            &citation.kind,
            &citation.name,
            citation.page,
            citation.clause.as_deref(),
            page_anchor,
            conflict,
        )
    }

    /// PDF 选区「复制标准法律摘录（含文件名与第 N 页）」；空选区返回 `None`，负页/零页按无页码降级。
    pub fn format_pdf_selection(
        text: &str,
        file_name: Option<&str>,
        page_number: Option<i32>,
    ) -> Option<String> {
        let excerpt = Self::sanitized_inline(text, MAX_EXCERPT_LENGTH)?;
        let clean_name = file_name.and_then(|name| Self::sanitized_inline(name, MAX_NAME_LENGTH));
        let clean_page = positive(page_number);
        let mut parts: Vec<String> = Vec::new();
        if let Some(name) = clean_name {
            parts.push(format!("《{name}》"));
        }
        if let Some(page) = clean_page {
            parts.push(format!("第{page}页"));
        }
        if parts.is_empty() {
            return Some(excerpt);
        }
        Some(format!("{}：{excerpt}", parts.concat()))
    }

    /// 单行化清洗 + 控制字符过滤 + 超长截断（含省略号，总长不超过 `max_length` 个 code point）。
    pub fn sanitized_inline(raw: &str, max_length: usize) -> Option<String> {
        let collapsed = raw.split_whitespace().collect::<Vec<_>>().join(" ");
        let cleaned: String = collapsed.chars().filter(|ch| !ch.is_control()).collect();
        if cleaned.is_empty() {
            return None;
        }
        let limit = max_length.max(1);
        if cleaned.chars().count() <= limit {
            return Some(cleaned);
        }
        if limit == 1 {
            return Some("…".to_string());
        }
        let head: String = cleaned.chars().take(limit - 1).collect();
        Some(format!("{head}…"))
    }

    fn format(
        cite_no: i32,
        kind: &str,
        name: &str,
        page: Option<i32>,
        clause: Option<&str>,
        page_anchor: Option<CitationPageAnchor>,
        conflict: bool,
    ) -> String {
        let number = cite_no.max(0);
        if conflict {
            return if number > 0 {
                format!("证据{number}（来源编号冲突）")
            } else {
                "证据（来源编号冲突）".to_string()
            };
        }
        let prefix = if number > 0 {
            format!("见证据{number}")
        } else {
            "见证据".to_string()
        };
        let titled = match Self::sanitized_inline(name, MAX_NAME_LENGTH) {
            Some(clean) => format!("《{clean}》"),
            None => String::new(),
        };
        let location = Self::location_text(kind, page, clause, page_anchor);
        format!("{prefix}{titled}{location}")
    }

    fn location_text(
        kind: &str,
        page: Option<i32>,
        clause: Option<&str>,
        page_anchor: Option<CitationPageAnchor>,
    ) -> String {
        let anchor_page = positive(page_anchor);
        let citation_page = positive(page);
        let clause_part = clause
            .and_then(|raw| Self::sanitized_inline(raw, MAX_CLAUSE_LENGTH))
            .map(|cleaned| clause_text(&cleaned));
        if let Some(page) = anchor_page {
            return format!("第{page}页{}", clause_part.unwrap_or_default());
        }
        if let Some(clause) = clause_part {
            return clause;
        }
        match citation_page {
            Some(page) if is_printed_page_kind(kind) => format!("第{page}页"),
            Some(page) => format!("第{page}段"),
            None => String::new(),
        }
    }
}

/// 非正页码等于没有页码。
fn positive(value: Option<i32>) -> Option<i32> {
    value.filter(|page| *page > 0)
}

/// 只有 `statute` / `judgment` 的引用页码是打印页；其余 kind 的页码是解析分段。
fn is_printed_page_kind(kind: &str) -> bool {
    let normalized = kind.trim().to_lowercase();
    normalized == "statute" || normalized == "judgment"
}

/// 条款措辞归一：`第4条` 原样、`4条` 补「第」、`4` 补成「第4条」。
fn clause_text(cleaned: &str) -> String {
    if cleaned.starts_with('第') {
        return cleaned.to_string();
    }
    if cleaned.ends_with('条') {
        return format!("第{cleaned}");
    }
    format!("第{cleaned}条")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn citation(cite_no: i32, kind: &str, name: &str, page: Option<i32>, clause: Option<&str>) -> Citation {
        Citation {
            cite_no,
            kind: kind.to_string(),
            ref_id: Some(1),
            name: name.to_string(),
            page,
            clause: clause.map(|value| value.to_string()),
            chunk_id: None,
            text: None,
            keywords: None,
        }
    }

    #[test]
    fn statute_citation_uses_printed_page_and_clause() {
        // 条款优先于引用页码；只有页锚能与条款同时出现。
        let cited = citation(3, "statute", "样例法条", Some(4), Some("12.2"));
        assert_eq!(
            LegalCitationFormatter::format_citation(&cited, None),
            "见证据3《样例法条》第12.2条"
        );
        assert_eq!(
            LegalCitationFormatter::format_citation(&cited, Some(4)),
            "见证据3《样例法条》第4页第12.2条"
        );
        let no_clause = citation(3, "statute", "样例法条", Some(4), None);
        assert_eq!(
            LegalCitationFormatter::format_citation(&no_clause, None),
            "见证据3《样例法条》第4页"
        );
        // 无页码无条款时只剩编号与名称，不伪造定位。
        let bare = citation(3, "statute", "样例法条", None, None);
        assert_eq!(LegalCitationFormatter::format_citation(&bare, None), "见证据3《样例法条》");
    }

    #[test]
    fn non_printed_page_kind_uses_paragraph_number() {
        let file = citation(2, "file", "样例合同", Some(7), None);
        assert_eq!(
            LegalCitationFormatter::format_citation(&file, None),
            "见证据2《样例合同》第7段"
        );
        let judgment = citation(2, " Judgment ", "样例判决", Some(7), None);
        assert_eq!(
            LegalCitationFormatter::format_citation(&judgment, None),
            "见证据2《样例判决》第7页"
        );
        // 零页 / 负页等同于没有页码。
        let zero_page = citation(2, "file", "样例合同", Some(0), None);
        assert_eq!(
            LegalCitationFormatter::format_citation(&zero_page, None),
            "见证据2《样例合同》"
        );
    }

    #[test]
    fn page_anchor_wins_over_citation_page_and_keeps_clause() {
        let cited = citation(1, "file", "样例文书", Some(9), Some("第三条"));
        assert_eq!(
            LegalCitationFormatter::format_citation(&cited, Some(12)),
            "见证据1《样例文书》第12页第三条"
        );
        // 页锚非正数按无页锚处理。
        assert_eq!(
            LegalCitationFormatter::format_citation(&cited, Some(0)),
            "见证据1《样例文书》第三条"
        );
        // 只有条款时条款单独成段（不再加页码/段号）。
        let clause_only = citation(1, "file", "样例文书", Some(9), Some("4条"));
        assert_eq!(
            LegalCitationFormatter::format_citation(&clause_only, None),
            "见证据1《样例文书》第4条"
        );
    }

    #[test]
    fn conflict_evidence_reports_conflict_without_name() {
        let conflicted = citation(5, "file", "样例合同", Some(2), None);
        assert_eq!(
            LegalCitationFormatter::format_evidence(&conflicted, true, Some(8)),
            "证据5（来源编号冲突）"
        );
        let no_number = citation(0, "file", "样例合同", None, None);
        assert_eq!(
            LegalCitationFormatter::format_evidence(&no_number, true, None),
            "证据（来源编号冲突）"
        );
        // 编号为 0 且无冲突时不写数字。
        assert_eq!(
            LegalCitationFormatter::format_evidence(&no_number, false, None),
            "见证据《样例合同》"
        );
    }

    #[test]
    fn pdf_selection_prefixes_file_name_and_page() {
        assert_eq!(
            LegalCitationFormatter::format_pdf_selection("  样例摘录\n正文  ", Some("样例.pdf"), Some(3)),
            Some("《样例.pdf》第3页：样例摘录 正文".to_string())
        );
        // 负页/零页降级为无页码；空文件名降级为无文件名。
        assert_eq!(
            LegalCitationFormatter::format_pdf_selection("样例摘录", Some("   "), Some(-1)),
            Some("样例摘录".to_string())
        );
        assert_eq!(
            LegalCitationFormatter::format_pdf_selection(" \n\t ", Some("样例.pdf"), Some(3)),
            None
        );
    }

    #[test]
    fn sanitized_inline_collapses_controls_and_truncates() {
        assert_eq!(
            LegalCitationFormatter::sanitized_inline(" 甲\t乙\n\n丙 ", MAX_EXCERPT_LENGTH),
            Some("甲 乙 丙".to_string())
        );
        // 控制字符被过滤（\u{07} 为 BEL）。
        assert_eq!(
            LegalCitationFormatter::sanitized_inline("甲\u{07}乙", MAX_EXCERPT_LENGTH),
            Some("甲乙".to_string())
        );

        let long: String = "字".repeat(MAX_EXCERPT_LENGTH + 10);
        let truncated = LegalCitationFormatter::sanitized_inline(&long, MAX_EXCERPT_LENGTH).expect("truncated");
        assert_eq!(truncated.chars().count(), MAX_EXCERPT_LENGTH);
        assert!(truncated.ends_with('…'));

        // 上限为 1 时只留省略号；上限为 0 也按 1 处理。
        assert_eq!(LegalCitationFormatter::sanitized_inline("甲乙", 1), Some("…".to_string()));
        assert_eq!(LegalCitationFormatter::sanitized_inline("甲乙", 0), Some("…".to_string()));
        // 恰好等于上限时不补省略号。
        assert_eq!(
            LegalCitationFormatter::sanitized_inline("甲乙", 2),
            Some("甲乙".to_string())
        );
    }

    #[test]
    fn over_long_name_and_clause_are_truncated() {
        let long_name = "名".repeat(MAX_NAME_LENGTH + 5);
        let long_clause = "款".repeat(MAX_CLAUSE_LENGTH + 5);
        let cited = citation(1, "statute", &long_name, None, Some(long_clause.as_str()));
        let text = LegalCitationFormatter::format_citation(&cited, None);
        assert!(text.starts_with("见证据1《"));
        assert!(text.contains("…》第"));
        assert!(text.ends_with("款…条"));
    }
}
