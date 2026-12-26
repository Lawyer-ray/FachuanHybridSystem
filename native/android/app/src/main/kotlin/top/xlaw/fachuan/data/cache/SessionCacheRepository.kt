package top.xlaw.fachuan.data.cache

import androidx.room3.ColumnInfo
import androidx.room3.Dao
import androidx.room3.Entity
import androidx.room3.Insert
import androidx.room3.OnConflictStrategy
import androidx.room3.PrimaryKey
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
 * 会话缓存行（Room 3.0.3 `androidx.room3`；对齐 REVIEW §2.3「会话标题/摘要/消息正文一律应用层
 * AES-GCM 字段级加密，表内只留 `id/updated_at/sort_key` 明文索引」与 §3 `Room3 DB/DAO[字段加密]`）。
 *
 * 律所数据安全红线：`title_cipher` 存整条 [AgentSession] 的加密 JSON（标题、模型、范围名、任务错误等
 * 一并加密，避免 `scope_name`/`task_error` 明文落盘）；明文只保留索引列 `session_id` 与 `updated_at`
 * （ISO-8601 字符串，同 `AgentSession.updatedAt`）。
 */
@Entity(tableName = "cached_sessions")
data class CachedSessionEntity(
    @PrimaryKey
    @ColumnInfo(name = "session_id")
    val sessionId: String,
    @ColumnInfo(name = "title_cipher")
    val titleCipher: String,
    @ColumnInfo(name = "updated_at")
    val updatedAt: String,
)

/**
 * 历史消息缓存行（REVIEW §2.3 / §3）：`content_cipher` 与 `metadata_cipher` 均为 AES-GCM 密文；
 * 明文只保留索引列 `session_id`、`message_id`。
 *
 * `role` / `tool_name` / `created_at` 三列在表结构上仍存在（Room 迁移兼容），但新写入一律置空字符串，
 * 真实值放进加密的 `metadata_cipher`（[MessageExtras]）；读取时优先取密文内的值、为空再回退旧行的
 * 明文列，因此旧缓存可无损升级且不需要改 Room schema/迁移版本。
 */
@Entity(
    tableName = "cached_messages",
    primaryKeys = ["session_id", "message_id"],
)
data class CachedMessageEntity(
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
 */
@Dao
interface SessionCacheDao {
    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertSessions(rows: List<CachedSessionEntity>)

    @Query("SELECT * FROM cached_sessions ORDER BY updated_at DESC LIMIT :limit")
    suspend fun latestSessions(limit: Int): List<CachedSessionEntity>

    @Query("SELECT * FROM cached_sessions WHERE session_id IN (:sessionIds)")
    suspend fun sessionsByIds(sessionIds: List<String>): List<CachedSessionEntity>

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertMessages(rows: List<CachedMessageEntity>)

    @Query(
        "SELECT * FROM cached_messages WHERE session_id = :sessionId ORDER BY message_id DESC LIMIT :limit",
    )
    suspend fun latestMessages(sessionId: String, limit: Int): List<CachedMessageEntity>

    @Query("SELECT * FROM cached_messages WHERE session_id = :sessionId AND message_id IN (:messageIds)")
    suspend fun messagesByIds(sessionId: String, messageIds: List<Int>): List<CachedMessageEntity>

    @Query("DELETE FROM cached_sessions")
    suspend fun clearSessions()

    @Query("DELETE FROM cached_messages")
    suspend fun clearMessages()

    @Query("DELETE FROM cached_sessions WHERE session_id = :sessionId")
    suspend fun deleteSession(sessionId: String)

    @Query("DELETE FROM cached_messages WHERE session_id = :sessionId")
    suspend fun deleteMessagesForSession(sessionId: String)
}

/**
 * 会话/历史本地只读缓存仓库（对齐 Apple `LocalCacheStore.swift` 的冷启动秒开与弱网查阅定位；
 * REVIEW §2.3 字段级加密、§3 `data/cache`）。缓存只是只读兜底，不替代服务端权威提交或归属核验。
 *
 * - 写：标题/正文/metadata（以及 role/tool_name/created_at）一律经 [CryptoProvider] 加密后落列，
 *   明文只留索引列。**增量写入**：按内容指纹跳过未变化行，只对变化/新增行加密并 upsert
 *   （Keystore AES-GCM 随机 IV 使密文每次不同，不能用密文相等做比较；这里用明文的 SHA-256 指纹
 *   做内存缓存 + 仅对缓存未命中的行读旧行解密比对，避免切会话 200 行全量重加密与写库）。
 * - 读：解密并用 [FachuanJson] 还原 core model；密文损坏或密钥失效时抛异常，由调用方降级或清缓存。
 * - [saveSessions] / [saveHistory] 均为按主键 upsert：分页拉取旧页不会清掉已缓存的新页。
 * - [deleteSession] 按会话清理两张表的对应行；[clearAll] 清空并丢弃内存指纹缓存。
 */
class SessionCacheRepository(private val dao: SessionCacheDao, private val crypto: CryptoProvider) {
    // LRU 指纹缓存（有界，避免长时间运行无限增长；淘汰后下次会解密旧行重新比对，不会误跳过写入）
    private val sessionFingerprints = object : LinkedHashMap<String, String>(64, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<String, String>?): Boolean =
            size > MAX_SESSION_FINGERPRINTS
    }
    private val messageFingerprints = object : LinkedHashMap<RowKey, String>(256, 0.75f, true) {
        override fun removeEldestEntry(eldest: MutableMap.MutableEntry<RowKey, String>?): Boolean =
            size > MAX_MESSAGE_FINGERPRINTS
    }
    private val fingerprintLock = Any()

    suspend fun saveSessions(list: List<AgentSession>) {
        if (list.isEmpty()) return
        val candidates = ArrayList<SessionCandidate>(list.size)
        for (session in list) {
            val json = FachuanJson.encodeToString(AgentSession.serializer(), session)
            val fingerprint = sha256(json)
            if (cachedSessionFingerprint(session.sessionId) == fingerprint) continue
            candidates.add(SessionCandidate(session, json, fingerprint))
        }
        if (candidates.isEmpty()) return
        val existing = HashMap<String, CachedSessionEntity>()
        for (chunk in candidates.chunked(DAO_ID_CHUNK_SIZE)) {
            dao.sessionsByIds(chunk.map { it.session.sessionId }).forEach { existing[it.sessionId] = it }
        }
        val changed = ArrayList<CachedSessionEntity>()
        val changedFingerprints = HashMap<String, String>()
        for (candidate in candidates) {
            val row = existing[candidate.session.sessionId]
            if (row != null) {
                val existingFingerprint = runCatching { sha256(crypto.decrypt(row.titleCipher)) }.getOrNull()
                if (existingFingerprint == candidate.fingerprint) {
                    putSessionFingerprint(candidate.session.sessionId, candidate.fingerprint)
                    continue
                }
            }
            changed.add(
                CachedSessionEntity(
                    sessionId = candidate.session.sessionId,
                    titleCipher = crypto.encrypt(candidate.json),
                    updatedAt = candidate.session.updatedAt,
                ),
            )
            changedFingerprints[candidate.session.sessionId] = candidate.fingerprint
        }
        if (changed.isNotEmpty()) dao.upsertSessions(changed)
        // 写库成功后才更新指纹（否则一次写库异常会让下次保存误以为已持久化而跳过）
        synchronized(fingerprintLock) { changedFingerprints.forEach { (id, fp) -> sessionFingerprints[id] = fp } }
    }

    /** 返回 `updated_at` 降序（新 → 旧）的最近 [limit] 条会话。 */
    suspend fun loadSessions(limit: Int = 200): List<AgentSession> = dao.latestSessions(limit).map { entity ->
        val json = crypto.decrypt(entity.titleCipher)
        val session = FachuanJson.decodeFromString(AgentSession.serializer(), json)
        putSessionFingerprint(session.sessionId, sha256(json))
        session
    }

    suspend fun saveHistory(sessionId: String, rows: List<AgentHistoryMessage>) {
        if (rows.isEmpty()) return
        val candidates = ArrayList<MessageCandidate>(rows.size)
        for (message in rows) {
            val fingerprint = messageFingerprint(message)
            val key = RowKey(sessionId, message.messageId)
            if (cachedMessageFingerprint(key) == fingerprint) continue
            candidates.add(MessageCandidate(message, fingerprint))
        }
        if (candidates.isEmpty()) return
        val existing = HashMap<Int, CachedMessageEntity>()
        for (chunk in candidates.chunked(DAO_ID_CHUNK_SIZE)) {
            dao.messagesByIds(sessionId, chunk.map { it.message.messageId }).forEach { existing[it.messageId] = it }
        }
        val changed = ArrayList<CachedMessageEntity>()
        val changedFingerprints = HashMap<RowKey, String>()
        for (candidate in candidates) {
            val key = RowKey(sessionId, candidate.message.messageId)
            val row = existing[candidate.message.messageId]
            if (row != null) {
                val existingFingerprint = runCatching { messageFingerprint(row.toModel()) }.getOrNull()
                if (existingFingerprint == candidate.fingerprint) {
                    putMessageFingerprint(key, candidate.fingerprint)
                    continue
                }
            }
            changed.add(candidate.message.toEntity(sessionId))
            changedFingerprints[key] = candidate.fingerprint
        }
        if (changed.isNotEmpty()) dao.upsertMessages(changed)
        synchronized(fingerprintLock) { changedFingerprints.forEach { (key, fp) -> messageFingerprints[key] = fp } }
    }

    /** 返回 `message_id` 升序（旧 → 新）的最近 [limit] 条历史，与后端 `GET .../messages` 口径一致。 */
    suspend fun loadHistory(sessionId: String, limit: Int = 200): List<AgentHistoryMessage> =
        dao.latestMessages(sessionId, limit).map { entity ->
            val message = entity.toModel()
            putMessageFingerprint(RowKey(sessionId, message.messageId), messageFingerprint(message))
            message
        }.asReversed()

    /** 按会话清理缓存（删除会话时调用，避免已删除会话在离线/冷启时复活）。 */
    suspend fun deleteSession(sessionId: String) {
        dao.deleteMessagesForSession(sessionId)
        dao.deleteSession(sessionId)
        synchronized(fingerprintLock) {
            sessionFingerprints.remove(sessionId)
            val staleKeys = messageFingerprints.keys.filter { it.sessionId == sessionId }
            staleKeys.forEach { messageFingerprints.remove(it) }
        }
    }

    /** 清空本仓库的两张缓存表（注销 / 换号 / 缓存损坏时调用）。 */
    suspend fun clearAll() {
        dao.clearSessions()
        dao.clearMessages()
        synchronized(fingerprintLock) {
            sessionFingerprints.clear()
            messageFingerprints.clear()
        }
    }

    private fun cachedSessionFingerprint(sessionId: String): String? =
        synchronized(fingerprintLock) { sessionFingerprints[sessionId] }

    private fun putSessionFingerprint(sessionId: String, fingerprint: String) {
        synchronized(fingerprintLock) { sessionFingerprints[sessionId] = fingerprint }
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

    private fun AgentHistoryMessage.toEntity(sessionId: String): CachedMessageEntity = CachedMessageEntity(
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

    private data class RowKey(val sessionId: String, val messageId: Int)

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
