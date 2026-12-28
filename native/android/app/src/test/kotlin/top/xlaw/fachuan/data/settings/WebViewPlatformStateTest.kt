package top.xlaw.fachuan.data.settings

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** [WebViewPlatformState.clear] 单测（R2-14：换号/登出清 WebView Cookie + WebStorage）。 */
class WebViewPlatformStateTest {
    @Test
    fun clearRemovesCookiesFlushesAndDeletesDomStorageInOrder() {
        val calls = mutableListOf<String>()
        WebViewPlatformState.clear(
            removeCookies = { calls.add("removeCookies") },
            flushCookies = { calls.add("flushCookies") },
            deleteDomStorage = { calls.add("deleteDomStorage") },
        )
        assertEquals(listOf("removeCookies", "flushCookies", "deleteDomStorage"), calls)
    }

    @Test
    fun failureInOneStepDoesNotSkipRemainingSteps() {
        val calls = mutableListOf<String>()
        WebViewPlatformState.clear(
            removeCookies = {
                calls.add("removeCookies")
                error("CookieManager 不可用")
            },
            flushCookies = { calls.add("flushCookies") },
            deleteDomStorage = { calls.add("deleteDomStorage") },
        )
        // 单项失败不影响其余清理步骤（R2-14 纵深：Cookie 失败也要清 DOM Storage）
        assertEquals(listOf("removeCookies", "flushCookies", "deleteDomStorage"), calls)
    }

    @Test
    fun failureInEveryStepIsSwallowed() {
        WebViewPlatformState.clear(
            removeCookies = { error("a") },
            flushCookies = { error("b") },
            deleteDomStorage = { error("c") },
        )
        assertTrue(true)
    }
}
