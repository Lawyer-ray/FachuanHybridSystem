package top.xlaw.fachuan.data

import top.xlaw.fachuan.BuildConfig

/**
 * 应用级配置（Debug 本机栈 / Release 正式域名；REVIEW §7 与 native/apple/README.md 配置表）。
 *
 * 说明：`api_base_url` 与 Web 入口必须同源（lanes/webview.md §4.4），因此两者成对给出。
 */
data class AppConfig(val apiBaseUrl: String, val webBaseUrl: String) {
    val webOrigin: String
        get() = webBaseUrl.trimEnd('/')

    companion object {
        fun fromBuildConfig(): AppConfig = if (BuildConfig.DEBUG) {
            AppConfig(
                apiBaseUrl = "http://127.0.0.1:8002/api/v1",
                webBaseUrl = "http://127.0.0.1:5090",
            )
        } else {
            AppConfig(
                apiBaseUrl = "https://app.xlaw.top/api/v1",
                webBaseUrl = "https://app.xlaw.top",
            )
        }
    }
}
