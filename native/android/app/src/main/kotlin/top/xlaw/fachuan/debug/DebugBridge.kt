package top.xlaw.fachuan.debug

import android.app.Application
import android.content.Context
import android.content.Intent
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import okhttp3.EventListener
import okhttp3.Interceptor
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.store.BotUiState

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
    val reloadWeb: () -> Unit = {},
    val evalWeb: (String, (String?) -> Unit) -> Unit = { _, cb -> cb(null) },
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

    fun eventListenerFactory(): EventListener.Factory? = null

    /** 处理 `fachuan-debug://` 调试深链；返回 true 表示已消费，主流程不再继续路由。 */
    fun handleDebugIntent(context: Context, intent: Intent?): Boolean = false

    /**
     * 是否允许 WebView 远程调试（CDP，安全审计 C-23）：仅 Debug 变体且用户在调试台显式开启时为 true；
     * Release 恒 false（即使误写开关也不能打开）。
     */
    fun isWebViewRemoteDebuggingEnabled(context: Context): Boolean = false

    /** 仅 Debug 变体拦截模拟审批卡片决策，避免向真实后端发 404 请求；Release 恒返回 false。 */
    fun interceptMockApproval(store: AppSessionStore, approvalId: String, approved: Boolean): Boolean = false

    /** 仅 Debug 变体拦截模拟提问卡片提交/跳过，避免向真实后端发 404 请求；Release 恒返回 false。 */
    fun interceptMockQuestion(store: AppSessionStore, questionId: String, skipped: Boolean): Boolean = false

    /**
     * 仅 Debug 变体在冷启切会话或拉取历史覆盖列表时保留已注入的 `debug-mock-*` 条目，
     * 避免冷启动竞态冲掉模拟审批卡、提问卡与错误气泡；Release 直接返回 [next]。
     */
    fun preserveDebugMocks(previous: BotUiState, next: BotUiState): BotUiState = next

    /** 仅 Debug 变体记录 SSE 流式元数据（事件类型计数、总耗时与收尾状态，绝不采正文）。 */
    fun onSseStart(runId: String, sessionId: String) = Unit

    fun onSseEvent(runId: String, eventType: String) = Unit

    fun onSseEnd(runId: String, status: String) = Unit

    /** 仅 Debug 变体记录 WebView 双桥动作与错误元数据（绝不记录 token / cookie / 控制台正文）。 */
    fun recordWebEvent(kind: String, detail: String, durationMs: Long? = null, isError: Boolean = false) = Unit

    fun registerShellHooks(hooks: DebugShellHooks) = Unit

    fun unregisterShellHooks(hooks: DebugShellHooks) = Unit

    fun updateLiveSnapshot(snapshot: DebugShellSnapshot) = Unit

    @Composable
    fun RootHudOverlay(modifier: Modifier) = Unit

    @Composable
    fun LoginDebugEntry(modifier: Modifier) = Unit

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
