package top.xlaw.fachuan.ui.shell

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.adaptive.currentWindowAdaptiveInfoV2
import androidx.compose.material3.adaptive.navigationsuite.NavigationSuiteScaffold
import androidx.compose.material3.adaptive.navigationsuite.NavigationSuiteScaffoldDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import top.xlaw.fachuan.ui.auth.windowWidthTierLabel

/**
 * 主壳（Phase 0 占位）：`NavigationSuiteScaffold` 承载 Bot / Web 两个 Tab，
 * 断点用 V2 `currentWindowAdaptiveInfoV2()`（REVIEW §2.2 / §4）。
 * Phase 1 起 Bot 接 Compose 会话页，Phase 3 起 Web 接 WebView 双桥。
 */
@Composable
fun ShellScreen() {
    var selectedTab by remember { mutableStateOf(ShellTab.Bot) }
    val adaptiveInfo = currentWindowAdaptiveInfoV2()

    NavigationSuiteScaffold(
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
            ShellTab.Bot -> BotPlaceholder(windowWidthTierLabel(adaptiveInfo.windowSizeClass))
            ShellTab.Web -> WebPlaceholder()
        }
    }
}

enum class ShellTab { Bot, Web }

@Composable
private fun BotPlaceholder(widthTier: String) {
    Scaffold { padding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
            contentAlignment = Alignment.Center,
        ) {
            Text(
                text = "Bot 会话页（Phase 1）\n宽档 $widthTier",
                style = MaterialTheme.typography.bodyLarge,
            )
        }
    }
}

@Composable
private fun WebPlaceholder() {
    Scaffold { padding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(padding),
            contentAlignment = Alignment.Center,
        ) {
            Text(text = "Web Tab（Phase 3）", style = MaterialTheme.typography.bodyLarge)
        }
    }
}
