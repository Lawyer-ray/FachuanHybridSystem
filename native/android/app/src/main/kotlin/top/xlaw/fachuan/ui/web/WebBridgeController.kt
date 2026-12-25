package top.xlaw.fachuan.ui.web

/**
 * Web 双桥消息分发器（纯 Kotlin，不依赖 Android View；对齐 REVIEW §5 与 lanes/webview.md §2.1、§11）。
 *
 * 校验顺序固定（原生侧最后一道闸门，`addWebMessageListener` 的 origin 规则之外再核对一次）：
 * 1. `messageType`：`nativeAuth` 只收 TYPE_STRING，`nativeDownload` 只收 TYPE_ARRAY_BUFFER
 * 2. `isMainFrame`：同源 OnlyOffice iframe 也能拿到桥对象，必须拒收非主帧
 * 3. `sourceOrigin ∈ allowedOrigins`（归一化 scheme/host/默认端口后精确匹配）
 *
 * 通过校验后按消息类型分发回调；`tokenUpdate` 要求 access/refresh 均非空，`refresh` 要求 id 非空。
 * 返回值表示消息是否被接受并处理（`ready` 无回调，合法即返回 true）。
 */
class WebBridgeController(
    val allowedOrigins: Set<String>,
    val onTokenUpdate: (access: String, refresh: String) -> Unit,
    val onLogout: () -> Unit,
    val onRefreshRequest: (id: String) -> Unit,
    val onDownload: (DownloadEnvelope) -> Unit,
) {
    private val normalizedAllowedOrigins: Set<String> = allowedOrigins.mapNotNull(::normalizeOrigin).toSet()

    /** 判断 origin（或带 path 的 URL）是否命中白名单；用于桥回调与 WebView 导航判定。 */
    fun isAllowedOrigin(origin: String): Boolean {
        val normalized = normalizeOrigin(origin) ?: return false
        return normalized in normalizedAllowedOrigins || origin in allowedOrigins
    }

    /**
     * 处理 `nativeAuth` 消息（REVIEW §5：仅 TYPE_STRING、主帧、白名单 origin）。
     * `type=tokenUpdate` 需 access/refresh 均非空才分发；空值返回 false。
     */
    fun handleAuthMessage(raw: String, isMainFrame: Boolean, sourceOrigin: String, messageType: Int): Boolean {
        if (messageType != TYPE_STRING) return false
        if (!isMainFrame) return false
        if (!isAllowedOrigin(sourceOrigin)) return false
        val message = parseAuthBridgeMessage(raw) ?: return false
        return when (message.type) {
            "tokenUpdate" -> {
                val access = message.access
                val refresh = message.refresh
                if (access.isNullOrEmpty() || refresh.isNullOrEmpty()) {
                    false
                } else {
                    onTokenUpdate(access, refresh)
                    true
                }
            }

            "logout" -> {
                onLogout()
                true
            }

            "refresh" -> {
                val id = message.id
                if (id.isNullOrEmpty()) {
                    false
                } else {
                    onRefreshRequest(id)
                    true
                }
            }

            "ready" -> true

            else -> false
        }
    }

    /**
     * 处理 `nativeDownload` 消息（REVIEW §5：仅 TYPE_ARRAY_BUFFER、主帧、白名单 origin、合法单帧信封）。
     * 解码失败返回 false，绝不把坏数据交给上层 SAF。
     */
    fun handleDownloadMessage(raw: ByteArray, isMainFrame: Boolean, sourceOrigin: String, messageType: Int): Boolean {
        if (messageType != TYPE_ARRAY_BUFFER) return false
        if (!isMainFrame) return false
        if (!isAllowedOrigin(sourceOrigin)) return false
        val envelope = decodeDownloadEnvelope(raw) ?: return false
        onDownload(envelope)
        return true
    }
}

/**
 * 归一化 origin：scheme/host 小写、去掉 http:80 / https:443 默认端口、截掉 path/query/fragment。
 * 非法返回 null（非 http/https、缺 host、带 userinfo、端口非法）。纯 Java 字符串解析，零 Android 依赖。
 */
internal fun normalizeOrigin(raw: String): String? {
    val trimmed = raw.trim()
    if (trimmed.isEmpty()) return null
    val schemeEnd = trimmed.indexOf("://")
    if (schemeEnd <= 0) return null
    val scheme = trimmed.substring(0, schemeEnd).lowercase()
    if (scheme != "http" && scheme != "https") return null
    var authority = trimmed.substring(schemeEnd + 3)
    val pathIndex = authority.indexOfAny(charArrayOf('/', '?', '#'))
    if (pathIndex >= 0) authority = authority.substring(0, pathIndex)
    if (authority.isEmpty() || '@' in authority) return null
    val host: String
    val port: String?
    if (authority.startsWith("[")) {
        val close = authority.indexOf(']')
        if (close < 0) return null
        host = authority.substring(0, close + 1).lowercase()
        val rest = authority.substring(close + 1)
        port = when {
            rest.isEmpty() -> null
            rest.startsWith(":") -> rest.substring(1)
            else -> return null
        }
    } else {
        val colon = authority.lastIndexOf(':')
        if (colon >= 0) {
            host = authority.substring(0, colon).lowercase()
            port = authority.substring(colon + 1)
        } else {
            host = authority.lowercase()
            port = null
        }
    }
    if (host.isEmpty()) return null
    if (port == null) return "$scheme://$host"
    if (port.isEmpty() || !port.all { it in '0'..'9' }) return null
    val portNumber = port.toIntOrNull() ?: return null
    if (portNumber !in 1..65535) return null
    if ((scheme == "http" && portNumber == 80) || (scheme == "https" && portNumber == 443)) {
        return "$scheme://$host"
    }
    return "$scheme://$host:$portNumber"
}
