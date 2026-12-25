package top.xlaw.fachuan.core.security

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class AccountNamespaceTest {
    @Test
    fun derivesStableNamespace() {
        val first = AccountNamespace.fromAccountId("lawyer-1")
        val second = AccountNamespace.fromAccountId("lawyer-1")
        assertEquals(first, second)
        assertEquals(16 + "acct-".length, first.value.length)
    }

    @Test
    fun distinctAccountsGetDistinctNamespaces() {
        assertNotEquals(
            AccountNamespace.fromAccountId("lawyer-1"),
            AccountNamespace.fromAccountId("lawyer-2"),
        )
    }

    @Test
    fun rejectsBlankInput() {
        assertThrows(IllegalArgumentException::class.java) {
            AccountNamespace.fromAccountId("   ")
        }
    }
}
