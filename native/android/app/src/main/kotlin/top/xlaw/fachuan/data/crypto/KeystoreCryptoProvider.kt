package top.xlaw.fachuan.data.crypto

import android.content.Context
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.security.keystore.UserNotAuthenticatedException
import top.xlaw.fachuan.core.security.CryptoException
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.core.security.CryptoUnavailableException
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
 * 密文格式与 `:core` 的 `AesGcmCryptoProvider` 一致：1 字节版本 + 12 字节随机 IV + ciphertext+tag，Base64。
 * 密钥不离开 Keystore；`encrypt`/`decrypt` 失败统一抛 [CryptoException]（不泄漏明文）。
 *
 * 安全审计 C-16（设备解锁绑定 + 历史密钥迁移）：
 * - 新密钥别名 [DEFAULT_ALIAS]（`fachuan.field.v2`）在 API 28+ 创建时设置 `setUnlockedDeviceRequired(true)`：
 *   设备处于锁屏/开机未解锁状态时 Keystore 拒绝加解密（抛 `UserNotAuthenticatedException`，这里转成
 *   [CryptoUnavailableException]，属于可恢复暂时态，不当作密文损坏）；
 * - 旧版本已创建的 `fachuan.field.v1` 密钥不能事后追加解锁要求（Keystore 不支持改属性），因此旧密文
 *   （版本字节 `1`）继续用旧别名解密，新写入一律用 v2（版本字节 `2`）；旧数据在下次保存/刷新时自然
 *   迁到 v2，读不到旧 key 才按损坏处理——不会破坏现有用户数据；
 * - 未启用 `setUserAuthenticationRequired(true)`：会强制每次加解密前刷脸/指纹，影响后台 token 刷新、
 *   法院短信 WorkManager 与前台上传，后续单独立项评估。
 *
 * `KeyStore.load + getEntry` 的 Keystore IPC 只在首次取密钥时发生一次，之后复用内存里的 [SecretKey]
 * （按 alias 绑定；线程安全，避免并发首取时重复生成/覆盖同一 alias）。
 */
class KeystoreCryptoProvider internal constructor(
    initialAlias: String,
    private val keyLoader: (String) -> SecretKey,
    private val legacyAlias: String? = null,
    private val legacyKeyLoader: ((String) -> SecretKey?)? = null,
) : CryptoProvider {
    /** 当前用于**加密**的 Keystore 别名；变更后下一次加密会重新取键/生成键（缓存随 alias 失效）。 */
    @Volatile
    internal var keyAlias: String = initialAlias

    constructor(context: Context, alias: String = DEFAULT_ALIAS) : this(
        initialAlias = alias,
        keyLoader = AndroidKeystoreKeyLoader::loadOrCreate,
        legacyAlias = LEGACY_ALIAS,
        legacyKeyLoader = AndroidKeystoreKeyLoader::load,
    )

    private val keyLock = Any()
    private val cachedKeys = HashMap<String, SecretKey>()

    override fun encrypt(plaintext: String): String = try {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, obtainKey(keyAlias, keyLoader))
        val iv = cipher.iv
        require(iv.size == IV_SIZE_BYTES) { "Keystore 返回了非 12 字节 IV：${iv.size}" }
        val ciphertext = cipher.doFinal(plaintext.toByteArray(Charsets.UTF_8))
        val payload = ByteArray(1 + IV_SIZE_BYTES + ciphertext.size)
        payload[0] = VERSION_V2
        iv.copyInto(payload, 1)
        ciphertext.copyInto(payload, 1 + IV_SIZE_BYTES)
        Base64.getEncoder().encodeToString(payload)
    } catch (e: UserNotAuthenticatedException) {
        throw CryptoUnavailableException("设备未解锁，Keystore 暂不可用", e)
    } catch (e: GeneralSecurityException) {
        evictCacheOnKeyInvalidation(e)
        throw CryptoException("Keystore AES-GCM 加密失败", e)
    } catch (e: IllegalArgumentException) {
        throw CryptoException("Keystore 加密参数非法", e)
    }

    override fun decrypt(ciphertext: String): String = try {
        val payload = Base64.getDecoder().decode(ciphertext)
        if (payload.size <= 1 + IV_SIZE_BYTES) throw CryptoException("密文长度不足")
        val version = payload[0]
        if (version != VERSION_V1 && version != VERSION_V2) {
            throw CryptoException("不支持的密文版本 $version")
        }
        val iv = payload.copyOfRange(1, 1 + IV_SIZE_BYTES)
        val body = payload.copyOfRange(1 + IV_SIZE_BYTES, payload.size)
        val key = if (version == VERSION_V1) obtainLegacyKey() else obtainKey(keyAlias, keyLoader)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(TAG_BITS, iv))
        String(cipher.doFinal(body), Charsets.UTF_8)
    } catch (e: UserNotAuthenticatedException) {
        throw CryptoUnavailableException("设备未解锁，Keystore 暂不可用", e)
    } catch (e: GeneralSecurityException) {
        evictCacheOnKeyInvalidation(e)
        throw CryptoException("Keystore AES-GCM 解密失败", e)
    } catch (e: IllegalArgumentException) {
        throw CryptoException("密文格式非法", e)
    }

    private fun obtainKey(alias: String, loader: (String) -> SecretKey): SecretKey {
        synchronized(keyLock) {
            cachedKeys[alias]?.let { return it }
            val key = loader(alias)
            cachedKeys[alias] = key
            return key
        }
    }

    private fun obtainLegacyKey(): SecretKey {
        val alias = legacyAlias ?: throw CryptoException("缺少历史密钥别名，无法解密旧版密文")
        val loader = legacyKeyLoader ?: throw CryptoException("未配置历史密钥加载器")
        synchronized(keyLock) {
            cachedKeys[alias]?.let { return it }
            val key = loader(alias) ?: throw CryptoException("历史密钥不存在，无法解密旧版密文")
            cachedKeys[alias] = key
            return key
        }
    }

    /** 密钥被永久失效（锁屏变更/被删）时丢弃该 alias 缓存，下次调用重建/重取；异常仍向外抛 CryptoException。 */
    private fun evictCacheOnKeyInvalidation(e: GeneralSecurityException) {
        if ((e is java.security.InvalidKeyException && e !is UserNotAuthenticatedException) ||
            e is java.security.UnrecoverableKeyException ||
            e is java.security.KeyStoreException
        ) {
            synchronized(keyLock) { cachedKeys.clear() }
        }
    }

    companion object {
        /** 旧版 v1 密钥：无设备解锁绑定，仅用于解密历史密文（不再用于加密）。 */
        const val LEGACY_ALIAS = "fachuan.field.v1"

        /** 当前 v2 密钥：API 28+ 绑定设备解锁状态。 */
        const val DEFAULT_ALIAS = "fachuan.field.v2"
        const val IV_SIZE_BYTES = 12
        const val TAG_BITS = 128
        private const val TRANSFORMATION = "AES/GCM/NoPadding"
        private const val VERSION_V1: Byte = 1
        internal const val VERSION_V2: Byte = 2
    }
}

/** 真实 Android Keystore 取键/生成键逻辑（拆出便于纯 JVM 单测只验证缓存与密文格式）。 */
internal object AndroidKeystoreKeyLoader {
    private const val ANDROID_KEYSTORE = "AndroidKeyStore"

    fun loadOrCreate(alias: String): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getEntry(alias, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        val builder = KeyGenParameterSpec
            .Builder(
                alias,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            ).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setKeySize(256)
        // API 28+ 才能给 Keystore 密钥设置 setUnlockedDeviceRequired(true)（C-16）。
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            builder.setUnlockedDeviceRequired(true)
        }
        generator.init(builder.build())
        return generator.generateKey()
    }

    /** 仅加载已存在的历史密钥；不存在返回 null（绝不为旧别名新建随机密钥假装能解密旧密文）。 */
    fun load(alias: String): SecretKey? {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        return (keyStore.getEntry(alias, null) as? KeyStore.SecretKeyEntry)?.secretKey
    }
}
