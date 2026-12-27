package top.xlaw.fachuan.data.crypto

import android.security.keystore.UserNotAuthenticatedException
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.security.AesGcmCryptoProvider
import top.xlaw.fachuan.core.security.CryptoException
import top.xlaw.fachuan.core.security.CryptoUnavailableException
import java.util.Base64
import java.util.Collections
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey

/**
 * [KeystoreCryptoProvider] 的纯 JVM 单测：用注入的 keyLoader 替代 AndroidKeyStore IPC，
 * 验证密钥缓存命中（不再每次 load+getEntry）、alias 切换即缓存失效、并发首取只生成一次、
 * 密文格式与 `:core` AesGcmCryptoProvider 一致（v1 + 12B IV + GCM tag，Base64 无换行）。
 */
class KeystoreCryptoProviderTest {
    private fun aesKey(): SecretKey = KeyGenerator.getInstance("AES").apply { init(256) }.generateKey()

    @Test
    fun cachesSecretKeyAcrossEncryptAndDecryptCalls() {
        val loads = AtomicInteger(0)
        val key = aesKey()
        val provider = KeystoreCryptoProvider("alias-a", keyLoader = {
            loads.incrementAndGet()
            key
        })
        repeat(50) {
            val ciphertext = provider.encrypt("法穿 Keystore 缓存测试 $it")
            assertEquals("法穿 Keystore 缓存测试 $it", provider.decrypt(ciphertext))
        }
        assertEquals(1, loads.get())
    }

    @Test
    fun aliasChangeInvalidatesCachedKey() {
        val loads = AtomicInteger(0)
        val keys = ArrayDeque(listOf(aesKey(), aesKey()))
        val seenAliases = ArrayList<String>()
        val provider = KeystoreCryptoProvider("alias-a", keyLoader = { alias ->
            loads.incrementAndGet()
            seenAliases.add(alias)
            keys.removeFirst()
        })
        provider.encrypt("one")
        assertEquals(1, loads.get())
        assertEquals("alias-a", seenAliases[0])

        provider.keyAlias = "alias-b"
        provider.encrypt("two")
        assertEquals(2, loads.get())
        assertEquals("alias-b", seenAliases[1])
        // alias 未再变，后续调用继续命中缓存
        provider.encrypt("three")
        assertEquals(2, loads.get())
    }

    @Test
    fun concurrentFirstUseLoadsKeyOnlyOnce() {
        val loads = AtomicInteger(0)
        val key = aesKey()
        val provider = KeystoreCryptoProvider("alias-a", keyLoader = {
            loads.incrementAndGet()
            Thread.sleep(30)
            key
        })
        val threads = 16
        val pool = Executors.newFixedThreadPool(threads)
        val ready = CountDownLatch(threads)
        val go = CountDownLatch(1)
        val ciphertexts = Collections.synchronizedList(ArrayList<String>())
        repeat(threads) {
            pool.execute {
                ready.countDown()
                go.await()
                ciphertexts.add(provider.encrypt("并发首取"))
            }
        }
        assertTrue(ready.await(5, TimeUnit.SECONDS))
        go.countDown()
        pool.shutdown()
        assertTrue(pool.awaitTermination(10, TimeUnit.SECONDS))
        assertEquals(1, loads.get())
        assertEquals(threads, ciphertexts.size)
    }

    @Test
    fun ciphertextFormatMatchesCoreAesGcmLayout() {
        val provider = KeystoreCryptoProvider("alias-a", keyLoader = { aesKey() })
        val encrypted = provider.encrypt("secret")
        assertTrue(!encrypted.contains("\n"))
        val payload = java.util.Base64.getDecoder().decode(encrypted)
        assertEquals(KeystoreCryptoProvider.VERSION_V2.toInt(), payload[0].toInt())
        assertEquals(1 + KeystoreCryptoProvider.IV_SIZE_BYTES, payload.size - "secret".toByteArray().size - 16)
        val again = provider.encrypt("secret")
        assertNotEquals(encrypted, again) // 随机 IV
        assertEquals("secret", provider.decrypt(again))
    }

    @Test
    fun decryptRejectsTamperedOrLegacyBase64WithoutCrash() {
        val provider = KeystoreCryptoProvider("alias-a", keyLoader = { aesKey() })
        assertThrows(CryptoException::class.java) { provider.decrypt("很短") }
        assertThrows(CryptoException::class.java) { provider.decrypt("!!!not-base64!!!") }
        val encrypted = provider.encrypt("secret")
        assertThrows(CryptoException::class.java) { provider.decrypt(encrypted.dropLast(2) + "AA") }
    }

    @Test
    fun v2EncryptUsesVersionTwoAndLegacyV1CiphertextStillDecryptsWithOldAliasKey() {
        val legacyKey = aesKey()
        val currentKey = aesKey()
        val seenLegacyAliases = ArrayList<String>()
        val provider = KeystoreCryptoProvider(
            initialAlias = KeystoreCryptoProvider.DEFAULT_ALIAS,
            keyLoader = { currentKey },
            legacyAlias = KeystoreCryptoProvider.LEGACY_ALIAS,
            legacyKeyLoader = { alias ->
                seenLegacyAliases.add(alias)
                legacyKey
            },
        )
        val encrypted = provider.encrypt("新密文")
        val payload = Base64.getDecoder().decode(encrypted)
        assertEquals(KeystoreCryptoProvider.VERSION_V2.toInt(), payload[0].toInt())
        assertEquals("新密文", provider.decrypt(encrypted))
        assertTrue(seenLegacyAliases.isEmpty())

        // 旧版 v1 密文（:core AesGcmCryptoProvider 同格式）继续用历史别名密钥解密，不破坏老用户数据。
        val oldCiphertext = AesGcmCryptoProvider(legacyKey.encoded).encrypt("旧密文")
        assertEquals(1, Base64.getDecoder().decode(oldCiphertext)[0].toInt())
        assertEquals("旧密文", provider.decrypt(oldCiphertext))
        assertEquals(listOf(KeystoreCryptoProvider.LEGACY_ALIAS), seenLegacyAliases)
    }

    @Test
    fun legacyV1WithoutExistingKeyFailsInsteadOfCreatingRandomKey() {
        val provider = KeystoreCryptoProvider(
            initialAlias = KeystoreCryptoProvider.DEFAULT_ALIAS,
            keyLoader = { aesKey() },
            legacyAlias = KeystoreCryptoProvider.LEGACY_ALIAS,
            legacyKeyLoader = { null },
        )
        val oldCiphertext = AesGcmCryptoProvider(aesKey().encoded).encrypt("旧密文")
        assertThrows(CryptoException::class.java) { provider.decrypt(oldCiphertext) }
    }

    @Test
    fun lockedDeviceMapsToCryptoUnavailableExceptionAndRecoversOnRetry() {
        val key = aesKey()
        val locked = AtomicInteger(1)
        val provider = KeystoreCryptoProvider(
            initialAlias = KeystoreCryptoProvider.DEFAULT_ALIAS,
            keyLoader = {
                if (locked.get() == 1) throw UserNotAuthenticatedException("device locked")
                key
            },
        )
        assertThrows(CryptoUnavailableException::class.java) { provider.encrypt("x") }
        // 解锁后可重试成功（缓存在失败时未写入）
        locked.set(0)
        val ciphertext = provider.encrypt("x")
        assertEquals("x", provider.decrypt(ciphertext))
    }

    @Test
    fun currentAndLegacyAliasesAreVersionedSoOldKeysStayDecryptable() {
        assertEquals("fachuan.field.v2", KeystoreCryptoProvider.DEFAULT_ALIAS)
        assertEquals("fachuan.field.v1", KeystoreCryptoProvider.LEGACY_ALIAS)
        assertTrue(KeystoreCryptoProvider.DEFAULT_ALIAS != KeystoreCryptoProvider.LEGACY_ALIAS)
    }
}
