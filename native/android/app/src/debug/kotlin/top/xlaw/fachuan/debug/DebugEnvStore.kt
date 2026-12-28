package top.xlaw.fachuan.debug

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import top.xlaw.fachuan.data.AppConfig
import java.net.URI
import java.util.Locale

/**
 * 仅 Debug 变体：保存运行期后端/Web 地址覆写与 HUD 开关。
 * 允许手机/平板真机在 `127.0.0.1`（adb reverse）、模拟器网关（10.0.2.2）与线上域名之间免重编译热切换。
 *
 * C-05 安全边界：
 * - 只接受 http / https 绝对地址，拒绝 userinfo / query / fragment / 非 http(s)；
 * - 非回环地址禁止明文 http（`http://app.xlaw.top`、`http://8.8.8.8` 一律拒绝，防公网/恶意 Wi-Fi MITM）；
 *   明文 http 仅允许回环（127.0.0.1 / localhost / ::1）与 RFC1918/链路本地私网（10/8、172.16/12、
 *   192.168/16、169.254/16、fc00::/7、fe80::/10）以及模拟器网关 10.0.2.2；
 * - `network_security_config.xml` 同时把全局明文关掉，只放行 127.0.0.1 / localhost / 10.0.2.2
 *   （所以私网 LAN 的 http 地址虽能通过本校验，仍会被系统网络栈拦截——真机联调请用 adb reverse 或 HTTPS）；
 * - 启动时读到历史遗留的非法覆写一律忽略并回落到 BuildConfig 默认配置（fail-closed）。
 *
 * C-15（Debug 包禁止连生产域）：Debug 包是联调包，WebView 远程调试/调试广播等能力只在该包里存在，
 * 若允许切到线上 `app.xlaw.top` 会把真实律师账号 token 暴露给调试包与测试设备；因此本对象
 * （连同 `DebugSheet` 预设与 `set_env` 广播）**无条件拒绝**生产域与历史残留的生产域覆写。
 */
object DebugEnvStore {
    private const val PREFS_NAME = "fachuan_debug_prefs"
    private const val KEY_API_BASE = "api_base_url"
    private const val KEY_WEB_BASE = "web_base_url"
    private const val KEY_HUD_VISIBLE = "hud_visible"
    private const val KEY_SHAKE_ENABLED = "shake_enabled"
    private const val KEY_STRICT_DISK = "strict_disk"
    private const val KEY_WEBVIEW_REMOTE_DEBUG = "webview_remote_debug"

    /** 生产部署域名（Debug 包禁止访问，C-15）；比较时小写并去末尾点。 */
    val FORBIDDEN_PROD_HOSTS: Set<String> = setOf("app.xlaw.top")

    const val LOCAL_API = "http://127.0.0.1:8002/api/v1"
    const val LOCAL_WEB = "http://127.0.0.1:5090"
    const val EMULATOR_API = "http://10.0.2.2:8002/api/v1"
    const val EMULATOR_WEB = "http://10.0.2.2:5090"
    const val PROD_API = "https://app.xlaw.top/api/v1"
    const val PROD_WEB = "https://app.xlaw.top"

    fun resolveConfig(context: Context): AppConfig {
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val api = prefs.getString(KEY_API_BASE, null)
        val web = prefs.getString(KEY_WEB_BASE, null)
        return resolveOverride(api, web, AppConfig.fromBuildConfig())
    }

    /** 纯函数：仅当历史覆写合法时才使用，否则回落默认配置（不回显、不半信半疑）。 */
    fun resolveOverride(apiBaseUrl: String?, webBaseUrl: String?, fallback: AppConfig): AppConfig {
        val api = apiBaseUrl?.trim().orEmpty()
        val web = webBaseUrl?.trim().orEmpty()
        if (api.isEmpty() || web.isEmpty() || validateOverride(api, web) != null) return fallback
        return AppConfig(apiBaseUrl = api.trimEnd('/'), webBaseUrl = web.trimEnd('/'))
    }

    /** `set_env` 指令的解析/校验决策：成功时 [resolved] 非空且 [issue] 为 null，失败时 [issue] 非空。 */
    data class SetEnvDecision(val resolved: Pair<String, String>?, val issue: String?) {
        /** 只有「已解析 + 校验通过（issue 为 null）」才算成功；避免 null 被 elvis 误判为失败。 */
        val succeeded: Boolean get() = resolved != null && issue == null
    }

    /**
     * 纯函数：解析 `set_env` 指令的 preset / api+web 覆写并校验。
     *
     * 注意：不能把 `resolved?.let { validateOverride(...) } ?: "无效环境参数"` 写成一行——
     * 校验通过时 `validateOverride` 返回 null，elvis 会把「成功」误判成「无效环境参数」，
     * 导致 `set_env` 恒返回 `invalid_env`（N-R8-02）。这里显式区分「未解析」与「已解析但校验失败」。
     */
    fun decideSetEnv(preset: String?, lanHost: String?, apiBaseUrl: String?, webBaseUrl: String?): SetEnvDecision {
        val resolved = resolvePreset(preset, lanHost)
            ?: if (!apiBaseUrl.isNullOrBlank() && !webBaseUrl.isNullOrBlank()) {
                apiBaseUrl to webBaseUrl
            } else {
                null
            }
        val issue = if (resolved == null) {
            "无效环境参数"
        } else {
            validateOverride(resolved.first, resolved.second)
        }
        return SetEnvDecision(resolved = resolved, issue = issue)
    }

    /**
     * 校验一组 API/Web 覆写地址；合法返回 null，非法返回可读原因（不回显输入本体）。
     * 规则与 Apple `DeploymentURLValidator` / Windows `DeploymentUrl` / Linux `deployment.rs` 同口径。
     */
    fun validateOverride(apiBaseUrl: String, webBaseUrl: String): String? {
        validateOne(apiBaseUrl, "API 地址")?.let { return it }
        validateOne(webBaseUrl, "Web 地址")?.let { return it }
        return null
    }

    @SuppressLint("ApplySharedPref")
    fun saveOverride(context: Context, apiBaseUrl: String, webBaseUrl: String): Boolean {
        if (validateOverride(apiBaseUrl, webBaseUrl) != null) return false
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_API_BASE, apiBaseUrl.trim().trimEnd('/'))
            .putString(KEY_WEB_BASE, webBaseUrl.trim().trimEnd('/'))
            .commit()
        return true
    }

    @SuppressLint("ApplySharedPref")
    fun clearOverride(context: Context) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .remove(KEY_API_BASE)
            .remove(KEY_WEB_BASE)
            .commit()
    }

    /**
     * 解析快速预设。C-15：`prod` / `release` 预设已从 Debug 包移除，不再返回生产域地址。
     */
    fun resolvePreset(preset: String?, lanHost: String? = null): Pair<String, String>? = when (preset?.lowercase()) {
        "local", "adb" -> LOCAL_API to LOCAL_WEB

        "emulator", "avd" -> EMULATOR_API to EMULATOR_WEB

        "lan" -> {
            val host = lanHost?.trim()?.removePrefix("http://")?.removePrefix("https://")?.trimEnd('/')
            if (host.isNullOrEmpty()) {
                null
            } else {
                // LAN 预设固定走 http，因此只允许私网/回环地址（公网域名/公网 IP 会被校验拒绝）。
                val api = "http://$host:8002/api/v1"
                val web = "http://$host:5090"
                if (validateOverride(api, web) == null) api to web else null
            }
        }

        else -> null
    }

    private fun validateOne(raw: String, label: String): String? {
        val trimmed = raw.trim()
        if (trimmed.isEmpty()) return "$label 不能为空"
        if (trimmed.any { it.isWhitespace() || it.isISOControl() }) return "$label 格式不正确"
        val uri = runCatching { URI(trimmed) }.getOrNull() ?: return "$label 格式不正确"
        val scheme = uri.scheme?.lowercase(Locale.ROOT).orEmpty()
        if (scheme != "http" && scheme != "https") return "$label 只支持 http / https"
        if (!uri.rawUserInfo.isNullOrEmpty()) return "$label 不能包含用户名或密码"
        if (!uri.rawQuery.isNullOrEmpty() || !uri.rawFragment.isNullOrEmpty()) return "$label 不能包含 ? 或 #"
        val host = uri.host?.lowercase(Locale.ROOT).orEmpty().trimEnd('.')
        if (host.isEmpty()) return "$label 缺少主机名"
        if (host in FORBIDDEN_PROD_HOSTS) {
            return "$label 不能指向生产域（Debug 包禁止连接线上环境，C-15）"
        }
        if (uri.port == 0) return "$label 端口无效"
        if (scheme == "http" && !isLocalOrPrivateHost(host)) {
            return "$label 非本机地址必须使用 https（明文 http 仅允许回环/私网）"
        }
        return null
    }

    /** 回环 / 私网 / 链路本地主机判定（纯字符串，不触发 DNS 解析）。 */
    internal fun isLocalOrPrivateHost(host: String): Boolean {
        val h = host.lowercase(Locale.ROOT).trim('[', ']')
        if (h == "localhost" || h.endsWith(".local")) return true
        if (h.contains(':')) {
            // IPv6 字面量：::1 回环、fc00::/7 唯一本地、fe80::/10 链路本地。
            return h == "::1" || h.startsWith("fc") || h.startsWith("fd") || h.startsWith("fe80:")
        }
        // 必须严格是四段十进制 IPv4，避免把 127.evil.com / fc-host.example 这类普通域名误判为内网。
        val parts = h.split('.')
        if (parts.size != 4) return false
        val octets = parts.map { part -> part.toIntOrNull()?.takeIf { it in 0..255 } ?: return false }
        return when {
            octets[0] == 127 -> true
            octets[0] == 10 -> true
            octets[0] == 172 && octets[1] in 16..31 -> true
            octets[0] == 192 && octets[1] == 168 -> true
            octets[0] == 169 && octets[1] == 254 -> true
            else -> false
        }
    }

    fun isHudVisible(context: Context): Boolean =
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).getBoolean(KEY_HUD_VISIBLE, false)

    fun setHudVisible(context: Context, visible: Boolean) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putBoolean(KEY_HUD_VISIBLE, visible)
            .apply()
    }

    fun isShakeEnabled(context: Context): Boolean =
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).getBoolean(KEY_SHAKE_ENABLED, true)

    fun setShakeEnabled(context: Context, enabled: Boolean) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putBoolean(KEY_SHAKE_ENABLED, enabled)
            .apply()
    }

    fun isStrictDiskEnabled(context: Context): Boolean =
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE).getBoolean(KEY_STRICT_DISK, false)

    fun setStrictDiskEnabled(context: Context, enabled: Boolean) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putBoolean(KEY_STRICT_DISK, enabled)
            .apply()
    }

    /**
     * WebView 远程调试（CDP）开关（安全审计 C-23）：**默认关**；只在 Debug 包里由调试台显式开启，
     * 开启后需重启进程才生效（`setWebContentsDebuggingEnabled` 为进程级静态开关）。
     */
    fun isWebViewRemoteDebuggingEnabled(context: Context): Boolean =
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .getBoolean(KEY_WEBVIEW_REMOTE_DEBUG, false)

    @SuppressLint("ApplySharedPref")
    fun setWebViewRemoteDebuggingEnabled(context: Context, enabled: Boolean) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putBoolean(KEY_WEBVIEW_REMOTE_DEBUG, enabled)
            .commit()
    }

    /** 重启应用进程使 Koin 单例（AppConfig / ApiClient / AuthManager）按新地址重新装配。 */
    fun restartApp(context: Context) {
        val launchIntent = context.packageManager.getLaunchIntentForPackage(context.packageName) ?: return
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
        context.startActivity(launchIntent)
        Runtime.getRuntime().exit(0)
    }
}
