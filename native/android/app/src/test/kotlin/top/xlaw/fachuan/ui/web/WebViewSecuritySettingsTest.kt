package top.xlaw.fachuan.ui.web

import android.app.Application
import android.webkit.CookieManager
import android.webkit.WebSettings
import android.webkit.WebView
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config

/**
 * WebView 安全基线回归（安全审计 C-18 / C-23）：
 * - 主 WebView、popup（`onCreateWindow` 走的 [newSecurePopupWebView]）与重建 WebView 共用
 *   [configureWebSettings]，不依赖系统默认的 allowFileAccess / mixedContent / 第三方 cookie；
 * - `setWebContentsDebuggingEnabled` 只在 Debug 构建**且**显式开启调试开关时才为 true，
 *   Release 构建即使误开开关也必须关闭。
 */
@RunWith(AndroidJUnit4::class)
@Config(sdk = [35], application = Application::class)
class WebViewSecuritySettingsTest {
    private lateinit var app: Application

    @Before
    fun setUp() {
        app = RuntimeEnvironment.getApplication()
    }

    private fun assertSafeBaseline(view: WebView) {
        val settings = view.settings
        assertTrue("javascript 仍应为 true（Web Tab 依赖）", settings.javaScriptEnabled)
        assertTrue("domStorage 仍应为 true", settings.domStorageEnabled)
        assertFalse("allowFileAccess 必须为 false", settings.allowFileAccess)
        assertFalse("allowContentAccess 必须为 false", settings.allowContentAccess)
        assertFalse("allowFileAccessFromFileURLs 必须为 false", settings.allowFileAccessFromFileURLs)
        assertFalse("allowUniversalAccessFromFileURLs 必须为 false", settings.allowUniversalAccessFromFileURLs)
        assertEquals(
            "mixedContentMode 必须是 NEVER_ALLOW",
            WebSettings.MIXED_CONTENT_NEVER_ALLOW,
            settings.mixedContentMode,
        )
        assertTrue("supportMultipleWindows 仍应为 true", settings.supportMultipleWindows())
        assertFalse(
            "javaScriptCanOpenWindowsAutomatically 必须为 false",
            settings.javaScriptCanOpenWindowsAutomatically,
        )
        // Robolectric RoboWebSettings 对 setSafeBrowsingEnabled 是 no-op（get 必返 false），
        // 故 safeBrowsingEnabled 用源码断言，其余设置用实际取值断言。
        assertTrue(
            "configureWebSettings 必须显式 setSafeBrowsingEnabled(true)",
            configureWebSettingsSource().contains("setSafeBrowsingEnabled(true)"),
        )
        assertTrue("mediaPlaybackRequiresUserGesture 必须为 true", settings.mediaPlaybackRequiresUserGesture)
        assertFalse("第三方 cookie 必须为 false", CookieManager.getInstance().acceptThirdPartyCookies(view))
    }

    /** 读取生产源码（gradle 测试工作目录是 app/，相对路径稳定）验证 Robolectric 不保存的设置。 */
    private fun configureWebSettingsSource(): String =
        java.io.File("src/main/kotlin/top/xlaw/fachuan/ui/web/FachuanWebTab.kt").readText()

    @Test
    fun mainWebViewGetsFullSecurityBaseline() {
        val view = WebView(app)
        configureWebSettings(view)
        assertSafeBaseline(view)
    }

    @Test
    fun popupWebViewFromOnCreateWindowGetsSameSecurityBaselineAsMainWebView() {
        // C-18：onCreateWindow 新建 popup 不能依赖系统默认设置（默认 allowFileAccess=true 等）
        val popup = newSecurePopupWebView(app)
        assertSafeBaseline(popup)
    }

    @Test
    fun webContentsDebuggingRequiresDebugBuildAndExplicitOptIn() {
        assertFalse("Release 即使误开开关也必须关闭", shouldEnableWebContentsDebugging(isDebugBuild = false, optedIn = true))
        assertFalse("Release 默认关闭", shouldEnableWebContentsDebugging(isDebugBuild = false, optedIn = false))
        assertFalse("Debug 默认关闭", shouldEnableWebContentsDebugging(isDebugBuild = true, optedIn = false))
        assertTrue("仅 Debug + 显式开启才允许", shouldEnableWebContentsDebugging(isDebugBuild = true, optedIn = true))
    }
}
