//! Markdown → 纯文本（复制纯文本 / 导出用；对齐 Apple `FachuanKit/PlainText.swift`）。
//!
//! Swift 用一串 `NSRegularExpression` 替换；本文件在无正则依赖的前提下按同样的顺序
//! 手写行级 / 行内扫描器，保留相同语义（代码围栏去标记行、图片/链接取替代文本、
//! 表格分隔行删除、竖线换空格、标题/引用/列表标记剥离、行内强调符剥离、空行压缩、首尾 trim）。

pub struct MarkdownPlainText;

impl MarkdownPlainText {
    pub fn render(markdown: &str) -> String {
        // 代码围栏去掉标记行，保留内容
        let text = strip_fence_lines(markdown);
        // 图片 ![alt](url) → alt
        let text = replace_image_or_link(&text, true);
        // 链接 [text](url) → text
        let text = replace_image_or_link(&text, false);
        // 表格分隔行
        let text = strip_table_separator_lines(&text);
        // 表格竖线 → 空格
        let text = text.replace('|', " ");
        // 标题 / 引用 / 列表标记
        let text = map_lines(&text, strip_heading_prefix);
        let text = map_lines(&text, strip_quote_prefix);
        let text = map_lines(&text, strip_list_prefix);
        // 行内加粗/斜体/删除线/行内代码标记
        let text = unwrap_delimiters(&text, "**");
        let text = unwrap_delimiters(&text, "__");
        let text = unwrap_single_star(&text);
        let text = unwrap_delimiters(&text, "~~");
        let text = text.replace('`', "");
        // 连续空行压成一个
        let text = collapse_blank_lines(&text);
        text.trim().to_string()
    }
}

fn map_lines(text: &str, f: fn(&str) -> String) -> String {
    text.split('\n')
        .map(f)
        .collect::<Vec<String>>()
        .join("\n")
}

/// `(?m)^\s*```.*$` → ""
fn strip_fence_lines(text: &str) -> String {
    map_lines(text, |line| {
        if line.trim_start().starts_with("```") {
            String::new()
        } else {
            line.to_string()
        }
    })
}

/// `!\[([^\]]*)\]\([^)]*\)` → `$1`（图片）；`\[([^\]]+)\]\([^)]*\)` → `$1`（链接）。
fn replace_image_or_link(text: &str, image: bool) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < chars.len() {
        if image && chars[i] == '!' && i + 1 < chars.len() && chars[i + 1] == '[' {
            if let Some((end, alt)) = match_link_at(&chars, i + 1, true) {
                out.push_str(&alt);
                i = end;
                continue;
            }
        }
        if !image && chars[i] == '[' {
            if let Some((end, label)) = match_link_at(&chars, i, false) {
                out.push_str(&label);
                i = end;
                continue;
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

/// `chars[open]` 是 `[`；返回 (结束位置（`)` 之后）, 方括号内文本)。
fn match_link_at(chars: &[char], open: usize, allow_empty: bool) -> Option<(usize, String)> {
    let mut j = open + 1;
    while j < chars.len() && chars[j] != ']' && chars[j] != '\n' {
        j += 1;
    }
    if j >= chars.len() || chars[j] != ']' {
        return None;
    }
    if !allow_empty && j == open + 1 {
        return None;
    }
    if j + 1 >= chars.len() || chars[j + 1] != '(' {
        return None;
    }
    let mut k = j + 2;
    while k < chars.len() && chars[k] != ')' && chars[k] != '\n' {
        k += 1;
    }
    if k >= chars.len() || chars[k] != ')' {
        return None;
    }
    let inner: String = chars[open + 1..j].iter().collect();
    Some((k + 1, inner))
}

/// `(?m)^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$` → ""
fn strip_table_separator_lines(text: &str) -> String {
    map_lines(text, |line| {
        if is_table_separator_line(line) {
            String::new()
        } else {
            line.to_string()
        }
    })
}

fn is_table_separator_line(line: &str) -> bool {
    let mut t = line.trim();
    if t.is_empty() {
        return false;
    }
    if let Some(rest) = t.strip_prefix('|') {
        t = rest;
    }
    if let Some(rest) = t.strip_suffix('|') {
        t = rest;
    }
    if t.is_empty() {
        return false;
    }
    t.split('|').all(is_table_separator_cell)
}

fn is_table_separator_cell(cell: &str) -> bool {
    let mut t = cell.trim();
    if let Some(rest) = t.strip_prefix(':') {
        t = rest;
    }
    if let Some(rest) = t.strip_suffix(':') {
        t = rest;
    }
    t.len() >= 2 && t.chars().all(|c| c == '-')
}

/// `(?m)^\s{0,3}#{1,6}\s+` → ""
fn strip_heading_prefix(line: &str) -> String {
    let chars: Vec<char> = line.chars().collect();
    let ws = leading_ws(&chars, 3);
    let mut j = ws;
    while j < chars.len() && chars[j] == '#' && j - ws < 6 {
        j += 1;
    }
    if j == ws {
        return line.to_string();
    }
    if j >= chars.len() || !chars[j].is_whitespace() {
        return line.to_string();
    }
    let mut k = j;
    while k < chars.len() && chars[k].is_whitespace() {
        k += 1;
    }
    chars[k..].iter().collect()
}

/// `(?m)^\s{0,3}>\s?` → ""
fn strip_quote_prefix(line: &str) -> String {
    let chars: Vec<char> = line.chars().collect();
    let ws = leading_ws(&chars, 3);
    if ws >= chars.len() || chars[ws] != '>' {
        return line.to_string();
    }
    let mut k = ws + 1;
    if k < chars.len() && chars[k].is_whitespace() {
        k += 1;
    }
    chars[k..].iter().collect()
}

/// `(?m)^\s{0,3}[-*+]\s+` → "• "
fn strip_list_prefix(line: &str) -> String {
    let chars: Vec<char> = line.chars().collect();
    let ws = leading_ws(&chars, 3);
    if ws >= chars.len() || !matches!(chars[ws], '-' | '*' | '+') {
        return line.to_string();
    }
    let mut j = ws + 1;
    if j >= chars.len() || !chars[j].is_whitespace() {
        return line.to_string();
    }
    while j < chars.len() && chars[j].is_whitespace() {
        j += 1;
    }
    let rest: String = chars[j..].iter().collect();
    format!("• {}", rest)
}

/// 行首允许的空白（最多 `max` 个）。
fn leading_ws(chars: &[char], max: usize) -> usize {
    let mut n = 0;
    while n < max && n < chars.len() && chars[n].is_whitespace() {
        n += 1;
    }
    n
}

/// `\*\*(.+?)\*\*` / `__(.+?)__` / `~~(.+?)~~` → `$1`（同一行内非空内容，非贪婪）。
fn unwrap_delimiters(text: &str, delim: &str) -> String {
    let d: Vec<char> = delim.chars().collect();
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < chars.len() {
        if starts_with_chars(&chars, i, &d) {
            if let Some(close) = find_closing(&chars, i + d.len(), &d) {
                let inner: String = chars[i + d.len()..close].iter().collect();
                out.push_str(&inner);
                i = close + d.len();
                continue;
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

/// 寻找闭合定界符：至少 1 个内容字符、不跨行。
fn find_closing(chars: &[char], from: usize, delim: &[char]) -> Option<usize> {
    let mut j = from + 1;
    while j + delim.len() <= chars.len() {
        if chars[j] == '\n' {
            return None;
        }
        if starts_with_chars(chars, j, delim) {
            return Some(j);
        }
        j += 1;
    }
    None
}

fn starts_with_chars(chars: &[char], at: usize, needle: &[char]) -> bool {
    if at + needle.len() > chars.len() {
        return false;
    }
    chars[at..at + needle.len()] == *needle
}

/// `(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)` → `$1`。
fn unwrap_single_star(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < chars.len() {
        if chars[i] == '*' {
            let prev_ok = i == 0 || chars[i - 1] != '*';
            let next_ok = i + 1 >= chars.len() || chars[i + 1] != '*';
            if prev_ok && next_ok {
                if let Some(close) = find_single_star_close(&chars, i + 1) {
                    let inner: String = chars[i + 1..close].iter().collect();
                    out.push_str(&inner);
                    i = close + 1;
                    continue;
                }
            }
        }
        out.push(chars[i]);
        i += 1;
    }
    out
}

fn find_single_star_close(chars: &[char], from: usize) -> Option<usize> {
    let mut j = from + 1;
    while j < chars.len() {
        if chars[j] == '\n' {
            return None;
        }
        if chars[j] == '*'
            && chars[j - 1] != '*'
            && (j + 1 >= chars.len() || chars[j + 1] != '*')
        {
            return Some(j);
        }
        j += 1;
    }
    None
}

/// `\n{3,}` → "\n\n"
fn collapse_blank_lines(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    let mut newline_run = 0usize;
    for ch in text.chars() {
        if ch == '\n' {
            newline_run += 1;
            if newline_run > 2 {
                continue;
            }
        } else {
            newline_run = 0;
        }
        out.push(ch);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strips_code_fence_markers_and_keeps_content() {
        let md = "前文\n```rust\nlet x = 1;\n```\n后文";
        assert_eq!(MarkdownPlainText::render(md), "前文\n\nlet x = 1;\n\n后文");
    }

    #[test]
    fn replaces_images_and_links_with_visible_text() {
        let md = "见 ![示意图](https://example.test/a.png) 与 [样例说明](https://example.test/b)";
        assert_eq!(
            MarkdownPlainText::render(md),
            "见 示意图 与 样例说明"
        );
    }

    #[test]
    fn strips_table_separator_and_replaces_pipes() {
        let md = "| 项目 | 金额 |\n| --- | ---: |\n| 违约金 | 100 |";
        assert_eq!(
            MarkdownPlainText::render(md),
            "项目   金额  \n\n  违约金   100"
        );
    }

    #[test]
    fn strips_heading_quote_and_list_markers() {
        let md = "## 争议焦点\n> 引用一行\n- 第一点\n* 第二点";
        assert_eq!(
            MarkdownPlainText::render(md),
            "争议焦点\n引用一行\n• 第一点\n• 第二点"
        );
    }

    #[test]
    fn unwraps_inline_emphasis_and_backticks() {
        let md = "**加粗** 与 __下划线__ 与 *斜体* 与 ~~删除~~ 与 `代码`";
        assert_eq!(
            MarkdownPlainText::render(md),
            "加粗 与 下划线 与 斜体 与 删除 与 代码"
        );
    }

    #[test]
    fn collapses_blank_lines_and_trims() {
        let md = "  第一段\n\n\n\n第二段  \n";
        assert_eq!(MarkdownPlainText::render(md), "第一段\n\n第二段");
    }
}
