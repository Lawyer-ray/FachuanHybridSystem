package top.xlaw.fachuan.core.security

/**
 * 字段级加密抽象（REVIEW §2.3 / §3）。
 *
 * 生产实现走 Android Keystore AES-GCM；`:core` 与单测只依赖本接口，
 * 可在 JVM/Robolectric 注入内存 AES-GCM 替身，不触碰 Keystore。
 */
interface CryptoProvider {
    /** AES-GCM 密文（随机 nonce 前缀 + ciphertext + tag 的编码由实现决定），Base64。 */
    fun encrypt(plaintext: String): String

    /** 解密 [encrypt] 的输出；密文被篡改或密钥缺失时抛 [CryptoException]。 */
    fun decrypt(ciphertext: String): String
}

/** 加解密失败的统一异常（不携带明文/密钥材料）。 */
class CryptoException(message: String, cause: Throwable? = null) : Exception(message, cause)

/**
 * 密钥暂不可用（如 Android Keystore 密钥要求设备已解锁，而当前仍处于锁屏/开机未解锁）。
 * 这是可恢复的暂时态，**不等于**密文损坏或凭证不存在：调用方应稍后重试，不得覆盖或清除原数据。
 */
class CryptoUnavailableException(message: String, cause: Throwable? = null) : Exception(message, cause)
