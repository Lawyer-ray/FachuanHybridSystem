//! 工具行展示口径（纯函数，对齐 Apple `FachuanKit/ToolView.swift` 与 Web `domain/tool-view.ts`）。

use crate::diff_model::DiffModel;
use crate::models::{CopilotMessage, ToolState};
use crate::tool_content::ToolContent;
use serde_json::Value;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ToolKind {
    Read,
    Search,
    Write,
    Execute,
    Fetch,
    Other,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ToolStateTone {
    Muted,
    Ok,
    Warn,
    Error,
}

/// 改写工具的结果确认等级：未确认只显示参数差异，不虚报写回成功。
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum RewriteOutcome {
    Applied { filename: Option<String> },
    AttemptUnconfirmed { filename: Option<String> },
    AttemptFailed { filename: Option<String> },
}

impl RewriteOutcome {
    pub fn filename(&self) -> Option<&str> {
        match self {
            RewriteOutcome::Applied { filename }
            | RewriteOutcome::AttemptUnconfirmed { filename }
            | RewriteOutcome::AttemptFailed { filename } => filename.as_deref(),
        }
    }

    pub fn caption(&self) -> String {
        let name = self.filename().filter(|n| !n.is_empty());
        let suffix = match name {
            Some(n) => format!(" · {}", n),
            None => String::new(),
        };
        match self {
            RewriteOutcome::Applied { .. } => format!("已写回{}", suffix),
            RewriteOutcome::AttemptUnconfirmed { .. } => {
                format!("尝试修改 · 未确认写回（仅显示参数差异）{}", suffix)
            }
            RewriteOutcome::AttemptFailed { .. } => {
                format!("尝试修改 · 工具失败，未确认写回{}", suffix)
            }
        }
    }
}

pub struct ToolView;

const KIND_WORDS: &[(ToolKind, &[&str])] = &[
    (
        ToolKind::Search,
        &["search", "find", "grep", "glob", "query"],
    ),
    (ToolKind::Read, &["read", "get_", "list_", "show_"]),
    (
        ToolKind::Write,
        &[
            "write", "edit", "create", "update", "delete", "rewrite", "move",
        ],
    ),
    (
        ToolKind::Execute,
        &["bash", "shell", "exec", "run", "python", "node"],
    ),
    (
        ToolKind::Fetch,
        &["fetch", "http", "web", "url", "download"],
    ),
];

const PREFERRED_ARGS_KEYS: &[&str] = &[
    "path", "subpath", "name", "query", "file", "filename", "url", "prompt",
];

impl ToolView {
    pub fn kind(name: Option<&str>) -> ToolKind {
        let short = Self::short_name(name).to_lowercase();
        for (kind, words) in KIND_WORDS {
            if words.iter().any(|w| short.contains(w)) {
                return *kind;
            }
        }
        ToolKind::Other
    }

    /// `mcp__fachuan__read_contract` → `read_contract`。
    pub fn short_name(name: Option<&str>) -> String {
        let raw = name.unwrap_or("").trim();
        if raw.is_empty() {
            return "工具".to_string();
        }
        match raw.rfind("__") {
            Some(idx) => raw[idx + 2..].to_string(),
            None => raw.to_string(),
        }
    }

    /// 旧数据（无 toolState）按结果有无回落：有内容=成功，空=还在跑。
    pub fn state(message: &CopilotMessage) -> ToolState {
        match message.tool_state {
            Some(state) => state,
            None => {
                if message.content.is_empty() {
                    ToolState::Running
                } else {
                    ToolState::Ok
                }
            }
        }
    }

    pub fn label(state: ToolState) -> (&'static str, ToolStateTone) {
        match state {
            ToolState::Preparing => ("准备中", ToolStateTone::Muted),
            ToolState::Running => ("运行中", ToolStateTone::Warn),
            ToolState::Paused => ("等待中", ToolStateTone::Warn),
            ToolState::Ok => ("完成", ToolStateTone::Ok),
            ToolState::Error => ("失败", ToolStateTone::Error),
            ToolState::Stopped => ("已中止", ToolStateTone::Muted),
        }
    }

    /// 耗时描述（`1.2s`）；缺开始或结束时间返回 None（不编造 0）。
    pub fn duration_text(message: &CopilotMessage) -> Option<String> {
        let started = message.tool_started_at?;
        let ended = message.tool_ended_at?;
        let seconds = ended
            .duration_since(started)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        if seconds < 1.0 {
            return Some(format!("{}ms", (seconds * 1000.0) as i64));
        }
        Some(format!("{:.1}s", seconds))
    }

    /// 改写类工具只有服务端 `applied=true` + 归属 id + subpath 才能确认写回；
    /// 失败/截断/缺字段一律降级为「尝试修改」。
    pub fn rewrite_outcome(message: &CopilotMessage) -> Option<RewriteOutcome> {
        let state = Self::state(message);
        if state != ToolState::Ok && state != ToolState::Error {
            return None;
        }
        if !DiffModel::is_rewrite_tool(message.tool_name.as_deref()) {
            return None;
        }
        let rewrite = DiffModel::rewrite_args(message.tool_args.as_ref())?;
        if state == ToolState::Error {
            return Some(RewriteOutcome::AttemptFailed {
                filename: rewrite.filename,
            });
        }
        let confirmed = if message.truncated {
            false
        } else {
            let formatted = ToolContent::format(Some(message.content.as_str()));
            match serde_json::from_str::<Value>(&formatted) {
                Ok(Value::Object(object)) => {
                    let applied = object.get("applied").and_then(|v| v.as_bool()) == Some(true);
                    let subpath_ok = object
                        .get("subpath")
                        .and_then(|v| v.as_str())
                        .map(|s| !s.is_empty())
                        .unwrap_or(false);
                    let id_ok = positive_id(object.get("contract_id"))
                        || positive_id(object.get("case_id"));
                    applied && subpath_ok && id_ok
                }
                _ => false,
            }
        };
        if confirmed {
            Some(RewriteOutcome::Applied {
                filename: rewrite.filename,
            })
        } else {
            Some(RewriteOutcome::AttemptUnconfirmed {
                filename: rewrite.filename,
            })
        }
    }

    /// 入参 → 一行短标题（截断到 40 字）。
    pub fn args_summary(args: Option<&Value>) -> Option<String> {
        let args = args?;
        let text = match args {
            Value::Object(dict) => {
                let preferred = PREFERRED_ARGS_KEYS
                    .iter()
                    .find(|key| scalar(dict.get(**key)).is_some());
                match preferred {
                    Some(key) => scalar(dict.get(*key)),
                    None => {
                        let mut keys: Vec<&String> = dict.keys().collect();
                        keys.sort();
                        let parts: Vec<String> = keys
                            .into_iter()
                            .take(2)
                            .filter_map(|key| {
                                scalar(dict.get(key)).map(|value| {
                                    if dict.len() == 1 {
                                        value
                                    } else {
                                        format!("{}={}", key, value)
                                    }
                                })
                            })
                            .collect();
                        Some(parts.join(" "))
                    }
                }
            }
            other => scalar(Some(other)),
        }?;
        if text.is_empty() {
            return None;
        }
        let single = text.replace('\n', " ");
        if single.chars().count() > 40 {
            let truncated: String = single.chars().take(40).collect();
            Some(format!("{}…", truncated))
        } else {
            Some(single)
        }
    }
}

fn scalar(value: Option<&Value>) -> Option<String> {
    match value? {
        Value::String(v) => Some(v.clone()),
        Value::Number(v) => Some(v.to_string()),
        Value::Bool(v) => Some(if *v { "true" } else { "false" }.to_string()),
        _ => None,
    }
}

fn positive_id(value: Option<&Value>) -> bool {
    match value {
        Some(Value::Number(n)) => n.as_i64().map(|v| v > 0).unwrap_or(false),
        Some(Value::String(s)) => s.trim().parse::<i64>().map(|v| v > 0).unwrap_or(false),
        _ => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    use std::time::{Duration, SystemTime};

    fn rewrite_message(content: &str, state: ToolState) -> CopilotMessage {
        CopilotMessage {
            id: "msg-1".into(),
            role: crate::models::MessageRole::Assistant,
            content: content.into(),
            tool_name: Some("mcp__fachuan__rewrite_folder_file".into()),
            tool_state: Some(state),
            tool_args: Some(
                json!({"original": "a", "replacement": "b", "subpath": "1-一审/样例合同.md"}),
            ),
            ..Default::default()
        }
    }

    #[test]
    fn kind_and_short_name_classify_mcp_tool() {
        assert_eq!(ToolView::short_name(Some("mcp__fachuan__read_contract")), "read_contract");
        assert_eq!(ToolView::short_name(None), "工具");
        assert_eq!(ToolView::kind(Some("mcp__fachuan__read_contract")), ToolKind::Read);
        assert_eq!(ToolView::kind(Some("mcp__x__web_search")), ToolKind::Search);
        assert_eq!(ToolView::kind(Some("mcp__x__run_bash")), ToolKind::Execute);
        assert_eq!(ToolView::kind(Some("mcp__x__mystery")), ToolKind::Other);
    }

    #[test]
    fn state_falls_back_to_content_when_tool_state_missing() {
        let empty = CopilotMessage { content: String::new(), ..Default::default() };
        assert_eq!(ToolView::state(&empty), ToolState::Running);
        let with_content = CopilotMessage { content: "done".into(), ..Default::default() };
        assert_eq!(ToolView::state(&with_content), ToolState::Ok);
        let explicit = CopilotMessage {
            content: "done".into(),
            tool_state: Some(ToolState::Error),
            ..Default::default()
        };
        assert_eq!(ToolView::state(&explicit), ToolState::Error);
    }

    #[test]
    fn label_maps_state_to_text_and_tone() {
        assert_eq!(ToolView::label(ToolState::Running), ("运行中", ToolStateTone::Warn));
        assert_eq!(ToolView::label(ToolState::Ok), ("完成", ToolStateTone::Ok));
        assert_eq!(ToolView::label(ToolState::Error), ("失败", ToolStateTone::Error));
        assert_eq!(ToolView::label(ToolState::Stopped), ("已中止", ToolStateTone::Muted));
    }

    #[test]
    fn duration_text_formats_millis_and_seconds() {
        let base = SystemTime::UNIX_EPOCH;
        let short = CopilotMessage {
            tool_started_at: Some(base),
            tool_ended_at: Some(base + Duration::from_millis(250)),
            ..Default::default()
        };
        assert_eq!(ToolView::duration_text(&short).as_deref(), Some("250ms"));
        let long = CopilotMessage {
            tool_started_at: Some(base),
            tool_ended_at: Some(base + Duration::from_millis(1250)),
            ..Default::default()
        };
        assert_eq!(ToolView::duration_text(&long).as_deref(), Some("1.2s"));
        let missing = CopilotMessage { tool_started_at: Some(base), ..Default::default() };
        assert_eq!(ToolView::duration_text(&missing), None);
    }

    #[test]
    fn rewrite_outcome_requires_confirmed_server_fields() {
        let confirmed = rewrite_message(
            r#"{"applied": true, "subpath": "parties", "contract_id": 88}"#,
            ToolState::Ok,
        );
        let outcome = ToolView::rewrite_outcome(&confirmed).expect("outcome");
        assert_eq!(
            outcome,
            RewriteOutcome::Applied { filename: Some("样例合同.md".into()) }
        );
        assert_eq!(outcome.caption(), "已写回 · 样例合同.md");

        let truncated = CopilotMessage { truncated: true, ..confirmed.clone() };
        assert!(matches!(
            ToolView::rewrite_outcome(&truncated),
            Some(RewriteOutcome::AttemptUnconfirmed { .. })
        ));

        let failed = rewrite_message("boom", ToolState::Error);
        assert!(matches!(
            ToolView::rewrite_outcome(&failed),
            Some(RewriteOutcome::AttemptFailed { .. })
        ));

        let non_rewrite = CopilotMessage {
            tool_name: Some("mcp__fachuan__read_contract".into()),
            tool_state: Some(ToolState::Ok),
            ..Default::default()
        };
        assert_eq!(ToolView::rewrite_outcome(&non_rewrite), None);
    }

    #[test]
    fn args_summary_prefers_known_keys_and_truncates() {
        assert_eq!(
            ToolView::args_summary(Some(&json!({"path": "a/b.md", "q": "x"}))).as_deref(),
            Some("a/b.md")
        );
        assert_eq!(
            ToolView::args_summary(Some(&json!({"alpha": 1, "beta": "two"}))).as_deref(),
            Some("alpha=1 beta=two")
        );
        assert_eq!(
            ToolView::args_summary(Some(&json!({"only": "v"}))).as_deref(),
            Some("v")
        );
        assert_eq!(ToolView::args_summary(None), None);
        let long = "字".repeat(50);
        let summary = ToolView::args_summary(Some(&json!(long))).unwrap();
        assert_eq!(summary.chars().count(), 41);
        assert!(summary.ends_with('…'));
    }
}
