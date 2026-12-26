package top.xlaw.fachuan.debug

import android.app.Application
import android.content.Context
import android.content.Intent
import android.os.Build
import android.util.Log
import android.webkit.CookieManager
import android.webkit.WebStorage
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.Interceptor
import org.koin.compose.koinInject
import top.xlaw.fachuan.BuildConfig
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.store.BotUiState
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors

/** 进程内调试指令总线（Receiver / DeepLink / DebugSheet 均通过此总线投递指令）。 */
object DebugCommandBus {
    private val _commands = MutableSharedFlow<DebugCommand>(
        replay = 0,
        extraBufferCapacity = 16,
        onBufferOverflow = BufferOverflow.DROP_OLDEST,
    )
    val commands = _commands.asSharedFlow()

    fun emit(command: DebugCommand) {
        _commands.tryEmit(command)
    }
}

/** 构造脱敏诊断 JSON（严格不包含 token、密码、姓名、会话正文与业务标题）。 */
object DebugDiagnosticFormatter {
    fun format(config: AppConfig, state: BotUiState, shell: DebugShellSnapshot?): String = buildJsonObject {
        put("versionName", BuildConfig.VERSION_NAME)
        put("versionCode", BuildConfig.VERSION_CODE)
        put("manufacturer", Build.MANUFACTURER)
        put("model", Build.MODEL)
        put("sdkInt", Build.VERSION.SDK_INT)
        put("apiBaseUrl", config.apiBaseUrl)
        put("webBaseUrl", config.webBaseUrl)
        put("loggedIn", state.user != null)
        put("sessionsLoaded", state.sessionsLoaded)
        put("sessionCount", state.sessions.size)
        put("hasCurrentSession", state.currentSessionId != null)
        put("messageCount", state.messages.size)
        put("approvalCount", state.approvals.size)
        put("questionCount", state.questions.size)
        put("streaming", state.streaming)
        put("offline", state.offline)
        put("hasError", !state.errorMessage.isNullOrBlank())
        put("contextPercent", state.contextUsage?.percent ?: -1)
        put("selectedBackend", state.selectedBackend.orEmpty())
        put("selectedTab", shell?.selectedTab ?: "login")
        put("twoPane", shell?.twoPane ?: false)
        put("drawerOpen", shell?.drawerOpen ?: false)
        put("widthDp", shell?.widthDp ?: 0)
        put("heightDp", shell?.heightDp ?: 0)
        put("isLandscape", shell?.isLandscape ?: false)
        put("webViewVersion", shell?.webViewVersion.orEmpty())
        put("recentHttpCount", DebugNetInspector.records.value.size)
    }.toString()
}

private class DebugBridgeImpl : DebugBridge {
    private val liveSnapshotFlow = MutableStateFlow<DebugShellSnapshot?>(null)
    private val liveSnapshot = liveSnapshotFlow.asStateFlow()
    private var hudVisible by mutableStateOf(false)
    private var sheetVisible by mutableStateOf(false)

    @Volatile
    private var shellHooks: DebugShellHooks? = null

    override fun onApplicationCreate(app: Application) {
        hudVisible = DebugEnvStore.isHudVisible(app)
        Log.i(TAG, "Debug 工具链已初始化（HUD=$hudVisible）")
    }

    override fun resolveConfig(context: Context): AppConfig = DebugEnvStore.resolveConfig(context)

    override fun networkInterceptors(): List<Interceptor> = listOf(DebugNetInspector.interceptor)

    override fun handleDebugIntent(intent: Intent?): Boolean {
        val data = intent?.data ?: return false
        if (data.scheme != DebugCommandParser.SCHEME_DEBUG) return false
        val command = DebugCommandParser.parseFromUri(data) ?: return true
        DebugCommandBus.emit(command)
        return true
    }

    override fun registerShellHooks(hooks: DebugShellHooks) {
        shellHooks = hooks
    }

    override fun unregisterShellHooks(hooks: DebugShellHooks) {
        if (shellHooks === hooks) shellHooks = null
    }

    override fun updateLiveSnapshot(snapshot: DebugShellSnapshot) {
        liveSnapshotFlow.value = snapshot
    }

    @Composable
    override fun RootHudOverlay(modifier: Modifier) {
        if (!hudVisible) return
        val snapshot by liveSnapshot.collectAsState()
        DebugOverlayHud(
            snapshot = snapshot,
            onOpenDebugSheet = { sheetVisible = true },
            modifier = modifier,
        )
    }

    @Composable
    override fun SettingsDebugSection(onCloseSettings: () -> Unit) {
        val semantic = LocalFachuanColors.current
        HorizontalDivider(color = semantic.border, thickness = 0.75.dp)
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = "开发者调试（仅 Debug）",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.primary,
            )
            OutlinedButton(
                onClick = {
                    onCloseSettings()
                    sheetVisible = true
                },
                modifier = Modifier.testTag(UiTestTags.SETTINGS_DEBUG_OPEN),
            ) {
                Text("打开调试台")
            }
        }
    }

    @Composable
    override fun DebugHost(
        store: AppSessionStore,
        onLoggedIn: () -> Unit,
        onLoggedOut: () -> Unit,
        onInjectIncoming: (Intent) -> Unit,
    ) {
        val context = LocalContext.current
        val config: AppConfig = koinInject()
        val settingsStore: SettingsStore = koinInject()
        val uiState by store.state.collectAsState()
        val snapshot by liveSnapshot.collectAsState()

        LaunchedEffect(store, settingsStore, config) {
            DebugCommandBus.commands.collect { command ->
                executeCommand(
                    command = command,
                    context = context,
                    config = config,
                    store = store,
                    settingsStore = settingsStore,
                    onLoggedIn = onLoggedIn,
                    onLoggedOut = onLoggedOut,
                    onInjectIncoming = onInjectIncoming,
                )
            }
        }

        if (sheetVisible) {
            DebugSheet(
                config = config,
                uiState = uiState,
                shellSnapshot = snapshot,
                hudVisible = hudVisible,
                onToggleHud = { visible ->
                    hudVisible = visible
                    DebugEnvStore.setHudVisible(context, visible)
                },
                onDispatch = { cmd -> DebugCommandBus.emit(cmd) },
                onBuildDiagnosticJson = {
                    DebugDiagnosticFormatter.format(
                        config,
                        store.state.value,
                        shellHooks?.snapshot() ?: liveSnapshotFlow.value,
                    )
                },
                onDismiss = { sheetVisible = false },
            )
        }
    }

    @Suppress("LongParameterList", "CyclomaticComplexMethod")
    private suspend fun executeCommand(
        command: DebugCommand,
        context: Context,
        config: AppConfig,
        store: AppSessionStore,
        settingsStore: SettingsStore,
        onLoggedIn: () -> Unit,
        onLoggedOut: () -> Unit,
        onInjectIncoming: (Intent) -> Unit,
    ) {
        when (command) {
            is DebugCommand.Login -> {
                val err = store.login(command.username, command.password)
                if (err == null) {
                    onLoggedIn()
                    Log.i(TAG, "Debug 自动登录成功")
                } else {
                    store.showNotice("调试登录失败: $err")
                    Log.w(TAG, "Debug 自动登录失败")
                }
            }

            DebugCommand.Logout -> {
                store.logout()
                onLoggedOut()
            }

            is DebugCommand.SetEnv -> {
                val resolved = DebugEnvStore.resolvePreset(command.preset, command.lanHost)
                    ?: if (!command.apiBaseUrl.isNullOrBlank() && !command.webBaseUrl.isNullOrBlank()) {
                        command.apiBaseUrl to command.webBaseUrl
                    } else {
                        null
                    }
                if (resolved != null) {
                    DebugEnvStore.saveOverride(context, resolved.first, resolved.second)
                    Log.i(TAG, "已切换调试环境: api=${resolved.first}, web=${resolved.second}")
                    if (command.restart) DebugEnvStore.restartApp(context)
                } else {
                    store.showNotice("无效环境参数")
                }
            }

            is DebugCommand.Nav -> when (command.target) {
                "bot" -> shellHooks?.selectTab?.invoke("bot")
                "web" -> shellHooks?.selectTab?.invoke("web")
                "drawer_open" -> shellHooks?.setDrawerOpen?.invoke(true)
                "drawer_close" -> shellHooks?.setDrawerOpen?.invoke(false)
                "settings" -> shellHooks?.openSettings?.invoke()
                "scope" -> shellHooks?.openScopePicker?.invoke()
                "debug" -> sheetVisible = true
                else -> store.showNotice("未知导航目标: ${command.target}")
            }

            is DebugCommand.DeepLink -> {
                val intent = Intent(Intent.ACTION_VIEW, command.uri.toUri())
                (shellHooks?.injectIncomingIntent ?: onInjectIncoming).invoke(intent)
            }

            is DebugCommand.Share -> {
                val intent = Intent(Intent.ACTION_SEND).apply {
                    type = "text/plain"
                    putExtra(Intent.EXTRA_TEXT, command.text)
                    command.subject?.let { putExtra(Intent.EXTRA_SUBJECT, it) }
                }
                (shellHooks?.injectIncomingIntent ?: onInjectIncoming).invoke(intent)
            }

            is DebugCommand.Theme -> {
                settingsStore.update { it.copy(appearance = command.mode) }
                store.showNotice("已切换外观: ${command.mode}")
            }

            is DebugCommand.Mock -> {
                store.debugUpdateState { state -> DebugMockInjector.apply(state, command.kind) }
            }

            DebugCommand.ExpireToken -> {
                val ok = store.debugExpireAccessToken()
                store.showNotice(if (ok) "已置过期 access token，下次请求触发单飞刷新" else "当前未登录，无法置过期")
            }

            is DebugCommand.ClearCache -> {
                val clearRoom = command.target == "room" || command.target == "all"
                val clearDrafts = command.target == "draft" || command.target == "all"
                val clearWeb = command.target == "web" || command.target == "all"
                store.debugClearCaches(clearRoom = clearRoom, clearDrafts = clearDrafts)
                if (clearWeb) {
                    runCatching {
                        CookieManager.getInstance().removeAllCookies(null)
                        CookieManager.getInstance().flush()
                        WebStorage.getInstance().deleteAllData()
                    }
                }
                store.showNotice("已清理调试缓存: ${command.target}")
            }

            is DebugCommand.Hud -> {
                hudVisible = command.visible
                DebugEnvStore.setHudVisible(context, command.visible)
            }

            DebugCommand.DumpState -> {
                val json = DebugDiagnosticFormatter.format(
                    config = config,
                    state = store.state.value,
                    shell = shellHooks?.snapshot() ?: liveSnapshotFlow.value,
                )
                Log.i(TAG, "STATE_DUMP $json")
            }
        }
    }

    companion object {
        private const val TAG = "FachuanDebug"
    }
}

internal fun createDebugBridge(): DebugBridge = DebugBridgeImpl()
