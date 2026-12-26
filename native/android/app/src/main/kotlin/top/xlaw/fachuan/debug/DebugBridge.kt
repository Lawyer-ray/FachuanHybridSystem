package top.xlaw.fachuan.debug

import android.app.Application
import android.content.Context
import android.content.Intent
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import okhttp3.Interceptor
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.store.AppSessionStore

/**
 * 壳层向 Debug 工具暴露的只读快照与导航回调。
 * Release 变体绑定空实现，不会产生任何后台任务或界面开销。
 */
data class DebugShellSnapshot(
    val selectedTab: String,
    val twoPane: Boolean,
    val drawerOpen: Boolean,
    val widthDp: Int,
    val heightDp: Int,
    val isLandscape: Boolean,
    val webViewVersion: String,
)

data class DebugShellHooks(
    val snapshot: () -> DebugShellSnapshot,
    val selectTab: (String) -> Unit,
    val setDrawerOpen: (Boolean) -> Unit,
    val openSettings: () -> Unit,
    val openScopePicker: () -> Unit,
    val injectIncomingIntent: (Intent) -> Unit,
)

/**
 * Debug / Release 物理隔离 SPI：
 * - `src/debug/kotlin/.../DebugBridgeImpl.kt` 提供完整真机调试工具链；
 * - `src/release/kotlin/.../DebugBridgeImpl.kt` 提供全空 No-Op 实现，确保 Release 零残留。
 */
interface DebugBridge {
    fun onApplicationCreate(app: Application) = Unit

    fun resolveConfig(context: Context): AppConfig = AppConfig.fromBuildConfig()

    fun networkInterceptors(): List<Interceptor> = emptyList()

    /** 处理 `fachuan-debug://` 调试深链；返回 true 表示已消费，主流程不再继续路由。 */
    fun handleDebugIntent(intent: Intent?): Boolean = false

    fun registerShellHooks(hooks: DebugShellHooks) = Unit

    fun unregisterShellHooks(hooks: DebugShellHooks) = Unit

    fun updateLiveSnapshot(snapshot: DebugShellSnapshot) = Unit

    @Composable
    fun RootHudOverlay(modifier: Modifier) = Unit

    @Composable
    fun SettingsDebugSection(onCloseSettings: () -> Unit) = Unit

    @Composable
    fun DebugHost(
        store: AppSessionStore,
        onLoggedIn: () -> Unit,
        onLoggedOut: () -> Unit,
        onInjectIncoming: (Intent) -> Unit,
    ) = Unit
}

/** 进程内唯一 DebugBridge 实例（由对应 buildType sourceSet 下的 [createDebugBridge] 构造）。 */
val appDebugBridge: DebugBridge by lazy { createDebugBridge() }
