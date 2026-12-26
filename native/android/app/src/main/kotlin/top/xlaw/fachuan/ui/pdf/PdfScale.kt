package top.xlaw.fachuan.ui.pdf

// PDF 分页预览的纯计算部分（无 Android / Compose import，可直接跑 JVM 单测；对齐 REVIEW §2.3
// 「PDF：MVP 用框架 PdfRenderer + 自写 Compose 分页预览」与 lanes/backend-contract.md §11）。

/**
 * 单页渲染位图的边长上限（宽度与高度共用）：既防大页/超长页把 Bitmap 撑到框架尺寸上限，
 * 也给 [scaleHeightPx] 提供确定的上限 8192。
 */
const val MAX_RENDER_DIMENSION_PX: Int = 8192

/** 预览目标渲染宽度的兜底值（容器宽度无界时的缺省页宽）。 */
const val DEFAULT_PDF_TARGET_WIDTH_PX: Int = 1080

/**
 * 预览目标渲染宽度上限：超过该宽度的容器（平板全屏/分屏）也按 1440px 渲染整页 Bitmap。
 * 20 页平板文档若按 2560px 全量预渲染约 700 MB，按可见页懒渲染 + 1440px 上限可把单页压到
 * ~12 MB 量级（A4 比例）并只持有 LRU 中的少数几页。
 */
const val MAX_PDF_TARGET_WIDTH_PX: Int = 1440

/** 目标宽度量化步长（px）：分屏拖动等约束连续变化时合并到同一档，避免每像素重渲可见页。 */
const val PDF_TARGET_WIDTH_STEP_PX: Int = 32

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

/**
 * 把容器 maxWidth（px）解析成实际渲染目标宽度：无界/非法宽度回退 [DEFAULT_PDF_TARGET_WIDTH_PX]，
 * 其余夹到 `[1, MAX_PDF_TARGET_WIDTH_PX]` 并按 [stepPx] 向上取整（同一档宽度复用已渲染页）。
 */
fun resolvePdfTargetWidthPx(maxWidthPx: Int?, stepPx: Int = PDF_TARGET_WIDTH_STEP_PX): Int {
    if (maxWidthPx == null || maxWidthPx <= 0) return DEFAULT_PDF_TARGET_WIDTH_PX
    val clamped = maxWidthPx.coerceAtMost(MAX_PDF_TARGET_WIDTH_PX)
    val step = stepPx.coerceAtLeast(1).toLong()
    val quantized = ((clamped.toLong() + step - 1) / step) * step
    return quantized
        .coerceAtMost(MAX_PDF_TARGET_WIDTH_PX.toLong())
        .coerceAtLeast(1L)
        .toInt()
}
