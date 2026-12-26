package top.xlaw.fachuan.ui.shell

import android.app.Activity
import android.content.ActivityNotFoundException
import android.content.Intent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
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
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarResult
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.adaptive.currentWindowAdaptiveInfoV2
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.webkit.WebViewCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.collectLatest
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.koin.androidx.compose.koinViewModel
import org.koin.compose.koinInject
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.debug.DebugShellHooks
import top.xlaw.fachuan.debug.DebugShellSnapshot
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.UiTestTags
import top.xlaw.fachuan.ui.bot.AdaptiveBotShell
import top.xlaw.fachuan.ui.bot.BotChatScreen
import top.xlaw.fachuan.ui.bot.isTwoPane
import top.xlaw.fachuan.ui.settings.SettingsSheet
import top.xlaw.fachuan.ui.theme.FachuanBrandMark
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import top.xlaw.fachuan.ui.web.AccessVerificationActivity
import top.xlaw.fachuan.ui.web.DownloadEnvelope
import top.xlaw.fachuan.ui.web.FachuanWebTab
import top.xlaw.fachuan.ui.web.WebTabController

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
 * - 共享顶栏在 Bot 模式左 `☰` / 右 `+`，Web 模式左 `←` 后退 / 右 `↻` 刷新，位置纹丝不动；
 * - Bot 与 Web 在同一 `Box` 内保活，160ms 透明度交叉过渡，切 Tab 不销毁 WebView。
 */
@Composable
fun ShellScreen(
    store: AppSessionStore,
    onLoggedOut: () -> Unit,
    initialWebPath: String? = null,
    onInjectIncoming: (Intent) -> Unit = {},
) {
    val shellViewModel: ShellViewModel = koinViewModel()
    val config: AppConfig = koinInject()
    val state by store.state.collectAsState()
    var selectedTab by remember { mutableStateOf(if (initialWebPath != null) ShellTab.Web else ShellTab.Bot) }
    var webVisited by remember { mutableStateOf(initialWebPath != null) }
    var currentWebPath by remember { mutableStateOf(initialWebPath ?: "/") }
    var renameTarget by remember { mutableStateOf<AgentSession?>(null) }
    var deleteTarget by remember { mutableStateOf<AgentSession?>(null) }
    var savingEnvelope by remember { mutableStateOf<DownloadEnvelope?>(null) }
    var showSettings by remember { mutableStateOf(false) }
    var scopePickerRequestNonce by remember { mutableIntStateOf(0) }
    val webController = remember { WebTabController() }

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
    val scope = rememberCoroutineScope()
    val drawerState = rememberDrawerState(initialValue = DrawerValue.Closed)
    val semantic = LocalFachuanColors.current

    val liveSnapshot = DebugShellSnapshot(
        selectedTab = if (selectedTab == ShellTab.Web) "web" else "bot",
        twoPane = twoPane,
        drawerOpen = drawerState.isOpen,
        widthDp = widthDp,
        heightDp = heightDp,
        isLandscape = widthDp > heightDp,
        webViewVersion = webViewVersion,
    )
    val latestSnapshot by rememberUpdatedState(liveSnapshot)
    val latestTwoPane by rememberUpdatedState(twoPane)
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
                scope.launch {
                    if (open && !latestTwoPane) {
                        drawerState.open()
                    } else {
                        drawerState.close()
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
            store.loadScopeOptions()
            store.refreshPending()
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

    LaunchedEffect(state.needsAccessVerification) {
        if (state.needsAccessVerification && config.webOrigin.startsWith("https://")) {
            accessVerificationLauncher.launch(AccessVerificationActivity.createIntent(context, config.webOrigin))
        }
    }

    LaunchedEffect(Unit) {
        store.refreshSessions()
        store.loadBackends()
        store.loadScopeOptions()
        store.refreshPending()
    }
    LaunchedEffect(state.draft?.key, state.draft?.revision, state.draft?.text) {
        state.draft?.let { shellViewModel.syncFromDraft(it) }
    }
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
    LaunchedEffect(state.errorMessage) {
        state.errorMessage?.let {
            snackbarHostState.showSnackbar(it)
            store.clearError()
        }
    }
    LaunchedEffect(state.statusNotice) {
        val msg = store.consumeNotice()
        if (msg != null) snackbarHostState.showSnackbar(msg)
    }
    LaunchedEffect(state.pendingWebPath) {
        val path = store.consumePendingWebPath()
        if (path != null) {
            currentWebPath = path
            webVisited = true
            selectedTab = ShellTab.Web
        }
    }
    LaunchedEffect(state.pendingTab) {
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
    LaunchedEffect(state.pendingDownload) {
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
    LaunchedEffect(state.pendingExternalUrl) {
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

    val performLogout: () -> Unit = {
        store.logout()
        onLoggedOut()
    }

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
                ) {
                    Text("删除", color = MaterialTheme.colorScheme.error)
                }
            },
            dismissButton = {
                TextButton(onClick = { deleteTarget = null }) { Text("取消") }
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
            SessionDrawerSheet(
                userName = state.user?.realName?.takeIf { it.isNotBlank() } ?: state.user?.username.orEmpty(),
                sessions = state.sessions,
                currentSessionId = state.currentSessionId,
                onSelect = { id ->
                    shellViewModel.clearDraftState(store)
                    // 先等抽屉收起动画播完，再切会话状态：切换要拆旧消息列表 + 画新内容
                    // （真机实搭 50–75ms 长帧），跟收起动画抢 UI 线程会让抽屉「抖一下直接瞬移」。
                    scope.launch {
                        if (drawerState.isOpen) runCatching { drawerState.close() }
                        store.selectSession(id)
                    }
                },
                onNewChat = {
                    shellViewModel.clearDraftState(store)
                    scope.launch {
                        if (drawerState.isOpen) runCatching { drawerState.close() }
                        store.newLocalDraft(SessionScope.chat)
                    }
                },
                onRename = { session -> renameTarget = session },
                onDelete = { session -> deleteTarget = session },
                onOpenSettings = {
                    scope.launch { runCatching { drawerState.close() } }
                    showSettings = true
                },
                onLogout = {
                    scope.launch { runCatching { drawerState.close() } }
                    performLogout()
                },
            )
        },
    ) {
        Scaffold(
            containerColor = MaterialTheme.colorScheme.background,
            contentWindowInsets = WindowInsets(0, 0, 0, 0),
            snackbarHost = { SnackbarHost(snackbarHostState) },
        ) { innerPadding ->
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPadding),
            ) {
                // ── 统一超紧凑顶栏（单行居中 [ Bot | Web ] 分段胶囊，与 macOS 同构） ──
                UnifiedTopBar(
                    selectedTab = selectedTab,
                    showMenuButton = !twoPane,
                    canWebGoBack = webController.canGoBack,
                    onSelectTab = { next ->
                        if (next == ShellTab.Web) webVisited = true
                        selectedTab = next
                    },
                    onOpenDrawer = { scope.launch { drawerState.open() } },
                    onNewChat = {
                        shellViewModel.clearDraftState(store)
                        store.newLocalDraft(SessionScope.chat)
                    },
                    onWebGoBack = { webController.goBack() },
                    onWebReload = { webController.reload() },
                )
                HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

                // ── 主画布：Bot 与 Web 同 Box 保活，160ms 交叉淡入淡出 ──
                Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
                    val webAlpha by animateFloatAsState(
                        targetValue = if (selectedTab == ShellTab.Web) 1f else 0f,
                        animationSpec = tween(durationMillis = 160),
                        label = "webTabAlpha",
                    )

                    if (selectedTab == ShellTab.Bot) {
                        BotTabContent(
                            store = store,
                            shellViewModel = shellViewModel,
                            onRename = { renameTarget = it },
                            onDelete = { deleteTarget = it },
                            onLogout = performLogout,
                            onOpenSettings = { showSettings = true },
                            scopePickerRequestNonce = scopePickerRequestNonce,
                            widthSizeClass = adaptiveInfo.windowSizeClass,
                            heightSizeClass = adaptiveInfo.windowSizeClass,
                        )
                    }
                    if (webVisited) {
                        WebTabContent(
                            store = store,
                            config = config,
                            path = currentWebPath,
                            visible = selectedTab == ShellTab.Web,
                            alpha = webAlpha,
                            webController = webController,
                            onOpenExternal = { url -> store.openExternal(url) },
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun UnifiedTopBar(
    selectedTab: ShellTab,
    showMenuButton: Boolean,
    canWebGoBack: Boolean,
    onSelectTab: (ShellTab) -> Unit,
    onOpenDrawer: () -> Unit,
    onNewChat: () -> Unit,
    onWebGoBack: () -> Unit,
    onWebReload: () -> Unit,
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.background)
            .statusBarsPadding()
            .height(52.dp)
            .padding(horizontal = 8.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        // 左侧操作位（固定 44dp 宽度保证中间分段胶囊严格居中）
        Box(modifier = Modifier.size(44.dp), contentAlignment = Alignment.Center) {
            when (selectedTab) {
                ShellTab.Bot -> if (showMenuButton) {
                    IconButton(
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
                }

                ShellTab.Web -> IconButton(
                    onClick = onWebGoBack,
                    enabled = canWebGoBack,
                    modifier = Modifier.testTag(UiTestTags.SHELL_WEB_BACK),
                ) {
                    Icon(
                        imageVector = FachuanIcons.ArrowBack,
                        contentDescription = "网页后退",
                        modifier = Modifier.size(20.dp),
                        tint = if (canWebGoBack) {
                            MaterialTheme.colorScheme.onSurface
                        } else {
                            MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.35f)
                        },
                    )
                }
            }
        }

        // 居中 [ Bot | Web ] 分段胶囊
        Box(modifier = Modifier.weight(1f), contentAlignment = Alignment.Center) {
            ModeSegmentedPill(selectedTab = selectedTab, onSelectTab = onSelectTab)
        }

        // 右侧操作位（固定 44dp 宽度）
        Box(modifier = Modifier.size(44.dp), contentAlignment = Alignment.Center) {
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

/** 顶部极简分段切换器（对齐 macOS `.segmented`：冷灰轨道 + 纯白浮起滑块）。 */
@Composable
private fun ModeSegmentedPill(selectedTab: ShellTab, onSelectTab: (ShellTab) -> Unit) {
    val semantic = LocalFachuanColors.current
    Surface(
        shape = RoundedCornerShape(10.dp),
        color = MaterialTheme.colorScheme.surfaceContainer,
        border = BorderStroke(0.75.dp, semantic.border),
    ) {
        Row(
            modifier = Modifier.padding(3.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(2.dp),
        ) {
            SegmentButton(
                label = "Bot",
                selected = selectedTab == ShellTab.Bot,
                onClick = { onSelectTab(ShellTab.Bot) },
                modifier = Modifier.testTag(UiTestTags.SHELL_TAB_BOT),
            )
            SegmentButton(
                label = "Web",
                selected = selectedTab == ShellTab.Web,
                onClick = { onSelectTab(ShellTab.Web) },
                modifier = Modifier.testTag(UiTestTags.SHELL_TAB_WEB),
            )
        }
    }
}

@Composable
private fun SegmentButton(label: String, selected: Boolean, onClick: () -> Unit, modifier: Modifier = Modifier) {
    Surface(
        shape = RoundedCornerShape(7.dp),
        color = if (selected) MaterialTheme.colorScheme.surfaceContainerLowest else Color.Transparent,
        shadowElevation = if (selected) 1.dp else 0.dp,
        modifier = modifier
            .clip(RoundedCornerShape(7.dp))
            .clickable(onClick = onClick),
    ) {
        Box(
            modifier = Modifier.width(68.dp).height(28.dp),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelMedium.copy(
                    fontWeight = if (selected) FontWeight.SemiBold else FontWeight.Normal,
                ),
                color = if (selected) {
                    MaterialTheme.colorScheme.onSurface
                } else {
                    MaterialTheme.colorScheme.onSurfaceVariant
                },
            )
        }
    }
}

@Composable
private fun BotTabContent(
    store: AppSessionStore,
    shellViewModel: ShellViewModel,
    onRename: (AgentSession) -> Unit,
    onDelete: (AgentSession) -> Unit,
    onLogout: () -> Unit,
    onOpenSettings: () -> Unit,
    scopePickerRequestNonce: Int,
    widthSizeClass: androidx.window.core.layout.WindowSizeClass,
    heightSizeClass: androidx.window.core.layout.WindowSizeClass,
) {
    val state by store.state.collectAsState()
    val currentSession: AgentSession? = state.sessions.firstOrNull { it.sessionId == state.currentSessionId }
    val scope = state.scope
    val semantic = LocalFachuanColors.current

    AdaptiveBotShell(
        widthSizeClass = widthSizeClass,
        heightSizeClass = heightSizeClass,
        drawer = {
            Row(modifier = Modifier.fillMaxWidth(0.32f).fillMaxHeight()) {
                SessionDrawerContent(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight()
                        .background(semantic.sidebar),
                    userName = state.user?.realName?.takeIf { it.isNotBlank() } ?: state.user?.username.orEmpty(),
                    sessions = state.sessions,
                    currentSessionId = state.currentSessionId,
                    onSelect = { id ->
                        shellViewModel.clearDraftState(store)
                        store.selectSession(id)
                    },
                    onNewChat = {
                        shellViewModel.clearDraftState(store)
                        store.newLocalDraft(SessionScope.chat)
                    },
                    onRename = onRename,
                    onDelete = onDelete,
                    onOpenSettings = onOpenSettings,
                    onLogout = onLogout,
                )
                Box(
                    modifier = Modifier
                        .fillMaxHeight()
                        .background(semantic.border)
                        .padding(horizontal = 0.5.dp),
                )
            }
        },
        content = {
            BotChatScreen(
                session = currentSession,
                sessionScope = scope,
                messages = state.messages,
                approvals = state.approvals,
                questions = state.questions,
                streaming = state.streaming,
                errorMessage = state.errorMessage,
                contextUsage = state.contextUsage,
                isCompacting = state.isCompacting,
                onCompact = { store.compactContext() },
                inputState = shellViewModel.input,
                selectedAgents = emptyList(),
                backends = state.backends,
                selectedBackend = state.selectedBackend,
                selectedModel = state.selectedModel,
                selectedThinkingLevel = state.selectedThinkingLevel,
                onSend = {
                    shellViewModel.flushToDraft { text ->
                        store.editDraft { it.copy(text = text) }
                    }
                    if (store.send()) {
                        shellViewModel.resetInput()
                    }
                },
                onStop = { store.stop() },
                onApprove = { approval, approved ->
                    if (!appDebugBridge.interceptMockApproval(store, approval.approvalId, approved)) {
                        store.decideApproval(approval.approvalId, approved)
                    }
                },
                onAnswerQuestion = { question, answers, skipped ->
                    if (!appDebugBridge.interceptMockQuestion(store, question.questionId, skipped)) {
                        store.answerQuestion(question.questionId, answers, skipped)
                    }
                },
                onSkipQuestion = { question ->
                    if (!appDebugBridge.interceptMockQuestion(store, question.questionId, skipped = true)) {
                        store.answerQuestion(question.questionId, emptyList(), skipped = true)
                    }
                },
                onBackendSelected = { kind -> store.selectBackend(kind) },
                onModelSelected = { model -> store.selectModel(model) },
                onThinkingLevelSelected = { level -> store.selectThinkingLevel(level) },
                attachments = state.draft?.attachments.orEmpty(),
                onAttachFile = { store.attachFile(it) },
                onRemoveAttachment = { store.removeAttachment(it) },
                onAttachmentRejected = { store.showNotice(it) },
                scopeOptions = state.scopeOptions,
                onSelectScope = { nextScope ->
                    shellViewModel.clearDraftState(store)
                    store.newLocalDraft(nextScope)
                },
                onQuickPrompt = { prompt ->
                    store.editDraft { it.copy(text = prompt) }
                },
                loadingHistory = state.loadingHistory,
                hasMoreHistory = state.hasMoreHistory,
                loadingMoreHistory = state.loadingMoreHistory,
                onLoadMoreHistory = { store.loadMoreHistory() },
                onRateMessage = { mid, rating -> store.rateMessage(mid, rating) },
                onRefreshPending = { store.refreshPending() },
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
    alpha: Float,
    webController: WebTabController,
    onOpenExternal: (String) -> Unit,
) {
    val state by store.state.collectAsState()
    val webBase = config.webBaseUrl
    val initialUrl = if (path.startsWith("/") && !path.startsWith("//")) webBase.trimEnd('/') + path else webBase
    val apiBase = config.webApiBaseUrl
    val origins = remember(webBase) { setOf(webBase.toUri().let { "${it.scheme}://${it.authority}" }) }
    val tokenVersion = state.tokenVersion
    val access = remember(tokenVersion) { store.currentAccessToken() }
    val refresh = remember(tokenVersion) { store.currentRefreshToken() }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .navigationBarsPadding()
            .alpha(alpha)
            .testTag(UiTestTags.WEB_CONTAINER),
    ) {
        FachuanWebTab(
            webUrl = initialUrl,
            apiBaseUrl = apiBase,
            allowedOrigins = origins,
            accessToken = access,
            refreshToken = refresh,
            onTokenUpdate = { a, r -> store.onWebTokenUpdate(a, r) },
            onLogout = { store.onWebLogout() },
            onRefreshRequest = { id -> store.onWebRefreshRequest(id) },
            onDownloadReady = { envelope -> store.onWebDownload(envelope) },
            onOpenExternal = onOpenExternal,
            onAccessVerificationRequired = { store.requestAccessVerification() },
            refreshResults = store.webRefreshEvents,
            visible = visible,
            webController = webController,
            modifier = Modifier.fillMaxSize(),
        )
    }
}

@Composable
private fun SessionDrawerSheet(
    userName: String,
    sessions: List<AgentSession>,
    currentSessionId: String?,
    onSelect: (String) -> Unit,
    onNewChat: () -> Unit,
    onRename: (AgentSession) -> Unit,
    onDelete: (AgentSession) -> Unit,
    onOpenSettings: () -> Unit,
    onLogout: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    ModalDrawerSheet(
        drawerContainerColor = semantic.sidebar,
        modifier = Modifier.testTag(UiTestTags.SHELL_DRAWER_SHEET),
    ) {
        SessionDrawerContent(
            modifier = Modifier.fillMaxSize(),
            userName = userName,
            sessions = sessions,
            currentSessionId = currentSessionId,
            onSelect = onSelect,
            onNewChat = onNewChat,
            onRename = onRename,
            onDelete = onDelete,
            onOpenSettings = onOpenSettings,
            onLogout = onLogout,
        )
    }
}

@Composable
private fun SessionDrawerContent(
    modifier: Modifier,
    userName: String,
    sessions: List<AgentSession>,
    currentSessionId: String?,
    onSelect: (String) -> Unit,
    onNewChat: () -> Unit,
    onRename: (AgentSession) -> Unit,
    onDelete: (AgentSession) -> Unit,
    onOpenSettings: () -> Unit,
    onLogout: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    Column(
        modifier = modifier.padding(horizontal = 12.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(horizontal = 4.dp, vertical = 4.dp),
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
            IconButton(
                onClick = onNewChat,
                modifier = Modifier.size(36.dp).testTag(UiTestTags.SHELL_DRAWER_NEW_CHAT),
            ) {
                Icon(
                    imageVector = FachuanIcons.NewChat,
                    contentDescription = "新对话",
                    modifier = Modifier.size(20.dp),
                    tint = MaterialTheme.colorScheme.onSurface,
                )
            }
        }
        HorizontalDivider(color = semantic.border, thickness = 0.75.dp)

        LazyColumn(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            items(sessions, key = { it.sessionId }) { session ->
                SessionRowItem(
                    session = session,
                    selected = session.sessionId == currentSessionId,
                    onSelect = { onSelect(session.sessionId) },
                    onRename = { onRename(session) },
                    onDelete = { onDelete(session) },
                )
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
    onSelect: () -> Unit,
    onRename: () -> Unit,
    onDelete: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    var menuExpanded by remember { mutableStateOf(false) }

    Surface(
        shape = RoundedCornerShape(10.dp),
        color = if (selected) semantic.sidebarActive else Color.Transparent,
        modifier = Modifier
            .fillMaxWidth()
            .testTag(UiTestTags.sessionRow(session.sessionId))
            .clip(RoundedCornerShape(10.dp))
            .clickable(onClick = onSelect),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(start = 12.dp, end = 4.dp, top = 8.dp, bottom = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Column(modifier = Modifier.weight(1f)) {
                Text(
                    text = session.title.ifBlank { "未命名会话" },
                    style = MaterialTheme.typography.bodyMedium.copy(
                        fontWeight = if (selected) FontWeight.Medium else FontWeight.Normal,
                    ),
                    color = MaterialTheme.colorScheme.onSurface,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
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
                    modifier = Modifier.size(32.dp),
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
                        text = { Text("重命名") },
                        onClick = {
                            menuExpanded = false
                            onRename()
                        },
                    )
                    DropdownMenuItem(
                        text = { Text("删除", color = MaterialTheme.colorScheme.error) },
                        onClick = {
                            menuExpanded = false
                            onDelete()
                        },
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
                modifier = Modifier.fillMaxWidth(),
            )
        },
        confirmButton = {
            TextButton(
                onClick = {
                    val value = state.text.toString().trim()
                    if (value.isNotEmpty()) onConfirm(value)
                },
            ) {
                Text("保存")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text("取消") }
        },
    )
}

enum class ShellTab { Bot, Web }
