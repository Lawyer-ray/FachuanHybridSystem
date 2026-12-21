//! 入站引用的展示纯函数：种类标签、定位措辞、`[Kn]` 角标切分、关键词高亮。
//!
//! 1:1 移植自 Swift `CitationView.swift`（对齐 `frontend/src/features/copilot/domain/knowledge.ts`
//! 与 `page-span.ts`）。所有区间都是 **UTF-16 code unit 偏移**（对应 Swift 的 `NSRange`）。

use std::collections::HashSet;

pub struct CitationView;

/// 行内角标使用的内部链接 scheme；只用于触发行内来源弹层，不打开系统浏览器或执行动作。
pub const CITATION_SCHEME: &str = "fachuan-citation";

/// `[K<数字>]` 角标：`K` 大写，1–3 位数字。
fn cite_marks(chars: &[char]) -> Vec<(usize, usize, i32)> {
    let mut marks = Vec::new();
    let mut i = 0usize;
    while i < chars.len() {
        if chars[i] != '[' || chars.get(i + 1) != Some(&'K') {
            i += 1;
            continue;
        }
        let digits_start = i + 2;
        let mut cursor = digits_start;
        while cursor < chars.len() && chars[cursor].is_ascii_digit() {
            cursor += 1;
        }
        let digit_count = cursor - digits_start;
        if digit_count == 0 || digit_count > 3 || chars.get(cursor) != Some(&']') {
            i += 1;
            continue;
        }
        let number: i32 = chars[digits_start..cursor]
            .iter()
            .collect::<String>()
            .parse()
            .unwrap_or(0);
        marks.push((i, cursor + 1, number));
        i = cursor + 1;
    }
    marks
}

/// 每个字符的起始 UTF-16 偏移（末尾追加总长度）。
fn utf16_offsets(chars: &[char]) -> Vec<usize> {
    let mut offsets = Vec::with_capacity(chars.len() + 1);
    let mut acc = 0usize;
    for ch in chars {
        offsets.push(acc);
        acc += ch.len_utf16();
    }
    offsets.push(acc);
    offsets
}

impl CitationView {
    /// 引用种类 → 中文标签；未知种类原样返回（空串回落「材料」）。
    pub fn kind_label(kind: &str) -> String {
        match kind {
            "case" => "案件".to_string(),
            "contract" => "合同".to_string(),
            "statute" => "法条".to_string(),
            "judgment" => "裁判文书".to_string(),
            "file" => "材料".to_string(),
            other => {
                if other.is_empty() {
                    "材料".to_string()
                } else {
                    other.to_string()
                }
            }
        }
    }

    /// 定位措辞：条款优先，其次页码。非 statute/judgment 的页码是解析分段，不是打印页。
    pub fn location_note(page: Option<i32>, clause: Option<&str>, kind: &str) -> String {
        if let Some(clause) = clause {
            let clause = clause.trim();
            if !clause.is_empty() {
                return format!("第 {clause} 条");
            }
        }
        if let Some(page) = page {
            if kind == "statute" || kind == "judgment" {
                return format!("第 {page} 页");
            }
            return format!("第 {page} 段（按解析分段）");
        }
        "未标注定位".to_string()
    }

    /// 正文按 `[K<数字>]` 切成「文字 / 角标」片段；只认 `known` 里的编号。
    ///
    /// 返回 `(is_cite, text, cite_no)`；无命中时整体返回一段普通文本。
    pub fn split_cite_segments(text: &str, known: &HashSet<i32>) -> Vec<(bool, String, Option<i32>)> {
        if text.is_empty() {
            return Vec::new();
        }
        let chars: Vec<char> = text.chars().collect();
        let marks: Vec<(usize, usize, i32)> = cite_marks(&chars)
            .into_iter()
            .filter(|(_, _, no)| *no > 0 && known.contains(no))
            .collect();
        if marks.is_empty() {
            return vec![(false, text.to_string(), None)];
        }
        let mut segments: Vec<(bool, String, Option<i32>)> = Vec::new();
        let mut cursor = 0usize;
        for (start, end, cite_no) in marks {
            if start > cursor {
                let chunk: String = chars[cursor..start].iter().collect();
                segments.push((false, chunk, None));
            }
            let marker: String = chars[start..end].iter().collect();
            segments.push((true, marker, Some(cite_no)));
            cursor = end;
        }
        if cursor < chars.len() {
            let tail: String = chars[cursor..].iter().collect();
            segments.push((false, tail, None));
        }
        segments
    }

    /// 关键词命中区间：大小写不敏感、跳过空串、按出现顺序且不重叠。返回 UTF-16 偏移。
    pub fn highlight_ranges(text: &str, keywords: &[String]) -> Vec<(usize, usize)> {
        if text.is_empty() || keywords.is_empty() {
            return Vec::new();
        }
        let chars: Vec<char> = text.chars().collect();
        // 逐字符小写展开（个别字符会扩成多个 code point），并记录每个展开位来自哪个字符。
        let mut flat: Vec<char> = Vec::new();
        let mut owner: Vec<usize> = Vec::new();
        for (index, ch) in chars.iter().enumerate() {
            for lower in ch.to_lowercase() {
                flat.push(lower);
                owner.push(index);
            }
        }
        let offsets = utf16_offsets(&chars);

        let mut hits: Vec<(usize, usize)> = Vec::new();
        for keyword in keywords {
            if keyword.is_empty() {
                continue;
            }
            let needle: Vec<char> = keyword.to_lowercase().chars().collect();
            if needle.is_empty() {
                continue;
            }
            let mut search_start = 0usize;
            while search_start + needle.len() <= flat.len() {
                let found = (search_start..=flat.len() - needle.len())
                    .find(|start| flat[*start..*start + needle.len()] == needle[..]);
                let Some(start) = found else { break };
                let end = start + needle.len();
                let start_char = owner[start];
                let end_char = owner[end - 1] + 1;
                hits.push((offsets[start_char], offsets[end_char]));
                search_start = end;
            }
        }

        hits.sort_by(|left, right| {
            if left.0 != right.0 {
                left.0.cmp(&right.0)
            } else {
                left.1.cmp(&right.1)
            }
        });
        let mut result: Vec<(usize, usize)> = Vec::new();
        let mut last_end = 0usize;
        for hit in hits {
            if hit.0 >= last_end {
                result.push(hit);
                last_end = hit.1;
            }
        }
        result
    }

    /// 行内角标的内部 URL；非正编号返回 None。
    pub fn citation_url(cite_no: i32) -> Option<String> {
        if cite_no <= 0 {
            return None;
        }
        Some(format!("{CITATION_SCHEME}://cite/{cite_no}"))
    }

    /// 只接受本应用生成的 citation URL 且编号在已知引用里；其它链接/未知编号返回 None。
    pub fn cite_no_from_url(url: &str, known: &HashSet<i32>) -> Option<i32> {
        let parsed = url::Url::parse(url).ok()?;
        if parsed.scheme() != CITATION_SCHEME {
            return None;
        }
        if parsed.host_str()? != "cite" {
            return None;
        }
        if parsed.query().is_some() || parsed.fragment().is_some() {
            return None;
        }
        let segments: Vec<&str> = parsed
            .path_segments()
            .map(|segments| segments.filter(|part| !part.is_empty()).collect())
            .unwrap_or_default();
        if segments.len() != 1 {
            return None;
        }
        let number: i32 = segments[0].parse().ok()?;
        if number <= 0 || !known.contains(&number) {
            return None;
        }
        Some(number)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn known(values: &[i32]) -> HashSet<i32> {
        values.iter().copied().collect()
    }

    #[test]
    fn kind_label_and_location_note_branches() {
        assert_eq!(CitationView::kind_label("case"), "案件");
        assert_eq!(CitationView::kind_label("statute"), "法条");
        assert_eq!(CitationView::kind_label("custom"), "custom");
        assert_eq!(CitationView::kind_label(""), "材料");

        assert_eq!(CitationView::location_note(Some(3), Some("7.2"), "statute"), "第 7.2 条");
        assert_eq!(CitationView::location_note(Some(3), None, "statute"), "第 3 页");
        assert_eq!(CitationView::location_note(Some(2), None, "judgment"), "第 2 页");
        assert_eq!(
            CitationView::location_note(Some(4), None, "contract"),
            "第 4 段（按解析分段）"
        );
        assert_eq!(CitationView::location_note(None, None, "file"), "未标注定位");
    }

    #[test]
    fn split_cite_segments_recognizes_known_only() {
        let segments = CitationView::split_cite_segments("见[K1]与[K9]。", &known(&[1]));
        assert_eq!(segments.len(), 3);
        assert!(!segments[0].0);
        assert_eq!(segments[0].1, "见");
        assert!(segments[1].0);
        assert_eq!(segments[1].2, Some(1));
        assert_eq!(segments[1].1, "[K1]");
        assert_eq!(segments[2].1, "与[K9]。");
        assert_eq!(segments[2].2, None);

        let unmatched = CitationView::split_cite_segments("见[K9]。", &known(&[1]));
        assert_eq!(unmatched.len(), 1);
        assert!(!unmatched[0].0);
        assert_eq!(unmatched[0].1, "见[K9]。");

        let multiple = CitationView::split_cite_segments("A[K1]B[K2]C", &known(&[1, 2]));
        assert_eq!(multiple.len(), 5);
        assert_eq!(
            multiple
                .iter()
                .filter(|segment| segment.0)
                .map(|segment| segment.2)
                .collect::<Vec<_>>(),
            vec![Some(1), Some(2)]
        );
        assert_eq!(multiple.last().map(|segment| segment.1.as_str()), Some("C"));
    }

    #[test]
    fn highlight_ranges_are_case_insensitive_and_non_overlapping() {
        let text = "Zhang 示例 zhang";
        let ranges = CitationView::highlight_ranges(text, &["zhang".to_string()]);
        assert_eq!(ranges.len(), 2);
        assert_eq!(ranges[0], (0, 5));
        assert_eq!(ranges[1], (9, 14));

        assert_eq!(CitationView::highlight_ranges("aaa", &["aa".to_string()]).len(), 1);
        assert!(CitationView::highlight_ranges("示例", &[String::new()]).is_empty());
    }

    #[test]
    fn citation_url_round_trips_through_known_set() {
        let url = CitationView::citation_url(3).expect("url");
        assert_eq!(url, "fachuan-citation://cite/3");
        assert_eq!(CitationView::cite_no_from_url(&url, &known(&[3])), Some(3));
        assert_eq!(CitationView::cite_no_from_url(&url, &known(&[1])), None);
        assert_eq!(CitationView::citation_url(0), None);
        assert_eq!(
            CitationView::cite_no_from_url("https://example.test/cite/3", &known(&[3])),
            None
        );
        assert_eq!(
            CitationView::cite_no_from_url("fachuan-citation://cite/3?x=1", &known(&[3])),
            None
        );
    }
}
