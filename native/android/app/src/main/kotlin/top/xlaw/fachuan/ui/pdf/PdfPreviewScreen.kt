package top.xlaw.fachuan.ui.pdf

import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import top.xlaw.fachuan.ui.UiTestTags
import java.io.File
import java.io.IOException

private const val PREVIEW_TEMP_PREFIX = "fachuan-pdf-preview-"
private const val PREVIEW_TEMP_SUFFIX = ".pdf"

/** 可见页位图 LRU 容量：只保最近渲染的 4 页，配合 1440px 宽度上限把峰值内存压到几十 MB 内。 */
internal const val PDF_PAGE_CACHE_CAPACITY: Int = 4

/** 未渲染完成占位块的高宽比（近 A4），避免可见页从加载态切到图片时列表跳动。 */
private const val PLACEHOLDER_ASPECT_RATIO: Float = 0.7071f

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

/** 文档打开状态（只持有渲染器与页数，不预渲染任何页）。 */
internal sealed interface PdfDocumentState {
    data object Loading : PdfDocumentState

    data object Failed : PdfDocumentState

    data class Ready(val renderer: PdfPageRenderer, val pageCount: Int) : PdfDocumentState
}

/** 单页按需渲染状态。 */
internal sealed interface PdfPageState {
    data object Loading : PdfPageState

    data object Failed : PdfPageState

    data class Ready(val bitmap: ImageBitmap) : PdfPageState
}

/** 页缓存 key：同一页在不同目标宽度视为不同条目（旋转/分屏后只重渲当前可见页）。 */
internal data class PdfPageKey(val index: Int, val targetWidthPx: Int)

/**
 * PDF 分页预览页（无业务 state；对齐 REVIEW §2.3「PDF：MVP 用框架 PdfRenderer + 自写 Compose 分页预览」、
 * §8 Phase 2「`PdfRenderer` 预览」与 lanes/backend-contract.md §11）。
 *
 * - 文档只在进入时打开一次（`produceState` + `Dispatchers.IO`），**不再**一次性把所有页渲染成
 *   `ImageBitmap` 列表（20 页平板文档按 2560px 全量预渲染约 700 MB，必 OOM）；
 * - [LazyColumn] 只为当前可见/预取页按需渲染（每页 `produceState` 调 [PdfPageRenderer.renderPage]），
 *   结果进容量 [PDF_PAGE_CACHE_CAPACITY] 的 LRU；
 * - 目标渲染宽度由 [resolvePdfTargetWidthPx] 夹到 ≤1440px 并按 32px 量化，旋转/分屏拖动只重渲
 *   可见页且同一档宽度复用缓存；
 * - [DisposableEffect] 在离开时非阻塞关闭 [PdfPageRenderer]（不再 `runBlocking`）并删除临时文件、
 *   清空位图缓存引用；
 * - [PdfDocumentHandle.Bytes] 由 [PdfPreviewDocumentHolder] 落到 `cacheDir` 临时文件，释放时删除。
 */
@Composable
fun PdfPreviewScreen(report: PdfDocumentHandle, onClose: () -> Unit, modifier: Modifier = Modifier) {
    val context = LocalContext.current
    val holder = remember(report) { PdfPreviewDocumentHolder(context.cacheDir, report) }
    DisposableEffect(holder) {
        onDispose { holder.close() }
    }
    val documentState by produceState<PdfDocumentState>(
        initialValue = PdfDocumentState.Loading,
        key1 = holder,
    ) {
        value = withContext(Dispatchers.IO) { holder.open() }
    }
    val pageCache = remember(holder) { PdfPageLru<PdfPageKey, ImageBitmap>(PDF_PAGE_CACHE_CAPACITY) }
    DisposableEffect(pageCache) {
        onDispose { pageCache.clear() }
    }

    BoxWithConstraints(modifier = modifier.fillMaxSize()) {
        // constraints 是 @FrequentlyChangingValue：用 derivedStateOf 读，避免组合期直接读值触发 lint
        val targetWidthPx by remember {
            derivedStateOf {
                resolvePdfTargetWidthPx(if (constraints.hasBoundedWidth) constraints.maxWidth else null)
            }
        }
        val listState = rememberLazyListState()
        val pageCount = (documentState as? PdfDocumentState.Ready)?.pageCount ?: 0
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
                        modifier = Modifier.weight(1f).testTag(UiTestTags.PDF_PAGE_INDICATOR),
                    )
                    TextButton(onClick = onClose) {
                        Text("关闭")
                    }
                }
                when (val currentDoc = documentState) {
                    PdfDocumentState.Loading -> PdfLoading()

                    PdfDocumentState.Failed -> PdfFailure()

                    is PdfDocumentState.Ready -> PdfPagesList(
                        renderer = currentDoc.renderer,
                        pageCount = currentDoc.pageCount,
                        targetWidthPx = targetWidthPx,
                        pageCache = pageCache,
                        listState = listState,
                    )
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
 * 持有一次预览会话的临时文件与已打开渲染器，并把关闭做成非阻塞：
 * - [open] 在 IO 线程把 [PdfDocumentHandle.Bytes] 写入临时文件并打开 [PdfPageRenderer]（只做一次）；
 * - [close] 只置关闭标记并关闭渲染器/删除临时文件；与在途 [open] 的竞态由关闭标记兜底
 *   （open 完成后发现已关闭会自行释放并返回 Failed）。
 */
internal class PdfPreviewDocumentHolder(private val cacheDir: File, private val handle: PdfDocumentHandle) {
    @Volatile
    private var closed = false

    @Volatile
    private var tempFile: File? = null

    @Volatile
    private var renderer: PdfPageRenderer? = null

    fun open(): PdfDocumentState {
        if (closed) return PdfDocumentState.Failed
        val file = when (handle) {
            is PdfDocumentHandle.LocalFile -> handle.file
            is PdfDocumentHandle.Bytes -> writeTempFile() ?: return PdfDocumentState.Failed
        }
        val opened = try {
            PdfPageRenderer.open(file)
        } catch (_: IOException) {
            return PdfDocumentState.Failed
        } catch (_: SecurityException) {
            return PdfDocumentState.Failed
        } catch (_: IllegalArgumentException) {
            return PdfDocumentState.Failed
        } catch (_: IllegalStateException) {
            return PdfDocumentState.Failed
        }
        if (closed) {
            opened.close()
            return PdfDocumentState.Failed
        }
        renderer = opened
        val pageCount = opened.pageCount
        return if (pageCount > 0) PdfDocumentState.Ready(opened, pageCount) else PdfDocumentState.Failed
    }

    private fun writeTempFile(): File? {
        val file = try {
            File.createTempFile(PREVIEW_TEMP_PREFIX, PREVIEW_TEMP_SUFFIX, cacheDir)
        } catch (_: IOException) {
            return null
        }
        tempFile = file
        if (closed) {
            file.delete()
            return null
        }
        return try {
            file.writeBytes((handle as PdfDocumentHandle.Bytes).bytes)
            file
        } catch (_: IOException) {
            file.delete()
            null
        }
    }

    fun close() {
        if (closed) return
        closed = true
        val currentRenderer = renderer
        renderer = null
        // 非阻塞：有在途渲染时由 renderPage 的 finally 完成 PFD/renderer 释放
        currentRenderer?.close()
        val currentFile = tempFile
        tempFile = null
        currentFile?.delete()
    }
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
private fun PdfPagesList(
    renderer: PdfPageRenderer,
    pageCount: Int,
    targetWidthPx: Int,
    pageCache: PdfPageLru<PdfPageKey, ImageBitmap>,
    listState: LazyListState,
) {
    LazyColumn(
        state = listState,
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        items(
            count = pageCount,
            key = { index -> index },
            contentType = { "pdf-page" },
        ) { index ->
            PdfPageItem(
                renderer = renderer,
                pageIndex = index,
                targetWidthPx = targetWidthPx,
                pageCache = pageCache,
            )
        }
    }
}

@Composable
private fun PdfPageItem(
    renderer: PdfPageRenderer,
    pageIndex: Int,
    targetWidthPx: Int,
    pageCache: PdfPageLru<PdfPageKey, ImageBitmap>,
) {
    val key = remember(pageIndex, targetWidthPx) { PdfPageKey(pageIndex, targetWidthPx) }
    val pageState by produceState<PdfPageState>(
        initialValue = pageCache.get(key)?.let { PdfPageState.Ready(it) } ?: PdfPageState.Loading,
        key1 = key,
        key2 = renderer,
    ) {
        val cached = pageCache.get(key)
        if (cached != null) {
            value = PdfPageState.Ready(cached)
            return@produceState
        }
        val bitmap = renderer.renderPage(pageIndex, targetWidthPx)
        if (bitmap == null) {
            value = PdfPageState.Failed
        } else {
            pageCache.put(key, bitmap)
            value = PdfPageState.Ready(bitmap)
        }
    }
    when (val current = pageState) {
        PdfPageState.Loading -> PdfPagePlaceholder(pageIndex, loading = true)

        PdfPageState.Failed -> PdfPagePlaceholder(pageIndex, loading = false)

        is PdfPageState.Ready -> Image(
            bitmap = current.bitmap,
            contentDescription = "第 ${pageIndex + 1} 页",
            modifier = Modifier.fillMaxWidth().testTag(UiTestTags.pdfPage(pageIndex)),
            contentScale = ContentScale.FillWidth,
        )
    }
}

@Composable
private fun PdfPagePlaceholder(pageIndex: Int, loading: Boolean) {
    Box(
        modifier = Modifier
            .fillMaxWidth()
            .aspectRatio(PLACEHOLDER_ASPECT_RATIO)
            .testTag(UiTestTags.pdfPage(pageIndex)),
        contentAlignment = Alignment.Center,
    ) {
        if (loading) {
            CircularProgressIndicator(modifier = Modifier.padding(8.dp), strokeWidth = 2.dp)
        } else {
            Text(
                text = "第 ${pageIndex + 1} 页渲染失败",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
    }
}
