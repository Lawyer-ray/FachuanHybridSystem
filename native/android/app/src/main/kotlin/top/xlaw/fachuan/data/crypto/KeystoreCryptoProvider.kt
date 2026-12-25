package top.xlaw.fachuan.data.crypto

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import top.xlaw.fachuan.core.security.CryptoException
import top.xlaw.fachuan.core.security.CryptoProvider
import java.security.GeneralSecurityException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * 生产 [CryptoProvider]：Android Keystore AES-256-GCM（无 `security-crypto`，该库已全废弃）。
 *
 * 密文格式与 `:core` 的 `AesGcmCryptoProvider` 一致：`v1` + 12 字节随机 IV + ciphertext+tag，Base64。
 * 密钥不离开 Keystore；`encrypt`/`decrypt` 失败统一抛 [CryptoException]（不泄漏明文）。
 */
class KeystoreCryptoProvider(context: Context, alias: String = DEFAULT_ALIAS) : CryptoProvider {
    private val appContext = context.applicationContext
    private val keyAlias = alias

    override fun encrypt(plaintext: String): String = try {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, obtainKey())
        val iv = cipher.iv
        require(iv.size == IV_SIZE_BYTES) { "Keystore 返回了非 12 字节 IV：${iv.size}" }
        val ciphertext = cipher.doFinal(plaintext.toByteArray(Charsets.UTF_8))
        val payload = ByteArray(1 + IV_SIZE_BYTES + ciphertext.size)
        payload[0] = VERSION
        iv.copyInto(payload, 1)
        ciphertext.copyInto(payload, 1 + IV_SIZE_BYTES)
        Base64.encodeToString(payload, Base64.NO_WRAP)
    } catch (e: GeneralSecurityException) {
        throw CryptoException("Keystore AES-GCM 加密失败", e)
    } catch (e: IllegalArgumentException) {
        throw CryptoException("Keystore 加密参数非法", e)
    }

    override fun decrypt(ciphertext: String): String = try {
        val payload = Base64.decode(ciphertext, Base64.NO_WRAP)
        if (payload.size <= 1 + IV_SIZE_BYTES) throw CryptoException("密文长度不足")
        if (payload[0] != VERSION) throw CryptoException("不支持的密文版本 ${payload[0]}")
        val iv = payload.copyOfRange(1, 1 + IV_SIZE_BYTES)
        val body = payload.copyOfRange(1 + IV_SIZE_BYTES, payload.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, obtainKey(), GCMParameterSpec(TAG_BITS, iv))
        String(cipher.doFinal(body), Charsets.UTF_8)
    } catch (e: GeneralSecurityException) {
        throw CryptoException("Keystore AES-GCM 解密失败", e)
    } catch (e: IllegalArgumentException) {
        throw CryptoException("密文格式非法", e)
    }

    private fun obtainKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getEntry(keyAlias, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        generator.init(
            KeyGenParameterSpec
                .Builder(
                    keyAlias,
                    KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
                ).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return generator.generateKey()
    }

    companion object {
        const val DEFAULT_ALIAS = "fachuan.field.v1"
        const val IV_SIZE_BYTES = 12
        const val TAG_BITS = 128
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val ANDROID_KEYSTORE = "AndroidKeyStore"
        private const val VERSION: Byte = 1
    }
}
