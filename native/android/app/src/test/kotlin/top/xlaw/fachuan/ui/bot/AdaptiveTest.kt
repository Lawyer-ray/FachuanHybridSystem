package top.xlaw.fachuan.ui.bot

import androidx.window.core.layout.WindowSizeClass
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AdaptiveTest {
    private fun twoPane(width: Int, height: Int): Boolean {
        val size = WindowSizeClass(minWidthDp = width, minHeightDp = height)
        return isTwoPane(size, size)
    }

    @Test
    fun expandedWidthAndMediumHeightIsTwoPane() {
        assertTrue(twoPane(840, 480))
    }

    @Test
    fun expandedWidthWithCompactHeightIsSinglePane() {
        assertFalse(twoPane(840, 479))
    }

    @Test
    fun mediumWidthIsSinglePane() {
        assertFalse(twoPane(839, 900))
    }

    @Test
    fun largeAndExtraLargeWidthRemainTwoPane() {
        assertTrue(twoPane(1200, 480))
        assertTrue(twoPane(1600, 900))
    }

    @Test
    fun compactPhoneIsSinglePane() {
        assertFalse(twoPane(360, 640))
    }
}
