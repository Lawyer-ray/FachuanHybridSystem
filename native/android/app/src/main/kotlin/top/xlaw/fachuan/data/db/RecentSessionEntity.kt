package top.xlaw.fachuan.data.db

import androidx.room3.ColumnInfo
import androidx.room3.Entity
import androidx.room3.PrimaryKey

/**
 * 会话列表缓存行（Room 3.0.3 `androidx.room3` 包；REVIEW §2.3）。
 *
 * 律所数据安全红线：会话标题与摘要属于客户机密，**均以字段级 AES-GCM 密文落列**；
 * 明文只保留索引字段 `session_id` 与 `updated_at`。
 */
@Entity(tableName = "recent_sessions")
data class RecentSessionEntity(
    @PrimaryKey
    @ColumnInfo(name = "session_id")
    val sessionId: String,
    @ColumnInfo(name = "title_cipher")
    val titleCipher: String,
    @ColumnInfo(name = "updated_at")
    val updatedAt: Long,
    @ColumnInfo(name = "sort_key")
    val sortKey: String,
)
