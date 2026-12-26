package top.xlaw.fachuan.core.model

/**
 * 应用外观模式（对齐 Apple `SettingsStore.appearance` 的 "system" / "light" / "dark" 三态）。
 *
 * 纯函数 [isDark] 供 `FachuanTheme` 与 WebView 深浅色脚本共用：手动浅/深覆盖优先于系统外观。
 */
enum class AppearanceMode(val wire: String) {
    System("system"),
    Light("light"),
    Dark("dark"),
    ;

    fun isDark(systemDark: Boolean): Boolean = when (this) {
        System -> systemDark
        Light -> false
        Dark -> true
    }

    companion object {
        /** 未知/空值一律回落「跟随系统」（与 Apple `nonEmpty(storedAppearance) ?? "system"` 同口径）。 */
        fun from(raw: String?): AppearanceMode {
            val value = raw?.trim()?.lowercase().orEmpty()
            return entries.firstOrNull { it.wire == value } ?: System
        }
    }
}
