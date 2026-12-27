package top.xlaw.fachuan.ui.bot

import android.content.ClipboardManager
import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.core.content.FileProvider
import top.xlaw.fachuan.core.model.OutgoingAttachment
import top.xlaw.fachuan.core.state.AttachmentIntakePolicy
import top.xlaw.fachuan.share.ShareIntake
import top.xlaw.fachuan.share.ShareRules
import java.io.File
import java.util.UUID

/**
 * 附件全链路（X4）的 Android 侧纯逻辑辅助（Compose 无关，便于 JVM/Robolectric 单测）：
 * - [prepareBatch]：多选文件（`OpenMultipleDocuments`）逐个走 `ShareIntake.validateAttachment`
 *   并套用草稿总量 60MB 预算，返回可添加项与统一中文提示；
 * - [readImageAsAttachment]：相册 `PickVisualMedia` / 剪贴板图片 URI → [OutgoingAttachment]（按 MIME 定型扩展名）；
 * - [newCameraTarget]：`TakePicture` 的 FileProvider 输出 Uri（cacheDir/attachments，AndroidManifest
 *   里声明的 `${applicationId}.fileprovider` + `res/xml/file_paths.xml`）；
 * - [readCameraOutput]：拍照返回后读回字节并校验（空文件/超 20MB/扩展名白名单）。
 */
object AttachmentFlow {
    /** FileProvider authority（见 AndroidManifest `<provider>`，applicationId 后缀随 debug 变）。 */
    fun fileProviderAuthority(context: Context): String = "${context.packageName}.fileprovider"

    data class BatchOutcome(val attachments: List<OutgoingAttachment>, val notice: String?)

    /**
     * 把一次多选的 URI 列表转成草稿可添加的 [OutgoingAttachment] 列表。
     * [reselectTargetId] 非空时视作「重新选择失效附件」：只取第一个成功项替换（不再批量）。
     * 读字节是阻塞 I/O，调用方需在 IO 调度器执行。
     */
    fun prepareBatch(
        context: Context,
        uris: List<Uri>,
        currentTotalBytes: Int,
        reselectTargetId: String? = null,
    ): BatchOutcome {
        if (uris.isEmpty()) return BatchOutcome(emptyList(), null)
        if (reselectTargetId != null) {
            val only = uris.firstOrNull()?.let { ShareIntake.validateAttachment(context, it) }
                ?: return BatchOutcome(emptyList(), "文件格式不支持或超过 20MB 上限")
            if (currentTotalBytes + only.bytes.size > AttachmentIntakePolicy.DRAFT_TOTAL_MAX_BYTES) {
                return BatchOutcome(emptyList(), AttachmentIntakePolicy.limitMessage(0, 1))
            }
            return BatchOutcome(
                listOf(
                    OutgoingAttachment(
                        id = reselectTargetId,
                        filename = only.filename,
                        mime = only.mime,
                        data = only.bytes,
                    ),
                ),
                null,
            )
        }
        val validated = ArrayList<OutgoingAttachment>(uris.size)
        var invalid = 0
        for (uri in uris) {
            val item = ShareIntake.validateAttachment(context, uri)
            if (item == null) {
                invalid += 1
                continue
            }
            validated.add(
                OutgoingAttachment(
                    id = UUID.randomUUID().toString(),
                    filename = item.filename,
                    mime = item.mime,
                    data = item.bytes,
                ),
            )
        }
        val plan = AttachmentIntakePolicy.planBatch(currentTotalBytes, validated.map { it.data.size })
        val accepted = plan.accepted.map { validated[it] }
        val notices = buildList {
            if (accepted.isNotEmpty() && plan.rejectedForLimit > 0) {
                add(AttachmentIntakePolicy.limitMessage(accepted.size, plan.rejectedForLimit))
            } else if (plan.rejectedForLimit > 0) {
                add(AttachmentIntakePolicy.limitMessage(0, plan.rejectedForLimit))
            }
            val invalidCount = invalid + plan.rejectedForInvalid
            if (invalidCount > 0) add(AttachmentIntakePolicy.invalidMessage(invalidCount))
        }
        return BatchOutcome(accepted, notices.joinToString("；").ifEmpty { null })
    }

    /**
     * 相册（`PickVisualMedia` image）或剪贴板图片 URI → 草稿附件；不支持的类型/超限/读失败返回 null
     * 并给可读原因（[Result.message]）。
     */
    data class ImageResult(val attachment: OutgoingAttachment?, val message: String?)

    fun readImageAsAttachment(
        context: Context,
        uri: Uri,
        prefix: String,
        stamp: Long,
        currentTotalBytes: Int,
    ): ImageResult {
        val mime = runCatching { context.contentResolver.getType(uri) }.getOrNull()
            ?: guessMimeFromName(context, uri)
        if (!AttachmentIntakePolicy.isImageMime(mime)) {
            return ImageResult(null, "只能添加图片文件")
        }
        val bytes = runCatching {
            context.contentResolver.openInputStream(uri)?.use { input ->
                val limit = top.xlaw.fachuan.core.model.DraftAttachment.MAX_BYTES
                val out = java.io.ByteArrayOutputStream()
                val buffer = ByteArray(64 * 1024)
                var total = 0
                while (true) {
                    val read = input.read(buffer)
                    if (read < 0) break
                    if (read == 0) continue
                    total += read
                    if (total > limit) return@use null
                    out.write(buffer, 0, read)
                }
                out.toByteArray().takeIf { it.isNotEmpty() }
            }
        }.getOrNull()
        if (bytes == null) return ImageResult(null, "图片读取失败或超过 20MB 上限")
        val filename = AttachmentIntakePolicy.imageFilename(mime, prefix, stamp)
            ?: return ImageResult(null, "暂不支持 ${mime ?: "该"} 图片格式（支持 PNG/JPG/TIFF）")
        if (!ShareRules.isAllowedExtension(filename)) return ImageResult(null, "该图片格式不支持")
        if (currentTotalBytes + bytes.size > AttachmentIntakePolicy.DRAFT_TOTAL_MAX_BYTES) {
            return ImageResult(null, AttachmentIntakePolicy.limitMessage(0, 1))
        }
        return ImageResult(
            OutgoingAttachment(
                id = UUID.randomUUID().toString(),
                filename = filename,
                mime = ShareRules.mimeForFilename(filename),
                data = bytes,
            ),
            null,
        )
    }

    /** 拍照输出文件：cacheDir/attachments 子目录（对应 `res/xml/file_paths.xml` 的 `<cache-path>`）。 */
    fun newCameraFile(context: Context, stamp: Long): File {
        val dir = File(context.cacheDir, "attachments").apply { mkdirs() }
        return File(dir, "camera-$stamp.jpg")
    }

    /** 拍照输出 Uri（FileProvider 生成 content://，系统相机可直接写入；无需 CAMERA 权限）。 */
    fun newCameraTarget(context: Context, file: File): Uri = FileProvider.getUriForFile(
        context,
        fileProviderAuthority(context),
        file,
    )

    /** 拍照返回后读回附件：空文件 / 超 20MB / 非 JPEG 返回 null 并给原因。 */
    fun readCameraOutput(file: File, currentTotalBytes: Int): ImageResult {
        if (!file.exists() || file.length() <= 0L) return ImageResult(null, "未拍摄到照片")
        if (file.length() > top.xlaw.fachuan.core.model.DraftAttachment.MAX_BYTES) {
            return ImageResult(null, "照片超过 20MB 上限")
        }
        if (currentTotalBytes + file.length() > AttachmentIntakePolicy.DRAFT_TOTAL_MAX_BYTES) {
            return ImageResult(null, AttachmentIntakePolicy.limitMessage(0, 1))
        }
        val bytes = runCatching { file.readBytes() }.getOrNull()
        if (bytes == null || bytes.isEmpty()) return ImageResult(null, "照片读取失败")
        return ImageResult(
            OutgoingAttachment(
                id = UUID.randomUUID().toString(),
                filename = file.name,
                mime = "image/jpeg",
                data = bytes,
            ),
            null,
        )
    }

    /**
     * 剪贴板里的第一张图片 URI（Android 13+ `ClipboardManager` 的 `ClipData.Item.uri`；
     * 早期版本只能拿到文本，返回 null）。调用方：点「粘贴图片」按钮或在工具行探测可用性。
     */
    fun clipboardImageUri(context: Context): Uri? {
        val manager = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return null
        val clip = runCatching { manager.primaryClip }.getOrNull() ?: return null
        for (index in 0 until clip.itemCount) {
            val item = clip.getItemAt(index)
            val uri = item.uri ?: continue
            val mime = runCatching { context.contentResolver.getType(uri) }.getOrNull()
            if (AttachmentIntakePolicy.isImageMime(mime)) return uri
        }
        return null
    }

    private fun guessMimeFromName(context: Context, uri: Uri): String? {
        val name = runCatching {
            context.contentResolver
                .query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
                ?.use { cursor ->
                    if (!cursor.moveToFirst()) return@use null
                    val idx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0 && !cursor.isNull(idx)) cursor.getString(idx) else null
                }
        }.getOrNull() ?: uri.lastPathSegment.orEmpty()
        val dot = name.lastIndexOf('.')
        if (dot < 0) return null
        return when (name.substring(dot + 1).lowercase()) {
            "png" -> "image/png"
            "jpg", "jpeg" -> "image/jpeg"
            "tif", "tiff" -> "image/tiff"
            else -> null
        }
    }
}
