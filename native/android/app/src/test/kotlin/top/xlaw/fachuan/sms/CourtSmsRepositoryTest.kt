package top.xlaw.fachuan.sms

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.security.AesGcmCryptoProvider
import top.xlaw.fachuan.core.sms.CourtSmsFilter

/** 法院短信加密队列仓库单测：验证字段级 AES-GCM 加密、10 分钟去重幂等、失败重试流转。 */
class CourtSmsRepositoryTest {
    private class FakeCourtSmsQueueDao : CourtSmsQueueDao {
        private var nextId = 1L
        val rows = MutableStateFlow<List<CourtSmsQueueEntity>>(emptyList())

        override suspend fun insertIgnore(row: CourtSmsQueueEntity): Long {
            val current = rows.value
            if (current.any { it.dedupHash == row.dedupHash }) return -1L
            val inserted = row.copy(id = nextId++)
            rows.value = current + inserted
            return inserted.id
        }

        override suspend fun loadPendingForUpload(maxRetries: Int, limit: Int): List<CourtSmsQueueEntity> = rows.value
            .filter {
                (it.status == CourtSmsQueueStatus.PENDING || it.status == CourtSmsQueueStatus.FAILED) &&
                    it.retryCount < maxRetries
            }.sortedBy { it.receivedAtMs }
            .take(limit)

        override fun observeRecent(limit: Int): Flow<List<CourtSmsQueueEntity>> =
            rows.map { list -> list.sortedByDescending { it.receivedAtMs }.take(limit) }

        override suspend fun listRecent(limit: Int): List<CourtSmsQueueEntity> =
            rows.value.sortedByDescending { it.receivedAtMs }.take(limit)

        override suspend fun updateStatus(id: Long, status: String, nowMs: Long) {
            rows.value = rows.value.map {
                if (it.id == id) it.copy(status = status, updatedAtMs = nowMs) else it
            }
        }

        override suspend fun markUploaded(id: Long, remoteSmsId: Int, nowMs: Long) {
            rows.value = rows.value.map {
                if (it.id == id) {
                    it.copy(
                        status = CourtSmsQueueStatus.UPLOADED,
                        remoteSmsId = remoteSmsId,
                        lastError = "",
                        updatedAtMs = nowMs,
                    )
                } else {
                    it
                }
            }
        }

        override suspend fun markFailed(id: Long, error: String, nowMs: Long) {
            rows.value = rows.value.map {
                if (it.id == id) {
                    it.copy(
                        status = CourtSmsQueueStatus.FAILED,
                        retryCount = it.retryCount + 1,
                        lastError = error,
                        updatedAtMs = nowMs,
                    )
                } else {
                    it
                }
            }
        }

        override suspend fun resetForRetry(id: Long, nowMs: Long) {
            rows.value = rows.value.map {
                if (it.id == id) {
                    it.copy(
                        status = CourtSmsQueueStatus.PENDING,
                        retryCount = 0,
                        lastError = "",
                        updatedAtMs = nowMs,
                    )
                } else {
                    it
                }
            }
        }

        override suspend fun countPending(): Int = rows.value.count {
            it.status == CourtSmsQueueStatus.PENDING || it.status == CourtSmsQueueStatus.FAILED
        }

        override suspend fun clearAll() {
            rows.value = emptyList()
        }
    }

    @Test
    fun encryptsContentAndDeduplicatesWithinWindow() = runTest {
        val dao = FakeCourtSmsQueueDao()
        val crypto = AesGcmCryptoProvider(ByteArray(AesGcmCryptoProvider.KEY_SIZE_BYTES) { it.toByte() })
        val repo = CourtSmsRepository(dao, crypto)

        val baseTime = 1_766_700_000_000L
        val secretBody = "【某区法院】（2026）甲0101民初1001号开庭通知" // privacy-allow：虚构案号夹具
        val msg1 = MatchedInboxSms(101L, "12368", secretBody, baseTime + 5_000L, CourtSmsFilter.MatchReason.CASE_NUMBER)
        val msgDup =
            MatchedInboxSms(102L, "12368", secretBody, baseTime + 20_000L, CourtSmsFilter.MatchReason.CASE_NUMBER)

        val inserted = repo.enqueueMatched(listOf(msg1, msgDup), nowMs = baseTime + 25_000L)
        assertEquals(1, inserted)

        // 落库列必须是密文，绝不含明文正文或号码
        val stored = dao.rows.value.single()
        assertFalse(stored.contentCipher.contains("开庭通知"))
        assertFalse(stored.senderCipher.contains("12368"))

        // 取出待上传时正确还原明文
        val pending = repo.loadPendingForUpload()
        assertEquals(1, pending.size)
        assertEquals("12368", pending[0].sender)
        assertEquals(secretBody, pending[0].content)

        // 失败 → 重置 → 成功流转
        repo.markFailed(pending[0].id, "网络连接失败")
        assertEquals(1, repo.countPending())
        repo.resetForRetry(pending[0].id)
        repo.markUploaded(pending[0].id, remoteSmsId = 888)
        assertEquals(0, repo.countPending())

        val recent = repo.observeRecent().first()
        assertEquals(1, recent.size)
        assertEquals(CourtSmsQueueStatus.UPLOADED, recent[0].status)
        assertEquals(888, recent[0].remoteSmsId)
        assertTrue(recent[0].preview.contains("开庭通知"))
    }
}
