package top.xlaw.fachuan.ui

import androidx.compose.runtime.Composable
import androidx.lifecycle.viewmodel.navigation3.rememberViewModelStoreNavEntryDecorator
import androidx.navigation3.runtime.NavKey
import androidx.navigation3.runtime.entryProvider
import androidx.navigation3.runtime.rememberNavBackStack
import androidx.navigation3.runtime.rememberSaveableStateHolderNavEntryDecorator
import androidx.navigation3.ui.NavDisplay
import top.xlaw.fachuan.ui.auth.LoginScreen
import top.xlaw.fachuan.ui.shell.ShellScreen
import top.xlaw.fachuan.ui.theme.FachuanTheme

/** 根导航：Login → Shell（Nav3 + SaveableStateHolder + ViewModelStore 两个 decorator）。 */
@Composable
fun FachuanRoot() {
    FachuanTheme {
        val backStack = rememberNavBackStack(LoginRoute)
        NavDisplay<NavKey>(
            backStack = backStack,
            entryDecorators = listOf(
                rememberSaveableStateHolderNavEntryDecorator<NavKey>(),
                rememberViewModelStoreNavEntryDecorator<NavKey>(),
            ),
            entryProvider = entryProvider {
                entry<LoginRoute> {
                    LoginScreen(onLoggedIn = { backStack.add(ShellRoute) })
                }
                entry<ShellRoute> {
                    ShellScreen()
                }
            },
        )
    }
}
