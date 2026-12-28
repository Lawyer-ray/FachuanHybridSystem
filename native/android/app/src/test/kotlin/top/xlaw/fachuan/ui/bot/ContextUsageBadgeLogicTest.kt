package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.ContextUsage

/**
 * [ContextUsageBadge] 纯逻辑单测（真机深测 F-06「冷启深链显示上下文 null%」）：
 * `percent==null`（total 缺失/<=0）显示「—」；圆环进度按小数百分比且 ≥4% 最小可见弧；等级色阈值。
 */
class ContextUsageBadgeLogicTest {
    @Test
    fun missingTotalShowsDashInsteadOfNullPercent() {
        val usage = ContextUsage(used = 5, total = null)
        assertEquals("—", contextPercentText(usage))
        assertEquals(0f, contextProgress(usage), 0.0001f)
        assertEquals(ContextUsageLevel.Normal, contextUsageLevel(usage.percent))
    }

    @Test
    fun zeroOrNegativeTotalShowsDash() {
        assertEquals("—", contextPercentText(ContextUsage(used = 5, total = 0)))
        assertEquals("—", contextPercentText(ContextUsage(used = 5, total = -1)))
        assertEquals("—", contextPercentText(ContextUsage(used = null, total = 100)))
    }

    @Test
    fun percentLabelTakesPriorityAndSubOnePercentStaysReadable() {
        val tiny = ContextUsage(used = 2391, total = 1_000_000)
        assertEquals("<1%", contextPercentText(tiny))
        // 0.2% 的进度至少给 4% 可见弧
        assertEquals(0.04f, contextProgress(tiny), 0.0001f)
    }

    @Test
    fun progressIsFractionalAndClampedToOne() {
        assertEquals(0.88f, contextProgress(ContextUsage(used = 88, total = 100)), 0.0001f)
        assertEquals(1f, contextProgress(ContextUsage(used = 150, total = 100)), 0.0001f)
        assertEquals(0f, contextProgress(ContextUsage(used = 0, total = 100)), 0.0001f)
    }

    @Test
    fun levelThresholdsMatchRingColors() {
        assertEquals(ContextUsageLevel.Critical, contextUsageLevel(90))
        assertEquals(ContextUsageLevel.Critical, contextUsageLevel(96))
        assertEquals(ContextUsageLevel.Warning, contextUsageLevel(70))
        assertEquals(ContextUsageLevel.Warning, contextUsageLevel(89))
        assertEquals(ContextUsageLevel.Normal, contextUsageLevel(69))
        assertEquals(ContextUsageLevel.Normal, contextUsageLevel(null))
    }

    // ── 弹窗用量明细（X5 小步）────────────────────────────────────────────

    @Test
    fun tokenCountIsGroupedByThousands() {
        assertEquals("0", formatTokenCount(0))
        assertEquals("999", formatTokenCount(999))
        assertEquals("1,000", formatTokenCount(1_000))
        assertEquals("176,000", formatTokenCount(176_000))
        assertEquals("1,000,000", formatTokenCount(1_000_000))
        assertEquals("-1,234", formatTokenCount(-1_234))
    }

    @Test
    fun detailLinesShowUsedTotalRemainingAndPercent() {
        val lines = contextDetailLines(ContextUsage(used = 176_000, total = 200_000))
        assertEquals(
            listOf(
                "已用：176,000 tokens",
                "总窗口：200,000 tokens",
                "剩余：24,000 tokens",
                "占用：88%",
            ),
            lines,
        )
    }

    @Test
    fun detailLinesUseDashWhenStatsMissingAndClampNegativeRemaining() {
        val missing = contextDetailLines(ContextUsage(used = null, total = null))
        assertEquals(listOf("已用：— tokens", "总窗口：— tokens", "占用：—"), missing)
        // used > total 时剩余不得为负
        val over = contextDetailLines(ContextUsage(used = 150, total = 100))
        assertTrue(over.contains("剩余：0 tokens"))
        assertTrue(over.contains("占用：150%"))
    }

    // ── 批12：上下文弹窗四类 token 明细 + 缓存命中率 ─────────────────────

    @Test
    fun detailLinesAppendFourTokenBucketsAndCacheHitRateWhenStatsPresent() {
        val usage =
            ContextUsage(
                used = 176_000,
                total = 200_000,
                inputTokens = 5_000,
                outputTokens = 2_340,
                cacheReadTokens = 18_000,
                cacheWriteTokens = 1_000,
            )
        val lines = contextDetailLines(usage)
        assertEquals(
            listOf(
                "已用：176,000 tokens",
                "总窗口：200,000 tokens",
                "剩余：24,000 tokens",
                "占用：88%",
                "输入：5,000",
                "输出：2,340",
                "缓存读：18,000",
                "缓存写：1,000",
                "缓存命中率：75%",
            ),
            lines,
        )
        // 命中率 = 18000 / (5000 + 18000 + 1000) = 75%
        assertEquals(75, contextCacheHitPercent(usage))
    }

    @Test
    fun cacheHitRateIsDashWhenDenominatorZeroAndNullStatsKeepOriginalLines() {
        val zero = ContextUsage(inputTokens = 0, cacheReadTokens = 0, cacheWriteTokens = 0)
        assertEquals(null, contextCacheHitPercent(zero))
        assertTrue(contextDetailLines(zero).contains("缓存命中率：—"))
        // 4 类全 null → 保持原 4 行不变（既有契约）
        val plain = ContextUsage(used = 176_000, total = 200_000)
        assertEquals(
            listOf(
                "已用：176,000 tokens",
                "总窗口：200,000 tokens",
                "剩余：24,000 tokens",
                "占用：88%",
            ),
            contextDetailLines(plain),
        )
        assertTrue(!contextDetailLines(plain).any { it.startsWith("输入：") || it.startsWith("缓存命中率") })
    }
}
