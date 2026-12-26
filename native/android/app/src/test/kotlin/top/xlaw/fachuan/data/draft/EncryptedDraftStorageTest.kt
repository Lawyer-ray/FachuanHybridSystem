package top.xlaw.fachuan.data.draft

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import top.xlaw.fachuan.core.security.AesGcmCryptoProvider
import top.xlaw.fachuan.core.security.CryptoProvider

/** [EncryptedDraftStorage] 单测：原子写、临时文件不残留、内容未变跳过重加密、解密失败不覆盖原件。 */
class EncryptedDraftStorageTest {
    @get:Rule
    val temp = TemporaryFolder()

    private class CountingCrypto(delegate: CryptoProvider) : CryptoProvider {
        var encrypts = 0
        var decrypts = 0
        private val inner = delegate
        override fun encrypt(plaintext: String): String {
            encrypts += 1
            return inner.encrypt(plaintext)
        }

        override fun decrypt(ciphertext: String): String {
            decrypts += 1
            return inner.decrypt(ciphertext)
        }
    }

    private fun crypto() = CountingCrypto(AesGcmCryptoProvider(ByteArray(32) { (it + 3).toByte() }))

    @Test
    fun writeReadWipeRoundTripLeavesNoTempFile() {
        val dir = temp.newFolder("drafts")
        val crypto = crypto()
        val storage = EncryptedDraftStorage(dir, crypto)
        val bytes = "{\"drafts\":\"机密草稿\"}".toByteArray(Charsets.UTF_8)

        storage.write("acct_1-a", bytes)
        val file = dir.resolve("acct_1-a.v1")
        assertTrue(file.isFile)
        assertFalse(dir.resolve("acct_1-a.v1.tmp").exists())
        val cipherText = file.readText()
        assertFalse(cipherText.contains("机密草稿"))

        storage.write("acct_1-a", bytes)
        assertEquals(1, crypto.encrypts) // 内容未变：不重复加密 + fsync

        val changed = "{\"drafts\":\"机密草稿-改\"}".toByteArray(Charsets.UTF_8)
        storage.write("acct_1-a", changed)
        assertEquals(2, crypto.encrypts)
        assertFalse(dir.resolve("acct_1-a.v1.tmp").exists())

        assertArrayEquals(changed, storage.read("acct_1-a"))
        assertEquals(1, crypto.decrypts)

        storage.wipe("acct_1-a")
        assertFalse(file.exists())
        assertNull(storage.read("acct_1-a"))
        // 指纹随 wipe 清除：再次写入相同内容必须重新落盘
        storage.write("acct_1-a", changed)
        assertEquals(3, crypto.encrypts)
    }

    @Test
    fun writeSameContentAgainAfterExternalDeletionRewritesFile() {
        val dir = temp.newFolder("drafts")
        val crypto = crypto()
        val storage = EncryptedDraftStorage(dir, crypto)
        val bytes = "same".toByteArray()
        storage.write("acct", bytes)
        assertTrue(dir.resolve("acct.v1").delete())
        // 文件被外部删除后，即使内容相同也必须重写（否则静默丢数据）
        storage.write("acct", bytes)
        assertEquals(2, crypto.encrypts)
        assertArrayEquals(bytes, storage.read("acct"))
    }

    @Test
    fun readFailureAfterWriteIsReturnedNotSilentlySwallowed() {
        val dir = temp.newFolder("drafts")
        val crypto = crypto()
        val storage = EncryptedDraftStorage(dir, crypto)
        storage.write("acct", "plain".toByteArray())
        // 篡改密文 -> read 必须抛异常（DraftBook 据此转 memory-only 而不覆盖原件）
        val file = dir.resolve("acct.v1")
        file.writeText("tampered")
        assertThrows(Exception::class.java) { storage.read("acct") }
    }

    @Test
    fun rejectsPathTraversalAccountId() {
        val storage = EncryptedDraftStorage(temp.newFolder("drafts"), crypto())
        assertThrows(IllegalArgumentException::class.java) { storage.write("../evil", byteArrayOf(1)) }
        assertThrows(IllegalArgumentException::class.java) { storage.read("a/b") }
        assertThrows(IllegalArgumentException::class.java) { storage.wipe("") }
    }

    @Test
    fun differentAccountsAreIsolated() {
        val dir = temp.newFolder("drafts")
        val storage = EncryptedDraftStorage(dir, crypto())
        storage.write("acct-a", "草稿A".toByteArray())
        storage.write("acct-b", "草稿B".toByteArray())
        assertEquals("草稿A", String(storage.read("acct-a")!!))
        assertEquals("草稿B", String(storage.read("acct-b")!!))
        storage.wipe("acct-a")
        assertNull(storage.read("acct-a"))
        assertEquals("草稿B", String(storage.read("acct-b")!!))
    }
}
