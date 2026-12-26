package top.xlaw.fachuan.data.crypto

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import top.xlaw.fachuan.core.security.CryptoException
import top.xlaw.fachuan.core.security.CryptoProvider
import java.security.GeneralSecurityException
import java.security.KeyStore
import java.util.Base64
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * 生产 [CryptoProvider]：Android Keystore AES-256-GCM（无 `security-crypto`，该库已全废弃）。
 *
 * 密文格式与 `:core` 的 `AesGcmCryptoProvider` 一致：`v1` + 12 字节随机 IV + ciphertext+tag，Base64。
 * 密钥不离开 Keystore；`encrypt`/`decrypt` 失败统一抛 [CryptoException]（不泄漏明文）。
 *
 * `KeyStore.load + getEntry` 的 Keystore IPC 只在首次取密钥时发生一次，之后复用内存里的 [SecretKey]
 * （按 alias 绑定；线程安全，避免并发首取时重复生成/覆盖同一 alias）。
 */
class KeystoreCryptoProvider internal constructor(initialAlias: String, private val keyLoader: (String) -> SecretKey) :
    CryptoProvider {
    /** 当前使用的 Keystore 别名；变更后下一次加解密会重新取键/生成键（缓存随 alias 失效）。 */
    @Volatile
    internal var keyAlias: String = initialAlias

    @Suppress("UNUSED_PARAMETER")
    constructor(context: Context, alias: String = DEFAULT_ALIAS) :
        this(alias, AndroidKeystoreKeyLoader::loadOrCreate)

    private val keyLock = Any()

    @Volatile
    private var cachedKey: CachedKey? = null

    private data class CachedKey(val alias: String, val key: SecretKey)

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
        Base64.getEncoder().encodeToString(payload)
    } catch (e: GeneralSecurityException) {
        evictCacheOnKeyInvalidation(e)
        throw CryptoException("Keystore AES-GCM 加密失败", e)
    } catch (e: IllegalArgumentException) {
        throw CryptoException("Keystore 加密参数非法", e)
    }

    override fun decrypt(ciphertext: String): String = try {
        val payload = Base64.getDecoder().decode(ciphertext)
        if (payload.size <= 1 + IV_SIZE_BYTES) throw CryptoException("密文长度不足")
        if (payload[0] != VERSION) throw CryptoException("不支持的密文版本 ${payload[0]}")
        val iv = payload.copyOfRange(1, 1 + IV_SIZE_BYTES)
        val body = payload.copyOfRange(1 + IV_SIZE_BYTES, payload.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, obtainKey(), GCMParameterSpec(TAG_BITS, iv))
        String(cipher.doFinal(body), Charsets.UTF_8)
    } catch (e: GeneralSecurityException) {
        evictCacheOnKeyInvalidation(e)
        throw CryptoException("Keystore AES-GCM 解密失败", e)
    } catch (e: IllegalArgumentException) {
        throw CryptoException("密文格式非法", e)
    }

    private fun obtainKey(): SecretKey {
        val alias = keyAlias
        cachedKey?.takeIf { it.alias == alias }?.let { return it.key }
        synchronized(keyLock) {
            val currentAlias = keyAlias
            cachedKey?.takeIf { it.alias == currentAlias }?.let { return it.key }
            val key = keyLoader(currentAlias)
            cachedKey = CachedKey(currentAlias, key)
            return key
        }
    }

    /** 密钥被永久失效（锁屏变更/被删）时丢弃缓存，下次调用重建/重取；异常语义不变，仍向外抛 CryptoException。 */
    private fun evictCacheOnKeyInvalidation(e: GeneralSecurityException) {
        if (e is java.security.InvalidKeyException || e is java.security.UnrecoverableKeyException ||
            e is java.security.KeyStoreException
        ) {
            synchronized(keyLock) { cachedKey = null }
        }
    }

    companion object {
        const val DEFAULT_ALIAS = "fachuan.field.v1"
        const val IV_SIZE_BYTES = 12
        const val TAG_BITS = 128
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val VERSION: Byte = 1
    }
}

/** 真实 Android Keystore 取键/生成键逻辑（拆出便于纯 JVM 单测只验证缓存与密文格式）。 */
internal object AndroidKeystoreKeyLoader {
    private const val ANDROID_KEYSTORE = "AndroidKeyStore"

    fun loadOrCreate(alias: String): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getEntry(alias, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        generator.init(
            KeyGenParameterSpec
                .Builder(
                    alias,
                    KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
                ).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build(),
        )
        return generator.generateKey()
    }
}
