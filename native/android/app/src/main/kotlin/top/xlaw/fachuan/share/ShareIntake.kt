package top.xlaw.fachuan.share

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import androidx.core.content.IntentCompat
import top.xlaw.fachuan.core.model.DraftAttachment
import java.io.ByteArrayOutputStream
import java.io.InputStream

/**
 * `ACTION_SEND` / `ACTION_SEND_MULTIPLE` 分享入站（对齐 REVIEW §8 Phase 2「分享 PDF 进法穿」、
 * lanes/backend-contract.md §10 / §16-14）。
 *
 * 分享只把文本/附件放进本地草稿，发送时才走既有上传链路（后端零改动）：
 * - 文本原样保留，不解析其中协议标记（发送时由 `OutgoingBuilder.validate` 整条拒绝）；
 * - 附件仅接受 `content://`，按 `DraftAttachment.allowedExtensions` 白名单与 20MB 上限校验，
 *   文件名取末段、去控制字符、不含 `/`，单次最多 [MAX_ATTACHMENTS] 件；
 * - 读取附件是阻塞 I/O，调用方应放在 IO 调度器，不要把 [validateAttachment] 放主线程。
 */
object ShareIntake {
    const val MAX_ATTACHMENTS = 10

    private const val BUFFER_SIZE = 64 * 1024

    data class SharePayload(val text: String?, val subject: String?, val uris: List<Uri>)

    data class ShareAttachment(val filename: String, val mime: String, val bytes: ByteArray)

    /**
     * 解析分享 Intent 的文本、主题与附件 URI 列表；不支持或为空的 Intent 返回空载荷。
     * 只保留 `content://` URI，去重后按顺序最多返回 [MAX_ATTACHMENTS] 件。
     * `EXTRA_TEXT` 原样返回，不做任何协议标记解析或转义。
     */
    fun parseIntent(intent: Intent?): SharePayload {
        if (intent == null) return SharePayload(null, null, emptyList())
        val action = intent.action
        if (action != Intent.ACTION_SEND && action != Intent.ACTION_SEND_MULTIPLE) {
            return SharePayload(null, null, emptyList())
        }
        val text = intent.getCharSequenceExtra(Intent.EXTRA_TEXT)?.toString()
        val subject = intent.getStringExtra(Intent.EXTRA_SUBJECT)
        val uris =
            (streamUris(intent) + clipUris(intent))
                .filter { it.scheme?.equals("content", ignoreCase = true) == true }
                .distinct()
                .take(MAX_ATTACHMENTS)
        return SharePayload(text = text, subject = subject, uris = uris)
    }

    /**
     * 读取单个分享附件；非 `content://`、超 20MB、扩展名不在白名单、读失败或空文件返回 null。
     * 先按 `OpenableColumns.SIZE` 预检，再流式读并在超过 [DraftAttachment.MAX_BYTES] 时中止，
     * 不信任 provider 声明的 size（可能缺失、为 -1 或撒谎）。
     */
    fun validateAttachment(context: Context, uri: Uri): ShareAttachment? {
        if (uri.scheme?.equals("content", ignoreCase = true) != true) return null
        val metadata = queryMetadata(context, uri)
        val rawName = metadata?.displayName ?: uri.lastPathSegment.orEmpty()
        val filename = ShareRules.sanitizeFilename(rawName)
        if (filename.isEmpty() || !ShareRules.isAllowedExtension(filename)) return null
        val declaredSize = metadata?.size
        if (declaredSize != null && declaredSize >= 0) {
            if (declaredSize > Int.MAX_VALUE || !ShareRules.withinLimit(declaredSize.toInt())) return null
        }
        val bytes = readBytes(context, uri) ?: return null
        return ShareAttachment(
            filename = filename,
            mime = ShareRules.mimeForFilename(filename),
            bytes = bytes,
        )
    }

    private data class ProviderMetadata(val displayName: String?, val size: Long?)

    private fun queryMetadata(context: Context, uri: Uri): ProviderMetadata? = try {
        context.contentResolver
            .query(
                uri,
                arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE),
                null,
                null,
                null,
            )?.use { cursor ->
                if (!cursor.moveToFirst()) return null
                val nameIndex = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                val displayName =
                    if (nameIndex >= 0 && !cursor.isNull(nameIndex)) cursor.getString(nameIndex) else null
                val sizeIndex = cursor.getColumnIndex(OpenableColumns.SIZE)
                val size =
                    if (sizeIndex >= 0 && !cursor.isNull(sizeIndex)) cursor.getLong(sizeIndex) else null
                ProviderMetadata(displayName = displayName, size = size)
            }
    } catch (_: Exception) {
        null
    }

    private fun readBytes(context: Context, uri: Uri): ByteArray? = try {
        context.contentResolver.openInputStream(uri)?.use { input -> readUpToLimit(input) }
    } catch (_: Exception) {
        null
    }

    private fun readUpToLimit(input: InputStream): ByteArray? {
        val limit = DraftAttachment.MAX_BYTES
        val buffer = ByteArray(BUFFER_SIZE)
        val output = ByteArrayOutputStream()
        var total = 0
        while (true) {
            val read = input.read(buffer)
            if (read < 0) break
            if (read == 0) continue
            total += read
            if (total > limit) return null
            output.write(buffer, 0, read)
        }
        val bytes = output.toByteArray()
        return if (bytes.isEmpty()) null else bytes
    }

    private fun streamUris(intent: Intent): List<Uri> = when (intent.action) {
        Intent.ACTION_SEND ->
            listOfNotNull(
                IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java),
            )

        Intent.ACTION_SEND_MULTIPLE -> {
            val multiple =
                IntentCompat.getParcelableArrayListExtra(intent, Intent.EXTRA_STREAM, Uri::class.java).orEmpty()
            if (multiple.isNotEmpty()) {
                multiple
            } else {
                listOfNotNull(IntentCompat.getParcelableExtra(intent, Intent.EXTRA_STREAM, Uri::class.java))
            }
        }

        else -> emptyList()
    }

    private fun clipUris(intent: Intent): List<Uri> {
        val clip = intent.clipData ?: return emptyList()
        return (0 until clip.itemCount).mapNotNull { index -> clip.getItemAt(index).uri }
    }
}
