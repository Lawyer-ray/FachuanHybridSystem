package top.xlaw.fachuan.ui.pdf

// PDF 分页预览的纯计算部分（无 Android / Compose import，可直接跑 JVM 单测；对齐 REVIEW §2.3
// 「PDF：MVP 用框架 PdfRenderer + 自写 Compose 分页预览」与 lanes/backend-contract.md §11）。

/**
 * 单页渲染位图的边长上限（宽度与高度共用）：既防大页/超长页把 Bitmap 撑到框架尺寸上限，
 * 也给 [scaleHeightPx] 提供确定的上限 8192。
 */
const val MAX_RENDER_DIMENSION_PX: Int = 8192

/**
 * 按目标宽度等比换算页面高度：`round(heightPx * targetWidthPx / widthPx)`（四舍五入，内部用
 * `Long` 防 `Int` 乘法溢出），结果恒定落在 `[1, MAX_RENDER_DIMENSION_PX]`。
 *
 * 宽、高或目标宽度非正时无法等比换算，直接返回下限 1，保证调用方不会用 0/负值创建 Bitmap。
 * 页宽换算见 [PdfPageRenderer.renderPage]：UI 以容器 `maxWidth` 作为目标宽度，超宽大页因此按屏宽降采样。
 */
fun scaleHeightPx(widthPx: Int, heightPx: Int, targetWidthPx: Int): Int {
    if (widthPx <= 0 || heightPx <= 0 || targetWidthPx <= 0) return 1
    val scaled = (heightPx.toLong() * targetWidthPx + widthPx / 2) / widthPx
    return scaled.coerceIn(1L, MAX_RENDER_DIMENSION_PX.toLong()).toInt()
}
