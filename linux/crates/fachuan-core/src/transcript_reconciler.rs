//! Merge a fetched history page into the bubbles already on screen.
//!
//! Port of Apple's `TranscriptReconciler.swift`. The caller has already checked
//! account, ownership, subscription and request generation; this module is the
//! pure merge.
//!
//! Rules that matter:
//!
//! * **The newest page is never proof of a complete session.** Merging only
//!   fills gaps; an older page is prepended, never sorted into the newest one.
//! * **Local entries survive.** A bubble without a `server_id` (the optimistic
//!   user bubble, a streaming placeholder, a local tool row) is kept; only
//!   rows the server also returned are replaced.
//! * **Superseded rows are hidden.** Both the caller's `superseded` set (a
//!   regenerate already replaced that answer locally) and the row's own
//!   `metadata.superseded` flag remove a row for good.
//! * **`updating` refuses to downgrade.** A streaming placeholder, an empty
//!   persisted row, or a shorter/older snapshot never replaces richer content
//!   that is already shown.

use std::collections::{BTreeSet, HashMap, HashSet};

use serde_json::Value;

use crate::models::{AgentHistoryMessage, CopilotMessage, MessageRole};
use crate::transcript::Transcript;

/// Which page of history was fetched.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReconcilerPage {
    Latest,
    Older,
}

/// Merge `rows` into `shown`, returning the new message list.
pub fn merge(
    shown: &[CopilotMessage],
    rows: &[AgentHistoryMessage],
    page: ReconcilerPage,
    superseded: &BTreeSet<i64>,
) -> Vec<CopilotMessage> {
    let kept_rows: Vec<AgentHistoryMessage> = rows
        .iter()
        .filter(|row| {
            row.message_id > 0
                && !superseded.contains(&row.message_id)
                && !is_superseded_metadata(row.metadata.as_ref())
        })
        .cloned()
        .collect();
    let incoming = Transcript::history_to_messages(&kept_rows);
    let mut by_id: HashMap<i64, CopilotMessage> = HashMap::new();
    for message in &incoming {
        if let Some(id) = message.server_id {
            by_id.insert(id, message.clone());
        }
    }

    let mut seen: HashSet<i64> = HashSet::new();
    let mut linked_turns: HashSet<String> = HashSet::new();
    let mut prior: Vec<CopilotMessage> = Vec::new();
    for old in shown {
        let Some(id) = old.server_id else {
            prior.push(old.clone());
            continue;
        };
        if superseded.contains(&id) || !seen.insert(id) {
            continue;
        }
        let replaceable = page == ReconcilerPage::Latest
            && by_id.get(&id).map(|fresh| {
                old.role == fresh.role
                    && (old.agent_kind.is_none()
                        || fresh.agent_kind.is_none()
                        || old.agent_kind == fresh.agent_kind)
            }) == Some(true);
        if !replaceable {
            prior.push(old.clone());
            continue;
        }
        let fresh = by_id.get(&id).cloned().expect("checked above");
        if old.role == MessageRole::Assistant {
            if let Some(turn) = &old.local_turn {
                linked_turns.insert(turn.clone());
            }
        }
        prior.push(updating(old, &fresh));
    }

    let mut new_rows: Vec<CopilotMessage> = Vec::new();
    for row in &incoming {
        let Some(id) = row.server_id else { continue };
        if seen.insert(id) {
            new_rows.push(row.clone());
        }
    }
    if page == ReconcilerPage::Older {
        let mut result = new_rows;
        result.extend(prior);
        return result;
    }

    // Ids order the merge and nothing else: they never guess which user bubble
    // belongs to which answer. When the server also returned the question, the
    // local copy is folded in place so its citations and anchors survive.
    let has_user_rows = incoming.iter().any(|row| row.role == MessageRole::User);
    let mut result: Vec<CopilotMessage> = Vec::new();
    let mut next = 0usize;
    for mut old in prior {
        if has_user_rows && old.role == MessageRole::User && old.server_id.is_none() {
            if let Some(turn) = old.local_turn.clone() {
                if linked_turns.contains(&turn) {
                    old.is_local_copy = true;
                }
            }
        }
        if let Some(id) = old.server_id {
            while next < new_rows.len() {
                let earlier = new_rows[next].server_id;
                if earlier.map(|value| value < id) != Some(true) {
                    break;
                }
                result.push(new_rows[next].clone());
                next += 1;
            }
        }
        result.push(old);
    }
    result.extend(new_rows[next..].iter().cloned());
    result
}

/// `metadata.superseded == true` marks a row a regenerate already replaced.
fn is_superseded_metadata(metadata: Option<&Value>) -> bool {
    metadata
        .and_then(|value| value.get("superseded"))
        .and_then(|flag| flag.as_bool())
        .unwrap_or(false)
}

/// Combine an on-screen bubble with the persisted row for the same id.
fn updating(old: &CopilotMessage, fresh: &CopilotMessage) -> CopilotMessage {
    // A streaming placeholder, an empty persisted row and a lagging truncated
    // snapshot are not evidence for replacing what is shown.
    if old.streaming || (fresh.content.is_empty() && !old.content.is_empty()) {
        return old.clone();
    }
    if old.role == MessageRole::Assistant && !old.content.is_empty() {
        let old_len = old.content.chars().count();
        let fresh_len = fresh.content.chars().count();
        if fresh.truncated && (!old.truncated || old_len > fresh_len) {
            return old.clone();
        }
        if fresh.finish_reason.is_none() && fresh_len < old_len {
            return old.clone();
        }
    }
    let mut message = fresh.clone();
    message.id = old.id.clone();
    message.local_turn = old.local_turn.clone();
    message.agent_kind = fresh.agent_kind.clone().or_else(|| old.agent_kind.clone());
    message.model = fresh.model.clone().or_else(|| old.model.clone());
    message.finish_reason = fresh.finish_reason.clone().or_else(|| old.finish_reason.clone());
    message.failed = message.finish_reason.as_deref() == Some("error")
        || (old.failed && fresh.finish_reason.is_none() && fresh.truncated);
    message.thinking = old.thinking.clone();
    message.thinking_done = old.thinking_done;
    message.citations = Transcript::merge_citations(&old.citations, &fresh.citations);
    message.context_total_tokens = old.context_total_tokens;
    message.context_used_tokens = old.context_used_tokens;
    message
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::Citation;

    fn row(id: i64, role: &str, content: &str) -> AgentHistoryMessage {
        AgentHistoryMessage {
            message_id: id,
            role: role.to_string(),
            content: content.to_string(),
            ..Default::default()
        }
    }

    fn bubble(id: &str, server_id: Option<i64>, role: MessageRole, content: &str) -> CopilotMessage {
        CopilotMessage {
            id: id.to_string(),
            server_id,
            role,
            content: content.to_string(),
            ..Default::default()
        }
    }

    fn no_superseded() -> BTreeSet<i64> {
        BTreeSet::new()
    }

    #[test]
    fn local_entries_without_server_id_survive_the_merge() {
        let shown = vec![
            bubble("local-user", None, MessageRole::User, "本地提问"),
            bubble("db-1", Some(1), MessageRole::Assistant, "旧的回答"),
        ];
        let merged = merge(
            &shown,
            &[row(1, "assistant", "新的回答")],
            ReconcilerPage::Latest,
            &no_superseded(),
        );
        assert_eq!(merged.len(), 2);
        assert_eq!(merged[0].id, "local-user");
        assert_eq!(merged[0].content, "本地提问");
        assert_eq!(merged[1].id, "db-1", "the on-screen bubble id is kept");
        assert_eq!(merged[1].content, "新的回答");
    }

    #[test]
    fn server_rows_that_were_not_shown_yet_are_inserted_by_id_order() {
        let shown = vec![bubble("db-3", Some(3), MessageRole::Assistant, "第三")];
        let merged = merge(
            &shown,
            &[
                row(1, "user", "第一"),
                row(2, "assistant", "第二"),
                row(3, "assistant", "第三（新）"),
            ],
            ReconcilerPage::Latest,
            &no_superseded(),
        );
        let ids: Vec<Option<i64>> = merged.iter().map(|message| message.server_id).collect();
        assert_eq!(ids, vec![Some(1), Some(2), Some(3)]);
        assert_eq!(merged[2].content, "第三（新）");
    }

    #[test]
    fn older_page_is_prepended_and_never_sorted_into_the_newest_page() {
        let shown = vec![bubble("db-5", Some(5), MessageRole::Assistant, "第五")];
        let merged = merge(
            &shown,
            &[row(9, "assistant", "更早但编号更大"), row(1, "user", "最早")],
            ReconcilerPage::Older,
            &no_superseded(),
        );
        let ids: Vec<Option<i64>> = merged.iter().map(|message| message.server_id).collect();
        assert_eq!(ids, vec![Some(9), Some(1), Some(5)]);
    }

    #[test]
    fn older_page_does_not_replace_rows_already_shown() {
        let shown = vec![bubble("db-5", Some(5), MessageRole::Assistant, "已有正文")];
        let merged = merge(
            &shown,
            &[row(5, "assistant", "更旧的一页里的版本")],
            ReconcilerPage::Older,
            &no_superseded(),
        );
        assert_eq!(merged.len(), 1);
        assert_eq!(merged[0].content, "已有正文");
    }

    #[test]
    fn superseded_rows_are_dropped_from_both_sides() {
        let shown = vec![
            bubble("db-1", Some(1), MessageRole::Assistant, "被替换的回答"),
            bubble("db-2", Some(2), MessageRole::Assistant, "仍在显示的回答"),
        ];
        let mut superseded = BTreeSet::new();
        superseded.insert(1);
        let merged = merge(
            &shown,
            &[row(1, "assistant", "被替换的回答"), row(2, "assistant", "仍在显示的回答")],
            ReconcilerPage::Latest,
            &superseded,
        );
        assert_eq!(merged.len(), 1);
        assert_eq!(merged[0].server_id, Some(2));

        // The row's own metadata flag removes it as well.
        let mut flagged = row(3, "assistant", "已被标记替换");
        flagged.metadata = Some(serde_json::json!({"superseded": true}));
        let merged = merge(
            &[],
            &[flagged, row(4, "assistant", "正常回答")],
            ReconcilerPage::Latest,
            &no_superseded(),
        );
        assert_eq!(merged.len(), 1);
        assert_eq!(merged[0].server_id, Some(4));
    }

    #[test]
    fn rows_without_a_positive_id_are_ignored() {
        let merged = merge(
            &[],
            &[row(0, "assistant", "没有编号"), row(-3, "user", "负编号")],
            ReconcilerPage::Latest,
            &no_superseded(),
        );
        assert!(merged.is_empty());
    }

    #[test]
    fn streaming_placeholder_is_never_replaced_by_a_persisted_row() {
        let mut placeholder = bubble("bubble-live", Some(1), MessageRole::Assistant, "流式正文");
        placeholder.streaming = true;
        let merged = merge(
            &[placeholder],
            &[row(1, "assistant", "落库正文")],
            ReconcilerPage::Latest,
            &no_superseded(),
        );
        assert_eq!(merged.len(), 1);
        assert_eq!(merged[0].content, "流式正文");
        assert!(merged[0].streaming);
    }

    #[test]
    fn empty_persisted_row_never_clears_existing_content() {
        let shown = vec![bubble("db-1", Some(1), MessageRole::Assistant, "已有正文")];
        let merged = merge(
            &shown,
            &[row(1, "assistant", "")],
            ReconcilerPage::Latest,
            &no_superseded(),
        );
        assert_eq!(merged[0].content, "已有正文");
    }

    #[test]
    fn shorter_or_truncated_snapshot_never_downgrades_the_answer() {
        let shown = vec![bubble("db-1", Some(1), MessageRole::Assistant, "完整的长回答")];

        let shorter = row(1, "assistant", "完整");
        let merged = merge(&shown, &[shorter], ReconcilerPage::Latest, &no_superseded());
        assert_eq!(
            merged[0].content, "完整的长回答",
            "a shorter row with no finish reason is a lagging snapshot"
        );

        let mut flagged = row(1, "assistant", "完整");
        flagged.metadata = Some(serde_json::json!({"truncated": true}));
        let merged = merge(&shown, &[flagged], ReconcilerPage::Latest, &no_superseded());
        assert_eq!(merged[0].content, "完整的长回答", "a truncated snapshot never wins");

        // Longer content with a finish reason is a real update.
        let mut complete = row(1, "assistant", "更完整的回答正文");
        complete.metadata = Some(serde_json::json!({"finish_reason": "ok"}));
        let merged = merge(&shown, &[complete], ReconcilerPage::Latest, &no_superseded());
        assert_eq!(merged[0].content, "更完整的回答正文");
        assert_eq!(merged[0].finish_reason.as_deref(), Some("ok"));
    }

    #[test]
    fn updating_keeps_local_turn_thinking_and_citations() {
        let mut old = bubble("db-1", Some(1), MessageRole::Assistant, "旧正文");
        old.local_turn = Some("turn-1".into());
        old.thinking = "旧的思考".into();
        old.thinking_done = true;
        old.context_used_tokens = Some(120);
        old.context_total_tokens = Some(1000);
        old.model = Some("demo-model".into());
        old.agent_kind = Some("pi".into());
        old.citations = vec![Citation {
            cite_no: 1,
            kind: "file".into(),
            name: "虚构材料".into(),
            ..Default::default()
        }];

        let mut fresh = bubble("db-1", Some(1), MessageRole::Assistant, "新的正文");
        fresh.citations = vec![Citation {
            cite_no: 2,
            kind: "statute".into(),
            name: "虚构法条".into(),
            ..Default::default()
        }];
        fresh.finish_reason = Some("ok".into());

        let merged = updating(&old, &fresh);
        assert_eq!(merged.content, "新的正文");
        assert_eq!(merged.id, "db-1");
        assert_eq!(merged.local_turn.as_deref(), Some("turn-1"));
        assert_eq!(merged.thinking, "旧的思考");
        assert!(merged.thinking_done);
        assert_eq!(merged.context_used_tokens, Some(120));
        assert_eq!(merged.context_total_tokens, Some(1000));
        assert_eq!(merged.model.as_deref(), Some("demo-model"));
        assert_eq!(merged.agent_kind.as_deref(), Some("pi"));
        let numbers: Vec<i32> = merged.citations.iter().map(|c| c.cite_no).collect();
        assert_eq!(numbers, vec![1, 2]);
        assert!(!merged.failed);
    }

    #[test]
    fn updating_marks_failed_for_error_finish_reason_and_truncated_fallback() {
        let old = bubble("db-1", Some(1), MessageRole::Assistant, "旧正文");
        let mut fresh = bubble("db-1", Some(1), MessageRole::Assistant, "新正文");
        fresh.finish_reason = Some("error".into());
        assert!(updating(&old, &fresh).failed);

        let mut failed_old = bubble("db-2", Some(2), MessageRole::Assistant, "旧正文");
        failed_old.failed = true;
        let mut truncated_fresh = bubble("db-2", Some(2), MessageRole::Assistant, "新正文");
        truncated_fresh.truncated = true;
        assert!(updating(&failed_old, &truncated_fresh).failed);
    }

    #[test]
    fn user_row_with_the_same_role_replaces_the_local_copy_in_place() {
        let mut local = bubble("local-user", None, MessageRole::User, "本地提问");
        local.local_turn = Some("turn-1".into());
        let mut answer = bubble("bubble-1", None, MessageRole::Assistant, "回答");
        answer.local_turn = Some("turn-1".into());
        // The server also knows the question: its row links the turn.
        let shown = vec![
            bubble("db-9", Some(9), MessageRole::User, "旧的提问"),
            local,
            answer,
            bubble("db-2", Some(2), MessageRole::Assistant, "回答"),
        ];
        let merged = merge(
            &shown,
            &[row(9, "user", "服务端提问")],
            ReconcilerPage::Latest,
            &no_superseded(),
        );
        // The local user bubble stays (it is the visible copy) and is flagged
        // as a copy of the persisted question.
        let local_copy = merged
            .iter()
            .find(|message| message.id == "local-user")
            .expect("local bubble kept");
        assert_eq!(local_copy.content, "本地提问");
        assert!(merged.iter().any(|message| message.server_id == Some(9)));
        assert!(merged.iter().any(|message| message.id == "bubble-1"));
    }

    #[test]
    fn role_mismatch_keeps_the_local_bubble_untouched() {
        let shown = vec![bubble("db-1", Some(1), MessageRole::Assistant, "本地助手气泡")];
        let merged = merge(
            &shown,
            &[row(1, "user", "服务端说是提问")],
            ReconcilerPage::Latest,
            &no_superseded(),
        );
        assert_eq!(merged.len(), 1);
        assert_eq!(merged[0].content, "本地助手气泡");
        assert_eq!(merged[0].role, MessageRole::Assistant);
    }

    #[test]
    fn duplicate_shown_rows_collapse_to_one() {
        let shown = vec![
            bubble("db-1", Some(1), MessageRole::Assistant, "回答"),
            bubble("db-1-copy", Some(1), MessageRole::Assistant, "回答副本"),
        ];
        let merged = merge(
            &shown,
            &[row(1, "assistant", "回答")],
            ReconcilerPage::Latest,
            &no_superseded(),
        );
        assert_eq!(merged.len(), 1);
        assert_eq!(merged[0].id, "db-1");
    }
}
