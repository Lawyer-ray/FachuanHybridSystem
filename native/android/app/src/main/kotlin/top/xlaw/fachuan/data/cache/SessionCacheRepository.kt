package top.xlaw.fachuan.data.cache

import androidx.room3.ColumnInfo
import androidx.room3.Dao
import androidx.room3.Entity
import androidx.room3.Index
import androidx.room3.Insert
import androidx.room3.OnConflictStrategy
import androidx.room3.Query
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonObject
import top.xlaw.fachuan.core.model.AgentHistoryMessage
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.FachuanJson
import top.xlaw.fachuan.core.security.CryptoProvider
import java.security.MessageDigest
import java.util.Base64

/**
 * 旧版（无 `account_id` 列）缓存行迁移后的归属标记，也是 deprecated 无账号方法使用的保留命名空间。
 *
 * 真实账号命名空间由 `AccountNamespace.fromAccountId(...)` 生成（`acct-<16 位 hex>`），不会与
 * `__legacy__` 碰撞：旧行被迁移到该保留命名空间后，任何真实账号都读不到，只能被 `clearAll()`
 * 或后续 `clearAccount("__legacy__")` 清掉（安全审计 C-01：换号不得读到上一账号缓存）。
 */
const val LEGACY_CACHE_ACCOUNT_ID: String = "__legacy__"

/**
 * 会话缓存行（Room 3.0.3 `androidx.room3`；对齐 REVIEW §2.3「会话标题/摘要/消息正文一律应用层
 * AES-GCM 字段级加密，表内只留 `id/updated_at/sort_key` 明文索引」与 §3 `Room3 DB/DAO[字段加密]`）。
 *
 * 律所数据安全红线：`title_cipher` 存整条 [AgentSession] 的加密 JSON（标题、模型、范围名、任务错误等
 * 一并加密，避免 `scope_name`/`task_error` 明文落盘）；明文只保留索引列 `account_id`、`session_id`
 * 与 `updated_at`（ISO-8601 字符串，同 `AgentSession.updatedAt`）。
 *
 * 账号隔离（安全审计 C-01）：`account_id` 是 `AccountNamespace` 哈希命名空间（非 PII），并进入主键，
 * 因此不同账号即使拥有相同 `session_id` 也各占一行，互不覆盖、互不可读。
 */
@Entity(
    tableName = "cached_sessions",
    primaryKeys = ["account_id", "session_id"],
    indices = [Index(name = "index_cached_sessions_account_id", value = ["account_id"])],
)
data class CachedSessionEntity(
    @ColumnInfo(name = "account_id")
    val accountId: String,
    @ColumnInfo(name = "session_id")
    val sessionId: String,
    @ColumnInfo(name = "title_cipher")
    val titleCipher: String,
    @ColumnInfo(name = "updated_at")
    val updatedAt: String,
)

/**
 * 历史消息缓存行（REVIEW §2.3 / §3）：`content_cipher` 与 `metadata_cipher` 均为 AES-GCM 密文；
 * 明文只保留索引列 `account_id`、`session_id`、`message_id`。
 *
 * `role` / `tool_name` / `created_at` 三列在表结构上仍存在（Room 迁移兼容），但新写入一律置空字符串，
 * 真实值放进加密的 `metadata_cipher`（[MessageExtras]）；读取时优先取密文内的值、为空再回退旧行的
 * 明文列，因此旧缓存可无损升级。
 *
 * 账号隔离（安全审计 C-01）：`account_id` 进入主键 `(account_id, session_id, message_id)`，查询必须带
 * `account_id`，切号后即使会话 ID 相同也读不到上一账号的消息正文。
 */
@Entity(
    tableName = "cached_messages",
    primaryKeys = ["account_id", "session_id", "message_id"],
)
data class CachedMessageEntity(
    @ColumnInfo(name = "account_id")
    val accountId: String,
    @ColumnInfo(name = "session_id")
    val sessionId: String,
    @ColumnInfo(name = "message_id")
    val messageId: Int,
    @ColumnInfo(name = "content_cipher")
    val contentCipher: String,
    @ColumnInfo(name = "role")
    val role: String,
    @ColumnInfo(name = "tool_name")
    val toolName: String,
    @ColumnInfo(name = "metadata_cipher")
    val metadataCipher: String,
    @ColumnInfo(name = "created_at")
    val createdAt: String,
)

/**
 * 会话/历史缓存 DAO（Room 3.0.3 纯协程 API、仅 KSP；REVIEW §2.3：无 `room3-ktx`）。
 *
 * 所有业务查询/删除都按 `account_id` 过滤；只有 `clearAllSessions` / `clearAllMessages` 是全表清理
 * （注销 / 换号 `clearAll()` 兜底）。
 */
@Dao
interface SessionCacheDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertSessions(rows: List<CachedSessionEntity>)

    @Query("SELECT * FROM cached_sessions WHERE account_id = :accountId ORDER BY updated_at DESC LIMIT :limit")
    suspend fun latestSessions(accountId: String, limit: Int): List<CachedSessionEntity>

    @Query("SELECT * FROM cached_sessions WHERE account_id = :accountId AND session_id IN (:sessionIds)")
    suspend fun sessionsByIds(accountId: String, sessionIds: List<String>): List<CachedSessionEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertMessages(rows: List<CachedMessageEntity>)

    @Query(
        "SELECT * FROM cached_messages WHERE account_id = :accountId AND session_id = :sessionId " +
            "ORDER BY message_id DESC LIMIT :limit",
    )
    suspend fun latestMessages(accountId: String, sessionId: String, limit: Int): List<CachedMessageEntity>

    @Query(
        "SELECT * FROM cached_messages WHERE account_id = :accountId AND session_id = :sessionId " +
            "AND message_id IN (:messageIds)",
    )
    suspend fun messagesByIds(accountId: String, sessionId: String, messageIds: List<Int>): List<CachedMessageEntity>

    @Query("DELETE FROM cached_sessions WHERE account_id = :accountId")
    suspend fun clearSessions(accountId: String)

    @Query("DELETE FROM cached_messages WHERE account_id = :accountId")
    suspend fun clearMessages(accountId: String)

    @Query("DELETE FROM cached_sessions WHERE account_id = :accountId AND session_id = :sessionId")
    suspend fun deleteSession(accountId: String, sessionId: String)

    @Query("DELETE FROM cached_messages WHERE account_id = :accountId AND session_id = :sessionId")
    suspend fun deleteMessagesForSession(accountId: String, sessionId: String)

    @Query("DELETE FROM cached_sessions")
    suspend fun clearAllSessions()

    @Query("DELETE FROM cached_messages")
    suspend fun clearAllMessages()
}

/**
 * 会话/历史本地只读缓存仓库（对齐 Apple `LocalCacheStore.swift` 的冷启动秒开与弱网查阅定位；
 * REVIEW §2.3 字段级加密、§3 `data/cache`）。缓存只是只读兜底，不替代服务端权威提交或归属核验。
 *
 * - **账号命名空间隔离（安全审计 C-01）**：所有读写/删除 API 都要求显式 `accountId`
 *   （`AppSessionStore.state.accountId`，即 `AccountNamespace.fromAccountId(...).value`）。两张表都带
 *   `account_id` 列并进入主键，查询/删除一律 `WHERE account_id = :accountId`，跨账号即使会话 ID 相同
 *   也互不可见、互不覆盖；`clearAccount(accountId)` 只清当前账号，`clearAll()` 是注销/换号兜底全清。
 * - 写：标题/正文/metadata（以及 role/tool_name/created_at）一律经 [CryptoProvider] 加密后落列，
 *   明文只留索引列。**增量写入**：按内容指纹跳过未变化行，只对变化/新增行加密并 upsert
 *   （Keystore AES-GCM 随机 IV 使密文每次不同，不能用密文相等做比较；这里用明文的 SHA-256 指纹
 *   做内存缓存 + 仅对缓存未命中的行读旧行解密比对，避免切会话 200 行全量重加密与写库）。
 *   指纹键包含 `accountId`，不同账号的同名会话/同 `message_id` 互不干扰。
 * - 读：解密并用 [FachuanJson] 还原 core model；密文损坏或密钥失效时抛异常，由调用方降级或清缓存。
 * - [saveSessions] / [saveHistory] 均为按主键 upsert：分页拉取旧页不会清掉已缓存的新页。
 * - [deleteSession] 按账号+会话清理两张表的对应行；[clearAccount] 清某账号；[clearAll] 清全部并重置指纹。
 *
 * **迁移兼容**：无 `accountId` 的旧方法（`saveSessions(list)` / `loadSessions(limit)` /
 * `saveHistory(sessionId, rows)` / `loadHistory(sessionId, limit)` / `deleteSession(sessionId)`）已标
 * [Deprecated]，只读写 [LEGACY_CACHE_ACCOUNT_ID] 保留命名空间（与 v3→v4 迁移的旧行同一归属），
 * 仅为让尚未接线的调用方（`AppSessionStore`，接线由 android-fix-state 合并后的 follow-up 完成）保持
 * 编译与既有行为；新代码必须使用带 `accountId` 的重载。
 */
class SessionCacheRepository(private val dao: SessionCacheDao, private val crypto: CryptoProvider) {
    // LRU 指纹缓存（有界，避免长时间运行无限增长；淘汰后下次会解密旧行重新比对，不会误跳过写入）
    private val sessionFingerprints = object : LinkedHashMap<SessionKey, String>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<SessionKey, String>?): Boolean =
            size > MAX_SESSION_FINGERPRINTS
    }
    private val messageFingerprints = object : LinkedHashMap<RowKey, String>(256, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<RowKey, String>?): Boolean =
            size > MAX_MESSAGE_FINGERPRINTS
    }
    private val fingerprintLock = Any()

    suspend fun saveSessions(accountId: String, list: List<AgentSession>) {
        val owner = requireAccount(accountId)
        if (list.isEmpty()) return
        val candidates = ArrayList<SessionCandidate>(list.size)
        for (session in list) {
            val json = FachuanJson.encodeToString(AgentSession.serializer(), session)
            val fingerprint = sha256(json)
            if (cachedSessionFingerprint(SessionKey(owner, session.sessionId)) == fingerprint) continue
            candidates.add(SessionCandidate(session, json, fingerprint))
        }
        if (candidates.isEmpty()) return
        val existing = HashMap<String, CachedSessionEntity>()
        for (chunk in candidates.chunked(DAO_ID_CHUNK_SIZE)) {
            dao.sessionsByIds(owner, chunk.map { it.session.sessionId }).forEach { existing[it.sessionId] = it }
        }
        val changed = ArrayList<CachedSessionEntity>()
        val changedFingerprints = HashMap<SessionKey, String>()
        for (candidate in candidates) {
            val row = existing[candidate.session.sessionId]
            if (row != null) {
                val existingFingerprint = runCatching { sha256(crypto.decrypt(row.titleCipher)) }.getOrNull()
                if (existingFingerprint == candidate.fingerprint) {
                    putSessionFingerprint(SessionKey(owner, candidate.session.sessionId), candidate.fingerprint)
                    continue
                }
            }
            changed.add(
                CachedSessionEntity(
                    accountId = owner,
                    sessionId = candidate.session.sessionId,
                    titleCipher = crypto.encrypt(candidate.json),
                    updatedAt = candidate.session.updatedAt,
                ),
            )
            changedFingerprints[SessionKey(owner, candidate.session.sessionId)] = candidate.fingerprint
        }
        if (changed.isNotEmpty()) dao.upsertSessions(changed)
        // 写库成功后才更新指纹（否则一次写库异常会让下次保存误以为已持久化而跳过）
        synchronized(fingerprintLock) { changedFingerprints.forEach { (key, fp) -> sessionFingerprints[key] = fp } }
    }

    /** 返回当前账号 `updated_at` 降序（新 → 旧）的最近 [limit] 条会话。 */
    suspend fun loadSessions(accountId: String, limit: Int = 200): List<AgentSession> {
        val owner = requireAccount(accountId)
        return dao.latestSessions(owner, limit).map { entity ->
            val json = crypto.decrypt(entity.titleCipher)
            val session = FachuanJson.decodeFromString(AgentSession.serializer(), json)
            putSessionFingerprint(SessionKey(owner, session.sessionId), sha256(json))
            session
        }
    }

    suspend fun saveHistory(accountId: String, sessionId: String, rows: List<AgentHistoryMessage>) {
        val owner = requireAccount(accountId)
        if (rows.isEmpty()) return
        val candidates = ArrayList<MessageCandidate>(rows.size)
        for (message in rows) {
            val fingerprint = messageFingerprint(message)
            val key = RowKey(owner, sessionId, message.messageId)
            if (cachedMessageFingerprint(key) == fingerprint) continue
            candidates.add(MessageCandidate(message, fingerprint))
        }
        if (candidates.isEmpty()) return
        val existing = HashMap<Int, CachedMessageEntity>()
        for (chunk in candidates.chunked(DAO_ID_CHUNK_SIZE)) {
            dao.messagesByIds(owner, sessionId, chunk.map { it.message.messageId })
                .forEach { existing[it.messageId] = it }
        }
        val changed = ArrayList<CachedMessageEntity>()
        val changedFingerprints = HashMap<RowKey, String>()
        for (candidate in candidates) {
            val key = RowKey(owner, sessionId, candidate.message.messageId)
            val row = existing[candidate.message.messageId]
            if (row != null) {
                val existingFingerprint = runCatching { messageFingerprint(row.toModel()) }.getOrNull()
                if (existingFingerprint == candidate.fingerprint) {
                    putMessageFingerprint(key, candidate.fingerprint)
                    continue
                }
            }
            changed.add(candidate.message.toEntity(owner, sessionId))
            changedFingerprints[key] = candidate.fingerprint
        }
        if (changed.isNotEmpty()) dao.upsertMessages(changed)
        synchronized(fingerprintLock) { changedFingerprints.forEach { (key, fp) -> messageFingerprints[key] = fp } }
    }

    /** 返回当前账号该会话 `message_id` 升序（旧 → 新）的最近 [limit] 条历史，与后端口径一致。 */
    suspend fun loadHistory(accountId: String, sessionId: String, limit: Int = 200): List<AgentHistoryMessage> {
        val owner = requireAccount(accountId)
        return dao.latestMessages(owner, sessionId, limit).map { entity ->
            val message = entity.toModel()
            putMessageFingerprint(RowKey(owner, sessionId, message.messageId), messageFingerprint(message))
            message
        }.asReversed()
    }

    /** 按账号+会话清理缓存（删除会话时调用，避免已删除会话在离线/冷启时复活，且不影响其它账号）。 */
    suspend fun deleteSession(accountId: String, sessionId: String) {
        val owner = requireAccount(accountId)
        dao.deleteMessagesForSession(owner, sessionId)
        dao.deleteSession(owner, sessionId)
        synchronized(fingerprintLock) {
            sessionFingerprints.remove(SessionKey(owner, sessionId))
            messageFingerprints.keys.removeAll { it.accountId == owner && it.sessionId == sessionId }
        }
    }

    /** 清空指定账号的两张缓存表与指纹（换号/退登只清旧账号时调用；不影响其它账号）。 */
    suspend fun clearAccount(accountId: String) {
        val owner = requireAccount(accountId)
        dao.clearMessages(owner)
        dao.clearSessions(owner)
        synchronized(fingerprintLock) {
            sessionFingerprints.keys.removeAll { it.accountId == owner }
            messageFingerprints.keys.removeAll { it.accountId == owner }
        }
    }

    /** 清空本仓库的两张缓存表（注销 / 换号 / 缓存损坏时兜底全清，所有账号）。 */
    suspend fun clearAll() {
        dao.clearAllMessages()
        dao.clearAllSessions()
        synchronized(fingerprintLock) {
            sessionFingerprints.clear()
            messageFingerprints.clear()
        }
    }

    // ── 兼容旧调用方（无账号命名空间，仅读写 __legacy__；AppSessionStore 接线后删除） ──

    @Deprecated(
        "无账号隔离的遗留口径，仅读写 __legacy__ 保留命名空间；请改用 saveSessions(accountId, list)（安全审计 C-01）",
    )
    suspend fun saveSessions(list: List<AgentSession>) = saveSessions(LEGACY_CACHE_ACCOUNT_ID, list)

    @Deprecated(
        "无账号隔离的遗留口径，仅读取 __legacy__ 保留命名空间；请改用 loadSessions(accountId, limit)（安全审计 C-01）",
    )
    suspend fun loadSessions(limit: Int = 200): List<AgentSession> = loadSessions(LEGACY_CACHE_ACCOUNT_ID, limit)

    @Deprecated(
        "无账号隔离的遗留口径，仅读写 __legacy__ 保留命名空间；请改用 saveHistory(accountId, sessionId, rows)（安全审计 C-01）",
    )
    suspend fun saveHistory(sessionId: String, rows: List<AgentHistoryMessage>) =
        saveHistory(LEGACY_CACHE_ACCOUNT_ID, sessionId, rows)

    @Deprecated(
        "无账号隔离的遗留口径，仅读取 __legacy__ 保留命名空间；请改用 loadHistory(accountId, sessionId, limit)（安全审计 C-01）",
    )
    suspend fun loadHistory(sessionId: String, limit: Int = 200): List<AgentHistoryMessage> =
        loadHistory(LEGACY_CACHE_ACCOUNT_ID, sessionId, limit)

    @Deprecated(
        "无账号隔离的遗留口径，仅清理 __legacy__ 保留命名空间；请改用 deleteSession(accountId, sessionId)（安全审计 C-01）",
    )
    suspend fun deleteSession(sessionId: String) = deleteSession(LEGACY_CACHE_ACCOUNT_ID, sessionId)

    private fun requireAccount(accountId: String): String {
        require(accountId.isNotBlank()) { "accountId 不能为空" }
        return accountId
    }

    private fun cachedSessionFingerprint(key: SessionKey): String? =
        synchronized(fingerprintLock) { sessionFingerprints[key] }

    private fun putSessionFingerprint(key: SessionKey, fingerprint: String) {
        synchronized(fingerprintLock) { sessionFingerprints[key] = fingerprint }
    }

    private fun cachedMessageFingerprint(key: RowKey): String? =
        synchronized(fingerprintLock) { messageFingerprints[key] }

    private fun putMessageFingerprint(key: RowKey, fingerprint: String) {
        synchronized(fingerprintLock) { messageFingerprints[key] = fingerprint }
    }

    private fun CachedSessionEntity.toModel(): AgentSession = FachuanJson.decodeFromString(
        AgentSession.serializer(),
        crypto.decrypt(titleCipher),
    )

    private fun AgentHistoryMessage.toEntity(accountId: String, sessionId: String): CachedMessageEntity =
        CachedMessageEntity(
            accountId = accountId,
            sessionId = sessionId,
            messageId = messageId,
            contentCipher = crypto.encrypt(content),
            // role/tool_name/created_at 移入密文列，明文列留空（旧行读时回退明文列）
            role = "",
            toolName = "",
            metadataCipher = crypto.encrypt(
                FachuanJson.encodeToString(
                    MessageExtras.serializer(),
                    MessageExtras(
                        metadata = metadata,
                        agentKind = agentKind,
                        rating = rating,
                        role = role,
                        toolName = toolName,
                        createdAt = createdAt,
                    ),
                ),
            ),
            createdAt = "",
        )

    private fun CachedMessageEntity.toModel(): AgentHistoryMessage {
        val extras = FachuanJson.decodeFromString(MessageExtras.serializer(), crypto.decrypt(metadataCipher))
        return AgentHistoryMessage(
            messageId = messageId,
            role = extras.role ?: role,
            content = crypto.decrypt(contentCipher),
            toolName = extras.toolName ?: toolName,
            agentKind = extras.agentKind,
            rating = extras.rating,
            createdAt = extras.createdAt ?: createdAt,
            metadata = extras.metadata,
        )
    }

    private fun messageFingerprint(message: AgentHistoryMessage): String =
        sha256(FachuanJson.encodeToString(AgentHistoryMessage.serializer(), message))

    private fun sha256(value: String): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8))
        return Base64.getEncoder().encodeToString(digest)
    }

    private data class SessionKey(val accountId: String, val sessionId: String)

    private data class RowKey(val accountId: String, val sessionId: String, val messageId: Int)

    private data class SessionCandidate(val session: AgentSession, val json: String, val fingerprint: String)

    private data class MessageCandidate(val message: AgentHistoryMessage, val fingerprint: String)

    private companion object {
        /** SQLite 绑定参数上限 999；分块查询留足余量（200 条会话/历史一次即可）。 */
        const val DAO_ID_CHUNK_SIZE = 400
        const val MAX_SESSION_FINGERPRINTS = 1024
        const val MAX_MESSAGE_FINGERPRINTS = 4096
    }
}

/**
 * `metadata_cipher` 的明文结构：`AgentHistoryMessage.metadata`（JsonObject）与可选字段
 * （`agentKind`、`rating`，以及原明文列 `role`/`toolName`/`createdAt`）一起加密，保证 core model
 * 完整往返、不增加明文敏感列，也对旧行（这三项为 null）向后兼容。
 */
@Serializable
private data class MessageExtras(
    val metadata: JsonObject? = null,
    val agentKind: String? = null,
    val rating: String? = null,
    val role: String? = null,
    val toolName: String? = null,
    val createdAt: String? = null,
)
