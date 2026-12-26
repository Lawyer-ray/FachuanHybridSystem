package top.xlaw.fachuan.debug

import android.content.Intent
import android.net.Uri
import top.xlaw.fachuan.BuildConfig

/**
 * 仅 Debug 变体：跨端对齐的调试指令模型（支持 `adb broadcast` 与 `fachuan-debug://` 两种入口）。
 */
sealed interface DebugCommand {
    data class Login(val username: String, val password: String) : DebugCommand

    data object Logout : DebugCommand

    data class SetEnv(
        val preset: String? = null,
        val apiBaseUrl: String? = null,
        val webBaseUrl: String? = null,
        val lanHost: String? = null,
        val restart: Boolean = true,
    ) : DebugCommand

    data class Nav(val target: String) : DebugCommand

    data class DeepLink(val uri: String) : DebugCommand

    data class Share(val text: String, val subject: String? = null) : DebugCommand

    data class Theme(val mode: String) : DebugCommand

    data class Mock(val kind: String) : DebugCommand

    data object ExpireToken : DebugCommand

    data class ClearCache(val target: String) : DebugCommand

    data class Hud(val visible: Boolean) : DebugCommand

    data object WebReload : DebugCommand

    data object WebProbe : DebugCommand

    data object DumpState : DebugCommand

    data object UiTree : DebugCommand

    data class TapTag(val query: String, val performClick: Boolean = false) : DebugCommand

    data class Jank(val reset: Boolean = false) : DebugCommand
}

/** 纯解析器：从键值 Map、ADB Intent Extras 或 `fachuan-debug://` URI 产出 [DebugCommand]。 */
object DebugCommandParser {
    val ACTION_DEBUG: String = "${BuildConfig.APPLICATION_ID}.DEBUG"
    const val SCHEME_DEBUG = "fachuan-debug"

    private val EXTRA_KEYS = listOf(
        "user",
        "pass",
        "preset",
        "api",
        "web",
        "host",
        "restart",
        "target",
        "query",
        "click",
        "reset",
        "uri",
        "text",
        "subject",
        "mode",
        "kind",
        "visible",
    )

    fun extractToken(intent: Intent?): String? {
        if (intent == null) return null
        intent.data?.takeIf { it.scheme == SCHEME_DEBUG }?.let { uri ->
            return uri.getQueryParameter("token")
        }
        return intent.getStringExtra("token")
    }

    fun extractToken(uri: Uri?): String? = uri?.takeIf { it.scheme == SCHEME_DEBUG }?.getQueryParameter("token")

    fun parseFromIntent(intent: Intent?): DebugCommand? {
        if (intent == null) return null
        val data = intent.data
        if (data != null && data.scheme == SCHEME_DEBUG) {
            return parseFromUri(data)
        }
        val cmd = intent.getStringExtra("cmd")?.trim()?.lowercase() ?: return null
        val params = buildMap {
            EXTRA_KEYS.forEach { key ->
                intent.getStringExtra(key)?.let { put(key, it) }
            }
            if (intent.hasExtra("visible") && !containsKey("visible")) {
                put("visible", intent.getBooleanExtra("visible", false).toString())
            }
            if (intent.hasExtra("restart") && !containsKey("restart")) {
                put("restart", intent.getBooleanExtra("restart", true).toString())
            }
            if (intent.hasExtra("click") && !containsKey("click")) {
                put("click", intent.getBooleanExtra("click", false).toString())
            }
            if (intent.hasExtra("reset") && !containsKey("reset")) {
                put("reset", intent.getBooleanExtra("reset", false).toString())
            }
        }
        return parse(cmd, params)
    }

    fun parseFromUri(uri: Uri?): DebugCommand? {
        if (uri == null || uri.scheme != SCHEME_DEBUG) return null
        val cmd = uri.host?.trim()?.lowercase()?.takeIf { it.isNotEmpty() } ?: return null
        val params = buildMap {
            uri.queryParameterNames.forEach { name ->
                uri.getQueryParameter(name)?.let { put(name, it) }
            }
            val firstSegment = uri.pathSegments.firstOrNull()?.trim()
            if (!firstSegment.isNullOrEmpty() && !containsKey("target") && !containsKey("kind") &&
                !containsKey("mode") && !containsKey("query")
            ) {
                when (cmd) {
                    "nav" -> put("target", firstSegment)
                    "mock" -> put("kind", firstSegment)
                    "theme" -> put("mode", firstSegment)
                    "clear_cache" -> put("target", firstSegment)
                    "hud" -> put("visible", firstSegment)
                    "tap_tag", "tap" -> put("query", firstSegment)
                    "jank" -> put("reset", (firstSegment == "reset").toString())
                }
            }
        }
        return parse(cmd, params)
    }

    fun parse(cmd: String, params: Map<String, String>): DebugCommand? = when (cmd.trim().lowercase()) {
        "login" -> {
            val user = params["user"]?.trim().orEmpty()
            val pass = params["pass"].orEmpty()
            if (user.isNotEmpty() && pass.isNotEmpty()) DebugCommand.Login(user, pass) else null
        }

        "logout" -> DebugCommand.Logout

        "set_env", "env" -> DebugCommand.SetEnv(
            preset = params["preset"]?.trim()?.takeIf { it.isNotEmpty() },
            apiBaseUrl = params["api"]?.trim()?.takeIf { it.isNotEmpty() },
            webBaseUrl = params["web"]?.trim()?.takeIf { it.isNotEmpty() },
            lanHost = params["host"]?.trim()?.takeIf { it.isNotEmpty() },
            restart = params["restart"]?.lowercase() != "false",
        )

        "nav", "open" -> {
            val target = params["target"]?.trim()?.lowercase().orEmpty()
            if (target.isNotEmpty()) DebugCommand.Nav(target) else null
        }

        "deeplink" -> {
            val uri = params["uri"]?.trim().orEmpty()
            if (uri.startsWith("fachuan://")) DebugCommand.DeepLink(uri) else null
        }

        "share" -> {
            val text = params["text"].orEmpty()
            if (text.isNotEmpty()) DebugCommand.Share(text = text, subject = params["subject"]) else null
        }

        "theme" -> {
            val mode = params["mode"]?.trim()?.lowercase().orEmpty()
            if (mode in setOf("system", "light", "dark")) DebugCommand.Theme(mode) else null
        }

        "mock" -> {
            val kind = params["kind"]?.trim()?.lowercase().orEmpty()
            if (kind.isNotEmpty()) DebugCommand.Mock(kind) else null
        }

        "expire_token" -> DebugCommand.ExpireToken

        "clear_cache" -> DebugCommand.ClearCache(params["target"]?.trim()?.lowercase()?.ifEmpty { "all" } ?: "all")

        "hud" -> {
            val raw = params["visible"]?.trim()?.lowercase()
            val visible = raw == "true" || raw == "1" || raw == "on"
            DebugCommand.Hud(visible)
        }

        "web_reload" -> DebugCommand.WebReload

        "web_probe" -> DebugCommand.WebProbe

        "dump_state", "dump" -> DebugCommand.DumpState

        "ui_tree", "tree" -> DebugCommand.UiTree

        "tap_tag", "tap" -> {
            val query = (params["query"] ?: params["target"]).orEmpty().trim()
            val click = params["click"]?.trim()?.lowercase() in setOf("true", "1", "yes")
            if (query.isNotEmpty()) DebugCommand.TapTag(query = query, performClick = click) else null
        }

        "jank" -> {
            val reset = params["reset"]?.trim()?.lowercase() in setOf("true", "1", "reset")
            DebugCommand.Jank(reset = reset)
        }

        else -> null
    }
}
