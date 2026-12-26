package top.xlaw.fachuan.data.cache

import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.FachuanJson
import top.xlaw.fachuan.core.security.AesGcmCryptoProvider
import top.xlaw.fachuan.core.security.CryptoProvider

/**
 * [SessionCacheRepository] 单测（纯 JVM，Fake DAO + 内存 AES-GCM 替身）：
 * - 未变化行不重复加密/写库（200 条会话仅写一次，二次保存 0 次加密）；
 * - 只 upsert 变化/新增行；
 * - 明文敏感列（role/tool_name/created_at）不再明文落列，且旧明文行向后兼容可读；
 * - deleteSession 按会话清理两张表；clearAll 清空并重置指纹。
 */
class SessionCacheRepositoryTest {
    private class CountingCrypto(delegate: CryptoProvider) : CryptoProvider {
        var encryptCalls = 0
        var decryptCalls = 0
        private val inner = delegate
        override fun encrypt(plaintext: String): String {
            encryptCalls += 1
            return inner.encrypt(plaintext)
        }

        override fun decrypt(ciphertext: String): String {
            decryptCalls += 1
            return inner.decrypt(ciphertext)
        }
    }

    private class FakeSessionCacheDao : SessionCacheDao {
        val sessions = LinkedHashMap<String, CachedSessionEntity>()
        val messages = LinkedHashMap<Pair<String, Int>, CachedMessageEntity>()
        var upsertSessionCalls = 0
        var upsertMessageCalls = 0
        var upsertSessionRows = 0
        var upsertMessageRows = 0

        override suspend fun upsertSessions(rows: List<CachedSessionEntity>) {
            upsertSessionCalls += 1
            upsertSessionRows += rows.size
            rows.forEach { sessions[it.sessionId] = it }
        }

        override suspend fun latestSessions(limit: Int): List<CachedSessionEntity> =
            sessions.values.sortedByDescending { it.updatedAt }.take(limit)

        override suspend fun sessionsByIds(sessionIds: List<String>): List<CachedSessionEntity> =
            sessionIds.mapNotNull { sessions[it] }

        override suspend fun upsertMessages(rows: List<CachedMessageEntity>) {
            upsertMessageCalls += 1
            upsertMessageRows += rows.size
            rows.forEach { messages[it.sessionId to it.messageId] = it }
        }

        override suspend fun latestMessages(sessionId: String, limit: Int): List<CachedMessageEntity> =
            messages.values.filter { it.sessionId == sessionId }.sortedByDescending { it.messageId }.take(limit)

        override suspend fun messagesByIds(sessionId: String, messageIds: List<Int>): List<CachedMessageEntity> =
            messageIds.mapNotNull { messages[sessionId to it] }

        override suspend fun clearSessions() {
            sessions.clear()
        }

        override suspend fun clearMessages() {
            messages.clear()
        }

        override suspend fun deleteSession(sessionId: String) {
            sessions.remove(sessionId)
        }

        override suspend fun deleteMessagesForSession(sessionId: String) {
            messages.keys.filter { it.first == sessionId }.forEach { messages.remove(it) }
        }
    }

    private fun crypto() = CountingCrypto(AesGcmCryptoProvider(ByteArray(32) { (it + 7).toByte() }))

    private fun session(id: String, updatedAt: String = "2026-12-26T10:00:00Z") = AgentSession(
        sessionId = id,
        title = "案件标题-$id",
        scopeName = "张三诉李四",
        llmModel = "gpt-5",
        createdAt = "2026-12-26T09:00:00Z",
        updatedAt = updatedAt,
    )

    private fun history(messageId: Int, content: String = "正文-$messageId") = AgentHistoryMessage(
        messageId = messageId,
        role = "assistant",
        content = content,
        toolName = "search_case",
        agentKind = "pi",
        rating = "up",
        createdAt = "2026-12-26T10:0$messageId:00Z",
        metadata = buildJsonObject { put("finish_reason", JsonPrimitive("ok")) },
    )

    @Test
    fun saveSessionsEncryptsOnlyChangedRows() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        val sessions = (1..200).map { session("s-$it") }

        repo.saveSessions(sessions)
        assertEquals(200, crypto.encryptCalls)
        assertEquals(200, dao.upsertSessionRows)

        // 完全相同的内容再保存：不应触发任何加密/写库
        repo.saveSessions(sessions)
        assertEquals(200, crypto.encryptCalls)
        assertEquals(200, dao.upsertSessionRows)
        assertEquals(1, dao.upsertSessionCalls)

        // 仅 1 条变化：只加密/写那 1 条
        val updated = sessions.toMutableList().also { it[42] = it[42].copy(title = "标题已改") }
        repo.saveSessions(updated)
        assertEquals(201, crypto.encryptCalls)
        assertEquals(201, dao.upsertSessionRows)
        assertEquals(2, dao.upsertSessionCalls)

        val loaded = repo.loadSessions(limit = 200)
        assertEquals(200, loaded.size)
        assertEquals("标题已改", loaded.first { it.sessionId == "s-43" }.title)
    }

    @Test
    fun newRepositoryInstanceSkipsRowsAlreadyPersisted() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val sessions = (1..50).map { session("s-$it") }
        SessionCacheRepository(dao, crypto).saveSessions(sessions)
        val firstEncrypts = crypto.encryptCalls
        assertEquals(50, firstEncrypts)

        // 冷启新实例没有内存指纹：通过解密旧行比对，未变化仍不重写
        val cold = SessionCacheRepository(dao, crypto)
        cold.saveSessions(sessions)
        assertEquals(firstEncrypts, crypto.encryptCalls)
        assertEquals(1, dao.upsertSessionCalls)

        // 只有真正变化的 1 条被重写
        cold.saveSessions(sessions.map { if (it.sessionId == "s-7") it.copy(title = "新标题") else it })
        assertEquals(firstEncrypts + 1, crypto.encryptCalls)
        assertEquals(51, dao.upsertSessionRows)
    }

    @Test
    fun saveHistoryEncryptsOnlyChangedMessagesAndKeepsEncryptedColumnsContract() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        val rows = (1..200).map { history(it) }

        repo.saveHistory("sess-1", rows)
        assertEquals(400, crypto.encryptCalls) // 每行 content + metadata 两列加密
        assertEquals(200, dao.upsertMessageRows)

        repo.saveHistory("sess-1", rows)
        assertEquals(400, crypto.encryptCalls)

        repo.saveHistory("sess-1", rows.map { if (it.messageId == 88) it.copy(content = "已编辑") else it })
        assertEquals(402, crypto.encryptCalls)
        assertEquals(201, dao.upsertMessageRows)

        // 明文列不再承载 role/tool_name/created_at；密文列不含明文正文
        val entity = dao.messages["sess-1" to 88]!!
        assertEquals("", entity.role)
        assertEquals("", entity.toolName)
        assertEquals("", entity.createdAt)
        assertFalse(entity.contentCipher.contains("已编辑"))
        assertFalse(entity.metadataCipher.contains("search_case"))
        assertNotEquals(entity.contentCipher, rows[87].content)

        val loaded = repo.loadHistory("sess-1", limit = 200)
        assertEquals(200, loaded.size)
        val edited = loaded.first { it.messageId == 88 }
        assertEquals("已编辑", edited.content)
        assertEquals("assistant", edited.role)
        assertEquals("search_case", edited.toolName)
        assertEquals("2026-12-26T10:088:00Z", edited.createdAt)
        assertEquals("pi", edited.agentKind)
        assertEquals("up", edited.rating)
        assertEquals("ok", edited.metadata?.get("finish_reason")?.let { (it as JsonPrimitive).content })
    }

    @Test
    fun coldStartHistorySaveSkipsUnchangedRows() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val rows = (1..20).map { history(it) }
        SessionCacheRepository(dao, crypto).saveHistory("sess-1", rows)
        val encryptsAfterFirst = crypto.encryptCalls
        val rowsAfterFirst = dao.upsertMessageRows

        // 新实例（冷启，无内存指纹）：解密旧行比对后未变化不重写
        val cold = SessionCacheRepository(dao, crypto)
        cold.saveHistory("sess-1", rows)
        assertEquals(encryptsAfterFirst, crypto.encryptCalls)
        assertEquals(rowsAfterFirst, dao.upsertMessageRows)

        // 发生变化时只加密/写变化的 1 行
        cold.saveHistory("sess-1", rows.map { if (it.messageId == 3) it.copy(rating = "down") else it })
        assertEquals(encryptsAfterFirst + 2, crypto.encryptCalls)
        assertEquals(rowsAfterFirst + 1, dao.upsertMessageRows)
        assertEquals(
            "down",
            dao.messages["sess-1" to 3]?.let {
                cold.loadHistory("sess-1").first { m -> m.messageId == 3 }.rating
            },
        )
    }

    @Test
    fun failedUpsertDoesNotPoisonFingerprintCache() = runTest {
        val dao = object : SessionCacheDao by FakeSessionCacheDao() {
            var fail = true
            val backing = FakeSessionCacheDao()
            override suspend fun upsertSessions(rows: List<CachedSessionEntity>) {
                if (fail) throw RuntimeException("db locked")
                backing.upsertSessions(rows)
            }

            override suspend fun sessionsByIds(sessionIds: List<String>): List<CachedSessionEntity> = emptyList()
            override suspend fun latestSessions(limit: Int): List<CachedSessionEntity> = emptyList()
        }
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        val s = session("s-1")
        try {
            repo.saveSessions(listOf(s))
        } catch (_: RuntimeException) {
        }
        dao.fail = false
        repo.saveSessions(listOf(s))
        // 第一次写库失败没有把指纹记成已持久化：第二次必须真正写入
        assertEquals(2, crypto.encryptCalls)
    }

    @Test
    fun legacyPlaintextColumnsStillReadable() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        // 旧版写入的行：明文列有值，metadata_cipher 只含 metadata/agentKind/rating
        val legacyRaw = """{"metadata":{"finish_reason":"ok"},"agentKind":"pi"}"""
        dao.messages["sess-1" to 5] = CachedMessageEntity(
            sessionId = "sess-1",
            messageId = 5,
            contentCipher = crypto.encrypt("旧正文"),
            role = "assistant",
            toolName = "legacy_tool",
            metadataCipher = crypto.encrypt(legacyRaw),
            createdAt = "2026-12-25T08:00:00Z",
        )
        val loaded = SessionCacheRepository(dao, crypto).loadHistory("sess-1")
        assertEquals(1, loaded.size)
        assertEquals("assistant", loaded[0].role)
        assertEquals("legacy_tool", loaded[0].toolName)
        assertEquals("2026-12-25T08:00:00Z", loaded[0].createdAt)
        assertEquals("旧正文", loaded[0].content)
        assertEquals("pi", loaded[0].agentKind)
    }

    @Test
    fun deleteSessionRemovesOnlyThatSessionRowsAndClearsFingerprints() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        repo.saveSessions(listOf(session("keep"), session("drop")))
        repo.saveHistory("keep", listOf(history(1)))
        repo.saveHistory("drop", listOf(history(1), history(2)))

        repo.deleteSession("drop")

        assertEquals(setOf("keep"), dao.sessions.keys)
        assertEquals(setOf("keep" to 1), dao.messages.keys)
        assertTrue(repo.loadHistory("drop").isEmpty())

        // 指纹随删除清理：再次写入同一会话必须重新落库
        val beforeRows = dao.upsertMessageRows
        repo.saveHistory("drop", listOf(history(1)))
        assertEquals(beforeRows + 1, dao.upsertMessageRows)

        val beforeSessionRows = dao.upsertSessionRows
        repo.saveSessions(listOf(session("drop")))
        assertEquals(beforeSessionRows + 1, dao.upsertSessionRows)
    }

    @Test
    fun clearAllEmptiesTablesAndFingerprints() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        repo.saveSessions(listOf(session("s-1")))
        repo.saveHistory("s-1", listOf(history(1)))
        repo.clearAll()
        assertTrue(dao.sessions.isEmpty())
        assertTrue(dao.messages.isEmpty())

        repo.saveSessions(listOf(session("s-1")))
        assertEquals(2, dao.upsertSessionRows)
        repo.saveHistory("s-1", listOf(history(1)))
        assertEquals(2, dao.upsertMessageRows)
    }

    @Test
    fun encryptedSessionJsonRoundTripsAllFields() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        val original = AgentSession(
            sessionId = "sess-xyz",
            title = "机密标题",
            status = "active",
            llmModel = "claude",
            agentKind = "pydantic-ai",
            caseId = 42,
            scopeName = "张三诉李四",
            createdAt = "2026-12-26T01:00:00Z",
            updatedAt = "2026-12-26T02:00:00Z",
        )
        repo.saveSessions(listOf(original))
        val entity = dao.sessions["sess-xyz"]!!
        assertFalse(entity.titleCipher.contains("机密标题"))
        assertFalse(entity.titleCipher.contains("张三诉李四"))
        assertEquals("2026-12-26T02:00:00Z", entity.updatedAt)
        val loaded = repo.loadSessions().single()
        assertEquals(original, loaded)
        // 明文 JSON 编码可反解（作为指纹基线）
        assertEquals(
            FachuanJson.encodeToString(AgentSession.serializer(), original),
            FachuanJson.encodeToString(AgentSession.serializer(), loaded),
        )
    }
}
