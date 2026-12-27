package top.xlaw.fachuan.ui.tasks

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.TaskItem
import top.xlaw.fachuan.core.model.UsageSummary

/** 任务中心屏幕纯逻辑单测（X1 / X5：时间戳展示、token 可读化、用量首行）。 */
class TaskCenterLogicTest {
    @Test
    fun taskTimeLabelFormatsIsoTimestampToMonthDayTime() {
        assertEquals("12-27 06:30", taskTimeLabel("2026-12-27T06:30:12.123456+08:00"))
        assertEquals("12-27 06:30", taskTimeLabel("2026-12-27T06:30:00Z"))
        assertEquals("2026-12-27", taskTimeLabel("2026-12-27"))
        assertEquals("", taskTimeLabel("  "))
        assertEquals("not-a-date", taskTimeLabel("not-a-date"))
    }

    @Test
    fun usageTokenLabelCompactsLargeNumbers() {
        assertEquals("0", usageTokenLabel(0))
        assertEquals("0", usageTokenLabel(-5))
        assertEquals("999", usageTokenLabel(999))
        assertEquals("9,876", usageTokenLabel(9_876))
        assertEquals("1.2万", usageTokenLabel(12_345))
        assertEquals("1.23亿", usageTokenLabel(123_456_789))
    }

    @Test
    fun usageHeadlineIncludesRunsFailureAndCacheRateOnlyWhenPresent() {
        val plain = UsageSummary(totalTokens = 12_345, runs = 3)
        assertEquals("1.2万 tokens · 3 轮", usageHeadline(plain))

        val rich = UsageSummary(
            totalTokens = 500,
            runs = 4,
            errorRuns = 1,
            cacheHitRate = 0.25,
        )
        assertEquals("500 tokens · 4 轮 · 失败 1 · 缓存命中 25%", usageHeadline(rich))
    }

    @Test
    fun unknownStateShowsNoRecordLabelInsteadOfGenericUnknown() {
        // N-R3-04：TaskItem 只暴露归一化枚举，无法区分真 Unknown 与空 task_state；
        // 展示层统一改文案为「未记录状态」，不删除条目。
        assertEquals("未记录状态", taskStatusLabel(TaskItem.TaskState.Unknown))
        assertEquals(TaskItem.TaskState.Unknown.label, "未知状态")
        // 其他状态保留原标签（纯函数不改语义）。
        assertEquals("排队中", taskStatusLabel(TaskItem.TaskState.Queued))
        assertEquals("运行中", taskStatusLabel(TaskItem.TaskState.Running))
        assertEquals("失败", taskStatusLabel(TaskItem.TaskState.Failed))
        assertEquals("已完成", taskStatusLabel(TaskItem.TaskState.Succeeded))
        assertEquals("已取消", taskStatusLabel(TaskItem.TaskState.Cancelled))
    }

    @Test
    fun noRecordHistoryTasksSortToBottom() {
        val items = listOf(
            TaskItem("u-old", state = TaskItem.TaskState.Unknown, updatedAt = "2026-11-19T16:17:00Z"),
            TaskItem("u-new", state = TaskItem.TaskState.Unknown, updatedAt = "2026-11-20T16:17:00Z"),
            TaskItem("cancelled", state = TaskItem.TaskState.Cancelled, updatedAt = "2026-12-20T00:00:00Z"),
            TaskItem("succeeded", state = TaskItem.TaskState.Succeeded, updatedAt = "2026-12-25T00:00:00Z"),
            TaskItem("failed", state = TaskItem.TaskState.Failed, updatedAt = "2026-12-24T00:00:00Z"),
            TaskItem("queued", state = TaskItem.TaskState.Queued, updatedAt = "2026-12-20T00:00:00Z"),
            TaskItem("running", state = TaskItem.TaskState.Running, updatedAt = "2026-12-20T00:00:00Z"),
        )
        val ordered = orderTasksForDisplay(items)
        assertEquals(
            listOf("running", "queued", "failed", "succeeded", "cancelled", "u-new", "u-old"),
            ordered.map { it.sessionId },
        )
        // 不删除历史任务：条目数不变。
        assertEquals(items.size, ordered.size)
    }

    @Test
    fun displayRankKeepsActiveFirstAndNoRecordLast() {
        assertEquals(0, taskDisplayRank(TaskItem.TaskState.Running))
        assertEquals(1, taskDisplayRank(TaskItem.TaskState.Queued))
        assertEquals(2, taskDisplayRank(TaskItem.TaskState.Failed))
        assertEquals(3, taskDisplayRank(TaskItem.TaskState.Succeeded))
        assertEquals(4, taskDisplayRank(TaskItem.TaskState.Cancelled))
        assertEquals(5, taskDisplayRank(TaskItem.TaskState.Unknown))
        assertTrue(orderTasksForDisplay(emptyList()).isEmpty())
    }
}
