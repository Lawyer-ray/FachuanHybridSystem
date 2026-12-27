package top.xlaw.fachuan.ui.theme

import android.app.Activity
import android.content.Context
import android.os.Build
import androidx.annotation.RequiresApi
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.ColorScheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.Immutable
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalView
import androidx.core.view.WindowCompat

/**
 * 语义色令牌（与 macOS `FachuanPalette` / `frontend/DESIGN.md` 同源）：
 * 极简克制的 Zinc 中性冷灰画布 + 深石墨主按钮；品牌紫仅用于登录主按钮与品牌徽章。
 */
@Immutable
data class FachuanSemanticColors(
    val sidebar: Color,
    val sidebarActive: Color,
    val userBubble: Color,
    val border: Color,

    /**
     * 交互控件边界（输入胶囊/选中态描边）：深色 `#666674` 落在 `#17171B` 背景上 3.16:1、浅色
     * `#7A7A86` 落在 `#FCFCFD` 上 4.13:1，均满足 WCAG 1.4.11 非文本对比 >= 3:1（`border` 仅装饰分隔用）。
     * 消费点在 `BotChatScreen` 输入胶囊（不在本批所有权内，由后续批次接线）。
     */
    val interactiveBorder: Color,
    val borderStrong: Color,
    val loginAction: Color,
    val loginActionContent: Color,
    val brandAccent: Color,
    val brandWarm: Color,
    val statusGreen: Color,
    val statusYellow: Color,
    val statusRed: Color,
)

private val LightSemantic = FachuanSemanticColors(
    sidebar = Color(0xFFF5F5F7),
    sidebarActive = Color(0xFFE5E5EC),
    userBubble = Color(0xFFEFEFF5),
    border = Color(0xFFE5E5EA),
    interactiveBorder = Color(0xFF7A7A86),
    borderStrong = Color(0xFF7A7A86),
    loginAction = Color(0xFF321E4B),
    loginActionContent = Color(0xFFFFFFFF),
    brandAccent = Color(0xFF3D2A63),
    brandWarm = Color(0xFFF59E42),
    statusGreen = Color(0xFF15803D),
    statusYellow = Color(0xFFA16207),
    statusRed = Color(0xFFB91C1C),
)

private val DarkSemantic = FachuanSemanticColors(
    sidebar = Color(0xFF131317),
    sidebarActive = Color(0xFF2B2B34),
    userBubble = Color(0xFF272731),
    border = Color(0xFF363640),
    interactiveBorder = Color(0xFF666674),
    borderStrong = Color(0xFF7A7A86),
    loginAction = Color(0xFF68499C),
    loginActionContent = Color(0xFFFFFFFF),
    brandAccent = Color(0xFFBF9BEC),
    brandWarm = Color(0xFFF59E42),
    statusGreen = Color(0xFF4ADE80),
    statusYellow = Color(0xFFFACC15),
    statusRed = Color(0xFFF87171),
)

val LocalFachuanColors = staticCompositionLocalOf { LightSemantic }

/**
 * 当前是否深色（已计入设置里的外观覆盖）：给 `FachuanBrandMedallion` 等需要区分明暗的
 * 非 Material 控件用，避免它们直接读 `isSystemInDarkTheme()` 绕过外观设置。
 */
val LocalFachuanIsDark = staticCompositionLocalOf { false }

private val LightColors = lightColorScheme(
    primary = Color(0xFF18181B),
    onPrimary = Color(0xFFFFFFFF),
    primaryContainer = Color(0xFFEFEFF5),
    onPrimaryContainer = Color(0xFF18181B),
    secondary = Color(0xFF3D2A63),
    onSecondary = Color(0xFFFFFFFF),
    secondaryContainer = Color(0xFFF2EDF9),
    onSecondaryContainer = Color(0xFF321E4B),
    tertiary = Color(0xFFA16207),
    onTertiary = Color(0xFFFFFFFF),
    tertiaryContainer = Color(0xFFFEFCE8),
    onTertiaryContainer = Color(0xFFA16207),
    background = Color(0xFFFCFCFD),
    onBackground = Color(0xFF18181B),
    surface = Color(0xFFFCFCFD),
    onSurface = Color(0xFF18181B),
    surfaceVariant = Color(0xFFF4F4F6),
    onSurfaceVariant = Color(0xFF52525B),
    surfaceContainerLowest = Color(0xFFFFFFFF),
    surfaceContainerLow = Color(0xFFF8F8FA),
    surfaceContainer = Color(0xFFF4F4F6),
    surfaceContainerHigh = Color(0xFFEFEFF5),
    surfaceContainerHighest = Color(0xFFE5E5EC),
    outline = Color(0xFF7A7A86),
    outlineVariant = Color(0xFFE5E5EA),
    error = Color(0xFFB91C1C),
    onError = Color(0xFFFFFFFF),
    errorContainer = Color(0xFFFEF2F2),
    onErrorContainer = Color(0xFFB91C1C),
)

private val DarkColors = darkColorScheme(
    primary = Color(0xFFECECF0),
    onPrimary = Color(0xFF111114),
    primaryContainer = Color(0xFF272731),
    onPrimaryContainer = Color(0xFFECECF0),
    secondary = Color(0xFFBF9BEC),
    onSecondary = Color(0xFF1E1233),
    secondaryContainer = Color(0xFF321E4B),
    onSecondaryContainer = Color(0xFFECECF0),
    tertiary = Color(0xFFFACC15),
    onTertiary = Color(0xFF17171B),
    tertiaryContainer = Color(0xFF35301B),
    onTertiaryContainer = Color(0xFFFACC15),
    background = Color(0xFF17171B),
    onBackground = Color(0xFFECECF0),
    surface = Color(0xFF17171B),
    onSurface = Color(0xFFECECF0),
    surfaceVariant = Color(0xFF26262D),
    onSurfaceVariant = Color(0xFFA1A1AA),
    surfaceContainerLowest = Color(0xFF131317),
    surfaceContainerLow = Color(0xFF202026),
    surfaceContainer = Color(0xFF26262D),
    surfaceContainerHigh = Color(0xFF272731),
    surfaceContainerHighest = Color(0xFF2B2B34),
    outline = Color(0xFF7A7A86),
    outlineVariant = Color(0xFF363640),
    error = Color(0xFFF87171),
    onError = Color(0xFF111114),
    errorContainer = Color(0xFF38201F),
    onErrorContainer = Color(0xFFFCA5A5),
)

/**
 * 法穿主题。
 *
 * - [dynamicColor] 默认 `false`：品牌语义色（`FachuanSemanticColors`）与 Apple/macOS 端同源，动态取色只替换
 *   M3 `ColorScheme` 且会随壁纸改写 primary/secondary，默认保持品牌一致；需要 Material You 时显式传 `true`
 *   （仅 API 31+ 生效，见 [ThemePolicy.shouldUseDynamicColor]）。
 * - 降低动效：`motionTweenSpec` / `rememberReducedMotion`（`Motion.kt`）遵循系统 `ANIMATOR_DURATION_SCALE`。
 */
@Composable
fun FachuanTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    dynamicColor: Boolean = false,
    content: @Composable () -> Unit,
) {
    val view = LocalView.current
    if (!view.isInEditMode) {
        SideEffect {
            val window = (view.context as? Activity)?.window ?: return@SideEffect
            val controller = WindowCompat.getInsetsController(window, view)
            controller.isAppearanceLightStatusBars = !darkTheme
            controller.isAppearanceLightNavigationBars = !darkTheme
        }
    }
    // 品牌语义色（sidebar / 品牌紫 / 状态色三档 / interactiveBorder）始终固定为跨端同源色板，
    // 即使 dynamicColor=true 也不随壁纸改写；动态取色只影响 Material 组件的 M3 ColorScheme。
    val semantic = if (darkTheme) DarkSemantic else LightSemantic
    val context = LocalContext.current
    val colorScheme = resolveColorScheme(context, darkTheme, dynamicColor)
    CompositionLocalProvider(
        LocalFachuanColors provides semantic,
        LocalFachuanIsDark provides darkTheme,
    ) {
        MaterialTheme(
            colorScheme = colorScheme,
            content = content,
        )
    }
}

@Composable
private fun resolveColorScheme(context: Context, darkTheme: Boolean, dynamicColor: Boolean): ColorScheme {
    val fallback = if (darkTheme) DarkColors else LightColors
    if (!ThemePolicy.shouldUseDynamicColor(dynamicColor, Build.VERSION.SDK_INT)) return fallback
    return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
        dynamicScheme(context, darkTheme) ?: fallback
    } else {
        fallback
    }
}

@RequiresApi(Build.VERSION_CODES.S)
private fun dynamicScheme(context: Context, darkTheme: Boolean): ColorScheme? = runCatching {
    if (darkTheme) dynamicDarkColorScheme(context) else dynamicLightColorScheme(context)
}.getOrNull()
