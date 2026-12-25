package top.xlaw.fachuan.data

import top.xlaw.fachuan.BuildConfig

/**
 * 应用级配置（Debug 本机栈 / Release 正式域名；REVIEW §7 与 native/apple/README.md 配置表）。
 *
 * 说明：
 * - [apiBaseUrl] 供原生 `:core` OkHttp 直连后端；
 * - [webApiBaseUrl] 供 WebView `localStorage.api_base_url` 使用，**必须与 [webBaseUrl] 同源**
 *   （Debug 走 Vite proxy `5090/api/v1`，禁止跨源直连 `8002`，否则下载票据与 fetch 刷新拦截均失效；CONTRACT §5.1）。
 */
data class AppConfig(val apiBaseUrl: String, val webBaseUrl: String) {
    val webOrigin: String
        get() = webBaseUrl.trimEnd('/')

    val webApiBaseUrl: String
        get() = "${webBaseUrl.trimEnd('/')}/api/v1"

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
