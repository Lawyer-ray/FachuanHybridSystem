package top.xlaw.fachuan.ui.theme

/**
 * 对比度令牌与 WCAG 2.x 计算（纯 JVM，无 Android 依赖，单测见 `ThemeContrastTest`）。
 *
 * 质检（QUALITY §6）实测两处不达标：
 * - 输入框占位符 `onSurfaceVariant.copy(alpha = 0.75)` 在浅色白底仅 **4.04:1**（< 4.5:1）；
 * - 深色输入胶囊边框 `#363640` 落在 `#17171B` 背景上仅 **1.50:1**（< 3:1，WCAG 1.4.11 非文本对比）。
 *
 * 本文件只提供 token 与可验证的算式；占位符/输入胶囊的消费点在 `BotChatScreen`（不在本批文件所有权内），
 * 因此新增 [FachuanSemanticColors.interactiveBorder] 供其后续接线，并把占位符目标 alpha 固化在
 * [FachuanContrastTokens.PlaceholderAlpha]（0.85，浅色白底约 5.1:1 / 5.2:1）。
 */
@Suppress("ktlint:standard:property-naming")
internal object FachuanContrastTokens {
    // RGB（0xRRGGBB），WCAG 计算不需要 alpha 通道。
    const val LightSurfaceRgb: Int = 0xFCFCFD
    const val LightSurfaceContainerLowestRgb: Int = 0xFFFFFF
    const val LightOnSurfaceVariantRgb: Int = 0x52525B
    const val LightInteractiveBorderRgb: Int = 0x7A7A86

    const val DarkSurfaceRgb: Int = 0x17171B
    const val DarkSurfaceContainerLowestRgb: Int = 0x131317
    const val DarkOnSurfaceVariantRgb: Int = 0xA1A1AA
    const val DarkLegacyBorderRgb: Int = 0x363640
    const val DarkInteractiveBorderRgb: Int = 0x666674

    /** 占位符目标 alpha（浅色白底约 5.1:1，满足 WCAG 4.5:1）。 */
    const val PlaceholderAlpha: Float = 0.85f

    /** 旧实现 alpha（仅用于回归断言：0.75 时 4.04:1 不达标）。 */
    const val LegacyPlaceholderAlpha: Float = 0.75f

    /** 非文本控件边界的最低对比度（WCAG 1.4.11）。 */
    const val MinNonTextContrast: Double = 3.0

    /** 正文/占位符的最低对比度（WCAG 1.4.3 AA）。 */
    const val MinNormalTextContrast: Double = 4.5
}

/** WCAG 2.x 相对亮度与对比度（纯函数）。 */
internal object WcagContrast {
    /** 取 sRGB 0xRRGGBB 的相对亮度（0..1）。 */
    fun relativeLuminance(rgb: Int): Double {
        val r = linearize(((rgb shr 16) and 0xFF) / 255.0)
        val g = linearize(((rgb shr 8) and 0xFF) / 255.0)
        val b = linearize((rgb and 0xFF) / 255.0)
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    }

    /** 两色对比度（1..21）。 */
    fun contrastRatio(rgbA: Int, rgbB: Int): Double {
        val la = relativeLuminance(rgbA)
        val lb = relativeLuminance(rgbB)
        val hi = maxOf(la, lb)
        val lo = minOf(la, lb)
        return (hi + 0.05) / (lo + 0.05)
    }

    /** 把半透明前景 `fgRgb + alpha` 叠到不透明背景 `bgRgb` 上，返回合成后的 0xRRGGBB。 */
    fun blendOver(fgRgb: Int, bgRgb: Int, alpha: Float): Int {
        val a = alpha.coerceIn(0f, 1f)
        val fgR = (fgRgb shr 16) and 0xFF
        val fgG = (fgRgb shr 8) and 0xFF
        val fgB = fgRgb and 0xFF
        val bgR = (bgRgb shr 16) and 0xFF
        val bgG = (bgRgb shr 8) and 0xFF
        val bgB = bgRgb and 0xFF
        val r = (fgR * a + bgR * (1f - a)).toInt().coerceIn(0, 255)
        val g = (fgG * a + bgG * (1f - a)).toInt().coerceIn(0, 255)
        val b = (fgB * a + bgB * (1f - a)).toInt().coerceIn(0, 255)
        return (r shl 16) or (g shl 8) or b
    }

    private fun linearize(channel: Double): Double =
        if (channel <= 0.03928) channel / 12.92 else Math.pow((channel + 0.055) / 1.055, 2.4)
}
