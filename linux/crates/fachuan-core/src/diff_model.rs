//! `rewrite_folder_file` 的原文/改写全文，以及行级 diff（纯函数）。
//!
//! 1:1 移植自 Swift `DiffModel.swift`（对齐 `frontend/src/features/copilot/domain/tool-rewrite.ts`、
//! `reference.ts` 与 `diff.ts`）。

use serde_json::Value;

/// 工具调用参数里的原文与改写全文。
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RewriteArgs {
    pub original: String,
    pub replacement: String,
    pub filename: Option<String>,
}

/// 行级差异的三种行类型。
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DiffLineKind {
    Equal,
    Insert,
    Delete,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DiffLine {
    pub kind: DiffLineKind,
    pub text: String,
}

pub struct DiffModel;

/// LCS 表格格数上限：超过就退化成「全删 + 全增」，不猜。
const MAX_CELLS: i64 = 4_000_000;

/// 按 `\n` 切行；末尾换行不产生空行（否则每个文件都多出一行假改动）。
fn split_lines(text: &str) -> Vec<String> {
    if text.is_empty() {
        return Vec::new();
    }
    let mut lines: Vec<String> = text.split('\n').map(|line| line.to_string()).collect();
    if lines.last().map(|line| line.is_empty()).unwrap_or(false) {
        lines.pop();
    }
    lines
}

/// LCS 回溯产出编辑串（`a`/`b` 已剪掉公共前后缀）。
fn lcs_ops(a: &[String], b: &[String]) -> Vec<DiffLine> {
    let n = a.len();
    let m = b.len();
    if n == 0 {
        return b
            .iter()
            .map(|text| DiffLine {
                kind: DiffLineKind::Insert,
                text: text.clone(),
            })
            .collect();
    }
    if m == 0 {
        return a
            .iter()
            .map(|text| DiffLine {
                kind: DiffLineKind::Delete,
                text: text.clone(),
            })
            .collect();
    }
    let width = m + 1;
    let mut dp = vec![0u32; (n + 1) * width];
    let cell = |dp: &Vec<u32>, i: usize, j: usize| dp[i * width + j];
    for i in (0..n).rev() {
        for j in (0..m).rev() {
            dp[i * width + j] = if a[i] == b[j] {
                cell(&dp, i + 1, j + 1) + 1
            } else {
                cell(&dp, i + 1, j).max(cell(&dp, i, j + 1))
            };
        }
    }
    let mut ops: Vec<DiffLine> = Vec::new();
    let mut i = 0usize;
    let mut j = 0usize;
    while i < n && j < m {
        if a[i] == b[j] {
            ops.push(DiffLine {
                kind: DiffLineKind::Equal,
                text: a[i].clone(),
            });
            i += 1;
            j += 1;
        } else if cell(&dp, i + 1, j) >= cell(&dp, i, j + 1) {
            ops.push(DiffLine {
                kind: DiffLineKind::Delete,
                text: a[i].clone(),
            });
            i += 1;
        } else {
            ops.push(DiffLine {
                kind: DiffLineKind::Insert,
                text: b[j].clone(),
            });
            j += 1;
        }
    }
    while i < n {
        ops.push(DiffLine {
            kind: DiffLineKind::Delete,
            text: a[i].clone(),
        });
        i += 1;
    }
    while j < m {
        ops.push(DiffLine {
            kind: DiffLineKind::Insert,
            text: b[j].clone(),
        });
        j += 1;
    }
    ops
}

impl DiffModel {
    /// 这次工具调用是不是 `rewrite_folder_file`；后端工具名可能带命名空间前缀。
    pub fn is_rewrite_tool(name: Option<&str>) -> bool {
        match name {
            Some(name) => name.ends_with("rewrite_folder_file"),
            None => false,
        }
    }

    /// 从工具调用参数里取原文与改写全文；`original`/`replacement` 必须是非空字符串。
    pub fn rewrite_args(args: Option<&Value>) -> Option<RewriteArgs> {
        let fields = args?.as_object()?;
        let original = fields.get("original")?.as_str()?;
        let replacement = fields.get("replacement")?.as_str()?;
        if original.trim().is_empty() || replacement.trim().is_empty() {
            return None;
        }
        let mut filename: Option<String> = None;
        if let Some(subpath) = fields.get("subpath").and_then(|value| value.as_str()) {
            let base = subpath.split('/').last().map(|part| part.trim()).unwrap_or("");
            if !base.is_empty() {
                filename = Some(base.to_string());
            }
        }
        Some(RewriteArgs {
            original: original.to_string(),
            replacement: replacement.to_string(),
            filename,
        })
    }

    /// 行级 LCS diff：每行带 `Equal` / `Insert` / `Delete`。
    pub fn lines(original: &str, replacement: &str) -> Vec<DiffLine> {
        let a = split_lines(original);
        let b = split_lines(replacement);
        if a.is_empty() && b.is_empty() {
            return Vec::new();
        }
        if a == b {
            return a
                .into_iter()
                .map(|text| DiffLine {
                    kind: DiffLineKind::Equal,
                    text,
                })
                .collect();
        }

        // 剪掉公共前后缀：既省表格，也保持「只改一句」的首尾对齐
        let mut head = 0usize;
        while head < a.len() && head < b.len() && a[head] == b[head] {
            head += 1;
        }
        let mut tail = 0usize;
        while tail < a.len() - head && tail < b.len() - head && a[a.len() - 1 - tail] == b[b.len() - 1 - tail]
        {
            tail += 1;
        }
        let mid_a = &a[head..a.len() - tail];
        let mid_b = &b[head..b.len() - tail];

        if mid_a.len() as i64 * mid_b.len() as i64 > MAX_CELLS {
            let mut result: Vec<DiffLine> = a
                .into_iter()
                .map(|text| DiffLine {
                    kind: DiffLineKind::Delete,
                    text,
                })
                .collect();
            result.extend(b.into_iter().map(|text| DiffLine {
                kind: DiffLineKind::Insert,
                text,
            }));
            return result;
        }

        let mut result: Vec<DiffLine> = a[..head]
            .iter()
            .map(|text| DiffLine {
                kind: DiffLineKind::Equal,
                text: text.clone(),
            })
            .collect();
        result.extend(lcs_ops(mid_a, mid_b));
        result.extend(a[a.len() - tail..].iter().map(|text| DiffLine {
            kind: DiffLineKind::Equal,
            text: text.clone(),
        }));
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn lines_equal_and_pure_replacement() {
        let equal = DiffModel::lines("甲\n乙", "甲\n乙");
        assert_eq!(equal.len(), 2);
        assert!(equal.iter().all(|line| line.kind == DiffLineKind::Equal));

        let replaced = DiffModel::lines("甲\n乙\n丙", "甲\n改\n丙");
        assert_eq!(
            replaced.iter().map(|line| line.kind).collect::<Vec<_>>(),
            vec![
                DiffLineKind::Equal,
                DiffLineKind::Delete,
                DiffLineKind::Insert,
                DiffLineKind::Equal,
            ]
        );
        assert_eq!(replaced[1].text, "乙");
        assert_eq!(replaced[2].text, "改");
    }

    #[test]
    fn lines_degrade_on_large_input() {
        let original: String = (0..2001).map(|i| format!("旧{i}")).collect::<Vec<_>>().join("\n");
        let replacement: String = (0..2001).map(|i| format!("新{i}")).collect::<Vec<_>>().join("\n");
        let lines = DiffModel::lines(&original, &replacement);
        assert_eq!(lines.len(), 4002);
        assert_eq!(lines.first().map(|line| line.kind), Some(DiffLineKind::Delete));
        assert_eq!(lines.last().map(|line| line.kind), Some(DiffLineKind::Insert));
    }

    #[test]
    fn rewrite_args_and_tool_name() {
        assert!(DiffModel::is_rewrite_tool(Some("mcp__fachuan__rewrite_folder_file")));
        assert!(!DiffModel::is_rewrite_tool(Some("read_file")));
        assert!(!DiffModel::is_rewrite_tool(None));

        let args = json!({
            "original": "原文",
            "replacement": "改写",
            "subpath": "1-一审/起诉状.docx",
        });
        let parsed = DiffModel::rewrite_args(Some(&args)).expect("parsed rewrite args");
        assert_eq!(parsed.original, "原文");
        assert_eq!(parsed.replacement, "改写");
        assert_eq!(parsed.filename.as_deref(), Some("起诉状.docx"));

        let missing = json!({ "original": "原文" });
        assert!(DiffModel::rewrite_args(Some(&missing)).is_none());
        let blank = json!({ "original": "原文", "replacement": "  " });
        assert!(DiffModel::rewrite_args(Some(&blank)).is_none());
    }
}
