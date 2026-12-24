package top.xlaw.fachuan.ui.bot

import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.window.core.layout.WindowSizeClass

/**
 * Bot 壳的自适应分栏（对齐 REVIEW §4「手机 + 平板自适应」、lanes/adaptive.md §2.1/§2.2 与
 * Apple `ChatLayout.swift` 的 `ChatLayoutMode` wide/medium/compact 单/双栏裁决）：
 * Expanded+ 宽（≥840dp）且高度 ≥ Medium（480dp）才渲染 `drawer + content` 双栏；
 * 宽度不足或高度 Compact（横屏手机 / 半开折叠）一律单栏，抽屉与导航由调用方负责。
 */
@Composable
fun AdaptiveBotShell(
    widthSizeClass: WindowSizeClass,
    heightSizeClass: WindowSizeClass,
    drawer: @Composable () -> Unit,
    content: @Composable () -> Unit,
) {
    if (isTwoPane(widthSizeClass, heightSizeClass)) {
        Row(modifier = Modifier.fillMaxSize()) {
            drawer()
            Box(modifier = Modifier.weight(1f).fillMaxHeight()) {
                content()
            }
        }
    } else {
        content()
    }
}

/**
 * 双栏判定（纯函数）：宽度达到 Expanded（≥840dp）且高度达到 Medium（≥480dp）。
 * 高度 Compact 禁双栏（lanes/adaptive.md §2.1：横屏手机/半开折叠不做两栏）。
 */
fun isTwoPane(width: WindowSizeClass, height: WindowSizeClass): Boolean =
    width.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_EXPANDED_LOWER_BOUND) &&
        height.isHeightAtLeastBreakpoint(WindowSizeClass.HEIGHT_DP_MEDIUM_LOWER_BOUND)
