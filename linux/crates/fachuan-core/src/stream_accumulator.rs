//! Pure fold of SSE events into transcript messages and pending cards.

use std::time::SystemTime;

use serde_json::json;
use uuid::Uuid;

use crate::models::{
    AgentStreamEvent, CopilotMessage, MessageRole, PendingApproval, PendingQuestion, ToolState,
};
use crate::transcript::Transcript;

pub enum StreamAccumulator {}

impl StreamAccumulator {
    /// Apply one event to the transcript (single-lane: targets the last
    /// streaming assistant bubble) and pending approvals / questions.
    pub fn apply(
        event: &AgentStreamEvent,
        messages: &mut Vec<CopilotMessage>,
        approvals: &mut Vec<PendingApproval>,
        questions: &mut Vec<PendingQuestion>,
    ) {
        apply_core(event, messages, approvals, questions, current_assistant_index, None);
    }

    /// Apply one event to the exact bubble this turn owns.
    ///
    /// Needed for multi-lane turns and for control-frame replay, where the
    /// placeholder is no longer streaming (so "the last streaming assistant"
    /// would either hit another lane or nothing at all). `turn_id` is stamped on
    /// tool rows created by this apply, so a later reconcile can settle them
    /// with the rest of the turn.
    pub fn apply_to_bubble(
        event: &AgentStreamEvent,
        messages: &mut Vec<CopilotMessage>,
        bubble_id: Option<&str>,
        turn_id: Option<&str>,
        approvals: &mut Vec<PendingApproval>,
        questions: &mut Vec<PendingQuestion>,
    ) {
        apply_core(
            event,
            messages,
            approvals,
            questions,
            |rows| match bubble_id {
                Some(bubble_id) => rows
                    .iter()
                    .rposition(|row| row.role == MessageRole::Assistant && row.id == bubble_id),
                None => None,
            },
            turn_id,
        );
    }

    /// Extract `(output, input, cache_read, cache_write)` from a `usage` event.
    pub fn usage_from(event: &AgentStreamEvent) -> Option<(i64, i64, i64, i64)> {
        if event.event_type != "usage" {
            return None;
        }
        if event.output_tokens.is_none()
            && event.input_tokens.is_none()
            && event.cache_read_tokens.is_none()
            && event.cache_write_tokens.is_none()
        {
            return None;
        }
        Some((
            event.output_tokens.unwrap_or(0),
            event.input_tokens.unwrap_or(0),
            event.cache_read_tokens.unwrap_or(0),
            event.cache_write_tokens.unwrap_or(0),
        ))
    }
}

/// The single event fold. `assistant_index` decides which bubble an
/// assistant-scoped event lands in; `turn_id` tags newly created tool rows.
fn apply_core(
    event: &AgentStreamEvent,
    messages: &mut Vec<CopilotMessage>,
    approvals: &mut Vec<PendingApproval>,
    questions: &mut Vec<PendingQuestion>,
    assistant_index: impl Fn(&[CopilotMessage]) -> Option<usize>,
    turn_id: Option<&str>,
) {
    let count = messages.len();
    apply_inner(event, messages, approvals, questions, &assistant_index, turn_id);
    // At most one row is appended per event (a tool row); tag it with the turn.
    if messages.len() > count {
        messages[count].local_turn = turn_id.map(str::to_string);
    }
}

fn apply_inner(
    event: &AgentStreamEvent,
    messages: &mut Vec<CopilotMessage>,
    approvals: &mut Vec<PendingApproval>,
    questions: &mut Vec<PendingQuestion>,
    assistant_index: &dyn Fn(&[CopilotMessage]) -> Option<usize>,
    turn_id: Option<&str>,
) {
    {
        match event.event_type.as_str() {
            "delta" => {
                let Some(chunk) = event.content.as_deref().filter(|chunk| !chunk.is_empty()) else {
                    return;
                };
                let Some(index) = assistant_index(messages) else {
                    return;
                };
                messages[index].content.push_str(chunk);
                messages[index].thinking_done = true;
            }
            "thinking" => {
                let Some(index) = assistant_index(messages) else {
                    return;
                };
                if let Some(chunk) = event.content.as_deref().filter(|chunk| !chunk.is_empty()) {
                    messages[index].thinking.push_str(chunk);
                }
                messages[index].thinking_done = false;
            }
            "tool_call" => apply_tool_call(event, messages),
            "tool_result" => apply_tool_result(event, messages),
            "tool_cancelled" => {
                let Some(index) = tool_index(event, messages) else {
                    return;
                };
                messages[index].streaming = false;
                if matches!(
                    messages[index].tool_state,
                    None | Some(ToolState::Running) | Some(ToolState::Paused)
                ) {
                    messages[index].tool_state = Some(ToolState::Stopped);
                }
                if messages[index].tool_ended_at.is_none() {
                    messages[index].tool_ended_at = Some(SystemTime::now());
                }
            }
            "citations" => {
                let incoming = Transcript::narrow_citations(&event.citations);
                if incoming.is_empty() {
                    return;
                }
                let Some(index) = assistant_index(messages) else {
                    return;
                };
                messages[index].citations =
                    Transcript::merge_citations(&messages[index].citations, &incoming);
            }
            "approval_request" => {
                let Some(approval_id) = event
                    .approval_id
                    .as_deref()
                    .filter(|id| !id.is_empty())
                else {
                    return;
                };
                if approvals
                    .iter()
                    .any(|approval| approval.approval_id == approval_id)
                {
                    return;
                }
                approvals.push(PendingApproval {
                    approval_id: approval_id.to_string(),
                    session_id: event.session_id.clone(),
                    tool_name: event.tool_name.clone().unwrap_or_default(),
                    tool_args: event.tool_args.clone().unwrap_or_else(|| json!({})),
                    message: event.message.clone().unwrap_or_default(),
                    risk_level: event.risk_level.clone(),
                    needs_second_confirmation: event.needs_second_confirmation.unwrap_or(false),
                    agent: event.agent.clone(),
                    waiter_dead: false,
                    created_at: None,
                });
            }
            "question_request" => {
                let Some(question_id) = event
                    .question_id
                    .as_deref()
                    .filter(|id| !id.is_empty())
                else {
                    return;
                };
                if event.questions.is_empty() {
                    return;
                }
                if questions
                    .iter()
                    .any(|question| question.question_id == question_id)
                {
                    return;
                }
                questions.push(PendingQuestion {
                    question_id: question_id.to_string(),
                    session_id: event.session_id.clone().unwrap_or_default(),
                    questions: event.questions.clone(),
                    timeout_seconds: event.timeout_seconds,
                    agent_kind: event.agent.clone(),
                    submitted: None,
                    created_at: None,
                });
            }
            "error" => {
                let Some(index) = assistant_index(messages) else {
                    return;
                };
                messages[index].failed = true;
            }
            "done" => {
                let Some(index) = assistant_index(messages) else {
                    return;
                };
                messages[index].streaming = false;
                if let Some(message_id) = event.message_id {
                    messages[index].server_id = Some(message_id);
                }
                messages[index].finish_reason =
                    Some(event.finish_reason.clone().unwrap_or_else(|| "ok".to_string()));
                if let Some(used) = event.context_used_tokens {
                    messages[index].context_used_tokens = Some(used);
                }
                if let Some(total) = event.context_total_tokens {
                    messages[index].context_total_tokens = Some(total);
                }
            }
            // usage is aggregated by the store; meta / activity / compaction /
            // ui_action / ui_snapshot_request / unknown never enter the transcript.
            _ => {}
        }
    }
    let _ = turn_id;
}

fn current_assistant_index(messages: &[CopilotMessage]) -> Option<usize> {
    messages
        .iter()
        .rposition(|message| message.role == MessageRole::Assistant && message.streaming)
}

fn tool_index(event: &AgentStreamEvent, messages: &[CopilotMessage]) -> Option<usize> {
    let call_id = event
        .tool_call_id
        .as_deref()
        .filter(|call_id| !call_id.is_empty())?;
    messages.iter().rposition(|message| {
        message.role == MessageRole::Tool
            && message.tool_call_id.as_deref() == Some(call_id)
            && (event.agent.is_none()
                || message.agent_kind.is_none()
                || event.agent.as_deref() == message.agent_kind.as_deref())
    })
}

fn apply_tool_call(event: &AgentStreamEvent, messages: &mut Vec<CopilotMessage>) {
    let state = if event.status.as_deref() == Some("paused") {
        ToolState::Paused
    } else {
        ToolState::Running
    };
    if let Some(index) = tool_index(event, messages) {
        let ended = matches!(
            messages[index].tool_state,
            Some(ToolState::Ok) | Some(ToolState::Error) | Some(ToolState::Stopped)
        );
        if ended {
            return;
        }
        if let Some(name) = event.name.as_deref().filter(|name| !name.is_empty()) {
            messages[index].tool_name = Some(name.to_string());
        }
        if let Some(agent) = event.agent.as_deref().filter(|agent| !agent.is_empty()) {
            messages[index].agent_kind = Some(agent.to_string());
        }
        messages[index].streaming = true;
        messages[index].tool_state = Some(state);
        if messages[index].tool_started_at.is_none() {
            messages[index].tool_started_at = Some(SystemTime::now());
        }
        if let Some(args) = &event.arguments {
            messages[index].tool_args = Some(args.clone());
        }
        return;
    }
    messages.push(CopilotMessage {
        id: Uuid::new_v4().to_string(),
        role: MessageRole::Tool,
        streaming: true,
        agent_kind: non_empty(event.agent.as_deref()),
        tool_name: non_empty(event.name.as_deref()),
        tool_call_id: non_empty(event.tool_call_id.as_deref()),
        tool_state: Some(state),
        tool_started_at: Some(SystemTime::now()),
        tool_args: event.arguments.clone(),
        ..Default::default()
    });
}

fn apply_tool_result(event: &AgentStreamEvent, messages: &mut Vec<CopilotMessage>) {
    let result = event.result.clone().unwrap_or_default();
    let state = if event.is_error == Some(true) {
        ToolState::Error
    } else {
        ToolState::Ok
    };
    if let Some(index) = tool_index(event, messages) {
        // A duplicate result after a terminal result is ignored; a row that was
        // locally stopped still receives its first server result.
        let already_final = !messages[index].streaming
            && matches!(
                messages[index].tool_state,
                Some(ToolState::Ok) | Some(ToolState::Error)
            );
        if already_final {
            return;
        }
        messages[index].content = result;
        messages[index].truncated = false;
        messages[index].streaming = false;
        if messages[index].tool_state != Some(ToolState::Stopped) {
            messages[index].tool_state = Some(state);
        }
        messages[index].tool_ended_at = Some(SystemTime::now());
        if messages[index].tool_name.is_none() {
            if let Some(name) = event.name.as_deref().filter(|name| !name.is_empty()) {
                messages[index].tool_name = Some(name.to_string());
            }
        }
        return;
    }
    messages.push(CopilotMessage {
        id: Uuid::new_v4().to_string(),
        role: MessageRole::Tool,
        content: result,
        streaming: false,
        truncated: false,
        agent_kind: non_empty(event.agent.as_deref()),
        tool_name: non_empty(event.name.as_deref()),
        tool_call_id: non_empty(event.tool_call_id.as_deref()),
        tool_state: Some(state),
        tool_ended_at: Some(SystemTime::now()),
        ..Default::default()
    });
}

fn non_empty(value: Option<&str>) -> Option<String> {
    value
        .filter(|value| !value.is_empty())
        .map(|value| value.to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{Citation, QuestionOption};

    fn streaming_assistant() -> Vec<CopilotMessage> {
        vec![CopilotMessage {
            id: "assistant-1".into(),
            role: MessageRole::Assistant,
            streaming: true,
            ..Default::default()
        }]
    }

    fn event(event_type: &str) -> AgentStreamEvent {
        AgentStreamEvent::new(event_type)
    }

    #[test]
    fn delta_and_thinking_accumulate_into_streaming_assistant() {
        let mut messages = streaming_assistant();
        let mut approvals = Vec::new();
        let mut questions = Vec::new();

        let mut thinking = event("thinking");
        thinking.content = Some("先想".into());
        StreamAccumulator::apply(&thinking, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages[0].thinking, "先想");
        assert!(!messages[0].thinking_done);

        let mut delta = event("delta");
        delta.content = Some("你".into());
        StreamAccumulator::apply(&delta, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages[0].content, "你");
        assert!(messages[0].thinking_done);

        delta.content = Some("好".into());
        StreamAccumulator::apply(&delta, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages[0].content, "你好");

        // Empty delta is ignored.
        delta.content = Some(String::new());
        StreamAccumulator::apply(&delta, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages[0].content, "你好");
    }

    #[test]
    fn error_marks_failed_but_does_not_stop_stream() {
        let mut messages = streaming_assistant();
        let mut approvals = Vec::new();
        let mut questions = Vec::new();
        let err = event("error");
        StreamAccumulator::apply(&err, &mut messages, &mut approvals, &mut questions);
        assert!(messages[0].failed);
        assert!(messages[0].streaming);

        let mut delta = event("delta");
        delta.content = Some("后续".into());
        StreamAccumulator::apply(&delta, &mut messages, &mut approvals, &mut questions);
        let mut done = event("done");
        done.message_id = Some(99);
        done.finish_reason = Some("degraded".into());
        done.context_used_tokens = Some(120);
        done.context_total_tokens = Some(1000);
        StreamAccumulator::apply(&done, &mut messages, &mut approvals, &mut questions);
        assert!(!messages[0].streaming);
        assert!(messages[0].failed);
        assert_eq!(messages[0].content, "后续");
        assert_eq!(messages[0].server_id, Some(99));
        assert_eq!(messages[0].finish_reason.as_deref(), Some("degraded"));
        assert_eq!(messages[0].context_used_tokens, Some(120));
        assert_eq!(messages[0].context_total_tokens, Some(1000));
    }

    #[test]
    fn done_defaults_finish_reason_to_ok() {
        let mut messages = streaming_assistant();
        let mut approvals = Vec::new();
        let mut questions = Vec::new();
        StreamAccumulator::apply(&event("done"), &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages[0].finish_reason.as_deref(), Some("ok"));
        assert!(!messages[0].streaming);
        assert_eq!(messages[0].server_id, None);
    }

    #[test]
    fn citations_are_narrowed_and_merged_in_order() {
        let mut messages = streaming_assistant();
        messages[0].citations = vec![
            Citation {
                cite_no: 1,
                kind: "file".into(),
                name: "旧引用".into(),
                ..Default::default()
            },
            Citation {
                cite_no: 2,
                kind: "file".into(),
                name: "保留".into(),
                ..Default::default()
            },
        ];
        let mut approvals = Vec::new();
        let mut questions = Vec::new();
        let mut citations_event = event("citations");
        citations_event.citations = vec![
            Citation {
                cite_no: 1,
                kind: "statute".into(),
                name: "新引用".into(),
                ..Default::default()
            },
            Citation {
                cite_no: 3,
                kind: "unknown".into(),
                name: "第三条".into(),
                ..Default::default()
            },
            Citation {
                cite_no: 0,
                kind: "file".into(),
                name: "忽略".into(),
                ..Default::default()
            },
        ];
        StreamAccumulator::apply(&citations_event, &mut messages, &mut approvals, &mut questions);
        let numbers: Vec<i32> = messages[0].citations.iter().map(|c| c.cite_no).collect();
        assert_eq!(numbers, vec![1, 2, 3]);
        assert_eq!(messages[0].citations[0].name, "新引用");
        assert_eq!(messages[0].citations[2].kind, "file");
    }

    #[test]
    fn tool_call_then_result_updates_existing_row() {
        let mut messages = streaming_assistant();
        let mut approvals = Vec::new();
        let mut questions = Vec::new();

        let mut call = event("tool_call");
        call.tool_call_id = Some("call-1".into());
        call.name = Some("search".into());
        call.arguments = Some(json!({"query": "虚构"}));
        call.agent = Some("pi".into());
        StreamAccumulator::apply(&call, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages.len(), 2);
        let tool = messages.last().unwrap();
        assert_eq!(tool.role, MessageRole::Tool);
        assert!(tool.streaming);
        assert_eq!(tool.tool_state, Some(ToolState::Running));
        assert_eq!(tool.tool_name.as_deref(), Some("search"));
        assert_eq!(tool.tool_call_id.as_deref(), Some("call-1"));
        assert_eq!(tool.agent_kind.as_deref(), Some("pi"));
        assert_eq!(tool.tool_args, Some(json!({"query": "虚构"})));
        assert!(tool.tool_started_at.is_some());

        // Second tool_call with paused status updates the same row.
        let mut paused = event("tool_call");
        paused.tool_call_id = Some("call-1".into());
        paused.status = Some("paused".into());
        StreamAccumulator::apply(&paused, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages.len(), 2);
        assert_eq!(messages[1].tool_state, Some(ToolState::Paused));

        let mut result = event("tool_result");
        result.tool_call_id = Some("call-1".into());
        result.result = Some("工具结果".into());
        StreamAccumulator::apply(&result, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages.len(), 2);
        assert_eq!(messages[1].content, "工具结果");
        assert!(!messages[1].streaming);
        assert_eq!(messages[1].tool_state, Some(ToolState::Ok));
        assert!(messages[1].tool_ended_at.is_some());

        // Duplicate result after terminal state is ignored.
        let mut duplicate = event("tool_result");
        duplicate.tool_call_id = Some("call-1".into());
        duplicate.result = Some("不应覆盖".into());
        duplicate.is_error = Some(true);
        StreamAccumulator::apply(&duplicate, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages[1].content, "工具结果");
        assert_eq!(messages[1].tool_state, Some(ToolState::Ok));

        // Late tool_call after terminal state is ignored.
        let mut late_call = event("tool_call");
        late_call.tool_call_id = Some("call-1".into());
        late_call.name = Some("不应改名".into());
        StreamAccumulator::apply(&late_call, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages[1].tool_name.as_deref(), Some("search"));
    }

    #[test]
    fn tool_cancelled_marks_stopped_and_result_keeps_stopped() {
        let mut messages = streaming_assistant();
        let mut approvals = Vec::new();
        let mut questions = Vec::new();
        let mut call = event("tool_call");
        call.tool_call_id = Some("call-2".into());
        call.name = Some("bash".into());
        StreamAccumulator::apply(&call, &mut messages, &mut approvals, &mut questions);

        let mut cancelled = event("tool_cancelled");
        cancelled.tool_call_id = Some("call-2".into());
        StreamAccumulator::apply(&cancelled, &mut messages, &mut approvals, &mut questions);
        assert!(!messages[1].streaming);
        assert_eq!(messages[1].tool_state, Some(ToolState::Stopped));
        assert!(messages[1].tool_ended_at.is_some());

        let mut result = event("tool_result");
        result.tool_call_id = Some("call-2".into());
        result.result = Some("迟到结果".into());
        StreamAccumulator::apply(&result, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages[1].content, "迟到结果");
        assert_eq!(messages[1].tool_state, Some(ToolState::Stopped));
    }

    #[test]
    fn tool_result_without_prior_call_creates_row() {
        let mut messages = streaming_assistant();
        let mut approvals = Vec::new();
        let mut questions = Vec::new();
        let mut result = event("tool_result");
        result.tool_call_id = Some("call-x".into());
        result.name = Some("read_file".into());
        result.result = Some("错误信息".into());
        result.is_error = Some(true);
        StreamAccumulator::apply(&result, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages.len(), 2);
        let tool = messages.last().unwrap();
        assert_eq!(tool.role, MessageRole::Tool);
        assert_eq!(tool.content, "错误信息");
        assert!(!tool.streaming);
        assert_eq!(tool.tool_state, Some(ToolState::Error));
        assert_eq!(tool.tool_name.as_deref(), Some("read_file"));
        assert!(tool.tool_ended_at.is_some());
    }

    #[test]
    fn approval_request_is_deduplicated() {
        let mut messages = streaming_assistant();
        let mut approvals = Vec::new();
        let mut questions = Vec::new();
        let mut request = event("approval_request");
        request.approval_id = Some("ap-1".into());
        request.session_id = Some("s-1".into());
        request.tool_name = Some("bash".into());
        request.tool_args = Some(json!({"cmd": "ls"}));
        request.message = Some("需要审批".into());
        request.risk_level = Some("high".into());
        request.needs_second_confirmation = Some(true);
        request.agent = Some("pi".into());
        StreamAccumulator::apply(&request, &mut messages, &mut approvals, &mut questions);
        StreamAccumulator::apply(&request, &mut messages, &mut approvals, &mut questions);
        assert_eq!(approvals.len(), 1);
        let approval = &approvals[0];
        assert_eq!(approval.approval_id, "ap-1");
        assert_eq!(approval.session_id.as_deref(), Some("s-1"));
        assert_eq!(approval.tool_name, "bash");
        assert_eq!(approval.tool_args, json!({"cmd": "ls"}));
        assert_eq!(approval.message, "需要审批");
        assert_eq!(approval.risk_level.as_deref(), Some("high"));
        assert!(approval.needs_second_confirmation);
        assert_eq!(approval.agent.as_deref(), Some("pi"));
        assert!(!approval.waiter_dead);
    }

    #[test]
    fn question_request_is_deduplicated_and_requires_questions() {
        let mut messages = streaming_assistant();
        let mut approvals = Vec::new();
        let mut questions = Vec::new();
        let mut request = event("question_request");
        request.question_id = Some("q-1".into());
        request.session_id = Some("s-1".into());
        request.timeout_seconds = Some(45.0);
        request.agent = Some("pi".into());
        request.questions = vec![crate::models::QuestionSpec {
            id: "q-1-a".into(),
            question: "选择虚构选项？".into(),
            options: vec![QuestionOption {
                label: "甲".into(),
                description: None,
            }],
            allow_freeform: true,
            ..Default::default()
        }];
        StreamAccumulator::apply(&request, &mut messages, &mut approvals, &mut questions);
        StreamAccumulator::apply(&request, &mut messages, &mut approvals, &mut questions);
        assert_eq!(questions.len(), 1);
        assert_eq!(questions[0].question_id, "q-1");
        assert_eq!(questions[0].session_id, "s-1");
        assert_eq!(questions[0].timeout_seconds, Some(45.0));
        assert_eq!(questions[0].agent_kind.as_deref(), Some("pi"));
        assert_eq!(questions[0].questions.len(), 1);

        let mut empty = event("question_request");
        empty.question_id = Some("q-2".into());
        StreamAccumulator::apply(&empty, &mut messages, &mut approvals, &mut questions);
        assert_eq!(questions.len(), 1);
    }

    #[test]
    fn non_transcript_events_are_ignored() {
        let mut messages = streaming_assistant();
        let before = messages.clone();
        let mut approvals = Vec::new();
        let mut questions = Vec::new();
        for kind in ["usage", "meta", "activity", "compaction", "ui_action", "ui_snapshot_request", "unknown"] {
            StreamAccumulator::apply(&event(kind), &mut messages, &mut approvals, &mut questions);
        }
        assert_eq!(messages, before);
        assert!(approvals.is_empty());
        assert!(questions.is_empty());
    }

    #[test]
    fn usage_from_extracts_counts_only_for_usage_events() {
        let mut usage = event("usage");
        usage.output_tokens = Some(10);
        usage.input_tokens = Some(20);
        usage.cache_read_tokens = Some(3);
        assert_eq!(
            StreamAccumulator::usage_from(&usage),
            Some((10, 20, 3, 0))
        );
        let empty = event("usage");
        assert_eq!(StreamAccumulator::usage_from(&empty), None);
        let mut delta = event("delta");
        delta.output_tokens = Some(1);
        assert_eq!(StreamAccumulator::usage_from(&delta), None);
    }

    #[test]
    fn events_without_streaming_assistant_do_not_panic() {
        let mut messages: Vec<CopilotMessage> = vec![CopilotMessage {
            id: "done-assistant".into(),
            role: MessageRole::Assistant,
            streaming: false,
            content: "已完成".into(),
            ..Default::default()
        }];
        let mut approvals = Vec::new();
        let mut questions = Vec::new();
        let mut delta = event("delta");
        delta.content = Some("不应追加".into());
        StreamAccumulator::apply(&delta, &mut messages, &mut approvals, &mut questions);
        let mut done = event("done");
        done.message_id = Some(1);
        StreamAccumulator::apply(&done, &mut messages, &mut approvals, &mut questions);
        assert_eq!(messages[0].content, "已完成");
        assert_eq!(messages[0].server_id, None);
    }
}
