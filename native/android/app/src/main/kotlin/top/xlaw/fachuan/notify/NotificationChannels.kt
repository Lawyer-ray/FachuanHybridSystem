package top.xlaw.fachuan.notify

import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.os.Build

/**
 * 本地通知渠道（对齐 REVIEW §6「渠道按类型分」/ §8 Phase 2，lanes/backend-contract.md §8.2）。
 *
 * 三个渠道统一 `IMPORTANCE_LOW`：低优先级、不响铃；重复创建幂等，App 启动时调用 [ensureChannels]。
 */
object NotificationChannels {
    const val CHANNEL_TASKS = "fachuan_tasks"
    const val CHANNEL_PENDING = "fachuan_pending"
    const val CHANNEL_STREAM = "fachuan_stream"

    /** 在 API 26+ 创建/校正三个通知渠道；重复调用安全。 */
    fun ensureChannels(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        val manager = context.getSystemService(NotificationManager::class.java) ?: return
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
                    description = "审批操作与提问待办提醒",
                ),
                channel(
                    id = CHANNEL_STREAM,
                    name = "流式完成",
                    description = "流式回复完成提醒",
                ),
            )
        manager.createNotificationChannels(channels)
    }

    private fun channel(id: String, name: String, description: String): NotificationChannel =
        NotificationChannel(id, name, NotificationManager.IMPORTANCE_LOW).apply {
            this.description = description
            setSound(null, null)
            enableVibration(false)
        }
}
