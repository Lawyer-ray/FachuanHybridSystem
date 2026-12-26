package top.xlaw.fachuan.sms

import androidx.room3.ColumnInfo
import androidx.room3.Dao
import androidx.room3.Entity
import androidx.room3.Index
import androidx.room3.Insert
import androidx.room3.OnConflictStrategy
import androidx.room3.PrimaryKey
import androidx.room3.Query
import kotlinx.coroutines.flow.Flow

/**
 * 法院短信本地上传队列行（Room 3.0.3 字段级加密，遵守 CONTRACT §2.5 隐私红线）。
 *
 * `sender_cipher` 与 `content_cipher` 均经 Keystore AES-GCM 加密后落库；
 * 明文仅保留索引/状态/去重列（`dedup_hash` 为 10 分钟时间窗 + 正文 SHA-256，不可逆）。
 */
@Entity(
    tableName = "court_sms_queue",
    indices = [Index(value = ["dedup_hash"], unique = true)],
)
data class CourtSmsQueueEntity(
    @PrimaryKey(autoGenerate = true)
    @ColumnInfo(name = "id")
    val id: Long = 0,
    @ColumnInfo(name = "dedup_hash")
    val dedupHash: String,
    @ColumnInfo(name = "system_sms_id")
    val systemSmsId: Long,
    @ColumnInfo(name = "sender_cipher")
    val senderCipher: String,
    @ColumnInfo(name = "content_cipher")
    val contentCipher: String,
    @ColumnInfo(name = "match_reason")
    val matchReason: String,
    @ColumnInfo(name = "received_at_ms")
    val receivedAtMs: Long,
    @ColumnInfo(name = "status")
    val status: String,
    @ColumnInfo(name = "remote_sms_id")
    val remoteSmsId: Int? = null,
    @ColumnInfo(name = "retry_count")
    val retryCount: Int = 0,
    @ColumnInfo(name = "last_error")
    val lastError: String = "",
    @ColumnInfo(name = "created_at_ms")
    val createdAtMs: Long,
    @ColumnInfo(name = "updated_at_ms")
    val updatedAtMs: Long,
)

object CourtSmsQueueStatus {
    const val PENDING = "pending"
    const val UPLOADING = "uploading"
    const val UPLOADED = "uploaded"
    const val FAILED = "failed"
}

@Dao
interface CourtSmsQueueDao {
    @Insert(onConflict = OnConflictStrategy.IGNORE)
    suspend fun insertIgnore(row: CourtSmsQueueEntity): Long

    @Query(
        "SELECT * FROM court_sms_queue " +
            "WHERE status IN ('pending', 'failed') AND retry_count < :maxRetries " +
            "ORDER BY received_at_ms ASC LIMIT :limit",
    )
    suspend fun loadPendingForUpload(maxRetries: Int, limit: Int): List<CourtSmsQueueEntity>

    @Query("SELECT * FROM court_sms_queue ORDER BY received_at_ms DESC LIMIT :limit")
    fun observeRecent(limit: Int): Flow<List<CourtSmsQueueEntity>>

    @Query("SELECT * FROM court_sms_queue ORDER BY received_at_ms DESC LIMIT :limit")
    suspend fun listRecent(limit: Int): List<CourtSmsQueueEntity>

    @Query("UPDATE court_sms_queue SET status = :status, updated_at_ms = :nowMs WHERE id = :id")
    suspend fun updateStatus(id: Long, status: String, nowMs: Long)

    @Query(
        "UPDATE court_sms_queue " +
            "SET status = 'uploaded', remote_sms_id = :remoteSmsId, last_error = '', updated_at_ms = :nowMs " +
            "WHERE id = :id",
    )
    suspend fun markUploaded(id: Long, remoteSmsId: Int, nowMs: Long)

    @Query(
        "UPDATE court_sms_queue " +
            "SET status = 'failed', retry_count = retry_count + 1, last_error = :error, updated_at_ms = :nowMs " +
            "WHERE id = :id",
    )
    suspend fun markFailed(id: Long, error: String, nowMs: Long)

    @Query(
        "UPDATE court_sms_queue " +
            "SET status = 'pending', retry_count = 0, last_error = '', updated_at_ms = :nowMs " +
            "WHERE id = :id",
    )
    suspend fun resetForRetry(id: Long, nowMs: Long)

    @Query("SELECT COUNT(*) FROM court_sms_queue WHERE status IN ('pending', 'failed')")
    suspend fun countPending(): Int

    @Query("DELETE FROM court_sms_queue")
    suspend fun clearAll()
}
