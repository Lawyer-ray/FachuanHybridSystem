package top.xlaw.fachuan.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

/** 法穿品牌深紫（frontend/public/fachuan.svg 底色 #3D2A63）。 */
private val BrandPurple = Color(0xFF3D2A63)
private val BrandPurpleDark = Color(0xFF1E1233)
private val BrandOrange = Color(0xFFF59E42)

private val LightColors = lightColorScheme(
    primary = BrandPurple,
    secondary = BrandOrange,
)

private val DarkColors = darkColorScheme(
    primary = Color(0xFFCBB8F0),
    primaryContainer = BrandPurpleDark,
    secondary = BrandOrange,
)

@Composable
fun FachuanTheme(darkTheme: Boolean = isSystemInDarkTheme(), content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = if (darkTheme) DarkColors else LightColors,
        content = content,
    )
}
