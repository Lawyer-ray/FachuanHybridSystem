package top.xlaw.fachuan.ui.tasks

import org.junit.Assert.assertEquals
import org.junit.Test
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
}
