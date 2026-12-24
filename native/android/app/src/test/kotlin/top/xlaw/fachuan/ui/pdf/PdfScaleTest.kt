package top.xlaw.fachuan.ui.pdf

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * [scaleHeightPx] 的 JVM 单测（对齐 REVIEW §2.3「PDF：MVP 用框架 PdfRenderer + 自写 Compose 分页预览」：
 * 纯比例计算与 Android 解耦，覆盖等比、四舍五入、下限 1 与上限 8192）。
 */
class PdfScaleTest {
    @Test
    fun portraitPageScalesProportionallyToTargetWidth() {
        // A4（595x842 point）渲染到 1190px 宽时高度正好翻倍。
        assertEquals(1684, scaleHeightPx(widthPx = 595, heightPx = 842, targetWidthPx = 1190))
        assertEquals(400, scaleHeightPx(widthPx = 600, heightPx = 800, targetWidthPx = 300))
        assertEquals(200, scaleHeightPx(widthPx = 200, heightPx = 100, targetWidthPx = 400))
        assertEquals(595, scaleHeightPx(widthPx = 842, heightPx = 595, targetWidthPx = 842))
    }

    @Test
    fun roundsScaledHeightToNearestPixel() {
        // 595 * 764 / 842 = 539.857... -> 540
        assertEquals(540, scaleHeightPx(widthPx = 842, heightPx = 595, targetWidthPx = 764))
        // 3 * 2 / 4 = 1.5 -> 2（半值向上取整）
        assertEquals(2, scaleHeightPx(widthPx = 4, heightPx = 3, targetWidthPx = 2))
        // 5 * 2 / 3 = 3.333... -> 3
        assertEquals(3, scaleHeightPx(widthPx = 3, heightPx = 5, targetWidthPx = 2))
    }

    @Test
    fun clampsToLowerBoundOfOnePixel() {
        // 0.0001px 的等比高度在整数像素下至少为 1。
        assertEquals(1, scaleHeightPx(widthPx = 10_000, heightPx = 1, targetWidthPx = 1))
        assertEquals(1, scaleHeightPx(widthPx = 1000, heightPx = 1, targetWidthPx = 1))
    }

    @Test
    fun nonPositiveInputsFallBackToLowerBound() {
        assertEquals(1, scaleHeightPx(widthPx = 0, heightPx = 842, targetWidthPx = 100))
        assertEquals(1, scaleHeightPx(widthPx = -1, heightPx = 842, targetWidthPx = 100))
        assertEquals(1, scaleHeightPx(widthPx = 595, heightPx = 0, targetWidthPx = 100))
        assertEquals(1, scaleHeightPx(widthPx = 595, heightPx = -1, targetWidthPx = 100))
        assertEquals(1, scaleHeightPx(widthPx = 595, heightPx = 842, targetWidthPx = 0))
        assertEquals(1, scaleHeightPx(widthPx = 595, heightPx = 842, targetWidthPx = -10))
    }

    @Test
    fun clampsToUpperBoundOf8192Pixels() {
        assertEquals(8192, scaleHeightPx(widthPx = 100, heightPx = 100_000, targetWidthPx = 100))
        assertEquals(8192, scaleHeightPx(widthPx = 595, heightPx = 842, targetWidthPx = 100_000))
        assertEquals(MAX_RENDER_DIMENSION_PX, scaleHeightPx(widthPx = 1, heightPx = 1, targetWidthPx = 100_000))
    }

    @Test
    fun largeDimensionsDoNotOverflowIntMultiplication() {
        // Int 相乘会溢出成负数/小数；Long 计算后仍应正确命中上限 8192。
        assertEquals(8192, scaleHeightPx(widthPx = 1, heightPx = 1_000_000, targetWidthPx = 1_000_000))
        assertEquals(8192, scaleHeightPx(widthPx = 1, heightPx = Int.MAX_VALUE, targetWidthPx = Int.MAX_VALUE))
    }
}
