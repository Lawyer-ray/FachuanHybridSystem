//! Block-level and inline Markdown parser plus Pango markup renderer.
//!
//! Parity with `native/apple` (`MarkdownContentView.swift`) and `native/windows`
//! (`Markdown.cs`):
//! - Block elements: headings (`#`–`######`), fenced code blocks (` ``` ` / `~~~`),
//!   GFM tables (including the PIT-009 streaming partial table tail), bullet
//!   lists, numbered lists, blockquotes, horizontal dividers, and paragraphs.
//! - Inline elements: `**bold**`, `*italic*`, `` `code` ``,
//!   `~~strike~~`, `[text](url)`, and `[Kn]` citations (only when `n` is in the
//!   known citation set).
//! - Handles CJK punctuation adjacent to `*` delimiters (PIT-008) cleanly.
//! - Generates XML-escaped Pango markup for GTK4 `Label`s, filtering link URLs
//!   to safe schemes (`http`, `https`, `mailto`).
//!
//! Linux/Apple-only extensions (not in `native/windows` yet):
//! - `***bold+italic***` / `___bold+italic___` (3-delimiter pairing): Linux and
//!   Apple only; `native/windows` (`Markdown.cs`) has no 3-delimiter branch yet
//!   (UX-201w).

use std::collections::HashSet;

/// Block-level Markdown element.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum MarkdownBlock {
    Heading {
        level: u8,
        text: String,
    },
    Paragraph(String),
    Code {
        language: String,
        text: String,
    },
    Table {
        header: Vec<String>,
        rows: Vec<Vec<String>>,
    },
    Bullet(Vec<String>),
    Numbered(Vec<String>),
    Quote(String),
    Divider,
}

/// Inline Markdown span style.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum InlineStyle {
    Normal,
    Bold,
    Italic,
    BoldItalic,
    Code,
    Strike,
    Link,
    Citation,
}

/// Parsed inline span.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InlineSpan {
    pub text: String,
    pub style: InlineStyle,
    pub href: Option<String>,
    pub cite_no: Option<i32>,
}

impl InlineSpan {
    fn plain(text: impl Into<String>, style: InlineStyle) -> Self {
        Self {
            text: text.into(),
            style,
            href: None,
            cite_no: None,
        }
    }
}

/// Parse Markdown text into block elements.
///
/// When `streaming` is `true`, an incomplete trailing table without a separator
/// line yet is parsed as a `Table` instead of flashing as raw pipe text (PIT-009).
pub fn parse_blocks(text: &str, streaming: bool) -> Vec<MarkdownBlock> {
    let normalized = text.replace("\r\n", "\n");
    let lines: Vec<&str> = normalized.split('\n').collect();
    let mut blocks = Vec::new();
    let mut index = 0usize;

    while index < lines.len() {
        let line = lines[index];
        let trimmed = line.trim();

        if trimmed.is_empty() {
            index += 1;
            continue;
        }

        // Fenced code block (``` or ~~~)
        if let Some((marker, language)) = parse_fence(line) {
            let mut code = Vec::new();
            index += 1;
            while index < lines.len() {
                let candidate = lines[index].trim();
                if let Some(rest) = candidate.strip_prefix(marker) {
                    if rest.trim().is_empty() {
                        index += 1;
                        break;
                    }
                }
                code.push(lines[index]);
                index += 1;
            }
            blocks.push(MarkdownBlock::Code {
                language,
                text: code.join("\n"),
            });
            continue;
        }

        // GFM Table: current line has `|` and next line is separator
        if trimmed.contains('|') && index + 1 < lines.len() && is_table_separator(lines[index + 1])
        {
            let header = split_table_row(line);
            let mut rows = Vec::new();
            index += 2;
            while index < lines.len() {
                let row_trimmed = lines[index].trim();
                if row_trimmed.is_empty() || !row_trimmed.contains('|') {
                    break;
                }
                rows.push(split_table_row(lines[index]));
                index += 1;
            }
            blocks.push(MarkdownBlock::Table { header, rows });
            continue;
        }

        // Streaming partial table tail without separator yet (PIT-009)
        if streaming && is_streaming_table_tail(&lines, index) {
            let header = split_table_row(line);
            let mut rows = Vec::new();
            index += 1;
            while index < lines.len() {
                let row_trimmed = lines[index].trim();
                if row_trimmed.is_empty() {
                    break;
                }
                rows.push(split_table_row(lines[index]));
                index += 1;
            }
            blocks.push(MarkdownBlock::Table { header, rows });
            continue;
        }

        // Heading (# to ######)
        if let Some((level, heading_text)) = parse_heading(trimmed) {
            blocks.push(MarkdownBlock::Heading {
                level,
                text: heading_text,
            });
            index += 1;
            continue;
        }

        // Horizontal divider
        if matches!(trimmed, "---" | "***" | "___") {
            blocks.push(MarkdownBlock::Divider);
            index += 1;
            continue;
        }

        // Blockquote
        if trimmed.starts_with('>') {
            let mut quote = Vec::new();
            while index < lines.len() {
                let candidate = lines[index].trim();
                let Some(rest) = candidate.strip_prefix('>') else {
                    break;
                };
                quote.push(rest.trim());
                index += 1;
            }
            blocks.push(MarkdownBlock::Quote(quote.join("\n")));
            continue;
        }

        // Bullet list (-, *, +)
        if parse_bullet_line(trimmed).is_some() {
            let mut items = Vec::new();
            while index < lines.len() {
                let Some(item) = parse_bullet_line(lines[index].trim()) else {
                    break;
                };
                items.push(item.to_string());
                index += 1;
            }
            blocks.push(MarkdownBlock::Bullet(items));
            continue;
        }

        // Numbered list (1. / 1))
        if parse_numbered_line(trimmed).is_some() {
            let mut items = Vec::new();
            while index < lines.len() {
                let Some(item) = parse_numbered_line(lines[index].trim()) else {
                    break;
                };
                items.push(item.to_string());
                index += 1;
            }
            blocks.push(MarkdownBlock::Numbered(items));
            continue;
        }

        // Paragraph: accumulate consecutive non-blank lines until a block starter
        let mut para = Vec::new();
        while index < lines.len() {
            let t = lines[index].trim();
            if t.is_empty() {
                break;
            }
            if !para.is_empty() && starts_block(&lines, index) {
                break;
            }
            para.push(lines[index]);
            index += 1;
        }
        blocks.push(MarkdownBlock::Paragraph(para.join("\n")));
    }

    blocks
}

/// 比较上一次与本次的块序列，返回第一个不同的块下标（UX-113）。
///
/// 前缀 `0..idx` 在流式过程中稳定，可复用已建好的 widget；`idx..` 需重建。
/// 两序列完全相同时返回两者长度的较小值（无需重建）。
pub fn first_changed_block(prev: &[MarkdownBlock], next: &[MarkdownBlock]) -> usize {
    prev.iter()
        .zip(next.iter())
        .position(|(left, right)| left != right)
        .unwrap_or_else(|| prev.len().min(next.len()))
}

/// Parse inline Markdown into styled spans.
///
/// Treats `**` / `*` runs as delimiters regardless of adjacent CJK punctuation
/// (PIT-008) so phrases like `**“合法解除”**` render bold reliably.
pub fn parse_inline(source: &str, known_citations: Option<&HashSet<i32>>) -> Vec<InlineSpan> {
    let chars: Vec<char> = source.chars().collect();
    let n = chars.len();
    let mut spans = Vec::new();
    let mut buf = String::new();
    let mut i = 0usize;

    let flush = |buf: &mut String, spans: &mut Vec<InlineSpan>| {
        if !buf.is_empty() {
            spans.push(InlineSpan::plain(std::mem::take(buf), InlineStyle::Normal));
        }
    };

    while i < n {
        let c = chars[i];

        // Inline code: `...` or ``...``
        if c == '`' {
            let mut run = 1usize;
            while i + run < n && chars[i + run] == '`' {
                run += 1;
            }
            if let Some(close) = find_char_run(&chars, i + run, '`', run) {
                if close > i + run {
                    flush(&mut buf, &mut spans);
                    let code: String = chars[i + run..close].iter().collect();
                    spans.push(InlineSpan::plain(code, InlineStyle::Code));
                    i = close + run;
                    continue;
                }
            }
            for _ in 0..run {
                buf.push('`');
            }
            i += run;
            continue;
        }

        // Bold / italic with `*` or `_`
        if c == '*' || c == '_' {
            let mut run = 1usize;
            while i + run < n && chars[i + run] == c {
                run += 1;
            }
            // `***粗斜***` / `___粗斜___`：先按 3 个分隔符整体配对，再递归映射成粗斜体。
            // 否则会落到下面的 2 分隔符路径，把多出的一个 `*` 当正文
            //（`***重要***` 曾产出 `<b>*重要</b>*`，UX-201）。
            if run >= 3 {
                // 闭合分隔符从整个 run 之后找，避免命中本 run 自身（`******x******`，
                // UX-201 低-1）；与下面的 2 连分支保持同一条不变量。
                if let Some(close) = find_char_run(&chars, i + run, c, 3) {
                    // `_` 的 3 连分隔符也要守词边界，否则 `foo___bar___baz` 会被当粗斜体（UX-201d）。
                    let underscore_blocked = c == '_'
                        && (i > 0 && chars[i - 1].is_ascii_alphanumeric()
                            || close + 3 < n && chars[close + 3].is_ascii_alphanumeric());
                    if close > i + 3 && !underscore_blocked {
                        flush(&mut buf, &mut spans);
                        let inner_src: String = chars[i + 3..close].iter().collect();
                        for mut span in parse_inline(&inner_src, known_citations) {
                            span.style = match span.style {
                                // 外层已同时给出粗体+斜体：内层的斜体/普通文本/粗体都算粗斜体。
                                InlineStyle::Italic | InlineStyle::Bold | InlineStyle::Normal => {
                                    InlineStyle::BoldItalic
                                }
                                other => other,
                            };
                            spans.push(span);
                        }
                        i = close + 3;
                        continue;
                    }
                    if underscore_blocked {
                        // 词内 3 连（`___b___c`）整段按字面量输出，不落到 2 连分支切出伪粗体（UX-201e）。
                        for _ in 0..run {
                            buf.push(c);
                        }
                        i += run;
                        continue;
                    }
                }
            }
            if run >= 2 {
                // 闭合分隔符从当前 run 之后开始找，避免把本 run 的剩余字符当闭合（`***a** b*` 仍走这条兜底）。
                if let Some(close) = find_char_run(&chars, i + run, c, 2) {
                    // 同上：`_` 的 2 连分隔符不得切进词内（UX-201d）。
                    let underscore_blocked = c == '_'
                        && (i > 0 && chars[i - 1].is_ascii_alphanumeric()
                            || close + 2 < n && chars[close + 2].is_ascii_alphanumeric());
                    if close > i + run && !underscore_blocked {
                        flush(&mut buf, &mut spans);
                        let inner_src: String = chars[i + 2..close].iter().collect();
                        for mut span in parse_inline(&inner_src, known_citations) {
                            span.style = match span.style {
                                InlineStyle::Italic => InlineStyle::BoldItalic,
                                InlineStyle::Normal => InlineStyle::Bold,
                                other => other,
                            };
                            spans.push(span);
                        }
                        i = close + 2;
                        continue;
                    }
                }
            }
            if run == 1 {
                if let Some(close) = find_single_char(&chars, i + 1, c) {
                    if close > i + 1
                        && !chars[i + 1].is_whitespace()
                        && !chars[close - 1].is_whitespace()
                        // Avoid matching snake_case identifiers when delimiter is `_`.
                        && (c == '*'
                            || !(i > 0
                                && chars[i - 1].is_ascii_alphanumeric()
                                && close + 1 < n
                                && chars[close + 1].is_ascii_alphanumeric()))
                    {
                        flush(&mut buf, &mut spans);
                        let inner_src: String = chars[i + 1..close].iter().collect();
                        for mut span in parse_inline(&inner_src, known_citations) {
                            span.style = match span.style {
                                InlineStyle::Bold => InlineStyle::BoldItalic,
                                InlineStyle::Normal => InlineStyle::Italic,
                                other => other,
                            };
                            spans.push(span);
                        }
                        i = close + 1;
                        continue;
                    }
                }
            }
            for _ in 0..run {
                buf.push(c);
            }
            i += run;
            continue;
        }

        // Strikethrough ~~text~~
        if c == '~' && i + 1 < n && chars[i + 1] == '~' {
            if let Some(close) = find_char_run(&chars, i + 2, '~', 2) {
                if close > i + 2 {
                    flush(&mut buf, &mut spans);
                    let inner: String = chars[i + 2..close].iter().collect();
                    spans.push(InlineSpan::plain(inner, InlineStyle::Strike));
                    i = close + 2;
                    continue;
                }
            }
        }

        // Citation `[Kn]` / `[kn]` or link `[text](href)`
        if c == '[' {
            if let Some(known) = known_citations {
                if i + 2 < n && (chars[i + 1] == 'K' || chars[i + 1] == 'k') {
                    let mut j = i + 2;
                    let mut digits = String::new();
                    while j < n && chars[j].is_ascii_digit() && digits.len() < 3 {
                        digits.push(chars[j]);
                        j += 1;
                    }
                    if !digits.is_empty() && j < n && chars[j] == ']' {
                        if let Ok(num) = digits.parse::<i32>() {
                            if known.contains(&num) {
                                flush(&mut buf, &mut spans);
                                let marker: String = chars[i..=j].iter().collect();
                                spans.push(InlineSpan {
                                    text: marker,
                                    style: InlineStyle::Citation,
                                    href: None,
                                    cite_no: Some(num),
                                });
                                i = j + 1;
                                continue;
                            }
                        }
                    }
                }
            }

            if let Some(close_bracket) = find_single_char(&chars, i + 1, ']') {
                if close_bracket > i + 1
                    && close_bracket + 1 < n
                    && chars[close_bracket + 1] == '('
                {
                    if let Some(close_paren) = find_single_char(&chars, close_bracket + 2, ')') {
                        if close_paren > close_bracket + 1 {
                            flush(&mut buf, &mut spans);
                            let label: String = chars[i + 1..close_bracket].iter().collect();
                            let href: String =
                                chars[close_bracket + 2..close_paren].iter().collect();
                            spans.push(InlineSpan {
                                text: label,
                                style: InlineStyle::Link,
                                href: Some(href),
                                cite_no: None,
                            });
                            i = close_paren + 1;
                            continue;
                        }
                    }
                }
            }
        }

        buf.push(c);
        i += 1;
    }

    flush(&mut buf, &mut spans);
    spans
}

/// Escape text for Pango XML markup.
pub fn escape_pango(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        match ch {
            '&' => out.push_str("&amp;"),
            '<' => out.push_str("&lt;"),
            '>' => out.push_str("&gt;"),
            '"' => out.push_str("&quot;"),
            '\'' => out.push_str("&apos;"),
            other => out.push(other),
        }
    }
    out
}

/// Render inline Markdown text to safe Pango markup.
///
/// Citations emit `<a href="fachuan-citation://cite/N">[KN]</a>`. External links
/// are only emitted for safe schemes (`http://`, `https://`, `mailto:`).
pub fn inline_to_pango_markup(source: &str, known_citations: Option<&HashSet<i32>>) -> String {
    let spans = parse_inline(source, known_citations);
    let mut out = String::with_capacity(source.len() + 32);
    for span in spans {
        let escaped = escape_pango(&span.text);
        match span.style {
            InlineStyle::Normal => out.push_str(&escaped),
            InlineStyle::Bold => {
                out.push_str("<b>");
                out.push_str(&escaped);
                out.push_str("</b>");
            }
            InlineStyle::Italic => {
                out.push_str("<i>");
                out.push_str(&escaped);
                out.push_str("</i>");
            }
            InlineStyle::BoldItalic => {
                out.push_str("<b><i>");
                out.push_str(&escaped);
                out.push_str("</i></b>");
            }
            InlineStyle::Code => {
                out.push_str("<tt>");
                out.push_str(&escaped);
                out.push_str("</tt>");
            }
            InlineStyle::Strike => {
                out.push_str("<s>");
                out.push_str(&escaped);
                out.push_str("</s>");
            }
            InlineStyle::Link => {
                if let Some(href) = span.href.as_deref().filter(|u| is_safe_link_href(u)) {
                    out.push_str("<a href=\"");
                    out.push_str(&escape_pango(href));
                    out.push_str("\">");
                    out.push_str(&escaped);
                    out.push_str("</a>");
                } else {
                    out.push_str(&escaped);
                }
            }
            InlineStyle::Citation => {
                if let Some(cite_no) = span.cite_no {
                    out.push_str(&format!(
                        "<a href=\"fachuan-citation://cite/{cite_no}\"><b>{escaped}</b></a>"
                    ));
                } else {
                    out.push_str(&escaped);
                }
            }
        }
    }
    out
}

/// Format a Markdown table as TSV for clipboard paste into Excel / Word.
pub fn table_to_tsv(header: &[String], rows: &[Vec<String>]) -> String {
    let escape_cell = |cell: &str| cell.replace(['\t', '\n', '\r'], " ");
    let mut lines = Vec::with_capacity(rows.len() + 1);
    lines.push(
        header
            .iter()
            .map(|c| escape_cell(c))
            .collect::<Vec<_>>()
            .join("\t"),
    );
    for row in rows {
        lines.push(
            row.iter()
                .map(|c| escape_cell(c))
                .collect::<Vec<_>>()
                .join("\t"),
        );
    }
    lines.join("\n")
}

/// True for safe external link URLs (`http://`, `https://`, `mailto:`).
pub fn is_safe_link_href(href: &str) -> bool {
    let lower = href.trim().to_ascii_lowercase();
    lower.starts_with("https://") || lower.starts_with("http://") || lower.starts_with("mailto:")
}

// MARK: - Block helpers

fn parse_fence(line: &str) -> Option<(&'static str, String)> {
    let trimmed = line.trim();
    let (marker, rest) = if let Some(rest) = trimmed.strip_prefix("```") {
        ("```", rest.trim())
    } else if let Some(rest) = trimmed.strip_prefix("~~~") {
        ("~~~", rest.trim())
    } else {
        return None;
    };
    if rest.contains('`') || rest.contains('~') {
        return None;
    }
    Some((marker, rest.to_string()))
}

fn is_table_separator(line: &str) -> bool {
    let trimmed = line.trim();
    if !trimmed.contains('-') {
        return false;
    }
    let filtered: String = trimmed
        .chars()
        .filter(|&ch| ch != '|' && ch != ' ' && ch != '\t')
        .collect();
    !filtered.is_empty() && filtered.chars().all(|ch| ch == '-' || ch == ':')
}

fn split_table_row(line: &str) -> Vec<String> {
    let mut v = line.trim();
    if let Some(rest) = v.strip_prefix('|') {
        v = rest;
    }
    if let Some(rest) = v.strip_suffix('|') {
        v = rest;
    }
    v.split('|').map(|cell| cell.trim().to_string()).collect()
}

fn is_streaming_table_tail(lines: &[&str], start: usize) -> bool {
    if start >= lines.len() {
        return false;
    }
    let first = lines[start].trim();
    if !first.starts_with('|') || first.len() < 2 {
        return false;
    }
    let mut cursor = start;
    while cursor < lines.len() {
        let candidate = lines[cursor].trim();
        if candidate.is_empty() {
            return lines[cursor + 1..].iter().all(|l| l.trim().is_empty());
        }
        if !candidate.contains('|') {
            return false;
        }
        cursor += 1;
    }
    true
}

fn parse_heading(trimmed: &str) -> Option<(u8, String)> {
    if !trimmed.starts_with('#') {
        return None;
    }
    let hashes = trimmed.bytes().take_while(|&b| b == b'#').count();
    if !(1..=6).contains(&hashes) {
        return None;
    }
    let rest = &trimmed[hashes..];
    if rest.is_empty() || rest.starts_with(' ') {
        Some((hashes as u8, rest.trim().to_string()))
    } else {
        None
    }
}

fn parse_bullet_line(trimmed: &str) -> Option<&str> {
    let bytes = trimmed.as_bytes();
    if bytes.len() < 2 {
        return None;
    }
    if !matches!(bytes[0], b'-' | b'*' | b'+') || bytes[1] != b' ' {
        return None;
    }
    Some(trimmed[2..].trim())
}

fn parse_numbered_line(trimmed: &str) -> Option<&str> {
    let bytes = trimmed.as_bytes();
    let digits = bytes.iter().take_while(|b| b.is_ascii_digit()).count();
    if digits == 0 || digits + 1 >= bytes.len() {
        return None;
    }
    if !matches!(bytes[digits], b'.' | b')') || bytes[digits + 1] != b' ' {
        return None;
    }
    Some(trimmed[digits + 2..].trim())
}

fn starts_block(lines: &[&str], index: usize) -> bool {
    let t = lines[index].trim();
    parse_fence(t).is_some()
        || parse_heading(t).is_some()
        || matches!(t, "---" | "***" | "___")
        || t.starts_with('>')
        || parse_bullet_line(t).is_some()
        || parse_numbered_line(t).is_some()
        || (t.contains('|') && index + 1 < lines.len() && is_table_separator(lines[index + 1]))
}

// MARK: - Inline scan helpers

fn find_char_run(chars: &[char], from: usize, needle: char, count: usize) -> Option<usize> {
    if from + count > chars.len() {
        return None;
    }
    let mut i = from;
    while i + count <= chars.len() {
        if chars[i..i + count].iter().all(|&c| c == needle) {
            return Some(i);
        }
        i += 1;
    }
    None
}

fn find_single_char(chars: &[char], from: usize, needle: char) -> Option<usize> {
    chars[from..]
        .iter()
        .position(|&c| c == needle)
        .map(|offset| from + offset)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_headings_lists_quotes_code_and_tables() {
        let md = "\
# 法律意见书

正文段落，包含**“违约责任”**与`第577条`。

- 要点一
- 要点二

1. 第一步
2. 第二步

> 引用条文内容

| 条款 | 金额 |
| --- | ---: |
| 违约金 | 100万 |

```rust
fn main() {}
```

---
";
        let blocks = parse_blocks(md, false);
        assert!(matches!(&blocks[0], MarkdownBlock::Heading { level: 1, text } if text == "法律意见书"));
        assert!(matches!(&blocks[1], MarkdownBlock::Paragraph(_)));
        assert!(matches!(&blocks[2], MarkdownBlock::Bullet(items) if items.len() == 2));
        assert!(matches!(&blocks[3], MarkdownBlock::Numbered(items) if items.len() == 2));
        assert!(matches!(&blocks[4], MarkdownBlock::Quote(q) if q == "引用条文内容"));
        assert!(matches!(&blocks[5], MarkdownBlock::Table { header, rows } if header == &["条款", "金额"] && rows.len() == 1));
        assert!(matches!(&blocks[6], MarkdownBlock::Code { language, text } if language == "rust" && text == "fn main() {}"));
        assert_eq!(blocks[7], MarkdownBlock::Divider);
    }

    #[test]
    fn streaming_partial_table_tail_is_parsed_as_table() {
        let partial = "结论如下：\n\n| 当事人 | 诉请 |\n| 原告 | 赔偿";
        let streaming = parse_blocks(partial, true);
        assert!(matches!(
            streaming.last(),
            Some(MarkdownBlock::Table { header, rows })
                if header == &["当事人", "诉请"] && rows.len() == 1
        ));

        let non_streaming = parse_blocks(partial, false);
        assert!(matches!(non_streaming.last(), Some(MarkdownBlock::Paragraph(_))));
    }

    #[test]
    fn inline_cjk_bold_citations_and_xss_filtering() {
        let known: HashSet<i32> = [1, 2].into_iter().collect();
        let markup = inline_to_pango_markup(
            "依据**“民法典”**与[K1]及[K99]和[官网](https://example.test)和[坏链](javascript:alert(1))",
            Some(&known),
        );
        assert!(markup.contains("<b>“民法典”</b>"));
        assert!(markup.contains("<a href=\"fachuan-citation://cite/1\"><b>[K1]</b></a>"));
        assert!(!markup.contains("cite/99"));
        assert!(markup.contains("<a href=\"https://example.test\">官网</a>"));
        assert!(!markup.contains("javascript:"));
        assert!(markup.contains("坏链"));
    }

    #[test]
    fn inline_triple_delimiters_parse_as_bold_italic() {
        // UX-201：`***重要***` 曾退化成 `<b>*重要</b>*`（漏掉开头一个 `*`）。
        let spans = parse_inline("***重要***", None);
        assert_eq!(spans.len(), 1);
        assert_eq!(spans[0].text, "重要");
        assert_eq!(spans[0].style, InlineStyle::BoldItalic);
        assert_eq!(inline_to_pango_markup("***重要***", None), "<b><i>重要</i></b>");

        // `___粗斜___` 走同一条 3 分隔符分支。
        let spans = parse_inline("___粗斜___", None);
        assert_eq!(spans.len(), 1);
        assert_eq!(spans[0].text, "粗斜");
        assert_eq!(spans[0].style, InlineStyle::BoldItalic);
    }

    #[test]
    fn inline_two_delimiter_paths_stay_unchanged() {
        // 3 分隔符分支不得改变既有的粗+斜组合与 PIT-008 中文引号粗体。
        let spans = parse_inline("**粗**与*斜*", None);
        assert_eq!(
            spans,
            vec![
                InlineSpan::plain("粗", InlineStyle::Bold),
                InlineSpan::plain("与", InlineStyle::Normal),
                InlineSpan::plain("斜", InlineStyle::Italic),
            ]
        );
        assert!(inline_to_pango_markup("**“民法典”**", None).contains("<b>“民法典”</b>"));
    }

    #[test]
    fn inline_unbalanced_triple_delimiter_keeps_legacy_output() {
        // 边界固化：未配对的 `***a** b*` 保持现状（不误判成整段粗斜体）。
        let spans = parse_inline("***a** b*", None);
        assert_eq!(
            spans,
            vec![
                InlineSpan::plain("*a", InlineStyle::Bold),
                InlineSpan::plain(" b*", InlineStyle::Normal),
            ]
        );
    }

    #[test]
    fn inline_quadruple_delimiters_terminate_without_panicking() {
        // 边界固化：4 连分隔符语义未定义（改前是整段字面量），只要求不 panic/不死循环：
        // 三连分支命中后首段为粗斜体，最后一个 `*` 落为正文。
        let spans = parse_inline("****x****", None);
        assert_eq!(
            spans,
            vec![
                InlineSpan::plain("*x", InlineStyle::BoldItalic),
                InlineSpan::plain("*", InlineStyle::Normal),
            ]
        );
    }

    #[test]
    fn inline_six_delimiter_run_does_not_close_on_itself() {
        // UX-201 低-1：3 连分支的闭合起点曾是 `i + 3`，`******x******` 会命中开分隔符自身
        //（close = 3）又被 `close > i + 3` 否掉，退化成 2 连分支的 `Bold("****x")+Normal("****")`。
        // 改成 `i + run` 后前后各消耗 3 个 `*`：6 连分隔符本属未定义语义，只要求不 panic/不死循环，
        // 且不再由开分隔符自己充当闭合（剩余 3 个 `*` 仍落正文）。
        let spans = parse_inline("******x******", None);
        assert_eq!(
            spans,
            vec![
                InlineSpan::plain("***x", InlineStyle::BoldItalic),
                InlineSpan::plain("***", InlineStyle::Normal),
            ]
        );
    }

    #[test]
    fn underscore_runs_respect_word_boundaries() {
        // UX-201d：`_` 的 2/3 连分支补词边界守卫，对齐 `run == 1` 的 snake_case 口径。
        let spans = parse_inline("foo___bar___baz", None);
        assert!(
            spans.iter().all(|s| s.style == InlineStyle::Normal),
            "intraword ___ 不得解析为粗斜体: {spans:?}"
        );
        let spans = parse_inline("foo__bar__baz", None);
        assert!(
            spans.iter().all(|s| s.style == InlineStyle::Normal),
            "intraword __ 不得解析为粗体: {spans:?}"
        );
        // CJK 不是 ASCII 字母数字，紧邻 `___` / `__` 的粗体仍旧生效。
        let spans = parse_inline("___粗斜___", None);
        assert_eq!(spans[0].style, InlineStyle::BoldItalic);
        let spans = parse_inline("__粗__", None);
        assert_eq!(spans[0].style, InlineStyle::Bold);
        // UX-201e：词内 3 连被词边界挡住后不得向上漏到 2 连分支（曾切出 `Bold("_b") + Normal("_c")`）。
        let spans = parse_inline("___b___c", None);
        assert!(
            spans.iter().all(|s| s.style == InlineStyle::Normal),
            "词内 ___ 整段字面量: {spans:?}"
        );
    }

    #[test]
    fn table_exports_to_tsv() {
        let tsv = table_to_tsv(
            &["列A".into(), "列B".into()],
            &[vec!["值1".into(), "值\t2".into()]],
        );
        assert_eq!(tsv, "列A\t列B\n值1\t值 2");
    }

    #[test]
    fn first_changed_block_finds_first_divergence() {
        // UX-113：块级增量渲染的 diff 纯函数，覆盖空序列/追加/末块生长/前缀变化/变短。
        let p = |s: &str| MarkdownBlock::Paragraph(s.to_string());
        assert_eq!(first_changed_block(&[], &[]), 0);
        assert_eq!(first_changed_block(&[], &[p("a")]), 0);
        assert_eq!(first_changed_block(&[p("a")], &[]), 0);
        assert_eq!(first_changed_block(&[p("a"), p("b")], &[p("a"), p("b")]), 2);
        // 末尾追加一段 → 复用前 2 块
        assert_eq!(
            first_changed_block(&[p("a"), p("b")], &[p("a"), p("b"), p("c")]),
            2
        );
        // 末块生长 → 从末块开始重建
        assert_eq!(first_changed_block(&[p("a"), p("b")], &[p("a"), p("bc")]), 1);
        // 前块变化 → 0
        assert_eq!(first_changed_block(&[p("a"), p("b")], &[p("x"), p("b")]), 0);
        // 变短 → 复用较短前缀
        assert_eq!(first_changed_block(&[p("a"), p("b")], &[p("a")]), 1);
    }
}
