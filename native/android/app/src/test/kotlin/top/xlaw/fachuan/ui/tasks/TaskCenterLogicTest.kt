package top.xlaw.fachuan.ui.tasks

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.TaskItem
import top.xlaw.fachuan.core.model.UsageDailyRow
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

    @Test
    fun usageTrendBarsEmptyAndSingleRow() {
        assertTrue(usageTrendBars(emptyList()).isEmpty())
        assertTrue(usageTrendBars(listOf(UsageDailyRow(day = "  ", inputTokens = 99))).isEmpty())

        val single = usageTrendBars(
            listOf(
                UsageDailyRow(
                    day = "2026-12-28",
                    inputTokens = 10,
                    outputTokens = 20,
                    cacheReadTokens = 30,
                    cacheWriteTokens = 40,
                ),
            ),
        )
        assertEquals(1, single.size)
        assertEquals("2026-12-28", single[0].day)
        // cacheRead(30) 不计入（对齐 UsageSummary.total_tokens）：10 + 20 + 40。
        assertEquals(70L, single[0].tokens)
        assertEquals(1f, single[0].fraction)
    }

    @Test
    fun usageTrendBarsSortsNormalizesAndKeepsZeroAtZero() {
        val rows = listOf(
            UsageDailyRow(day = "2026-12-28", inputTokens = 50),
            UsageDailyRow(day = "2026-12-26", outputTokens = 25, cacheReadTokens = 25),
            UsageDailyRow(day = "2026-12-27", runs = 2),
            UsageDailyRow(day = "", inputTokens = 999),
        )
        val bars = usageTrendBars(rows)
        assertEquals(listOf("2026-12-26", "2026-12-27", "2026-12-28"), bars.map { it.day })
        // 2026-12-26 只有 output(25) + cacheRead(25)，不含 cacheRead 后为 25。
        assertEquals(listOf(25L, 0L, 50L), bars.map { it.tokens })
        assertEquals(listOf(0.5f, 0f, 1f), bars.map { it.fraction })
    }

    @Test
    fun usageTrendBarsExcludesCacheReadToMatchSummaryTotal() {
        val withoutCacheRead = UsageDailyRow(
            day = "2026-12-28",
            inputTokens = 100,
            outputTokens = 50,
            cacheWriteTokens = 30,
        )
        val withCacheRead = withoutCacheRead.copy(cacheReadTokens = 9_000)
        val bar = usageTrendBars(listOf(withCacheRead)).single()
        assertEquals(180L, bar.tokens)
        assertEquals(1f, bar.fraction)
        // 与卡头 UsageSummary.total_tokens（input + output + cacheWrite）同口径。
        assertEquals(UsageSummary(totalTokens = 180).totalTokens, bar.tokens)
        // cacheRead 变化不影响趋势 tokens / 归一化。
        assertEquals(
            usageTrendBars(listOf(withoutCacheRead)).single(),
            bar,
        )
    }

    @Test
    fun usageBilledTokensMatchesSummaryTotalFormula() {
        // 与后端 UsageSummary.total_tokens 一致：input + output + cacheWrite，不含 cacheRead。
        assertEquals(180L, usageBilledTokens(inputTokens = 100, outputTokens = 50, cacheWriteTokens = 30))
        assertEquals(0L, usageBilledTokens(inputTokens = 0, outputTokens = 0, cacheWriteTokens = 0))
        assertEquals(60L, usageBilledTokens(inputTokens = 10, outputTokens = 20, cacheWriteTokens = 30))
    }

    @Test
    fun usageTrendBarsTakesLastNByDayAndFallsBackForInvalidMaxBars() {
        val rows = (1..10).map { day ->
            UsageDailyRow(day = "2026-12-${day.toString().padStart(2, '0')}", inputTokens = day * 10L)
        }
        val seven = usageTrendBars(rows)
        assertEquals(7, seven.size)
        assertEquals("2026-12-04", seven.first().day)
        assertEquals("2026-12-10", seven.last().day)
        assertEquals(1f, seven.last().fraction)
        assertEquals(0.4f, seven.first().fraction, 0.0001f)

        val three = usageTrendBars(rows, maxBars = 3)
        assertEquals(listOf("2026-12-08", "2026-12-09", "2026-12-10"), three.map { it.day })

        val invalid = usageTrendBars(rows, maxBars = 0)
        assertEquals(7, invalid.size)
        assertEquals(7, usageTrendBars(rows, maxBars = -2).size)
    }

    @Test
    fun usageTrendBarsMergesDuplicateDays() {
        val rows = listOf(
            UsageDailyRow(day = "2026-12-27", inputTokens = 10),
            UsageDailyRow(day = "2026-12-27", outputTokens = 15, cacheWriteTokens = 5),
            UsageDailyRow(day = "2026-12-28", inputTokens = 60),
        )
        val bars = usageTrendBars(rows)
        assertEquals(2, bars.size)
        assertEquals("2026-12-27", bars[0].day)
        assertEquals(30L, bars[0].tokens)
        assertEquals(0.5f, bars[0].fraction, 0.0001f)
        assertEquals(60L, bars[1].tokens)
        assertEquals(1f, bars[1].fraction)
    }

    @Test
    fun usageTrendDayLabelOnlyShortensIsoDatePrefix() {
        assertEquals("12-28", usageTrendDayLabel("2026-12-28"))
        assertEquals("12-28", usageTrendDayLabel("2026-12-28T06:30:00+08:00"))
        assertEquals("", usageTrendDayLabel("  "))
        assertEquals("not-a-date", usageTrendDayLabel("not-a-date"))
        assertEquals("2026-12", usageTrendDayLabel("2026-12"))
        assertEquals("abcd-ef-gh", usageTrendDayLabel("abcd-ef-gh"))
    }

    @Test
    fun usageTrendRangeLabelShowsFirstAndLastOnly() {
        assertEquals("", usageTrendRangeLabel(emptyList()))
        val one = listOf(UsageTrendBar(day = "2026-12-28", tokens = 10, fraction = 1f))
        assertEquals("12-28", usageTrendRangeLabel(one))
        val many = listOf(
            UsageTrendBar(day = "2026-12-22", tokens = 1, fraction = 0.2f),
            UsageTrendBar(day = "2026-12-25", tokens = 5, fraction = 1f),
            UsageTrendBar(day = "2026-12-28", tokens = 3, fraction = 0.6f),
        )
        assertEquals("12-22 … 12-28", usageTrendRangeLabel(many))
    }

    @Test
    fun usageTrendBarDescriptionCombinesDayAndTokenLabel() {
        assertEquals("12-28 1.2万", usageTrendBarDescription("2026-12-28", 12_345))
        assertEquals("12-28 0", usageTrendBarDescription("2026-12-28", 0))
        assertEquals("bad 500", usageTrendBarDescription("bad", 500))
    }
}
