package top.xlaw.fachuan.notify

/**
 * 本地通知的纯逻辑规则（无 Android import，便于 JVM 单测；对齐 REVIEW §6 隐私红线 /
 * §8 Phase 2，lanes/backend-contract.md §8.2 / §16-12）。
 *
 * 通知正文只能使用固定通用文案：绝不拼入会话标题、案名、当事人、工具参数或错误详情。
 */
enum class NotifyKind {
    Approval,
    Question,
    TaskDone,
    TaskFailed,
    StreamDone,
}

/** 通知正文、通知 id 与投递闸控的唯一纯逻辑实现；[PendingNotifier] 只做 Android 适配。 */
object NotifyPolicy {
    private const val FNV_OFFSET_BASIS = -3750763034362895579L
    private const val FNV_PRIME = 1099511628211L

    /** 固定通用文案；函数没有动态入参，因此不可能携带会话动态内容。 */
    fun maskedBody(kind: NotifyKind): String = when (kind) {
        NotifyKind.Approval -> "有 1 条待审批操作，请打开查看"
        NotifyKind.Question -> "有 1 条待回答的问题"
        NotifyKind.TaskDone -> "后台任务已完成"
        NotifyKind.TaskFailed -> "后台任务未完成"
        NotifyKind.StreamDone -> "回复已完成，请打开查看"
    }

    /**
     * 通知 id：对 `(accountId, sessionId, itemId)` 做长度前缀编码后取 FNV-1a 64 位哈希，
     * 再截断为 32 位 Int。同一账号同一会话同一待办/任务稳定得到同一 id（重复投递覆盖而非叠加）。
     */
    fun notificationKey(accountId: String, sessionId: String, itemId: String): Int {
        val canonical =
            buildString {
                append(accountId.length).append(':').append(accountId)
                append('|').append(sessionId.length).append(':').append(sessionId)
                append('|').append(itemId.length).append(':').append(itemId)
            }
        return fnv1a64(canonical).toInt()
    }

    /** 用户关闭通知开关（或未授权通知）时一律不投递；所有通知类别都受同一开关闸控。 */
    fun shouldNotify(notificationsEnabled: Boolean, kind: NotifyKind): Boolean {
        if (!notificationsEnabled) return false
        return when (kind) {
            NotifyKind.Approval -> true
            NotifyKind.Question -> true
            NotifyKind.TaskDone -> true
            NotifyKind.TaskFailed -> true
            NotifyKind.StreamDone -> true
        }
    }

    /**
     * 完整投递闸控（纯函数）：系统通知总开关 + 运行时 `POST_NOTIFICATIONS` 权限 + 用户设置开关 + 类别策略。
     * [PendingNotifier] 与 [top.xlaw.fachuan.push.FachuanPushService] 共用同一口径，避免把权限误当设置开关
     * （旧实现把 `hasPostNotificationPermission(...)` 传给 `notificationsEnabled` 参数，用户关开关无效，审计 D-22 / S-06）。
     */
    fun canDeliver(
        systemNotificationsEnabled: Boolean,
        postPermissionGranted: Boolean,
        notificationsEnabled: Boolean,
        kind: NotifyKind,
    ): Boolean = systemNotificationsEnabled && postPermissionGranted && shouldNotify(notificationsEnabled, kind)

    private fun fnv1a64(value: String): Long {
        var hash = FNV_OFFSET_BASIS
        for (byte in value.toByteArray(Charsets.UTF_8)) {
            hash = hash xor (byte.toLong() and 0xffL)
            hash *= FNV_PRIME
        }
        return hash
    }
}
