package top.xlaw.fachuan.debug

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import top.xlaw.fachuan.data.AppConfig

/**
 * 仅 Debug 变体：保存运行期后端/Web 地址覆写与 HUD 开关。
 * 允许手机/平板真机在 `127.0.0.1`（adb reverse）、局域网 IP、线上域名之间免重编译热切换。
 */
object DebugEnvStore {
    private const val PREFS_NAME = "fachuan_debug_prefs"
    private const val KEY_API_BASE = "api_base_url"
    private const val KEY_WEB_BASE = "web_base_url"
    private const val KEY_HUD_VISIBLE = "hud_visible"
    private const val KEY_SHAKE_ENABLED = "shake_enabled"
    private const val KEY_STRICT_DISK = "strict_disk"

    const val LOCAL_API = "http://127.0.0.1:8002/api/v1"
    const val LOCAL_WEB = "http://127.0.0.1:5090"
    const val EMULATOR_API = "http://10.0.2.2:8002/api/v1"
    const val EMULATOR_WEB = "http://10.0.2.2:5090"
    const val PROD_API = "https://app.xlaw.top/api/v1"
    const val PROD_WEB = "https://app.xlaw.top"

    fun resolveConfig(context: Context): AppConfig {
        val prefs = context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
        val api = prefs.getString(KEY_API_BASE, null)?.trim().orEmpty()
        val web = prefs.getString(KEY_WEB_BASE, null)?.trim().orEmpty()
        return if (api.isNotEmpty() && web.isNotEmpty()) {
            AppConfig(apiBaseUrl = api, webBaseUrl = web)
        } else {
            AppConfig.fromBuildConfig()
        }
    }

    @SuppressLint("ApplySharedPref")
    fun saveOverride(context: Context, apiBaseUrl: String, webBaseUrl: String) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .putString(KEY_API_BASE, apiBaseUrl.trim())
            .putString(KEY_WEB_BASE, webBaseUrl.trim())
            .commit()
    }

    @SuppressLint("ApplySharedPref")
    fun clearOverride(context: Context) {
        context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)
            .edit()
            .remove(KEY_API_BASE)
            .remove(KEY_WEB_BASE)
            .commit()
    }

    fun resolvePreset(preset: String?, lanHost: String? = null): Pair<String, String>? = when (preset?.lowercase()) {
        "local", "adb" -> LOCAL_API to LOCAL_WEB

        "emulator", "avd" -> EMULATOR_API to EMULATOR_WEB

        "prod", "release" -> PROD_API to PROD_WEB

        "lan" -> {
            val host = lanHost?.trim()?.removePrefix("http://")?.removePrefix("https://")?.trimEnd('/')
            if (host.isNullOrEmpty()) null else "http://$host:8002/api/v1" to "http://$host:5090"
        }

        else -> null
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

    /** 重启应用进程使 Koin 单例（AppConfig / ApiClient / AuthManager）按新地址重新装配。 */
    fun restartApp(context: Context) {
        val launchIntent = context.packageManager.getLaunchIntentForPackage(context.packageName) ?: return
        launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK)
        context.startActivity(launchIntent)
        Runtime.getRuntime().exit(0)
    }
}
