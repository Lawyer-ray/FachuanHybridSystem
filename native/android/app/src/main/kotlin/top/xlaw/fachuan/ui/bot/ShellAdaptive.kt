package top.xlaw.fachuan.ui.bot

import androidx.compose.animation.core.AnimationSpec
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.core.snap
import androidx.compose.animation.core.tween
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.window.core.layout.WindowSizeClass
import top.xlaw.fachuan.ui.theme.MotionPolicy
import top.xlaw.fachuan.ui.theme.rememberMotionDurationScale

/** 双栏侧栏宽度占可用宽度的比例（与旧实现 `fillMaxWidth(0.32f)` 保持一致）。 */
internal const val SIDEBAR_WIDTH_FRACTION = 0.32f

/** 侧栏收起/展开动画时长（ms）；系统「移除动画」时经 [MotionPolicy] 归零为 snap。 */
internal const val SIDEBAR_ANIMATION_MILLIS = 220

/**
 * Bot 壳的自适应分栏（对齐 REVIEW §4「手机 + 平板自适应」、lanes/adaptive.md §2.1/§2.2 与
 * Apple `ChatLayout.swift` 的 `ChatLayoutMode` wide/medium/compact 单/双栏裁决）：
 * Expanded+ 宽（≥840dp）且高度 ≥ Medium（480dp）才渲染 `drawer + content` 双栏；
 * 宽度不足或高度 Compact（横屏手机 / 半开折叠）一律单栏，抽屉与导航由调用方负责。
 *
 * 双栏侧栏可收起（B15）：
 * - [sidebarCollapsed] = false：`drawer + content` 两栏，侧栏宽为可用宽度的 32%；
 * - [sidebarCollapsed] = true：只渲染 `content` 全宽，收起/展开带 220ms 宽度动画
 *   （同时尊重系统「移除动画」，缩放为 0 时直接 snap）；
 * - 动画期间抽屉内容固定按展开宽度测量、外层只裁切，避免会话列表文字随宽度变化反复重排。
 *
 * @param onToggleSidebar 侧栏收起/展开回调；由宿主透传给抽屉头部「收起侧边栏」按钮与顶栏
 *   「展开会话列表」按钮，壳层自身不另绘入口，保留该参数让双栏状态机签名完整可测。
 */
@Suppress("UNUSED_PARAMETER")
@Composable
fun AdaptiveBotShell(
    widthSizeClass: WindowSizeClass,
    heightSizeClass: WindowSizeClass,
    sidebarCollapsed: Boolean = false,
    onToggleSidebar: (() -> Unit)? = null,
    drawer: @Composable () -> Unit,
    content: @Composable () -> Unit,
) {
    if (isTwoPane(widthSizeClass, heightSizeClass)) {
        BoxWithConstraints(modifier = Modifier.fillMaxSize()) {
            val expandedSidebarWidth = maxWidth * SIDEBAR_WIDTH_FRACTION
            val animatedSidebarWidth by animateDpAsState(
                targetValue = if (sidebarCollapsed) 0.dp else expandedSidebarWidth,
                animationSpec = sidebarWidthSpec(),
                label = "sidebarWidth",
            )
            Row(modifier = Modifier.fillMaxSize()) {
                if (animatedSidebarWidth > 0.5.dp) {
                    Box(
                        modifier = Modifier
                            .width(animatedSidebarWidth)
                            .fillMaxHeight()
                            .clipToBounds(),
                    ) {
                        Box(modifier = Modifier.width(expandedSidebarWidth).fillMaxHeight()) {
                            drawer()
                        }
                    }
                }
                Box(modifier = Modifier.weight(1f).fillMaxHeight()) {
                    content()
                }
            }
        }
    } else {
        content()
    }
}

@Composable
private fun sidebarWidthSpec(): AnimationSpec<Dp> {
    val scale = rememberMotionDurationScale()
    return remember(scale) {
        val millis = MotionPolicy.durationMillis(SIDEBAR_ANIMATION_MILLIS, scale)
        if (millis <= 0) {
            snap()
        } else {
            tween(durationMillis = millis, easing = FastOutSlowInEasing)
        }
    }
}

/**
 * 双栏判定（纯函数）：宽度达到 Expanded（≥840dp）且高度达到 Medium（≥480dp）。
 * 高度 Compact 禁双栏（lanes/adaptive.md §2.1：横屏手机/半开折叠不做两栏）。
 */
fun isTwoPane(width: WindowSizeClass, height: WindowSizeClass): Boolean =
    width.isWidthAtLeastBreakpoint(WindowSizeClass.WIDTH_DP_EXPANDED_LOWER_BOUND) &&
        height.isHeightAtLeastBreakpoint(WindowSizeClass.HEIGHT_DP_MEDIUM_LOWER_BOUND)
