package top.xlaw.fachuan.ui.web

import java.nio.ByteBuffer
import java.nio.charset.CharacterCodingException
import java.nio.charset.CodingErrorAction
import java.nio.charset.StandardCharsets

// Web Tab 双通道桥的纯 Kotlin 编解码层（对齐 REVIEW §5「Web Tab（WebView）」与
// lanes/webview.md §2「桥协议表」、§4「token 注入/单飞」）。
// - `nativeAuth`：仅 STRING JSON（tokenUpdate / logout / refresh / ready）
// - `nativeDownload`：仅单帧 ArrayBuffer 二进制信封（`[4B 大端 headerLen][UTF-8 JSON header][文件字节]`）
// - documentStart 引导脚本：主帧守卫 + localStorage 注入 + `window.webkit` 兼容层 + `/token/refresh` 单飞拦截
// 本文件零 Android 依赖，JVM 单测直接覆盖（WebBridgeCodecTest）。

/** `nativeAuth` 桥名（三端一致，REVIEW §5 / native/apple/Apps/Shared/WebTabView.swift:19）。 */
const val NATIVE_AUTH_BRIDGE = "nativeAuth"

/** `nativeDownload` 桥名（REVIEW §5 双通道分离）。 */
const val NATIVE_DOWNLOAD_BRIDGE = "nativeDownload"

/** 单次下载上限 50MB（REVIEW §5 / lanes/webview.md §11）。 */
const val MAX_DOWNLOAD_BYTES = 50L * 1024 * 1024

/** 对应 `androidx.webkit.WebMessageCompat.TYPE_STRING`（androidx.webkit 1.18.0 javap 实测值为 0）。 */
const val TYPE_STRING = 0

/** 对应 `androidx.webkit.WebMessageCompat.TYPE_ARRAY_BUFFER`（androidx.webkit 1.18.0 javap 实测值为 1）。 */
const val TYPE_ARRAY_BUFFER = 1

private const val MAX_HEADER_BYTES = 65_536
private const val MAX_JSON_DEPTH = 32
private val AUTH_MESSAGE_TYPES = setOf("tokenUpdate", "logout", "refresh", "ready")

/**
 * 生成 `WebViewCompat.addDocumentStartJavaScript` 使用的引导脚本（对齐 REVIEW §5、lanes/webview.md §2.1、§4.3）。
 *
 * 脚本第一条有效语句固定为 `if (window !== window.top) return;`（主帧守卫）：同源反代 OnlyOffice iframe
 * 也会拿到 `window.nativeAuth`，但原生只接受主帧消息；若在 iframe 里 patch `fetch` 会永久挂死。
 *
 * - 写入 `localStorage.api_base_url`（调用方保证绝对地址且与 Web 入口同源，lanes §4.4）
 * - 用 JSON 转义字面量写 `localStorage.access_token` / `refresh_token`（空则 removeItem）
 * - `window.nativeAuth` 存在时提供 `window.webkit.messageHandlers.nativeAuth.postMessage(msg)` 兼容层
 * - patch `window.fetch`：只截获同源 `POST .../token/refresh` → 发 `{type:'refresh', id}` 桥消息
 *   → 挂起 Promise，等原生调用 `window.__fachuanNativeRefreshResolve(id, {ok, access, refresh})`
 *   → `ok=true` 时构造 200 `Response({access, refresh})`，`ok=false` 时 reject
 * - `window.__fachuanFetchPatched` 防止重复 patch
 */
fun bootstrapScript(apiBaseUrl: String, accessToken: String, refreshToken: String): String {
    val apiLiteral = jsonQuote(apiBaseUrl)
    val accessLiteral = jsonQuote(accessToken)
    val refreshLiteral = jsonQuote(refreshToken)
    return """
        (function () {
          if (window !== window.top) return;
          try { localStorage.setItem('api_base_url', $apiLiteral); } catch (e) {}
          try {
            var a = $accessLiteral, r = $refreshLiteral;
            if (a && r) {
              localStorage.setItem('access_token', a);
              localStorage.setItem('refresh_token', r);
            } else {
              localStorage.removeItem('access_token');
              localStorage.removeItem('refresh_token');
            }
          } catch (e) {}
          if (!window.nativeAuth || typeof window.nativeAuth.postMessage !== 'function') return;
          try {
            window.webkit = window.webkit || {};
            window.webkit.messageHandlers = window.webkit.messageHandlers || {};
            window.webkit.messageHandlers.nativeAuth = {
              postMessage: function (msg) { window.nativeAuth.postMessage(JSON.stringify(msg)); }
            };
          } catch (e) {}
          if (window.__fachuanFetchPatched) return;
          window.__fachuanFetchPatched = true;
          var pending = {}, seq = 0;
          window.__fachuanNativeRefreshResolve = function (id, payload) {
            var settle = pending[id];
            if (!settle) return;
            delete pending[id];
            settle(payload);
          };
          var origFetch = window.fetch ? window.fetch.bind(window) : null;
          if (!origFetch) return;
          window.fetch = function (input, init) {
            var url = typeof input === 'string' ? input : (input && (input.url || input.href)) || '';
            var method = (init && init.method) || (input && input.method) || 'GET';
            var isRefresh = false;
            try {
              var parsed = new URL(url, location.href);
              isRefresh = parsed.origin === location.origin &&
                parsed.pathname.replace(/\/+$/, '').endsWith('/token/refresh');
            } catch (e) { isRefresh = false; }
            if (!isRefresh || String(method).toUpperCase() !== 'POST') {
              return origFetch(input, init);
            }
            var id = 'r' + (++seq) + '-' + Math.random().toString(36).slice(2, 10);
            return new Promise(function (resolve, reject) {
              var settled = false;
              function settle(payload) {
                if (settled) return;
                settled = true;
                delete pending[id];
                if (payload && payload.ok) resolve(payload);
                else reject(new Error((payload && payload.error) || 'refresh failed'));
              }
              pending[id] = settle;
              var signal = init && init.signal;
              if (signal) {
                if (signal.aborted) { settle({ ok: false, error: 'aborted' }); return; }
                signal.addEventListener('abort', function () {
                  settle({ ok: false, error: 'aborted' });
                }, { once: true });
              }
              try {
                window.nativeAuth.postMessage(JSON.stringify({ type: 'refresh', id: id }));
              } catch (e) {
                settle({ ok: false, error: 'bridge unavailable' });
              }
            }).then(function (payload) {
              return new Response(JSON.stringify({ access: payload.access, refresh: payload.refresh }), {
                status: 200,
                headers: { 'Content-Type': 'application/json' }
              });
            });
          };
        })();
    """.trimIndent()
}

/**
 * token 变更后写当前页 `localStorage` 的脚本（对齐 REVIEW §5「token 注入与登出」）：
 * 只写/删 `access_token` / `refresh_token` 两键，空字符串则 `removeItem`，字面量统一 JSON 转义。
 */
fun tokenInjectionScript(accessToken: String, refreshToken: String): String {
    val accessLine = if (accessToken.isEmpty()) {
        "localStorage.removeItem('access_token');"
    } else {
        "localStorage.setItem('access_token', ${jsonQuote(accessToken)});"
    }
    val refreshLine = if (refreshToken.isEmpty()) {
        "localStorage.removeItem('refresh_token');"
    } else {
        "localStorage.setItem('refresh_token', ${jsonQuote(refreshToken)});"
    }
    return """
        (function () {
          try {
            $accessLine
            $refreshLine
          } catch (e) {}
        })();
    """.trimIndent()
}

/**
 * 生成让 Web 页面跟随系统深浅色的脚本（真机调试记录 #11）：给 `<html>` 加/移除 `dark` 类并设置
 * `colorScheme`，使前端 `dark:` 样式与原生外壳同步。首句主帧守卫与 [bootstrapScript] 一致；
 * 脚本只由 Kotlin Boolean 生成，无用户输入拼接。
 */
fun themeScript(darkTheme: Boolean): String {
    val darkLiteral = darkTheme.toString()
    return """
        (function () {
          if (window !== window.top) return;
          try {
            var root = document.documentElement;
            if (!root) return;
            if ($darkLiteral) {
              root.classList.add('dark');
              root.style.colorScheme = 'dark';
            } else {
              root.classList.remove('dark');
              root.style.colorScheme = 'light';
            }
          } catch (e) {}
        })();
    """.trimIndent()
}

/** `nativeDownload` 二进制信封解出的下载内容（REVIEW §5 单帧二进制信封）。 */
data class DownloadEnvelope(val filename: String, val mime: String, val bytes: ByteArray) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is DownloadEnvelope) return false
        return filename == other.filename && mime == other.mime && bytes.contentEquals(other.bytes)
    }

    override fun hashCode(): Int {
        var result = filename.hashCode()
        result = 31 * result + mime.hashCode()
        result = 31 * result + bytes.contentHashCode()
        return result
    }
}

/**
 * 编码单帧下载信封（对齐 REVIEW §5 / lanes/webview.md §2.1）：
 * `[4 字节大端 headerLen][UTF-8 JSON {"filename":..,"mime":..,"size":..}][文件字节]`。
 *
 * 超 50MB 或 header 超过 65536 字节抛 [IllegalArgumentException]（解码侧对应校验返回 null）。
 */
fun encodeDownloadEnvelope(filename: String, mime: String, bytes: ByteArray): ByteArray {
    val header = buildDownloadHeaderJson(filename, mime, bytes.size).toByteArray(StandardCharsets.UTF_8)
    require(header.size <= MAX_HEADER_BYTES) { "download header exceeds $MAX_HEADER_BYTES bytes" }
    require(bytes.size.toLong() <= MAX_DOWNLOAD_BYTES) { "download exceeds $MAX_DOWNLOAD_BYTES bytes" }
    val output = ByteArray(4 + header.size + bytes.size)
    output[0] = ((header.size ushr 24) and 0xFF).toByte()
    output[1] = ((header.size ushr 16) and 0xFF).toByte()
    output[2] = ((header.size ushr 8) and 0xFF).toByte()
    output[3] = (header.size and 0xFF).toByte()
    System.arraycopy(header, 0, output, 4, header.size)
    System.arraycopy(bytes, 0, output, 4 + header.size, bytes.size)
    return output
}

/**
 * 解码单帧下载信封（对齐 REVIEW §5 / lanes/webview.md §11 校验清单）。
 *
 * 非法输入一律返回 null 不抛：raw < 4B、headerLen 不在 1..65536、header 非严格 UTF-8/合法 JSON、
 * filename 为空/仅控制字符/含 `/` 或 `\`、size 与实际剩余字节不一致、总长或声明 size 超 50MB。
 * 控制字符从文件名中剔除；`.` / `..` 也拒绝（防路径穿越）。
 */
fun decodeDownloadEnvelope(raw: ByteArray): DownloadEnvelope? {
    if (raw.size < 4) return null
    val headerLen = ((raw[0].toInt() and 0xFF) shl 24) or
        ((raw[1].toInt() and 0xFF) shl 16) or
        ((raw[2].toInt() and 0xFF) shl 8) or
        (raw[3].toInt() and 0xFF)
    if (headerLen !in 1..MAX_HEADER_BYTES) return null
    if (4 + headerLen > raw.size) return null
    if (raw.size.toLong() > MAX_DOWNLOAD_BYTES) return null
    val headerText = decodeUtf8Strict(raw, 4, headerLen) ?: return null
    val header = parseJsonOrNull(headerText) as? Map<*, *> ?: return null
    val rawFilename = header["filename"] as? String ?: return null
    val mime = header["mime"] as? String ?: return null
    val declaredSize = header["size"] as? Long ?: return null
    if (declaredSize < 0 || declaredSize > MAX_DOWNLOAD_BYTES) return null
    val payloadSize = raw.size - 4 - headerLen
    if (declaredSize != payloadSize.toLong()) return null
    val filename = sanitizeFilename(rawFilename) ?: return null
    val bytes = raw.copyOfRange(4 + headerLen, raw.size)
    return DownloadEnvelope(filename = filename, mime = mime, bytes = bytes)
}

/**
 * `nativeAuth` 桥消息（对齐 lanes/webview.md §2 协议表）。
 * `type ∈ {tokenUpdate, logout, refresh, ready}`；`id` 为 fetch patch 产生的字符串请求 id。
 */
data class AuthBridgeMessage(
    val type: String,
    val access: String? = null,
    val refresh: String? = null,
    val id: String? = null,
)

/**
 * 解析 `nativeAuth` 的 STRING 消息（REVIEW §5）。
 * 合法 JSON 对象且 `type ∈ {tokenUpdate, logout, refresh, ready}` 才返回消息，其余返回 null。
 */
fun parseAuthBridgeMessage(raw: String): AuthBridgeMessage? {
    if (raw.isEmpty()) return null
    val root = parseJsonOrNull(raw) as? Map<*, *> ?: return null
    val type = root["type"] as? String ?: return null
    if (type !in AUTH_MESSAGE_TYPES) return null
    val id = when (val rawId = root["id"]) {
        is String -> rawId
        is Long -> rawId.toString()
        else -> null
    }
    return AuthBridgeMessage(
        type = type,
        access = root["access"] as? String,
        refresh = root["refresh"] as? String,
        id = id,
    )
}

/**
 * 生成原生回给页面的刷新结果 payload JSON（对应 `window.__fachuanNativeRefreshResolve(id, payload)`）：
 * 成功 `{"ok":true,"access":"...","refresh":"..."}`；失败 `{"ok":false,"error":"..."}`。所有字段 JSON 转义。
 */
fun refreshResultJson(ok: Boolean, access: String? = null, refresh: String? = null, error: String? = null): String {
    val parts = ArrayList<String>(4)
    parts.add("\"ok\":${if (ok) "true" else "false"}")
    if (access != null) parts.add("\"access\":${jsonQuote(access)}")
    if (refresh != null) parts.add("\"refresh\":${jsonQuote(refresh)}")
    if (error != null) parts.add("\"error\":${jsonQuote(error)}")
    return parts.joinToString(separator = ",", prefix = "{", postfix = "}")
}

/** 生成可安全嵌入 JS 源码的 JSON 字符串字面量（含两侧引号）。 */
fun jsStringLiteral(value: String): String = jsonQuote(value)

/**
 * 生成结算一次 `fetch('/token/refresh')` 的 JS 调用：
 * `window.__fachuanNativeRefreshResolve("<id>", {ok,access,refresh} | {ok:false,error})`。
 * id 与字段均经 JSON 转义；access/refresh 任一为空即视为失败（与 store 的 `WebRefreshResult` 口径一致）。
 */
fun refreshResolveScript(id: String, access: String?, refresh: String?, error: String? = null): String {
    val ok = !access.isNullOrEmpty() && !refresh.isNullOrEmpty()
    val payload = if (ok) {
        refreshResultJson(ok = true, access = access, refresh = refresh)
    } else {
        refreshResultJson(ok = false, error = error ?: "refresh failed")
    }
    return "window.__fachuanNativeRefreshResolve(${jsStringLiteral(id)}, $payload)"
}

private fun buildDownloadHeaderJson(filename: String, mime: String, size: Int): String =
    "{\"filename\":${jsonQuote(filename)},\"mime\":${jsonQuote(mime)},\"size\":$size}"

private fun sanitizeFilename(raw: String): String? {
    val cleaned = raw.filterNot { it.isISOControl() }.trim()
    if (cleaned.isEmpty() || cleaned == "." || cleaned == "..") return null
    if ('/' in cleaned || '\\' in cleaned) return null
    return cleaned
}

private fun jsonQuote(value: String): String {
    val builder = StringBuilder(value.length + 16)
    builder.append('"')
    for (ch in value) {
        when (ch) {
            '"' -> builder.append("\\\"")

            '\\' -> builder.append("\\\\")

            '\b' -> builder.append("\\b")

            '\u000C' -> builder.append("\\f")

            '\n' -> builder.append("\\n")

            '\r' -> builder.append("\\r")

            '\t' -> builder.append("\\t")

            else -> when {
                ch.code < 0x20 -> builder.append("\\u").append(ch.code.toString(16).padStart(4, '0'))
                ch == '\u2028' || ch == '\u2029' -> builder.append("\\u").append(ch.code.toString(16))
                else -> builder.append(ch)
            }
        }
    }
    builder.append('"')
    return builder.toString()
}

private fun decodeUtf8Strict(bytes: ByteArray, offset: Int, length: Int): String? {
    val decoder = StandardCharsets.UTF_8.newDecoder()
        .onMalformedInput(CodingErrorAction.REPORT)
        .onUnmappableCharacter(CodingErrorAction.REPORT)
    return try {
        decoder.decode(ByteBuffer.wrap(bytes, offset, length)).toString()
    } catch (e: CharacterCodingException) {
        null
    }
}

private class JsonParseException : RuntimeException()

private fun parseJsonOrNull(text: String): Any? = try {
    JsonReader(text).readDocument()
} catch (e: JsonParseException) {
    null
}

/** 极简严格 JSON 解析器（只覆盖桥消息与信封 header 需要的 JSON 子集，无第三方依赖）。 */
private class JsonReader(private val text: String) {
    private var pos = 0

    fun readDocument(): Any? {
        val value = readValue(0)
        skipWhitespace()
        if (pos != text.length) throw JsonParseException()
        return value
    }

    private fun readValue(depth: Int): Any? {
        if (depth > MAX_JSON_DEPTH) throw JsonParseException()
        skipWhitespace()
        if (pos >= text.length) throw JsonParseException()
        return when (val ch = text[pos]) {
            '{' -> readObject(depth)

            '[' -> readArray(depth)

            '"' -> readString()

            't' -> readLiteral("true", true)

            'f' -> readLiteral("false", false)

            'n' -> readLiteral("null", null)

            else -> {
                if (ch == '-' || ch in '0'..'9') readNumber() else throw JsonParseException()
            }
        }
    }

    private fun readObject(depth: Int): Map<String, Any?> {
        expect('{')
        val result = LinkedHashMap<String, Any?>()
        skipWhitespace()
        if (peek() == '}') {
            pos += 1
            return result
        }
        while (true) {
            skipWhitespace()
            if (peek() != '"') throw JsonParseException()
            val key = readString()
            skipWhitespace()
            expect(':')
            result[key] = readValue(depth + 1)
            skipWhitespace()
            when (peek()) {
                ',' -> pos += 1

                '}' -> {
                    pos += 1
                    return result
                }

                else -> throw JsonParseException()
            }
        }
    }

    private fun readArray(depth: Int): List<Any?> {
        expect('[')
        val result = ArrayList<Any?>()
        skipWhitespace()
        if (peek() == ']') {
            pos += 1
            return result
        }
        while (true) {
            result.add(readValue(depth + 1))
            skipWhitespace()
            when (peek()) {
                ',' -> pos += 1

                ']' -> {
                    pos += 1
                    return result
                }

                else -> throw JsonParseException()
            }
        }
    }

    private fun readString(): String {
        expect('"')
        val builder = StringBuilder()
        while (true) {
            if (pos >= text.length) throw JsonParseException()
            val ch = text[pos]
            pos += 1
            when {
                ch == '"' -> return builder.toString()
                ch == '\\' -> readEscape(builder)
                ch.code < 0x20 -> throw JsonParseException()
                else -> builder.append(ch)
            }
        }
    }

    private fun readEscape(builder: StringBuilder) {
        if (pos >= text.length) throw JsonParseException()
        val esc = text[pos]
        pos += 1
        when (esc) {
            '"' -> builder.append('"')

            '\\' -> builder.append('\\')

            '/' -> builder.append('/')

            'b' -> builder.append('\b')

            'f' -> builder.append('\u000C')

            'n' -> builder.append('\n')

            'r' -> builder.append('\r')

            't' -> builder.append('\t')

            'u' -> {
                if (pos + 4 > text.length) throw JsonParseException()
                var code = 0
                repeat(4) {
                    val digit = hexValue(text[pos])
                    pos += 1
                    if (digit < 0) throw JsonParseException()
                    code = (code shl 4) or digit
                }
                builder.append(code.toChar())
            }

            else -> throw JsonParseException()
        }
    }

    private fun readNumber(): Any {
        val start = pos
        if (pos < text.length && text[pos] == '-') pos += 1
        if (pos >= text.length || text[pos] !in '0'..'9') throw JsonParseException()
        if (text[pos] == '0') {
            pos += 1
            if (pos < text.length && text[pos] in '0'..'9') throw JsonParseException()
        } else {
            while (pos < text.length && text[pos] in '0'..'9') pos += 1
        }
        var isInteger = true
        if (pos < text.length && text[pos] == '.') {
            isInteger = false
            pos += 1
            if (pos >= text.length || text[pos] !in '0'..'9') throw JsonParseException()
            while (pos < text.length && text[pos] in '0'..'9') pos += 1
        }
        if (pos < text.length && (text[pos] == 'e' || text[pos] == 'E')) {
            isInteger = false
            pos += 1
            if (pos < text.length && (text[pos] == '+' || text[pos] == '-')) pos += 1
            if (pos >= text.length || text[pos] !in '0'..'9') throw JsonParseException()
            while (pos < text.length && text[pos] in '0'..'9') pos += 1
        }
        val token = text.substring(start, pos)
        return if (isInteger) {
            token.toLongOrNull() ?: throw JsonParseException()
        } else {
            token.toDoubleOrNull() ?: throw JsonParseException()
        }
    }

    private fun readLiteral(literal: String, value: Any?): Any? {
        if (!text.startsWith(literal, pos)) throw JsonParseException()
        pos += literal.length
        return value
    }

    private fun expect(ch: Char) {
        if (pos >= text.length || text[pos] != ch) throw JsonParseException()
        pos += 1
    }

    private fun peek(): Char {
        if (pos >= text.length) throw JsonParseException()
        return text[pos]
    }

    private fun skipWhitespace() {
        while (pos < text.length) {
            val ch = text[pos]
            if (ch != ' ' && ch != '\t' && ch != '\n' && ch != '\r') return
            pos += 1
        }
    }

    private fun hexValue(ch: Char): Int = when (ch) {
        in '0'..'9' -> ch - '0'
        in 'a'..'f' -> ch - 'a' + 10
        in 'A'..'F' -> ch - 'A' + 10
        else -> -1
    }
}
