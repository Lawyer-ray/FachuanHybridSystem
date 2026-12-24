package top.xlaw.fachuan.ui.shell

import android.content.Intent
import android.net.Uri
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.NavigationDrawerItem
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.adaptive.currentWindowAdaptiveInfoV2
import androidx.compose.material3.adaptive.navigationsuite.NavigationSuiteScaffold
import androidx.compose.material3.adaptive.navigationsuite.NavigationSuiteScaffoldDefaults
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
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.core.net.toUri
import kotlinx.coroutines.launch
import org.koin.androidx.compose.koinViewModel
import top.xlaw.fachuan.core.model.AgentSession
import top.xlaw.fachuan.core.model.PendingApproval
import top.xlaw.fachuan.core.model.PendingQuestion
import top.xlaw.fachuan.core.model.QuestionAnswerItem
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.bot.AdaptiveBotShell
import top.xlaw.fachuan.ui.bot.BotChatScreen
import top.xlaw.fachuan.ui.web.DownloadEnvelope
import top.xlaw.fachuan.ui.web.FachuanWebTab

/** 启动占位（等待会话恢复完成）。 */
@Composable
fun SplashScreen() {
    Scaffold { padding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
            contentAlignment = Alignment.Center,
        ) {
            Column(
                verticalArrangement = Arrangement.spacedBy(12.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                CircularProgressIndicator()
                Text(text = "正在恢复会话…", style = MaterialTheme.typography.bodySmall)
            }
        }
    }
}

/**
 * 主壳（Phase 1）：`NavigationSuiteScaffold` 承载 Bot / Web 两个 Tab，
 * 断点用 V2 `currentWindowAdaptiveInfoV2()`；Expanded+ 且高 ≥ Medium 时 Bot 用双栏（会话列表 + 对话）。
 *
 * Web Tab 接入双通道桥（`FachuanWebTab`）；Bot Tab 接 `BotChatScreen` + 草稿 `TextFieldState`。
 */
@Composable
fun ShellScreen(store: AppSessionStore, onLoggedOut: () -> Unit, initialWebPath: String? = null) {
    val shellViewModel: ShellViewModel = koinViewModel()
    val state by store.state.collectAsState()
    var selectedTab by remember { mutableStateOf(if (initialWebPath != null) ShellTab.Web else ShellTab.Bot) }
    val adaptiveInfo = currentWindowAdaptiveInfoV2()
    val context = LocalContext.current
    val snackbarHostState = remember { SnackbarHostState() }
    val scope = rememberCoroutineScope()
    val drawerState = rememberDrawerState(initialValue = DrawerValue.Closed)

    LaunchedEffect(Unit) {
        store.refreshSessions()
        store.loadBackends()
        store.refreshPending()
    }
    LaunchedEffect(state.draft?.revision, state.draft?.text) {
        state.draft?.let { shellViewModel.syncFromDraft(it.text, it.revision) }
    }
    LaunchedEffect(state.errorMessage) {
        state.errorMessage?.let { snackbarHostState.showSnackbar(it) }
    }
    LaunchedEffect(state.pendingExternalUrl) {
        val url = store.consumeExternalUrl()
        if (url != null) {
            runCatching {
                context.startActivity(Intent(Intent.ACTION_VIEW, url.toUri()))
            }
        }
    }

    fun openWeb(path: String = "/") {
        selectedTab = ShellTab.Web
    }

    ModalNavigationDrawer(
        drawerState = drawerState,
        drawerContent = {
            SessionDrawerSheet(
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
                onRename = { session -> store.renameSession(session.sessionId, session.title) },
                onDelete = { session -> store.deleteSession(session.sessionId) },
                onLogout = {
                    store.logout()
                    onLoggedOut()
                },
            )
        },
    ) {
        Scaffold(snackbarHost = { SnackbarHost(snackbarHostState) }) { padding ->
            NavigationSuiteScaffold(
                modifier = Modifier.padding(padding),
                navigationSuiteItems = {
                    item(
                        selected = selectedTab == ShellTab.Bot,
                        onClick = { selectedTab = ShellTab.Bot },
                        icon = { Text("B") },
                        label = { Text("Bot") },
                    )
                    item(
                        selected = selectedTab == ShellTab.Web,
                        onClick = { selectedTab = ShellTab.Web },
                        icon = { Text("W") },
                        label = { Text("Web") },
                    )
                },
                layoutType = NavigationSuiteScaffoldDefaults.navigationSuiteType(adaptiveInfo),
            ) {
                when (selectedTab) {
                    ShellTab.Bot -> BotTabContent(
                        store = store,
                        shellViewModel = shellViewModel,
                        onOpenDrawer = { scope.launch { drawerState.open() } },
                        widthSizeClass = adaptiveInfo.windowSizeClass,
                        heightSizeClass = adaptiveInfo.windowSizeClass,
                    )

                    ShellTab.Web -> WebTabContent(
                        store = store,
                        apiBaseUrl = null,
                        path = initialWebPath ?: "/",
                        onOpenExternal = { url -> store.openExternal(url) },
                    )
                }
            }
        }
    }
}

@Composable
private fun BotTabContent(
    store: AppSessionStore,
    shellViewModel: ShellViewModel,
    onOpenDrawer: () -> Unit,
    widthSizeClass: androidx.window.core.layout.WindowSizeClass,
    heightSizeClass: androidx.window.core.layout.WindowSizeClass,
) {
    val state by store.state.collectAsState()
    val currentSession: AgentSession? = state.sessions.firstOrNull { it.sessionId == state.currentSessionId }
    val scope = state.scope

    AdaptiveBotShell(
        widthSizeClass = widthSizeClass,
        heightSizeClass = heightSizeClass,
        drawer = {
            SessionDrawerContent(
                modifier = Modifier.fillMaxWidth(0.32f).fillMaxHeight(),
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
                onRename = { session -> store.renameSession(session.sessionId, session.title) },
                onDelete = { session -> store.deleteSession(session.sessionId) },
                onLogout = { store.logout() },
            )
        },
        content = {
            Column(modifier = Modifier.fillMaxSize()) {
                Row(
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    OutlinedButton(onClick = onOpenDrawer) { Text("会话") }
                    TextButton(onClick = { store.refreshPending() }) { Text("刷新待办") }
                }
                if (scope.kind != SessionScope.Kind.Chat) {
                    Text(
                        text = "当前业务：${scope.title}（${scope.kind.wire} #${scope.refId ?: 0}）",
                        style = MaterialTheme.typography.labelSmall,
                        modifier = Modifier.padding(horizontal = 16.dp),
                    )
                }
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
                        store.send()
                        shellViewModel.resetInput()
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
                    modifier = Modifier.weight(1f),
                )
            }
        },
    )
}

@Composable
private fun WebTabContent(store: AppSessionStore, apiBaseUrl: String?, path: String, onOpenExternal: (String) -> Unit) {
    val state by store.state.collectAsState()
    val config = top.xlaw.fachuan.data.AppConfig.fromBuildConfig()
    val webBase = config.webBaseUrl
    val initialUrl = if (path.startsWith("/") && !path.startsWith("//")) webBase.trimEnd('/') + path else webBase
    val apiBase = apiBaseUrl ?: config.apiBaseUrl
    val origins = remember(webBase) { setOf(webBase.toUri().let { "${it.scheme}://${it.authority}" }) }

    LaunchedEffect(state.webRefreshResult) {
        // 刷新结果由 Web Tab 的 FachuanWebTab 内部 evaluateJavascript 回填；
        // WebRefreshResult 在这里消费用于提示（具体回填在 FachuanWebTab 内通过 onRefreshRequest + auth 同步）。
        store.consumeWebRefreshResult()
    }

    FachuanWebTab(
        webUrl = initialUrl,
        apiBaseUrl = apiBase,
        allowedOrigins = origins,
        accessToken = store.currentAccessToken(),
        refreshToken = store.currentRefreshToken(),
        onTokenUpdate = { access, refresh -> store.onWebTokenUpdate(access, refresh) },
        onLogout = { store.onWebLogout() },
        onRefreshRequest = { id -> store.onWebRefreshRequest(id) },
        onDownloadReady = { envelope: DownloadEnvelope -> store.onWebDownload(envelope) },
        onOpenExternal = onOpenExternal,
        modifier = Modifier.fillMaxSize(),
    )
}

@Composable
private fun SessionDrawerSheet(
    sessions: List<AgentSession>,
    currentSessionId: String?,
    onSelect: (String) -> Unit,
    onNewChat: () -> Unit,
    onRename: (AgentSession) -> Unit,
    onDelete: (AgentSession) -> Unit,
    onLogout: () -> Unit,
) {
    ModalDrawerSheet {
        SessionDrawerContent(
            modifier = Modifier.fillMaxWidth(),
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
    sessions: List<AgentSession>,
    currentSessionId: String?,
    onSelect: (String) -> Unit,
    onNewChat: () -> Unit,
    onRename: (AgentSession) -> Unit,
    onDelete: (AgentSession) -> Unit,
    onLogout: () -> Unit,
) {
    Column(modifier = modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(text = "会话", style = MaterialTheme.typography.titleMedium)
            OutlinedButton(onClick = onNewChat) { Text("新对话") }
        }
        HorizontalDivider()
        LazyColumn(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            items(sessions, key = { it.sessionId }) { session ->
                NavigationDrawerItem(
                    label = { Text(session.title.ifBlank { "未命名会话" }) },
                    selected = session.sessionId == currentSessionId,
                    onClick = { onSelect(session.sessionId) },
                )
                Row(modifier = Modifier.fillMaxWidth().padding(start = 12.dp)) {
                    TextButton(onClick = { onRename(session) }) { Text("重命名") }
                    TextButton(onClick = { onDelete(session) }) { Text("删除") }
                }
            }
        }
        HorizontalDivider()
        TextButton(onClick = onLogout, modifier = Modifier.fillMaxWidth()) { Text("退出登录") }
    }
}

enum class ShellTab { Bot, Web }
