package top.xlaw.fachuan.ui.web

import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.InputStream

/** 下载/数据 URI 的限额与快速判定纯逻辑（JVM 单测见 `WebDownloadPolicyTest`）。 */
internal object WebDownloadPolicy {
    /**
     * Base64 解码后长度的快速估算（不实际解码）：每 4 个字符 3 字节，扣掉尾部 `=` 填充。
     * 用于 `data:` URI 在 `Uri.decode/Base64.decode` **之前**就拒绝超限 payload（QUALITY §4 下载 OOM）。
     */
    fun estimateBase64DecodedBytes(payloadLength: Long): Long {
        if (payloadLength <= 0L) return 0L
        return (payloadLength / 4L) * 3L
    }

    /**
     * `data:` URI 在解码前是否已确定超过 [maxBytes]（保守：非 base64 按 URL 解码后不长于原文估算，
     * base64 用 [estimateBase64DecodedBytes] 上界；两者相等或超限即拒绝）。
     */
    fun dataUriExceedsLimit(payload: String, isBase64: Boolean, maxBytes: Long = MAX_DOWNLOAD_BYTES): Boolean {
        if (isBase64) {
            // base64 原文可比解码后大约 4/3：按 3/4 上界估算是否超限
            return estimateBase64DecodedBytes(payload.length.toLong()) > maxBytes
        }
        return payload.length.toLong() > maxBytes
    }

    /**
     * 读取流并限制最大 [maxBytes]：超过返回 null 放弃（不抛）。
     * - `expectedBytes` 已知且合法时一次性分配精确 ByteArray，避免 `ByteArrayOutputStream` 扩容与
     *   `toByteArray()` 的二次拷贝（旧实现 50MB 上限峰值 >= 150MB）；
     * - 未知长度或读取不足时回落到 [ByteArrayOutputStream]。
     */
    fun readStreamCapped(input: InputStream, expectedBytes: Int?, maxBytes: Long = MAX_DOWNLOAD_BYTES): ByteArray? {
        if (expectedBytes != null && expectedBytes in 1..maxBytes.toInt()) {
            val buffer = ByteArray(expectedBytes)
            var offset = 0
            try {
                while (offset < expectedBytes) {
                    val read = input.read(buffer, offset, expectedBytes - offset)
                    if (read < 0) break
                    offset += read
                }
                // 内容比声明短：已真 EOF，按实读长度截断
                if (offset < expectedBytes) {
                    return buffer.copyOf(offset)
                }
                // 声明可能偏小：继续流式读剩余部分（若已 EOF 则 rest 为空，直接返回 buffer）
                val rest = readStreamCappedFrom(input, offset.toLong(), maxBytes) ?: return null
                return if (rest.isEmpty()) buffer else buffer + rest
            } catch (e: IOException) {
                return null
            }
        }
        return readStreamCappedFrom(input, 0L, maxBytes)
    }

    private fun readStreamCappedFrom(input: InputStream, alreadyRead: Long, maxBytes: Long): ByteArray? {
        val output = ByteArrayOutputStream()
        val buffer = ByteArray(16 * 1024)
        var total = alreadyRead
        while (true) {
            val read = try {
                input.read(buffer)
            } catch (e: IOException) {
                return null
            }
            if (read < 0) break
            total += read.toLong()
            if (total > maxBytes) return null
            output.write(buffer, 0, read)
        }
        return output.toByteArray()
    }
}
