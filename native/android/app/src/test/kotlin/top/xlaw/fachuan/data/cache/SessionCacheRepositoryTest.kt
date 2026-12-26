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
 * - deleteSession 按会话清理两张表；clearAccount 按账号清理；clearAll 清空并重置指纹；
 * - **账号隔离（安全审计 C-01）**：跨账号会话/历史互不可见、同 session_id 互不覆盖、
 *   clearAccount 不影响其它账号、指纹缓存按账号分桶、deprecated 无账号重载只读写 `__legacy__`。
 */
class SessionCacheRepositoryTest {
    private val accountA = "acct-aaaaaaaaaaaaaaaa"
    private val accountB = "acct-bbbbbbbbbbbbbbbb"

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
        val sessions = LinkedHashMap<Pair<String, String>, CachedSessionEntity>()
        val messages = LinkedHashMap<Triple<String, String, Int>, CachedMessageEntity>()
        var upsertSessionCalls = 0
        var upsertMessageCalls = 0
        var upsertSessionRows = 0
        var upsertMessageRows = 0

        override suspend fun upsertSessions(rows: List<CachedSessionEntity>) {
            upsertSessionCalls += 1
            upsertSessionRows += rows.size
            rows.forEach { sessions[it.accountId to it.sessionId] = it }
        }

        override suspend fun latestSessions(accountId: String, limit: Int): List<CachedSessionEntity> = sessions.values
            .filter { it.accountId == accountId }
            .sortedByDescending { it.updatedAt }
            .take(limit)

        override suspend fun sessionsByIds(accountId: String, sessionIds: List<String>): List<CachedSessionEntity> =
            sessionIds.mapNotNull { sessions[accountId to it] }

        override suspend fun upsertMessages(rows: List<CachedMessageEntity>) {
            upsertMessageCalls += 1
            upsertMessageRows += rows.size
            rows.forEach { messages[Triple(it.accountId, it.sessionId, it.messageId)] = it }
        }

        override suspend fun latestMessages(
            accountId: String,
            sessionId: String,
            limit: Int,
        ): List<CachedMessageEntity> = messages.values
            .filter { it.accountId == accountId && it.sessionId == sessionId }
            .sortedByDescending { it.messageId }
            .take(limit)

        override suspend fun messagesByIds(
            accountId: String,
            sessionId: String,
            messageIds: List<Int>,
        ): List<CachedMessageEntity> = messageIds.mapNotNull { messages[Triple(accountId, sessionId, it)] }

        override suspend fun clearSessions(accountId: String) {
            sessions.keys.filter { it.first == accountId }.forEach { sessions.remove(it) }
        }

        override suspend fun clearMessages(accountId: String) {
            messages.keys.filter { it.first == accountId }.forEach { messages.remove(it) }
        }

        override suspend fun deleteSession(accountId: String, sessionId: String) {
            sessions.remove(accountId to sessionId)
        }

        override suspend fun deleteMessagesForSession(accountId: String, sessionId: String) {
            messages.keys
                .filter { it.first == accountId && it.second == sessionId }
                .forEach { messages.remove(it) }
        }

        override suspend fun clearAllSessions() {
            sessions.clear()
        }

        override suspend fun clearAllMessages() {
            messages.clear()
        }
    }

    private fun crypto() = CountingCrypto(AesGcmCryptoProvider(ByteArray(32) { (it + 7).toByte() }))

    private fun session(id: String, updatedAt: String = "2026-12-26T10:00:00Z", title: String = "案件标题-$id") =
        AgentSession(
            sessionId = id,
            title = title,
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

        repo.saveSessions(accountA, sessions)
        assertEquals(200, crypto.encryptCalls)
        assertEquals(200, dao.upsertSessionRows)

        // 完全相同的内容再保存：不应触发任何加密/写库
        repo.saveSessions(accountA, sessions)
        assertEquals(200, crypto.encryptCalls)
        assertEquals(200, dao.upsertSessionRows)
        assertEquals(1, dao.upsertSessionCalls)

        // 仅 1 条变化：只加密/写那 1 条
        val updated = sessions.toMutableList().also { it[42] = it[42].copy(title = "标题已改") }
        repo.saveSessions(accountA, updated)
        assertEquals(201, crypto.encryptCalls)
        assertEquals(201, dao.upsertSessionRows)
        assertEquals(2, dao.upsertSessionCalls)

        val loaded = repo.loadSessions(accountA, limit = 200)
        assertEquals(200, loaded.size)
        assertEquals("标题已改", loaded.first { it.sessionId == "s-43" }.title)
    }

    @Test
    fun newRepositoryInstanceSkipsRowsAlreadyPersisted() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val sessions = (1..50).map { session("s-$it") }
        SessionCacheRepository(dao, crypto).saveSessions(accountA, sessions)
        val firstEncrypts = crypto.encryptCalls
        assertEquals(50, firstEncrypts)

        // 冷启新实例没有内存指纹：通过解密旧行比对，未变化仍不重写
        val cold = SessionCacheRepository(dao, crypto)
        cold.saveSessions(accountA, sessions)
        assertEquals(firstEncrypts, crypto.encryptCalls)
        assertEquals(1, dao.upsertSessionCalls)

        // 只有真正变化的 1 条被重写
        cold.saveSessions(accountA, sessions.map { if (it.sessionId == "s-7") it.copy(title = "新标题") else it })
        assertEquals(firstEncrypts + 1, crypto.encryptCalls)
        assertEquals(51, dao.upsertSessionRows)
    }

    @Test
    fun saveHistoryEncryptsOnlyChangedMessagesAndKeepsEncryptedColumnsContract() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        val rows = (1..200).map { history(it) }

        repo.saveHistory(accountA, "sess-1", rows)
        assertEquals(400, crypto.encryptCalls) // 每行 content + metadata 两列加密
        assertEquals(200, dao.upsertMessageRows)

        repo.saveHistory(accountA, "sess-1", rows)
        assertEquals(400, crypto.encryptCalls)

        repo.saveHistory(accountA, "sess-1", rows.map { if (it.messageId == 88) it.copy(content = "已编辑") else it })
        assertEquals(402, crypto.encryptCalls)
        assertEquals(201, dao.upsertMessageRows)

        // 明文列不再承载 role/tool_name/created_at；密文列不含明文正文
        val entity = dao.messages[Triple(accountA, "sess-1", 88)]!!
        assertEquals(accountA, entity.accountId)
        assertEquals("", entity.role)
        assertEquals("", entity.toolName)
        assertEquals("", entity.createdAt)
        assertFalse(entity.contentCipher.contains("已编辑"))
        assertFalse(entity.metadataCipher.contains("search_case"))
        assertNotEquals(entity.contentCipher, rows[87].content)

        val loaded = repo.loadHistory(accountA, "sess-1", limit = 200)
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
        SessionCacheRepository(dao, crypto).saveHistory(accountA, "sess-1", rows)
        val encryptsAfterFirst = crypto.encryptCalls
        val rowsAfterFirst = dao.upsertMessageRows

        // 新实例（冷启，无内存指纹）：解密旧行比对后未变化不重写
        val cold = SessionCacheRepository(dao, crypto)
        cold.saveHistory(accountA, "sess-1", rows)
        assertEquals(encryptsAfterFirst, crypto.encryptCalls)
        assertEquals(rowsAfterFirst, dao.upsertMessageRows)

        // 发生变化时只加密/写变化的 1 行
        cold.saveHistory(accountA, "sess-1", rows.map { if (it.messageId == 3) it.copy(rating = "down") else it })
        assertEquals(encryptsAfterFirst + 2, crypto.encryptCalls)
        assertEquals(rowsAfterFirst + 1, dao.upsertMessageRows)
        assertEquals(
            "down",
            dao.messages[Triple(accountA, "sess-1", 3)]?.let {
                cold.loadHistory(accountA, "sess-1").first { m -> m.messageId == 3 }.rating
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

            override suspend fun sessionsByIds(accountId: String, sessionIds: List<String>): List<CachedSessionEntity> =
                emptyList()

            override suspend fun latestSessions(accountId: String, limit: Int): List<CachedSessionEntity> = emptyList()
        }
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        val s = session("s-1")
        try {
            repo.saveSessions(accountA, listOf(s))
        } catch (_: RuntimeException) {
        }
        dao.fail = false
        repo.saveSessions(accountA, listOf(s))
        // 第一次写库失败没有把指纹记成已持久化：第二次必须真正写入
        assertEquals(2, crypto.encryptCalls)
    }

    @Test
    fun legacyPlaintextColumnsStillReadable() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        // 旧版写入的行：明文列有值，metadata_cipher 只含 metadata/agentKind/rating
        val legacyRaw = """{"metadata":{"finish_reason":"ok"},"agentKind":"pi"}"""
        dao.messages[Triple(accountA, "sess-1", 5)] = CachedMessageEntity(
            accountId = accountA,
            sessionId = "sess-1",
            messageId = 5,
            contentCipher = crypto.encrypt("旧正文"),
            role = "assistant",
            toolName = "legacy_tool",
            metadataCipher = crypto.encrypt(legacyRaw),
            createdAt = "2026-12-25T08:00:00Z",
        )
        val loaded = SessionCacheRepository(dao, crypto).loadHistory(accountA, "sess-1")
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
        repo.saveSessions(accountA, listOf(session("keep"), session("drop")))
        repo.saveHistory(accountA, "keep", listOf(history(1)))
        repo.saveHistory(accountA, "drop", listOf(history(1), history(2)))

        repo.deleteSession(accountA, "drop")

        assertEquals(setOf(accountA to "keep"), dao.sessions.keys)
        assertEquals(setOf(Triple(accountA, "keep", 1)), dao.messages.keys)
        assertTrue(repo.loadHistory(accountA, "drop").isEmpty())

        // 指纹随删除清理：再次写入同一会话必须重新落库
        val beforeRows = dao.upsertMessageRows
        repo.saveHistory(accountA, "drop", listOf(history(1)))
        assertEquals(beforeRows + 1, dao.upsertMessageRows)

        val beforeSessionRows = dao.upsertSessionRows
        repo.saveSessions(accountA, listOf(session("drop")))
        assertEquals(beforeSessionRows + 1, dao.upsertSessionRows)
    }

    @Test
    fun clearAccountRemovesOnlyThatAccountsRowsAndFingerprints() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        repo.saveSessions(accountA, listOf(session("s-1")))
        repo.saveHistory(accountA, "s-1", listOf(history(1)))
        repo.saveSessions(accountB, listOf(session("s-1"), session("s-2")))
        repo.saveHistory(accountB, "s-1", listOf(history(1), history(2)))

        repo.clearAccount(accountA)

        assertTrue(dao.sessions.keys.none { it.first == accountA })
        assertTrue(dao.messages.keys.none { it.first == accountA })
        assertTrue(repo.loadSessions(accountA).isEmpty())
        assertTrue(repo.loadHistory(accountA, "s-1").isEmpty())
        assertEquals(listOf("s-1", "s-2"), repo.loadSessions(accountB).map { it.sessionId }.sorted())
        assertEquals(2, repo.loadHistory(accountB, "s-1").size)

        // A 的指纹随 clearAccount 清理：再次写入必须重新落库；B 的指纹仍有效不受影响
        val sessionRowsBefore = dao.upsertSessionRows
        val messageRowsBefore = dao.upsertMessageRows
        repo.saveSessions(accountB, listOf(session("s-1"), session("s-2")))
        repo.saveHistory(accountB, "s-1", listOf(history(1), history(2)))
        assertEquals(sessionRowsBefore, dao.upsertSessionRows)
        assertEquals(messageRowsBefore, dao.upsertMessageRows)

        repo.saveSessions(accountA, listOf(session("s-1")))
        repo.saveHistory(accountA, "s-1", listOf(history(1)))
        assertEquals(sessionRowsBefore + 1, dao.upsertSessionRows)
        assertEquals(messageRowsBefore + 1, dao.upsertMessageRows)
    }

    @Test
    fun clearAllEmptiesTablesAndFingerprints() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        repo.saveSessions(accountA, listOf(session("s-1")))
        repo.saveHistory(accountA, "s-1", listOf(history(1)))
        repo.clearAll()
        assertTrue(dao.sessions.isEmpty())
        assertTrue(dao.messages.isEmpty())

        repo.saveSessions(accountA, listOf(session("s-1")))
        assertEquals(2, dao.upsertSessionRows)
        repo.saveHistory(accountA, "s-1", listOf(history(1)))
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
        repo.saveSessions(accountA, listOf(original))
        val entity = dao.sessions[accountA to "sess-xyz"]!!
        assertFalse(entity.titleCipher.contains("机密标题"))
        assertFalse(entity.titleCipher.contains("张三诉李四"))
        assertEquals("2026-12-26T02:00:00Z", entity.updatedAt)
        assertEquals(accountA, entity.accountId)
        val loaded = repo.loadSessions(accountA).single()
        assertEquals(original, loaded)
        // 明文 JSON 编码可反解（作为指纹基线）
        assertEquals(
            FachuanJson.encodeToString(AgentSession.serializer(), original),
            FachuanJson.encodeToString(AgentSession.serializer(), loaded),
        )
    }

    // ── 安全审计 C-01：账号命名空间隔离 ──────────────────────────────────

    @Test
    fun sessionsAreIsolatedPerAccountEvenWithSameSessionId() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)

        repo.saveSessions(accountA, listOf(session("shared", title = "A 律师的会话")))
        repo.saveSessions(accountB, listOf(session("shared", title = "B 律师的会话")))
        // 同 session_id 分属两个账号：各自一行，互不覆盖
        assertEquals(2, dao.sessions.size)
        assertEquals(listOf("A 律师的会话"), repo.loadSessions(accountA).map { it.title })
        assertEquals(listOf("B 律师的会话"), repo.loadSessions(accountB).map { it.title })
        // 未写入的账号读不到任何会话
        assertTrue(repo.loadSessions("acct-cccccccccccccccc").isEmpty())
    }

    @Test
    fun sameSessionHistoryIsIsolatedPerAccountAndDeleteOnlyTouchesOwnAccount() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)

        repo.saveHistory(accountA, "sess-1", listOf(history(1, "A 的正文"), history(2, "A 的第二条")))
        repo.saveHistory(accountB, "sess-1", listOf(history(1, "B 的正文"), history(2, "B 的第二条")))
        assertEquals(4, dao.messages.size)

        assertEquals(listOf("A 的正文", "A 的第二条"), repo.loadHistory(accountA, "sess-1").map { it.content })
        assertEquals(listOf("B 的正文", "B 的第二条"), repo.loadHistory(accountB, "sess-1").map { it.content })
        assertTrue(repo.loadHistory("acct-cccccccccccccccc", "sess-1").isEmpty())

        repo.deleteSession(accountA, "sess-1")
        assertTrue(repo.loadHistory(accountA, "sess-1").isEmpty())
        assertEquals(listOf("B 的正文", "B 的第二条"), repo.loadHistory(accountB, "sess-1").map { it.content })
    }

    @Test
    fun fingerprintsAreScopedPerAccount() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)
        val sameSession = session("s-1", title = "同名不同人")
        val sameHistory = listOf(history(1, "同文不同人"))

        repo.saveSessions(accountA, listOf(sameSession))
        repo.saveSessions(accountB, listOf(sameSession))
        // 同一份内容在两个账号下都要落库（指纹键带 accountId，不能互相跳过）
        assertEquals(2, dao.upsertSessionRows)
        repo.saveHistory(accountA, "s-1", sameHistory)
        repo.saveHistory(accountB, "s-1", sameHistory)
        assertEquals(2, dao.upsertMessageRows)
        assertEquals(2, dao.sessions.size)
        assertEquals(2, dao.messages.size)
    }

    @Test
    fun legacyOverloadsOnlyTouchReservedLegacyNamespace() = runTest {
        val dao = FakeSessionCacheDao()
        val crypto = crypto()
        val repo = SessionCacheRepository(dao, crypto)

        @Suppress("DEPRECATION")
        run {
            repo.saveSessions(listOf(session("legacy-s")))
            repo.saveHistory("legacy-s", listOf(history(1, "旧口径正文")))
        }

        // 旧口径只写 __legacy__，任何真实账号命名空间都读不到
        assertEquals(LEGACY_CACHE_ACCOUNT_ID to "legacy-s", dao.sessions.keys.single())
        assertTrue(repo.loadSessions(accountA).isEmpty())
        assertTrue(repo.loadHistory(accountA, "legacy-s").isEmpty())
        @Suppress("DEPRECATION")
        run {
            assertEquals(listOf("legacy-s"), repo.loadSessions().map { it.sessionId })
            assertEquals(listOf("旧口径正文"), repo.loadHistory("legacy-s").map { it.content })
        }

        // 真实账号写入不影响 legacy 命名空间，反之亦然
        repo.saveSessions(accountA, listOf(session("legacy-s", title = "真账号")))
        repo.saveHistory(accountA, "legacy-s", listOf(history(1, "真账号正文")))
        assertEquals(listOf("真账号"), repo.loadSessions(accountA).map { it.title })
        assertEquals(listOf("真账号正文"), repo.loadHistory(accountA, "legacy-s").map { it.content })
        @Suppress("DEPRECATION")
        run {
            assertEquals(listOf("案件标题-legacy-s"), repo.loadSessions().map { it.title })
            assertEquals(listOf("旧口径正文"), repo.loadHistory("legacy-s").map { it.content })
        }

        // clearAccount(__legacy__) 只清 legacy，不动真实账号
        repo.clearAccount(LEGACY_CACHE_ACCOUNT_ID)
        @Suppress("DEPRECATION")
        run {
            assertTrue(repo.loadSessions().isEmpty())
            assertTrue(repo.loadHistory("legacy-s").isEmpty())
        }
        assertEquals(listOf("真账号"), repo.loadSessions(accountA).map { it.title })
        assertEquals(listOf("真账号正文"), repo.loadHistory(accountA, "legacy-s").map { it.content })
    }

    @Test(expected = IllegalArgumentException::class)
    fun blankAccountIdIsRejectedOnSave() = runTest {
        val repo = SessionCacheRepository(FakeSessionCacheDao(), crypto())
        repo.saveSessions("   ", listOf(session("s-1")))
    }

    @Test(expected = IllegalArgumentException::class)
    fun blankAccountIdIsRejectedOnLoad() = runTest {
        val repo = SessionCacheRepository(FakeSessionCacheDao(), crypto())
        repo.loadHistory("", "s-1")
    }

    @Test(expected = IllegalArgumentException::class)
    fun blankAccountIdIsRejectedOnClear() = runTest {
        val repo = SessionCacheRepository(FakeSessionCacheDao(), crypto())
        repo.clearAccount(" ")
    }
}
