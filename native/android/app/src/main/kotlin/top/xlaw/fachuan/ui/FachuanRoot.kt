package top.xlaw.fachuan.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.MutableState
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.lifecycle.viewmodel.navigation3.rememberViewModelStoreNavEntryDecorator
import androidx.navigation3.runtime.NavKey
import androidx.navigation3.runtime.entryProvider
import androidx.navigation3.runtime.rememberNavBackStack
import androidx.navigation3.runtime.rememberSaveableStateHolderNavEntryDecorator
import androidx.navigation3.ui.NavDisplay
import org.koin.androidx.compose.koinViewModel
import top.xlaw.fachuan.IncomingIntent
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.store.IncomingRouter
import top.xlaw.fachuan.store.SessionScopeAction
import top.xlaw.fachuan.ui.auth.LoginScreen
import top.xlaw.fachuan.ui.shell.ShellScreen
import top.xlaw.fachuan.ui.theme.FachuanTheme

/**
 * 根导航：恢复会话 → Login / Shell（Nav3 + SaveableStateHolder + ViewModelStore 两个 decorator）。
 *
 * 入站事件（深链 / 通知点击 / 分享）由 [incoming] 传入，登录后按路由执行：
 * 深链会话/新对话/Web 路径/分享文本；通知点击需通过账号归属校验。
 */
@Composable
fun FachuanRoot(incoming: MutableState<IncomingIntent?> = remember { mutableStateOf(null) }) {
    FachuanTheme {
        val store: AppSessionStore = koinViewModel()
        val state by store.state.collectAsState()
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
        LaunchedEffect(state.user, incoming.value) {
            val event = incoming.value ?: return@LaunchedEffect
            if (state.user == null) return@LaunchedEffect
            val ownedIds = state.sessions.map { it.sessionId }.toSet()
            val currentAccount = "acct-${state.user?.id ?: 0}"
            val routed = IncomingRouter.route(event, currentAccount, ownedIds)
            if (routed.draftText != null) {
                store.newLocalDraft()
                store.editDraft { it.copy(text = routed.draftText ?: "") }
            }
            routed.openSessionId?.let { store.selectSession(it) }
            when (val action = routed.scope) {
                is SessionScopeAction.NewChat -> store.newLocalDraft()
                is SessionScopeAction.TaskCenter -> store.refreshSessions()
                is SessionScopeAction.Web -> store.openExternal(action.path)
                is SessionScopeAction.Session -> store.selectSession(action.sessionId)
                else -> Unit
            }
            incoming.value = null
        }
        if (restoring) {
            top.xlaw.fachuan.ui.shell.SplashScreen()
            return@FachuanTheme
        }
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
                        initialWebPath = incoming.value?.webPath,
                    )
                }
            },
        )
    }
}
