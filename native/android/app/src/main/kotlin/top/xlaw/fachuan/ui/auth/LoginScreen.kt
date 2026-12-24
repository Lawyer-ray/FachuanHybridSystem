package top.xlaw.fachuan.ui.auth

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SecureTextField
import androidx.compose.material3.Text
import androidx.compose.material3.adaptive.currentWindowAdaptiveInfoV2
import androidx.compose.material3.adaptive.navigationsuite.NavigationSuiteScaffoldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.window.core.layout.WindowSizeClass
import org.koin.androidx.compose.koinViewModel

/**
 * Phase 0 登录页（REVIEW §8 Phase 0 验收：手机 + 平板 AVD 看到登录页并验证自适应重组）。
 *
 * 演示：`currentWindowAdaptiveInfoV2()` 的断点读取 + `TextFieldState` 输入 + Koin ViewModel。
 */
@Composable
fun LoginScreen(onLoggedIn: () -> Unit) {
    val viewModel: LoginViewModel = koinViewModel()
    val adaptiveInfo = currentWindowAdaptiveInfoV2()
    val suiteType = remember(adaptiveInfo) {
        NavigationSuiteScaffoldDefaults.navigationSuiteType(adaptiveInfo).toString()
    }
    var error by remember { mutableStateOf<String?>(null) }

    Scaffold { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(text = "欢迎回来", style = MaterialTheme.typography.headlineMedium)
            val widthTier = windowWidthTierLabel(adaptiveInfo.windowSizeClass)
            Text(
                text = "窗口自适应：$suiteType · 宽档 $widthTier",
                style = MaterialTheme.typography.bodySmall,
            )
            OutlinedTextField(
                state = viewModel.username,
                modifier = Modifier.fillMaxWidth(),
                label = { Text("账号") },
                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Email),
            )
            SecureTextField(
                state = viewModel.password,
                modifier = Modifier.fillMaxWidth(),
                label = { Text("密码") },
            )
            error?.let { message ->
                Text(text = message, color = MaterialTheme.colorScheme.error)
            }
            Button(
                modifier = Modifier.fillMaxWidth(),
                onClick = {
                    if (viewModel.canSubmit()) {
                        onLoggedIn()
                    } else {
                        error = "请输入账号与密码"
                    }
                },
            ) {
                Text("登录")
            }
            Text(
                text = "Phase 0 骨架：登录鉴权将在 Phase 1 接入 AuthManager",
                style = MaterialTheme.typography.labelSmall,
            )
        }
    }
}

/** 宽档名称（`WindowSizeClass.minWidthDp` 是下界断点，不是实际宽度，故用 isWidthAtLeastBreakpoint 判定）。 */
internal fun windowWidthTierLabel(sizeClass: WindowSizeClass): String = when {
    sizeClass.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_EXTRA_LARGE_LOWER_BOUND) -> "XL"
    sizeClass.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_LARGE_LOWER_BOUND) -> "Large"
    sizeClass.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_EXPANDED_LOWER_BOUND) -> "Expanded"
    sizeClass.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_MEDIUM_LOWER_BOUND) -> "Medium"
    else -> "Compact"
}
