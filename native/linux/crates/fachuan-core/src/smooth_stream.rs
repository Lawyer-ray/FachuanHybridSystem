//! Streaming text pacing (PIT-007), 1:1 port of `SmoothStream.cs` /
//! `frontend/src/features/copilot/lib/smooth-stream.ts`.
//!
//! Token arrivals from the backend are bursty; `next_visible` advances a
//! displayed prefix smoothly at ~30–60 Hz while never splitting UTF-8 code
//! points or Markdown table rows mid-line.

/// Minimum Unicode scalar values released per tick.
pub const MIN_STEP: usize = 2;

/// Release 1/8 of the remaining backlog per tick (more backlog → faster catch-up).
pub const BACKLOG_DIVISOR: usize = 8;

/// Jump directly to the end when backlog exceeds this many chars.
pub const JUMP_BACKLOG: usize = 2000;

/// Disable pacing for very long replies (re-rendering every tick is too costly).
pub const MAX_LENGTH: usize = 8000;

/// Advance `count` Unicode scalar values from UTF-8 byte offset `from`.
pub fn advance_chars(text: &str, from: usize, count: usize) -> usize {
    let start = floor_char_boundary(text, from);
    if count == 0 || start >= text.len() {
        return start;
    }
    let mut consumed = 0usize;
    let mut pos = start;
    for ch in text[start..].chars() {
        if consumed >= count {
            break;
        }
        pos += ch.len_utf8();
        consumed += 1;
    }
    pos
}

/// Next visible prefix byte length given `full` and currently displayed byte
/// offset `from`. Cuts landing inside a Markdown table row snap to the row
/// boundary so half-written tables never flash as paragraphs.
pub fn next_stream_cut(full: &str, from: usize) -> usize {
    let start = floor_char_boundary(full, from);
    if start >= full.len() {
        return full.len();
    }
    let backlog_chars = full[start..].chars().count();
    if backlog_chars == 0 {
        return full.len();
    }
    let step = MIN_STEP.max(backlog_chars.div_ceil(BACKLOG_DIVISOR));
    let cut = advance_chars(full, start, step);
    if cut >= full.len() {
        return full.len();
    }

    let line_start = full[..cut].rfind('\n').map(|idx| idx + 1).unwrap_or(0);
    let line = &full[line_start..];
    if !is_table_row(line) {
        return cut;
    }

    match full[line_start..].find('\n') {
        None => start.max(line_start),
        Some(rel_nl) => {
            let line_end = line_start + rel_nl + 1;
            if cut <= line_end {
                line_end
            } else {
                cut
            }
        }
    }
}

/// True when pacing should stay active.
pub fn should_pace(full: &str) -> bool {
    full.chars().count() <= MAX_LENGTH
}

/// Given `full` and `displayed`, return the next visible prefix slice.
/// Falls back to `full` if pacing is off or `displayed` is no longer a prefix.
pub fn next_visible<'a>(full: &'a str, displayed: &str) -> &'a str {
    if !should_pace(full) {
        return full;
    }
    if displayed.is_empty() || full.starts_with(displayed) {
        let backlog = full[displayed.len()..].chars().count();
        if backlog > JUMP_BACKLOG {
            return full;
        }
        let cut = next_stream_cut(full, displayed.len());
        if cut <= displayed.len() {
            &full[..displayed.len()]
        } else {
            &full[..cut]
        }
    } else {
        full
    }
}

fn is_table_row(line: &str) -> bool {
    line.trim_start_matches([' ', '\t']).starts_with('|')
}

fn floor_char_boundary(text: &str, index: usize) -> usize {
    if index >= text.len() {
        return text.len();
    }
    let mut i = index;
    while i > 0 && !text.is_char_boundary(i) {
        i -= 1;
    }
    i
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn advances_on_utf8_char_boundaries_for_cjk_and_emoji() {
        let full = "你好⚖️世界，这是测试文本";
        let mut shown = "";
        for _ in 0..30 {
            shown = next_visible(full, shown);
            assert!(full.is_char_boundary(shown.len()));
            if shown == full {
                break;
            }
        }
        assert_eq!(shown, full);
    }

    #[test]
    fn snaps_markdown_table_rows_to_line_boundary() {
        let full = "前置说明\n| 列1 | 列2 |\n| --- | --- |\n| 值1 | 值2 |\n";
        // Cut right inside the first table row should snap to the end of that row.
        let after_intro = "前置说明\n".len();
        let cut = next_stream_cut(full, after_intro);
        assert_eq!(&full[..cut], "前置说明\n| 列1 | 列2 |\n");
    }

    #[test]
    fn holds_incomplete_trailing_table_row_until_newline_arrives() {
        let full = "前置\n| 未写完";
        let start = "前置\n".len();
        let cut = next_stream_cut(full, start);
        assert_eq!(&full[..cut], "前置\n");
    }

    #[test]
    fn falls_back_on_snapshot_rewrite_and_long_text() {
        assert_eq!(next_visible("全新文本", "旧前缀"), "全新文本");
        let long = "字".repeat(MAX_LENGTH + 10);
        assert_eq!(next_visible(&long, "字"), long.as_str());
    }
}
