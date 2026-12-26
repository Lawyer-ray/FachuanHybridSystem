package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.ToolState
import java.util.Locale

/** 工具卡耗时格式化（`toolStartedAt/toolEndedAt` 为毫秒时间戳）。 */
object ToolTimeline {
    fun durationLabel(startedAt: Long?, endedAt: Long?): String? {
        if (startedAt == null || endedAt == null) return null
        val elapsed = (endedAt - startedAt).coerceAtLeast(0L)
        return when {
            elapsed < 1000L -> "用时 ${elapsed}ms"

            elapsed < 60_000L -> "用时 ${String.format(Locale.US, "%.1fs", elapsed / 1000.0)}"

            else -> {
                val totalSeconds = elapsed / 1000L
                val minutes = totalSeconds / 60L
                val seconds = totalSeconds % 60L
                "用时 ${minutes}分${seconds}秒"
            }
        }
    }

    /** 工具卡处于可取消状态（准备中/执行中/等待审批）且有 toolCallId。 */
    fun canCancel(message: CopilotMessage): Boolean {
        if (message.toolCallId.isNullOrBlank()) return false
        return message.toolState == ToolState.Preparing ||
            message.toolState == ToolState.Running ||
            message.toolState == ToolState.Paused
    }
}

/**
 * 助手消息过程提示（`activityLog` / `compactionNotices` / `usage` 的紧凑展示，纯函数）：
 * 不新增巨大 UI，只给一行小字（如「上下文已压缩 · 思考了 3 步 · 本轮 1200 tokens」）。
 */
object MessageProcessSummary {
    fun hints(message: CopilotMessage): List<String> {
        val out = ArrayList<String>(3)
        val compaction = message.compactionNotices
        if (compaction.contains("end")) {
            out.add("上下文已压缩")
        } else if (compaction.contains("start")) {
            out.add("正在压缩上下文…")
        }
        val steps = message.activityLog.count { record ->
            record.status == "thinking" || record.status == "work" || record.status == "queued"
        }
        if (steps > 0) out.add("思考了 $steps 步")
        if (message.activityLog.any { it.status == "degraded" }) out.add("已降级回答")
        val tokens = message.usage?.totalTokens ?: 0
        if (tokens > 0) out.add("本轮 $tokens tokens")
        return out
    }

    fun line(message: CopilotMessage): String? = hints(message).takeIf { it.isNotEmpty() }?.joinToString(" · ")
}
