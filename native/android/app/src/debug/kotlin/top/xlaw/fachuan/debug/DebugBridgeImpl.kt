package top.xlaw.fachuan.debug

import android.app.Activity
import android.app.Application
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.StrictMode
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
import androidx.compose.material3.TextButton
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
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.BufferOverflow
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.EventListener
import okhttp3.Interceptor
import org.koin.compose.koinInject
import top.xlaw.fachuan.BuildConfig
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.store.BotUiState
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import kotlin.coroutines.resume

/** `set_env` 默认重启的延迟窗口（ms）：留足时间让 Ordered Broadcast 的同步回执先送达调用方（N-R9-01）。 */
internal const val SET_ENV_RESTART_DELAY_MS = 350L

/** 进程内调试派发信封：带可选同步回执 [reply]，供 Ordered Broadcast 直接回传 JSON。 */
data class DebugDispatch(val command: DebugCommand, val reply: CompletableDeferred<String>? = null)

/** 进程内调试指令总线（Receiver / DeepLink / DebugSheet 均通过此总线投递指令）。 */
object DebugCommandBus {
    private val _commands = MutableSharedFlow<DebugDispatch>(
        replay = 0,
        extraBufferCapacity = 16,
        onBufferOverflow = BufferOverflow.DROP_OLDEST,
    )
    val commands = _commands.asSharedFlow()

    fun emit(command: DebugCommand) {
        _commands.tryEmit(DebugDispatch(command))
    }

    suspend fun emitAndAwait(command: DebugCommand): String {
        val deferred = CompletableDeferred<String>()
        val emitted = _commands.tryEmit(DebugDispatch(command, deferred))
        if (!emitted) return """{"ok":false,"error":"bus_full"}"""
        return deferred.await()
    }
}

/** 构造脱敏诊断 JSON（严格不包含 token、密码、姓名、会话正文与业务标题）。 */
object DebugDiagnosticFormatter {
    fun format(config: AppConfig, state: BotUiState, shell: DebugShellSnapshot?): String {
        val jank = DebugJankTracker.summary.value
        return buildJsonObject {
            put("ok", true)
            put("applicationId", BuildConfig.APPLICATION_ID)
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
            put("recentSseCount", DebugNetInspector.sseRecords.value.size)
            put("recentWebEventCount", DebugWebInspector.records.value.size)
            put("adbReverseSuspected", DebugNetInspector.adbReverseSuspected.value)
            put("jankTotalFrames", jank.totalFrames)
            put("jankFrames", jank.jankyFrames)
            put("jankWorstMs", jank.worstFrameMs)
        }.toString()
    }
}

private class DebugBridgeImpl : DebugBridge {
    private val liveSnapshotFlow = MutableStateFlow<DebugShellSnapshot?>(null)
    private val liveSnapshot = liveSnapshotFlow.asStateFlow()
    private var hudVisible by mutableStateOf(false)
    private var sheetVisible by mutableStateOf(false)
    private var shakeEnabled by mutableStateOf(true)
    private var strictDiskEnabled by mutableStateOf(false)
    private var webViewRemoteDebugEnabled by mutableStateOf(false)
    private var lastStreaming = false

    @Volatile
    private var shellHooks: DebugShellHooks? = null

    @Volatile
    private var resumedActivity: Activity? = null

    private val shakeDetector = DebugShakeDetector {
        sheetVisible = true
    }

    override fun onApplicationCreate(app: Application) {
        DebugAuthGuard.ensureToken(app)
        hudVisible = DebugEnvStore.isHudVisible(app)
        shakeEnabled = DebugEnvStore.isShakeEnabled(app)
        strictDiskEnabled = DebugEnvStore.isStrictDiskEnabled(app)
        webViewRemoteDebugEnabled = DebugEnvStore.isWebViewRemoteDebuggingEnabled(app)
        applyStrictMode(strictDiskEnabled)

        app.registerActivityLifecycleCallbacks(
            object : Application.ActivityLifecycleCallbacks {
                override fun onActivityCreated(activity: Activity, savedInstanceState: Bundle?) {
                    DebugUiTreeInspector.attachActivity(activity)
                    DebugJankTracker.attach(activity)
                }

                override fun onActivityStarted(activity: Activity) = Unit

                override fun onActivityResumed(activity: Activity) {
                    resumedActivity = activity
                    DebugUiTreeInspector.attachActivity(activity)
                    if (shakeEnabled) shakeDetector.start(activity)
                }

                override fun onActivityPaused(activity: Activity) {
                    if (resumedActivity === activity) resumedActivity = null
                    shakeDetector.stop()
                }

                override fun onActivityStopped(activity: Activity) = Unit

                override fun onActivitySaveInstanceState(activity: Activity, outState: Bundle) = Unit

                override fun onActivityDestroyed(activity: Activity) {
                    DebugUiTreeInspector.detachActivity(activity)
                    DebugJankTracker.detach(activity)
                }
            },
        )
        Log.i(TAG, "Debug 工具链已初始化（appId=${BuildConfig.APPLICATION_ID}, HUD=$hudVisible, shake=$shakeEnabled）")
    }

    override fun resolveConfig(context: Context): AppConfig = DebugEnvStore.resolveConfig(context)

    override fun isWebViewRemoteDebuggingEnabled(context: Context): Boolean =
        BuildConfig.DEBUG && DebugEnvStore.isWebViewRemoteDebuggingEnabled(context)

    override fun networkInterceptors(): List<Interceptor> = listOf(DebugNetInspector.interceptor)

    override fun eventListenerFactory(): EventListener.Factory = DebugNetInspector.eventListenerFactory

    override fun handleDebugIntent(context: Context, intent: Intent?): Boolean {
        val data = intent?.data ?: return false
        if (data.scheme != DebugCommandParser.SCHEME_DEBUG) return false
        // 安全审计 C-02：只有独立 DebugDeepLinkActivity 承接 fachuan-debug://；
        // MainActivity 是 LAUNCHER（exported=true），第三方 App 显式拉起主入口投递调试深链一律忽略。
        if (context !is DebugDeepLinkActivity) return false
        val command = DebugCommandParser.parseFromUri(data) ?: return true
        val token = DebugCommandParser.extractToken(data)
        if (!DebugAuthGuard.authorizeExternal(context, command, token, DebugAuthGuard.Entry.DEEP_LINK)) {
            Log.w(TAG, "拒绝未授权的高危 Debug 深链: ${command::class.simpleName}")
            return true
        }
        DebugCommandBus.emit(command)
        return true
    }

    override fun interceptMockApproval(store: AppSessionStore, approvalId: String, approved: Boolean): Boolean {
        if (!approvalId.startsWith(DebugMockInjector.MOCK_PREFIX)) return false
        store.debugUpdateState { state ->
            state.copy(
                approvals = state.approvals.filterNot { it.approvalId == approvalId },
                statusNotice = "【调试模拟】审批已本地${if (approved) "同意" else "拒绝"}（未请求后端）",
            )
        }
        Log.i(TAG, "已本地闭环模拟审批: approved=$approved")
        return true
    }

    override fun interceptMockQuestion(store: AppSessionStore, questionId: String, skipped: Boolean): Boolean {
        if (!questionId.startsWith(DebugMockInjector.MOCK_PREFIX)) return false
        store.debugUpdateState { state ->
            state.copy(
                questions = state.questions.filterNot { it.questionId == questionId },
                statusNotice = "【调试模拟】提问已本地${if (skipped) "跳过" else "提交"}（未请求后端）",
            )
        }
        Log.i(TAG, "已本地闭环模拟提问: skipped=$skipped")
        return true
    }

    override fun preserveDebugMocks(previous: BotUiState, next: BotUiState): BotUiState =
        preserveDebugMocksInternal(previous, next)

    override fun onSseStart(runId: String, sessionId: String) {
        DebugNetInspector.onSseStart(runId)
    }

    override fun onSseEvent(runId: String, eventType: String) {
        DebugNetInspector.onSseEvent(runId, eventType)
    }

    override fun onSseEnd(runId: String, status: String) {
        DebugNetInspector.onSseEnd(runId, status)
    }

    override fun recordWebEvent(kind: String, detail: String, durationMs: Long?, isError: Boolean) {
        DebugWebInspector.record(kind = kind, detail = detail, durationMs = durationMs, isError = isError)
    }

    override fun registerShellHooks(hooks: DebugShellHooks) {
        shellHooks = hooks
    }

    override fun unregisterShellHooks(hooks: DebugShellHooks) {
        if (shellHooks === hooks) shellHooks = null
    }

    override fun updateLiveSnapshot(snapshot: DebugShellSnapshot) {
        liveSnapshotFlow.value = snapshot
        DebugJankTracker.updateStateLabel(snapshot, lastStreaming)
    }

    @Composable
    override fun RootHudOverlay(modifier: Modifier) {
        if (!hudVisible) return
        val snapshot by liveSnapshot.collectAsState()
        val adbReverseSuspected by DebugNetInspector.adbReverseSuspected.collectAsState()
        DebugOverlayHud(
            snapshot = snapshot,
            adbReverseSuspected = adbReverseSuspected,
            onOpenDebugSheet = { sheetVisible = true },
            modifier = modifier,
        )
    }

    @Composable
    override fun LoginDebugEntry(modifier: Modifier) {
        val config: AppConfig = koinInject()
        val hostLabel = config.apiBaseUrl
            .removePrefix("https://")
            .removePrefix("http://")
            .substringBefore('/')
        TextButton(
            onClick = { sheetVisible = true },
            modifier = modifier.testTag(UiTestTags.AUTH_DEBUG_OPEN),
        ) {
            Text(
                text = "开发者调试 · $hostLabel",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.primary,
            )
        }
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

        LaunchedEffect(uiState.streaming, snapshot) {
            lastStreaming = uiState.streaming
            DebugJankTracker.updateStateLabel(snapshot, uiState.streaming)
        }

        LaunchedEffect(store, settingsStore, config) {
            DebugCommandBus.commands.collect { dispatch ->
                val resultJson = executeCommand(
                    command = dispatch.command,
                    context = context,
                    config = config,
                    store = store,
                    settingsStore = settingsStore,
                    onLoggedIn = onLoggedIn,
                    onLoggedOut = onLoggedOut,
                    onInjectIncoming = onInjectIncoming,
                )
                dispatch.reply?.complete(resultJson)
            }
        }

        if (sheetVisible) {
            DebugSheet(
                config = config,
                uiState = uiState,
                shellSnapshot = snapshot,
                hudVisible = hudVisible,
                shakeEnabled = shakeEnabled,
                strictDiskEnabled = strictDiskEnabled,
                webViewRemoteDebugEnabled = webViewRemoteDebugEnabled,
                onToggleHud = { visible ->
                    hudVisible = visible
                    DebugEnvStore.setHudVisible(context, visible)
                },
                onToggleShake = { enabled ->
                    shakeEnabled = enabled
                    DebugEnvStore.setShakeEnabled(context, enabled)
                    val act = resumedActivity
                    if (enabled && act != null) shakeDetector.start(act) else shakeDetector.stop()
                },
                onToggleStrictDisk = { enabled ->
                    strictDiskEnabled = enabled
                    DebugEnvStore.setStrictDiskEnabled(context, enabled)
                    applyStrictMode(enabled)
                },
                onToggleWebViewRemoteDebug = { enabled ->
                    webViewRemoteDebugEnabled = enabled
                    DebugEnvStore.setWebViewRemoteDebuggingEnabled(context, enabled)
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
    ): String = when (command) {
        is DebugCommand.Login -> {
            val err = store.login(command.username, command.password)
            if (err == null) {
                onLoggedIn()
                Log.i(TAG, "Debug 自动登录成功")
                """{"ok":true,"cmd":"login"}"""
            } else {
                store.showNotice("调试登录失败: $err")
                Log.w(TAG, "Debug 自动登录失败")
                """{"ok":false,"cmd":"login"}"""
            }
        }

        DebugCommand.Logout -> {
            store.logout()
            onLoggedOut()
            """{"ok":true,"cmd":"logout"}"""
        }

        is DebugCommand.SetEnv -> {
            val decision = DebugEnvStore.decideSetEnv(
                preset = command.preset,
                lanHost = command.lanHost,
                apiBaseUrl = command.apiBaseUrl,
                webBaseUrl = command.webBaseUrl,
            )
            val resolved = decision.resolved
            if (decision.succeeded && resolved != null) {
                DebugEnvStore.saveOverride(context, resolved.first, resolved.second)
                Log.i(TAG, "已切换调试环境: api=${resolved.first}, web=${resolved.second}")
                // N-R9-01：默认 restart=true 时不能同步立刻 exit(0)，否则 Ordered Broadcast 的同步回执
                // 永远送不出去（emitAndAwait 3.5s 超时 CANCELED）。先返回 {"ok":true,...}，
                // 延后 [SET_ENV_RESTART_DELAY_MS] 再重启进程，保证 goAsync + setResultData 先送出回执。
                if (command.restart) {
                    val appContext = context.applicationContext
                    restartScope.launch {
                        delay(SET_ENV_RESTART_DELAY_MS)
                        DebugEnvStore.restartApp(appContext)
                    }
                }
                buildJsonObject {
                    put("ok", true)
                    put("cmd", "set_env")
                    put("apiBaseUrl", resolved.first)
                    put("webBaseUrl", resolved.second)
                }.toString()
            } else {
                store.showNotice(decision.issue ?: "无效环境参数")
                """{"ok":false,"cmd":"set_env","error":"invalid_env"}"""
            }
        }

        is DebugCommand.Nav -> {
            when (command.target) {
                "bot" -> shellHooks?.selectTab?.invoke("bot")
                "web" -> shellHooks?.selectTab?.invoke("web")
                "drawer_open" -> shellHooks?.setDrawerOpen?.invoke(true)
                "drawer_close" -> shellHooks?.setDrawerOpen?.invoke(false)
                "settings" -> shellHooks?.openSettings?.invoke()
                "scope" -> shellHooks?.openScopePicker?.invoke()
                "debug" -> sheetVisible = true
                else -> store.showNotice("未知导航目标: ${command.target}")
            }
            buildJsonObject {
                put("ok", true)
                put("cmd", "nav")
                put("target", command.target)
            }.toString()
        }

        is DebugCommand.DeepLink -> {
            val intent = Intent(Intent.ACTION_VIEW, command.uri.toUri())
            (shellHooks?.injectIncomingIntent ?: onInjectIncoming).invoke(intent)
            """{"ok":true,"cmd":"deeplink"}"""
        }

        is DebugCommand.Share -> {
            val intent = Intent(Intent.ACTION_SEND).apply {
                type = "text/plain"
                putExtra(Intent.EXTRA_TEXT, command.text)
                command.subject?.let { putExtra(Intent.EXTRA_SUBJECT, it) }
            }
            (shellHooks?.injectIncomingIntent ?: onInjectIncoming).invoke(intent)
            """{"ok":true,"cmd":"share"}"""
        }

        is DebugCommand.Theme -> {
            settingsStore.update { it.copy(appearance = command.mode) }
            store.showNotice("已切换外观: ${command.mode}")
            buildJsonObject {
                put("ok", true)
                put("cmd", "theme")
                put("mode", command.mode)
            }.toString()
        }

        is DebugCommand.Mock -> {
            store.debugUpdateState { state -> DebugMockInjector.apply(state, command.kind) }
            buildJsonObject {
                put("ok", true)
                put("cmd", "mock")
                put("kind", command.kind)
            }.toString()
        }

        DebugCommand.ExpireToken -> {
            val ok = store.debugExpireAccessToken()
            store.showNotice(if (ok) "已置过期 access token，下次请求触发单飞刷新" else "当前未登录，无法置过期")
            buildJsonObject {
                put("ok", ok)
                put("cmd", "expire_token")
            }.toString()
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
            buildJsonObject {
                put("ok", true)
                put("cmd", "clear_cache")
                put("target", command.target)
            }.toString()
        }

        is DebugCommand.Hud -> {
            hudVisible = command.visible
            DebugEnvStore.setHudVisible(context, command.visible)
            buildJsonObject {
                put("ok", true)
                put("cmd", "hud")
                put("visible", command.visible)
            }.toString()
        }

        DebugCommand.WebReload -> {
            shellHooks?.reloadWeb?.invoke()
            store.showNotice("已强刷 WebView")
            """{"ok":true,"cmd":"web_reload"}"""
        }

        DebugCommand.WebProbe -> {
            val eval = shellHooks?.evalWeb
            if (eval == null) {
                val payload = "{\"mounted\":false}"
                Log.i(TAG, "WEB_PROBE $payload")
                payload
            } else {
                val raw = withTimeoutOrNull(WEB_PROBE_TIMEOUT_MS) {
                    suspendCancellableCoroutine<String?> { cont ->
                        eval.invoke(DebugWebProbeFormatter.WEB_VIEWPORT_PROBE_JS) { value ->
                            if (cont.isActive) cont.resume(value)
                        }
                    }
                }
                val cleaned = DebugWebProbeFormatter.unquoteJsJson(raw)
                Log.i(TAG, "WEB_PROBE $cleaned")
                cleaned
            }
        }

        DebugCommand.DumpState -> {
            val json = DebugDiagnosticFormatter.format(
                config = config,
                state = store.state.value,
                shell = shellHooks?.snapshot() ?: liveSnapshotFlow.value,
            )
            Log.i(TAG, "STATE_DUMP $json")
            json
        }

        DebugCommand.UiTree -> DebugUiTreeInspector.dumpJson()

        is DebugCommand.TapTag -> DebugUiTreeInspector.findAndOptionalClickJson(
            query = command.query,
            performClick = command.performClick,
        )

        is DebugCommand.Jank -> {
            if (command.reset) DebugJankTracker.reset()
            DebugJankTracker.formatJson()
        }
    }

    private fun applyStrictMode(includeDiskReads: Boolean) {
        val threadBuilder = StrictMode.ThreadPolicy.Builder()
            .detectNetwork()
            .penaltyLog()
        if (includeDiskReads) {
            threadBuilder.detectDiskReads().detectDiskWrites()
        }
        StrictMode.setThreadPolicy(threadBuilder.build())
        StrictMode.setVmPolicy(
            StrictMode.VmPolicy.Builder()
                .detectActivityLeaks()
                .detectLeakedClosableObjects()
                .penaltyLog()
                .build(),
        )
    }

    companion object {
        private const val TAG = "FachuanDebug"
        private const val WEB_PROBE_TIMEOUT_MS = 2_000L

        /** 延迟重启专用作用域（独立于调试指令收集协程，避免返回回执后被取消）。 */
        private val restartScope = CoroutineScope(SupervisorJob() + Dispatchers.Default)
    }
}

/**
 * 保留已注入的 `debug-mock-*` 审批卡、提问卡与失败气泡，防止冷启动 `selectSession` / `loadHistory`
 * 在异步返回空列表时把刚注入的调试模拟态冲掉。
 */
internal fun preserveDebugMocksInternal(previous: BotUiState, next: BotUiState): BotUiState {
    val mockApprovals = previous.approvals.filter { it.approvalId.startsWith(DebugMockInjector.MOCK_PREFIX) }
    val mockQuestions = previous.questions.filter { it.questionId.startsWith(DebugMockInjector.MOCK_PREFIX) }
    val mockMessages = previous.messages.filter { it.id.startsWith(DebugMockInjector.MOCK_PREFIX) }
    if (mockApprovals.isEmpty() && mockQuestions.isEmpty() && mockMessages.isEmpty()) return next

    val existingA = next.approvals.map { it.approvalId }.toSet()
    val existingQ = next.questions.map { it.questionId }.toSet()
    val existingM = next.messages.map { it.id }.toSet()
    return next.copy(
        approvals = next.approvals + mockApprovals.filterNot { it.approvalId in existingA },
        questions = next.questions + mockQuestions.filterNot { it.questionId in existingQ },
        messages = next.messages + mockMessages.filterNot { it.id in existingM },
        errorMessage = next.errorMessage ?: previous.errorMessage?.takeIf { mockMessages.isNotEmpty() },
    )
}

/** 只读 WebView 视口/主题探针脚本与返回串解包（严格不读 cookie / localStorage / 业务正文）。 */
internal object DebugWebProbeFormatter {
    const val WEB_VIEWPORT_PROBE_JS =
        "(function(){var r=document.documentElement;var cs=getComputedStyle(r);" +
            "return JSON.stringify({mounted:true,path:location.pathname," +
            "innerWidth:window.innerWidth,innerHeight:window.innerHeight," +
            "vvHeight:window.visualViewport?Math.round(window.visualViewport.height):null," +
            "dpr:window.devicePixelRatio,appVh:cs.getPropertyValue('--app-vh').trim()," +
            "dark:r.classList.contains('dark'),colorScheme:r.style.colorScheme||''," +
            "readyState:document.readyState});})()"

    fun unquoteJsJson(raw: String?): String {
        if (raw.isNullOrBlank() || raw == "null") return "{\"mounted\":false}"
        val trimmed = raw.trim()
        if (trimmed.length >= 2 && trimmed.first() == '"' && trimmed.last() == '"') {
            return trimmed.substring(1, trimmed.length - 1)
                .replace("\\\"", "\"")
                .replace("\\\\", "\\")
        }
        return trimmed
    }
}

internal fun createDebugBridge(): DebugBridge = DebugBridgeImpl()
