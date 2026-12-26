package top.xlaw.fachuan.notify

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.os.Build

/**
 * 本地通知渠道（对齐 REVIEW §6「渠道按类型分」/ §8 Phase 2，lanes/backend-contract.md §8.2）。
 *
 * - **审批与提问**（[CHANNEL_PENDING]）：`IMPORTANCE_HIGH`，带提示音与震动、可横幅提醒——律师需要尽快处理待办；
 *   正文仍只用 [NotifyPolicy.maskedBody] 的固定脱敏文案，渠道高优先级不携带任何案件内容；
 * - **后台任务 / 流式完成**（[CHANNEL_TASKS] / [CHANNEL_STREAM]）：保持 `IMPORTANCE_LOW`，静音、不震动。
 *
 * 渠道 id 变更史：Android 不允许应用在渠道创建后调高其 importance（系统忽略），
 * 旧 `fachuan_pending` 已按 LOW 建在用户设备上，因此审批/提问改用新 id `fachuan_pending_v2`
 * 并在 [ensureChannels] 里删除旧渠道，保证升级用户也能拿到高优先级提醒且设置页不出现重复渠道。
 */
object NotificationChannels {
    const val CHANNEL_TASKS = "fachuan_tasks"
    const val CHANNEL_PENDING = "fachuan_pending_v2"
    const val CHANNEL_STREAM = "fachuan_stream"

    /** 旧版低优先级审批渠道 id（仅用于升级时清理，新代码不再引用）。 */
    private const val LEGACY_CHANNEL_PENDING = "fachuan_pending"

    /** 在 API 26+ 创建/校正三个通知渠道；重复调用安全。 */
    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
        runCatching { manager.deleteNotificationChannel(LEGACY_CHANNEL_PENDING) }
        val channels =
            listOf(
                channel(
                    id = CHANNEL_TASKS,
                    name = "后台任务",
                    description = "后台任务完成提醒",
                ),
                channel(
                    id = CHANNEL_PENDING,
                    name = "审批与提问",
                    description = "审批操作与提问待办提醒（高优先级，含提示音与震动）",
                ),
                channel(
                    id = CHANNEL_STREAM,
                    name = "流式完成",
                    description = "流式回复完成提醒",
                ),
            )
        manager.createNotificationChannels(channels)
    }

    /** 审批/提问（需要律师尽快处理）走 HIGH 渠道；任务/流式保持 LOW 低打扰。 */
    fun isHighPriority(kind: NotifyKind): Boolean = kind == NotifyKind.Approval || kind == NotifyKind.Question

    /** 各通知类别使用的渠道 id（本地通知与远程推送共用）。 */
    fun channelFor(kind: NotifyKind): String = when (kind) {
        NotifyKind.Approval, NotifyKind.Question -> CHANNEL_PENDING
        NotifyKind.TaskDone, NotifyKind.TaskFailed -> CHANNEL_TASKS
        NotifyKind.StreamDone -> CHANNEL_STREAM
    }

    /** 渠道 importance 纯映射（可 JVM 单测）：审批/提问 HIGH，其余 LOW。 */
    fun importanceFor(channelId: String): Int =
        if (channelId == CHANNEL_PENDING) NotificationManager.IMPORTANCE_HIGH else NotificationManager.IMPORTANCE_LOW

    private fun channel(id: String, name: String, description: String): NotificationChannel =
        NotificationChannel(id, name, importanceFor(id)).apply {
            this.description = description
            if (importanceFor(id) == NotificationManager.IMPORTANCE_HIGH) {
                // 保留系统默认提示音（不调用 setSound(null, null)），开启震动；正文仍为脱敏固定文案
                enableVibration(true)
                vibrationPattern = longArrayOf(0, 200, 120, 200)
            } else {
                setSound(null, null)
                enableVibration(false)
            }
        }
}
