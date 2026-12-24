package top.xlaw.fachuan.share

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.DraftAttachment

class ShareRulesTest {
    @Test
    fun sanitizeFilenameKeepsOnlyLastSegment() {
        assertEquals("报告.pdf", ShareRules.sanitizeFilename("下载/案件材料/报告.pdf"))
        assertEquals("report.pdf", ShareRules.sanitizeFilename("C:\\Users\\someone\\report.pdf"))
        assertEquals("passwd", ShareRules.sanitizeFilename("../../etc/passwd"))
        assertEquals("", ShareRules.sanitizeFilename("/"))
        assertEquals("", ShareRules.sanitizeFilename("folder/"))
    }

    @Test
    fun sanitizeFilenameStripsControlCharsAndDotNames() {
        assertEquals("badname.pdf", ShareRules.sanitizeFilename("bad\u0000\nname.pdf"))
        assertEquals("tab.pdf", ShareRules.sanitizeFilename("  tab\t.pdf  "))
        assertEquals("", ShareRules.sanitizeFilename(".."))
        assertEquals("", ShareRules.sanitizeFilename("."))
        assertEquals("", ShareRules.sanitizeFilename(""))
    }

    @Test
    fun sanitizeFilenameNeverReturnsPathSeparators() {
        val samples = listOf("a/b/c.pdf", "a\\b\\c.pdf", "/a/b/", "x//y.pdf", "..\\..\\evil.txt")
        for (raw in samples) {
            val cleaned = ShareRules.sanitizeFilename(raw)
            assertFalse(cleaned.contains('/'))
            assertFalse(cleaned.contains('\\'))
        }
    }

    @Test
    fun allowedExtensionsMatchCoreWhitelist() {
        assertTrue(ShareRules.isAllowedExtension("a.pdf"))
        assertTrue(ShareRules.isAllowedExtension("A.PDF"))
        assertTrue(ShareRules.isAllowedExtension("report.v2.docx"))
        for (ext in DraftAttachment.allowedExtensions) {
            assertTrue(ShareRules.isAllowedExtension("file.$ext"))
        }
        assertFalse(ShareRules.isAllowedExtension("a.exe"))
        assertFalse(ShareRules.isAllowedExtension("a"))
        assertFalse(ShareRules.isAllowedExtension("a."))
        assertFalse(ShareRules.isAllowedExtension(".pdf"))
        assertFalse(ShareRules.isAllowedExtension("a.pdf.exe"))
        assertFalse(ShareRules.isAllowedExtension("dir/a.pdf"))
        assertFalse(ShareRules.isAllowedExtension("dir\\a.pdf"))
    }

    @Test
    fun withinLimitUsesTwentyMegabyteCap() {
        assertTrue(ShareRules.withinLimit(0))
        assertTrue(ShareRules.withinLimit(1))
        assertTrue(ShareRules.withinLimit(DraftAttachment.MAX_BYTES))
        assertFalse(ShareRules.withinLimit(DraftAttachment.MAX_BYTES + 1))
        assertFalse(ShareRules.withinLimit(-1))
    }

    @Test
    fun mimeForFilenameMatchesAppleTable() {
        assertEquals("application/pdf", ShareRules.mimeForFilename("a.pdf"))
        assertEquals(
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            ShareRules.mimeForFilename("a.DOCX"),
        )
        assertEquals("application/msword", ShareRules.mimeForFilename("a.doc"))
        assertEquals("image/png", ShareRules.mimeForFilename("a.png"))
        assertEquals("image/jpeg", ShareRules.mimeForFilename("a.jpg"))
        assertEquals("image/jpeg", ShareRules.mimeForFilename("a.jpeg"))
        assertEquals("image/tiff", ShareRules.mimeForFilename("a.tif"))
        assertEquals("image/tiff", ShareRules.mimeForFilename("a.tiff"))
        assertEquals("text/plain", ShareRules.mimeForFilename("a.txt"))
        assertEquals("application/octet-stream", ShareRules.mimeForFilename("a.exe"))
        assertEquals("application/octet-stream", ShareRules.mimeForFilename("noext"))
    }
}
