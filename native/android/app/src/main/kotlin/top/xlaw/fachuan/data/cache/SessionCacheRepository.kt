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
 * 明文只保留索引/路由列 `session_id`、`message_id`、`role`、`tool_name`、`created_at`。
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

    @Insert(onConflict = OnConflictStrategy.REPLACE)
    suspend fun upsertMessages(rows: List<CachedMessageEntity>)

    @Query(
        "SELECT * FROM cached_messages WHERE session_id = :sessionId ORDER BY message_id DESC LIMIT :limit",
    )
    suspend fun latestMessages(sessionId: String, limit: Int): List<CachedMessageEntity>

    @Query("DELETE FROM cached_sessions")
    suspend fun clearSessions()

    @Query("DELETE FROM cached_messages")
    suspend fun clearMessages()
}

/**
 * 会话/历史本地只读缓存仓库（对齐 Apple `LocalCacheStore.swift` 的冷启动秒开与弱网查阅定位；
 * REVIEW §2.3 字段级加密、§3 `data/cache`）。缓存只是只读兜底，不替代服务端权威提交或归属核验。
 *
 * - 写：标题/正文/metadata 一律经 [CryptoProvider] 加密后落列，明文只留索引列。
 * - 读：解密并用 [FachuanJson] 还原 core model；密文损坏或密钥失效时抛异常，由调用方降级或清缓存。
 * - [saveSessions] / [saveHistory] 均为按主键 upsert：分页拉取旧页不会清掉已缓存的新页。
 */
class SessionCacheRepository(private val dao: SessionCacheDao, private val crypto: CryptoProvider) {
    suspend fun saveSessions(list: List<AgentSession>) {
        if (list.isEmpty()) return
        dao.upsertSessions(list.map { it.toEntity() })
    }

    /** 返回 `updated_at` 降序（新 → 旧）的最近 [limit] 条会话。 */
    suspend fun loadSessions(limit: Int = 200): List<AgentSession> = dao.latestSessions(limit).map { it.toModel() }

    suspend fun saveHistory(sessionId: String, rows: List<AgentHistoryMessage>) {
        if (rows.isEmpty()) return
        dao.upsertMessages(rows.map { it.toEntity(sessionId) })
    }

    /** 返回 `message_id` 升序（旧 → 新）的最近 [limit] 条历史，与后端 `GET .../messages` 口径一致。 */
    suspend fun loadHistory(sessionId: String, limit: Int = 200): List<AgentHistoryMessage> =
        dao.latestMessages(sessionId, limit).map { it.toModel() }.asReversed()

    /** 清空本仓库的两张缓存表（注销 / 换号 / 缓存损坏时调用）。 */
    suspend fun clearAll() {
        dao.clearSessions()
        dao.clearMessages()
    }

    private fun AgentSession.toEntity(): CachedSessionEntity = CachedSessionEntity(
        sessionId = sessionId,
        titleCipher = crypto.encrypt(FachuanJson.encodeToString(AgentSession.serializer(), this)),
        updatedAt = updatedAt,
    )

    private fun CachedSessionEntity.toModel(): AgentSession = FachuanJson.decodeFromString(
        AgentSession.serializer(),
        crypto.decrypt(titleCipher),
    )

    private fun AgentHistoryMessage.toEntity(sessionId: String): CachedMessageEntity = CachedMessageEntity(
        sessionId = sessionId,
        messageId = messageId,
        contentCipher = crypto.encrypt(content),
        role = role,
        toolName = toolName,
        metadataCipher = crypto.encrypt(
            FachuanJson.encodeToString(
                MessageExtras.serializer(),
                MessageExtras(metadata = metadata, agentKind = agentKind, rating = rating),
            ),
        ),
        createdAt = createdAt,
    )

    private fun CachedMessageEntity.toModel(): AgentHistoryMessage {
        val extras = FachuanJson.decodeFromString(MessageExtras.serializer(), crypto.decrypt(metadataCipher))
        return AgentHistoryMessage(
            messageId = messageId,
            role = role,
            content = crypto.decrypt(contentCipher),
            toolName = toolName,
            agentKind = extras.agentKind,
            rating = extras.rating,
            createdAt = createdAt,
            metadata = extras.metadata,
        )
    }
}

/**
 * `metadata_cipher` 的明文结构：`AgentHistoryMessage.metadata`（JsonObject）与两个可选字段
 * （`agentKind`、`rating`）一起加密，保证 core model 完整往返而不增加明文列。
 */
@Serializable
private data class MessageExtras(
    val metadata: JsonObject? = null,
    val agentKind: String? = null,
    val rating: String? = null,
)
