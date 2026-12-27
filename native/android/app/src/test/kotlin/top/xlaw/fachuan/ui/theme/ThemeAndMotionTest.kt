package top.xlaw.fachuan.ui.theme

import androidx.compose.ui.graphics.vector.ImageVector
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 主题层纯逻辑单测：
 * - WCAG 对比度计算与两处不达标回归（占位符 alpha 0.85 vs 旧 0.75；深色输入胶囊 interactiveBorder >= 3:1）；
 * - 降低动效（系统 ANIMATOR_DURATION_SCALE = 0 时 duration 归零）；
 * - 动态取色 SDK 门禁（默认关闭，仅 API 31+ 且显式请求才启用）；
 * - FachuanIcons 方向性图标 autoMirrored。
 */
class ThemeAndMotionTest {
    // ── WCAG 对比度 ──────────────────────────────────────────────────────

    @Test
    fun wcagContrastKnownReferenceValues() {
        // 黑白对比 = 21:1；同色 = 1:1
        assertEquals(21.0, WcagContrast.contrastRatio(0x000000, 0xFFFFFF), 1e-6)
        assertEquals(1.0, WcagContrast.contrastRatio(0x7A7A86, 0x7A7A86), 1e-6)
        // 对称性
        assertEquals(
            WcagContrast.contrastRatio(0xFCFCFD, 0x18181B),
            WcagContrast.contrastRatio(0x18181B, 0xFCFCFD),
            1e-9,
        )
    }

    @Test
    fun placeholderAlpha085MeetsWcagAAOnLightSurfaces() {
        val blended = WcagContrast.blendOver(
            FachuanContrastTokens.LightOnSurfaceVariantRgb,
            FachuanContrastTokens.LightSurfaceContainerLowestRgb,
            FachuanContrastTokens.PlaceholderAlpha,
        )
        val ratio = WcagContrast.contrastRatio(blended, FachuanContrastTokens.LightSurfaceContainerLowestRgb)
        assertTrue("0.85 占位符白底对比度应 >= 4.5:1，实际 $ratio", ratio >= FachuanContrastTokens.MinNormalTextContrast)
        assertTrue(ratio >= 5.0)
    }

    @Test
    fun legacyPlaceholderAlpha075WasBelowWcagAA() {
        // 回归钉：旧实现 0.75 白底仅 4.04:1，不达标；0.85 修复
        val blended = WcagContrast.blendOver(
            FachuanContrastTokens.LightOnSurfaceVariantRgb,
            FachuanContrastTokens.LightSurfaceContainerLowestRgb,
            FachuanContrastTokens.LegacyPlaceholderAlpha,
        )
        val ratio = WcagContrast.contrastRatio(blended, FachuanContrastTokens.LightSurfaceContainerLowestRgb)
        assertTrue(ratio < FachuanContrastTokens.MinNormalTextContrast)
        assertEquals(4.04, ratio, 0.05)
    }

    @Test
    fun darkLegacyBorderWasBelowNonTextContrastAndInteractiveBorderFixesIt() {
        val legacy = WcagContrast.contrastRatio(
            FachuanContrastTokens.DarkLegacyBorderRgb,
            FachuanContrastTokens.DarkSurfaceRgb,
        )
        assertTrue("旧深色 border #363640 对比度 $legacy 应 < 3:1", legacy < FachuanContrastTokens.MinNonTextContrast)
        val fixed = WcagContrast.contrastRatio(
            FachuanContrastTokens.DarkInteractiveBorderRgb,
            FachuanContrastTokens.DarkSurfaceRgb,
        )
        assertTrue(
            "新深色 interactiveBorder #666674 对比度 $fixed 应 >= 3:1",
            fixed >= FachuanContrastTokens.MinNonTextContrast,
        )
        val fixedOnLowest = WcagContrast.contrastRatio(
            FachuanContrastTokens.DarkInteractiveBorderRgb,
            FachuanContrastTokens.DarkSurfaceContainerLowestRgb,
        )
        assertTrue(fixedOnLowest >= FachuanContrastTokens.MinNonTextContrast)
    }

    @Test
    fun lightInteractiveBorderMeetsNonTextContrast() {
        val ratio = WcagContrast.contrastRatio(
            FachuanContrastTokens.LightInteractiveBorderRgb,
            FachuanContrastTokens.LightSurfaceRgb,
        )
        assertTrue(ratio >= FachuanContrastTokens.MinNonTextContrast)
    }

    @Test
    fun blendOverClampsAndTreatsFullAlphaAsOpaque() {
        assertEquals(0x52525B, WcagContrast.blendOver(0x52525B, 0xFFFFFF, 1f))
        assertEquals(0xFFFFFF, WcagContrast.blendOver(0x52525B, 0xFFFFFF, 0f))
        assertEquals(0x52525B, WcagContrast.blendOver(0x52525B, 0xFFFFFF, 2f))
        assertEquals(0xFFFFFF, WcagContrast.blendOver(0x52525B, 0xFFFFFF, -1f))
    }

    // ── 降低动效 ─────────────────────────────────────────────────────────

    @Test
    fun reducedMotionZeroesDuration() {
        assertEquals(0, MotionPolicy.durationMillis(160, 0f))
        assertEquals(0, MotionPolicy.durationMillis(160, -1f))
        assertTrue(MotionPolicy.isReducedMotion(0f))
        assertFalse(MotionPolicy.isReducedMotion(1f))
    }

    @Test
    fun normalMotionScalesDurationProportionally() {
        assertEquals(160, MotionPolicy.durationMillis(160, 1f))
        assertEquals(80, MotionPolicy.durationMillis(160, 0.5f))
        assertEquals(320, MotionPolicy.durationMillis(160, 2f))
        assertEquals(1, MotionPolicy.durationMillis(160, 0.001f))
        assertEquals(0, MotionPolicy.durationMillis(0, 1f))
        assertEquals(0, MotionPolicy.durationMillis(-10, 1f))
        assertEquals(0, MotionPolicy.durationMillis(160, 0.5f.times(0f)))
    }

    @Test
    fun nonFiniteScaleIsTreatedAsReducedMotion() {
        assertEquals(0, MotionPolicy.durationMillis(160, Float.NaN))
        assertEquals(0, MotionPolicy.durationMillis(160, Float.POSITIVE_INFINITY))
        assertTrue(MotionPolicy.isReducedMotion(Float.NaN))
    }

    @Test
    fun usesSnapWhenReducedMotionOrZeroBaseDuration() {
        // 「移除动画」/非法缩放/基准时长非正 → snap()，不播 tween
        assertTrue(MotionPolicy.usesSnap(160, 0f))
        assertTrue(MotionPolicy.usesSnap(160, -1f))
        assertTrue(MotionPolicy.usesSnap(160, Float.NaN))
        assertTrue(MotionPolicy.usesSnap(0, 1f))
        assertTrue(MotionPolicy.usesSnap(-10, 1f))
        // 正常缩放 → 仍走 tween
        assertFalse(MotionPolicy.usesSnap(160, 1f))
        assertFalse(MotionPolicy.usesSnap(160, 0.5f))
    }

    // ── 动态取色门禁 ─────────────────────────────────────────────────────

    @Test
    fun dynamicColorRequiresExplicitRequestAndApi31() {
        assertFalse(ThemePolicy.shouldUseDynamicColor(requested = false, sdkInt = 34))
        assertFalse(ThemePolicy.shouldUseDynamicColor(requested = true, sdkInt = 30))
        assertTrue(ThemePolicy.shouldUseDynamicColor(requested = true, sdkInt = 31))
        assertTrue(ThemePolicy.shouldUseDynamicColor(requested = true, sdkInt = 36))
    }

    @Test
    fun dynamicColorSupportMatchesApi31Boundary() {
        assertFalse(ThemePolicy.isDynamicColorSupported(26))
        assertFalse(ThemePolicy.isDynamicColorSupported(30))
        assertTrue(ThemePolicy.isDynamicColorSupported(31))
        assertTrue(ThemePolicy.isDynamicColorSupported(34))
    }

    // ── 图标 autoMirrored ────────────────────────────────────────────────

    @Test
    fun directionalIconsAreAutoMirrored() {
        // 方向语义图标：RTL 下需镜像
        assertTrue(FachuanIcons.Menu.autoMirror)
        assertTrue(FachuanIcons.SendArrow.autoMirror)
        assertTrue(FachuanIcons.Logout.autoMirror)
        assertTrue(FachuanIcons.NewChat.autoMirror)
        assertTrue(FachuanIcons.Refresh.autoMirror)
        // 对称/非方向图标不应镜像
        assertFalse(FachuanIcons.Close.autoMirror)
        assertFalse(FachuanIcons.Attach.autoMirror)
        assertFalse(FachuanIcons.ChevronDown.autoMirror)
        assertFalse(FachuanIcons.ThumbUp.autoMirror)
        assertTrue(
            listOf(
                FachuanIcons.Menu,
                FachuanIcons.Refresh,
                FachuanIcons.NewChat,
                FachuanIcons.SendArrow,
                FachuanIcons.Logout,
            ).all { it is ImageVector },
        )
    }
}
