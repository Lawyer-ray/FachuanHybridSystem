package top.xlaw.fachuan.ui.auth

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SecureTextField
import androidx.compose.material3.Text
import androidx.compose.material3.adaptive.currentWindowAdaptiveInfoV2
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.window.core.layout.WindowSizeClass
import kotlinx.coroutines.launch
import org.koin.androidx.compose.koinViewModel
import top.xlaw.fachuan.store.AppSessionStore

/**
 * 登录页（REVIEW §8 Phase 0/1 验收）：
 * - `currentWindowAdaptiveInfoV2()` 读取断点，展示宽档（手机 Compact / 平板 Large）
 * - `TextFieldState` 输入；提交走 `AppSessionStore.login` → AuthManager 单飞 + epoch
 */
@Composable
fun LoginScreen(store: AppSessionStore, onLoggedIn: () -> Unit) {
    val viewModel: LoginViewModel = koinViewModel()
    val uiState by viewModel.uiState.collectAsState()
    val adaptiveInfo = currentWindowAdaptiveInfoV2()
    val widthTier = windowWidthTierLabel(adaptiveInfo.windowSizeClass)
    val scope = rememberCoroutineScope()
    val scrollState = rememberScrollState()

    Scaffold { padding ->
        Column(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding)
                .verticalScroll(scrollState)
                .padding(24.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp, Alignment.CenterVertically),
            horizontalAlignment = Alignment.CenterHorizontally,
        ) {
            Text(text = "欢迎回来", style = MaterialTheme.typography.headlineMedium)
            Text(
                text = "窗口自适应：宽档 $widthTier",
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
            uiState.error?.let { message ->
                Text(text = message, color = MaterialTheme.colorScheme.error)
            }
            Button(
                modifier = Modifier.fillMaxWidth(),
                enabled = !uiState.loading,
                onClick = {
                    scope.launch {
                        if (viewModel.submit(store)) onLoggedIn()
                    }
                },
            ) {
                if (uiState.loading) {
                    CircularProgressIndicator(modifier = Modifier.padding(2.dp), strokeWidth = 2.dp)
                } else {
                    Text("登录")
                }
            }
        }
    }
}

/** 宽档名称（`WindowSizeClass.minWidthDp` 是下界断点，不是实测宽度，故用 isWidthAtLeastBreakpoint 判定）。 */
internal fun windowWidthTierLabel(sizeClass: WindowSizeClass): String = when {
    sizeClass.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_EXTRA_LARGE_LOWER_BOUND) -> "XL"
    sizeClass.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_LARGE_LOWER_BOUND) -> "Large"
    sizeClass.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_EXPANDED_LOWER_BOUND) -> "Expanded"
    sizeClass.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_MEDIUM_LOWER_BOUND) -> "Medium"
    else -> "Compact"
}
