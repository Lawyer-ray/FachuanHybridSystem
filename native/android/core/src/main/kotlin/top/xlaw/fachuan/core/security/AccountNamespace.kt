package top.xlaw.fachuan.core.security

/**
 * 账号级存储命名空间：不同账号的草稿、缓存、待办墓碑必须隔离
 * （与 Apple `ComposerDraft.swift:5` 的 `AccountNamespace` 同构）。
 *
 * [value] 只用于派生键名前缀，不直接落盘明文用户名；生产路径用哈希后的短值。
 */
@JvmInline
value class AccountNamespace(val value: String) : Comparable<AccountNamespace> {
    override fun compareTo(other: AccountNamespace): Int = value.compareTo(other.value)

    init {
        require(value.isNotBlank()) { "AccountNamespace 不能为空" }
    }

    companion object {
        /** 由稳定账号标识派生命名空间；纯函数，可单测。 */
        fun fromAccountId(accountId: String): AccountNamespace {
            val trimmed = accountId.trim()
            require(trimmed.isNotEmpty()) { "accountId 不能为空" }
            return AccountNamespace("acct-${shortHash(trimmed)}")
        }

        /**
         * 64 位 FNV-1a + 混合，输出 16 位小写十六进制。
         * 只做命名空间隔离，不是安全哈希。
         */
        fun shortHash(input: String): String {
            var hash = -0x340d631b7bdddcdbL // FNV-1a 64 offset basis
            for (byte in input.encodeToByteArray()) {
                hash = hash xor (byte.toLong() and 0xff)
                hash *= 0x100000001b3L
            }
            return hash.toULong().toString(16).padStart(16, '0')
        }
    }
}
