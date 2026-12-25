package top.xlaw.fachuan.core.security

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class DeepLinkTest {
    @Test
    fun parsesKnownHosts() {
        assertEquals(DeepLink.Destination.TaskCenter, DeepLink.parse("fachuan://task-center"))
        assertEquals(DeepLink.Destination.Session("abc123"), DeepLink.parse("fachuan://session/abc123"))
        assertEquals(DeepLink.Destination.CaseDetail(42), DeepLink.parse("fachuan://case/42"))
        assertEquals(DeepLink.Destination.ContractDetail(7), DeepLink.parse("fachuan://contract/7"))
        assertEquals(DeepLink.Destination.Web("/cases/1"), DeepLink.parse("fachuan://web/cases/1"))
        assertEquals(DeepLink.Destination.NewChat, DeepLink.parse("fachuan://new-chat"))
    }

    @Test
    fun rejectsEncodedSeparatorsAndQuery() {
        assertNull(DeepLink.parse("fachuan://session/%2e%2e"))
        assertNull(DeepLink.parse("fachuan://session/a%2fb"))
        assertNull(DeepLink.parse("fachuan://session/a?x=1"))
        assertNull(DeepLink.parse("fachuan://session/a#frag"))
        assertNull(DeepLink.parse("https://session/a"))
        assertNull(DeepLink.parse("fachuan://session/.."))
    }

    @Test
    fun rejectsNonWhitelistedWebRoot() {
        assertNull(DeepLink.parse("fachuan://web/evil"))
        assertEquals(DeepLink.Destination.Web("/"), DeepLink.parse("fachuan://web"))
    }

    @Test
    fun validatesSegments() {
        assertTrue(DeepLink.isValidSegment("abc-123_~"))
        assertFalse(DeepLink.isValidSegment(".."))
        assertFalse(DeepLink.isValidSegment("a/b"))
        assertFalse(DeepLink.isValidSegment("中文"))
    }
}
