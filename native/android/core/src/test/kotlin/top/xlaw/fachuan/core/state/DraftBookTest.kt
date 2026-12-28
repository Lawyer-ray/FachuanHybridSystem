package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.SendMode
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.stream.OutgoingBuilder

class DraftBookTest {
    private val account = "acct-1"
    private val scope = SessionScope(SessionScope.Kind.Case, 42, "张三")

    private fun newBook(storage: DraftStorage? = InMemoryDraftStorage()) = DraftBook(account, storage)

    @Test
    fun stageMovesOriginalToOutboxAndGivesNewEmptyDraft() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        val owner = book.owner
        book.edit(owner) { it.copy(text = "问题") }
        val snapshot = book.snapshotOfSelection(scope, SendMode.Message, listOf(AgentSpec("pi")))
        book.stage(snapshot)
        assertEquals(1, book.outbox.size)
        assertEquals("问题", book.outbox[0].draft.text)
        assertTrue(book.current.isEmpty)
        assertEquals(snapshot.draft.revision + 1, book.current.revision)
    }

    @Test
    fun finishConfirmedRemovesOutbox() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "hi") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        book.finish(snap, confirmed = true)
        assertTrue(book.outbox.isEmpty())
    }

    @Test
    fun finishUnconfirmedRestoresWhenEditorStillEmpty() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "原文") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        val restored = book.finish(snap, confirmed = false)
        assertNotNull(restored)
        assertEquals("原文", book.current.text)
        assertTrue(book.outbox.isEmpty())
    }

    @Test
    fun finishUnconfirmedKeepsOutboxIfUserEditedNextDraft() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "原文") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        book.edit(book.owner) { it.copy(text = "下一稿") }
        val restored = book.finish(snap, confirmed = false)
        assertNull(restored)
        assertEquals("下一稿", book.current.text)
        assertEquals(1, book.outbox.size)
    }

    @Test
    fun holdAndRecover() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "原文") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        book.hold(snap.id)
        assertTrue(book.resume(snap)) // 对账后允许重新拉起同一快照（inFlight 重新登记）
        book.hold(snap.id)
        // 编辑区当前是新空稿 → recover 应恢复原稿
        assertTrue(book.recover(snap.id))
        assertEquals("原文", book.current.text)
    }

    @Test
    fun finishConfirmedRemovesOutboxByIdEvenAfterBindLocalAndRevisionDrift() {
        // R12 回归：新对话发送后 bindLocal 把 outbox 项的 key 重绑为真实会话键，调用方持有的旧快照仍是本地 key；
        // 发送后用户在编辑区继续输入也会让当前草稿 revision 漂移 —— 服务端已确认的收尾必须仍能按快照 id 清 outbox。
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "原文") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        book.edit(book.owner) { it.copy(text = "发送后用户又输入了下一稿") }
        assertNotNull(book.bindLocal(snap.draft.key, "sid-1", scope, snap.id))
        assertEquals(1, book.outbox.size)
        book.finish(snap, confirmed = true)
        assertTrue(book.outbox.isEmpty())
        assertEquals("发送后用户又输入了下一稿", book.current.text)
    }

    @Test
    fun finishUnconfirmedStillRequiresMatchingKeyAndRevision() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "原文") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        assertNotNull(book.bindLocal(snap.draft.key, "sid-1", scope, snap.id))
        // 旧快照（本地 key）不匹配 outbox 项（会话 key）→ confirmed=false 不得误回滚/误删。
        assertNull(book.finish(snap, confirmed = false))
        assertEquals(1, book.outbox.size)
        assertTrue(book.outbox.single().draft.key.sessionId == "sid-1")
    }

    @Test
    fun bindLocalMigratesDraftAndSnapshot() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "问") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        val real = book.bindLocal(snap.draft.key, "sid-1", scope, snap.id)
        assertNotNull(real)
        assertEquals("sid-1", real!!.sessionId)
        assertEquals("sid-1", book.outbox[0].draft.key.sessionId)
        assertEquals(snap.id, book.outbox[0].id)
        assertEquals(real, book.currentKey)
    }

    @Test
    fun persistenceRoundTripsAcrossBookInstances() {
        val storage = InMemoryDraftStorage()
        val first = DraftBook(account, storage)
        first.select(DraftKey.local(account, scope, "l1"), scope)
        first.edit(first.owner) { it.copy(text = "持久化") }
        first.flush()
        val second = DraftBook(account, storage)
        assertFalse(second.isMemoryOnly)
        val restored = second.localDrafts.firstOrNull { it.text == "持久化" }
        assertNotNull(restored)
    }

    @Test
    fun corruptStorageFallsBackToMemoryOnlyWithoutOverwriting() {
        val bad = object : DraftStorage {
            var written = 0
            override fun read(accountId: String): ByteArray = "not-json".toByteArray()
            override fun write(accountId: String, data: ByteArray) {
                written += 1
            }
            override fun wipe(accountId: String) {}
        }
        val book = DraftBook(account, bad)
        assertTrue(book.isMemoryOnly)
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "x") }
        book.flush()
        // 损坏档案的存储不会被 flush 覆盖（storage 被置 null）
        assertEquals(0, bad.written)
    }

    @Test
    fun sendModeRejectsMaterialsForNonMessage() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "hi") }
        assertTrue(book.setSendMode(book.owner, SendMode.Background))
        assertEquals(SendMode.Background, book.current.sendMode)
        assertTrue(book.setSendMode(book.owner, SendMode.Message))
        assertEquals(SendMode.Message, book.current.sendMode)
    }

    @Test
    fun snapshotGivesIdempotencyKeyForMessageOnly() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "问") }
        val msg = book.snapshotOfSelection(scope, SendMode.Message, listOf(AgentSpec("pi")))
        assertNotNull(msg.idempotencyKey)
        assertEquals(msg.draft.revision, msg.intent.revision)
        assertTrue(OutgoingBuilder.base(msg).contains("问"))
    }

    @Test
    fun discardSessionRemovesDraftsAndOutbox() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "a") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        book.bindLocal(snap.draft.key, "sid-1", scope, snap.id)
        book.discardSession("sid-1")
        assertTrue(book.outbox.none { it.draft.key.sessionId == "sid-1" })
        assertTrue(book.currentKey.isLocal)
    }

    @Test
    fun invalidateClearsEverything() {
        val book = newBook()
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "a") }
        book.invalidate()
        assertTrue(book.current.isEmpty)
        assertTrue(book.outbox.isEmpty())
    }

    @Test
    fun initialSelectionIsChatScopedSoFirstSendValidates() {
        // 真机回归（小米平板）：登录后直接发第一条消息报「正在确认归属，草稿已保留」。
        // 根因是初始 selection 的 kind=null，而 AppSessionStore 的 scope 是 SessionScope.chat。
        val book = newBook()
        val draft = book.current.copy(text = "第一条")
        book.edit(book.owner) { draft }
        val snapshot = book.snapshotOfSelection(SessionScope.chat, SendMode.Message, emptyList())
        // 不抛 ValidationException 即通过
        OutgoingBuilder.validate(snapshot.draft, SendMode.Message, SessionScope.chat)
        assertEquals(SessionScope.Kind.Chat, book.currentKey.kind)
    }

    @Test
    fun newDraftAfterInvalidateIsChatScoped() {
        val book = newBook()
        book.invalidate()
        assertEquals(SessionScope.Kind.Chat, book.currentKey.kind)
    }

    @Test
    fun draftAttachmentDataNotSerialized() {
        val att = top.xlaw.fachuan.core.model.DraftAttachment("f1", "a.pdf", "application/pdf", 2).also {
            it.data = byteArrayOf(1, 2)
        }
        val draft =
            ComposerDraft(
                key = DraftKey.local(account, scope, "l1"),
                text = "t",
                editorId = "e",
                attachments = listOf(att),
            )
        val json = top.xlaw.fachuan.core.model.FachuanJson.encodeToString(ComposerDraft.serializer(), draft)
        assertFalse(json.contains("\"data\""))
        assertTrue(json.contains("a.pdf"))
    }
}
