package top.xlaw.fachuan.ui.settings

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 设置页动态取色开关的纯逻辑单测（G4）：
 * 开关可用性只与 API 31+ 有关；低版本禁用并给出明确说明；testTag 稳定可作 Maestro 锚点。
 */
class SettingsSheetDynamicColorTest {
    @Test
    fun dynamicColorOnlyAvailableOnApi31AndAbove() {
        assertFalse(isDynamicColorAvailable(26))
        assertFalse(isDynamicColorAvailable(30))
        assertTrue(isDynamicColorAvailable(31))
        assertTrue(isDynamicColorAvailable(33))
        assertTrue(isDynamicColorAvailable(36))
    }

    @Test
    fun descriptionExplainsBrandColorStaysWhenSupported() {
        val supported = dynamicColorDescription(supported = true)
        assertTrue(supported.contains("Material"))
        assertTrue(supported.contains("品牌紫"))
        assertFalse(supported.contains("不支持"))
    }

    @Test
    fun descriptionExplainsApiRequirementWhenUnsupported() {
        val unsupported = dynamicColorDescription(supported = false)
        assertTrue(unsupported.contains("Android 12+"))
        assertTrue(unsupported.contains("不支持"))
    }

    @Test
    fun switchTagStaysStableForUiTests() {
        assertEquals("settings.appearance.dynamicColor", SETTINGS_DYNAMIC_COLOR_SWITCH_TAG)
    }
}
