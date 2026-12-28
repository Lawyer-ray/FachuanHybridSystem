package top.xlaw.fachuan.ui.theme

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import top.xlaw.fachuan.R

/**
 * 轻量自绘矢量图标（不引 `material-icons-extended`，CONTRACT §4.2）。
 * 统一 24×24 视口、1.85dp 圆角描边，风格对齐 Lucide / macOS SF Symbols。
 */
object FachuanIcons {
    val Menu: ImageVector by lazy {
        strokeIcon("Menu", autoMirrored = true) {
            moveTo(4f, 6.5f)
            lineTo(20f, 6.5f)
            moveTo(4f, 12f)
            lineTo(20f, 12f)
            moveTo(4f, 17.5f)
            lineTo(15f, 17.5f)
        }
    }

    val Refresh: ImageVector by lazy {
        strokeIcon("Refresh", autoMirrored = true) {
            moveTo(20f, 12f)
            curveTo(20f, 16.4f, 16.4f, 20f, 12f, 20f)
            curveTo(7.6f, 20f, 4f, 16.4f, 4f, 12f)
            curveTo(4f, 7.6f, 7.6f, 4f, 12f, 4f)
            curveTo(14.8f, 4f, 17.3f, 5.4f, 18.7f, 7.6f)
            moveTo(19.5f, 4f)
            lineTo(19.2f, 8.2f)
            lineTo(15f, 7.9f)
        }
    }

    val NewChat: ImageVector by lazy {
        strokeIcon("NewChat", autoMirrored = true) {
            moveTo(12f, 4f)
            horizontalLineTo(6f)
            curveTo(4.9f, 4f, 4f, 4.9f, 4f, 6f)
            verticalLineTo(18f)
            curveTo(4f, 19.1f, 4.9f, 20f, 6f, 20f)
            horizontalLineTo(18f)
            curveTo(19.1f, 20f, 20f, 19.1f, 20f, 18f)
            verticalLineTo(12f)
            moveTo(18.5f, 3.5f)
            lineTo(20.5f, 5.5f)
            lineTo(12.5f, 13.5f)
            lineTo(9.5f, 14.5f)
            lineTo(10.5f, 11.5f)
            close()
        }
    }

    val SendArrow: ImageVector by lazy {
        strokeIcon("SendArrow", strokeWidth = 2.2f, autoMirrored = true) {
            moveTo(12f, 18.5f)
            lineTo(12f, 5.5f)
            moveTo(6.5f, 11f)
            lineTo(12f, 5.5f)
            lineTo(17.5f, 11f)
        }
    }

    val StopSquare: ImageVector by lazy {
        ImageVector.Builder(
            name = "StopSquare",
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        ).apply {
            path(fill = SolidColor(Color.Black)) {
                moveTo(8f, 6.5f)
                horizontalLineTo(16f)
                curveTo(16.8f, 6.5f, 17.5f, 7.2f, 17.5f, 8f)
                verticalLineTo(16f)
                curveTo(17.5f, 16.8f, 16.8f, 17.5f, 16f, 17.5f)
                horizontalLineTo(8f)
                curveTo(7.2f, 17.5f, 6.5f, 16.8f, 6.5f, 16f)
                verticalLineTo(8f)
                curveTo(6.5f, 7.2f, 7.2f, 6.5f, 8f, 6.5f)
                close()
            }
        }.build()
    }

    val Attach: ImageVector by lazy {
        strokeIcon("Attach") {
            moveTo(18.5f, 11.2f)
            lineTo(10.8f, 18.9f)
            curveTo(8.9f, 20.8f, 5.8f, 20.8f, 3.9f, 18.9f)
            curveTo(2f, 17f, 2f, 13.9f, 3.9f, 12f)
            lineTo(12.2f, 3.7f)
            curveTo(13.5f, 2.4f, 15.6f, 2.4f, 16.9f, 3.7f)
            curveTo(18.2f, 5f, 18.2f, 7.1f, 16.9f, 8.4f)
            lineTo(9.1f, 16.2f)
            curveTo(8.4f, 16.9f, 7.3f, 16.9f, 6.6f, 16.2f)
            curveTo(5.9f, 15.5f, 5.9f, 14.4f, 6.6f, 13.7f)
            lineTo(13.6f, 6.7f)
        }
    }

    val ChevronDown: ImageVector by lazy {
        strokeIcon("ChevronDown", strokeWidth = 2f) {
            moveTo(6.5f, 9.5f)
            lineTo(12f, 15f)
            lineTo(17.5f, 9.5f)
        }
    }

    val SidebarCollapse: ImageVector by lazy {
        strokeIcon("SidebarCollapse") {
            moveTo(6f, 4.5f)
            horizontalLineTo(18f)
            curveTo(19.4f, 4.5f, 20.5f, 5.6f, 20.5f, 7f)
            verticalLineTo(17f)
            curveTo(20.5f, 18.4f, 19.4f, 19.5f, 18f, 19.5f)
            horizontalLineTo(6f)
            curveTo(4.6f, 19.5f, 3.5f, 18.4f, 3.5f, 17f)
            verticalLineTo(7f)
            curveTo(3.5f, 5.6f, 4.6f, 4.5f, 6f, 4.5f)
            close()
            moveTo(9.5f, 4.5f)
            verticalLineTo(19.5f)
            moveTo(16.6f, 9.4f)
            lineTo(14f, 12f)
            lineTo(16.6f, 14.6f)
        }
    }

    val SidebarExpand: ImageVector by lazy {
        strokeIcon("SidebarExpand") {
            moveTo(6f, 4.5f)
            horizontalLineTo(18f)
            curveTo(19.4f, 4.5f, 20.5f, 5.6f, 20.5f, 7f)
            verticalLineTo(17f)
            curveTo(20.5f, 18.4f, 19.4f, 19.5f, 18f, 19.5f)
            horizontalLineTo(6f)
            curveTo(4.6f, 19.5f, 3.5f, 18.4f, 3.5f, 17f)
            verticalLineTo(7f)
            curveTo(3.5f, 5.6f, 4.6f, 4.5f, 6f, 4.5f)
            close()
            moveTo(9.5f, 4.5f)
            verticalLineTo(19.5f)
            moveTo(13.6f, 9.4f)
            lineTo(16.2f, 12f)
            lineTo(13.6f, 14.6f)
        }
    }

    val Sparkle: ImageVector by lazy {
        strokeIcon("Sparkle", strokeWidth = 1.7f) {
            moveTo(12f, 3.5f)
            curveTo(12.7f, 7.9f, 16.1f, 11.3f, 20.5f, 12f)
            curveTo(16.1f, 12.7f, 12.7f, 16.1f, 12f, 20.5f)
            curveTo(11.3f, 16.1f, 7.9f, 12.7f, 3.5f, 12f)
            curveTo(7.9f, 11.3f, 11.3f, 7.9f, 12f, 3.5f)
            close()
        }
    }

    val Globe: ImageVector by lazy {
        strokeIcon("Globe", strokeWidth = 1.7f) {
            moveTo(12f, 3.5f)
            curveTo(16.7f, 3.5f, 20.5f, 7.3f, 20.5f, 12f)
            curveTo(20.5f, 16.7f, 16.7f, 20.5f, 12f, 20.5f)
            curveTo(7.3f, 20.5f, 3.5f, 16.7f, 3.5f, 12f)
            curveTo(3.5f, 7.3f, 7.3f, 3.5f, 12f, 3.5f)
            close()
            moveTo(3.5f, 12f)
            horizontalLineTo(20.5f)
            moveTo(12f, 3.5f)
            curveTo(14.5f, 6.1f, 15.8f, 9f, 15.8f, 12f)
            curveTo(15.8f, 15f, 14.5f, 17.9f, 12f, 20.5f)
            curveTo(9.5f, 17.9f, 8.2f, 15f, 8.2f, 12f)
            curveTo(8.2f, 9f, 9.5f, 6.1f, 12f, 3.5f)
            close()
        }
    }

    val Close: ImageVector by lazy {
        strokeIcon("Close", strokeWidth = 2f) {
            moveTo(6.5f, 6.5f)
            lineTo(17.5f, 17.5f)
            moveTo(17.5f, 6.5f)
            lineTo(6.5f, 17.5f)
        }
    }

    val MoreVert: ImageVector by lazy {
        ImageVector.Builder(
            name = "MoreVert",
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        ).apply {
            for (cy in listOf(6f, 12f, 18f)) {
                path(fill = SolidColor(Color.Black)) {
                    moveTo(12f, cy - 1.5f)
                    curveTo(12.83f, cy - 1.5f, 13.5f, cy - 0.83f, 13.5f, cy)
                    curveTo(13.5f, cy + 0.83f, 12.83f, cy + 1.5f, 12f, cy + 1.5f)
                    curveTo(11.17f, cy + 1.5f, 10.5f, cy + 0.83f, 10.5f, cy)
                    curveTo(10.5f, cy - 0.83f, 11.17f, cy - 1.5f, 12f, cy - 1.5f)
                    close()
                }
            }
        }.build()
    }

    val Logout: ImageVector by lazy {
        strokeIcon("Logout", autoMirrored = true) {
            moveTo(10f, 4.5f)
            horizontalLineTo(6f)
            curveTo(4.9f, 4.5f, 4f, 5.4f, 4f, 6.5f)
            verticalLineTo(17.5f)
            curveTo(4f, 18.6f, 4.9f, 19.5f, 6f, 19.5f)
            horizontalLineTo(10f)
            moveTo(15.5f, 16.5f)
            lineTo(20f, 12f)
            lineTo(15.5f, 7.5f)
            moveTo(20f, 12f)
            horizontalLineTo(9.5f)
        }
    }

    val ThumbUp: ImageVector by lazy {
        strokeIcon("ThumbUp", strokeWidth = 1.7f) {
            moveTo(7f, 10.5f)
            verticalLineTo(20f)
            moveTo(15f, 5.5f)
            lineTo(14f, 9.5f)
            horizontalLineTo(19.2f)
            curveTo(20.4f, 9.5f, 21.3f, 10.6f, 21f, 11.8f)
            lineTo(19.6f, 18.3f)
            curveTo(19.4f, 19.3f, 18.5f, 20f, 17.5f, 20f)
            horizontalLineTo(5f)
            curveTo(3.9f, 20f, 3f, 19.1f, 3f, 18f)
            verticalLineTo(12.5f)
            curveTo(3f, 11.4f, 3.9f, 10.5f, 5f, 10.5f)
            horizontalLineTo(7.4f)
            lineTo(11.3f, 3.8f)
            curveTo(11.8f, 3f, 13f, 3f, 13.7f, 3.5f)
            curveTo(14.6f, 4.1f, 15.2f, 4.8f, 15f, 5.5f)
            close()
        }
    }

    val ThumbDown: ImageVector by lazy {
        strokeIcon("ThumbDown", strokeWidth = 1.7f) {
            moveTo(17f, 13.5f)
            verticalLineTo(4f)
            moveTo(9f, 18.5f)
            lineTo(10f, 14.5f)
            horizontalLineTo(4.8f)
            curveTo(3.6f, 14.5f, 2.7f, 13.4f, 3f, 12.2f)
            lineTo(4.4f, 5.7f)
            curveTo(4.6f, 4.7f, 5.5f, 4f, 6.5f, 4f)
            horizontalLineTo(19f)
            curveTo(20.1f, 4f, 21f, 4.9f, 21f, 6f)
            verticalLineTo(11.5f)
            curveTo(21f, 12.6f, 20.1f, 13.5f, 19f, 13.5f)
            horizontalLineTo(16.6f)
            lineTo(12.7f, 20.2f)
            curveTo(12.2f, 21f, 11f, 21f, 10.3f, 20.5f)
            curveTo(9.4f, 19.9f, 8.8f, 19.2f, 9f, 18.5f)
            close()
        }
    }

    val Eye: ImageVector by lazy {
        strokeIcon("Eye") {
            moveTo(2.5f, 12f)
            curveTo(4.5f, 7.8f, 8f, 5.8f, 12f, 5.8f)
            curveTo(16f, 5.8f, 19.5f, 7.8f, 21.5f, 12f)
            curveTo(19.5f, 16.2f, 16f, 18.2f, 12f, 18.2f)
            curveTo(8f, 18.2f, 4.5f, 16.2f, 2.5f, 12f)
            close()
            moveTo(12f, 9.5f)
            curveTo(13.4f, 9.5f, 14.5f, 10.6f, 14.5f, 12f)
            curveTo(14.5f, 13.4f, 13.4f, 14.5f, 12f, 14.5f)
            curveTo(10.6f, 14.5f, 9.5f, 13.4f, 9.5f, 12f)
            curveTo(9.5f, 10.6f, 10.6f, 9.5f, 12f, 9.5f)
            close()
        }
    }

    val EyeOff: ImageVector by lazy {
        strokeIcon("EyeOff") {
            moveTo(3.5f, 3.5f)
            lineTo(20.5f, 20.5f)
            moveTo(9.9f, 6.1f)
            curveTo(10.6f, 5.9f, 11.3f, 5.8f, 12f, 5.8f)
            curveTo(16f, 5.8f, 19.5f, 7.8f, 21.5f, 12f)
            curveTo(20.7f, 13.6f, 19.7f, 15f, 18.4f, 16f)
            moveTo(14.8f, 17.8f)
            curveTo(13.9f, 18.1f, 13f, 18.2f, 12f, 18.2f)
            curveTo(8f, 18.2f, 4.5f, 16.2f, 2.5f, 12f)
            curveTo(3.5f, 9.9f, 5f, 8.3f, 6.8f, 7.2f)
        }
    }

    private fun strokeIcon(
        name: String,
        strokeWidth: Float = 1.85f,
        autoMirrored: Boolean = false,
        block: androidx.compose.ui.graphics.vector.PathBuilder.() -> Unit,
    ): ImageVector = ImageVector.Builder(
        name = name,
        defaultWidth = 24.dp,
        defaultHeight = 24.dp,
        viewportWidth = 24f,
        viewportHeight = 24f,
        autoMirror = autoMirrored,
    ).apply {
        path(
            stroke = SolidColor(Color.Black),
            strokeLineWidth = strokeWidth,
            strokeLineCap = StrokeCap.Round,
            strokeLineJoin = StrokeJoin.Round,
            pathBuilder = block,
        )
    }.build()
}

/**
 * 官方品牌应用徽章（来自 `frontend/public/fachuan.svg` / `ios-1024.png` 母版渲染，无手绘失真）。
 */
@Composable
fun FachuanBrandMark(size: Dp = 56.dp, modifier: Modifier = Modifier) {
    val corner = size * 0.24f
    Image(
        painter = painterResource(id = R.drawable.fachuan_app_icon),
        contentDescription = "法穿",
        contentScale = ContentScale.Crop,
        modifier = modifier
            .size(size)
            .clip(RoundedCornerShape(corner)),
    )
}

/**
 * 对话空态圆形徽章（1:1 对齐 macOS `ChatEmptyStateView.brandMedallion`：极细外环 + 柔光圆底 + 官方松鼠）。
 */
@Composable
fun FachuanBrandMedallion(size: Dp = 64.dp, modifier: Modifier = Modifier) {
    val isDark = LocalFachuanIsDark.current
    val semantic = LocalFachuanColors.current
    val fillBrush = Brush.radialGradient(
        colors = if (isDark) {
            listOf(Color(0xFF30303F), Color(0xFF1E1E28))
        } else {
            listOf(Color.White, Color(0xFFF5F5FA))
        },
    )
    Surface(
        modifier = modifier.size(size),
        shape = CircleShape,
        color = Color.Transparent,
        border = BorderStroke(1.dp, semantic.border),
        shadowElevation = if (isDark) 0.dp else 2.dp,
    ) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(fillBrush),
            contentAlignment = Alignment.Center,
        ) {
            Image(
                painter = painterResource(id = R.drawable.fachuan_mark),
                contentDescription = "法穿",
                contentScale = ContentScale.Fit,
                modifier = Modifier.size(size * 0.64f),
            )
        }
    }
}
