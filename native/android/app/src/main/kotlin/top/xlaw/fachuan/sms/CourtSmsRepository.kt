package top.xlaw.fachuan.sms

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.core.sms.CourtSmsFilter

/** 解密后的待上报法院短信（仅在内存中停留，不落明文日志）。 */
data class QueuedCourtSms(
    val id: Long,
    val systemSmsId: Long,
    val sender: String,
    val content: String,
    val receivedAtMs: Long,
    val matchReason: String,
    val retryCount: Int,
)

/** 设置页展示用的摘要记录（已登录态在 UI 内展示，不写日志）。 */
data class CourtSmsQueueItem(
    val id: Long,
    val sender: String,
    val preview: String,
    val matchReason: String,
    val receivedAtMs: Long,
    val status: String,
    val remoteSmsId: Int?,
    val retryCount: Int,
    val lastError: String,
)

/**
 * 法院短信本地加密队列仓库。
 *
 * - 入队前计算 10 分钟时间窗去重哈希（`dedup_hash` 唯一索引），广播与收件箱补扫命中同一条时幂等忽略；
 * - 号码与正文一律走 [CryptoProvider] 加密落库；
 * - 退登/换号时调用 [clearAll] 清空。
 */
class CourtSmsRepository(private val dao: CourtSmsQueueDao, private val crypto: CryptoProvider) {
    /** 将命中的法院短信批量写入本地加密队列，返回实际新增条数。 */
    suspend fun enqueueMatched(messages: List<MatchedInboxSms>, nowMs: Long = System.currentTimeMillis()): Int {
        var inserted = 0
        for (msg in messages) {
            val hash = CourtSmsFilter.dedupHash(msg.receivedAtMs, msg.body)
            val entity = CourtSmsQueueEntity(
                dedupHash = hash,
                systemSmsId = msg.systemSmsId,
                senderCipher = crypto.encrypt(msg.sender),
                contentCipher = crypto.encrypt(msg.body),
                matchReason = msg.matchReason.name,
                receivedAtMs = msg.receivedAtMs,
                status = CourtSmsQueueStatus.PENDING,
                createdAtMs = nowMs,
                updatedAtMs = nowMs,
            )
            val rowId = dao.insertIgnore(entity)
            if (rowId != -1L) inserted += 1
        }
        return inserted
    }

    suspend fun loadPendingForUpload(maxRetries: Int = MAX_RETRIES, limit: Int = 20): List<QueuedCourtSms> =
        dao.loadPendingForUpload(maxRetries = maxRetries, limit = limit).mapNotNull { row ->
            val sender = runCatching { crypto.decrypt(row.senderCipher) }.getOrNull() ?: return@mapNotNull null
            val content = runCatching { crypto.decrypt(row.contentCipher) }.getOrNull() ?: return@mapNotNull null
            QueuedCourtSms(
                id = row.id,
                systemSmsId = row.systemSmsId,
                sender = sender,
                content = content,
                receivedAtMs = row.receivedAtMs,
                matchReason = row.matchReason,
                retryCount = row.retryCount,
            )
        }

    fun observeRecent(limit: Int = 30): Flow<List<CourtSmsQueueItem>> =
        dao.observeRecent(limit).map { rows -> rows.map { it.toSummary() } }

    suspend fun markUploading(id: Long, nowMs: Long = System.currentTimeMillis()) {
        dao.updateStatus(id, CourtSmsQueueStatus.UPLOADING, nowMs)
    }

    suspend fun markUploaded(id: Long, remoteSmsId: Int, nowMs: Long = System.currentTimeMillis()) {
        dao.markUploaded(id, remoteSmsId, nowMs)
    }

    suspend fun markFailed(id: Long, error: String, nowMs: Long = System.currentTimeMillis()) {
        dao.markFailed(id, error.take(120), nowMs)
    }

    suspend fun resetForRetry(id: Long, nowMs: Long = System.currentTimeMillis()) {
        dao.resetForRetry(id, nowMs)
    }

    suspend fun countPending(): Int = dao.countPending()

    suspend fun clearAll() {
        dao.clearAll()
    }

    private fun CourtSmsQueueEntity.toSummary(): CourtSmsQueueItem {
        val sender = runCatching { crypto.decrypt(senderCipher) }.getOrDefault("未知号码")
        val content = runCatching { crypto.decrypt(contentCipher) }.getOrDefault("（密文无法解密）")
        val singleLine = content.replace('\n', ' ').replace('\r', ' ').trim()
        val preview = if (singleLine.length > PREVIEW_LIMIT) {
            singleLine.take(PREVIEW_LIMIT) + "…"
        } else {
            singleLine
        }
        return CourtSmsQueueItem(
            id = id,
            sender = sender.ifBlank { "未知号码" },
            preview = preview,
            matchReason = matchReason,
            receivedAtMs = receivedAtMs,
            status = status,
            remoteSmsId = remoteSmsId,
            retryCount = retryCount,
            lastError = lastError,
        )
    }

    companion object {
        const val MAX_RETRIES = 6
        private const val PREVIEW_LIMIT = 56
    }
}
