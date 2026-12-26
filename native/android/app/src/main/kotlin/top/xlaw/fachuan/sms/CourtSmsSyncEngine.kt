package top.xlaw.fachuan.sms

import android.content.Context
import android.os.Build
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.withContext
import top.xlaw.fachuan.core.auth.AuthManager
import top.xlaw.fachuan.core.net.ApiClient
import top.xlaw.fachuan.core.net.ApiError
import top.xlaw.fachuan.core.sms.CourtSmsFilter
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.notify.PendingNotifier

/** 单次扫描+投递的执行摘要（仅含计数与脱敏状态，不含短信原文或案号）。 */
data class CourtSmsSyncReport(
    val scannedCount: Int = 0,
    val matchedCount: Int = 0,
    val enqueuedCount: Int = 0,
    val uploadedCount: Int = 0,
    val failedCount: Int = 0,
    val skippedReason: String? = null,
    val authExpired: Boolean = false,
)

/**
 * 法院短信扫描与可靠上报编排器（Koin single）。
 *
 * - 负责把 `content://sms/inbox` 命中项加密写入 [CourtSmsRepository]，再经 [ApiClient.submitCourtSms]
 *   走现有 JWT 单飞鉴权通道送入后端 `CourtSMS` 流水线；
 * - 任何分支绝不把短信原文、号码或原始 HTTP 错误体写入日志或通知。
 */
class CourtSmsSyncEngine(
    private val context: Context,
    private val settingsStore: SettingsStore,
    private val repository: CourtSmsRepository,
    private val auth: AuthManager,
    private val api: ApiClient,
    private val notifier: PendingNotifier,
) {
    /** 增量扫描收件箱并冲刷待上传队列（供 WorkManager 周期任务、广播门铃及回前台触发）。 */
    suspend fun syncIncremental(force: Boolean = false): CourtSmsSyncReport {
        val settings = settingsStore.flow.first()
        if (!force && !settings.courtSmsSyncEnabled) {
            return CourtSmsSyncReport(skippedReason = "未开启自动收集")
        }
        if (!SmsInboxScanner.hasReadSmsPermission(context)) {
            return CourtSmsSyncReport(skippedReason = "缺少读取短信权限")
        }
        val nowMs = System.currentTimeMillis()
        val scan = withContext(Dispatchers.IO) {
            SmsInboxScanner.scanIncremental(
                context = context,
                afterSystemId = settings.courtSmsLastSystemId,
                nowMs = nowMs,
            )
        }
        val newCursor = maxOf(settings.courtSmsLastSystemId, scan.maxSystemId)
        settingsStore.update {
            it.copy(
                courtSmsLastSystemId = newCursor,
                courtSmsLastScanAtMs = nowMs,
            )
        }
        val enqueued = repository.enqueueMatched(scan.matched, nowMs = nowMs)
        val flush = flushPendingQueue(
            digits = CourtSmsFilter.normalizePhoneTail4(settings.courtSmsPhoneTail4),
            notifyOnUpload = settings.notificationsEnabled,
        )
        return CourtSmsSyncReport(
            scannedCount = scan.totalChecked,
            matchedCount = scan.matched.size,
            enqueuedCount = enqueued,
            uploadedCount = flush.uploadedCount,
            failedCount = flush.failedCount,
            authExpired = flush.authExpired,
        )
    }

    /** 手动回溯扫描最近 [days] 天收件箱，把命中的法院短信入队并立即尝试上报。 */
    suspend fun scanRecentDaysAndUpload(days: Int = 7): CourtSmsSyncReport {
        if (!SmsInboxScanner.hasReadSmsPermission(context)) {
            return CourtSmsSyncReport(skippedReason = "缺少读取短信权限")
        }
        val settings = settingsStore.flow.first()
        val nowMs = System.currentTimeMillis()
        val matched = withContext(Dispatchers.IO) {
            SmsInboxScanner.scanRecentDays(context = context, days = days, nowMs = nowMs)
        }
        val maxId = matched.maxOfOrNull { it.systemSmsId } ?: 0L
        settingsStore.update {
            it.copy(
                courtSmsLastSystemId = maxOf(it.courtSmsLastSystemId, maxId),
                courtSmsLastScanAtMs = nowMs,
            )
        }
        val enqueued = repository.enqueueMatched(matched, nowMs = nowMs)
        val flush = flushPendingQueue(
            digits = CourtSmsFilter.normalizePhoneTail4(settings.courtSmsPhoneTail4),
            notifyOnUpload = settings.notificationsEnabled,
        )
        return CourtSmsSyncReport(
            scannedCount = matched.size,
            matchedCount = matched.size,
            enqueuedCount = enqueued,
            uploadedCount = flush.uploadedCount,
            failedCount = flush.failedCount,
            authExpired = flush.authExpired,
        )
    }

    /** 手动重试单条失败记录。 */
    suspend fun retryQueuedItem(id: Long): CourtSmsSyncReport {
        repository.resetForRetry(id)
        val settings = settingsStore.flow.first()
        val flush = flushPendingQueue(
            digits = CourtSmsFilter.normalizePhoneTail4(settings.courtSmsPhoneTail4),
            notifyOnUpload = settings.notificationsEnabled,
        )
        return CourtSmsSyncReport(
            uploadedCount = flush.uploadedCount,
            failedCount = flush.failedCount,
            authExpired = flush.authExpired,
        )
    }

    /** 冲刷本地待上传队列（仅在已登录态发请求，未登录/401 不消耗重试次数）。 */
    suspend fun flushPendingQueue(digits: String?, notifyOnUpload: Boolean): FlushResult {
        if (auth.currentTokens() == null) {
            return FlushResult(uploadedCount = 0, failedCount = 0, authExpired = true)
        }
        val pending = repository.loadPendingForUpload()
        if (pending.isEmpty()) {
            return FlushResult(uploadedCount = 0, failedCount = 0, authExpired = false)
        }

        val deviceMark = buildDeviceMark()
        var uploaded = 0
        var failed = 0
        var authExpired = false

        for (item in pending) {
            repository.markUploading(item.id)
            try {
                val resp = withContext(Dispatchers.IO) {
                    api.submitCourtSms(
                        content = item.content,
                        receivedAtIso = CourtSmsFilter.formatReceivedAtIso(item.receivedAtMs),
                        sender = item.sender,
                        device = deviceMark,
                        digits = digits,
                    )
                }
                val remoteId = resp.data?.id ?: 0
                repository.markUploaded(item.id, remoteId)
                uploaded += 1
            } catch (_: ApiError.Unauthorized) {
                // 登录态失效时不计入失败重试上限，等用户重新登录后自动续传
                repository.resetForRetry(item.id)
                authExpired = true
                break
            } catch (_: ApiError.AccessVerificationRequired) {
                // 公网网关验证过期时不消耗重试上限，待前台完成 Cloudflare Access 验证后自动续传
                repository.resetForRetry(item.id)
                authExpired = true
                break
            } catch (e: ApiError.Http) {
                repository.markFailed(item.id, "服务端返回 HTTP ${e.status}")
                failed += 1
            } catch (_: ApiError.Transport) {
                repository.markFailed(item.id, "网络连接失败，稍后自动重试")
                failed += 1
            } catch (_: ApiError.Decode) {
                repository.markFailed(item.id, "响应格式异常")
                failed += 1
            }
        }

        if (uploaded > 0 && notifyOnUpload) {
            notifier.notifyCourtSmsUploaded(uploaded)
        }
        return FlushResult(uploadedCount = uploaded, failedCount = failed, authExpired = authExpired)
    }

    data class FlushResult(val uploadedCount: Int, val failedCount: Int, val authExpired: Boolean)

    companion object {
        fun buildDeviceMark(): String {
            val brand = Build.BRAND.orEmpty().trim()
            val model = Build.MODEL.orEmpty().trim()
            val joined = listOf(brand, model)
                .filter { it.isNotEmpty() }
                .distinctBy { it.lowercase() }
                .joinToString("-")
            return (joined.ifEmpty { "android" }).take(64)
        }
    }
}
