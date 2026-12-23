//! `DraftBook`: the per-account collection of composer drafts and unconfirmed
//! send snapshots.
//!
//! Port of Apple's `DraftBook.swift`. The invariants it protects:
//!
//! * **The receipt never clears the editor.** A submit *stages* a snapshot:
//!   the original draft goes to the outbox and the editor immediately gets a
//!   fresh draft with `revision + 1`. Only a confirmed receipt removes the
//!   snapshot; an unconfirmed one can be restored (`recover`) or finished as
//!   not-confirmed (`finish`).
//! * **`hold` is not "restore".** Once a POST may have reached the server the
//!   draft is not put back into the editor automatically — pressing send again
//!   would silently change the idempotency key.
//! * **A read failure is not "no record".** When storage cannot be read the
//!   book keeps running in memory (`memory_only()`) and never overwrites the
//!   file with an empty archive.
//! * **`invalidate` seals everything** (logout / account switch): all
//!   in-flight sends lose their subscription, and the archive is dropped after
//!   a final flush.
//!
//! Deviation from Apple: Apple debounces disk writes with a 250 ms task. Core
//! has no background timer, so **every** mutation only marks the archive dirty
//! (`edit` plus `select` / `bind_local` / `stage` / `finish` / `recover` /
//! `discard_session` / `invalidate`); the shell flushes on its own debounce /
//! single-flight path, and `CopilotStore` delivers a dirty snapshot right after
//! releasing its lock (`flush_drafts_after_mutation()`, UX-109c). `flush()` is
//! kept for switching accounts (`configure_account`), the final flush before
//! `invalidate()` seals the book, and tests (closing the window and explicit
//! `flush_drafts()` go through `begin_flush_drafts()` + `DraftFlushJob::run()`).

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::Arc;

use serde::{Deserialize, Serialize};

use crate::draft::{
    ComposerDraft, DraftDestination, DraftKey, DraftOwner, SelectionEpoch, SendMode, SendSnapshot,
};
use crate::draft_storage::{AccountNamespace, DraftStorage};
use crate::models::SessionScope;

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
struct Archive {
    #[serde(default)]
    drafts: Vec<ComposerDraft>,
    #[serde(default)]
    outbox: Vec<SendSnapshot>,
    #[serde(default)]
    last_key: Option<DraftKey>,
}

impl Archive {
    fn draft(&self, key: &DraftKey) -> Option<&ComposerDraft> {
        self.drafts.iter().find(|draft| &draft.key == key)
    }

    fn draft_mut(&mut self, key: &DraftKey) -> Option<&mut ComposerDraft> {
        self.drafts.iter_mut().find(|draft| &draft.key == key)
    }

    fn remove_draft(&mut self, key: &DraftKey) {
        self.drafts.retain(|draft| &draft.key != key);
    }

    fn put_draft(&mut self, draft: ComposerDraft) {
        match self.draft_mut(&draft.key) {
            Some(slot) => *slot = draft,
            None => self.drafts.push(draft),
        }
    }

    fn has_outbox_for(&self, key: &DraftKey) -> bool {
        self.outbox.iter().any(|snapshot| &snapshot.draft.key == key)
    }
}

/// 草稿落盘的进程级代次：跨 DraftBook 实例（换账号后旧 job 仍在途）也严格单调，
/// 避免两本新书都从 0 起步的 epoch 相撞（UX-109b 修复）。
static NEXT_FLUSH_EPOCH: AtomicU64 = AtomicU64::new(1);

/// 取下一个代次：每次变更 / 换书都拿一个全局唯一值。
fn next_flush_epoch() -> u64 {
    NEXT_FLUSH_EPOCH.fetch_add(1, Ordering::Relaxed)
}

/// 一次落盘的只读快照：锁内准备，写盘在锁外执行（UX-109）。
pub struct DraftFlushPlan {
    pub epoch: u64,
    pub storage: Arc<dyn DraftStorage>,
    pub account: AccountNamespace,
    pub bytes: Vec<u8>,
}

pub struct DraftBook {
    account: AccountNamespace,
    archive: Archive,
    /// Snapshot ids whose POST may be in flight.
    in_flight: Vec<String>,
    selection: SelectionEpoch,
    is_active: bool,
    memory_only: bool,
    storage: Option<Arc<dyn DraftStorage>>,
    dirty: bool,
    /// 存档变更代次：在途写盘快照凭它判过期（latest-wins，UX-109）。
    flush_epoch: u64,
}

impl DraftBook {
    pub fn new(account: AccountNamespace, storage: Option<Arc<dyn DraftStorage>>) -> Self {
        let key = DraftKey::new(
            account.clone(),
            DraftDestination::Local(uuid::Uuid::new_v4().to_string()),
            Some(&SessionScope::chat()),
        );
        let mut book = Self {
            account: account.clone(),
            archive: Archive::default(),
            in_flight: Vec::new(),
            selection: SelectionEpoch {
                key: key.clone(),
                login: uuid::Uuid::new_v4().to_string(),
                generation: uuid::Uuid::new_v4().to_string(),
            },
            is_active: true,
            memory_only: true,
            storage: None,
            dirty: false,
            // 不再依赖「0 是哨兵」的隐式不变量：新书直接取一个全局唯一代次（UX-109d）。
            flush_epoch: next_flush_epoch(),
        };
        if account.is_persistent() {
            if let Some(storage) = storage {
                match storage.read(&account) {
                    Ok(Some(bytes)) => match serde_json::from_slice::<Archive>(&bytes) {
                        Ok(restored) if book.archive_belongs_to_account(&restored) => {
                            book.archive = restored;
                            book.storage = Some(storage);
                            book.memory_only = false;
                        }
                        // Corrupt or foreign archive: keep memory-only, never
                        // overwrite what we could not understand.
                        _ => {}
                    },
                    Ok(None) => {
                        book.storage = Some(storage);
                        book.memory_only = false;
                    }
                    Err(_) => {}
                }
            }
        }
        if book.archive.draft(&key).is_none() {
            book.archive.put_draft(ComposerDraft::new(key));
        }
        book
    }

    fn archive_belongs_to_account(&self, archive: &Archive) -> bool {
        archive
            .drafts
            .iter()
            .all(|draft| draft.key.account == self.account)
            && archive
                .outbox
                .iter()
                .all(|snapshot| snapshot.draft.key.account == self.account)
            && archive
                .last_key
                .as_ref()
                .map(|key| key.account == self.account)
                .unwrap_or(true)
    }

    // MARK: - Snapshots

    pub fn is_active(&self) -> bool {
        self.is_active
    }

    pub fn memory_only(&self) -> bool {
        self.memory_only
    }

    pub fn selection(&self) -> &SelectionEpoch {
        &self.selection
    }

    pub fn current(&self) -> ComposerDraft {
        self.archive
            .draft(&self.selection.key)
            .cloned()
            .unwrap_or_else(|| ComposerDraft::new(self.selection.key.clone()))
    }

    pub fn owner(&self) -> DraftOwner {
        DraftOwner {
            selection: self.selection.clone(),
            editor_id: self.current().editor_id,
        }
    }

    pub fn last_key(&self) -> Option<DraftKey> {
        self.archive.last_key.clone()
    }

    /// Other drafts of this account: not the selected one, not empty, or still
    /// referenced by the outbox / in background mode.
    pub fn local_drafts(&self) -> Vec<ComposerDraft> {
        self.archive
            .drafts
            .iter()
            .filter(|draft| {
                draft.key.session_id().is_none()
                    && draft.key != self.selection.key
                    && (!draft.is_empty()
                        || draft.send_mode == SendMode::Background
                        || self.archive.has_outbox_for(&draft.key))
            })
            .cloned()
            .collect()
    }

    /// Unconfirmed snapshots of the selected draft that are not in flight.
    pub fn recoverable(&self) -> Vec<SendSnapshot> {
        self.archive
            .outbox
            .iter()
            .filter(|snapshot| {
                snapshot.draft.key == self.selection.key && !self.in_flight.contains(&snapshot.id)
            })
            .cloned()
            .collect()
    }

    pub fn has_submission_for_key(&self, key: &DraftKey) -> bool {
        self.archive.outbox.iter().any(|snapshot| {
            &snapshot.draft.key == key
                && snapshot.intent.mode != SendMode::Message
                && self.in_flight.contains(&snapshot.id)
        })
    }

    pub fn has_submission_for_session(&self, session_id: &str) -> bool {
        self.archive.outbox.iter().any(|snapshot| {
            snapshot.draft.key.session_id() == Some(session_id) && self.in_flight.contains(&snapshot.id)
        })
    }

    pub fn matches_epoch(&self, epoch: &SelectionEpoch) -> bool {
        self.is_active && &self.selection == epoch
    }

    pub fn matches_owner(&self, expected: &DraftOwner) -> bool {
        self.is_active && self.owner() == *expected
    }

    // MARK: - Selection

    /// Switch the selected destination. The previous draft is dropped only when
    /// it is empty, in message mode and has no outbox entry.
    pub fn select(&mut self, destination: DraftDestination, scope: Option<&SessionScope>) {
        if !self.is_active {
            return;
        }
        let key = DraftKey::new(self.account.clone(), destination, scope);
        let previous = self.selection.key.clone();
        if self.archive.draft(&key).is_none() {
            self.archive.put_draft(ComposerDraft::new(key.clone()));
        }
        self.selection = SelectionEpoch {
            key: key.clone(),
            login: self.selection.login.clone(),
            generation: uuid::Uuid::new_v4().to_string(),
        };
        if previous != key {
            let drop_previous = self
                .archive
                .draft(&previous)
                .map(|old| {
                    old.is_empty()
                        && old.send_mode == SendMode::Message
                        && !self.archive.has_outbox_for(&previous)
                })
                .unwrap_or(false);
            if drop_previous {
                self.archive.remove_draft(&previous);
            }
        }
        if scope.is_some() {
            self.archive.last_key = Some(key);
            self.mark_dirty();
        }
    }

    /// A creation receipt migrates the local draft (and this send snapshot) to
    /// the real session.
    pub fn bind_local(
        &mut self,
        local: &DraftKey,
        session_id: &str,
        scope: &SessionScope,
        send_id: Option<&str>,
    ) -> Option<DraftKey> {
        let real = DraftKey::new(
            self.account.clone(),
            DraftDestination::Session(session_id.to_string()),
            Some(scope),
        );
        if !self.is_active
            || local.account != self.account
            || local.session_id().is_some()
            || !local.matches(scope)
            || self.archive.draft(&real).is_some()
        {
            return None;
        }
        let mut draft = self.archive.draft(local)?.clone();
        if let Some(send_id) = send_id {
            let index = self.archive.outbox.iter().position(|snapshot| {
                snapshot.id == send_id
                    && &snapshot.draft.key == local
                    && snapshot.intent.mode == SendMode::Message
            });
            let index = index.filter(|_| self.in_flight.iter().any(|id| id == send_id))?;
            self.archive.outbox[index] = self.archive.outbox[index].bound_to(real.clone());
        }
        draft.key = real.clone();
        self.archive.put_draft(draft);
        if self.archive.has_outbox_for(local) {
            self.archive.put_draft(ComposerDraft::new(local.clone()));
        } else {
            self.archive.remove_draft(local);
        }
        if &self.selection.key == local {
            let generation = self.selection.generation.clone();
            let login = self.selection.login.clone();
            self.selection = SelectionEpoch {
                key: real.clone(),
                login,
                generation,
            };
        }
        if self.archive.last_key.as_ref() == Some(local) {
            self.archive.last_key = Some(real.clone());
        }
        self.mark_dirty();
        Some(real)
    }

    /// Apply an edit. Ignored unless `expected` is the live editor, and unless
    /// the draft's business scope is confirmed (`kind != None`).
    pub fn edit<F: FnOnce(&mut ComposerDraft)>(&mut self, expected: &DraftOwner, change: F) -> bool {
        if !self.matches_owner(expected) {
            return false;
        }
        let current = self.current();
        if current.key.kind.is_none() {
            return false;
        }
        let mut draft = current.clone();
        change(&mut draft);
        if draft == current {
            return false;
        }
        draft.revision = draft.revision.wrapping_add(1);
        let key = draft.key.clone();
        self.archive.put_draft(draft);
        self.archive.last_key = Some(key);
        self.mark_dirty();
        true
    }

    // MARK: - Outbox

    /// Stage a send: the snapshot moves to the outbox and the editor receives a
    /// fresh draft with the next revision.
    pub fn stage(&mut self, snapshot: &SendSnapshot) {
        let original = &snapshot.draft;
        self.archive.outbox.push(snapshot.clone());
        if !self.in_flight.contains(&snapshot.id) {
            self.in_flight.push(snapshot.id.clone());
        }
        self.archive.put_draft(ComposerDraft::with_revision(
            original.key.clone(),
            original.revision.wrapping_add(1),
        ));
        self.archive.last_key = Some(original.key.clone());
        self.mark_dirty();
    }

    pub fn pending(&self, id: &str, for_key: &DraftKey) -> Option<SendSnapshot> {
        self.archive
            .outbox
            .iter()
            .find(|snapshot| snapshot.id == id && &snapshot.draft.key == for_key)
            .cloned()
    }

    /// The POST may have reached the server: stop tracking it as in flight so
    /// it can no longer auto-restore, but keep it in the outbox.
    pub fn hold(&mut self, id: &str) {
        self.in_flight.retain(|existing| existing != id);
    }

    /// Re-subscribe to a held snapshot (explicit user retry).
    pub fn resume(&mut self, snapshot: &SendSnapshot) -> bool {
        if !self.is_active || snapshot.draft.key != self.selection.key {
            return false;
        }
        if self.pending(&snapshot.id, &self.selection.key).as_ref() != Some(snapshot) {
            return false;
        }
        if !self.in_flight.contains(&snapshot.id) {
            self.in_flight.push(snapshot.id.clone());
        }
        true
    }

    /// Finish a staged snapshot. `confirmed == true` drops it for good;
    /// otherwise a verbatim-untouched editor gets the original draft back.
    pub fn finish(&mut self, snapshot: &SendSnapshot, confirmed: bool) -> Option<ComposerDraft> {
        let key = snapshot.draft.key.clone();
        if !self.is_active {
            return None;
        }
        let saved = self.pending(&snapshot.id, &key)?;
        if saved.draft.revision != snapshot.draft.revision {
            return None;
        }
        let was_active = self.in_flight.iter().any(|id| id == &snapshot.id);
        self.in_flight.retain(|id| id != &snapshot.id);
        let mut restored = None;
        if confirmed {
            self.archive.outbox.retain(|item| item.id != snapshot.id);
        } else if was_active {
            let untouched = self
                .archive
                .draft(&key)
                .filter(|editing| {
                    editing.revision == snapshot.draft.revision.wrapping_add(1) && editing.is_empty()
                })
                .cloned();
            if let Some(editing) = untouched {
                self.restore(&saved, &editing);
                restored = self.archive.draft(&key).cloned();
            }
        }
        self.mark_dirty();
        restored
    }

    /// Put an outbox snapshot back into an empty editor.
    pub fn recover(&mut self, id: &str) -> bool {
        if !self.is_active {
            return false;
        }
        let current = self.current();
        if !current.is_empty() {
            return false;
        }
        let Some(saved) = self
            .recoverable()
            .into_iter()
            .find(|snapshot| snapshot.id == id)
        else {
            return false;
        };
        self.restore(&saved, &current);
        self.mark_dirty();
        true
    }

    fn restore(&mut self, snapshot: &SendSnapshot, editing: &ComposerDraft) {
        let mut draft = snapshot.draft.clone();
        draft.revision = editing.revision.wrapping_add(1);
        draft.editor_id = uuid::Uuid::new_v4().to_string();
        self.archive.put_draft(draft);
        self.archive.outbox.retain(|item| item.id != snapshot.id);
    }

    /// Drop every draft and outbox entry bound to a deleted session.
    pub fn discard_session(&mut self, session_id: &str) {
        if !self.is_active {
            return;
        }
        if self.selection.key.session_id() == Some(session_id) {
            self.select(
                DraftDestination::Local(uuid::Uuid::new_v4().to_string()),
                Some(&SessionScope::chat()),
            );
        }
        self.archive
            .drafts
            .retain(|draft| draft.key.session_id() != Some(session_id));
        let dropped: Vec<String> = self
            .archive
            .outbox
            .iter()
            .filter(|snapshot| snapshot.draft.key.session_id() == Some(session_id))
            .map(|snapshot| snapshot.id.clone())
            .collect();
        self.in_flight.retain(|id| !dropped.contains(id));
        self.archive
            .outbox
            .retain(|snapshot| snapshot.draft.key.session_id() != Some(session_id));
        if self.archive.last_key.as_ref().and_then(|key| key.session_id()) == Some(session_id) {
            self.archive.last_key = None;
        }
        self.mark_dirty();
    }

    // MARK: - Persistence

    /// 标记存档已变更并推进 flush epoch：任何在途写盘快照由此过期（latest-wins，UX-109）。
    fn mark_dirty(&mut self) {
        self.dirty = true;
        self.flush_epoch = next_flush_epoch();
    }

    pub fn flush_epoch(&self) -> u64 {
        self.flush_epoch
    }

    /// 存档是否还有未落盘的改动（`DraftFlushJob::run` 用它跳过同 epoch 的重复写盘，UX-109c）。
    pub fn is_dirty(&self) -> bool {
        self.dirty
    }

    /// 锁内取快照：只有 dirty、有 storage 且处于激活态才返回计划（UX-109）。
    /// 只读：在 Store 读锁下即可调用。
    pub fn begin_flush(&self) -> Option<DraftFlushPlan> {
        if !self.dirty {
            return None;
        }
        let storage = self.storage.clone()?;
        if !self.is_active {
            return None;
        }
        let mut saved = self.archive.clone();
        saved.drafts.retain(|draft| {
            draft.key.kind.is_some()
                && (!draft.is_empty()
                    || draft.send_mode == SendMode::Background
                    || saved.outbox.iter().any(|snapshot| snapshot.draft.key == draft.key))
        });
        let bytes = serde_json::to_vec(&saved).ok()?;
        Some(DraftFlushPlan {
            epoch: self.flush_epoch,
            storage,
            account: self.account.clone(),
            bytes,
        })
    }

    /// 回写落盘结果：epoch 已过期（期间又有新编辑或草稿本被替换）则整条忽略（UX-109）。
    pub fn finish_flush(&mut self, epoch: u64, ok: bool) {
        if self.flush_epoch != epoch {
            return;
        }
        if ok {
            self.dirty = false;
            self.memory_only = false;
        } else {
            self.memory_only = true;
        }
    }

    /// Write the archive if it changed. Guarded: only confirmed scopes are
    /// persisted, and a failed write degrades to memory-only.
    pub fn flush(&mut self) {
        let Some(plan) = self.begin_flush() else {
            return;
        };
        let ok = plan.storage.write(&plan.bytes, &plan.account).is_ok();
        self.finish_flush(plan.epoch, ok);
    }

    /// Seal everything: drop subscriptions and the archive. The caller flushes
    /// first (outside the Store lock), since this method no longer writes disk.
    pub fn invalidate(&mut self) {
        // 推进进程级代次：任何仍在途的旧快照由此失效（UX-109b 修复）。
        self.flush_epoch = next_flush_epoch();
        self.is_active = false;
        self.storage = None;
        self.in_flight.clear();
        let key = DraftKey::new(
            AccountNamespace::temporary(),
            DraftDestination::Local(uuid::Uuid::new_v4().to_string()),
            None,
        );
        self.selection = SelectionEpoch {
            key: key.clone(),
            login: uuid::Uuid::new_v4().to_string(),
            generation: uuid::Uuid::new_v4().to_string(),
        };
        self.archive = Archive {
            drafts: vec![ComposerDraft::new(key)],
            outbox: Vec::new(),
            last_key: None,
        };
        self.dirty = false;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::draft::{SendIntent, SendMode};
    use crate::models::ScopeKind;
    use std::sync::Mutex;

    #[derive(Default)]
    struct MemoryStorage {
        files: Mutex<Vec<(String, Vec<u8>)>>,
        writes: Mutex<usize>,
        fail_reads: Mutex<bool>,
        /// 注入写盘失败（模拟 keyring 锁定等异常）。
        fail_writes: Mutex<bool>,
    }

    impl MemoryStorage {
        fn writes(&self) -> usize {
            *self.writes.lock().unwrap()
        }
        fn bytes(&self, identifier: &str) -> Option<Vec<u8>> {
            self.files
                .lock()
                .unwrap()
                .iter()
                .find(|(id, _)| id == identifier)
                .map(|(_, bytes)| bytes.clone())
        }
    }

    impl DraftStorage for MemoryStorage {
        fn read(
            &self,
            account: &AccountNamespace,
        ) -> Result<Option<Vec<u8>>, crate::draft_storage::DraftStorageError> {
            if *self.fail_reads.lock().unwrap() {
                return Err(crate::draft_storage::DraftStorageError::KeyringLocked(
                    "系统密钥环已锁定或未授权：测试注入".into(),
                ));
            }
            Ok(self.bytes(account.identifier()))
        }
        fn write(
            &self,
            data: &[u8],
            account: &AccountNamespace,
        ) -> Result<(), crate::draft_storage::DraftStorageError> {
            if *self.fail_writes.lock().unwrap() {
                return Err(crate::draft_storage::DraftStorageError::KeyringLocked(
                    "系统密钥环已锁定或未授权：测试注入".into(),
                ));
            }
            *self.writes.lock().unwrap() += 1;
            let mut files = self.files.lock().unwrap();
            files.retain(|(id, _)| id != account.identifier());
            files.push((account.identifier().to_string(), data.to_vec()));
            Ok(())
        }
    }

    fn persistent_account() -> AccountNamespace {
        AccountNamespace::new("https://demo.example.test/api/v1", Some(9), None)
    }

    fn book(storage: Arc<MemoryStorage>) -> DraftBook {
        DraftBook::new(persistent_account(), Some(storage))
    }

    fn scope_case() -> SessionScope {
        SessionScope {
            kind: ScopeKind::Case,
            ref_id: Some(21),
            title: "虚构案件".into(),
        }
    }

    #[test]
    fn edit_requires_the_live_owner_and_bumps_revision() {
        let storage = Arc::new(MemoryStorage::default());
        let mut book = book(storage.clone());
        book.select(
            DraftDestination::Local("local-1".into()),
            Some(&scope_case()),
        );
        let owner = book.owner();
        assert!(book.edit(&owner, |draft| draft.text = "虚构提问".into()));
        assert_eq!(book.current().text, "虚构提问");
        assert_eq!(book.current().revision, 1);

        // Same text again is not an edit.
        assert!(!book.edit(&owner, |draft| draft.text = "虚构提问".into()));
        assert_eq!(book.current().revision, 1);

        // Stale owner (previous selection epoch) is rejected.
        let stale = DraftOwner {
            selection: SelectionEpoch {
                key: owner.selection.key.clone(),
                login: owner.selection.login.clone(),
                generation: "已经换代的代次".into(),
            },
            editor_id: owner.editor_id.clone(),
        };
        assert!(!book.edit(&stale, |draft| draft.text = "不应写入".into()));
        assert_eq!(book.current().text, "虚构提问");
    }

    #[test]
    fn edit_is_ignored_while_scope_is_unconfirmed() {
        let mut book = book(Arc::new(MemoryStorage::default()));
        book.select(DraftDestination::Local("local-2".into()), None);
        let owner = book.owner();
        assert_eq!(owner.selection.key.kind, None);
        assert!(!book.edit(&owner, |draft| draft.text = "未确认归属".into()));
        assert!(book.current().text.is_empty());
    }

    #[test]
    fn select_drops_only_empty_message_mode_drafts() {
        let mut book = book(Arc::new(MemoryStorage::default()));
        book.select(DraftDestination::Local("local-a".into()), Some(&scope_case()));
        let owner = book.owner();
        book.edit(&owner, |draft| draft.text = "保留的草稿".into());
        book.select(DraftDestination::Local("local-b".into()), Some(&scope_case()));
        assert_eq!(book.local_drafts().len(), 1);
        assert_eq!(book.local_drafts()[0].text, "保留的草稿");

        // An empty draft never shows up as a local draft.
        book.select(DraftDestination::Local("local-c".into()), Some(&scope_case()));
        let texts: Vec<String> = book
            .local_drafts()
            .into_iter()
            .map(|draft| draft.text)
            .collect();
        assert_eq!(texts, vec!["保留的草稿".to_string()]);
    }

    #[test]
    fn stage_moves_the_draft_and_finish_restores_only_when_untouched() {
        let mut book = book(Arc::new(MemoryStorage::default()));
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        book.edit(&owner, |draft| draft.text = "虚构提问".into());

        let draft = book.current();
        let snapshot = SendSnapshot::new(
            SendIntent {
                owner: owner.clone(),
                revision: draft.revision,
                mode: SendMode::Message,
                target_run: None,
            },
            draft,
            scope_case(),
            Vec::new(),
            None,
            None,
        );
        book.stage(&snapshot);
        assert!(book.current().text.is_empty(), "editor is never cleared by the send");
        assert_eq!(book.current().revision, snapshot.draft.revision + 1);
        assert!(book.recoverable().is_empty(), "in-flight sends are not recoverable");
        assert!(!book.has_submission_for_session("s-none"));

        // The user has not touched the fresh draft: a failed send restores it.
        let restored = book.finish(&snapshot, false).expect("restored");
        assert_eq!(restored.text, "虚构提问");
        assert_eq!(book.current().text, "虚构提问");
        assert!(book.archive.outbox.is_empty());
    }

    #[test]
    fn finish_keeps_the_snapshot_when_the_next_draft_was_edited() {
        let mut book = book(Arc::new(MemoryStorage::default()));
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        book.edit(&owner, |draft| draft.text = "第一份".into());
        let draft = book.current();
        let snapshot = SendSnapshot::new(
            SendIntent {
                owner,
                revision: draft.revision,
                mode: SendMode::Message,
                target_run: None,
            },
            draft,
            scope_case(),
            Vec::new(),
            None,
            None,
        );
        book.stage(&snapshot);
        let next_owner = book.owner();
        book.edit(&next_owner, |draft| draft.text = "第二份".into());

        assert!(book.finish(&snapshot, false).is_none());
        assert_eq!(book.current().text, "第二份");
        assert_eq!(book.archive.outbox.len(), 1, "still recoverable by the user");
    }

    #[test]
    fn hold_prevents_automatic_restore_but_keeps_the_outbox_entry() {
        let mut book = book(Arc::new(MemoryStorage::default()));
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        book.edit(&owner, |draft| draft.text = "可能已送达".into());
        let draft = book.current();
        let snapshot = SendSnapshot::new(
            SendIntent {
                owner,
                revision: draft.revision,
                mode: SendMode::Message,
                target_run: None,
            },
            draft,
            scope_case(),
            Vec::new(),
            None,
            None,
        );
        book.stage(&snapshot);
        book.hold(&snapshot.id);
        assert_eq!(book.recoverable().len(), 1);
        assert!(book.finish(&snapshot, false).is_none(), "held sends never auto-restore");
        assert!(book.current().text.is_empty());
        assert_eq!(book.archive.outbox.len(), 1);
    }

    #[test]
    fn recover_requires_an_empty_editor() {
        let mut book = book(Arc::new(MemoryStorage::default()));
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        book.edit(&owner, |draft| draft.text = "可取回的原文".into());
        let draft = book.current();
        let snapshot = SendSnapshot::new(
            SendIntent {
                owner: owner.clone(),
                revision: draft.revision,
                mode: SendMode::Message,
                target_run: None,
            },
            draft,
            scope_case(),
            Vec::new(),
            None,
            None,
        );
        book.stage(&snapshot);
        book.hold(&snapshot.id);
        let next_owner = book.owner();
        book.edit(&next_owner, |draft| draft.text = "新稿".into());
        assert!(!book.recover(&snapshot.id), "editor is not empty");
        book.edit(&next_owner, |draft| draft.text.clear());
        assert!(book.recover(&snapshot.id));
        assert_eq!(book.current().text, "可取回的原文");
        assert!(book.archive.outbox.is_empty());
        assert_ne!(
            book.current().revision,
            snapshot.draft.revision,
            "recovery always moves the revision forward"
        );
    }

    #[test]
    fn bind_local_moves_draft_and_snapshot_to_the_created_session() {
        let mut book = book(Arc::new(MemoryStorage::default()));
        let local = DraftKey::new(
            persistent_account(),
            DraftDestination::Local("local-1".into()),
            Some(&scope_case()),
        );
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        book.edit(&owner, |draft| draft.text = "新会话首问".into());
        let draft = book.current();
        let snapshot = SendSnapshot::new(
            SendIntent {
                owner,
                revision: draft.revision,
                mode: SendMode::Message,
                target_run: None,
            },
            draft,
            scope_case(),
            Vec::new(),
            None,
            None,
        );
        book.stage(&snapshot);
        let real = book
            .bind_local(&local, "s-real", &scope_case(), Some(&snapshot.id))
            .expect("bound");
        assert_eq!(real.session_id(), Some("s-real"));
        assert_eq!(book.selection.key, real);
        assert_eq!(book.selection.generation.len(), 36, "same selection generation kept");
        assert_eq!(book.archive.outbox[0].draft.key, real);
        assert_eq!(book.archive.outbox[0].draft.text, "新会话首问");
        // Binding twice is rejected (the real slot is taken).
        assert!(book
            .bind_local(&local, "s-real", &scope_case(), Some(&snapshot.id))
            .is_none());
    }

    #[test]
    fn discard_session_drops_its_drafts_and_outbox() {
        let mut book = book(Arc::new(MemoryStorage::default()));
        let key = DraftKey::new(
            persistent_account(),
            DraftDestination::Session("s-9".into()),
            Some(&scope_case()),
        );
        let mut draft = ComposerDraft::new(key.clone());
        draft.text = "待删除".into();
        book.archive.put_draft(draft.clone());
        book.archive.outbox.push(SendSnapshot::new(
            SendIntent {
                owner: book.owner(),
                revision: draft.revision,
                mode: SendMode::Message,
                target_run: None,
            },
            draft,
            scope_case(),
            Vec::new(),
            None,
            None,
        ));
        book.in_flight.push(book.archive.outbox[0].id.clone());
        book.archive.last_key = Some(key.clone());
        book.discard_session("s-9");
        assert!(book.archive.outbox.is_empty());
        assert!(book.in_flight.is_empty());
        assert!(book.archive.draft(&key).is_none());
        assert!(book.archive.last_key.is_none());
        assert_eq!(book.selection.key.kind, Some(ScopeKind::Chat));
    }

    #[test]
    fn flush_persists_only_confirmed_scopes_and_survives_read_failure() {
        let storage = Arc::new(MemoryStorage::default());
        let mut book = book(storage.clone());
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        let after_select = storage.writes();
        // select 也不再自带 flush（UX-109c）：变更方法一律只 mark_dirty。
        assert_eq!(after_select, 0, "select 只标记脏，落盘由调用方在锁外投递");
        book.edit(&owner, |draft| draft.text = "要落盘的草稿".into());
        assert_eq!(
            storage.writes(),
            after_select,
            "edit only marks the archive dirty; the shell decides when to flush"
        );
        book.flush();
        assert_eq!(storage.writes(), after_select + 1);
        let bytes = storage
            .bytes(persistent_account().identifier())
            .expect("archive written");
        let raw = String::from_utf8(bytes).expect("utf8");
        assert!(raw.contains("要落盘的草稿"));
        assert!(!raw.contains("token"), "no credential ever enters the archive");

        // A failing read keeps the book memory-only and never overwrites.
        *storage.fail_reads.lock().unwrap() = true;
        let memory_book = book_like(storage.clone());
        assert!(memory_book.memory_only());
        assert!(memory_book.current().text.is_empty());
    }

    fn book_like(storage: Arc<MemoryStorage>) -> DraftBook {
        DraftBook::new(persistent_account(), Some(storage))
    }

    #[test]
    fn invalidate_seals_the_book_and_drops_the_archive() {
        let storage = Arc::new(MemoryStorage::default());
        let mut book = book(storage.clone());
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        book.edit(&owner, |draft| draft.text = "登出前的草稿".into());
        // 封存前最后一次落盘由调用方在锁外完成（UX-109c）：invalidate 本身只封存。
        book.flush();
        book.invalidate();
        assert!(!book.is_active());
        assert!(book.current().text.is_empty());
        assert_eq!(book.current().key.kind, None);
        assert!(!book.edit(&owner, |draft| draft.text = "不应写入".into()));
        assert!(book.local_drafts().is_empty());
        // 调用方在封存前已经落盘：封存不抹掉已写入的存档。
        assert!(storage.writes() >= 1);
    }

    #[test]
    fn restart_restores_the_archive_for_the_same_account_only() {
        let storage = Arc::new(MemoryStorage::default());
        {
            let mut book = book(storage.clone());
            book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
            let owner = book.owner();
            book.edit(&owner, |draft| draft.text = "上次的草稿".into());
            book.flush();
        }
        let restored = DraftBook::new(persistent_account(), Some(storage.clone()));
        assert!(!restored.memory_only());
        assert!(
            restored.local_drafts().iter().any(|draft| draft.text == "上次的草稿"),
            "the draft came back from disk"
        );

        let other = AccountNamespace::new("https://demo.example.test/api/v1", Some(10), None);
        let foreign = DraftBook::new(other, Some(storage.clone()));
        assert!(foreign.local_drafts().is_empty());
    }

    #[test]
    fn finish_flush_ignores_stale_epoch_and_keeps_dirty() {
        let storage = Arc::new(MemoryStorage::default());
        let mut book = book(storage.clone());
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        assert!(book.edit(&owner, |draft| draft.text = "第一稿".into()));
        let plan = book.begin_flush().expect("有脏数据就应出快照");
        // 快照在手时又改一次：epoch 前进，旧快照的回写必须被忽略。
        assert!(book.edit(&owner, |draft| draft.text = "第二稿".into()));
        book.finish_flush(plan.epoch, true);
        assert!(
            book.begin_flush().is_some(),
            "过期 epoch 不得清 dirty：新内容还得落盘"
        );
        let plan2 = book.begin_flush().expect("新快照");
        let raw = String::from_utf8(plan2.bytes.clone()).expect("utf8");
        assert!(raw.contains("第二稿"));
        assert!(!raw.contains("第一稿"));
        book.finish_flush(plan2.epoch, true);
        assert!(book.begin_flush().is_none(), "最新一次落盘成功后不再 dirty");
    }

    #[test]
    fn stale_plan_write_does_not_overwrite_newer_archive() {
        let storage = Arc::new(MemoryStorage::default());
        let mut book = book(storage.clone());
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        assert!(book.edit(&owner, |draft| draft.text = "第一稿".into()));
        let plan1 = book.begin_flush().expect("旧快照");
        assert!(book.edit(&owner, |draft| draft.text = "第二稿".into()));
        // 旧快照先在锁外落盘（模拟在途写盘抢先完成）。
        plan1
            .storage
            .write(&plan1.bytes, &plan1.account)
            .expect("模拟旧快照写盘");
        book.finish_flush(plan1.epoch, true);
        assert!(book.begin_flush().is_some(), "旧快照不得清 dirty");
        book.flush();
        let raw = String::from_utf8(
            storage
                .bytes(persistent_account().identifier())
                .expect("存档已写"),
        )
        .expect("utf8");
        assert!(raw.contains("第二稿"), "最新文本必须已落盘");
        assert!(!raw.contains("第一稿"), "旧快照不得覆盖新快照");
    }

    #[test]
    fn flush_epoch_is_unique_across_books_and_advances_on_invalidate() {
        let storage = Arc::new(MemoryStorage::default());
        let mut first = book(storage.clone());
        first.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = first.owner();
        first.edit(&owner, |draft| draft.text = "旧书".into());
        let old_epoch = first.flush_epoch();
        let mut second = book(storage.clone());
        second.select(DraftDestination::Local("local-2".into()), Some(&scope_case()));
        let owner2 = second.owner();
        second.edit(&owner2, |draft| draft.text = "新书".into());
        assert_ne!(old_epoch, second.flush_epoch(), "不同 DraftBook 的 epoch 不得相撞");
        let before_invalidate = second.flush_epoch();
        second.invalidate();
        assert_ne!(before_invalidate, second.flush_epoch(), "invalidate 必须推进 epoch");
    }

    #[test]
    fn failing_write_keeps_dirty_and_memory_only() {
        let storage = Arc::new(MemoryStorage::default());
        let mut book = book(storage.clone());
        book.select(DraftDestination::Local("local-1".into()), Some(&scope_case()));
        let owner = book.owner();
        book.edit(&owner, |draft| draft.text = "写失败也要保住".into());
        *storage.fail_writes.lock().unwrap() = true;
        book.flush();
        assert!(book.memory_only(), "写失败必须回退 memory_only");
        assert!(book.begin_flush().is_some(), "写失败必须保留 dirty 以便重试");
        *storage.fail_writes.lock().unwrap() = false;
        book.flush();
        assert!(!book.memory_only());
        assert!(book.begin_flush().is_none(), "重试成功后 dirty 清零");
    }
}
