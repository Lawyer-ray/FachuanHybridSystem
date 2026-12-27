package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Test

/** `ui_action` 反馈条文案（对齐 Apple `BotChatView+Banners.swift` 的 `uiActionBannerText`）。 */
class UiActionBannerTextTest {
    @Test
    fun labelMapsKnownActionsAndFallsBackToRawName() {
        assertEquals("跳转页面", UiActionPolicy.uiActionLabel("ui_navigate"))
        assertEquals("打开助手", UiActionPolicy.uiActionLabel("ui_copilot_open"))
        assertEquals("ui_unknown_action", UiActionPolicy.uiActionLabel("ui_unknown_action"))
    }

    @Test
    fun bannerTextMatchesAppleWordingForEveryState() {
        assertEquals("AI 已完成", UiActionPolicy.uiActionBannerText("ui_copilot_open", "ok"))
        assertEquals("AI 操作失败：打开助手", UiActionPolicy.uiActionBannerText("ui_copilot_open", "error"))
        assertEquals("AI 操作已取消：跳转页面", UiActionPolicy.uiActionBannerText("ui_navigate", "aborted"))
        assertEquals("AI 正在操作：打开助手", UiActionPolicy.uiActionBannerText("ui_copilot_open", "running"))
        assertEquals("AI 正在操作：ui_custom", UiActionPolicy.uiActionBannerText("ui_custom", "unknown"))
    }

    @Test
    fun bannerDurationOkShortErrorLong() {
        assertEquals(1_200L, UiActionPolicy.bannerDurationMs("ok"))
        assertEquals(8_000L, UiActionPolicy.bannerDurationMs("error"))
        assertEquals(8_000L, UiActionPolicy.bannerDurationMs("aborted"))
        assertEquals(8_000L, UiActionPolicy.bannerDurationMs("running"))
    }
}
