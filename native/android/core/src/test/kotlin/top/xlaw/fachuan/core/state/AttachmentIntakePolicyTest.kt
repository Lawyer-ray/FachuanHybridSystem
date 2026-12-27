package top.xlaw.fachuan.core.state

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.DraftAttachment

/** 附件全链路（X4）纯逻辑：总量 60MB 预算、批量计划、图片定型、下载后预览类型判定。 */
class AttachmentIntakePolicyTest {
    private val mb = 1024 * 1024

    @Test
    fun planBatchAcceptsUntilTotalBudgetAndCountsOverflow() {
        // 已有 50MB，本次选 3 件各 4MB：只能装下 2 件（58MB），第 3 件超 60MB
        val plan = AttachmentIntakePolicy.planBatch(
            currentTotalBytes = 50 * mb,
            sizes = listOf(4 * mb, 4 * mb, 4 * mb),
        )
        assertEquals(listOf(0, 1), plan.accepted)
        assertEquals(listOf(2), plan.rejectedIndices)
        assertEquals(1, plan.rejectedForLimit)
        assertEquals(0, plan.rejectedForInvalid)
        assertTrue(plan.hasLimitOverflow)
    }

    @Test
    fun planBatchRejectsOversizeOrEmptyAsInvalid() {
        val plan = AttachmentIntakePolicy.planBatch(
            currentTotalBytes = 0,
            sizes = listOf(0, DraftAttachment.MAX_BYTES + 1, 1024),
        )
        assertEquals(listOf(2), plan.accepted)
        assertEquals(2, plan.rejectedForInvalid)
        assertEquals(0, plan.rejectedForLimit)
    }

    @Test
    fun planBatchEmptyCurrentAllowsThreeTwentyMbFiles() {
        val plan = AttachmentIntakePolicy.planBatch(0, listOf(20 * mb, 20 * mb, 20 * mb))
        assertEquals(listOf(0, 1, 2), plan.accepted)
        assertFalse(plan.hasLimitOverflow)
    }

    @Test
    fun limitMessagesAreActionableChinese() {
        assertTrue(AttachmentIntakePolicy.limitMessage(2, 1).contains("60MB"))
        assertTrue(AttachmentIntakePolicy.limitMessage(2, 1).contains("另有 1 个"))
        assertTrue(AttachmentIntakePolicy.limitMessage(0, 2).contains("60MB"))
        assertEquals("", AttachmentIntakePolicy.limitMessage(2, 0))
        assertTrue(AttachmentIntakePolicy.invalidMessage(2).contains("20MB"))
        assertEquals("", AttachmentIntakePolicy.invalidMessage(0))
    }

    @Test
    fun remainingBytesNeverNegative() {
        assertEquals(10 * mb, AttachmentIntakePolicy.remainingBytes(50 * mb))
        assertEquals(0, AttachmentIntakePolicy.remainingBytes(70 * mb))
    }

    @Test
    fun imageMimeExtensionMapping() {
        assertTrue(AttachmentIntakePolicy.isImageMime("image/png"))
        assertTrue(AttachmentIntakePolicy.isImageMime(" IMAGE/JPEG "))
        assertFalse(AttachmentIntakePolicy.isImageMime("application/pdf"))
        assertFalse(AttachmentIntakePolicy.isImageMime(null))
        assertEquals("png", AttachmentIntakePolicy.extensionForImageMime("image/png"))
        assertEquals("jpg", AttachmentIntakePolicy.extensionForImageMime("image/jpeg"))
        assertEquals("tiff", AttachmentIntakePolicy.extensionForImageMime("image/tiff"))
        assertNull(AttachmentIntakePolicy.extensionForImageMime("image/gif"))
        assertEquals("album-123.png", AttachmentIntakePolicy.imageFilename("image/png", "album", 123))
        assertNull(AttachmentIntakePolicy.imageFilename("image/webp", "paste", 1))
    }

    @Test
    fun previewKindUsesMagicBytesOverExtension() {
        val pdf = "%PDF-1.7".toByteArray()
        assertEquals(AttachmentIntakePolicy.PreviewKind.Pdf, AttachmentIntakePolicy.previewKind("a.pdf", pdf))
        // 无扩展名但带 PDF 魔数仍按 PDF 预览
        assertEquals(AttachmentIntakePolicy.PreviewKind.Pdf, AttachmentIntakePolicy.previewKind("blob", pdf))
        val png = byteArrayOf(0x89.toByte(), 'P'.code.toByte(), 'N'.code.toByte(), 'G'.code.toByte(), 1, 2)
        assertEquals(
            AttachmentIntakePolicy.PreviewKind.Image,
            AttachmentIntakePolicy.previewKind("证据.png", png),
        )
        val jpg = byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 0)
        assertEquals(
            AttachmentIntakePolicy.PreviewKind.Image,
            AttachmentIntakePolicy.previewKind("scan.jpg", jpg),
        )
        val txt = "这是一段笔录".toByteArray()
        assertEquals(AttachmentIntakePolicy.PreviewKind.Text, AttachmentIntakePolicy.previewKind("笔录.txt", txt))
        assertEquals(AttachmentIntakePolicy.PreviewKind.Text, AttachmentIntakePolicy.previewKind("note", txt))
        val binary = ByteArray(64) { 0 }
        assertEquals(
            AttachmentIntakePolicy.PreviewKind.Unsupported,
            AttachmentIntakePolicy.previewKind("a.docx", binary),
        )
    }
}
