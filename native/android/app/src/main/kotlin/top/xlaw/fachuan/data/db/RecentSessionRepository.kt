package top.xlaw.fachuan.data.db

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import top.xlaw.fachuan.core.model.SessionSummary
import top.xlaw.fachuan.core.security.CryptoProvider

/**
 * 会话列表缓存仓库：标题/摘要字段级加密进出库（REVIEW §2.3 律所数据安全红线）。
 * 明文索引字段（sessionId / updatedAt / sortKey）用于排序与去重，不承载业务正文。
 */
class RecentSessionRepository(private val dao: RecentSessionDao, private val crypto: CryptoProvider) {
    suspend fun save(summary: SessionSummary) {
        val title = summary.title.orEmpty()
        dao.upsert(
            RecentSessionEntity(
                sessionId = summary.sessionId,
                titleCipher = if (title.isEmpty()) "" else crypto.encrypt(title),
                updatedAt = summary.lastEventId ?: 0L,
                sortKey = summary.updatedAt ?: summary.sessionId,
            ),
        )
    }

    suspend fun latest(limit: Int): List<SessionSummary> = dao.latest(limit).map { it.toModel() }

    fun observe(limit: Int): Flow<List<SessionSummary>> = dao.observe(limit).map { rows -> rows.map { it.toModel() } }

    suspend fun remove(sessionId: String) = dao.deleteById(sessionId)

    suspend fun clear() = dao.clear()

    private fun RecentSessionEntity.toModel(): SessionSummary = SessionSummary(
        sessionId = sessionId,
        title = if (titleCipher.isEmpty()) null else crypto.decrypt(titleCipher),
        updatedAt = sortKey,
        lastEventId = updatedAt,
    )
}
