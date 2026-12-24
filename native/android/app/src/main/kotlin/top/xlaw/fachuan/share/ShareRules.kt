package top.xlaw.fachuan.share

import top.xlaw.fachuan.core.model.DraftAttachment

/**
 * 分享入站的纯逻辑规则（无 Android import，便于 JVM 单测；对齐 REVIEW §8 Phase 2「分享 PDF 进法穿」、
 * lanes/backend-contract.md §10 安全边界 / §16-14）。
 *
 * 唯一白名单与体量上限来自 core `DraftAttachment`，不在 app 层另立一份。
 */
object ShareRules {
    private const val OCTET_STREAM = "application/octet-stream"

    /** 取末段路径、去控制字符、去掉首尾空白，并拒绝 `.` / `..`；结果永远不含 `/` 或 `\`。 */
    fun sanitizeFilename(raw: String): String {
        val lastSegment = raw.substringAfterLast('/').substringAfterLast('\\')
        val cleaned =
            lastSegment
                .filterNot { it.code in 0x00..0x1f || it.code in 0x7f..0x9f }
                .trim()
        if (cleaned == "." || cleaned == "..") return ""
        return cleaned
    }

    /** 扩展名白名单校验（不区分大小写）；带路径分隔符或没有主文件名的名字一律拒绝。 */
    fun isAllowedExtension(name: String): Boolean {
        if (name.isEmpty() || name.contains('/') || name.contains('\\')) return false
        val dot = name.lastIndexOf('.')
        if (dot <= 0 || dot == name.length - 1) return false
        return name.substring(dot + 1).lowercase() in DraftAttachment.allowedExtensions
    }

    /** `0 <= bytes <= 20MB`；负数是未知大小/非法值，返回 false 交给调用方按无大小处理或拒绝。 */
    fun withinLimit(bytes: Int): Boolean = bytes in 0..DraftAttachment.MAX_BYTES

    /** 按扩展名给附件定型；与 Apple `AttachmentIntake.mime(forExtension:)` 同一张表。 */
    fun mimeForFilename(filename: String): String {
        val dot = filename.lastIndexOf('.')
        if (dot < 0 || dot == filename.length - 1) return OCTET_STREAM
        return when (filename.substring(dot + 1).lowercase()) {
            "pdf" -> "application/pdf"
            "docx" -> "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
            "doc" -> "application/msword"
            "png" -> "image/png"
            "jpg", "jpeg" -> "image/jpeg"
            "tif", "tiff" -> "image/tiff"
            "txt" -> "text/plain"
            else -> OCTET_STREAM
        }
    }
}
