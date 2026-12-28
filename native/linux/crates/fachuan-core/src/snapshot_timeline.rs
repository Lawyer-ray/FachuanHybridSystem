//! Version timeline & restore state machine for document snapshots.
//!
//! Port of Apple's `SnapshotTimelineModel.swift`. The timeline carries metadata
//! only (never document bodies); comparison is paragraph-level, never a full-text
//! diff; restore depends only on snapshot existence plus concurrency protection
//! and never reads or mutates any withdraw/accept decision.

use serde::{Deserialize, Serialize};

// MARK: - Snapshot metadata

/// Metadata of one snapshot; the body is fetched separately. Metadata only.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SnapshotMetadata {
    #[serde(default)]
    pub seq: i64,
    #[serde(default)]
    pub sha256: String,
    #[serde(default)]
    pub size: i64,
    #[serde(default)]
    pub reason: String,
    #[serde(default, alias = "actorKind")]
    pub actor_kind: String,
    #[serde(default, alias = "actorID", alias = "actorId")]
    pub actor_id: Option<i64>,
    #[serde(default, alias = "createdAt")]
    pub created_at: String,
}

impl SnapshotMetadata {
    pub fn new(seq: i64, sha256: &str) -> Self {
        Self {
            seq,
            sha256: sha256.to_string(),
            size: 0,
            reason: String::new(),
            actor_kind: String::new(),
            actor_id: None,
            created_at: String::new(),
        }
    }

    pub fn id(&self) -> i64 {
        self.seq
    }

    pub fn is_metadata_only(&self) -> bool {
        true
    }

    /// First 12 characters of the digest (matching `String(sha256.prefix(12))`).
    pub fn short_sha(&self) -> String {
        self.sha256.chars().take(12).collect()
    }

    pub fn summary_text(&self) -> String {
        let mut parts = vec![format!("v{}", self.seq)];
        if !self.reason.is_empty() {
            parts.push(self.reason.clone());
        }
        if !self.actor_kind.is_empty() {
            parts.push(match self.actor_id {
                Some(id) => format!("{} #{}", self.actor_kind, id),
                None => self.actor_kind.clone(),
            });
        }
        if self.size > 0 {
            parts.push(format!("{} 字节", self.size));
        }
        let short = self.short_sha();
        if !short.is_empty() {
            parts.push(short);
        }
        parts.join(" · ")
    }
}

// MARK: - Paragraph-level comparison

/// Comparison against a historical version is paragraph-level only.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SnapshotCompare {
    #[serde(default)]
    pub found: bool,
    #[serde(default)]
    pub reason: String,
    #[serde(default)]
    pub seq: i64,
    #[serde(default, alias = "totalParagraphs")]
    pub total_paragraphs: i64,
    #[serde(default, alias = "changedParagraphs")]
    pub changed_paragraphs: i64,
    #[serde(default = "default_true")]
    pub unchanged: bool,
    #[serde(default, alias = "changedIndices")]
    pub changed_indices: Vec<i64>,
    #[serde(default, alias = "oldSha256", alias = "oldSHA256", alias = "old_sha256")]
    pub old_sha256: String,
}

fn default_true() -> bool {
    true
}

impl Default for SnapshotCompare {
    fn default() -> Self {
        Self {
            found: false,
            reason: String::new(),
            seq: 0,
            total_paragraphs: 0,
            changed_paragraphs: 0,
            unchanged: true,
            changed_indices: Vec::new(),
            old_sha256: String::new(),
        }
    }
}

impl SnapshotCompare {
    pub fn found(seq: i64, total_paragraphs: i64, changed_paragraphs: i64) -> Self {
        Self {
            found: true,
            seq,
            total_paragraphs,
            changed_paragraphs,
            unchanged: changed_paragraphs == 0,
            ..Self::default()
        }
    }

    pub fn is_paragraph_level_only(&self) -> bool {
        true
    }

    pub fn summary_text(&self) -> String {
        if !self.found {
            let trimmed = self.reason.trim();
            return if trimmed.is_empty() {
                "无法对照历史版本。".to_string()
            } else {
                format!("无法对照：{trimmed}")
            };
        }
        if self.unchanged || self.changed_paragraphs == 0 {
            return format!(
                "段落级对照：v{} 共 {} 段，无段落改动。",
                self.seq, self.total_paragraphs
            );
        }
        format!(
            "段落级对照：v{} 共 {} 段，{} 段有改动。",
            self.seq, self.total_paragraphs, self.changed_paragraphs
        )
    }
}

// MARK: - Restore receipt & plan

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SnapshotRestoreReceipt {
    #[serde(default)]
    pub restored: bool,
    #[serde(default)]
    pub reason: String,
    #[serde(default)]
    pub seq: i64,
    #[serde(default)]
    pub sha256: String,
    /// Snapshot number of the content right before the rollback; restoring it undoes the rollback.
    #[serde(default, alias = "previousSeq")]
    pub previous_seq: i64,
}

impl Default for SnapshotRestoreReceipt {
    fn default() -> Self {
        Self {
            restored: false,
            reason: String::new(),
            seq: 0,
            sha256: String::new(),
            previous_seq: 0,
        }
    }
}

impl SnapshotRestoreReceipt {
    pub fn new(restored: bool, reason: &str, seq: i64, sha256: &str, previous_seq: i64) -> Self {
        Self {
            restored,
            reason: reason.to_string(),
            seq,
            sha256: sha256.to_string(),
            previous_seq,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SnapshotRestorePlan {
    Ready { seq: i64 },
    ReadOnly { reason: String },
    Unavailable { reason: String },
}

impl SnapshotRestorePlan {
    pub fn can_restore(&self) -> bool {
        matches!(self, Self::Ready { .. })
    }

    pub fn seq(&self) -> Option<i64> {
        match self {
            Self::Ready { seq } => Some(*seq),
            _ => None,
        }
    }

    pub fn message(&self) -> String {
        match self {
            Self::Ready { seq } => format!("可恢复到 v{seq}。"),
            Self::ReadOnly { reason } | Self::Unavailable { reason } => reason.clone(),
        }
    }
}

// MARK: - Timeline state machine

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SnapshotTimelineModel {
    pub snapshots: Vec<SnapshotMetadata>,
    pub current_seq: Option<i64>,
    /// `previous_seq` left by a successful restore; directly reusable as the next restore target.
    pub recovery_seq: Option<i64>,
    pub selected_seq: Option<i64>,
    pub compare: Option<SnapshotCompare>,
    pub last_restore: Option<SnapshotRestoreReceipt>,
}

impl Default for SnapshotTimelineModel {
    fn default() -> Self {
        Self::new(Vec::new())
    }
}

impl SnapshotTimelineModel {
    pub fn new(snapshots: Vec<SnapshotMetadata>) -> Self {
        let mut sorted = snapshots;
        sorted.sort_by(|lhs, rhs| rhs.seq.cmp(&lhs.seq));
        let current_seq = sorted.iter().map(|item| item.seq).max();
        Self {
            snapshots: sorted,
            current_seq,
            recovery_seq: None,
            selected_seq: None,
            compare: None,
            last_restore: None,
        }
    }

    pub fn with_state(
        snapshots: Vec<SnapshotMetadata>,
        current_seq: Option<i64>,
        recovery_seq: Option<i64>,
        selected_seq: Option<i64>,
        compare: Option<SnapshotCompare>,
        last_restore: Option<SnapshotRestoreReceipt>,
    ) -> Self {
        let mut sorted = snapshots;
        sorted.sort_by(|lhs, rhs| rhs.seq.cmp(&lhs.seq));
        let newest = sorted.iter().map(|item| item.seq).max();
        Self {
            snapshots: sorted,
            current_seq: current_seq.or(newest),
            recovery_seq,
            selected_seq,
            compare,
            last_restore,
        }
    }

    pub fn is_metadata_only(&self) -> bool {
        true
    }

    pub fn newest_seq(&self) -> Option<i64> {
        self.snapshots.iter().map(|item| item.seq).max()
    }

    /// Restore depends only on existence plus concurrency protection.
    pub fn restore_depends_on_withdraw_decision(&self) -> bool {
        false
    }

    pub fn snapshot(&self, seq: i64) -> Option<&SnapshotMetadata> {
        self.snapshots.iter().find(|item| item.seq == seq)
    }

    pub fn is_read_only(&self, concurrency_protected: bool) -> bool {
        !concurrency_protected
    }

    pub fn restore_plan(&self, seq: i64, concurrency_protected: bool) -> SnapshotRestorePlan {
        if !concurrency_protected {
            return SnapshotRestorePlan::ReadOnly {
                reason: "缺少并发保护：版本时间线保持只读，不能恢复。".to_string(),
            };
        }
        if seq <= 0 {
            return SnapshotRestorePlan::Unavailable {
                reason: "版本号无效。".to_string(),
            };
        }
        let exists = self.snapshots.iter().any(|item| item.seq == seq) || self.recovery_seq == Some(seq);
        if !exists {
            return SnapshotRestorePlan::Unavailable {
                reason: format!("找不到第 {seq} 版快照。"),
            };
        }
        SnapshotRestorePlan::Ready { seq }
    }

    pub fn recovery_restore_plan(&self, concurrency_protected: bool) -> SnapshotRestorePlan {
        match self.recovery_seq.filter(|seq| *seq > 0) {
            Some(recovery_seq) => self.restore_plan(recovery_seq, concurrency_protected),
            None => SnapshotRestorePlan::Unavailable {
                reason: "没有可撤销恢复的 previous_seq。".to_string(),
            },
        }
    }

    pub fn selecting(&self, seq: Option<i64>) -> Self {
        let mut next = self.clone();
        next.selected_seq = seq.and_then(|value| self.snapshot(value)).map(|item| item.seq);
        next
    }

    pub fn applying(&self, compare: SnapshotCompare) -> Self {
        let mut next = self.clone();
        next.compare = Some(compare);
        next
    }

    /// A failed restore leaves document and timeline untouched; a successful one points
    /// `current_seq` at the target and exposes `previous_seq` as the next recovery target.
    pub fn applying_restore_receipt(&self, receipt: &SnapshotRestoreReceipt) -> Self {
        let mut next = self.clone();
        next.last_restore = Some(receipt.clone());
        if !receipt.restored || receipt.seq <= 0 {
            return next;
        }
        next.current_seq = Some(receipt.seq);
        next.recovery_seq = if receipt.previous_seq > 0 {
            Some(receipt.previous_seq)
        } else {
            None
        };
        next
    }

    /// Merge a refreshed snapshot list (shared by write-back and manual refresh).
    ///
    /// 1. `current_seq` advances to the new newest only when it was following the old newest
    ///    and the server returned a larger seq; a restored old `current_seq` is never pushed.
    /// 2. `selected_seq` follows the new current only when the user had not hand-picked an old
    ///    version (nil or pointing at the old current); a hand-picked old version is kept.
    /// 3. A selection missing from the new list is cleared; a changed selection drops the old
    ///    comparison so summaries can never mismatch.
    pub fn applying_reload(&self, items: Vec<SnapshotMetadata>) -> Self {
        let old_newest = self.newest_seq();
        let old_current = self.current_seq;
        let old_selected = self.selected_seq;
        if items.is_empty() {
            return Self {
                snapshots: Vec::new(),
                current_seq: None,
                recovery_seq: self.recovery_seq,
                selected_seq: None,
                compare: self.compare.clone(),
                last_restore: self.last_restore.clone(),
            };
        }
        let mut next = Self::with_state(
            items,
            old_current,
            self.recovery_seq,
            old_selected,
            self.compare.clone(),
            self.last_restore.clone(),
        );
        if let (Some(old_newest), Some(new_newest)) = (old_newest, next.newest_seq()) {
            if old_current == Some(old_newest) && new_newest > old_newest {
                next.current_seq = Some(new_newest);
                if old_selected.is_none() || old_selected == Some(old_newest) {
                    next.selected_seq = Some(new_newest);
                }
            }
        }
        if let Some(selected) = next.selected_seq {
            if next.snapshot(selected).is_none() {
                next.selected_seq = None;
            }
        }
        if next.selected_seq != old_selected {
            next.compare = None;
        }
        next
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn meta(seq: i64, sha: &str) -> SnapshotMetadata {
        SnapshotMetadata::new(seq, sha)
    }

    fn make_timeline(seqs: &[i64]) -> SnapshotTimelineModel {
        SnapshotTimelineModel::new(
            seqs.iter()
                .map(|seq| meta(*seq, &format!("sha-{seq}")))
                .collect(),
        )
    }

    #[test]
    fn metadata_decodes_snake_case_without_carrying_document_body() {
        let json = r#"{
            "seq": 3,
            "sha256": "abcdef1234567890abcdef",
            "size": 2048,
            "reason": "ai_rewrite",
            "actor_kind": "ai",
            "actor_id": 9,
            "created_at": "2026-12-20T10:00:00Z",
            "content": "正文不应该进入时间线"
        }"#;
        let snapshot: SnapshotMetadata = serde_json::from_str(json).expect("decode");
        assert_eq!(snapshot.seq, 3);
        assert_eq!(snapshot.short_sha(), "abcdef123456");
        assert_eq!(snapshot.actor_kind, "ai");
        assert_eq!(snapshot.actor_id, Some(9));
        assert_eq!(snapshot.created_at, "2026-12-20T10:00:00Z");
        assert!(snapshot.is_metadata_only());
        let summary = snapshot.summary_text();
        assert!(summary.contains("v3"));
        assert!(summary.contains("ai_rewrite"));
        assert!(summary.contains("2048 字节"));
        assert!(!summary.contains("正文不应该进入时间线"));

        let timeline = SnapshotTimelineModel::new(vec![snapshot]);
        assert!(timeline.is_metadata_only());
        assert_eq!(timeline.newest_seq(), Some(3));
        assert_eq!(timeline.current_seq, Some(3));
    }

    #[test]
    fn compare_is_paragraph_level_summary_not_full_text_diff() {
        let json = r#"{
            "found": true,
            "seq": 2,
            "total_paragraphs": 12,
            "changed_paragraphs": 2,
            "unchanged": false,
            "changed_indices": [1, 4],
            "old_sha256": "aaaa"
        }"#;
        let compare: SnapshotCompare = serde_json::from_str(json).expect("decode");
        assert!(compare.found);
        assert!(compare.is_paragraph_level_only());
        assert_eq!(compare.changed_indices, vec![1, 4]);
        assert_eq!(compare.total_paragraphs, 12);
        assert_eq!(compare.changed_paragraphs, 2);
        assert!(!compare.unchanged);
        assert_eq!(compare.old_sha256, "aaaa");
        let summary = compare.summary_text();
        assert!(summary.contains("段落级对照"));
        assert!(!summary.contains("全文"));
        assert!(summary.contains("12"));
        assert!(summary.contains("2"));

        let missing = SnapshotCompare {
            found: false,
            reason: "快照不存在".to_string(),
            ..SnapshotCompare::default()
        };
        let missing_summary = missing.summary_text();
        assert!(missing_summary.contains("无法对照"));
        assert!(missing_summary.contains("快照不存在"));

        let unchanged = SnapshotCompare::found(2, 4, 0);
        assert!(unchanged.summary_text().contains("无段落改动"));
    }

    #[test]
    fn missing_concurrency_protection_keeps_timeline_read_only() {
        let timeline = make_timeline(&[3, 2, 1]);
        assert_eq!(timeline.snapshots.iter().map(|m| m.seq).collect::<Vec<_>>(), vec![3, 2, 1]);
        assert!(timeline.is_read_only(false));
        assert!(!timeline.is_read_only(true));

        let blocked = timeline.restore_plan(2, false);
        assert!(!blocked.can_restore());
        assert_eq!(
            blocked,
            SnapshotRestorePlan::ReadOnly {
                reason: "缺少并发保护：版本时间线保持只读，不能恢复。".to_string()
            }
        );
        assert_eq!(
            timeline.restore_plan(2, true),
            SnapshotRestorePlan::Ready { seq: 2 }
        );
        assert_eq!(
            timeline.restore_plan(99, true),
            SnapshotRestorePlan::Unavailable {
                reason: "找不到第 99 版快照。".to_string()
            }
        );
        assert_eq!(
            timeline.restore_plan(0, true),
            SnapshotRestorePlan::Unavailable {
                reason: "版本号无效。".to_string()
            }
        );
    }

    #[test]
    fn restore_receipt_decodes_snake_case_and_tracks_previous_seq() {
        let json = r#"{"restored":true,"reason":"","seq":2,"sha256":"bbbb","previous_seq":4}"#;
        let receipt: SnapshotRestoreReceipt = serde_json::from_str(json).expect("decode");
        assert!(receipt.restored);
        assert_eq!(receipt.seq, 2);
        assert_eq!(receipt.sha256, "bbbb");
        assert_eq!(receipt.previous_seq, 4);

        let timeline = make_timeline(&[3, 2]);
        let updated = timeline.applying_restore_receipt(&receipt);
        assert_eq!(updated.current_seq, Some(2));
        assert_eq!(updated.recovery_seq, Some(4));
        assert_eq!(updated.last_restore, Some(receipt.clone()));
        assert_eq!(
            updated.recovery_restore_plan(true),
            SnapshotRestorePlan::Ready { seq: 4 }
        );
        assert!(!updated.recovery_restore_plan(false).can_restore());
        assert_eq!(
            SnapshotRestorePlan::Ready { seq: 4 }.message(),
            "可恢复到 v4。"
        );
    }

    #[test]
    fn failed_restore_keeps_document_timeline_and_recovery() {
        let timeline = SnapshotTimelineModel::with_state(
            vec![meta(3, "ccc"), meta(2, "bbb"), meta(1, "aaa")],
            Some(3),
            Some(4),
            None,
            None,
            None,
        );
        let failed = SnapshotRestoreReceipt::new(false, "文件已被他人修改", 0, "", 0);
        let after_failure = timeline.applying_restore_receipt(&failed);
        assert_eq!(after_failure.current_seq, Some(3));
        assert_eq!(after_failure.snapshots, timeline.snapshots);
        assert_eq!(after_failure.recovery_seq, Some(4));
        assert_eq!(after_failure.last_restore, Some(failed));
        assert!(after_failure.restore_plan(3, true).can_restore());

        let malformed = SnapshotRestoreReceipt::new(true, "", 0, "", 9);
        let after_malformed = timeline.applying_restore_receipt(&malformed);
        assert_eq!(after_malformed.current_seq, Some(3));
        assert_eq!(after_malformed.recovery_seq, Some(4));

        let no_recovery = make_timeline(&[3]);
        assert_eq!(
            no_recovery.recovery_restore_plan(true),
            SnapshotRestorePlan::Unavailable {
                reason: "没有可撤销恢复的 previous_seq。".to_string()
            }
        );
        assert!(!no_recovery.restore_depends_on_withdraw_decision());
    }

    #[test]
    fn reload_auto_selects_new_current_when_following_latest() {
        let timeline = make_timeline(&[3, 2]);
        let reloaded = timeline.applying_reload(vec![meta(4, "ddd"), meta(3, "ccc"), meta(2, "bbb")]);
        assert_eq!(reloaded.current_seq, Some(4));
        assert_eq!(reloaded.selected_seq, Some(4));
        assert!(reloaded.compare.is_none());

        // First load from empty fills the timeline without auto-selecting.
        let loaded = SnapshotTimelineModel::default().applying_reload(vec![meta(1, "aaa")]);
        assert_eq!(loaded.current_seq, Some(1));
        assert_eq!(loaded.selected_seq, None);
        assert_eq!(loaded.applying_reload(vec![]).current_seq, None);
    }

    #[test]
    fn reload_keeps_user_selected_old_version_and_drops_stale_compare() {
        let selected_old = SnapshotTimelineModel::with_state(
            vec![meta(3, "ccc"), meta(2, "bbb")],
            None,
            None,
            Some(2),
            Some(SnapshotCompare::found(2, 4, 1)),
            None,
        );
        let reloaded = selected_old.applying_reload(vec![meta(4, "ddd"), meta(3, "ccc"), meta(2, "bbb")]);
        assert_eq!(reloaded.current_seq, Some(4));
        assert_eq!(reloaded.selected_seq, Some(2));
        assert_eq!(reloaded.compare.as_ref().map(|c| c.seq), Some(2));

        let selected_current = SnapshotTimelineModel::with_state(
            vec![meta(3, "ccc"), meta(2, "bbb")],
            None,
            None,
            Some(3),
            Some(SnapshotCompare::found(3, 4, 1)),
            None,
        );
        let moved = selected_current.applying_reload(vec![meta(4, "ddd"), meta(3, "ccc"), meta(2, "bbb")]);
        assert_eq!(moved.selected_seq, Some(4));
        assert!(moved.compare.is_none());

        // A selection that vanished from the refreshed list is cleared.
        let dropped = selected_old.applying_reload(vec![meta(4, "ddd"), meta(3, "ccc")]);
        assert_eq!(dropped.selected_seq, None);
        assert!(dropped.compare.is_none());
    }

    #[test]
    fn reload_never_overrides_restored_current_seq() {
        let restored = SnapshotTimelineModel::with_state(
            vec![meta(4, "ddd"), meta(3, "ccc"), meta(2, "bbb")],
            Some(2),
            Some(4),
            None,
            None,
            None,
        );
        let reloaded =
            restored.applying_reload(vec![meta(5, "eee"), meta(4, "ddd"), meta(3, "ccc"), meta(2, "bbb")]);
        assert_eq!(reloaded.current_seq, Some(2));
        assert_eq!(reloaded.recovery_seq, Some(4));
        assert_eq!(reloaded.selected_seq, None);
    }

    #[test]
    fn selecting_only_accepts_existing_snapshots() {
        let timeline = make_timeline(&[3, 2]);
        assert_eq!(timeline.selecting(Some(2)).selected_seq, Some(2));
        assert_eq!(timeline.selecting(Some(99)).selected_seq, None);
        assert_eq!(timeline.selecting(None).selected_seq, None);
    }
}
