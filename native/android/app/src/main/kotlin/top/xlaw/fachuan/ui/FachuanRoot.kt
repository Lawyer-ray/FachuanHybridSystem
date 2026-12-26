package top.xlaw.fachuan.ui

import android.content.Intent
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.ExperimentalComposeUiApi
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.testTagsAsResourceId
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.viewmodel.navigation3.rememberViewModelStoreNavEntryDecorator
import androidx.navigation3.runtime.NavKey
import androidx.navigation3.runtime.entryProvider
import androidx.navigation3.runtime.rememberNavBackStack
import androidx.navigation3.runtime.rememberSaveableStateHolderNavEntryDecorator
import androidx.navigation3.ui.NavDisplay
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.koin.compose.koinInject
import top.xlaw.fachuan.IncomingIntent
import top.xlaw.fachuan.core.model.AppearanceMode
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.data.settings.AppSettings
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.share.ShareIntake
import top.xlaw.fachuan.sms.CourtSmsScheduler
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.store.IncomingRouter
import top.xlaw.fachuan.store.SessionScopeAction
import top.xlaw.fachuan.ui.auth.LoginScreen
import top.xlaw.fachuan.ui.shell.ShellScreen
import top.xlaw.fachuan.ui.theme.FachuanTheme
import java.util.UUID

/**
 * 根导航：恢复会话 → Login / Shell（Nav3 + SaveableStateHolder + ViewModelStore 两个 decorator）。
 *
 * 入站事件（深链 / 通知点击 / 分享）由 [incoming] 传入，登录后按路由执行：
 * - 通知点击等待会话列表加载完成后做账号 + 会话归属校验；
 * - 深链 `fachuan://web/...` 切到 Web Tab 并加载站内路径（不走外部浏览器）；
 * - 分享入站读取 `shareUris`（IO 线程校验扩展名与 20MB 上限）并附加到本地草稿。
 */
@OptIn(ExperimentalComposeUiApi::class)
@Composable
fun FachuanRoot(
    incoming: MutableState<IncomingIntent?> = remember { mutableStateOf(null) },
    onInjectIncoming: (Intent) -> Unit = {},
) {
    // 外观覆盖（跟随系统/浅色/深色）在根层读一次，传给主题与 WebView 共用。
    val settingsStore: SettingsStore = koinInject()
    val settings by settingsStore.flow.collectAsState(initial = AppSettings())
    val systemDark = isSystemInDarkTheme()
    val darkTheme = AppearanceMode.from(settings.appearance).isDark(systemDark)
    FachuanTheme(darkTheme = darkTheme) {
        val store: AppSessionStore = koinInject()
        val state by store.state.collectAsState()
        val context = LocalContext.current
        var restoring by remember { mutableStateOf(true) }
        val backStack = rememberNavBackStack(LoginRoute)

        LaunchedEffect(Unit) {
            val restored = store.restoreSession()
            if (restored) {
                backStack.clear()
                backStack.add(ShellRoute)
            }
            restoring = false
        }

        // 认证失效或 Web 侧登出时自动回到登录页
        LaunchedEffect(state.loggedOutByAuth) {
            if (state.loggedOutByAuth) {
                backStack.clear()
                backStack.add(LoginRoute)
            }
        }

        // 已登录且开启法院短信自动收集时：确保 15 分钟周期任务就绪，并在每次切回前台时立即补扫一次
        LaunchedEffect(state.user, settings.courtSmsSyncEnabled) {
            if (state.user != null && settings.courtSmsSyncEnabled) {
                runCatching {
                    CourtSmsScheduler.syncSchedule(context, enabled = true)
                    CourtSmsScheduler.triggerSoon(context, delaySeconds = 1L)
                }
            }
        }
        val lifecycleOwner = LocalLifecycleOwner.current
        DisposableEffect(lifecycleOwner, state.user, settings.courtSmsSyncEnabled) {
            val observer = LifecycleEventObserver { _, event ->
                if (event == Lifecycle.Event.ON_RESUME && state.user != null && settings.courtSmsSyncEnabled) {
                    runCatching { CourtSmsScheduler.triggerSoon(context, delaySeconds = 1L) }
                }
            }
            lifecycleOwner.lifecycle.addObserver(observer)
            onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
        }

        LaunchedEffect(state.user, state.sessionsLoaded, incoming.value) {
            val event = incoming.value ?: return@LaunchedEffect
            if (state.user == null) return@LaunchedEffect
            // 冷启动点通知：等待会话列表加载完再做归属核验，避免空集合误拦截
            if (event.notificationSessionId != null && !state.sessionsLoaded) return@LaunchedEffect

            val ownedIds = state.sessions.map { it.sessionId }.toSet()
            val routed = IncomingRouter.route(event, state.accountId, ownedIds)
            if (!routed.navigationAllowed) {
                incoming.value = null
                return@LaunchedEffect
            }

            if (event.share != null || event.shareUris.isNotEmpty()) {
                store.newLocalDraft()
                routed.draftText?.let { sharedText ->
                    store.editDraft { it.copy(text = sharedText) }
                }
                var rejectedCount = 0
                for (uri in event.shareUris) {
                    val validated = withContext(Dispatchers.IO) { ShareIntake.validateAttachment(context, uri) }
                    if (validated != null) {
                        store.attachFile(
                            OutgoingAttachment(
                                id = UUID.randomUUID().toString(),
                                filename = validated.filename,
                                mime = validated.mime,
                                data = validated.bytes,
                            ),
                        )
                    } else {
                        rejectedCount += 1
                    }
                }
                if (rejectedCount > 0) {
                    store.showNotice("已跳过 $rejectedCount 个不支持或超过 20MB 的文件")
                }
            } else {
                when (val action = routed.scope) {
                    is SessionScopeAction.NewChat -> store.newLocalDraft()

                    is SessionScopeAction.TaskCenter -> store.refreshSessions()

                    is SessionScopeAction.Web -> store.openWebPath(action.path)

                    is SessionScopeAction.Session -> store.selectSession(action.sessionId)

                    is SessionScopeAction.Case -> store.newLocalDraft(
                        SessionScope(SessionScope.Kind.Case, action.caseId),
                    )

                    is SessionScopeAction.Contract -> store.newLocalDraft(
                        SessionScope(SessionScope.Kind.Contract, action.contractId),
                    )

                    else -> routed.openSessionId?.let { store.selectSession(it) }
                }
            }
            incoming.value = null
        }

        if (restoring) {
            top.xlaw.fachuan.ui.shell.SplashScreen()
            return@FachuanTheme
        }
        Box(
            modifier = Modifier
                .fillMaxSize()
                .semantics { testTagsAsResourceId = true },
        ) {
            NavDisplay<NavKey>(
                backStack = backStack,
                entryDecorators = listOf(
                    rememberSaveableStateHolderNavEntryDecorator<NavKey>(),
                    rememberViewModelStoreNavEntryDecorator<NavKey>(),
                ),
                entryProvider = entryProvider {
                    entry<LoginRoute> {
                        LoginScreen(
                            store = store,
                            onLoggedIn = {
                                backStack.clear()
                                backStack.add(ShellRoute)
                            },
                        )
                    }
                    entry<ShellRoute> {
                        ShellScreen(
                            store = store,
                            onLoggedOut = {
                                backStack.clear()
                                backStack.add(LoginRoute)
                            },
                            onInjectIncoming = onInjectIncoming,
                        )
                    }
                },
            )
            appDebugBridge.RootHudOverlay(modifier = Modifier.align(Alignment.TopCenter))
            appDebugBridge.DebugHost(
                store = store,
                onLoggedIn = {
                    backStack.clear()
                    backStack.add(ShellRoute)
                },
                onLoggedOut = {
                    backStack.clear()
                    backStack.add(LoginRoute)
                },
                onInjectIncoming = onInjectIncoming,
            )
        }
    }
}
