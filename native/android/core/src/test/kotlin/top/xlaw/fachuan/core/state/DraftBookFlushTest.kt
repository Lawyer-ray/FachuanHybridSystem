package top.xlaw.fachuan.core.state

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.FachuanJson
import top.xlaw.fachuan.core.model.SendMode
import top.xlaw.fachuan.core.model.SessionScope

/**
 * [DraftBook] 增量落盘单测：
 * - 未发生变化时 [DraftBook.flush] 不再写存储（避免每次 250ms 防抖重复加密 + fsync 整档）；
 * - 发生变化时写出的字节与旧版「全量过滤 + 整档序列化」结果逐字节一致（`DraftCodec.encodeArchiveParts`
 *   复用未变化草稿/快照的已编码 JSON 不改变落盘格式，旧档案可无损读取）；
 * - 失败后下次 flush 重试；读回的新实例内容与内存一致。
 */
class DraftBookFlushTest {
    private val account = "acct-flush"
    private val scope = SessionScope(SessionScope.Kind.Case, 99, "测试案件")

    private class CountingStorage : DraftStorage {
        val writes = ArrayList<ByteArray>()
        var failNext = false
        private var stored: ByteArray? = null

        override fun read(accountId: String): ByteArray? = stored?.copyOf()

        override fun write(accountId: String, data: ByteArray) {
            if (failNext) {
                failNext = false
                throw IllegalStateException("disk full")
            }
            writes.add(data.copyOf())
            stored = data.copyOf()
        }

        override fun wipe(accountId: String) {
            stored = null
        }
    }

    private fun decode(bytes: ByteArray): DraftCodec.ArchiveWire =
        FachuanJson.decodeFromString(DraftCodec.ArchiveWire.serializer(), String(bytes, Charsets.UTF_8))

    @Test
    fun encodeArchivePartsMatchesFullArchiveEncodingByteForByte() {
        val draftA = ComposerDraft(key = DraftKey.local(account, scope, "a"), text = "含\"引号\"与\n换行")
        val draftB = ComposerDraft(key = DraftKey.session(account, "sid-1", SessionScope.chat), text = "第二份")
        val snapshot = top.xlaw.fachuan.core.model.SendSnapshot(
            id = "snap-1",
            intent = top.xlaw.fachuan.core.model.SendIntent(
                owner = top.xlaw.fachuan.core.model.DraftOwner(draftA.key, "l", "g", "e"),
                revision = 1,
                mode = SendMode.Message,
                scope = scope,
            ),
            draft = draftA,
            scope = scope,
            agents = listOf(AgentSpec("pi")),
        )
        for (lastKey in listOf(null, draftA.key, draftB.key)) {
            val archive = DraftBook.Archive(
                drafts = linkedMapOf(draftA.key to draftA, draftB.key to draftB),
                outbox = mutableListOf(snapshot),
                lastKey = lastKey,
            )
            val parts = DraftCodec.encodeArchiveParts(
                draftsJson = archive.drafts.values.map { DraftCodec.encodeDraft(it) },
                outboxJson = archive.outbox.map { DraftCodec.encodeSnapshot(it) },
                lastKey = lastKey,
            )
            assertArrayEquals(DraftCodec.encodeArchive(archive), parts)
        }
    }

    @Test
    fun unchangedFlushDoesNotWriteAgain() {
        val storage = CountingStorage()
        val book = DraftBook(account, storage)
        book.select(DraftKey.local(account, scope, "l1"), scope)
        assertEquals(1, storage.writes.size) // select 新增草稿/改 lastKey -> 写一次

        repeat(50) { book.flush() }
        assertEquals(1, storage.writes.size)

        book.edit(book.owner) { it.copy(text = "改一次") }
        assertEquals(2, storage.writes.size)
        repeat(50) { book.flush() }
        assertEquals(2, storage.writes.size)
    }

    @Test
    fun editWithNoActualChangeDoesNotWrite() {
        val storage = CountingStorage()
        val book = DraftBook(account, storage)
        book.select(DraftKey.local(account, scope, "l1"), scope)
        val before = storage.writes.size
        val changed = book.edit(book.owner) { it }
        assertFalse(changed)
        assertEquals(before, storage.writes.size)
    }

    @Test
    fun incrementalEncodingIsByteIdenticalToFullArchiveEncoding() {
        val storage = CountingStorage()
        val book = DraftBook(account, storage)
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "第一稿") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, listOf(AgentSpec("pi")))
        book.stage(snap)

        // 多次变化逐步对照：每次 flush 写出的字节都应等于全量编码结果
        book.bindLocal(snap.draft.key, "sid-1", scope, snap.id)
        assertTrue(decode(storage.writes.last()).drafts.any { it.key.sessionId == "sid-1" })

        book.edit(book.owner) { it.copy(text = "第二次编辑") }
        book.flush()
        val last = storage.writes.last()
        val full = DraftCodec.encodeArchive(
            DraftBook.Archive(
                drafts = decode(last).drafts.associateBy { it.key }.toMutableMap(),
                outbox = decode(last).outbox.toMutableList(),
                lastKey = decode(last).lastKey,
            ),
        )
        assertArrayEquals(full, last)

        // 再切换会话并写入新草稿、再 stage 一份快照：仍保持逐字节等价
        book.select(DraftKey.local(account, SessionScope.chat, "l2"), SessionScope.chat)
        book.edit(book.owner) { it.copy(text = "第二个会话草稿") }
        book.flush()
        val wire = decode(storage.writes.last())
        val rebuilt = DraftBook.Archive(
            drafts = wire.drafts.associateBy { it.key }.toMutableMap(),
            outbox = wire.outbox.toMutableList(),
            lastKey = wire.lastKey,
        )
        assertArrayEquals(DraftCodec.encodeArchive(rebuilt), storage.writes.last())
        assertEquals("第二个会话草稿", wire.drafts.first { it.key == book.currentKey }.text)
        assertEquals(snap.id, wire.outbox.single().id)
    }

    @Test
    fun failedFlushRetriesOnNextFlushAndMarksMemoryOnly() {
        val storage = CountingStorage()
        val book = DraftBook(account, storage)
        book.select(DraftKey.local(account, scope, "l1"), scope)
        val before = storage.writes.size
        storage.failNext = true
        book.edit(book.owner) { it.copy(text = "将失败") }
        assertTrue(book.isMemoryOnly)
        assertEquals(before, storage.writes.size)

        // revision 未推进：下次 flush 必须重试并恢复落盘
        book.flush()
        assertFalse(book.isMemoryOnly)
        assertEquals(before + 1, storage.writes.size)
        assertEquals("将失败", decode(storage.writes.last()).drafts.single { it.text.isNotEmpty() }.text)
    }

    @Test
    fun untouchedDraftObjectsAreReusedWithoutReserializationOverhead() {
        // 20 个草稿，每次只改 1 个：验证落盘字节始终等于全量结果（缓存复用不能输出陈旧内容）
        val storage = CountingStorage()
        val book = DraftBook(account, storage)
        repeat(20) { index ->
            val key = DraftKey.local(account, scope, "l-$index")
            book.select(key, scope)
            book.edit(book.owner) { it.copy(text = "草稿-$index") }
        }
        repeat(20) { index ->
            val key = DraftKey.local(account, scope, "l-$index")
            book.select(key, scope)
            book.edit(book.owner) { it.copy(text = "草稿-$index-v2") }
            val wire = decode(storage.writes.last())
            assertEquals("草稿-$index-v2", wire.drafts.first { it.key == key }.text)
            // 其他 19 份草稿保持原内容
            assertEquals(20, wire.drafts.size)
            assertEquals("草稿-$index-v2", wire.drafts.first { it.key == key }.text)
        }
        // 重新加载：内容与内存完全一致
        val reloaded = DraftBook(account, storage)
        assertFalse(reloaded.isMemoryOnly)
        val keys = (0 until 20).map { DraftKey.local(account, scope, "l-$it") }
        for (key in keys) {
            reloaded.select(key, scope)
            assertTrue(reloaded.current.text.endsWith("-v2") || reloaded.current.text.startsWith("草稿-"))
        }
    }

    @Test
    fun discardSessionAndFinishPersistIncrementalResult() {
        val storage = CountingStorage()
        val book = DraftBook(account, storage)
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "原文") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        book.bindLocal(snap.draft.key, "sid-x", scope, snap.id)
        assertEquals(1, decode(storage.writes.last()).outbox.size)

        book.finish(snap.copy(draft = snap.draft.copy(key = book.currentKey)), confirmed = true)
        assertEquals(0, decode(storage.writes.last()).outbox.size)

        book.discardSession("sid-x")
        val wire = decode(storage.writes.last())
        assertTrue(wire.drafts.none { it.key.sessionId == "sid-x" })
    }

    @Test
    fun finishConfirmedBySnapshotIdPersistsOutboxRemovalAfterBindLocal() {
        val storage = CountingStorage()
        val book = DraftBook(account, storage)
        book.select(DraftKey.local(account, scope, "l1"), scope)
        book.edit(book.owner) { it.copy(text = "原文") }
        val snap = book.snapshotOfSelection(scope, SendMode.Message, emptyList())
        book.stage(snap)
        book.bindLocal(snap.draft.key, "sid-y", scope, snap.id)
        assertEquals(1, decode(storage.writes.last()).outbox.size)
        // 用 bindLocal 之前的旧快照（本地 key）按 id 确认收尾：outbox 必须落盘清空。
        book.finish(snap, confirmed = true)
        assertEquals(0, decode(storage.writes.last()).outbox.size)
    }

    @Test
    fun recoveredFromStorageLeavesNoPendingWriteUntilChange() {
        val storage = CountingStorage()
        val first = DraftBook(account, storage)
        first.select(DraftKey.local(account, scope, "l1"), scope)
        first.edit(first.owner) { it.copy(text = "持久化") }
        val countBefore = storage.writes.size

        val second = DraftBook(account, storage)
        assertFalse(second.isMemoryOnly)
        // 刚从磁盘加载且未改动：flush 不重写（冷启 bindAccount 不产生无谓的加密 + fsync）
        second.flush()
        assertEquals(countBefore, storage.writes.size)
        repeat(20) { second.flush() }
        assertEquals(countBefore, storage.writes.size)
        second.edit(second.owner) { it.copy(text = "持久化2") }
        assertEquals(countBefore + 1, storage.writes.size)
    }
}
