package top.xlaw.fachuan.core.state

import top.xlaw.fachuan.core.model.DraftAttachment

/**
 * 附件全链路（X4）的纯逻辑规则：草稿总量上限、多选批量预算、相册/拍照/剪贴板图片定型、
 * 下载后预览方式判定。无 Android import，JVM 单测直接覆盖。
 */
object AttachmentIntakePolicy {
    /** 单件上限沿用 core `DraftAttachment.MAX_BYTES`（20MB）；草稿内全部附件合计上限 60MB。 */
    const val DRAFT_TOTAL_MAX_BYTES: Int = 60 * 1024 * 1024

    enum class PreviewKind { Pdf, Image, Text, Unsupported }

    /**
     * 多选/批量追加的计划：按传入顺序尽量装进总预算，装不下的件数单独计数，
     * 让 UI 能给出「已添加 N 个，另有 M 个超过总量上限」的明确中文提示（不静默丢）。
     */
    data class BatchPlan(
        val accepted: List<Int>,
        val rejectedIndices: List<Int>,
        val rejectedForInvalid: Int,
        val rejectedForLimit: Int,
    ) {
        val acceptedCount: Int get() = accepted.size
        val hasLimitOverflow: Boolean get() = rejectedForLimit > 0
    }

    /**
     * 计算一批附件（每件字节数）在当前草稿已占 [currentTotalBytes] 的前提下能放入哪些。
     * 单件超过 [DraftAttachment.MAX_BYTES] 或非正数的计入 invalid；剩余预算不足的计入 limit。
     */
    fun planBatch(
        currentTotalBytes: Int,
        sizes: List<Int>,
        maxTotalBytes: Int = DRAFT_TOTAL_MAX_BYTES,
        maxPerFile: Int = DraftAttachment.MAX_BYTES,
    ): BatchPlan {
        val accepted = mutableListOf<Int>()
        val rejectedIndices = mutableListOf<Int>()
        var invalid = 0
        var limit = 0
        var used = currentTotalBytes.coerceAtLeast(0)
        for ((index, size) in sizes.withIndex()) {
            if (size <= 0 || size > maxPerFile) {
                invalid += 1
                rejectedIndices.add(index)
                continue
            }
            if (used + size > maxTotalBytes) {
                limit += 1
                rejectedIndices.add(index)
                continue
            }
            used += size
            accepted.add(index)
        }
        return BatchPlan(
            accepted = accepted,
            rejectedIndices = rejectedIndices,
            rejectedForInvalid = invalid,
            rejectedForLimit = limit,
        )
    }

    /** 已占总量文案（MB，一位小数）。 */
    fun totalBytes(attachments: List<DraftAttachment>): Int = attachments.sumOf { it.size }

    /** 剩余可追加字节数（不小于 0）。 */
    fun remainingBytes(currentTotalBytes: Int, maxTotalBytes: Int = DRAFT_TOTAL_MAX_BYTES): Int =
        (maxTotalBytes - currentTotalBytes).coerceAtLeast(0)

    /** 超限提示文案（纯函数，供 UI 与服务端错误同口径展示）。 */
    fun limitMessage(accepted: Int, rejectedForLimit: Int): String {
        val limitMb = DRAFT_TOTAL_MAX_BYTES / (1024 * 1024)
        return when {
            accepted > 0 && rejectedForLimit > 0 ->
                "已添加 $accepted 个附件；草稿附件总大小不能超过 ${limitMb}MB，另有 $rejectedForLimit 个未添加，请分批发送"

            rejectedForLimit > 0 ->
                "草稿附件总大小不能超过 ${limitMb}MB，请先移除部分附件或分批发送"

            else -> ""
        }
    }

    fun invalidMessage(rejectedForInvalid: Int): String =
        if (rejectedForInvalid > 0) "有 $rejectedForInvalid 个文件格式不支持或超过 20MB 上限，未添加" else ""

    /** 是否图片 MIME（相册/剪贴板判断用）。 */
    fun isImageMime(mime: String?): Boolean = mime?.trim()?.lowercase()?.startsWith("image/") == true

    /**
     * 由图片 MIME 反推扩展名（相册 `PickVisualMedia` / 剪贴板 URI 常无文件名扩展名，
     * 而 `DraftAttachment.allowedExtensions` 与后端白名单要求文件名带扩展名）。
     * 未知 MIME 返回 null，调用方给「不支持」提示。
     */
    fun extensionForImageMime(mime: String?): String? = when (mime?.trim()?.lowercase()) {
        "image/png" -> "png"
        "image/jpeg", "image/jpg" -> "jpg"
        "image/tiff", "image/tif", "image/x-tiff" -> "tiff"
        "image/webp" -> null
        "image/gif" -> null
        "image/heic", "image/heif" -> null
        else -> null
    }

    /** 由 MIME 生成带合法扩展名的附件文件名（相册/剪贴板导入）；不支持的类型返回 null。 */
    fun imageFilename(mime: String?, prefix: String, stamp: Long): String? {
        val ext = extensionForImageMime(mime) ?: return null
        return "$prefix-$stamp.$ext"
    }

    /**
     * 历史附件下载后的预览方式判定：优先按文件魔数（不信任服务端 `Content-Type` 可能是
     * `application/octet-stream`），其次扩展名/文本 mime。
     */
    fun previewKind(filename: String, bytes: ByteArray): PreviewKind {
        val lower = filename.lowercase()
        if (startsWithPdfMagic(bytes) || lower.endsWith(".pdf")) return PreviewKind.Pdf
        if (startsWithImageMagic(bytes) || lower.endsWith(".png") || lower.endsWith(".jpg") ||
            lower.endsWith(".jpeg") || lower.endsWith(".tif") || lower.endsWith(".tiff")
        ) {
            return PreviewKind.Image
        }
        if (lower.endsWith(".txt")) return PreviewKind.Text
        if (looksLikePlainText(bytes)) return PreviewKind.Text
        return PreviewKind.Unsupported
    }

    private fun startsWithPdfMagic(bytes: ByteArray): Boolean =
        bytes.size >= 4 && bytes[0] == '%'.code.toByte() && bytes[1] == 'P'.code.toByte() &&
            bytes[2] == 'D'.code.toByte() && bytes[3] == 'F'.code.toByte()

    private fun startsWithImageMagic(bytes: ByteArray): Boolean {
        if (bytes.size >= 8 && bytes[0] == 0x89.toByte() && bytes[1] == 'P'.code.toByte() &&
            bytes[2] == 'N'.code.toByte() && bytes[3] == 'G'.code.toByte()
        ) {
            return true
        }
        if (bytes.size >= 3 && bytes[0] == 0xFF.toByte() && bytes[1] == 0xD8.toByte() &&
            bytes[2] == 0xFF.toByte()
        ) {
            return true
        }
        if (bytes.size >= 4 && bytes[0] == 'I'.code.toByte() && bytes[1] == 'I'.code.toByte() &&
            bytes[2] == 0x2A.toByte() && bytes[3] == 0x00.toByte()
        ) {
            return true
        }
        if (bytes.size >= 4 && bytes[0] == 'M'.code.toByte() && bytes[1] == 'M'.code.toByte() &&
            bytes[2] == 0x00.toByte() && bytes[3] == 0x2A.toByte()
        ) {
            return true
        }
        return bytes.size >= 12 && bytes[0] == 'R'.code.toByte() && bytes[1] == 'I'.code.toByte() &&
            bytes[2] == 'F'.code.toByte() && bytes[3] == 'F'.code.toByte()
    }

    /** 粗略判断是否纯文本（不含 NUL 且前 512 字节多为可打印/UTF-8 常见字节）。 */
    private fun looksLikePlainText(bytes: ByteArray): Boolean {
        if (bytes.isEmpty()) return false
        val sample = bytes.take(minOf(bytes.size, 512))
        if (sample.any { it == 0.toByte() }) return false
        val control = sample.count { b ->
            val v = b.toInt() and 0xFF
            v < 0x09 || (v in 0x0E..0x1F)
        }
        return control * 10 < sample.size
    }
}
