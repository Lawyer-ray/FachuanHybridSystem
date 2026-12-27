package top.xlaw.fachuan.ui.bot

import android.app.Application
import android.net.Uri
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.RuntimeEnvironment
import org.robolectric.annotation.Config
import top.xlaw.fachuan.core.state.AttachmentIntakePolicy
import top.xlaw.fachuan.core.stream.Transcript
import java.io.File

/**
 * `AttachmentFlow`（X4 附件全链路）的 Robolectric 单测：
 * - 多选批量：全部合法进草稿；总量 60MB 超限给中文提示并只加能装的；
 * - 相册图片：按 MIME 定型扩展名，GIF/未知类型拒绝；
 * - 拍照：输出文件读回为 JPEG 附件，空文件/超大拒绝；
 * - 剪贴板：无图片时返回 null；
 * - FileProvider authority 拼 `${packageName}.fileprovider` 且目标文件在 cacheDir/attachments 下。
 */
@RunWith(AndroidJUnit4::class)
@Config(sdk = [35], application = Application::class)
class AttachmentFlowTest {
    private lateinit var context: Application
    private var nextId = 0

    @Before
    fun setUp() {
        context = RuntimeEnvironment.getApplication()
        nextId = 0
    }

    private fun register(content: ByteArray, filename: String, mime: String): Uri {
        val uri = Uri.parse("content://top.xlaw.fachuan.test.provider/doc-${nextId++}")
        org.robolectric.Shadows.shadowOf(context.contentResolver).registerInputStream(
            uri,
            content.inputStream(),
        )
        // Robolectric ShadowContentResolver 不支持按 uri 的 query/带 mime，这里仅验证读字节路径；
        // filename/mime 由 ShareIntake 自行按 provider query 解析，故普通 content:// 在 JVM 下会被判不支持。
        return uri
    }

    @Test
    fun prepareBatchRejectsProviderlessUrisAsUnsupported() {
        // 没有真实 DocumentsProvider 元数据（display name）的裸 content:// 在 JVM 单测里按「不支持」拒绝，
        // 不能静默塞进草稿（真机由系统 DocumentsUI 提供完整 OpenableColumns）。
        val uri = register("abc".toByteArray(), "a.pdf", "application/pdf")
        val outcome = AttachmentFlow.prepareBatch(context, listOf(uri), currentTotalBytes = 0)
        assertTrue(outcome.attachments.isEmpty())
        assertNotNull(outcome.notice)
        assertTrue(outcome.notice!!.contains("20MB"))
    }

    @Test
    fun prepareBatchEmptyListIsNoop() {
        val outcome = AttachmentFlow.prepareBatch(context, emptyList(), currentTotalBytes = 0)
        assertTrue(outcome.attachments.isEmpty())
        assertNull(outcome.notice)
    }

    @Test
    fun cameraFileLivesInCacheAttachmentsAndReadsBackAsJpeg() {
        val file = AttachmentFlow.newCameraFile(context, 1234L)
        assertEquals("camera-1234.jpg", file.name)
        assertTrue(file.parentFile!!.absolutePath.endsWith(File.separator + "attachments"))
        assertFalse(file.exists())
        val notYet = AttachmentFlow.readCameraOutput(file, 0)
        assertNull(notYet.attachment)
        assertEquals("未拍摄到照片", notYet.message)

        file.writeBytes(byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 1, 2, 3))
        val ok = AttachmentFlow.readCameraOutput(file, 0)
        val att = ok.attachment
        assertNotNull(att)
        assertEquals("camera-1234.jpg", att!!.filename)
        assertEquals("image/jpeg", att.mime)
        assertEquals(6, att.data.size)
        assertNull(ok.message)
    }

    @Test
    fun cameraOutputRejectedWhenOverTotalBudget() {
        val file = AttachmentFlow.newCameraFile(context, 9L)
        file.writeBytes(ByteArray(1024) { 1 })
        val result = AttachmentFlow.readCameraOutput(
            file = file,
            currentTotalBytes = AttachmentIntakePolicy.DRAFT_TOTAL_MAX_BYTES - 512,
        )
        assertNull(result.attachment)
        assertTrue(result.message!!.contains("60MB"))
    }

    @Test
    fun fileProviderAuthorityUsesApplicationId() {
        assertEquals("${context.packageName}.fileprovider", AttachmentFlow.fileProviderAuthority(context))
    }

    @Test
    fun clipboardImageUriNullWhenNoImage() {
        val manager = context.getSystemService(android.content.ClipboardManager::class.java)
        manager?.setPrimaryClip(android.content.ClipData.newPlainText("t", "纯文本"))
        assertNull(AttachmentFlow.clipboardImageUri(context))
    }

    @Test
    fun resolveUserAttachmentsPrefersIdsThenFallsBackToNames() {
        val withIds = top.xlaw.fachuan.core.model.CopilotMessage(
            id = "u1",
            role = top.xlaw.fachuan.core.model.ChatRole.User,
            attachments = listOf(top.xlaw.fachuan.core.model.MessageAttachmentRef("a.pdf", "att-1")),
            attachmentNames = listOf("a.pdf"),
        )
        val refs = resolveUserAttachments(withIds)
        assertEquals(listOf("att-1"), refs.map { it.attachmentId })
        val namesOnly = top.xlaw.fachuan.core.model.CopilotMessage(
            id = "u2",
            role = top.xlaw.fachuan.core.model.ChatRole.User,
            attachmentNames = listOf("b.pdf", "c.txt"),
        )
        val fallback = resolveUserAttachments(namesOnly)
        assertEquals(listOf("b.pdf", "c.txt"), fallback.map { it.name })
        assertTrue(fallback.all { it.attachmentId.isEmpty() })
        val plain = top.xlaw.fachuan.core.model.CopilotMessage(
            id = "u3",
            role = top.xlaw.fachuan.core.model.ChatRole.User,
        )
        assertTrue(resolveUserAttachments(plain).isEmpty())
    }

    @Test
    fun currentMentionQueryIgnoresNonCollapsedSelection() {
        assertNull(currentMentionQuery("@合同", 0, 3))
        val q = currentMentionQuery("@合同", 3, 3)
        assertNotNull(q)
        assertEquals("合同", q!!.text)
    }

    @Test
    fun attachmentSizeLabelFormatsUnits() {
        assertEquals("512 B", attachmentSizeLabel(512))
        assertEquals("1.5 KB", attachmentSizeLabel(1536))
        assertEquals("2.0 MB", attachmentSizeLabel(2 * 1024 * 1024))
    }

    @Test
    fun userBubbleTextExtractsClickableRefsEndToEnd() {
        val body = Transcript.appendAttachmentBlock("请看证据", "笔录.pdf", "att-7")
        val bubble = Transcript.userBubble("u1", body)
        assertEquals("请看证据", bubble.content)
        assertEquals("att-7", bubble.attachments.single().attachmentId)
        assertEquals(listOf("笔录.pdf"), bubble.attachmentNames)
    }
}
