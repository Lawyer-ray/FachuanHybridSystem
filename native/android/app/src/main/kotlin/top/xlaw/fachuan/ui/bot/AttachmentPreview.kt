package top.xlaw.fachuan.ui.bot

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import top.xlaw.fachuan.store.HistoryAttachmentPreview
import top.xlaw.fachuan.ui.UiTestTags

/** 图片解码上限（最长边，防大图 OOM；远超屏幕分辨率已无意义）。 */
internal const val PREVIEW_IMAGE_MAX_EDGE: Int = 2048

/** 文本预览最多展示字符数（截断提示，不一次性渲染巨型 txt）。 */
internal const val PREVIEW_TEXT_MAX_CHARS: Int = 40_000

/** 文件大小展示（B/KB/MB）。 */
internal fun attachmentSizeLabel(bytes: Int): String = when {
    bytes >= 1024 * 1024 -> String.format(java.util.Locale.US, "%.1f MB", bytes / (1024.0 * 1024.0))
    bytes >= 1024 -> String.format(java.util.Locale.US, "%.1f KB", bytes / 1024.0)
    else -> "$bytes B"
}

/**
 * 历史附件预览弹窗（X4）：PDF 走既有 `PdfPreviewDialog`（不在这里），图片/文本/不支持格式走本弹窗。
 * 下载后的字节都在内存（[HistoryAttachmentPreview.bytes]），不落盘、不外发。
 */
@Composable
internal fun HistoryAttachmentPreviewDialog(preview: HistoryAttachmentPreview, onClose: () -> Unit) {
    AlertDialog(
        onDismissRequest = onClose,
        modifier = Modifier.testTag(UiTestTags.BOT_ATTACHMENT_PREVIEW_DIALOG),
        title = {
            Text(
                text = preview.filename,
                style = MaterialTheme.typography.titleSmall,
                maxLines = 2,
                overflow = TextOverflow.Ellipsis,
            )
        },
        text = {
            when (preview.kind) {
                top.xlaw.fachuan.core.state.AttachmentIntakePolicy.PreviewKind.Image -> ImagePreviewBody(preview)

                top.xlaw.fachuan.core.state.AttachmentIntakePolicy.PreviewKind.Text -> TextPreviewBody(preview)

                else -> Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(
                        text = "已下载（${attachmentSizeLabel(preview.bytes.size)}），但该格式暂不支持在应用内预览。",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onClose) { Text("关闭") }
        },
    )
}

@Composable
private fun ImagePreviewBody(preview: HistoryAttachmentPreview) {
    val bitmap by produceState<ImageBitmap?>(initialValue = null, preview) {
        value = withContext(Dispatchers.IO) {
            runCatching {
                val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                BitmapFactory.decodeByteArray(preview.bytes, 0, preview.bytes.size, bounds)
                var sample = 1
                val maxEdge = maxOf(bounds.outWidth, bounds.outHeight)
                while (maxEdge / sample > PREVIEW_IMAGE_MAX_EDGE) sample *= 2
                val opts = BitmapFactory.Options().apply { inSampleSize = sample }
                BitmapFactory.decodeByteArray(preview.bytes, 0, preview.bytes.size, opts)?.asImageBitmap()
            }.getOrNull()
        }
    }
    val image = bitmap
    if (image != null) {
        Image(
            bitmap = image,
            contentDescription = "附件图片 ${preview.filename}",
            contentScale = ContentScale.Fit,
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(max = 420.dp)
                .testTag(UiTestTags.BOT_ATTACHMENT_PREVIEW_DIALOG + ".image"),
        )
    } else {
        Text(
            text = "图片解码失败或仍在加载（${attachmentSizeLabel(preview.bytes.size)}）",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun TextPreviewBody(preview: HistoryAttachmentPreview) {
    val decoded = produceState<String?>(initialValue = null, preview) {
        value = withContext(Dispatchers.IO) {
            val text = runCatching { preview.bytes.toString(Charsets.UTF_8) }.getOrNull() ?: ""
            if (text.length > PREVIEW_TEXT_MAX_CHARS) {
                text.take(PREVIEW_TEXT_MAX_CHARS) + "\n……（已截断，共 ${preview.bytes.size} 字节）"
            } else {
                text
            }
        }
    }
    val text = decoded.value
    if (text == null) {
        Text("正在读取文本…", style = MaterialTheme.typography.bodySmall)
        return
    }
    Text(
        text = text.ifBlank { "（空文件）" },
        style = MaterialTheme.typography.bodySmall.copy(fontWeight = FontWeight.Normal),
        modifier = Modifier
            .fillMaxWidth()
            .heightIn(max = 420.dp)
            .verticalScroll(rememberScrollState())
            .padding(end = 4.dp)
            .testTag(UiTestTags.BOT_ATTACHMENT_PREVIEW_DIALOG + ".text"),
    )
}
