package top.xlaw.fachuan.data.settings

import android.webkit.CookieManager
import android.webkit.WebStorage

/**
 * WebView 平台状态清理（安全审计 C-01 / R2-14）：登出与换号（accountId 变化）都执行，
 * 清 WebView `CookieManager`（含 flush 落盘）与 DOM Storage（`WebStorage.deleteAllData()`，
 * 含 localStorage/sessionStorage/IndexedDB）。单项失败不影响其余步骤。
 *
 * 参数为可注入 lambda 便于 JVM 单测（Robolectric 的 CookieManager/WebStorage 是空实现，无法观测）。
 */
object WebViewPlatformState {
    fun clear(
        removeCookies: () -> Unit = { CookieManager.getInstance().removeAllCookies(null) },
        flushCookies: () -> Unit = { CookieManager.getInstance().flush() },
        deleteDomStorage: () -> Unit = { WebStorage.getInstance().deleteAllData() },
    ) {
        runCatching(removeCookies)
        runCatching(flushCookies)
        runCatching(deleteDomStorage)
    }
}
