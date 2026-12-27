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
 * - 投递闸控依次检查：系统通知总开关 → `POST_NOTIFICATIONS` 运行时权限 → 用户设置开关
 *   （[notificationsEnabled]）→ [NotifyPolicy.shouldNotify]；旧实现把权限误当设置开关（审计 D-22 / S-06）；
 * - 本进程投递过的待办记在进程级 [PendingNotificationRegistry.tracker]：同一条目不重复提醒，
 *   审批/提问处理完后用 [cancelApproval] / [cancelQuestion] 撤回对应通知并留下「已撤回」墓碑，
 *   切会话/Activity 重建时残留的旧卡不会再把同一条通知重弹（N-R3-03 现象 B）；
 *   [notifyApproval] / [notifyQuestion] 的 `authoritative = true` 只给全局权威待办快照使用，
 *   服务端再次确认 pending 时解除墓碑抑制；
 * - 投递前还会检查 [NotificationManager.getActiveNotifications]：通知栏已有同 tag/id 时只恢复跟踪，
 *   不再重复 notify（避免重新响铃/弹横幅）。
 */
class PendingNotifier(
    private val context: Context,
    private val notificationManager: NotificationManager,
    private val tracker: PendingNotificationTracker = PendingNotificationRegistry.tracker,
    private val notificationsEnabled: () -> Boolean = { true },
) {
    init {
        NotificationChannels.ensureChannels(context)
    }

    /**
     * 当前会话投影里看到待审批：`authoritative = false`（默认），已撤回条目会被墓碑拦截。
     * 全局待办快照（服务端权威）请传 `authoritative = true` 以解除墓碑并允许重新提醒。
     */
    fun notifyApproval(approval: PendingApproval, accountId: String, authoritative: Boolean = false) {
        val sessionId = approval.sessionId.orEmpty()
        val itemId = approval.approvalId
        if (itemId.isBlank() || sessionId.isBlank() || accountId.isBlank()) return
        notifyPending(
            kind = NotifyKind.Approval,
            action = ACTION_APPROVAL,
            accountId = accountId,
            sessionId = sessionId,
            itemId = itemId,
            authoritative = authoritative,
        )
    }

    /** 同 [notifyApproval]：`authoritative = true` 仅用于全局待办快照。 */
    fun notifyQuestion(question: PendingQuestion, accountId: String, authoritative: Boolean = false) {
        val itemId = question.questionId
        if (itemId.isBlank() || question.sessionId.isBlank() || accountId.isBlank()) return
        notifyPending(
            kind = NotifyKind.Question,
            action = ACTION_QUESTION,
            accountId = accountId,
            sessionId = question.sessionId,
            itemId = itemId,
            authoritative = authoritative,
        )
    }

    private fun notifyPending(
        kind: NotifyKind,
        action: String,
        accountId: String,
        sessionId: String,
        itemId: String,
        authoritative: Boolean,
    ) {
        val ref = PendingNotificationRef(kind, accountId, sessionId, itemId)
        if (authoritative) tracker.rearm(kind, itemId)
        if (tracker.blocksNotify(kind, itemId)) return
        if (hasActiveNotification(sessionId, ref.notificationKey)) {
            // 通知栏已有同 tag/id（如进程重建后通知仍在栏里）：只恢复跟踪，不再 notify 避免再次提醒。
            tracker.mark(ref)
            return
        }
        val posted = post(
            kind = kind,
            channelId = NotificationChannels.channelFor(kind),
            action = action,
            accountId = accountId,
            sessionId = sessionId,
            itemId = itemId,
        )
        if (posted) tracker.mark(ref)
    }

    private fun hasActiveNotification(sessionId: String, notificationKey: Int): Boolean =
        notificationManager.activeNotifications.any { it.tag == sessionId && it.id == notificationKey }

    fun notifyTaskDone(sessionId: String, finished: Boolean, accountId: String) {
        if (sessionId.isBlank() || accountId.isBlank()) return
        val kind = if (finished) NotifyKind.TaskDone else NotifyKind.TaskFailed
        post(
            kind = kind,
            channelId = NotificationChannels.channelFor(kind),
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
        // 直接以 areNotificationsEnabled() 作为首个早退条件：既跳过系统关闭，也满足 Lint NotificationPermission 静态检查。
        if (!notificationManager.areNotificationsEnabled()) return
        if (!hasPostNotificationPermission(context)) return
        if (!NotifyPolicy.shouldNotify(notificationsEnabled(), NotifyKind.TaskDone)) return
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

    /** 当前已投递并跟踪的审批 id（全局观察者对账用；可按账号过滤）。 */
    fun trackedApprovalIds(accountId: String? = null): Set<String> = tracker.itemIds(NotifyKind.Approval, accountId)

    /** 当前已投递并跟踪的提问 id（全局观察者对账用；可按账号过滤）。 */
    fun trackedQuestionIds(accountId: String? = null): Set<String> = tracker.itemIds(NotifyKind.Question, accountId)

    /**
     * 审批已处理（成功提交/卡片消失）后撤回对应通知。
     * 只撤回本进程确实投递过的条目，返回是否真的撤回了通知；未投递过的也会留「已撤回」墓碑。
     */
    fun cancelApproval(approvalId: String): Boolean = cancelTracked(NotifyKind.Approval, approvalId)

    /** 提问已处理（提交/跳过）后撤回对应通知；只撤回本进程确实投递过的条目。 */
    fun cancelQuestion(questionId: String): Boolean = cancelTracked(NotifyKind.Question, questionId)

    /** 退登/换号时撤回本应用投递的全部通知。 */
    fun cancelAll() {
        tracker.clear()
        notificationManager.cancelAll()
    }

    /** 按会话撤回通知（退出/删除会话、退登时使用）；通知 tag 即 sessionId，跨进程仍可定位。 */
    fun cancelForSession(sessionId: String) {
        if (sessionId.isBlank()) return
        tracker.clearSession(sessionId)
        for (active in notificationManager.activeNotifications) {
            if (active.tag == sessionId) {
                notificationManager.cancel(sessionId, active.id)
            }
        }
    }

    private fun cancelTracked(kind: NotifyKind, itemId: String): Boolean {
        val ref = tracker.cancel(kind, itemId)
        if (ref == null) {
            // 即使本进程未投递过该条目（或已撤回），也留墓碑防止会话旧卡再弹。
            return false
        }
        notificationManager.cancel(ref.sessionId, ref.notificationKey)
        return true
    }

    private fun post(
        kind: NotifyKind,
        channelId: String,
        action: String,
        accountId: String,
        sessionId: String,
        itemId: String,
    ): Boolean {
        // 直接以 areNotificationsEnabled() 作为首个早退条件：既跳过系统关闭，也满足 Lint NotificationPermission 静态检查。
        if (!notificationManager.areNotificationsEnabled()) return false
        if (!hasPostNotificationPermission(context)) return false
        if (!NotifyPolicy.shouldNotify(notificationsEnabled(), kind)) return false
        val key = NotifyPolicy.notificationKey(accountId, sessionId, itemId)
        val body = NotifyPolicy.maskedBody(kind)
        val highPriority = NotificationChannels.isHighPriority(kind)
        val notification =
            NotificationCompat.Builder(context, channelId)
                .setSmallIcon(R.drawable.ic_launcher_foreground)
                .setContentTitle(NOTIFICATION_TITLE)
                .setContentText(body)
                .setStyle(NotificationCompat.BigTextStyle().bigText(body))
                .setPriority(if (highPriority) NotificationCompat.PRIORITY_HIGH else NotificationCompat.PRIORITY_LOW)
                .setCategory(NotificationCompat.CATEGORY_REMINDER)
                .setVisibility(NotificationCompat.VISIBILITY_PRIVATE)
                .setOnlyAlertOnce(true)
                .setAutoCancel(true)
                .setContentIntent(navigationIntent(action, accountId, sessionId, key))
                .build()
        notificationManager.notify(sessionId, key, notification)
        return true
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
