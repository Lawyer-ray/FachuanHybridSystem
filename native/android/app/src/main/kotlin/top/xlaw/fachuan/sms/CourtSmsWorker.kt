package top.xlaw.fachuan.sms

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.provider.Telephony
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import org.koin.core.context.GlobalContext
import java.util.concurrent.TimeUnit

/**
 * 法院短信后台扫描与上传 Worker（WorkManager 2.12.0）。
 *
 * - 周期任务每 15 分钟保底扫描一次 `content://sms/inbox`；
 * - 广播门铃或回前台触发的一次性任务负责秒级补扫；
 * - 仅在有失败重试项且非未登录时返回 [Result.retry]，由 WorkManager 指数退避重试。
 */
class CourtSmsSyncWorker(appContext: Context, params: WorkerParameters) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result {
        val engine = GlobalContext.getOrNull()?.getOrNull<CourtSmsSyncEngine>() ?: return Result.retry()
        val report = engine.syncIncremental(force = false)
        return if (report.failedCount > 0 && !report.authExpired) {
            Result.retry()
        } else {
            Result.success()
        }
    }
}

/**
 * 极简短信到达“门铃”：仅监听系统 `SMS_RECEIVED`（限定 `android.permission.BROADCAST_SMS`），
 * 不做分片解析、不读正文、不发网络请求；仅延迟 3 秒唤醒 [CourtSmsSyncWorker] 扫描系统短信库，
 * 等系统默认短信 App 把长短信完整拼装落库后再读取。
 */
class CourtSmsTriggerReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action != Telephony.Sms.Intents.SMS_RECEIVED_ACTION) return
        CourtSmsScheduler.triggerSoon(context, delaySeconds = TRIGGER_DELAY_SECONDS)
    }

    companion object {
        private const val TRIGGER_DELAY_SECONDS = 3L
    }
}

/** WorkManager 调度封装：统一管理 15 分钟周期扫描与一次性补扫任务。 */
object CourtSmsScheduler {
    private const val PERIODIC_WORK_NAME = "fachuan_court_sms_periodic"
    private const val IMMEDIATE_WORK_NAME = "fachuan_court_sms_immediate"
    private const val PERIODIC_INTERVAL_MINUTES = 15L
    private const val BACKOFF_DELAY_SECONDS = 30L

    private fun networkConstraints(): Constraints = Constraints.Builder()
        .setRequiredNetworkType(NetworkType.CONNECTED)
        .build()

    /** 按用户开关开启或停止 15 分钟周期扫描任务。 */
    fun syncSchedule(context: Context, enabled: Boolean) {
        val wm = WorkManager.getInstance(context.applicationContext)
        if (!enabled) {
            wm.cancelUniqueWork(PERIODIC_WORK_NAME)
            wm.cancelUniqueWork(IMMEDIATE_WORK_NAME)
            return
        }
        val periodic = PeriodicWorkRequestBuilder<CourtSmsSyncWorker>(
            PERIODIC_INTERVAL_MINUTES,
            TimeUnit.MINUTES,
        ).setConstraints(networkConstraints())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, BACKOFF_DELAY_SECONDS, TimeUnit.SECONDS)
            .build()
        wm.enqueueUniquePeriodicWork(
            PERIODIC_WORK_NAME,
            ExistingPeriodicWorkPolicy.UPDATE,
            periodic,
        )
    }

    /** 安排一次带短暂延迟的增量扫描（连续触发时自动合并去抖）。 */
    fun triggerSoon(context: Context, delaySeconds: Long = 3L) {
        val wm = WorkManager.getInstance(context.applicationContext)
        val req = OneTimeWorkRequestBuilder<CourtSmsSyncWorker>()
            .setInitialDelay(delaySeconds.coerceAtLeast(0L), TimeUnit.SECONDS)
            .setConstraints(networkConstraints())
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, BACKOFF_DELAY_SECONDS, TimeUnit.SECONDS)
            .build()
        wm.enqueueUniqueWork(IMMEDIATE_WORK_NAME, ExistingWorkPolicy.REPLACE, req)
    }
}
