package top.xlaw.fachuan.ui.shell

import android.content.ActivityNotFoundException
import android.content.Intent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.browser.customtabs.CustomTabsIntent
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.isImeVisible
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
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
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.adaptive.currentWindowAdaptiveInfoV2
import androidx.compose.material3.adaptive.navigationsuite.NavigationSuiteDefaults
import androidx.compose.material3.adaptive.navigationsuite.NavigationSuiteScaffold
import androidx.compose.material3.adaptive.navigationsuite.NavigationSuiteScaffoldDefaults
import androidx.compose.material3.adaptive.navigationsuite.NavigationSuiteType
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.koin.androidx.compose.koinViewModel
import org.koin.compose.koinInject
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.data.AppConfig
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.bot.AdaptiveBotShell
import top.xlaw.fachuan.ui.bot.BotChatScreen
import top.xlaw.fachuan.ui.bot.isTwoPane
import top.xlaw.fachuan.ui.theme.FachuanBrandMark
import top.xlaw.fachuan.ui.theme.FachuanIcons
import top.xlaw.fachuan.ui.theme.LocalFachuanColors
import top.xlaw.fachuan.ui.web.DownloadEnvelope
import top.xlaw.fachuan.ui.web.FachuanWebTab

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
                FachuanBrandMark(size = 52.dp)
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
 * 主壳：`NavigationSuiteScaffold` 承载 Bot / Web 两个 Tab（矢量图标 + 键盘弹起自动收起底部栏 + WebView 保活）。
 *
 * - 断点用 V2 `currentWindowAdaptiveInfoV2()`；Expanded+ 且高 ≥ Medium 时 Bot 用双栏；
 * - Web Tab 传与 Web 入口同源的 `config.webApiBaseUrl`（CONTRACT §5.1），并透传 `webRefreshEvents`；
 * - 下载经 SAF `CreateDocument` 真正写盘；外链走 Custom Tabs；重命名/删除走确认弹窗。
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ShellScreen(store: AppSessionStore, onLoggedOut: () -> Unit, initialWebPath: String? = null) {
    val shellViewModel: ShellViewModel = koinViewModel()
    val config: AppConfig = koinInject()
    val state by store.state.collectAsState()
    var selectedTab by remember { mutableStateOf(if (initialWebPath != null) ShellTab.Web else ShellTab.Bot) }
    var webVisited by remember { mutableStateOf(initialWebPath != null) }
    var currentWebPath by remember { mutableStateOf(initialWebPath ?: "/") }
    var renameTarget by remember { mutableStateOf<AgentSession?>(null) }
    var deleteTarget by remember { mutableStateOf<AgentSession?>(null) }
    var savingEnvelope by remember { mutableStateOf<DownloadEnvelope?>(null) }

    val adaptiveInfo = currentWindowAdaptiveInfoV2()
    val twoPane = isTwoPane(adaptiveInfo.windowSizeClass, adaptiveInfo.windowSizeClass)
    val imeVisible = WindowInsets.isImeVisible
    val context = LocalContext.current
    val snackbarHostState = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val drawerState = rememberDrawerState(initialValue = DrawerValue.Closed)
    val semantic = LocalFachuanColors.current

    // SAF 落盘启动器（nativeDownload / DownloadListener 统一走这里写文件）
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

    LaunchedEffect(Unit) {
        store.refreshSessions()
        store.loadBackends()
        store.loadScopeOptions()
        store.refreshPending()
    }
    LaunchedEffect(state.draft?.revision, state.draft?.text) {
        state.draft?.let { shellViewModel.syncFromDraft(it.text, it.revision) }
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
                runCatching {
                    context.startActivity(Intent(Intent.ACTION_VIEW, uri).addCategory(Intent.CATEGORY_BROWSABLE))
                }.getOrNull()
            }
        }
    }

    val defaultLayoutType = NavigationSuiteScaffoldDefaults.navigationSuiteType(adaptiveInfo)
    // 手机竖屏弹出软键盘时隐藏底部导航栏，避免输入栏与键盘之间出现多余空白
    val layoutType = if (imeVisible && defaultLayoutType == NavigationSuiteType.NavigationBar) {
        NavigationSuiteType.None
    } else {
        defaultLayoutType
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
                    store.selectSession(id)
                    scope.launch { drawerState.close() }
                },
                onNewChat = {
                    shellViewModel.clearDraftState(store)
                    store.newLocalDraft(SessionScope.chat)
                    scope.launch { drawerState.close() }
                },
                onRename = { session -> renameTarget = session },
                onDelete = { session -> deleteTarget = session },
                onLogout = {
                    scope.launch { drawerState.close() }
                    performLogout()
                },
            )
        },
    ) {
        NavigationSuiteScaffold(
            navigationSuiteColors = NavigationSuiteDefaults.colors(
                navigationBarContainerColor = MaterialTheme.colorScheme.surfaceContainerLowest,
                navigationRailContainerColor = semantic.sidebar,
            ),
            navigationSuiteItems = {
                item(
                    selected = selectedTab == ShellTab.Bot,
                    onClick = { selectedTab = ShellTab.Bot },
                    icon = {
                        Icon(
                            imageVector = FachuanIcons.BotChat,
                            contentDescription = "Bot",
                            modifier = Modifier.size(22.dp),
                        )
                    },
                    label = { Text("Bot") },
                )
                item(
                    selected = selectedTab == ShellTab.Web,
                    onClick = {
                        webVisited = true
                        selectedTab = ShellTab.Web
                    },
                    icon = {
                        Icon(
                            imageVector = FachuanIcons.WebGlobe,
                            contentDescription = "Web",
                            modifier = Modifier.size(22.dp),
                        )
                    },
                    label = { Text("Web") },
                )
            },
            layoutType = layoutType,
            containerColor = MaterialTheme.colorScheme.background,
        ) {
            Scaffold(
                containerColor = MaterialTheme.colorScheme.background,
                contentWindowInsets = WindowInsets(0, 0, 0, 0),
                snackbarHost = { SnackbarHost(snackbarHostState) },
            ) { innerPadding ->
                Box(modifier = Modifier.fillMaxSize().padding(innerPadding)) {
                    // Bot 与 Web 同在 Box 内保活，切 Tab 不销毁 WebView（CONTRACT §1）
                    if (selectedTab == ShellTab.Bot) {
                        BotTabContent(
                            store = store,
                            shellViewModel = shellViewModel,
                            twoPane = twoPane,
                            onOpenDrawer = { scope.launch { drawerState.open() } },
                            onRename = { renameTarget = it },
                            onDelete = { deleteTarget = it },
                            onLogout = performLogout,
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
                            onOpenExternal = { url -> store.openExternal(url) },
                        )
                    }
                }
            }
        }
    }
}

@Composable
private fun BotTabContent(
    store: AppSessionStore,
    shellViewModel: ShellViewModel,
    twoPane: Boolean,
    onOpenDrawer: () -> Unit,
    onRename: (AgentSession) -> Unit,
    onDelete: (AgentSession) -> Unit,
    onLogout: () -> Unit,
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
                        .background(semantic.sidebar)
                        .statusBarsPadding(),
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
                    // 仅校验通过并真正提交后才清空输入框，校验失败保留草稿（CONTRACT §2.4）
                    if (store.send()) {
                        shellViewModel.resetInput()
                    }
                },
                onStop = { store.stop() },
                onApprove = { approval, approved -> store.decideApproval(approval.approvalId, approved) },
                onAnswerQuestion = { question, answers, skipped ->
                    store.answerQuestion(question.questionId, answers, skipped)
                },
                onSkipQuestion = { question ->
                    store.answerQuestion(question.questionId, emptyList(), skipped = true)
                },
                onBackendSelected = { kind -> store.selectBackend(kind) },
                onModelSelected = { model -> store.selectModel(model) },
                onThinkingLevelSelected = { level -> store.selectThinkingLevel(level) },
                showMenuButton = !twoPane,
                onOpenDrawer = onOpenDrawer,
                onNewChat = {
                    shellViewModel.clearDraftState(store)
                    store.newLocalDraft(SessionScope.chat)
                },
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
                hasMoreHistory = state.hasMoreHistory,
                loadingMoreHistory = state.loadingMoreHistory,
                onLoadMoreHistory = { store.loadMoreHistory() },
                onRateMessage = { mid, rating -> store.rateMessage(mid, rating) },
                onRefreshPending = { store.refreshPending() },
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
    onOpenExternal: (String) -> Unit,
) {
    val state by store.state.collectAsState()
    val webBase = config.webBaseUrl
    val initialUrl = if (path.startsWith("/") && !path.startsWith("//")) webBase.trimEnd('/') + path else webBase
    // 必须传与 Web 入口同源的 API 地址（Debug 经 5090 Vite proxy，CONTRACT §5.1）
    val apiBase = config.webApiBaseUrl
    val origins = remember(webBase) { setOf(webBase.toUri().let { "${it.scheme}://${it.authority}" }) }
    val tokenVersion = state.tokenVersion
    val access = remember(tokenVersion) { store.currentAccessToken() }
    val refresh = remember(tokenVersion) { store.currentRefreshToken() }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .statusBarsPadding()
            .alpha(if (visible) 1f else 0f),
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
            refreshResults = store.webRefreshEvents,
            visible = visible,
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
    onLogout: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    ModalDrawerSheet(
        drawerContainerColor = semantic.sidebar,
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
    onLogout: () -> Unit,
) {
    val semantic = LocalFachuanColors.current
    Column(
        modifier = modifier.padding(horizontal = 12.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // 抽屉顶栏：品牌 + 新对话按钮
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
            IconButton(onClick = onNewChat, modifier = Modifier.size(36.dp)) {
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

        // 底部账号与退出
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
            TextButton(onClick = onLogout) {
                Icon(
                    imageVector = FachuanIcons.Logout,
                    contentDescription = null,
                    modifier = Modifier.size(16.dp),
                    tint = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Text(
                    text = " 退出",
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
        color = if (selected) semantic.sidebarActive else androidx.compose.ui.graphics.Color.Transparent,
        modifier = Modifier
            .fillMaxWidth()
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
