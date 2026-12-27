package top.xlaw.fachuan.ui.theme

/**
 * 主题策略纯函数（JVM 单测见 `ThemePolicyTest`）。
 *
 * 动态取色（Material You，API 31+）默认关闭：法穿的品牌语义（`FachuanSemanticColors`：品牌紫仅用于
 * 登录主按钮/徽章、Zinc 中性画布、状态色三档）与 Apple/macOS 端严格同源，动态色只替换 M3
 * `ColorScheme` 且会按壁纸改写 primary/secondary，破坏跨端一致性。`FachuanTheme(dynamicColor = true)`
 * 留给未来「跟随壁纸」实验开关；默认 false 时观感与之前完全一致。
 */
internal object ThemePolicy {
    const val MIN_DYNAMIC_COLOR_SDK: Int = 31 // Build.VERSION_CODES.S

    fun shouldUseDynamicColor(requested: Boolean, sdkInt: Int): Boolean = requested && isDynamicColorSupported(sdkInt)

    /** 当前系统是否支持动态取色（Android 12 / API 31+），供设置页开关的可用态使用。 */
    fun isDynamicColorSupported(sdkInt: Int): Boolean = sdkInt >= MIN_DYNAMIC_COLOR_SDK
}
