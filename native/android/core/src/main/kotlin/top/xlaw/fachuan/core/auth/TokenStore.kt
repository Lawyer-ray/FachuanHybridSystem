package top.xlaw.fachuan.core.auth

import top.xlaw.fachuan.core.model.TokenPair

/** 凭证落盘抽象（Android 侧用 Keystore AES-GCM 加密文件；单测用内存）。 */
interface TokenStore {
    /** 读凭证；读失败/不存在返回 null（不抛异常）。 */
    fun load(): TokenPair?

    /** 写凭证；失败抛异常（AuthManager 会保留内存副本兜底）。 */
    fun save(tokens: TokenPair)

    /** 清除凭证；幂等。 */
    fun clear()
}

/** 进程内内存实现（单测 / 无 Keystore 环境）。 */
class InMemoryTokenStore(initial: TokenPair? = null) : TokenStore {
    @Volatile
    private var current: TokenPair? = initial

    override fun load(): TokenPair? = current

    override fun save(tokens: TokenPair) {
        current = tokens
    }

    override fun clear() {
        current = null
    }
}

/** 仅解析（不验签）JWT 载荷中的 `exp`；解析不出返回 null（交 401 兜底）。 */
object JwtExpiry {
    fun expiration(accessToken: String): Long? {
        val parts = accessToken.split(".")
        if (parts.size < 2) return null
        return try {
            val payload = java.util.Base64.getUrlDecoder().decode(padBase64Url(parts[1]))
            val text = String(payload, Charsets.UTF_8)
            val match = Regex("\"exp\"\\s*:\\s*(\\d+)").find(text) ?: return null
            match.groupValues[1].toLongOrNull()
        } catch (_: IllegalArgumentException) {
            null
        }
    }

    /** 提前 30 秒视为过期；解析不出 exp 返回 false（不主动刷新）。 */
    fun isExpired(accessToken: String, nowSeconds: Long = System.currentTimeMillis() / 1000): Boolean {
        val exp = expiration(accessToken) ?: return false
        return nowSeconds + 30 >= exp
    }

    private fun padBase64Url(raw: String): String {
        val remainder = raw.length % 4
        return if (remainder == 0) raw else raw + "=".repeat(4 - remainder)
    }
}
