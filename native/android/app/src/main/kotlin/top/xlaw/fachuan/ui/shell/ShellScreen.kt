package top.xlaw.fachuan.ui.shell

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.RowScope
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.input.TextFieldLineLimits
import androidx.compose.foundation.text.input.rememberTextFieldState
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.adaptive.currentWindowAdaptiveInfoV2
import androidx.compose.material3.minimumInteractiveComponentSize
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.selected
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.net.toUri
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.repeatOnLifecycle
import androidx.webkit.WebViewCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.koin.androidx.compose.koinViewModel
import org.koin.compose.koinInject
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.core.state.UiActionPolicy
import top.xlaw.fachuan.core.state.toggleSessionArchive
import top.xlaw.fachuan.core.state.toggleSessionPin
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.data.settings.DefaultsSync
import top.xlaw.fachuan.data.settings.ModelSelectionSnapshot
import top.xlaw.fachuan.data.settings.SessionOrganization
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.data.settings.StoredDefaults
import top.xlaw.fachuan.debug.DebugShellHooks
import top.xlaw.fachuan.debug.DebugShellSnapshot
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.notify.PendingNotifier
import top.xlaw.fachuan.notify.diffPendingIds
import top.xlaw.fachuan.notify.reconcileGlobalPending
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.bot.AdaptiveBotShell
import top.xlaw.fachuan.ui.bot.BotChatActions
import top.xlaw.fachuan.ui.bot.BotChatScreen
import top.xlaw.fachuan.ui.bot.isTwoPane
import top.xlaw.fachuan.ui.settings.SettingsSheet
import top.xlaw.fachuan.ui.stateSlice
import top.xlaw.fachuan.ui.theme.FachuanBrandMark
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import top.xlaw.fachuan.ui.theme.LocalFachuanIsDark
import top.xlaw.fachuan.ui.theme.motionTweenSpec
import top.xlaw.fachuan.ui.web.AccessVerificationActivity
import top.xlaw.fachuan.ui.web.DownloadEnvelope
import top.xlaw.fachuan.ui.web.FachuanWebTab
import top.xlaw.fachuan.ui.web.WebTabController
import kotlin.math.roundToInt

/** 启动占位（等待会话恢复完成）。 */
@Composable
fun SplashScreen() {
    Scaffold(containerColor = MaterialTheme.colorScheme.background) { padding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
            contentAlignment = Alignment.Center,
        ) {
            Column(
                verticalArrangement = Arrangement.spacedBy(14.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                FachuanBrandMark(size = 56.dp)
                CircularProgressIndicator(
                    modifier = Modifier.size(22.dp),
                    strokeWidth = 2.dp,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

/**
 * 主壳（与 macOS `FachuanApp` 同构：无底部导航栏，顶部单行居中 `[ Bot | Web ]` 分段胶囊）：
 * - 省出底部 80dp 垂直空间，Bot 输入胶囊直抵系统手势条/键盘，Web 网页铺满全高；
 * - 共享顶栏在 Bot 模式左 `☰` / 右 `+`，Web 模式左空 / 右 `↻` 刷新，位置纹丝不动；
 * - Bot 与 Web 在同一 `Box` 内保活，160ms 透明度交叉过渡，切 Tab 不销毁 WebView。
 *
 * 重组边界（Top #3）：根组合**不再** `collectAsState()` 整份 `BotUiState`，而是用 [stateSlice]
 * 只订阅本层真正用到的控制字段（错误 / 提示 / 待办事件 / 草稿）；会话列表与消息由抽屉、Bot 页等
 * 叶子各自订阅，因此 SSE 每个 delta 不会让整个壳（含抽屉 200 条会话列表）整树重组。
 * `selectedTab` / `webVisited` / `currentWebPath` 用 `rememberSaveable` 保持配置重建（深浅色切换）状态。
 */
@Composable
fun ShellScreen(
    store: AppSessionStore,
    onLoggedOut: () -> Unit,
    initialWebPath: String? = null,
    onInjectIncoming: (Intent) -> Unit = {},
    onOpenTaskCenter: () -> Unit = {},
) {
    val shellViewModel: ShellViewModel = koinViewModel()
    val config: AppConfig = koinInject()
    var selectedTab by rememberSaveable { mutableStateOf(if (initialWebPath != null) ShellTab.Web else ShellTab.Bot) }
    var webVisited by rememberSaveable { mutableStateOf(initialWebPath != null) }
    var currentWebPath by rememberSaveable { mutableStateOf(initialWebPath ?: "/") }
    var renameTarget by remember { mutableStateOf<AgentSession?>(null) }
    var deleteTarget by remember { mutableStateOf<AgentSession?>(null) }
    var savingEnvelope by remember { mutableStateOf<DownloadEnvelope?>(null) }
    var showSettings by remember { mutableStateOf(false) }
    var scopePickerRequestNonce by remember { mutableIntStateOf(0) }
    val webController = remember { WebTabController() }
    // 平板双栏 Bot 侧边栏收起状态（B15）：本地立即翻转（不等 DataStore 往返），同时异步落盘
    // `settings.sidebar_collapsed`；首次进入时以持久化值为准，用户手动切换后不再被后续发射覆盖。
    val settingsStore: SettingsStore = koinInject()
    val scope = rememberCoroutineScope()
    var sidebarCollapsed by rememberSaveable { mutableStateOf(settingsStore.latest.sidebarCollapsed) }
    var sidebarTouched by rememberSaveable { mutableStateOf(false) }
    val setSidebarCollapsed: (Boolean) -> Unit = remember(settingsStore, scope) {
        { next ->
            sidebarTouched = true
            sidebarCollapsed = next
            scope.launch { settingsStore.update { it.copy(sidebarCollapsed = next) } }
        }
    }
    LaunchedEffect(settingsStore) {
        settingsStore.flow
            .map { it.sidebarCollapsed }
            .distinctUntilChanged()
            .collect { stored -> if (!sidebarTouched) sidebarCollapsed = stored }
    }

    // 根层只订阅控制字段（每帧 SSE delta 不会命中这些字段 → 根组件不重组）
    val needsAccessVerification by store.stateSlice { it.needsAccessVerification }
    val errorMessage by store.stateSlice { it.errorMessage }
    val offline by store.stateSlice { it.offline }
    val accountId by store.stateSlice { it.accountId }
    val approvals by store.stateSlice { it.approvals }
    val questions by store.stateSlice { it.questions }
    val globalApprovals by store.stateSlice { it.globalApprovals }
    val globalQuestions by store.stateSlice { it.globalQuestions }
    val taskItems by store.stateSlice { it.taskItems }
    val currentSessionId by store.stateSlice { it.currentSessionId }
    val pendingWebPath by store.stateSlice { it.pendingWebPath }
    val pendingTab by store.stateSlice { it.pendingTab }
    val pendingDownload by store.stateSlice { it.pendingDownload }
    val pendingExternalUrl by store.stateSlice { it.pendingExternalUrl }
    val pendingNotifier: PendingNotifier = koinInject()

    val adaptiveInfo = currentWindowAdaptiveInfoV2()
    val twoPane = isTwoPane(adaptiveInfo.windowSizeClass, adaptiveInfo.windowSizeClass)
    val density = LocalDensity.current
    val containerSize = LocalWindowInfo.current.containerSize
    val widthDp = with(density) { containerSize.width.toDp().value.toInt() }
    val heightDp = with(density) { containerSize.height.toDp().value.toInt() }
    val context = LocalContext.current
    val webViewVersion = remember(context) {
        runCatching { WebViewCompat.getCurrentWebViewPackage(context)?.versionName }.getOrNull().orEmpty()
    }
    val snackbarHostState = remember { SnackbarHostState() }
    val drawerState = rememberDrawerState(initialValue = DrawerValue.Closed)
    val semantic = LocalFachuanColors.current

    val liveSnapshot = DebugShellSnapshot(
        selectedTab = if (selectedTab == ShellTab.Web) "web" else "bot",
        twoPane = twoPane,
        // 口径保持为「单栏 Modal 抽屉是否展开」：不把双栏常驻侧栏算作 drawerOpen，
        // 避免 DebugJankTracker 把全部双栏帧打成 `/Drawer` 以及既有 STATE_DUMP 断言漂移（见 changelog 取舍）。
        drawerOpen = drawerState.isOpen,
        widthDp = widthDp,
        heightDp = heightDp,
        isLandscape = widthDp > heightDp,
        webViewVersion = webViewVersion,
    )
    val latestSnapshot by rememberUpdatedState(liveSnapshot)
    val latestTwoPane by rememberUpdatedState(twoPane)
    val latestSetSidebarCollapsed by rememberUpdatedState(setSidebarCollapsed)
    LaunchedEffect(liveSnapshot) {
        appDebugBridge.updateLiveSnapshot(liveSnapshot)
    }
    DisposableEffect(store, onInjectIncoming) {
        val hooks = DebugShellHooks(
            snapshot = { latestSnapshot },
            selectTab = { tab ->
                if (tab == "web") {
                    webVisited = true
                    selectedTab = ShellTab.Web
                } else {
                    selectedTab = ShellTab.Bot
                }
            },
            setDrawerOpen = { open ->
                if (latestTwoPane) {
                    // 双栏：侧栏「展开」= sidebarCollapsed=false；不存在 Modal drawerState。
                    latestSetSidebarCollapsed(!open)
                } else {
                    scope.launch {
                        if (open) drawerState.open() else drawerState.close()
                    }
                }
            },
            openSettings = { showSettings = true },
            openScopePicker = {
                selectedTab = ShellTab.Bot
                scopePickerRequestNonce += 1
            },
            injectIncomingIntent = onInjectIncoming,
            reloadWeb = { webController.reload() },
            evalWeb = { script, cb -> webController.evaluateDebugScript(script, cb) },
        )
        appDebugBridge.registerShellHooks(hooks)
        onDispose { appDebugBridge.unregisterShellHooks(hooks) }
    }

    // 竖屏打开抽屉后旋转到横屏双栏：ModalNavigationDrawer 的 drawerState 仍是 Open，
    // 会画出全屏 scrim 盖住右侧主画布，而双栏下 gesturesEnabled=false 导致 scrim 点不灭
    // （真机复现：抽屉打开时旋转，右侧全部点不动）。进入双栏时强制收起抽屉。
    LaunchedEffect(twoPane) {
        if (twoPane && drawerState.isOpen) drawerState.snapTo(DrawerValue.Closed)
    }

    val createDocumentLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.CreateDocument("*/*"),
    ) { uri ->
        val envelope = savingEnvelope
        savingEnvelope = null
        if (uri == null || envelope == null) return@rememberLauncherForActivityResult
        scope.launch {
            val saved = withContext(Dispatchers.IO) {
                runCatching {
                    context.contentResolver.openOutputStream(uri)?.use { out ->
                        out.write(envelope.bytes)
                        out.flush()
                    } ?: error("无法打开输出流")
                }.isSuccess
            }
            snackbarHostState.showSnackbar(
                if (saved) "已保存 ${envelope.filename}" else "保存失败：${envelope.filename}",
            )
        }
    }

    val accessVerificationLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.StartActivityForResult(),
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK) {
            store.onAccessVerified()
            store.refreshSessions()
            store.loadBackends()
            store.loadBots()
            store.loadScopeOptions()
            store.refreshPending()
            store.refreshGlobalPending()
            store.refreshTaskCenter()
            webController.reload()
        } else {
            store.dismissAccessVerificationPrompt()
            scope.launch {
                val res = snackbarHostState.showSnackbar(
                    message = "需要完成 Cloudflare 访问验证才能继续连接服务端",
                    actionLabel = "去验证",
                )
                if (res == SnackbarResult.ActionPerformed) {
                    store.requestAccessVerification()
                }
            }
        }
    }

    LaunchedEffect(needsAccessVerification) {
        if (needsAccessVerification && config.webOrigin.startsWith("https://")) {
            accessVerificationLauncher.launch(AccessVerificationActivity.createIntent(context, config.webOrigin))
        }
    }

    LaunchedEffect(Unit) {
        store.refreshSessions()
        store.loadBackends()
        store.loadBots()
        store.loadScopeOptions()
        store.refreshPending()
        store.refreshGlobalPending()
        store.refreshTaskCenter()
    }
    // X2 补全：全局待办 / 任务状态周期轮询（30s）——只在 RESUMED 时跑，退后台/切走即停，不耗电；
    // LifecycleEventEffect ON_RESUME 立即补拉一次（切回前台不用等下一个 30s）。
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        store.refreshGlobalPending()
        store.refreshTaskCenter()
    }
    val lifecycleOwner = androidx.lifecycle.compose.LocalLifecycleOwner.current
    LaunchedEffect(lifecycleOwner, accountId) {
        lifecycleOwner.repeatOnLifecycle(Lifecycle.State.RESUMED) {
            while (true) {
                delay(30_000L)
                store.refreshGlobalPending()
                store.refreshTaskCenter()
            }
        }
    }
    DraftSyncEffect(store = store, shellViewModel = shellViewModel)
    ModelDefaultsSyncEffect(store = store)
    // 输入即落草稿（与 Apple DraftBook.edit 的 250ms 合并写同口径）：
    // 之前只在点发送时才 flushToDraft，导致输入到一半退进程/重启后草稿全丢（「重进恢复草稿」失效）。
    LaunchedEffect(shellViewModel) {
        try {
            snapshotFlow { shellViewModel.input.text.toString() }
                .distinctUntilChanged()
                .collectLatest { text ->
                    delay(250)
                    shellViewModel.flushToDraft { store.editDraft { it.copy(text = text) } }
                }
        } finally {
            // 页面离开/退后台时把最后一笔未落盘的输入也落下去。
            shellViewModel.flushToDraft { text -> store.editDraft { it.copy(text = text) } }
        }
    }
    LifecycleEventEffect(Lifecycle.Event.ON_STOP) {
        shellViewModel.flushToDraft { text -> store.editDraft { it.copy(text = text) } }
    }
    LaunchedEffect(errorMessage) {
        errorMessage?.let {
            snackbarHostState.showSnackbar(it)
            store.clearError()
        }
    }
    // 一次性提示（含 compact 结果 / 提问 note，F-11 根治）：订阅 store.notices SharedFlow（showNotice 双写
    // notices 与 statusNotice），由收集协程顺序展示 snackbar，不再因 consumeNotice() 把 state 置空而取消自己；
    // 进入壳先用 consumeNotice() 兜底一次收集开始前已发出的提示（SharedFlow 无 replay，不会重复）。
    LaunchedEffect(Unit) {
        store.consumeNotice()?.takeIf { it.isNotBlank() }?.let { snackbarHostState.showSnackbar(it) }
    }
    LaunchedEffect(store) {
        store.notices.collect { message ->
            if (message.isNotBlank()) snackbarHostState.showSnackbar(message)
        }
    }
    // 本地通知闭环（X2 / H1 / H4）：新增待办 → PendingNotifier 发脱敏高优先级通知（内部按进程级 tracker 幂等去重）；
    // 待办从当前会话消失（已提交/跳过）→ 撤回对应通知并留墓碑；切会话只换基线不撤回（见 diffPendingIds）。
    // 当前会话视图可能残留服务端已处理旧卡（applyPendingSnapshot 只并集不裁剪），
    // 所以会话级观察只做非权威通知（authoritative=false），全局权威快照撤回过的条目不会再弹（N-R3-03）。
    val notifiedApprovals = remember { mutableSetOf<String>() }
    val notifiedQuestions = remember { mutableSetOf<String>() }
    var notifiedAccount by remember { mutableStateOf<String?>(null) }
    var notifiedSession by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(accountId, currentSessionId, approvals, questions) {
        val account = accountId
        if (account.isNullOrBlank()) {
            notifiedApprovals.clear()
            notifiedQuestions.clear()
            notifiedAccount = null
            notifiedSession = null
            return@LaunchedEffect
        }
        val accountChanged = notifiedAccount != account
        val sessionChanged = accountChanged || notifiedSession != currentSessionId
        if (accountChanged) {
            notifiedApprovals.clear()
            notifiedQuestions.clear()
        }
        notifiedAccount = account
        notifiedSession = currentSessionId
        val approvalIds = approvals.map { it.approvalId }.toSet()
        val questionIds = questions.map { it.questionId }.toSet()
        diffPendingIds(notifiedApprovals, approvalIds, sessionChanged).removed.forEach {
            pendingNotifier.cancelApproval(it)
        }
        diffPendingIds(notifiedQuestions, questionIds, sessionChanged).removed.forEach {
            pendingNotifier.cancelQuestion(it)
        }
        notifiedApprovals.retainAll(approvalIds)
        notifiedQuestions.retainAll(questionIds)
        approvals.forEach { approval ->
            pendingNotifier.notifyApproval(approval, account)
            notifiedApprovals += approval.approvalId
        }
        questions.forEach { question ->
            pendingNotifier.notifyQuestion(question, account)
            notifiedQuestions += question.questionId
        }
    }
    // 全局待办通知（X2 补全 / 审计 D-22 / N-R3-03）：不依赖当前会话与是否选中会话，
    // 后台任务/其他会话的审批与提问也能弹脱敏通知；全局快照是服务端权威来源，
    // 其中消失（已处理/删除）→ 撤回通知并留墓碑；对账时并入进程级 tracker 已跟踪条目，
    // Activity 重建后 UI 的 remember 集合为空也能正确撤回。
    val notifiedGlobalApprovals = remember { mutableSetOf<String>() }
    val notifiedGlobalQuestions = remember { mutableSetOf<String>() }
    var globalNotifiedAccount by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(accountId, globalApprovals, globalQuestions) {
        val account = accountId
        if (account.isNullOrBlank()) {
            notifiedGlobalApprovals.clear()
            notifiedGlobalQuestions.clear()
            globalNotifiedAccount = null
            return@LaunchedEffect
        }
        if (globalNotifiedAccount != account) {
            notifiedGlobalApprovals.clear()
            notifiedGlobalQuestions.clear()
            globalNotifiedAccount = account
        }
        val approvalIds = globalApprovals.map { it.approvalId }.toSet()
        val questionIds = globalQuestions.map { it.questionId }.toSet()
        reconcileGlobalPending(
            remembered = notifiedGlobalApprovals,
            tracked = pendingNotifier.trackedApprovalIds(account),
            freshIds = approvalIds,
        ).toCancel.forEach { pendingNotifier.cancelApproval(it) }
        reconcileGlobalPending(
            remembered = notifiedGlobalQuestions,
            tracked = pendingNotifier.trackedQuestionIds(account),
            freshIds = questionIds,
        ).toCancel.forEach { pendingNotifier.cancelQuestion(it) }
        notifiedGlobalApprovals.retainAll(approvalIds)
        notifiedGlobalQuestions.retainAll(questionIds)
        globalApprovals.forEach { approval ->
            pendingNotifier.notifyApproval(approval, account, authoritative = true)
            notifiedGlobalApprovals += approval.approvalId
        }
        globalQuestions.forEach { question ->
            pendingNotifier.notifyQuestion(question, account, authoritative = true)
            notifiedGlobalQuestions += question.questionId
        }
    }
    // 任务终态通知（X1 / X2）：观察任务中心条目，活动（queued/running）→ 终态（succeeded/failed）时发脱敏通知；
    // 首次观察只建基线不补发（避免冷启把历史任务全部弹一遍）。
    val seenTaskStates = remember { mutableMapOf<String, top.xlaw.fachuan.core.model.TaskItem.TaskState>() }
    var taskNotifiedAccount by remember { mutableStateOf<String?>(null) }
    LaunchedEffect(accountId, taskItems) {
        val account = accountId
        if (account.isNullOrBlank()) {
            seenTaskStates.clear()
            taskNotifiedAccount = null
            return@LaunchedEffect
        }
        if (taskNotifiedAccount != account) {
            seenTaskStates.clear()
            taskNotifiedAccount = account
        }
        val currentIds = taskItems.map { it.sessionId }.toSet()
        seenTaskStates.keys.retainAll(currentIds)
        taskItems.forEach { item ->
            val previous = seenTaskStates[item.sessionId]
            if (previous != null && previous.isActive && !item.state.isActive && item.state.isTerminal) {
                pendingNotifier.notifyTaskDone(
                    sessionId = item.sessionId,
                    finished = item.state == top.xlaw.fachuan.core.model.TaskItem.TaskState.Succeeded,
                    accountId = account,
                )
            }
            seenTaskStates[item.sessionId] = item.state
        }
    }
    LaunchedEffect(pendingWebPath) {
        val path = store.consumePendingWebPath()
        if (path != null) {
            currentWebPath = path
            webVisited = true
            selectedTab = ShellTab.Web
        }
    }
    LaunchedEffect(pendingTab) {
        val tab = store.consumePendingTab()
        when (tab) {
            "web" -> {
                webVisited = true
                selectedTab = ShellTab.Web
            }

            "bot" -> {
                selectedTab = ShellTab.Bot
                // 抽屉的关闭只由抽屉自己的回调负责（onSelect / onNewChat / ...）。
                // 这里不能再调一次 close()：selectSession/newLocalDraft 都会写 pendingTab，
                // 本 effect 与抽屉回调几乎同时各起一次 anchoredDrag，互相取消掉收起动画，
                // 真机表现为抽屉「瞬间闪现消失」而不是顺滑滑出。
            }

            else -> Unit
        }
    }
    LaunchedEffect(pendingDownload) {
        val envelope = store.consumePendingDownload()
        if (envelope != null) {
            savingEnvelope = envelope
            try {
                createDocumentLauncher.launch(envelope.filename)
            } catch (_: ActivityNotFoundException) {
                savingEnvelope = null
                snackbarHostState.showSnackbar("当前设备缺少文件保存器，无法保存 ${envelope.filename}")
            }
        }
    }
    LaunchedEffect(pendingExternalUrl) {
        val url = store.consumeExternalUrl()
        if (url != null && (url.startsWith("http://") || url.startsWith("https://"))) {
            val uri = url.toUri()
            try {
                CustomTabsIntent.Builder().build().launchUrl(context, uri)
            } catch (_: ActivityNotFoundException) {
                try {
                    context.startActivity(Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE))
                } catch (_: ActivityNotFoundException) {
                    // 无可用浏览器：静默跳过
                }
            }
        }
    }

    val performLogout: () -> Unit = remember(store, onLoggedOut) {
        {
            store.logout()
            onLoggedOut()
        }
    }

    // 稳定回调：remember 后传给抽屉/顶栏，避免每次重组都新建 lambda
    val onDrawerSelect: (String) -> Unit = remember(store, shellViewModel, scope, drawerState) {
        { id ->
            shellViewModel.clearDraftState(store)
            // 先等抽屉收起动画播完，再切会话状态：切换要拆旧消息列表 + 画新内容
            // （真机实搭 50–75ms 长帧），跟收起动画抢 UI 线程会让抽屉「抖一下直接瞬移」。
            scope.launch {
                if (drawerState.isOpen) runCatching { drawerState.close() }
                store.selectSession(id)
            }
        }
    }
    val onDrawerNewChat: () -> Unit = remember(store, shellViewModel, scope, drawerState) {
        {
            shellViewModel.clearDraftState(store)
            scope.launch {
                if (drawerState.isOpen) runCatching { drawerState.close() }
                store.newLocalDraft(SessionScope.chat)
            }
        }
    }
    val onDirectSelect: (String) -> Unit = remember(store, shellViewModel) {
        { id ->
            shellViewModel.clearDraftState(store)
            store.selectSession(id)
        }
    }
    val onDirectNewChat: () -> Unit = remember(store, shellViewModel) {
        {
            shellViewModel.clearDraftState(store)
            store.newLocalDraft(SessionScope.chat)
        }
    }
    val onRenameRequest: (AgentSession) -> Unit = remember { { renameTarget = it } }
    val onDeleteRequest: (AgentSession) -> Unit = remember { { deleteTarget = it } }
    val onOpenSettings: () -> Unit = remember { { showSettings = true } }
    val onDrawerOpenTaskCenter: () -> Unit = remember(scope, drawerState, onOpenTaskCenter) {
        {
            scope.launch { runCatching { drawerState.close() } }
            onOpenTaskCenter()
        }
    }
    val onDrawerOpenSettings: () -> Unit = remember(scope, drawerState) {
        {
            scope.launch { runCatching { drawerState.close() } }
            showSettings = true
        }
    }
    val onDrawerLogout: () -> Unit = remember(scope, drawerState, performLogout) {
        {
            scope.launch { runCatching { drawerState.close() } }
            performLogout()
        }
    }
    // 顶栏左侧按钮：单栏 → 打开 Modal 抽屉；双栏（仅收起态显示）→ 直接展开常驻侧栏，不走 drawerState。
    val onOpenDrawer: () -> Unit = remember(scope, drawerState, twoPane, setSidebarCollapsed) {
        {
            if (twoPane) {
                setSidebarCollapsed(false)
            } else {
                scope.launch { drawerState.open() }
            }
        }
    }
    val onToggleSidebar: () -> Unit = remember(sidebarCollapsed, setSidebarCollapsed) {
        { setSidebarCollapsed(!sidebarCollapsed) }
    }
    val onSelectTab: (ShellTab) -> Unit = remember {
        { next ->
            if (next == ShellTab.Web) webVisited = true
            selectedTab = next
        }
    }
    val onWebReload: () -> Unit = remember(webController) { { webController.reload() } }

    renameTarget?.let { target ->
        RenameSessionDialog(
            initialTitle = target.title,
            onDismiss = { renameTarget = null },
            onConfirm = { newTitle ->
                renameTarget = null
                store.renameSession(target.sessionId, newTitle)
            },
        )
    }

    deleteTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { deleteTarget = null },
            title = { Text("删除会话") },
            text = { Text("确认删除「${target.title.ifBlank { "未命名会话" }}」？删除后无法恢复。") },
            confirmButton = {
                TextButton(
                    onClick = {
                        deleteTarget = null
                        store.deleteSession(target.sessionId)
                    },
                    modifier = Modifier.testTag(UiTestTags.SHELL_DELETE_CONFIRM),
                ) {
                    Text("删除", color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = {
                TextButton(
                    onClick = { deleteTarget = null },
                    modifier = Modifier.testTag(UiTestTags.SHELL_DELETE_CANCEL),
                ) { Text("取消") }
            },
        )
    }

    if (showSettings) {
        SettingsSheet(onDismiss = { showSettings = false })
    }

    ModalNavigationDrawer(
        drawerState = drawerState,
        gesturesEnabled = !twoPane && selectedTab == ShellTab.Bot,
        drawerContent = {
            ShellDrawerSheet(
                store = store,
                onSelect = onDrawerSelect,
                onNewChat = onDrawerNewChat,
                onRename = onRenameRequest,
                onDelete = onDeleteRequest,
                onOpenSettings = onDrawerOpenSettings,
                onOpenTaskCenter = onDrawerOpenTaskCenter,
                onLogout = onDrawerLogout,
            )
        },
    ) {
        Scaffold(
            containerColor = MaterialTheme.colorScheme.background,
            contentWindowInsets = WindowInsets(0, 0, 0, 0),
            snackbarHost = {
                SnackbarHost(
                    hostState = snackbarHostState,
                    modifier = Modifier.testTag(UiTestTags.SNACKBAR),
                ) { data ->
                    // N-R4-03：自定义 snackbar 给正文挂稳定语义锚点，真机/自动化可确定性验证瞬时提示。
                    Snackbar {
                        Text(
                            text = data.visuals.message,
                            modifier = Modifier.testTag(UiTestTags.SNACKBAR_TEXT),
                        )
                    }
                }
            },
        ) { innerPadding ->
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPadding),
            ) {
                // ── 统一超紧凑顶栏（单行居中 [ Bot | Web ] 分段胶囊，与 macOS 同构） ──
                UnifiedTopBar(
                    selectedTab = selectedTab,
                    menuMode = when {
                        selectedTab != ShellTab.Bot -> TopBarMenuMode.Hidden
                        !twoPane -> TopBarMenuMode.OpenDrawer
                        sidebarCollapsed -> TopBarMenuMode.ExpandSidebar
                        else -> TopBarMenuMode.Hidden
                    },
                    onSelectTab = onSelectTab,
                    onOpenDrawer = onOpenDrawer,
                    onNewChat = onDirectNewChat,
                    onWebReload = onWebReload,
                )
                HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

                // ui_action 反馈条提升到壳顶层（R10 N-R10-01）：ui_copilot_open 成功路径会同帧切到
                // Web Tab，放在 Bot 页内会导致 running/ok 条永远看不到；提到这里后 Bot/Web 都可见。
                UiActionBannerBar(store = store)

                // 离线提示条（F-07）：store.offline 置位时在 Bot 页顶部持续展示，可手动重试
                if (selectedTab == ShellTab.Bot && offline) {
                    OfflineBanner(
                        onRetry = {
                            store.refreshSessions()
                            store.refreshPending()
                            store.refreshStats()
                        },
                    )
                }

                // ── 主画布：Bot 与 Web 同 Box 保活，160ms 交叉淡入淡出 ──
                Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
                    if (selectedTab == ShellTab.Bot) {
                        BotTabContent(
                            store = store,
                            shellViewModel = shellViewModel,
                            onSelect = onDirectSelect,
                            onNewChat = onDirectNewChat,
                            onRename = onRenameRequest,
                            onDelete = onDeleteRequest,
                            onLogout = performLogout,
                            onOpenSettings = onOpenSettings,
                            onOpenTaskCenter = onOpenTaskCenter,
                            scopePickerRequestNonce = scopePickerRequestNonce,
                            widthSizeClass = adaptiveInfo.windowSizeClass,
                            heightSizeClass = adaptiveInfo.windowSizeClass,
                            sidebarCollapsed = sidebarCollapsed,
                            onToggleSidebar = onToggleSidebar,
                        )
                    }
                    if (webVisited) {
                        WebTabContent(
                            store = store,
                            config = config,
                            path = currentWebPath,
                            visible = selectedTab == ShellTab.Web,
                            webController = webController,
                        )
                    }
                }
            }
        }
    }
}

/**
 * 草稿 → 输入框同步叶子：独立订阅 `draft` 切片，草稿 revision 每 250ms 变化时只重组这个空壳，
 * 不再让 ShellScreen 根与整棵主画布跟着重组。
 */
@Composable
private fun DraftSyncEffect(store: AppSessionStore, shellViewModel: ShellViewModel) {
    val draft by store.stateSlice { it.draft }
    LaunchedEffect(draft?.key, draft?.revision, draft?.text) {
        draft?.let { shellViewModel.syncFromDraft(it) }
    }
}

/**
 * 顶栏左侧按钮形态：
 * - [Hidden]：不显示（双栏且侧栏已展开 / Web Tab）；
 * - [OpenDrawer]：单栏 → 打开 Modal 抽屉；
 * - [ExpandSidebar]：双栏且侧栏已收起 → 直接展开常驻侧栏。
 */
internal enum class TopBarMenuMode { Hidden, OpenDrawer, ExpandSidebar }

@Composable
internal fun UnifiedTopBar(
    selectedTab: ShellTab,
    menuMode: TopBarMenuMode,
    onSelectTab: (ShellTab) -> Unit,
    onOpenDrawer: () -> Unit,
    onNewChat: () -> Unit,
    onWebReload: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.background)
            .statusBarsPadding()
            .heightIn(min = 52.dp)
            .padding(horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // 左侧操作位（固定 48dp 宽度保证中间分段胶囊严格居中，且满足触控目标下限）
        Box(modifier = Modifier.size(48.dp), contentAlignment = Alignment.Center) {
            when (menuMode) {
                TopBarMenuMode.OpenDrawer -> IconButton(
                    onClick = onOpenDrawer,
                    modifier = Modifier.testTag(UiTestTags.SHELL_DRAWER_TOGGLE),
                ) {
                    Icon(
                        imageVector = FachuanIcons.Menu,
                        contentDescription = "打开会话列表",
                        modifier = Modifier.size(21.dp),
                        tint = MaterialTheme.colorScheme.onSurface,
                    )
                }

                TopBarMenuMode.ExpandSidebar -> IconButton(
                    onClick = onOpenDrawer,
                    modifier = Modifier.testTag(UiTestTags.SHELL_DRAWER_TOGGLE),
                ) {
                    Icon(
                        imageVector = FachuanIcons.SidebarExpand,
                        contentDescription = "展开会话列表",
                        modifier = Modifier.size(21.dp),
                        tint = MaterialTheme.colorScheme.onSurface,
                    )
                }

                TopBarMenuMode.Hidden -> Unit
            }
        }

        // 居中 [ Bot | Web ] 分段胶囊
        Box(modifier = Modifier.weight(1f), contentAlignment = Alignment.Center) {
            ModeSegmentedPill(selectedTab = selectedTab, onSelectTab = onSelectTab)
        }

        // 右侧操作位（固定 48dp 宽度）
        Box(modifier = Modifier.size(48.dp), contentAlignment = Alignment.Center) {
            when (selectedTab) {
                ShellTab.Bot -> IconButton(
                    onClick = onNewChat,
                    modifier = Modifier.testTag(UiTestTags.SHELL_NEW_CHAT),
                ) {
                    Icon(
                        imageVector = FachuanIcons.NewChat,
                        contentDescription = "新对话",
                        modifier = Modifier.size(20.dp),
                        tint = MaterialTheme.colorScheme.onSurface,
                    )
                }

                ShellTab.Web -> IconButton(
                    onClick = onWebReload,
                    modifier = Modifier.testTag(UiTestTags.SHELL_WEB_RELOAD),
                ) {
                    Icon(
                        imageVector = FachuanIcons.Refresh,
                        contentDescription = "刷新网页",
                        modifier = Modifier.size(19.dp),
                        tint = MaterialTheme.colorScheme.onSurface,
                    )
                }
            }
        }
    }
}

private val SegmentTrackPadding = 3.dp
private val SegmentGap = 2.dp
private val SegmentWidth = 78.dp
private val SegmentHeight = 28.dp
private val SegmentTrackShape = RoundedCornerShape(11.dp)
private val SegmentThumbShape = RoundedCornerShape(8.dp)
private const val SEGMENT_SLIDE_MILLIS = 200

/** 滑块目标位移（px）：0 号段 0，1 号段 `segmentWidth + gap`。 */
internal fun segmentIndicatorTargetOffsetPx(selectedIndex: Int, stepPx: Int): Float =
    selectedIndex.coerceIn(0, 1) * stepPx.toFloat()

/**
 * 顶部 [ Bot | Web ] 分段控制（B15 重做）：
 * - 外层一块无边框冷灰轨道（34dp 高、11dp 圆角、3dp 内边距），两段等宽 78dp、2dp 缝；
 * - 选中指示器是一块独立滑动的 thumb（28dp 高、8dp 圆角，与轨道同心），200ms FastOutSlowIn
 *   位移（`motionTweenSpec` 遵循系统「移除动画」→ 直接 snap）；thumb 只做 offset 位移，
 *   动画帧不触发重组；
 * - 每段保留 78×48dp 触控区与 `selectable(role = Role.Tab)` 语义（TalkBack「Bot，标签页，已选中」）；
 * - 深色模式：track = `surfaceContainerLow`（比背景略亮）、thumb = `surfaceContainerHighest` +
 *   `outlineVariant` 细描边，保证 thumb 明显亮于 track；未选中文字 `onSurfaceVariant` 与选中
 *   `onSurface` 在两套主题下对各自底色对比度均 ≥ 4.5:1。
 */
@Composable
internal fun ModeSegmentedPill(selectedTab: ShellTab, onSelectTab: (ShellTab) -> Unit, modifier: Modifier = Modifier) {
    val colors = MaterialTheme.colorScheme
    val isDark = LocalFachuanIsDark.current
    val trackColor = if (isDark) colors.surfaceContainerLow else colors.surfaceContainer
    val thumbColor = if (isDark) colors.surfaceContainerHighest else colors.surfaceContainerLowest
    val selectedIndex = if (selectedTab == ShellTab.Bot) 0 else 1
    val density = LocalDensity.current
    val stepPx = with(density) { (SegmentWidth + SegmentGap).roundToPx() }
    val indicatorOffsetPx by animateFloatAsState(
        targetValue = segmentIndicatorTargetOffsetPx(selectedIndex, stepPx),
        animationSpec = motionTweenSpec(SEGMENT_SLIDE_MILLIS),
        label = "segmentIndicatorOffset",
    )
    Box(
        modifier = modifier.height(48.dp),
        contentAlignment = Alignment.Center,
    ) {
        Surface(
            modifier = Modifier
                .width(SegmentWidth * 2 + SegmentGap + SegmentTrackPadding * 2)
                .height(SegmentHeight + SegmentTrackPadding * 2)
                .testTag(UiTestTags.SHELL_TAB_TRACK),
            shape = SegmentTrackShape,
            color = trackColor,
            border = if (isDark) BorderStroke(0.75.dp, colors.outlineVariant) else null,
        ) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(SegmentTrackPadding),
            ) {
                Surface(
                    modifier = Modifier
                        .align(Alignment.CenterStart)
                        .offset { IntOffset(indicatorOffsetPx.roundToInt(), 0) }
                        .width(SegmentWidth)
                        .height(SegmentHeight)
                        .testTag(UiTestTags.SHELL_TAB_INDICATOR),
                    shape = SegmentThumbShape,
                    color = thumbColor,
                    shadowElevation = if (isDark) 0.dp else 1.5.dp,
                    border = if (isDark) BorderStroke(0.75.dp, colors.outlineVariant) else null,
                ) {}
            }
        }
        Row(
            modifier = Modifier.height(48.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            SegmentButton(
                label = "Bot",
                icon = FachuanIcons.Sparkle,
                selected = selectedTab == ShellTab.Bot,
                onClick = { onSelectTab(ShellTab.Bot) },
                modifier = Modifier.testTag(UiTestTags.SHELL_TAB_BOT),
            )
            Spacer(modifier = Modifier.width(SegmentGap))
            SegmentButton(
                label = "Web",
                icon = FachuanIcons.Globe,
                selected = selectedTab == ShellTab.Web,
                onClick = { onSelectTab(ShellTab.Web) },
                modifier = Modifier.testTag(UiTestTags.SHELL_TAB_WEB),
            )
        }
    }
}

/**
 * 分段标签：78×48dp 透明触控区（视觉高度只占轨道 28dp，其余为触控留白），无 ripple（由
 * 滑块位移与字重/颜色变化提供反馈），保留 `Role.Tab` 选中语义。
 */
@Composable
private fun SegmentButton(
    label: String,
    icon: ImageVector,
    selected: Boolean,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    val colors = MaterialTheme.colorScheme
    val interactionSource = remember { MutableInteractionSource() }
    Row(
        modifier = modifier
            .width(SegmentWidth)
            .height(48.dp)
            // 触控/点击仍由 selectable 处理（无 ripple）；语义全部交给后面的 clearAndSetSemantics。
            .selectable(
                selected = selected,
                role = Role.Tab,
                interactionSource = interactionSource,
                indication = null,
                onClick = onClick,
            )
            // R14 P3 修复：`mergeDescendants=true` 时 Text 子节点被合并为独立语义节点，Android 侧
            // 组装 AccessibilityNodeInfo 只为「无子节点可合并」的合并节点写 contentDescription，
            // 于是真机上 a11y id 节点 desc/text 皆空、desc 落到子 View、Text 仍是独立 TextView。
            // 改为 `clearAndSetSemantics`：清空后代语义，并在本节点（与 testTag 同一个）自身声明
            // 完整 Tab 语义（desc/state/role/selected/click）→ uiautomator 读到
            // content-desc="Bot"、selected=true、无文本子节点，TalkBack 读「Bot，标签页，已选中」。
            // 指针点击仍由外层 selectable 处理。
            .clearAndSetSemantics {
                contentDescription = label
                stateDescription = if (selected) "已选中" else "未选中"
                role = Role.Tab
                this.selected = selected
                onClick {
                    onClick()
                    true
                }
            },
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.Center,
    ) {
        Icon(
            imageVector = icon,
            contentDescription = null,
            modifier = Modifier.size(13.dp),
            tint = if (selected) colors.onSurface else colors.onSurfaceVariant,
        )
        Spacer(modifier = Modifier.width(5.dp))
        Text(
            text = label,
            style = MaterialTheme.typography.labelMedium.copy(
                fontSize = 13.sp,
                fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Medium,
            ),
            color = if (selected) colors.onSurface else colors.onSurfaceVariant,
        )
    }
}

/**
 * 双栏侧栏内容外框（B15 修复 R13 P1 回归）：宽度由 `AdaptiveBotShell` 的双栏槽位统一按
 * `SIDEBAR_WIDTH_FRACTION`（32%）限制，本 Row 必须**占满槽位**（`fillMaxWidth()`），
 * 不能再乘一次 0.32f——否则侧栏实际宽度变成 0.32×0.32=10.24% 屏宽（R13 实测 262px/1137dp）。
 * 右侧 0.5dp 竖向分隔线随内容一起收起/展开。
 */
@Composable
internal fun BotSidebarFrame(modifier: Modifier = Modifier, content: @Composable RowScope.() -> Unit) {
    val semantic = LocalFachuanColors.current
    Row(modifier = modifier.fillMaxWidth().fillMaxHeight()) {
        content()
        Box(
            modifier = Modifier
                .fillMaxHeight()
                .background(semantic.border)
                .padding(horizontal = 0.5.dp),
        )
    }
}

@Composable
private fun BotTabContent(
    store: AppSessionStore,
    shellViewModel: ShellViewModel,
    onSelect: (String) -> Unit,
    onNewChat: () -> Unit,
    onRename: (AgentSession) -> Unit,
    onDelete: (AgentSession) -> Unit,
    onLogout: () -> Unit,
    onOpenSettings: () -> Unit,
    onOpenTaskCenter: () -> Unit,
    scopePickerRequestNonce: Int,
    widthSizeClass: androidx.window.core.layout.WindowSizeClass,
    heightSizeClass: androidx.window.core.layout.WindowSizeClass,
    sidebarCollapsed: Boolean,
    onToggleSidebar: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    // 回调容器只建一次：BotChatScreen 与抽屉收到的 lambda 全部稳定，重组时不被判脏
    val actions = remember(store, shellViewModel) { BotChatActions(store, shellViewModel) }

    AdaptiveBotShell(
        widthSizeClass = widthSizeClass,
        heightSizeClass = heightSizeClass,
        sidebarCollapsed = sidebarCollapsed,
        onToggleSidebar = onToggleSidebar,
        drawer = {
            BotSidebarFrame {
                ShellDrawerContent(
                    store = store,
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight()
                        .background(semantic.sidebar),
                    onSelect = onSelect,
                    onNewChat = onNewChat,
                    onRename = onRename,
                    onDelete = onDelete,
                    onOpenSettings = onOpenSettings,
                    onOpenTaskCenter = onOpenTaskCenter,
                    onLogout = onLogout,
                    showSidebarCollapse = true,
                    onCollapseSidebar = onToggleSidebar,
                )
            }
        },
        content = {
            BotChatScreen(
                store = store,
                shellViewModel = shellViewModel,
                actions = actions,
                scopePickerRequestNonce = scopePickerRequestNonce,
                modifier = Modifier.fillMaxSize(),
            )
        },
    )
}

@Composable
private fun WebTabContent(
    store: AppSessionStore,
    config: AppConfig,
    path: String,
    visible: Boolean,
    webController: WebTabController,
) {
    val tokenVersion by store.stateSlice { it.tokenVersion }
    val accountId by store.stateSlice { it.accountId }
    // R2-14：换号后 WebView 的 Cookie/WebStorage 已在 AppSessionStore.bindAccount 清除，
    // 这里再触发一次 reload 丢弃 SPA 内存里的旧账号状态（首帧只记录账号，不额外加载）。
    var lastWebAccount by rememberSaveable { mutableStateOf<String?>(null) }
    LaunchedEffect(accountId) {
        val current = accountId ?: return@LaunchedEffect
        val previous = lastWebAccount
        lastWebAccount = current
        if (previous != null && previous != current) {
            webController.reload()
        }
    }
    val webBase = config.webBaseUrl
    val initialUrl = if (path.startsWith("/") && !path.startsWith("//")) webBase.trimEnd('/') + path else webBase
    val apiBase = config.webApiBaseUrl
    val origins = remember(webBase) { setOf(webBase.toUri().let { "${it.scheme}://${it.authority}" }) }
    val access = remember(tokenVersion) { store.currentAccessToken() }
    val refresh = remember(tokenVersion) { store.currentRefreshToken() }

    // 动画读值下沉到 Web 层内部：切 Tab 的 160ms 淡入淡出只重组这里，不影响整个壳；
    // motionTweenSpec 遵循系统「移除动画」（ANIMATOR_DURATION_SCALE=0 时 duration=0 直达终态）。
    val webAlpha by androidx.compose.animation.core.animateFloatAsState(
        targetValue = if (visible) 1f else 0f,
        animationSpec = top.xlaw.fachuan.ui.theme.motionTweenSpec(160),
        label = "webTabAlpha",
    )

    // 稳定回调：只建一次，避免 token 刷新/切 Tab 重组时 WebView AndroidView 收到新 lambda
    val onTokenUpdate: (String, String) -> Unit = remember(store) {
        { a, r -> store.onWebTokenUpdate(a, r) }
    }
    val onLogout: () -> Unit = remember(store) { { store.onWebLogout() } }
    val onRefreshRequest: (String) -> Unit = remember(store) { { id -> store.onWebRefreshRequest(id) } }
    val onDownloadReady: (DownloadEnvelope) -> Unit = remember(store) { { envelope -> store.onWebDownload(envelope) } }
    val onOpenExternal: (String) -> Unit = remember(store) { { url -> store.openExternal(url) } }
    val onAccessVerificationRequired: () -> Unit = remember(store) { { store.requestAccessVerification() } }
    val refreshResults = remember(store) { store.webRefreshEvents }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .navigationBarsPadding()
            .alpha(webAlpha)
            .testTag(UiTestTags.WEB_CONTAINER),
    ) {
        FachuanWebTab(
            webUrl = initialUrl,
            apiBaseUrl = apiBase,
            allowedOrigins = origins,
            accessToken = access,
            refreshToken = refresh,
            onTokenUpdate = onTokenUpdate,
            onLogout = onLogout,
            onRefreshRequest = onRefreshRequest,
            onDownloadReady = onDownloadReady,
            onOpenExternal = onOpenExternal,
            onAccessVerificationRequired = onAccessVerificationRequired,
            refreshResults = refreshResults,
            visible = visible,
            webController = webController,
            modifier = Modifier.fillMaxSize(),
        )
    }
}

@Composable
private fun ShellDrawerSheet(
    store: AppSessionStore,
    onSelect: (String) -> Unit,
    onNewChat: () -> Unit,
    onRename: (AgentSession) -> Unit,
    onDelete: (AgentSession) -> Unit,
    onOpenSettings: () -> Unit,
    onOpenTaskCenter: () -> Unit,
    onLogout: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    ModalDrawerSheet(
        drawerContainerColor = semantic.sidebar,
        modifier = Modifier.testTag(UiTestTags.SHELL_DRAWER_SHEET),
    ) {
        ShellDrawerContent(
            store = store,
            modifier = Modifier.fillMaxSize(),
            onSelect = onSelect,
            onNewChat = onNewChat,
            onRename = onRename,
            onDelete = onDelete,
            onOpenSettings = onOpenSettings,
            onOpenTaskCenter = onOpenTaskCenter,
            onLogout = onLogout,
        )
    }
}

/** 会话操作菜单「归档 / 取消归档」项的 testTag：按当前归档态区分，避免同一 tag 指代两种动作（R14）。 */
internal fun sessionArchiveMenuTag(archived: Boolean): String =
    if (archived) UiTestTags.SHELL_SESSION_UNARCHIVE else UiTestTags.SHELL_SESSION_ARCHIVE

/**
 * 抽屉头部品牌行（B15 提取为 internal 便于单独测试）：左「法穿」品牌，右侧操作组。
 * 双栏常驻侧栏时在「新对话」左侧多一个「收起侧边栏」按钮（48dp 触控目标，tag
 * `shell.drawer.collapse`）；单栏 Modal 抽屉不显示收起按钮（已有手势/遮罩关闭）。
 */
@Composable
internal fun ShellDrawerHeader(
    showSidebarCollapse: Boolean,
    onCollapseSidebar: (() -> Unit)?,
    onNewChat: () -> Unit,
    modifier: Modifier = Modifier,
) {
    Row(
        modifier = modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            FachuanBrandMark(size = 28.dp)
            Text(
                text = "法穿",
                style = MaterialTheme.typography.titleMedium.copy(fontWeight = FontWeight.SemiBold),
                color = MaterialTheme.colorScheme.onSurface,
            )
        }
        Row(
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            DrawerHeaderAction(
                show = showSidebarCollapse && onCollapseSidebar != null,
                icon = FachuanIcons.SidebarCollapse,
                contentDescription = "收起侧边栏",
                modifier = Modifier.testTag(UiTestTags.SHELL_DRAWER_COLLAPSE),
                onClick = { onCollapseSidebar?.invoke() },
            )
            DrawerHeaderAction(
                show = true,
                icon = FachuanIcons.NewChat,
                contentDescription = "新对话",
                modifier = Modifier.testTag(UiTestTags.SHELL_DRAWER_NEW_CHAT),
                onClick = onNewChat,
            )
        }
    }
}

@Composable
private fun DrawerHeaderAction(
    show: Boolean,
    icon: ImageVector,
    contentDescription: String,
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
) {
    if (show) {
        // 48dp 实心触控目标（不再用 36dp 视觉尺寸压掉 minimumInteractiveComponentSize 的 48dp），
        // 并把 contentDescription 挂在 IconButton 自身语义节点上——uiautomator 拿到的就是
        // testTag 所在节点的 bounds ≥ 48×48dp 且 content-desc 非空（R13 P3-1）。
        IconButton(
            onClick = onClick,
            modifier = modifier
                .size(48.dp)
                .semantics { this.contentDescription = contentDescription },
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                modifier = Modifier.size(19.dp),
                tint = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}

/**
 * 会话抽屉内容：自己订阅 `user / sessions / currentSessionId` 三个切片（抽屉只在展开时渲染，
 * 不再由 ShellScreen 根把整份 state 捕获进来）。
 *
 * - 搜索过滤（F-10）：顶部搜索框按标题/归属即时过滤（纯客户端，[filterSessionsByQuery]）；
 * - 置顶（F-05）：`sessions.firstOrNull()?.sessionId` 变化且列表原本停在顶部时 `scrollToItem(0)`，
 *   让新建会话/刚发送的会话立刻出现在首屏；
 * - 条目加 `contentDescription` 与 `selected` 语义（F-17）。
 */
@Composable
private fun ShellDrawerContent(
    store: AppSessionStore,
    modifier: Modifier,
    onSelect: (String) -> Unit,
    onNewChat: () -> Unit,
    onRename: (AgentSession) -> Unit,
    onDelete: (AgentSession) -> Unit,
    onOpenSettings: () -> Unit,
    onOpenTaskCenter: () -> Unit,
    onLogout: () -> Unit,
    showSidebarCollapse: Boolean = false,
    onCollapseSidebar: (() -> Unit)? = null,
) {
    val semantic = LocalFachuanColors.current
    val user by store.stateSlice { it.user }
    val sessions by store.stateSlice { it.sessions }
    val currentSessionId by store.stateSlice { it.currentSessionId }
    val accountId by store.stateSlice { it.accountId }
    val userName = user?.realName?.takeIf { it.isNotBlank() } ?: user?.username.orEmpty()

    val searchState = rememberTextFieldState()
    val query by remember(searchState) {
        derivedStateOf { searchState.text.toString().trim() }
    }
    val settingsStore: SettingsStore = koinInject()
    val organizationFlow = remember(settingsStore, accountId) {
        settingsStore.sessionOrganizationFlow(accountId)
    }
    val organization by organizationFlow.collectAsStateWithLifecycle(
        initialValue = settingsStore.sessionOrganizationSnapshot(accountId),
    )
    val scope = rememberCoroutineScope()
    var showArchived by rememberSaveable { mutableStateOf(false) }
    val pinnedIds = remember(organization.pinnedSessionIds) { organization.pinnedSessionIds.toSet() }
    val archivedIds = remember(organization.archivedSessionIds) { organization.archivedSessionIds.toSet() }
    val archivedCount = remember(sessions, archivedIds) { sessions.count { it.sessionId in archivedIds } }
    val filteredSessions by remember(sessions, query, pinnedIds, archivedIds, showArchived, currentSessionId) {
        derivedStateOf {
            filterAndOrganizeSessions(
                sessions = sessions,
                query = query,
                pinnedIds = pinnedIds,
                archivedIds = archivedIds,
                showArchived = showArchived,
                keepId = currentSessionId,
            )
        }
    }
    val listState = rememberLazyListState()

    // 新会话插到头部后 LazyColumn 按 key 保持旧锚点会把新条目留在视口上方；若原本在顶部则滚回 0
    val headId = sessions.firstOrNull()?.sessionId
    var lastHeadId by remember { mutableStateOf(headId) }
    LaunchedEffect(headId) {
        if (headId != lastHeadId) {
            lastHeadId = headId
            if (listState.firstVisibleItemIndex <= 1 && query.isEmpty()) {
                listState.scrollToItem(0)
            }
        }
    }

    Column(
        modifier = modifier.padding(horizontal = 12.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        ShellDrawerHeader(
            showSidebarCollapse = showSidebarCollapse,
            onCollapseSidebar = onCollapseSidebar,
            onNewChat = onNewChat,
        )
        OutlinedTextField(
            state = searchState,
            placeholder = { Text("搜索会话标题或归属") },
            lineLimits = TextFieldLineLimits.SingleLine,
            modifier = Modifier
                .fillMaxWidth()
                .testTag(UiTestTags.SHELL_SESSION_SEARCH),
            textStyle = MaterialTheme.typography.bodySmall,
        )
        TextButton(
            onClick = { showArchived = !showArchived },
            modifier = Modifier
                .fillMaxWidth()
                .testTag(UiTestTags.SHELL_SHOW_ARCHIVED),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = 4.dp, vertical = 0.dp),
        ) {
            Text(
                text = if (showArchived) "隐藏已归档 ($archivedCount)" else "显示已归档 ($archivedCount)",
                style = MaterialTheme.typography.labelMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

        LazyColumn(
            modifier = Modifier.weight(1f).fillMaxWidth().testTag(UiTestTags.SHELL_SESSION_LIST),
            state = listState,
            verticalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            items(
                items = filteredSessions,
                key = { it.sessionId },
                contentType = { "session-row" },
            ) { session ->
                val sessionId = session.sessionId
                SessionRowItem(
                    session = session,
                    selected = sessionId == currentSessionId,
                    pinned = sessionId in pinnedIds,
                    archived = sessionId in archivedIds,
                    onSelect = { onSelect(sessionId) },
                    onRename = { onRename(session) },
                    onDelete = { onDelete(session) },
                    onTogglePin = {
                        scope.launch {
                            // R2-14：置顶/归档按当前账号命名空间读写（换号后旧账号偏好不再生效）
                            settingsStore.updateSessionOrganization(accountId) { current ->
                                val next = toggleSessionPin(
                                    current.pinnedSessionIds,
                                    current.archivedSessionIds,
                                    sessionId,
                                )
                                SessionOrganization(
                                    pinnedSessionIds = next.pinnedIds,
                                    archivedSessionIds = next.archivedIds,
                                )
                            }
                        }
                    },
                    onToggleArchive = {
                        scope.launch {
                            settingsStore.updateSessionOrganization(accountId) { current ->
                                val next = toggleSessionArchive(
                                    current.pinnedSessionIds,
                                    current.archivedSessionIds,
                                    sessionId,
                                )
                                SessionOrganization(
                                    pinnedSessionIds = next.pinnedIds,
                                    archivedSessionIds = next.archivedIds,
                                )
                            }
                        }
                    },
                )
            }
            if (filteredSessions.isEmpty() && query.isNotEmpty()) {
                item(key = "session-search-empty", contentType = "empty") {
                    Text(
                        text = "没有匹配的会话",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 20.dp, vertical = 16.dp)
                            .testTag(UiTestTags.SHELL_SESSION_EMPTY),
                    )
                }
            }
        }

        HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

        Row(
            modifier = Modifier
                .fillMaxWidth()
                .navigationBarsPadding()
                .padding(horizontal = 4.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = userName.ifBlank { "已登录" },
                style = MaterialTheme.typography.bodyMedium,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            TextButton(
                onClick = onOpenTaskCenter,
                modifier = Modifier.testTag(SHELL_TASK_CENTER_TAG),
            ) {
                Text(
                    text = "任务",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            TextButton(
                onClick = onOpenSettings,
                modifier = Modifier.testTag(UiTestTags.SHELL_SETTINGS),
            ) {
                Text(
                    text = "设置",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            TextButton(
                onClick = onLogout,
                modifier = Modifier.testTag(UiTestTags.SHELL_LOGOUT),
            ) {
                Icon(
                    imageVector = FachuanIcons.Logout,
                    contentDescription = null,
                    modifier = Modifier.size(16.dp),
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Spacer(modifier = Modifier.width(4.dp))
                Text(
                    text = "退出",
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        }
    }
}

@Composable
private fun SessionRowItem(
    session: AgentSession,
    selected: Boolean,
    pinned: Boolean = false,
    archived: Boolean = false,
    onSelect: () -> Unit,
    onRename: () -> Unit,
    onDelete: () -> Unit,
    onTogglePin: () -> Unit = {},
    onToggleArchive: () -> Unit = {},
) {
    val semantic = LocalFachuanColors.current
    var menuExpanded by remember { mutableStateOf(false) }
    val titleText = session.title.ifBlank { "未命名会话" }
    val rowDescription = buildString {
        append(titleText)
        session.scopeName?.takeIf { it.isNotBlank() }?.let { append("，").append(it) }
        if (pinned) append("，已置顶")
        if (archived) append("，已归档")
    }

    Surface(
        shape = RoundedCornerShape(10.dp),
        color = if (selected) semantic.sidebarActive else Color.Transparent,
        modifier = Modifier
            .fillMaxWidth()
            .testTag(UiTestTags.sessionRow(session.sessionId))
            .clip(RoundedCornerShape(10.dp))
            .semantics {
                contentDescription = rowDescription
                this.selected = selected
            }
            .clickable(onClick = onSelect),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(start = 12.dp, end = 4.dp, top = 8.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (pinned) {
                        Text(
                            text = "★",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.primary,
                            modifier = Modifier
                                .padding(end = 4.dp)
                                .testTag(UiTestTags.SHELL_SESSION_PINNED_MARK),
                        )
                    }
                    Text(
                        text = titleText,
                        style = MaterialTheme.typography.bodyMedium.copy(
                            fontWeight = if (selected) FontWeight.Medium else FontWeight.Normal,
                        ),
                        color = MaterialTheme.colorScheme.onSurface,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                        modifier = Modifier.weight(1f, fill = false),
                    )
                    if (archived) {
                        Text(
                            text = "已归档",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier
                                .padding(start = 6.dp)
                                .testTag(UiTestTags.SHELL_SESSION_ARCHIVED_BADGE),
                        )
                    }
                }
                session.scopeName?.takeIf { it.isNotBlank() }?.let { scopeName ->
                    Text(
                        text = scopeName,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
            Box {
                IconButton(
                    onClick = { menuExpanded = true },
                    modifier = Modifier
                        .minimumInteractiveComponentSize()
                        .size(32.dp)
                        .testTag(UiTestTags.SHELL_SESSION_MENU),
                ) {
                    Icon(
                        imageVector = FachuanIcons.MoreVert,
                        contentDescription = "会话操作",
                        modifier = Modifier.size(18.dp),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                DropdownMenu(
                    expanded = menuExpanded,
                    onDismissRequest = { menuExpanded = false },
                ) {
                    DropdownMenuItem(
                        text = { Text(if (pinned) "取消置顶" else "置顶") },
                        onClick = {
                            menuExpanded = false
                            onTogglePin()
                        },
                        modifier = Modifier.testTag(UiTestTags.SHELL_SESSION_PIN),
                    )
                    DropdownMenuItem(
                        text = { Text(if (archived) "取消归档" else "归档") },
                        onClick = {
                            menuExpanded = false
                            onToggleArchive()
                        },
                        modifier = Modifier.testTag(sessionArchiveMenuTag(archived)),
                    )
                    DropdownMenuItem(
                        text = { Text("重命名") },
                        onClick = {
                            menuExpanded = false
                            onRename()
                        },
                        modifier = Modifier.testTag(UiTestTags.SHELL_SESSION_RENAME),
                    )
                    DropdownMenuItem(
                        text = { Text("删除", color = MaterialTheme.colorScheme.error) },
                        onClick = {
                            menuExpanded = false
                            onDelete()
                        },
                        modifier = Modifier.testTag(UiTestTags.SHELL_SESSION_DELETE),
                    )
                }
            }
        }
    }
}

@Composable
private fun RenameSessionDialog(initialTitle: String, onDismiss: () -> Unit, onConfirm: (String) -> Unit) {
    val state = rememberTextFieldState(initialText = initialTitle)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("重命名会话") },
        text = {
            OutlinedTextField(
                state = state,
                label = { Text("会话标题") },
                modifier = Modifier.fillMaxWidth().testTag(UiTestTags.SHELL_RENAME_INPUT),
            )
        },
        confirmButton = {
            TextButton(
                onClick = {
                    val value = state.text.toString().trim()
                    if (value.isNotEmpty()) onConfirm(value)
                },
                modifier = Modifier.testTag(UiTestTags.SHELL_RENAME_SAVE),
            ) {
                Text("保存")
            }
        },
        dismissButton = {
            TextButton(
                onClick = onDismiss,
                modifier = Modifier.testTag(UiTestTags.SHELL_RENAME_CANCEL),
            ) { Text("取消") }
        },
    )
}

/**
 * `ui_action` 反馈条（对齐 Apple `uiActionBannerView`；R10 N-R10-01 提升到壳顶层）：
 * 收到动作亮「AI 正在操作：…」，回执后 ok（1.2s 消失）/ error（8s，右侧带「在 Web 标签打开」兜底按钮）。
 * 顶层渲染保证 `ui_copilot_open` 同帧切 Web Tab 时 running/ok 条在 Web 页顶部也可见，且 Bot 页不再重复显示。
 */
@Composable
private fun UiActionBannerBar(store: AppSessionStore) {
    val banner by store.stateSlice { it.uiActionBanner }
    val current = banner ?: return
    val isError = current.state == UiActionPolicy.BANNER_ERROR
    val colors = MaterialTheme.colorScheme
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 16.dp, vertical = 4.dp)
            .testTag(UiTestTags.BOT_UI_ACTION_BANNER)
            .semantics { liveRegion = LiveRegionMode.Polite },
        shape = RoundedCornerShape(10.dp),
        color = if (isError) colors.errorContainer else colors.secondaryContainer,
        contentColor = if (isError) colors.onErrorContainer else colors.onSecondaryContainer,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 12.dp, vertical = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Text(
                text = UiActionPolicy.uiActionBannerText(current.action, current.state),
                style = MaterialTheme.typography.labelMedium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            if (isError) {
                TextButton(
                    onClick = { store.openWebPath(current.webPath ?: "/") },
                    modifier = Modifier
                        .minimumInteractiveComponentSize()
                        .testTag(UiTestTags.BOT_UI_ACTION_OPEN_WEB),
                ) {
                    Text(
                        text = "在 Web 标签打开",
                        style = MaterialTheme.typography.labelSmall,
                        maxLines = 1,
                    )
                }
            }
        }
    }
}

/** Bot 页离线提示条（F-07）：store.offline 置位时持续可见，提供「重试」重新拉取会话/待办/水位。 */
@Composable
private fun OfflineBanner(onRetry: () -> Unit) {
    Surface(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 6.dp)
            .semantics { liveRegion = LiveRegionMode.Polite },
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.secondaryContainer,
        contentColor = MaterialTheme.colorScheme.onSecondaryContainer,
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(start = 12.dp, end = 4.dp, top = 2.dp, bottom = 2.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                text = "离线模式 · 显示缓存内容",
                style = MaterialTheme.typography.bodySmall,
                modifier = Modifier.weight(1f),
            )
            TextButton(onClick = onRetry) {
                Text("重试", style = MaterialTheme.typography.labelMedium)
            }
        }
    }
}

/**
 * 默认模型 / 思考强度 / 后端与 SettingsStore 的双向同步（F-08 / X8）：
 * - 设置 → store：账号绑定且后端列表返回后回填一次 `defaultAgentKind/defaultModel/defaultThinkingLevel`；
 * - store → 设置：用户切换后写回设置（区分 loadBackends 的自动填充，规则见 [DefaultsSync]）。
 */
@Composable
private fun ModelDefaultsSyncEffect(store: AppSessionStore) {
    val settingsStore: SettingsStore = koinInject()
    val accountId by store.stateSlice { it.accountId }
    val backends by store.stateSlice { it.backends }
    val snapshot by store.stateSlice {
        ModelSelectionSnapshot(it.selectedBackend, it.selectedModel, it.selectedThinkingLevel)
    }
    val storedDefaults: StoredDefaults? by remember(settingsStore) {
        settingsStore.flow
            .map { StoredDefaults(it.defaultAgentKind, it.defaultModel, it.defaultThinkingLevel) }
            .distinctUntilChanged()
            .map<StoredDefaults, StoredDefaults?> { it }
    }.collectAsStateWithLifecycle(initialValue = null)
    var appliedAccount by remember(store) { mutableStateOf<String?>(null) }
    var lastSnapshot by remember(store) { mutableStateOf<ModelSelectionSnapshot?>(null) }

    LaunchedEffect(accountId, backends, storedDefaults) {
        val account = accountId ?: return@LaunchedEffect
        val stored = storedDefaults ?: return@LaunchedEffect
        if (backends.isEmpty() || appliedAccount == account) return@LaunchedEffect
        appliedAccount = account
        val current = store.state.value.let {
            ModelSelectionSnapshot(it.selectedBackend, it.selectedModel, it.selectedThinkingLevel)
        }
        val apply = DefaultsSync.computeApply(stored, current, backends.map { it.kind })
        apply.backend?.let { store.selectBackend(it) }
        apply.model?.let { store.selectModel(it) }
        apply.thinkingLevel?.let { store.selectThinkingLevel(it) }
        // 回填属于程序写入而非用户选择：把基线刷新成写入后的快照，避免立刻被写回逻辑判为用户变更。
        lastSnapshot = store.state.value.let {
            ModelSelectionSnapshot(it.selectedBackend, it.selectedModel, it.selectedThinkingLevel)
        }
    }

    LaunchedEffect(accountId, snapshot, storedDefaults) {
        val account = accountId
        val stored = storedDefaults
        if (account == null || stored == null || appliedAccount != account) {
            lastSnapshot = null
            return@LaunchedEffect
        }
        val previous = lastSnapshot
        lastSnapshot = snapshot
        if (previous == null) return@LaunchedEffect
        val writeBack = DefaultsSync.computeWriteBack(previous, snapshot, stored) ?: return@LaunchedEffect
        settingsStore.update {
            it.copy(
                defaultAgentKind = writeBack.agentKind,
                defaultModel = writeBack.model,
                defaultThinkingLevel = writeBack.thinkingLevel,
            )
        }
    }
}

/** 任务中心入口 anchor（`UiTestTags.kt` 归另线所有，本线先用本地常量）。 */
internal const val SHELL_TASK_CENTER_TAG = "shell.taskCenter"

enum class ShellTab { Bot, Web }
