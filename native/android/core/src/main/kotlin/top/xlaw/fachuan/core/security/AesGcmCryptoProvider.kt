package top.xlaw.fachuan.core.security

import java.security.GeneralSecurityException
import java.security.SecureRandom
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/**
 * 纯 JVM 的 AES-GCM [CryptoProvider]（内存密钥替身，供单测与无 Keystore 环境使用）。
 *
 * 生产环境用 `:app` 的 `KeystoreCryptoProvider`（Android Keystore 硬件背书密钥）。
 * 密文格式：`v1` 前缀字节 + 12 字节随机 IV + ciphertext+tag，整体 Base64。
 */
class AesGcmCryptoProvider(key: ByteArray) : CryptoProvider {
    private val keySpec: SecretKeySpec
    private val random = SecureRandom()

    init {
        require(key.size == KEY_SIZE_BYTES) { "AES-256 需要 32 字节密钥，实际 ${key.size}" }
        keySpec = SecretKeySpec(key, "AES")
    }

    override fun encrypt(plaintext: String): String = try {
        val iv = ByteArray(IV_SIZE_BYTES)
        random.nextBytes(iv)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, keySpec, GCMParameterSpec(TAG_BITS, iv))
        val ciphertext = cipher.doFinal(plaintext.toByteArray(Charsets.UTF_8))
        val payload = ByteArray(1 + IV_SIZE_BYTES + ciphertext.size)
        payload[0] = VERSION
        iv.copyInto(payload, 1)
        ciphertext.copyInto(payload, 1 + IV_SIZE_BYTES)
        Base64.getEncoder().encodeToString(payload)
    } catch (e: GeneralSecurityException) {
        throw CryptoException("AES-GCM 加密失败", e)
    }

    override fun decrypt(ciphertext: String): String = try {
        val payload = Base64.getDecoder().decode(ciphertext)
        require(payload.size > 1 + IV_SIZE_BYTES) { "密文长度不足" }
        require(payload[0] == VERSION) { "不支持的密文版本 ${payload[0]}" }
        val iv = payload.copyOfRange(1, 1 + IV_SIZE_BYTES)
        val body = payload.copyOfRange(1 + IV_SIZE_BYTES, payload.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, keySpec, GCMParameterSpec(TAG_BITS, iv))
        String(cipher.doFinal(body), Charsets.UTF_8)
    } catch (e: GeneralSecurityException) {
        throw CryptoException("AES-GCM 解密失败", e)
    } catch (e: IllegalArgumentException) {
        throw CryptoException("密文格式非法", e)
    }

    companion object {
        const val KEY_SIZE_BYTES = 32
        const val IV_SIZE_BYTES = 12
        const val TAG_BITS = 128
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val VERSION: Byte = 1
    }
}
