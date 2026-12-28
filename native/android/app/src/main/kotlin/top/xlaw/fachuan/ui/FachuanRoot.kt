package top.xlaw.fachuan.ui

import android.app.Activity
import android.app.Application
import android.content.Context
import android.content.ContextWrapper
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.os.Build
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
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
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.navigation3.rememberViewModelStoreNavEntryDecorator
import androidx.navigation3.runtime.NavKey
import androidx.navigation3.runtime.entryProvider
import androidx.navigation3.runtime.rememberNavBackStack
import androidx.navigation3.runtime.rememberSaveableStateHolderNavEntryDecorator
import androidx.navigation3.ui.NavDisplay
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.distinctUntilChanged
import kotlinx.coroutines.flow.map
import kotlinx.coroutines.withContext
import org.koin.compose.koinInject
import top.xlaw.fachuan.IncomingIntent
import top.xlaw.fachuan.core.model.AppearanceMode
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.SessionScope
import top.xlaw.fachuan.data.settings.AppSettings
import top.xlaw.fachuan.data.settings.SettingsStore
import top.xlaw.fachuan.debug.appDebugBridge
import top.xlaw.fachuan.lock.AppLockConfig
import top.xlaw.fachuan.lock.AppLockController
import top.xlaw.fachuan.push.PushDeviceSync
import top.xlaw.fachuan.share.ShareIntake
import top.xlaw.fachuan.sms.CourtSmsScheduler
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.store.IncomingRouter
import top.xlaw.fachuan.store.SessionScopeAction
import top.xlaw.fachuan.ui.auth.LoginScreen
import top.xlaw.fachuan.ui.lock.AppLockShield
import top.xlaw.fachuan.ui.shell.ShellScreen
import top.xlaw.fachuan.ui.tasks.TaskCenterScreen
import top.xlaw.fachuan.ui.theme.FachuanTheme
import java.util.UUID
import java.util.concurrent.atomic.AtomicBoolean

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
    // 外观覆盖（跟随系统/浅色/深色）、动态取色与法院短信开关在根层读一次；只订阅这三个字段的切片，
    // 法院短信扫描游标（courtSmsLastSystemId/LastScanAtMs）每 15 分钟刷新时不触发根层重组。
    val settingsStore: SettingsStore = koinInject()
    val settingsSlice by remember(settingsStore) {
        settingsStore.flow
            .map { settings ->
                Triple(settings.appearance, settings.courtSmsSyncEnabled, settings.dynamicColor)
            }
            .distinctUntilChanged()
    }.collectAsStateWithLifecycle(
        initialValue = Triple(
            AppSettings().appearance,
            AppSettings().courtSmsSyncEnabled,
            AppSettings().dynamicColor,
        ),
    )
    val systemDark = isSystemInDarkTheme()
    val darkTheme = AppearanceMode.from(settingsSlice.first).isDark(systemDark)
    // 动态取色仅 API 31+ 且用户在设置里显式打开时生效（ThemePolicy 内部再校验一次 SDK）。
    val dynamicColor = settingsSlice.third && Build.VERSION.SDK_INT >= Build.VERSION_CODES.S
    FachuanTheme(darkTheme = darkTheme, dynamicColor = dynamicColor) {
        val store: AppSessionStore = koinInject()
        val lockController: AppLockController = koinInject()
        val context = LocalContext.current
        // 生物识别锁设置切片（只订阅三字段，其它设置变动不触发锁相关重组/副作用）。
        val lockConfig by remember(settingsStore) {
            settingsStore.flow
                .map { settings ->
                    AppLockConfig(
                        enabled = settings.biometricLockEnabled,
                        timeoutMinutes = settings.biometricLockTimeoutMinutes,
                        lockOnInactive = settings.lockOnInactive,
                    )
                }
                .distinctUntilChanged()
        }.collectAsStateWithLifecycle(initialValue = AppLockConfig())
        val lockState by lockController.state.collectAsStateWithLifecycle()
        val currentLockConfig by rememberUpdatedState(lockConfig)
        val hostActivity: Activity? = remember(context) { context.findHostActivity() }
        val user by store.stateSlice { it.user }
        val loggedOutByAuth by store.stateSlice { it.loggedOutByAuth }
        val sessionsLoaded by store.stateSlice { it.sessionsLoaded }
        val accountId by store.stateSlice { it.accountId }
        val sessions by store.stateSlice { it.sessions }
        val courtSmsSyncEnabled = settingsSlice.second
        // Activity 重建（深浅色/fontScale 切换）时 store 是进程级单例、已绑定账号：不再重跑
        // restoreSession（避免 Keystore 读 + /me 网络 + Splash 闪烁），直接用已有登录态进 Shell。
        // 进程被杀后重建时 store 内存为空 → 仍走 Splash + restoreSession，失败则回落登录页。
        var restoring by remember { mutableStateOf(store.state.value.user == null) }
        val backStack = rememberNavBackStack(LoginRoute)

        LaunchedEffect(Unit) {
            if (store.state.value.user != null) {
                if (backStack.lastOrNull() != ShellRoute) {
                    backStack.clear()
                    backStack.add(ShellRoute)
                }
                restoring = false
                return@LaunchedEffect
            }
            val restored = store.restoreSession()
            backStack.clear()
            backStack.add(if (restored) ShellRoute else LoginRoute)
            restoring = false
        }

        // 认证失效或 Web 侧登出时自动回到登录页
        LaunchedEffect(loggedOutByAuth) {
            if (loggedOutByAuth) {
                backStack.clear()
                backStack.add(LoginRoute)
            }
        }

        // 已登录且开启法院短信自动收集时：确保 15 分钟周期任务就绪，并在每次切回前台时立即补扫一次
        LaunchedEffect(user, courtSmsSyncEnabled) {
            if (user != null && courtSmsSyncEnabled) {
                runCatching {
                    CourtSmsScheduler.syncSchedule(context, enabled = true)
                    CourtSmsScheduler.triggerSoon(context, delaySeconds = 1L)
                }
            }
        }
        // UnifiedPush 设备登记（PR #988 `POST /agent/devices/push`）：登录后（账号绑定）补登记一次；
        // endpoint 可能早于登录由 FachuanPushService 存下，这里在 IO 线程补 POST（失败静默，不打断 UI）。
        LaunchedEffect(user, accountId) {
            if (user != null && accountId != null) {
                withContext(Dispatchers.IO) { PushDeviceSync.registerIfPossible(context) }
            }
        }
        val lifecycleOwner = LocalLifecycleOwner.current
        DisposableEffect(lifecycleOwner, user, accountId) {
            val observer = LifecycleEventObserver { _, event ->
                if (event == Lifecycle.Event.ON_RESUME && user != null && accountId != null) {
                    runCatching { PushDeviceSync.registerIfPossible(context) }
                }
            }
            lifecycleOwner.lifecycle.addObserver(observer)
            onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
        }
        DisposableEffect(lifecycleOwner, user, courtSmsSyncEnabled) {
            val observer = LifecycleEventObserver { _, event ->
                if (event == Lifecycle.Event.ON_RESUME && user != null && courtSmsSyncEnabled) {
                    runCatching { CourtSmsScheduler.triggerSoon(context, delaySeconds = 1L) }
                }
            }
            lifecycleOwner.lifecycle.addObserver(observer)
            onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
        }

        // 网络恢复自动刷新（F-07 / N5）：断开后恢复网络时自动拉会话/待办/水位，离线条随之消掉。
        // 首次 onAvailable（注册时已有网）交给 Shell 的初始 LaunchedEffect，不重复刷；
        // 注册时无网（飞行模式/断网冷启）则首次 onAvailable 就是恢复时刻，若 store.offline 为真照常刷。
        DisposableEffect(context, user, store) {
            val cm = context.getSystemService(ConnectivityManager::class.java)
            var registered = false
            val callback = object : ConnectivityManager.NetworkCallback() {
                private val sawInitial = AtomicBoolean(false)

                override fun onAvailable(network: Network) {
                    val first = sawInitial.compareAndSet(false, true)
                    val state = store.state.value
                    if (state.user == null) return
                    if (first && !state.offline) return
                    store.refreshSessions()
                    store.refreshPending()
                    store.refreshGlobalPending()
                    if (state.currentSessionId != null) store.refreshStats()
                }
            }
            if (user != null && cm != null) {
                registered = runCatching { cm.registerDefaultNetworkCallback(callback) }.isSuccess
            }
            onDispose {
                if (registered) runCatching { cm?.unregisterNetworkCallback(callback) }
            }
        }

        LaunchedEffect(user, sessionsLoaded, incoming.value) {
            val event = incoming.value ?: return@LaunchedEffect
            if (user == null) return@LaunchedEffect
            // 冷启动点通知：等待会话列表加载完再做归属核验，避免空集合误拦截
            if (event.notificationSessionId != null && !sessionsLoaded) return@LaunchedEffect

            val ownedIds = sessions.map { it.sessionId }.toSet()
            val routed = IncomingRouter.route(event, accountId, ownedIds)
            if (!routed.navigationAllowed) {
                incoming.value = null
                return@LaunchedEffect
            }

            if (event.share != null || event.shareUris.isNotEmpty()) {
                // 分享入站沿用当前已选好的专业 Bot（或最近绑定 Bot 的会话回填值）；显式「新对话」才清槽。
                store.newLocalDraft(keepBotSelection = true)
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

                    // X1：`fachuan://task-center` 真落地到任务中心页（不再只 refreshSessions）。
                    is SessionScopeAction.TaskCenter -> {
                        store.refreshTaskCenter()
                        if (backStack.lastOrNull() != TaskCenterRoute) {
                            if (backStack.lastOrNull() != ShellRoute) {
                                backStack.clear()
                                backStack.add(ShellRoute)
                            }
                            backStack.add(TaskCenterRoute)
                        }
                    }

                    is SessionScopeAction.Web -> store.openWebPath(action.path)

                    // 通知点击（X2 补全）：归属校验通过后打开会话，并请求把待办卡滚入视野（若有）。
                    is SessionScopeAction.Session -> {
                        store.selectSession(action.sessionId)
                        if (event.notificationSessionId != null) store.requestPendingFocus()
                    }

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

        // 生物识别锁：账号绑定/换号重锁（登出后回登录页自动 reset；换号且开启时立即重锁）。
        LaunchedEffect(accountId, lockConfig) {
            lockController.bindAccount(accountId, lockConfig)
        }
        // 前后台监听：统计 started Activity 数，归零=进后台（lockOnInactive 时立即锁）；
        // 0→1=回前台，按 biometricLockTimeoutMinutes 判断是否锁定。
        DisposableEffect(context) {
            val app = context.applicationContext as? Application
            if (app == null) {
                onDispose {}
            } else {
                val callbacks = object : Application.ActivityLifecycleCallbacks {
                    private var startedCount = 0

                    override fun onActivityStarted(activity: Activity) {
                        startedCount += 1
                        if (startedCount == 1) {
                            lockController.onForeground(config = currentLockConfig)
                        }
                    }

                    override fun onActivityStopped(activity: Activity) {
                        startedCount = (startedCount - 1).coerceAtLeast(0)
                        if (startedCount == 0) {
                            lockController.onBackground(config = currentLockConfig)
                        }
                    }

                    override fun onActivityCreated(activity: Activity, savedInstanceState: android.os.Bundle?) = Unit

                    override fun onActivityResumed(activity: Activity) = Unit

                    override fun onActivityPaused(activity: Activity) = Unit

                    override fun onActivitySaveInstanceState(activity: Activity, outState: android.os.Bundle) = Unit

                    override fun onActivityDestroyed(activity: Activity) = Unit
                }
                app.registerActivityLifecycleCallbacks(callbacks)
                onDispose { app.unregisterActivityLifecycleCallbacks(callbacks) }
            }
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
                            onOpenTaskCenter = {
                                if (backStack.lastOrNull() != TaskCenterRoute) backStack.add(TaskCenterRoute)
                            },
                        )
                    }
                    entry<TaskCenterRoute> {
                        TaskCenterScreen(
                            store = store,
                            onBack = {
                                if (backStack.size > 1) backStack.removeAt(backStack.lastIndex) else backStack.clear()
                            },
                            onOpenSession = { sessionId ->
                                store.selectSession(sessionId)
                                // 回到壳（Bot Tab）：先弹出任务中心，保证返回键不回跳到任务中心。
                                if (backStack.size > 1) backStack.removeAt(backStack.lastIndex) else backStack.clear()
                            },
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
            // 隐私遮罩：Box 内最后绘制 + zIndex(10f)，盖住 NavDisplay / DebugHost / RootHudOverlay；
            // 锁定时底层 Shell 不销毁，解锁后原会话与流式状态继续。
            AppLockShield(
                state = lockState,
                onUnlock = { lockController.unlock(hostActivity) },
                onLogout = {
                    lockController.handleLogout()
                    store.logout()
                    backStack.clear()
                    backStack.add(LoginRoute)
                },
            )
        }
    }
}

/** 从 Compose LocalContext 向上找宿主 Activity（FragmentActivity 用于 BiometricPrompt）。 */
private fun Context.findHostActivity(): Activity? {
    var current: Context? = this
    while (current is ContextWrapper) {
        if (current is Activity) return current
        current = current.baseContext
    }
    return current as? Activity
}
