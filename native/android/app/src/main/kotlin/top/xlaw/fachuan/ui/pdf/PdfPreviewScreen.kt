package top.xlaw.fachuan.ui.pdf

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.State
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException

/** 无界宽度（如横向滚动容器）下的兜底目标宽度（px）；正常全屏预览始终取容器 `maxWidth`。 */
private const val DEFAULT_TARGET_WIDTH_PX = 1080

private const val PREVIEW_TEMP_PREFIX = "fachuan-pdf-preview-"
private const val PREVIEW_TEMP_SUFFIX = ".pdf"

/**
 * PDF 预览输入（对齐 lanes/backend-contract.md §11：预览直接下载原件本地渲染，不消费 mcp_server
 * 专用的 `/agent/attachments/{attachment_id}/pages` 页图接口）。
 */
sealed interface PdfDocumentHandle {
    /** 本地文件（如后端下载到 app 私有目录的原件）。 */
    data class LocalFile(val file: File) : PdfDocumentHandle

    /** 内存字节；[PdfPreviewScreen] 写入 `cacheDir` 临时文件并在释放时删除。 */
    data class Bytes(val bytes: ByteArray) : PdfDocumentHandle
}

/** 分页渲染 UI 状态（仅供 [PdfPreviewScreen] / [rememberPdfPages] 使用，不含业务语义）。 */
internal sealed interface PdfPagesState {
    data object Loading : PdfPagesState

    data object Failed : PdfPagesState

    data class Ready(val pages: List<ImageBitmap>) : PdfPagesState
}

/**
 * PDF 分页预览页（无业务 state；对齐 REVIEW §2.3「PDF：MVP 用框架 PdfRenderer + 自写 Compose 分页预览」、
 * §8 Phase 2「`PdfRenderer` 预览」与 lanes/backend-contract.md §11）。
 *
 * - 用 [BoxWithConstraints] 的 `constraints.maxWidth`（px）作为目标渲染宽度：超宽大页（>2000px 级别）
 *   按屏宽降采样，避免在手机/平板上按原始尺寸生成超大 Bitmap。
 * - [LazyColumn] 渲染各页 `Image`，顶部显示当前可见页「第 X / N 页」与关闭按钮（回调 [onClose]）；
 *   加载中显示 [CircularProgressIndicator]，失败显示「无法打开该 PDF」。
 * - [PdfDocumentHandle.Bytes] 由 [rememberPdfPages] 落到 `cacheDir` 临时文件，[DisposableEffect] 负责删除。
 */
@Composable
fun PdfPreviewScreen(report: PdfDocumentHandle, onClose: () -> Unit, modifier: Modifier = Modifier) {
    BoxWithConstraints(modifier = modifier.fillMaxSize()) {
        // constraints 是 @FrequentlyChangingValue：用 derivedStateOf 读，避免组合期直接读值触发 lint
        val targetWidthPx by remember {
            derivedStateOf {
                if (constraints.hasBoundedWidth) constraints.maxWidth.coerceAtLeast(1) else DEFAULT_TARGET_WIDTH_PX
            }
        }
        val state by rememberPdfPages(handle = report, targetWidthPx = targetWidthPx)
        val listState = rememberLazyListState()
        val pageCount = (state as? PdfPagesState.Ready)?.pages?.size ?: 0
        // firstVisibleItemIndex 标了 @FrequentlyChangingValue，用 derivedStateOf 读避免组合期直接读
        val currentPage by remember(pageCount) {
            derivedStateOf {
                if (pageCount > 0) (listState.firstVisibleItemIndex + 1).coerceAtMost(pageCount) else 1
            }
        }
        Surface(modifier = Modifier.fillMaxSize()) {
            Column(modifier = Modifier.fillMaxSize()) {
                Row(
                    modifier = Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = if (pageCount > 0) "第 $currentPage / $pageCount 页" else "PDF 预览",
                        style = MaterialTheme.typography.titleMedium,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = onClose) {
                        Text("关闭")
                    }
                }
                when (val currentState = state) {
                    PdfPagesState.Loading -> PdfLoading()
                    PdfPagesState.Failed -> PdfFailure()
                    is PdfPagesState.Ready -> PdfPagesList(pages = currentState.pages, listState = listState)
                }
            }
        }
    }
}

/**
 * 全屏 PDF 预览弹窗（对齐 REVIEW §2.3 与 §8 Phase 2「`PdfRenderer` 预览」）：[handle] 为 null 时不渲染；
 * `usePlatformDefaultWidth = false` 让内容铺满窗口，返回键/点击外部经 [onClose] 关闭。
 */
@Composable
fun PdfPreviewDialog(handle: PdfDocumentHandle?, onClose: () -> Unit) {
    if (handle == null) return
    Dialog(
        onDismissRequest = onClose,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        PdfPreviewScreen(
            report = handle,
            onClose = onClose,
            modifier = Modifier.fillMaxSize(),
        )
    }
}

/**
 * 异步打开并渲染整份 PDF 的页面列表（`produceState` + `Dispatchers.IO`）；[handle] 或
 * [targetWidthPx] 变化时自动重算，协程被取消时不吞 `CancellationException`。
 *
 * 返回 [State] 由调用方在自身组合作用域读取（保证渲染结果变化时调用方重组）。
 * [PdfDocumentHandle.Bytes] 的临时文件在 `remember(handle)` 中创建、在 [DisposableEffect] 中删除；
 * 实际写入字节与 `PdfPageRenderer.open` 都在 IO 线程执行（`PdfRenderer` 构造要求 WorkerThread）。
 */
@Composable
internal fun rememberPdfPages(handle: PdfDocumentHandle, targetWidthPx: Int): State<PdfPagesState> {
    val context = LocalContext.current
    val tempFile = remember(handle) {
        if (handle is PdfDocumentHandle.Bytes) {
            createPreviewTempFile(context.cacheDir)
        } else {
            null
        }
    }
    DisposableEffect(tempFile) {
        onDispose {
            tempFile?.delete()
        }
    }
    return produceState<PdfPagesState>(
        initialValue = PdfPagesState.Loading,
        key1 = handle,
        key2 = targetWidthPx,
    ) {
        value = withContext(Dispatchers.IO) {
            loadPdfPages(handle, tempFile, targetWidthPx)
        }
    }
}

private fun createPreviewTempFile(cacheDir: File): File? = try {
    File.createTempFile(PREVIEW_TEMP_PREFIX, PREVIEW_TEMP_SUFFIX, cacheDir)
} catch (_: IOException) {
    null
}

private suspend fun loadPdfPages(handle: PdfDocumentHandle, tempFile: File?, targetWidthPx: Int): PdfPagesState {
    val file = when (handle) {
        is PdfDocumentHandle.LocalFile -> handle.file
        is PdfDocumentHandle.Bytes -> tempFile ?: return PdfPagesState.Failed
    }
    return try {
        if (handle is PdfDocumentHandle.Bytes) {
            file.writeBytes(handle.bytes)
        }
        PdfPageRenderer.open(file).use { renderer ->
            renderPdfPages(renderer, targetWidthPx)
        }
    } catch (_: IOException) {
        PdfPagesState.Failed
    } catch (_: SecurityException) {
        PdfPagesState.Failed
    } catch (_: IllegalArgumentException) {
        PdfPagesState.Failed
    } catch (_: IllegalStateException) {
        PdfPagesState.Failed
    }
}

private suspend fun renderPdfPages(renderer: PdfPageRenderer, targetWidthPx: Int): PdfPagesState {
    val pageCount = renderer.pageCount
    if (pageCount <= 0) return PdfPagesState.Failed
    val pages = ArrayList<ImageBitmap>(pageCount)
    for (index in 0 until pageCount) {
        val page = renderer.renderPage(index, targetWidthPx) ?: return PdfPagesState.Failed
        pages += page
    }
    return PdfPagesState.Ready(pages)
}

@Composable
private fun PdfLoading() {
    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        CircularProgressIndicator()
    }
}

@Composable
private fun PdfFailure() {
    Box(modifier = Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        Text(
            text = "无法打开该 PDF",
            style = MaterialTheme.typography.bodyLarge,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}

@Composable
private fun PdfPagesList(pages: List<ImageBitmap>, listState: LazyListState) {
    LazyColumn(
        state = listState,
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        itemsIndexed(pages) { index, page ->
            Image(
                bitmap = page,
                contentDescription = "第 ${index + 1} 页",
                modifier = Modifier.fillMaxWidth(),
                contentScale = ContentScale.FillWidth,
            )
        }
    }
}
