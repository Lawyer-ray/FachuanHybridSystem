package top.xlaw.fachuan.debug

import android.app.Application
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import java.io.File

/**
 * [DebugAuthGuard] 与 Android Context 的行为测试（安全审计 C-02）：
 * - `ensureToken` 在应用私有目录生成随机 token 文件并缓存复用；
 * - 外部广播入口的高危指令无 token / 错 token 被拒，带正确 token 通过；
 * - `fachuan-debug://` 深链入口连只读指令也必须携带 token；
 * - 纯只读白名单在广播入口继续免 token。
 */
@RunWith(AndroidJUnit4::class)
@Config(sdk = [35], application = Application::class)
class DebugAuthGuardContextTest {
    private lateinit var context: Application

    @Before
    fun setUp() {
        context = RuntimeEnvironment.getApplication()
        DebugAuthGuard.resetTokenCacheForTest()
        File(context.filesDir, "fachuan_debug_token").delete()
    }

    @Test
    fun ensureTokenCreatesReusableTokenFileInPrivateDir() {
        val first = DebugAuthGuard.ensureToken(context)
        assertEquals(32, first.length)
        assertTrue(first.all { it in '0'..'9' || it in 'a'..'f' })
        val file = File(context.filesDir, "fachuan_debug_token")
        assertTrue(file.isFile)
        assertEquals(first, file.readText().trim())
        assertEquals(first, DebugAuthGuard.ensureToken(context))
        // 冷启后（缓存清空）从磁盘复用同一 token，不会每次重启换新值
        DebugAuthGuard.resetTokenCacheForTest()
        assertEquals(first, DebugAuthGuard.ensureToken(context))
    }

    @Test
    fun broadcastEntryRejectsHighRiskWithoutTokenAndAcceptsWithToken() {
        val token = DebugAuthGuard.ensureToken(context)
        val tapClick = DebugCommand.TapTag("approval.approve", performClick = true)
        assertFalse(DebugAuthGuard.authorizeExternal(context, tapClick, null, DebugAuthGuard.Entry.BROADCAST))
        assertFalse(DebugAuthGuard.authorizeExternal(context, tapClick, "wrong", DebugAuthGuard.Entry.BROADCAST))
        assertTrue(DebugAuthGuard.authorizeExternal(context, tapClick, token, DebugAuthGuard.Entry.BROADCAST))

        listOf(
            DebugCommand.Mock("approval"),
            DebugCommand.Share("draft"),
            DebugCommand.DeepLink("fachuan://case/42"),
            DebugCommand.ExpireToken,
            DebugCommand.Nav("settings"),
        ).forEach { command ->
            assertFalse(
                "广播无 token 应拒绝: $command",
                DebugAuthGuard.authorizeExternal(context, command, null, DebugAuthGuard.Entry.BROADCAST),
            )
            assertTrue(
                "广播带 token 应通过: $command",
                DebugAuthGuard.authorizeExternal(context, command, token, DebugAuthGuard.Entry.BROADCAST),
            )
        }
    }

    @Test
    fun broadcastEntryKeepsReadOnlyCommandsTokenFree() {
        listOf(
            DebugCommand.DumpState,
            DebugCommand.UiTree,
            DebugCommand.WebProbe,
            DebugCommand.TapTag("bot.composer.input", performClick = false),
            DebugCommand.Jank(reset = false),
        ).forEach { command ->
            assertTrue(
                "只读指令在广播入口应免 token: $command",
                DebugAuthGuard.authorizeExternal(context, command, null, DebugAuthGuard.Entry.BROADCAST),
            )
        }
    }

    @Test
    fun webViewRemoteDebuggingDefaultsOffAndTogglesExplicitly() {
        // C-23：Debug 包默认也不开 WebView CDP，只有调试台显式开启才生效
        assertFalse(DebugEnvStore.isWebViewRemoteDebuggingEnabled(context))
        DebugEnvStore.setWebViewRemoteDebuggingEnabled(context, true)
        assertTrue(DebugEnvStore.isWebViewRemoteDebuggingEnabled(context))
        DebugEnvStore.setWebViewRemoteDebuggingEnabled(context, false)
        assertFalse(DebugEnvStore.isWebViewRemoteDebuggingEnabled(context))
    }

    @Test
    fun debugEnvStoreRefusesPersistingProductionOverrideAndIgnoresStaleOne() {
        // C-15：Debug 包不能存下生产域覆写，历史遗留的生产域覆写启动时也回落 BuildConfig 默认
        assertFalse(DebugEnvStore.saveOverride(context, DebugEnvStore.PROD_API, DebugEnvStore.PROD_WEB))
        context.getSharedPreferences("fachuan_debug_prefs", android.content.Context.MODE_PRIVATE).edit()
            .putString("api_base_url", DebugEnvStore.PROD_API)
            .putString("web_base_url", DebugEnvStore.PROD_WEB)
            .commit()
        val resolved = DebugEnvStore.resolveConfig(context)
        assertEquals("http://127.0.0.1:8002/api/v1", resolved.apiBaseUrl)
        assertEquals("http://127.0.0.1:5090", resolved.webBaseUrl)
        // 合法本机覆写仍可保存生效
        assertTrue(DebugEnvStore.saveOverride(context, DebugEnvStore.LOCAL_API + "/", DebugEnvStore.LOCAL_WEB + "/"))
        assertEquals("http://127.0.0.1:8002/api/v1", DebugEnvStore.resolveConfig(context).apiBaseUrl)
    }

    @Test
    fun deepLinkEntryRequiresTokenForEveryCommand() {
        val token = DebugAuthGuard.ensureToken(context)
        listOf(
            DebugCommand.Nav("scope"),
            DebugCommand.Mock("approval"),
            DebugCommand.DumpState,
            DebugCommand.TapTag("bot.composer.input", performClick = false),
        ).forEach { command ->
            assertFalse(
                "深链无 token 应拒绝: $command",
                DebugAuthGuard.authorizeExternal(context, command, null, DebugAuthGuard.Entry.DEEP_LINK),
            )
            assertTrue(
                "深链带 token 应通过: $command",
                DebugAuthGuard.authorizeExternal(context, command, token, DebugAuthGuard.Entry.DEEP_LINK),
            )
        }
    }
}
