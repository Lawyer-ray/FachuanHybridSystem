package top.xlaw.fachuan.data.auth

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import top.xlaw.fachuan.core.model.TokenPair
import top.xlaw.fachuan.core.security.AesGcmCryptoProvider
import top.xlaw.fachuan.core.security.CryptoException
import top.xlaw.fachuan.core.security.CryptoProvider
import top.xlaw.fachuan.core.security.CryptoUnavailableException

/**
 * [TokenStoreKeystore] 单测（纯 JVM 文件 + 内存 AES-GCM 替身，不触碰 AndroidKeyStore）：
 * 加密落盘不落明文、原子写不留 tmp、解密/JSON 失败 load 返回 null、save 失败抛 IllegalStateException、
 * clear 幂等。
 */
class TokenStoreKeystoreTest {
    @get:Rule
    val temp = TemporaryFolder()

    private fun crypto() = AesGcmCryptoProvider(ByteArray(32) { (it + 11).toByte() })

    @Test
    fun saveLoadClearRoundTrip() {
        val dir = temp.newFolder("files")
        val store = TokenStoreKeystore(dir, crypto())
        val tokens = TokenPair(access = "access-1", refresh = "refresh-1")
        store.save(tokens)
        val file = dir.resolve(TokenStoreKeystore.FILE_NAME)
        assertTrue(file.isFile)
        assertFalse(file.readText().contains("access-1"))
        assertFalse(dir.resolve("${TokenStoreKeystore.FILE_NAME}.tmp").exists())
        assertEquals(tokens, store.load())
        store.clear()
        assertFalse(file.exists())
        assertNull(store.load())
        store.clear() // 幂等
    }

    @Test
    fun loadReturnsNullOnCorruptCiphertextOrJson() {
        val dir = temp.newFolder("files")
        val crypto = crypto()
        val store = TokenStoreKeystore(dir, crypto)
        store.save(TokenPair("a", "r"))
        val file = dir.resolve(TokenStoreKeystore.FILE_NAME)
        file.writeText("not-a-ciphertext")
        assertNull(store.load())
        // 合法密文但 JSON 不是 TokenPair
        file.writeText(crypto.encrypt("{bad json"))
        assertNull(store.load())
        // 合法密文 JSON 缺字段
        file.writeText(crypto.encrypt("{\"access\":\"only\"}"))
        assertNull(store.load())
    }

    @Test
    fun saveFailureWrapsAsIllegalStateExceptionAndCleansTemp() {
        val dir = temp.newFolder("files")
        val crypto = crypto()
        val store = TokenStoreKeystore(dir, crypto)
        val failingStore = TokenStoreKeystore(
            dir,
            object : CryptoProvider {
                override fun encrypt(plaintext: String): String = throw CryptoException("key invalid")
                override fun decrypt(ciphertext: String): String = throw CryptoException("key invalid")
            },
        )
        assertThrows(IllegalStateException::class.java) { failingStore.save(TokenPair("a", "r")) }
        assertFalse(dir.resolve("${TokenStoreKeystore.FILE_NAME}.tmp").exists())
        // 原文件不受失败写入影响
        store.save(TokenPair("old", "old-r"))
        assertThrows(IllegalStateException::class.java) { failingStore.save(TokenPair("new", "new-r")) }
        assertEquals(TokenPair("old", "old-r"), store.load())
    }

    @Test
    fun missingFileReturnsNull() {
        val dir = temp.newFolder("files")
        assertNull(TokenStoreKeystore(dir, crypto()).load())
    }

    @Test
    fun loadRethrowsCryptoUnavailableSoCallerDoesNotTreatLockedDeviceAsLoggedOut() {
        val dir = temp.newFolder("files")
        val store = TokenStoreKeystore(dir, crypto())
        store.save(TokenPair("a", "r"))
        val locked = TokenStoreKeystore(
            dir,
            object : CryptoProvider {
                override fun encrypt(plaintext: String): String = error("unused")
                override fun decrypt(ciphertext: String): String = throw CryptoUnavailableException("device locked")
            },
        )
        assertThrows(CryptoUnavailableException::class.java) { locked.load() }
        // 真正损坏的密文仍按 load 契约返回 null（不抛异常）
        assertNull(
            TokenStoreKeystore(dir, crypto()).also {
                dir.resolve(TokenStoreKeystore.FILE_NAME).writeText("bad")
            }.load(),
        )
    }
}
