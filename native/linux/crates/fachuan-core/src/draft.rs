//! Composer draft identity and the immutable send snapshot.
//!
//! Port of Apple's `ComposerDraft.swift` + `OutgoingBuilder.swift`'s data
//! types. The identity chain is the whole point of this module:
//!
//! `AccountNamespace` → `DraftKey` (one destination inside one account) →
//! `SelectionEpoch` (one *selection* of that destination, renewed on switch or
//! re-login) → `DraftOwner` (epoch + one editor instance).
//!
//! A queued edit/attachment/mention is only accepted when its `DraftOwner`
//! still matches the live editor, so a late callback from a previous selection
//! or account can never write into the draft the user is looking at now.

use serde::{Deserialize, Serialize};

use crate::draft_storage::AccountNamespace;
use crate::mention::MentionCandidate;
use crate::models::{AgentSpec, ScopeKind, SelectionQuote, SessionScope};

/// Where a draft will be sent: an existing session, or a not-yet-created one.
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
#[serde(tag = "destination", content = "id", rename_all = "lowercase")]
pub enum DraftDestination {
    Session(String),
    Local(String),
}

/// One draft slot: account + destination + business scope.
///
/// Name and task origin do not participate: two cases with the same id, two
/// sessions of one case, and a not-yet-created draft are all distinct slots.
/// `kind == None` means the business scope is still being confirmed and is
/// **not** equivalent to `Some(Chat)`.
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct DraftKey {
    pub account: AccountNamespace,
    pub destination: DraftDestination,
    /// Mirrors `Some(scope.kind)`; `None` while the scope is unconfirmed.
    pub kind: Option<ScopeKind>,
    pub ref_id: Option<i64>,
}

impl DraftKey {
    pub fn new(account: AccountNamespace, destination: DraftDestination, scope: Option<&SessionScope>) -> Self {
        Self {
            account,
            destination,
            kind: scope.map(|scope| scope.kind),
            ref_id: scope.and_then(|scope| scope.ref_id),
        }
    }

    /// Session id of a session-bound draft; `None` for local drafts.
    pub fn session_id(&self) -> Option<&str> {
        match &self.destination {
            DraftDestination::Session(id) => Some(id),
            DraftDestination::Local(_) => None,
        }
    }

    pub fn matches(&self, scope: &SessionScope) -> bool {
        self.kind == Some(scope.kind) && self.ref_id == scope.ref_id
    }
}

/// One selection of a [`DraftKey`]. Switching destination or logging in again
/// produces a new epoch; re-binding a local draft to the session it just
/// created keeps the generation (same selection).
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
pub struct SelectionEpoch {
    pub key: DraftKey,
    pub login: String,
    pub generation: String,
}

/// The live editor instance: a selection epoch plus one editor id.
#[derive(Debug, Clone, PartialEq, Eq, Hash, PartialOrd, Ord, Default, Serialize, Deserialize)]
pub struct DraftOwner {
    pub selection: SelectionEpoch,
    pub editor_id: String,
}

impl Default for SelectionEpoch {
    fn default() -> Self {
        Self {
            key: DraftKey::new(
                AccountNamespace::temporary(),
                DraftDestination::Local(String::new()),
                None,
            ),
            login: String::new(),
            generation: String::new(),
        }
    }
}

/// One pending attachment. The bytes live only in memory while the draft (or an
/// unconfirmed send snapshot) is alive: serialization keeps metadata only, so a
/// restored entry reports `needs_reselection()` and must be re-picked rather
/// than uploaded with a stale placeholder.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct DraftAttachment {
    pub id: String,
    pub filename: String,
    pub mime: String,
    pub size: i64,
    #[serde(skip)]
    pub data: Option<Vec<u8>>,
}

impl DraftAttachment {
    pub fn new(id: String, filename: String, mime: String, data: Vec<u8>) -> Self {
        Self {
            id,
            filename,
            mime,
            size: data.len() as i64,
            data: Some(data),
        }
    }

    pub fn needs_reselection(&self) -> bool {
        self.data.is_none()
    }

    /// Server-side attachment whitelist (extension, lowercased).
    pub fn allowed_extensions() -> &'static [&'static str] {
        &["pdf", "docx", "doc", "png", "jpg", "jpeg", "tif", "tiff", "txt"]
    }

    /// Per-file upload ceiling.
    pub fn max_bytes() -> usize {
        20 * 1024 * 1024
    }
}

/// What the next submit means. Only `Message` carries attachments/mentions/a
/// quote; the other three are text-only operations on a running turn.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
pub enum SendMode {
    #[default]
    Message,
    Background,
    Steer,
    FollowUp,
}

impl SendMode {
    pub fn as_str(&self) -> &'static str {
        match self {
            SendMode::Message => "message",
            SendMode::Background => "background",
            SendMode::Steer => "steer",
            SendMode::FollowUp => "followUp",
        }
    }
}

/// The composer's draft for one [`DraftKey`]. Editing bumps `revision`, which is
/// what makes a stale send intent / snapshot detectable.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct ComposerDraft {
    pub key: DraftKey,
    pub revision: u64,
    pub editor_id: String,
    pub text: String,
    pub attachments: Vec<DraftAttachment>,
    pub mentions: Vec<MentionCandidate>,
    pub quote: Option<SelectionQuote>,
    pub send_mode: SendMode,
}

impl ComposerDraft {
    pub fn new(key: DraftKey) -> Self {
        Self::with_revision(key, 0)
    }

    pub fn with_revision(key: DraftKey, revision: u64) -> Self {
        Self {
            key,
            revision,
            editor_id: uuid::Uuid::new_v4().to_string(),
            text: String::new(),
            attachments: Vec::new(),
            mentions: Vec::new(),
            quote: None,
            send_mode: SendMode::Message,
        }
    }

    /// Attachments, mentions or a quote are materials; plain text is not.
    pub fn has_materials(&self) -> bool {
        !self.attachments.is_empty() || !self.mentions.is_empty() || self.quote.is_some()
    }

    pub fn is_empty(&self) -> bool {
        self.text.is_empty() && !self.has_materials()
    }
}

/// What the user asked to send, frozen before any network call.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct SendIntent {
    pub owner: DraftOwner,
    pub revision: u64,
    pub mode: SendMode,
    pub target_run: Option<String>,
}

/// Preview, submit and recovery all share this one immutable input. Network
/// progress is never written back here.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct SendSnapshot {
    pub id: String,
    pub intent: SendIntent,
    pub draft: ComposerDraft,
    pub scope: SessionScope,
    pub agents: Vec<AgentSpec>,
    /// Idempotency key for `SendMode::Message` only; other modes never retry a POST.
    pub idempotency_key: Option<String>,
}

impl SendSnapshot {
    pub fn new(
        intent: SendIntent,
        draft: ComposerDraft,
        scope: SessionScope,
        agents: Vec<AgentSpec>,
        id: Option<String>,
        idempotency_key: Option<String>,
    ) -> Self {
        let id = id.unwrap_or_else(|| uuid::Uuid::new_v4().to_string());
        let idempotency_key = if intent.mode == SendMode::Message {
            Some(idempotency_key.unwrap_or_else(|| uuid::Uuid::new_v4().to_string()))
        } else {
            None
        };
        Self {
            id,
            intent,
            draft,
            scope,
            agents,
            idempotency_key,
        }
    }

    /// Trimmed user text. The wire text is built separately by
    /// `OutgoingBuilder`.
    pub fn text(&self) -> String {
        self.draft.text.trim().to_string()
    }

    /// Only a creation receipt may migrate the target. Business scope, edit
    /// revision, model, content and operation ids stay unchanged.
    pub fn bound_to(&self, key: DraftKey) -> Self {
        let mut draft = self.draft.clone();
        draft.key = key.clone();
        let epoch = &self.intent.owner.selection;
        let owner = DraftOwner {
            selection: SelectionEpoch {
                key,
                login: epoch.login.clone(),
                generation: epoch.generation.clone(),
            },
            editor_id: self.intent.owner.editor_id.clone(),
        };
        let intent = SendIntent {
            owner,
            revision: self.intent.revision,
            mode: self.intent.mode,
            target_run: self.intent.target_run.clone(),
        };
        Self::new(
            intent,
            draft,
            self.scope.clone(),
            self.agents.clone(),
            Some(self.id.clone()),
            self.idempotency_key.clone(),
        )
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::{ScopeKind, SelectionQuote};

    fn account() -> AccountNamespace {
        AccountNamespace::new("https://demo.example.test/api/v1", Some(5), None)
    }

    fn draft_key() -> DraftKey {
        DraftKey::new(
            account(),
            DraftDestination::Local("local-1".to_string()),
            Some(&SessionScope::chat()),
        )
    }

    #[test]
    fn draft_key_matches_only_the_same_kind_and_ref() {
        let key = draft_key();
        assert!(key.matches(&SessionScope::chat()));
        assert!(!key.matches(&SessionScope {
            kind: ScopeKind::Case,
            ref_id: Some(9),
            title: "虚构案件".into(),
        }));
        // Same case id, different kind is not the same slot.
        let case_key = DraftKey::new(
            account(),
            DraftDestination::Session("s-1".into()),
            Some(&SessionScope {
                kind: ScopeKind::Case,
                ref_id: Some(9),
                title: "虚构案件".into(),
            }),
        );
        assert!(case_key.matches(&SessionScope {
            kind: ScopeKind::Case,
            ref_id: Some(9),
            title: "改过名字".into(),
        }));
        assert_eq!(case_key.session_id(), Some("s-1"));
        assert_eq!(key.session_id(), None);
    }

    #[test]
    fn draft_key_round_trips_through_json() {
        let key = draft_key();
        let raw = serde_json::to_string(&key).expect("encode");
        let decoded: DraftKey = serde_json::from_str(&raw).expect("decode");
        assert_eq!(decoded, key);
    }

    #[test]
    fn attachment_without_bytes_needs_reselection() {
        let attachment = DraftAttachment::new(
            "att-1".into(),
            "虚构材料.pdf".into(),
            "application/pdf".into(),
            vec![1, 2, 3],
        );
        assert!(!attachment.needs_reselection());
        assert_eq!(attachment.size, 3);

        let raw = serde_json::to_string(&attachment).expect("encode");
        assert!(!raw.contains("data"), "bytes never leave memory: {raw}");
        let restored: DraftAttachment = serde_json::from_str(&raw).expect("decode");
        assert!(restored.needs_reselection(), "restored placeholder must be re-picked");
        assert_eq!(restored.filename, "虚构材料.pdf");
    }

    #[test]
    fn empty_and_has_materials() {
        let mut draft = ComposerDraft::new(draft_key());
        assert!(draft.is_empty());
        assert!(!draft.has_materials());
        draft.text = "  ".into();
        assert!(!draft.is_empty(), "whitespace text is still text");
        draft.text.clear();
        draft.quote = Some(SelectionQuote {
            kind: "case".into(),
            owner_id: 3,
            subpath: "a.txt".into(),
            name: "虚构.txt".into(),
            text: "选段".into(),
        });
        assert!(draft.has_materials());
        assert!(!draft.is_empty());
    }

    #[test]
    fn send_snapshot_keeps_idempotency_key_only_for_message_mode() {
        let draft = ComposerDraft::new(draft_key());
        let owner = DraftOwner {
            selection: SelectionEpoch {
                key: draft.key.clone(),
                login: "login-1".into(),
                generation: "gen-1".into(),
            },
            editor_id: draft.editor_id.clone(),
        };
        let message_intent = SendIntent {
            owner: owner.clone(),
            revision: draft.revision,
            mode: SendMode::Message,
            target_run: None,
        };
        let message = SendSnapshot::new(
            message_intent.clone(),
            draft.clone(),
            SessionScope::chat(),
            Vec::new(),
            None,
            None,
        );
        assert!(message.idempotency_key.is_some());

        let reuse = SendSnapshot::new(
            message_intent,
            draft.clone(),
            SessionScope::chat(),
            Vec::new(),
            Some(message.id.clone()),
            message.idempotency_key.clone(),
        );
        assert_eq!(reuse.id, message.id);
        assert_eq!(reuse.idempotency_key, message.idempotency_key);

        let steer = SendSnapshot::new(
            SendIntent {
                owner,
                revision: draft.revision,
                mode: SendMode::Steer,
                target_run: Some("run-1".into()),
            },
            draft,
            SessionScope::chat(),
            Vec::new(),
            None,
            Some("ignored".into()),
        );
        assert_eq!(steer.idempotency_key, None, "steer is never retried by key");
    }

    #[test]
    fn bound_to_moves_the_destination_and_keeps_everything_else() {
        let draft = ComposerDraft::new(draft_key());
        let owner = DraftOwner {
            selection: SelectionEpoch {
                key: draft.key.clone(),
                login: "login-1".into(),
                generation: "gen-1".into(),
            },
            editor_id: draft.editor_id.clone(),
        };
        let snapshot = SendSnapshot::new(
            SendIntent {
                owner,
                revision: 4,
                mode: SendMode::Message,
                target_run: None,
            },
            draft,
            SessionScope::chat(),
            vec![AgentSpec {
                kind: "pi".into(),
                model: None,
                thinking_level: None,
            }],
            Some("send-1".into()),
            Some("key-1".into()),
        );
        let bound_key = DraftKey::new(
            account(),
            DraftDestination::Session("s-real".into()),
            Some(&SessionScope::chat()),
        );
        let bound = snapshot.bound_to(bound_key.clone());
        assert_eq!(bound.id, "send-1");
        assert_eq!(bound.idempotency_key.as_deref(), Some("key-1"));
        assert_eq!(bound.intent.revision, 4);
        assert_eq!(bound.draft.key, bound_key);
        assert_eq!(bound.intent.owner.selection.key, bound_key);
        assert_eq!(bound.intent.owner.editor_id, snapshot.intent.owner.editor_id);
        assert_eq!(bound.agents, snapshot.agents);
    }

    #[test]
    fn snapshot_text_is_trimmed_and_scope_survives() {
        let mut draft = ComposerDraft::new(draft_key());
        draft.text = "  查询虚构条款  \n".into();
        let snapshot = SendSnapshot::new(
            SendIntent {
                owner: DraftOwner {
                    selection: SelectionEpoch {
                        key: draft.key.clone(),
                        login: "login-1".into(),
                        generation: "gen-1".into(),
                    },
                    editor_id: draft.editor_id.clone(),
                },
                revision: 0,
                mode: SendMode::Message,
                target_run: None,
            },
            draft,
            SessionScope {
                kind: ScopeKind::Contract,
                ref_id: Some(11),
                title: "虚构项目".into(),
            },
            Vec::new(),
            None,
            None,
        );
        assert_eq!(snapshot.text(), "查询虚构条款");
        assert_eq!(snapshot.scope.kind, ScopeKind::Contract);
    }
}
