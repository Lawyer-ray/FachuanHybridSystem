package top.xlaw.fachuan.ui.pdf

import android.graphics.Bitmap
import android.graphics.pdf.PdfRenderer
import android.os.ParcelFileDescriptor
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.core.graphics.createBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.Closeable
import java.io.File
import java.io.IOException

/**
 * 单文档 PDF 分页渲染适配（对齐 REVIEW §2.3「PDF：MVP 用框架 PdfRenderer + 自写 Compose 分页预览」、
 * lanes/backend-contract.md §11：框架自带 `android.graphics.pdf.PdfRenderer`，API 21+，PDFium 渲染到
 * Bitmap，无内置文本搜索/选择）。
 *
 * 线程与生命周期约束：
 * - [PdfRenderer] 同一时刻只允许打开一个页面，且原生 PDFium 不支持并行调用，因此所有页面访问都经
 *   [mutex] 串行；[renderPage] 用 `openPage(...).use` 成对释放页面，不把页面句柄暴露给调用方。
 * - [open] 打开只读 [ParcelFileDescriptor] 并把生命周期挂在本实例上：[close] 时页面已由
 *   [renderPage] 关闭，先关 PFD，再关 renderer；`PdfRenderer` 自身也会在关闭时兜底关闭传入的 PFD，
 *   重复关闭是幂等的。
 * - [renderPage] 在 [Dispatchers.IO] 上执行阻塞渲染，捕获 `SecurityException` 与
 *   `IllegalStateException` 返回 null，不让坏页/已关闭状态崩溃调用方。
 */
class PdfPageRenderer(private val pdf: PdfRenderer, private val source: ParcelFileDescriptor? = null) : Closeable {
    private val mutex = Mutex()

    @Volatile
    private var closed = false

    /** 文档页数（`PdfRenderer.pageCount` 在构造后不变）；0 表示空文档。 */
    val pageCount: Int = pdf.pageCount

    /**
     * 把第 [index] 页（0 起）渲染为宽度 [targetWidthPx] 像素的 [ImageBitmap]。
     *
     * 目标宽度夹到 `[1, MAX_RENDER_DIMENSION_PX]`，高度由 [scaleHeightPx] 按页宽高（point，1/72 英寸）
     * 等比换算并同样受 8192 上限约束；`render` 不传 Matrix 时会把整页铺满目标 Bitmap。
     * 越界索引、已关闭实例、`SecurityException` / `IllegalStateException` 与异常页尺寸一律返回 null。
     */
    suspend fun renderPage(index: Int, targetWidthPx: Int): ImageBitmap? = withContext(Dispatchers.IO) {
        mutex.withLock {
            if (closed) {
                null
            } else {
                renderLocked(index, targetWidthPx)
            }
        }
    }

    private fun renderLocked(index: Int, targetWidthPx: Int): ImageBitmap? {
        if (index !in 0 until pageCount) return null
        return try {
            pdf.openPage(index).use { page ->
                val pageWidth = page.width
                val pageHeight = page.height
                if (pageWidth <= 0 || pageHeight <= 0) return@use null
                val widthPx = targetWidthPx.coerceIn(1, MAX_RENDER_DIMENSION_PX)
                val heightPx = scaleHeightPx(pageWidth, pageHeight, widthPx)
                val bitmap = createBitmap(widthPx, heightPx)
                page.render(bitmap, null, null, PdfRenderer.Page.RENDER_MODE_FOR_DISPLAY)
                bitmap.asImageBitmap()
            }
        } catch (_: SecurityException) {
            null
        } catch (_: IllegalStateException) {
            null
        }
    }

    /** 幂等关闭：等待在途渲染结束 → 关 PFD → 关 [PdfRenderer]（页面已在 [renderPage] 内关闭）。 */
    override fun close() {
        runBlocking {
            mutex.withLock {
                if (closed) return@withLock
                closed = true
                closeQuietly(source)
                try {
                    pdf.close()
                } catch (_: IllegalStateException) {
                }
            }
        }
    }

    companion object {
        /**
         * 以只读方式打开 [file] 并构造渲染器，PFD 生命周期绑定到返回的 [PdfPageRenderer]。
         *
         * `PdfRenderer` 构造会加载整个文档，官方要求在工作线程调用；本方法同步阻塞，调用方应自行切到
         * IO/Worker 线程（[rememberPdfPages] 内已在 `Dispatchers.IO` 执行）。打开/解析失败（含加密 PDF
         * 的 [SecurityException]、空文件/不可 seek 的 [IllegalArgumentException]、[IOException]）原样
         * 抛给调用方，由 UI 显示失败态。
         */
        fun open(file: File): PdfPageRenderer {
            val descriptor = ParcelFileDescriptor.open(file, ParcelFileDescriptor.MODE_READ_ONLY)
            val renderer = try {
                PdfRenderer(descriptor)
            } catch (t: Throwable) {
                closeQuietly(descriptor)
                throw t
            }
            return try {
                PdfPageRenderer(renderer, descriptor)
            } catch (t: Throwable) {
                try {
                    renderer.close()
                } catch (_: IllegalStateException) {
                } finally {
                    closeQuietly(descriptor)
                }
                throw t
            }
        }

        private fun closeQuietly(descriptor: ParcelFileDescriptor?) {
            try {
                descriptor?.close()
            } catch (_: IOException) {
            }
        }
    }
}
