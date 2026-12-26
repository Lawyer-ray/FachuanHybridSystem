package top.xlaw.fachuan.debug

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import top.xlaw.fachuan.ui.UiTestTags

/**
 * 仅 Debug 变体：面向手机 + 平板自适应联调的极细顶部状态条（默认关闭，不遮挡正常视觉验收）。
 * 实时展示当前窗口 dp、是否双栏、横竖屏、Tab、抽屉开合与 WebView 版本；点击直接展开 Debug 面板。
 */
@Composable
fun DebugOverlayHud(snapshot: DebugShellSnapshot?, onOpenDebugSheet: () -> Unit, modifier: Modifier = Modifier) {
    val summary = if (snapshot == null) {
        "DBG · Login"
    } else {
        val pane = if (snapshot.twoPane) "2Pane" else "1Pane"
        val orient = if (snapshot.isLandscape) "Land" else "Port"
        val drawer = if (snapshot.drawerOpen) " · Drawer" else ""
        val wv = snapshot.webViewVersion.substringBefore('.').takeIf { it.isNotEmpty() }?.let { " · WV$it" }.orEmpty()
        "DBG ${snapshot.widthDp}×${snapshot.heightDp}dp · $pane · $orient · ${snapshot.selectedTab.uppercase()}$drawer$wv"
    }
    Surface(
        modifier = modifier
            .statusBarsPadding()
            .padding(top = 2.dp)
            .testTag(UiTestTags.DEBUG_HUD_BAR)
            .clickable(onClick = onOpenDebugSheet),
        shape = RoundedCornerShape(999.dp),
        color = MaterialTheme.colorScheme.inverseSurface.copy(alpha = 0.88f),
        contentColor = MaterialTheme.colorScheme.inverseOnSurface,
        border = BorderStroke(0.75.dp, MaterialTheme.colorScheme.primary.copy(alpha = 0.6f)),
        shadowElevation = 2.dp,
    ) {
        Row(
            modifier = Modifier.padding(horizontal = 10.dp, vertical = 2.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Text(
                text = summary,
                fontSize = 10.sp,
                lineHeight = 13.sp,
                fontFamily = FontFamily.Monospace,
                fontWeight = FontWeight.Medium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}
