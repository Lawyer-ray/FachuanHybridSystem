package top.xlaw.fachuan.core.model

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AppearanceModeTest {
    @Test
    fun systemFollowsSystemDarkFlag() {
        assertTrue(AppearanceMode.System.isDark(true))
        assertFalse(AppearanceMode.System.isDark(false))
    }

    @Test
    fun lightAndDarkOverrideSystemFlag() {
        assertFalse(AppearanceMode.Light.isDark(true))
        assertFalse(AppearanceMode.Light.isDark(false))
        assertTrue(AppearanceMode.Dark.isDark(true))
        assertTrue(AppearanceMode.Dark.isDark(false))
    }

    @Test
    fun fromParsesWireValuesCaseInsensitively() {
        assertEquals(AppearanceMode.System, AppearanceMode.from("system"))
        assertEquals(AppearanceMode.Light, AppearanceMode.from("LIGHT"))
        assertEquals(AppearanceMode.Dark, AppearanceMode.from(" dark "))
    }

    @Test
    fun fromUnknownOrBlankFallsBackToSystem() {
        assertEquals(AppearanceMode.System, AppearanceMode.from(null))
        assertEquals(AppearanceMode.System, AppearanceMode.from(""))
        assertEquals(AppearanceMode.System, AppearanceMode.from("sepia"))
    }

    @Test
    fun wireValuesMatchAppleSettingsStore() {
        assertEquals("system", AppearanceMode.System.wire)
        assertEquals("light", AppearanceMode.Light.wire)
        assertEquals("dark", AppearanceMode.Dark.wire)
    }
}
