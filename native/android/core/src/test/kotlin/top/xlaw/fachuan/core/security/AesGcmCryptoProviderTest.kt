package top.xlaw.fachuan.core.security

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class AesGcmCryptoProviderTest {
    private val key = ByteArray(32) { (it + 1).toByte() }
    private val provider = AesGcmCryptoProvider(key)

    @Test
    fun roundTripsUtf8() {
        val plaintext = "法穿草稿：客户机密 🐿"
        val encrypted = provider.encrypt(plaintext)
        assertNotEquals(plaintext, encrypted)
        assertEquals(plaintext, provider.decrypt(encrypted))
    }

    @Test
    fun randomNonceMakesCiphertextDiffer() {
        val first = provider.encrypt("same")
        val second = provider.encrypt("same")
        assertNotEquals(first, second)
        assertEquals("same", provider.decrypt(first))
        assertEquals("same", provider.decrypt(second))
    }

    @Test
    fun rejectsTamperedCiphertext() {
        val encrypted = provider.encrypt("secret")
        val tampered = encrypted.dropLast(2) + "AA"
        assertThrows(CryptoException::class.java) { provider.decrypt(tampered) }
    }

    @Test
    fun rejectsWrongKeyLength() {
        assertThrows(IllegalArgumentException::class.java) {
            AesGcmCryptoProvider(ByteArray(16))
        }
    }
}
