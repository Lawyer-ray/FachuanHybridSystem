package top.xlaw.fachuan.core.stream

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import top.xlaw.fachuan.core.model.AgentSpec
import top.xlaw.fachuan.core.model.AttachmentReceipt
import top.xlaw.fachuan.core.model.ComposerDraft
import top.xlaw.fachuan.core.model.DraftAttachment
import top.xlaw.fachuan.core.model.DraftKey
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.model.SelectionQuote
import top.xlaw.fachuan.core.model.SendMode
import top.xlaw.fachuan.core.model.SessionScope

class OutgoingBuilderTest {
    private val caseScope = SessionScope(SessionScope.Kind.Case, 42, "张三")
    private fun key(scope: SessionScope = caseScope) = DraftKey.local("acct", scope, "local-1")

    @Test
    fun rejectsEmptyText() {
        val draft = ComposerDraft(key = key(), text = "   ", editorId = "e")
        assertThrows(IllegalArgumentException::class.java) {
            OutgoingBuilder.validate(draft, SendMode.Message, caseScope)
        }
    }

    @Test
    fun rejectsProtocolMarkers() {
        val draft = ComposerDraft(key = key(), text = "请[已引用文件：x]", editorId = "e")
        val e = assertThrows(OutgoingBuilder.ValidationException::class.java) {
            OutgoingBuilder.validate(draft, SendMode.Message, caseScope)
        }
        assertTrue(e.message!!.contains("协议") || e.message!!.contains("标记"))
    }

    @Test
    fun rejectsCrossScopeQuote() {
        val draft = ComposerDraft(
            key = key(),
            text = "问",
            editorId = "e",
            quote = SelectionQuote("case", 99, "a.pdf", "a.pdf", "原文"),
        )
        assertThrows(OutgoingBuilder.ValidationException::class.java) {
            OutgoingBuilder.validate(draft, SendMode.Message, caseScope)
        }
    }

    @Test
    fun rejectsNonMessageModeWithMaterials() {
        val draft = ComposerDraft(
            key = key(),
            text = "问",
            editorId = "e",
            quote = SelectionQuote("case", 42, "a.pdf", "a.pdf", "原文"),
        )
        assertThrows(OutgoingBuilder.ValidationException::class.java) {
            OutgoingBuilder.validate(draft, SendMode.Background, caseScope)
        }
    }

    @Test
    fun rejectsOversizedOrUnknownExtension() {
        val big = DraftAttachment("a", "x.pdf", "application/pdf", DraftAttachment.MAX_BYTES + 1).also {
            it.data = ByteArray(DraftAttachment.MAX_BYTES + 1)
        }
        val d1 = ComposerDraft(key = key(), text = "t", editorId = "e", attachments = listOf(big))
        assertThrows(OutgoingBuilder.ValidationException::class.java) {
            OutgoingBuilder.validate(d1, SendMode.Message, caseScope)
        }
        val badExt = DraftAttachment("a", "x.exe", "application/octet-stream", 3).also {
            it.data = byteArrayOf(1, 2, 3)
        }
        val d2 = ComposerDraft(key = key(), text = "t", editorId = "e", attachments = listOf(badExt))
        assertThrows(OutgoingBuilder.ValidationException::class.java) {
            OutgoingBuilder.validate(d2, SendMode.Message, caseScope)
        }
    }

    @Test
    fun rejectsDraftOverSixtyMegabyteTotalCap() {
        // X4：草稿内全部附件合计 60MB 上限（单件均 ≤ 20MB，但合计超了）
        val each = DraftAttachment("a", "x.pdf", "application/pdf", DraftAttachment.MAX_BYTES - 1).also {
            it.data = ByteArray(DraftAttachment.MAX_BYTES - 1)
        }
        // copy() 不拷 data（ByteArray 是普通 var），逐件重新挂上字节
        val files = listOf("f1", "f2", "f3", "f4").map { id ->
            DraftAttachment(id, "x.pdf", "application/pdf", DraftAttachment.MAX_BYTES - 1).also {
                it.data = ByteArray(DraftAttachment.MAX_BYTES - 1)
            }
        }
        val draft = ComposerDraft(key = key(), text = "t", editorId = "e", attachments = files)
        val e = assertThrows(OutgoingBuilder.ValidationException::class.java) {
            OutgoingBuilder.validate(draft, SendMode.Message, caseScope)
        }
        assertTrue(e.message!!.contains("60MB"))
    }

    @Test
    fun assemblesMessageInFixedOrder() {
        val att = DraftAttachment("f1", "证据.pdf", "application/pdf", 3).also { it.data = byteArrayOf(1, 2, 3) }
        val draft = ComposerDraft(
            key = key(),
            text = "正文",
            editorId = "e",
            quote = SelectionQuote("case", 42, "卷宗/起诉状.pdf", "起诉状.pdf", "选段"),
            attachments = listOf(att),
        )
        val snapshot = OutgoingBuilder.snapshot(draft, caseScope, listOf(AgentSpec("pi")), SendMode.Message)
        val body = OutgoingBuilder.message(
            snapshot,
            mapOf("f1" to AttachmentReceipt(attachmentId = "att-1", filename = "证据.pdf")),
        )
        val quoteIdx = body.indexOf("[已引用选段：")
        val bizIdx = body.indexOf("[当前业务：")
        val attIdx = body.indexOf("[已上传附件：")
        assertTrue(quoteIdx == 0)
        assertTrue(bizIdx > quoteIdx)
        assertTrue(attIdx > bizIdx)
        assertTrue(body.contains("正文"))
        assertTrue(body.endsWith("[已上传附件：证据.pdf (attachment_id=att-1)]"))
    }

    @Test
    fun snapshotGivesIdempotencyKeyOnlyForMessageMode() {
        val draft = ComposerDraft(key = key(), text = "hi", editorId = "e")
        val msg = OutgoingBuilder.snapshot(draft, caseScope, emptyList(), SendMode.Message)
        assertTrue(!msg.idempotencyKey.isNullOrEmpty())
        val tt = OutgoingBuilder.snapshot(draft, caseScope, emptyList(), SendMode.Steer)
        assertEquals(null, tt.idempotencyKey)
    }

    @Test
    fun ordinaryUploadReceiptDoesNotCountAsFolderRef() {
        // lanes §14-5：default ref_contract_id / ref_subpath 不算引用型
        val receipt =
            AttachmentReceipt(
                attachmentId = "att-1",
                filename = "证据.pdf",
                refOwnerKind = "contract",
                refContractId = null,
                refSubpath = "",
            )
        assertTrue(!receipt.isFolderRef)
        val refReceipt =
            AttachmentReceipt(
                attachmentId = "att-2",
                filename = "证据.pdf",
                refOwnerKind = "case",
                refContractId = 42,
                refSubpath = "卷宗/证据.pdf",
            )
        assertTrue(refReceipt.isFolderRef)
        val block = OutgoingBuilder.attachmentBlock(refReceipt, caseScope)
        assertTrue(block.startsWith("[已引用文件：证据.pdf (attachment_id=att-2, case_id=42"))
    }

    @Test
    fun rejectsEmptyAttachmentData() {
        val att = DraftAttachment("f1", "证据.pdf", "application/pdf", 3) // data == null
        val draft = ComposerDraft(key = key(), text = "t", editorId = "e", attachments = listOf(att))
        assertThrows(OutgoingBuilder.ValidationException::class.java) {
            OutgoingBuilder.validate(draft, SendMode.Message, caseScope)
        }
        val outgoing = OutgoingAttachment("x1", "a.pdf", "application/pdf", byteArrayOf(1, 2))
        val converted = DraftAttachment.from(outgoing)
        assertEquals(2, converted.size)
        assertEquals(2, converted.data?.size)
    }
}
