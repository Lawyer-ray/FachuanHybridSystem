package top.xlaw.fachuan.ui.bot

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import top.xlaw.fachuan.core.model.ChatRole
import top.xlaw.fachuan.core.model.CopilotMessage
import top.xlaw.fachuan.core.model.StreamUsage
import top.xlaw.fachuan.core.model.UiActionRecord

/**
 * 批11「上下文/用量细节收尾」：[usageDetailLine] / [usageCacheHitPercent] / [messageProcessLine]
 * 把 `usage` 四桶与缓存命中率、`done` 落回消息的上下文水位、`ui_action` 记录拼进过程小字；
 * 缺失/为 0 的桶与非零数据一律省略（不写 0、不编数），对齐 Web `domain/usage.ts` 口径。
 */
class MessageProcessLineTest {
    private fun assistant(
        usage: StreamUsage? = null,
        contextUsed: Int? = null,
        contextTotal: Int? = null,
        actions: List<UiActionRecord> = emptyList(),
    ): CopilotMessage = CopilotMessage(
        id = "m1",
        role = ChatRole.Assistant,
        usage = usage,
        contextUsedTokens = contextUsed,
        contextTotalTokens = contextTotal,
        uiActionLog = actions,
    )

    @Test
    fun cacheHitRateUsesCacheReadOverInputPlusCacheReadAndWrite() {
        val usage = StreamUsage(inputTokens = 800, outputTokens = 400, cacheReadTokens = 900, cacheWriteTokens = 100)
        // 900 / (800 + 900 + 100) = 50%
        assertEquals(50, usageCacheHitPercent(usage))
    }

    @Test
    fun cacheHitRateIsNullWithoutCacheReadOrDenominator() {
        assertNull(usageCacheHitPercent(StreamUsage(inputTokens = 800, outputTokens = 400)))
        assertNull(usageCacheHitPercent(StreamUsage(outputTokens = 400)))
        assertNull(usageCacheHitPercent(StreamUsage()))
    }

    @Test
    fun usageDetailShowsNonZeroBucketsAndCacheHit() {
        val usage = StreamUsage(inputTokens = 800, outputTokens = 400, cacheReadTokens = 900, cacheWriteTokens = 0)
        assertEquals(
            "输入 800 / 输出 400 / 缓存读 900 · 缓存命中 53%",
            usageDetailLine(assistant(usage = usage)),
        )
    }

    @Test
    fun usageDetailOmitsZeroCacheWriteBucket() {
        val line = usageDetailLine(
            assistant(usage = StreamUsage(inputTokens = 1_200, outputTokens = 300, cacheReadTokens = 1_000)),
        )
        assertEquals("输入 1,200 / 输出 300 / 缓存读 1,000 · 缓存命中 45%", line)
    }

    @Test
    fun usageDetailSkipsBucketBreakdownWhenOnlyTotalAvailable() {
        assertNull(usageDetailLine(assistant(usage = StreamUsage(outputTokens = 400))))
        assertNull(usageDetailLine(assistant()))
    }

    @Test
    fun usageDetailShowsCacheHitWithoutBucketBreakdownWhenInputZeroButCacheReadPresent() {
        // 仅缓存读（无输入/输出/写入）：不展开桶行，但命中率 100% 仍有信息量
        val line = usageDetailLine(assistant(usage = StreamUsage(cacheReadTokens = 500)))
        assertEquals("缓存命中 100%", line)
    }

    @Test
    fun usageDetailShowsContextUsageWithAndWithoutTotal() {
        assertEquals(
            "上下文 34,114 / 1,000,000",
            usageDetailLine(assistant(contextUsed = 34_114, contextTotal = 1_000_000)),
        )
        assertEquals("上下文 2,391", usageDetailLine(assistant(contextUsed = 2_391)))
        assertNull(usageDetailLine(assistant(contextUsed = 0, contextTotal = 1_000_000)))
        assertNull(usageDetailLine(assistant(contextUsed = null, contextTotal = 1_000_000)))
    }

    @Test
    fun messageProcessLineCombinesBaseUsageContextAndUiActions() {
        val msg = assistant(
            usage = StreamUsage(inputTokens = 800, outputTokens = 400, cacheReadTokens = 900),
            contextUsed = 34_114,
            contextTotal = 1_000_000,
            actions = listOf(
                UiActionRecord(type = "ui_action", id = "a1", action = "ui_copilot_open"),
                UiActionRecord(type = "ui_snapshot_request", id = "s1", page = "case"),
            ),
        )
        assertEquals(
            "本轮 2100 tokens · 输入 800 / 输出 400 / 缓存读 900 · 缓存命中 53% · " +
                "上下文 34,114 / 1,000,000 · 已执行页面动作：ui_copilot_open",
            messageProcessLine(msg),
        )
    }

    @Test
    fun messageProcessLineWithoutUsageOrActionsStaysNull() {
        assertNull(messageProcessLine(assistant()))
    }
}
