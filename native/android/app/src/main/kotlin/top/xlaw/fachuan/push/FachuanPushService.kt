package top.xlaw.fachuan.push

import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import androidx.core.app.NotificationCompat
import androidx.core.content.edit
import org.koin.core.context.GlobalContext
import org.unifiedpush.android.connector.FailedReason
import org.unifiedpush.android.connector.PushService
import org.unifiedpush.android.connector.data.PushEndpoint
import org.unifiedpush.android.connector.data.PushMessage
import top.xlaw.fachuan.MainActivity
import top.xlaw.fachuan.data.settings.SettingsMirror
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.notify.NotificationChannels
import top.xlaw.fachuan.notify.NotifyKind
import top.xlaw.fachuan.notify.NotifyPolicy
import top.xlaw.fachuan.notify.PendingNotifier

/**
 * UnifiedPush 推送服务（REVIEW §6 / lanes/push.md §1.3–1.4）。
 *
 * 事件入口是 `PushService`（3.x 现代 API；`MessagingReceiver` 已废弃）。
 * 库 AAR 自带 receiver / RaiseToForegroundService / queries，App 只声明本 service。
 *
 * 行为：
 * - `onNewEndpoint`：把 endpoint 写入本地 PushRegistry（后端登记由上层在登录态下 POST /agent/devices/push）
 * - `onMessage`：解析最小脱敏 JSON → 弹本地通知（按 kind 选渠道；正文只用通用文案；点击只导航）；
 *   **必须过 [NotifyPolicy.canDeliver]**：系统通知开关 + `POST_NOTIFICATIONS` 权限 + 用户设置开关
 *   （[SettingsMirror] 进程内镜像，由 [top.xlaw.fachuan.data.settings.SettingsStore] 每次读写刷新；
 *   旧实现绕过设置开关与 `NotifyPolicy`，审计 D-22 / S-06）；
 * - `onUnregistered` / `onRegistrationFailed` / `onTempUnavailable`：更新本地状态、清除 endpoint
 */
class FachuanPushService : PushService() {
    override fun onNewEndpoint(endpoint: PushEndpoint, instance: String) {
        PushRegistry.saveEndpoint(this, instance, endpoint.url)
        // 后端登记需登录态与网络：IO 后台线程 POST /agent/devices/push；
        // Koin 未初始化或未登录则跳过，等 App 层登录后 / ON_RESUME 补登记（不打断推送服务）。
        runCatching { PushDeviceSync.registerIfPossible(this) }
    }

    override fun onMessage(message: PushMessage, instance: String) {
        val payload = PushPayloadParser.parse(message.content) ?: return
        val kind = payload.notifyKind ?: return
        showNotification(kind, payload.sessionId)
    }

    override fun onRegistrationFailed(reason: FailedReason, instance: String) {
        PushRegistry.markRegistrationFailed(this, reason.name)
    }

    override fun onUnregistered(instance: String) {
        PushRegistry.clear(this)
    }

    override fun onTempUnavailable(instance: String) {
        PushRegistry.markTempUnavailable(this)
    }

    private fun showNotification(kind: PushKind, sessionId: String) {
        val manager = getSystemService(NotificationManager::class.java) ?: return
        NotificationChannels.ensureChannels(this)
        val notifyKind = when (kind) {
            PushKind.ApprovalPending -> NotifyKind.Approval
            PushKind.TaskDone -> NotifyKind.TaskDone
            PushKind.TaskFailed -> NotifyKind.TaskFailed
        }
        // 先判开关与权限（与 PendingNotifier 共用 NotifyPolicy.canDeliver）：用户关通知开关则不弹。
        if (!manager.areNotificationsEnabled()) return
        if (!NotifyPolicy.canDeliver(
                systemNotificationsEnabled = true,
                postPermissionGranted = PendingNotifier.hasPostNotificationPermission(this),
                notificationsEnabled = notificationsEnabled(),
                kind = notifyKind,
            )
        ) {
            return
        }
        val channelId = NotificationChannels.channelFor(notifyKind)
        // 通知 id 只由 sessionId + kind 派生；点击导航携带最近登录的脱敏 accountId 供归属校验
        val key = NotifyPolicy.notificationKey("push", sessionId, kind.wire)
        val accountId = PushRegistry.accountId(this)
        val intent = Intent(this, MainActivity::class.java).apply {
            action = when (kind) {
                PushKind.ApprovalPending -> PendingNotifier.ACTION_APPROVAL
                PushKind.TaskDone, PushKind.TaskFailed -> PendingNotifier.ACTION_TASK_DONE
            }
            if (!accountId.isNullOrBlank()) {
                putExtra(PendingNotifier.EXTRA_ACCOUNT_ID, accountId)
            }
            putExtra(PendingNotifier.EXTRA_SESSION_ID, sessionId)
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pendingIntent = PendingIntent.getActivity(
            this,
            key,
            intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val highPriority = NotificationChannels.isHighPriority(notifyKind)
        val notification = NotificationCompat.Builder(this, channelId)
            .setSmallIcon(top.xlaw.fachuan.R.drawable.ic_launcher_foreground)
            .setContentTitle("法穿")
            .setContentText(NotifyPolicy.maskedBody(notifyKind))
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setAutoCancel(true)
            .setContentIntent(pendingIntent)
            .setPriority(if (highPriority) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_LOW)
            .build()
        try {
            manager.notify(key, notification)
        } catch (_: SecurityException) {
            // 无 POST_NOTIFICATIONS 权限：静默降级（不崩）
        }
    }

    /**
     * 读取用户设置里的通知总开关：先让 Koin 建出 [SettingsStore]（`init` 挂到镜像），
     * 再由 [SettingsMirror.notificationsEnabledSnapshot] 读热镜像或做一次有上限的同步首读
     * （纯后台推送进程没有 UI 订阅设置流）。
     */
    private fun notificationsEnabled(): Boolean {
        runCatching { GlobalContext.getOrNull()?.get<SettingsStore>() }
        return SettingsMirror.notificationsEnabledSnapshot()
    }

    companion object {
        /** 供 PushRegistry 与单测引用（不依赖实例）。 */
        fun instanceDefault(): String = org.unifiedpush.android.connector.INSTANCE_DEFAULT
    }
}

/** UnifiedPush endpoint 本地存储（只存 endpoint 与状态，不写日志；登出清空）。 */
object PushRegistry {
    private const val PREFS = "fachuan_push"
    private const val KEY_ENDPOINT = "endpoint"
    private const val KEY_INSTANCE = "instance"
    private const val KEY_STATUS = "status"
    private const val KEY_ERROR = "error"
    private const val KEY_ACCOUNT_ID = "account_id"

    /** 后端登记状态（独立键，不覆盖 UnifiedPush 本地 `status` 语义；`ok` / `failed`）。 */
    private const val KEY_BACKEND_STATUS = "backend_status"

    /** 后端登记失败原因码（只存短码，绝不存 endpoint/token）。 */
    private const val KEY_BACKEND_ERROR = "backend_error"

    /** 后端登记成功后的本地 status 值（区分「UnifiedPush 本地已注册」与「后端已登记」）。 */
    const val STATUS_REGISTERED_BACKEND = "registered_backend"

    fun saveAccountId(context: Context, accountId: String) {
        prefs(context).edit { putString(KEY_ACCOUNT_ID, accountId) }
    }

    fun accountId(context: Context): String? = prefs(context).getString(KEY_ACCOUNT_ID, null)

    fun saveEndpoint(context: Context, instance: String, endpoint: String) {
        prefs(context).edit {
            putString(KEY_ENDPOINT, endpoint)
            putString(KEY_INSTANCE, instance)
            putString(KEY_STATUS, "registered")
            remove(KEY_ERROR)
        }
    }

    fun endpoint(context: Context): String? = prefs(context).getString(KEY_ENDPOINT, null)

    fun instance(context: Context): String = prefs(context).getString(KEY_INSTANCE, null) ?: "default"

    fun status(context: Context): String = prefs(context).getString(KEY_STATUS, null) ?: "idle"

    fun lastError(context: Context): String? = prefs(context).getString(KEY_ERROR, null)

    fun backendStatus(context: Context): String? = prefs(context).getString(KEY_BACKEND_STATUS, null)

    fun backendError(context: Context): String? = prefs(context).getString(KEY_BACKEND_ERROR, null)

    /** 后端 `POST /agent/devices/push` 登记成功：status 置 `registered_backend`，清失败原因。 */
    fun markBackendRegistered(context: Context) {
        prefs(context).edit {
            putString(KEY_STATUS, STATUS_REGISTERED_BACKEND)
            putString(KEY_BACKEND_STATUS, "ok")
            remove(KEY_BACKEND_ERROR)
        }
    }

    /** 后端登记失败：只记录独立 backend 状态与短原因码，不覆盖 UnifiedPush 本地 status。 */
    fun markBackendFailed(context: Context, reason: String) {
        prefs(context).edit {
            putString(KEY_BACKEND_STATUS, "failed")
            putString(KEY_BACKEND_ERROR, reason.take(64))
        }
    }

    fun markRegistrationFailed(context: Context, reason: String) {
        prefs(context).edit {
            putString(KEY_STATUS, "failed")
            putString(KEY_ERROR, reason)
        }
    }

    fun markTempUnavailable(context: Context) {
        prefs(context).edit {
            putString(KEY_STATUS, "temp_unavailable")
        }
    }

    /** 登出/关闭远程推送：清 endpoint 与状态（幂等）。 */
    fun clear(context: Context) {
        prefs(context).edit { clear() }
    }

    private fun prefs(context: Context) = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    /** 通知渠道常量转发（供上层判断渠道是否已创建）。 */
    fun ensureChannels(context: Context) = NotificationChannels.ensureChannels(context)

    /** 后台登记所需：把 payload 拼成 JSON（固定最小字段，无 PII）。 */
    fun registrationBody(instance: String, endpoint: String): String =
        """{"provider":"unifiedpush","endpoint":"${endpoint.replace(
            "\"",
            "",
        )}","instance":"${instance.replace("\"", "")}","platform":"android"}"""
}
