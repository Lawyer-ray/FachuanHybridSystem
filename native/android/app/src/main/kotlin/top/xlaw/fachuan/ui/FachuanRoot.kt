package top.xlaw.fachuan.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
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
import top.xlaw.fachuan.store.AppSessionStore
import top.xlaw.fachuan.ui.auth.LoginScreen
import top.xlaw.fachuan.ui.shell.ShellScreen
import top.xlaw.fachuan.ui.theme.FachuanTheme

/** 根导航：恢复会话 → Login / Shell（Nav3 + SaveableStateHolder + ViewModelStore 两个 decorator）。 */
@Composable
fun FachuanRoot() {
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
                    LoginScreen(store = store, onLoggedIn = {
                        backStack.clear()
                        backStack.add(ShellRoute)
                    })
                }
                entry<ShellRoute> {
                    ShellScreen(store = store, onLoggedOut = {
                        backStack.clear()
                        backStack.add(LoginRoute)
                    })
                }
            },
        )
        if (state.user == null && backStack.none { it is ShellRoute }) {
            // 已登出（token 失效）但仍在 Shell：回登录页
        }
    }
}
