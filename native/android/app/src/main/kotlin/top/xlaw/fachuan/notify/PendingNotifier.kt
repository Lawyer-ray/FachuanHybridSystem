package top.xlaw.fachuan.notify

import android.Manifest
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import top.xlaw.fachuan.MainActivity
import top.xlaw.fachuan.R
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion

/**
 * 本地待办/后台任务通知器（对齐 REVIEW §6 隐私红线 / §8 Phase 2，lanes/backend-contract.md
 * §8.2 / §9.2 / §16-12）。
 *
 * - 正文只用 [NotifyPolicy.maskedBody] 的固定通用文案，绝不带会话标题/案名/当事人/工具参数/错误详情；
 * - 通知 id 用 [NotifyPolicy.notificationKey] 稳定哈希，同一项重复投递覆盖而不是叠加；
 * - [PendingIntent] 只携带账号与会话 id 用于点击导航，不携带动作参数，不直接审批或执行；
 * - 系统通知关闭或未授权 `POST_NOTIFICATIONS` 时静默跳过。
 */
class PendingNotifier(private val context: Context, private val notificationManager: NotificationManager) {
    init {
        NotificationChannels.ensureChannels(context)
    }

    fun notifyApproval(approval: PendingApproval, accountId: String) {
        val sessionId = approval.sessionId.orEmpty()
        if (approval.approvalId.isBlank() || sessionId.isBlank() || accountId.isBlank()) return
        post(
            kind = NotifyKind.Approval,
            channelId = NotificationChannels.CHANNEL_PENDING,
            action = ACTION_APPROVAL,
            accountId = accountId,
            sessionId = sessionId,
            itemId = approval.approvalId,
        )
    }

    fun notifyQuestion(question: PendingQuestion, accountId: String) {
        if (question.questionId.isBlank() || question.sessionId.isBlank() || accountId.isBlank()) return
        post(
            kind = NotifyKind.Question,
            channelId = NotificationChannels.CHANNEL_PENDING,
            action = ACTION_QUESTION,
            accountId = accountId,
            sessionId = question.sessionId,
            itemId = question.questionId,
        )
    }

    fun notifyTaskDone(sessionId: String, finished: Boolean, accountId: String) {
        if (sessionId.isBlank() || accountId.isBlank()) return
        post(
            kind = if (finished) NotifyKind.TaskDone else NotifyKind.TaskFailed,
            channelId = NotificationChannels.CHANNEL_TASKS,
            action = ACTION_TASK_DONE,
            accountId = accountId,
            sessionId = sessionId,
            itemId = TASK_ITEM_ID,
        )
    }

    /**
     * 法院短信自动上报成功后的脱敏本地提醒（绝不携带正文、案号或发送方号码）。
     * 点击经白名单深链 `fachuan://web/inbox` 跳到网页收件箱查看处理进度。
     */
    fun notifyCourtSmsUploaded(count: Int) {
        if (count <= 0) return
        if (!notificationManager.areNotificationsEnabled()) return
        if (!hasPostNotificationPermission(context)) return
        val body = "已自动上报 $count 条法院短信，点击查看处理进度"
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse("fachuan://web/inbox"), context, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        val pending = PendingIntent.getActivity(
            context,
            COURT_SMS_NOTIFY_ID,
            intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
        val notification = NotificationCompat.Builder(context, NotificationChannels.CHANNEL_TASKS)
            .setSmallIcon(R.drawable.ic_launcher_foreground)
            .setContentTitle(NOTIFICATION_TITLE)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setCategory(NotificationCompat.CATEGORY_STATUS)
            .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
            .setOnlyAlertOnce(true)
            .setAutoCancel(true)
            .setContentIntent(pending)
            .build()
        notificationManager.notify(COURT_SMS_NOTIFY_TAG, COURT_SMS_NOTIFY_ID, notification)
    }

    /** 退登/换号时撤回本应用投递的全部通知。 */
    fun cancelAll() {
        notificationManager.cancelAll()
    }

    /** 按会话撤回通知（退出/删除会话、退登时使用）；通知 tag 即 sessionId，跨进程仍可定位。 */
    fun cancelForSession(sessionId: String) {
        if (sessionId.isBlank()) return
        for (active in notificationManager.activeNotifications) {
            if (active.tag == sessionId) {
                notificationManager.cancel(sessionId, active.id)
            }
        }
    }

    private fun post(
        kind: NotifyKind,
        channelId: String,
        action: String,
        accountId: String,
        sessionId: String,
        itemId: String,
    ) {
        // 直接以 areNotificationsEnabled() 作为首个早退条件：既跳过系统关闭，也满足 Lint NotificationPermission 静态检查。
        if (!notificationManager.areNotificationsEnabled()) return
        if (!NotifyPolicy.shouldNotify(hasPostNotificationPermission(context), kind)) return
        val key = NotifyPolicy.notificationKey(accountId, sessionId, itemId)
        val body = NotifyPolicy.maskedBody(kind)
        val notification =
            NotificationCompat.Builder(context, channelId)
                .setSmallIcon(R.drawable.ic_launcher_foreground)
                .setContentTitle(NOTIFICATION_TITLE)
                .setContentText(body)
                .setStyle(NotificationCompat.BigTextStyle().bigText(body))
                .setPriority(NotificationCompat.PRIORITY_LOW)
                .setCategory(NotificationCompat.CATEGORY_REMINDER)
                .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
                .setOnlyAlertOnce(true)
                .setAutoCancel(true)
                .setContentIntent(navigationIntent(action, accountId, sessionId, key))
                .build()
        notificationManager.notify(sessionId, key, notification)
    }

    private fun navigationIntent(
        action: String,
        accountId: String,
        sessionId: String,
        requestCode: Int,
    ): PendingIntent {
        val intent =
            Intent(context, MainActivity::class.java).apply {
                this.action = action
                putExtra(EXTRA_ACCOUNT_ID, accountId)
                putExtra(EXTRA_SESSION_ID, sessionId)
                addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
            }
        return PendingIntent.getActivity(
            context,
            requestCode,
            intent,
            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
        )
    }

    companion object {
        const val ACTION_APPROVAL = "top.xlaw.fachuan.action.APPROVAL"
        const val ACTION_QUESTION = "top.xlaw.fachuan.action.QUESTION"
        const val ACTION_TASK_DONE = "top.xlaw.fachuan.action.TASK_DONE"
        const val EXTRA_ACCOUNT_ID = "top.xlaw.fachuan.extra.ACCOUNT_ID"
        const val EXTRA_SESSION_ID = "top.xlaw.fachuan.extra.SESSION_ID"

        private const val NOTIFICATION_TITLE = "法穿"
        private const val TASK_ITEM_ID = "task"
        private const val COURT_SMS_NOTIFY_TAG = "court_sms_upload"
        private const val COURT_SMS_NOTIFY_ID = 41026

        /** API 33+ 检查 `POST_NOTIFICATIONS` 运行时授权；API 26–32 不要求该权限。 */
        fun hasPostNotificationPermission(context: Context): Boolean {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) return true
            return ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) ==
                PackageManager.PERMISSION_GRANTED
        }

        /**
         * 只给判断：用户打开通知开关且尚未授权时返回 true，由 UI 层发起权限请求
         * （`ActivityResultContracts.RequestPermission`）；本方法不启动 Activity。
         */
        fun requestNotificationPermissionIfNeeded(context: Context, notificationsEnabled: Boolean): Boolean =
            notificationsEnabled && !hasPostNotificationPermission(context)
    }
}
