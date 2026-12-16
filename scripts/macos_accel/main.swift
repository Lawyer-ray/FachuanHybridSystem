// fachuan-macos-accel —— macOS 原生加速 sidecar（Phase 3 切片 A）
//
// 单文件长驻守护进程，JSON over UDS（`/tmp/fachuan-accel-$(id -u).sock`，chmod 0600）。
// 每连接：读一行 JSON（`\n` 分隔）→ 处理 → 回写一行 JSON（`\n` 结尾）→ close。
//
// 协议（契约见 docs/analysis/macos-perf-2026-12-16/CONTRACT.md §4.2）：
//   请求: {"schema_version":1, "op":"healthz"|"layout_page"|"rasterize"|"preprocess", "timeout_ms":..., "payload":{...}}
//   响应: {"ok":true,  "schema_version":1, "result":{...}}
//         {"ok":false, "schema_version":1, "error":{"code":"...","message":"..."}}
//
// 隐私约束：任何日志都不输出 OCR 文本、图片路径与 pdf_path，只输出 op / 页号 / 块数 / 字数 / 耗时 / 数字统计。
// 构建：bash scripts/macos_accel/build.sh → scripts/macos_accel/bin/fachuan-macos-accel

import Accelerate
import CoreGraphics
import CoreImage
import Foundation
import ImageIO
import Vision

let SCHEMA_VERSION = 1
let DEFAULT_DPI = 200.0
let MIN_DPI = 36.0
let MAX_DPI = 600.0
// 单页位图上限（像素数）：防止异常 dpi / 巨幅页面一次性分配 GB 级内存。
let MAX_PIXELS = 80_000_000
// 单行请求上限：请求只有路径与几个整数，1MB 已极宽。
let MAX_REQUEST_BYTES = 1 << 20
// 已接受连接的读超时：客户端连上不发请求时不能永久卡住 accept 循环。
let CLIENT_RECV_TIMEOUT_SEC = 10

struct SidecarError: Error {
    let code: String
    let message: String
}

func logLine(_ msg: String) {
    // 只写 stderr，且调用方保证 msg 不含 OCR 文本 / 文件路径。
    FileHandle.standardError.write(Data("[fachuan-accel] \(msg)\n".utf8))
}

func makeError(_ code: String, _ message: String) -> [String: Any] {
    return [
        "ok": false,
        "schema_version": SCHEMA_VERSION,
        "error": ["code": code, "message": message],
    ]
}

// MARK: - 参数解析

struct RenderArgs {
    let path: String
    let pageNo: Int
    let dpi: Double
}

func parseRenderArgs(_ payload: [String: Any]) throws -> RenderArgs {
    if payload["clip_permille"] != nil {
        throw SidecarError(code: "unsupported_payload", message: "clip_permille 暂不支持")
    }
    guard let path = payload["pdf_path"] as? String, !path.isEmpty else {
        throw SidecarError(code: "invalid_payload", message: "缺少 pdf_path")
    }
    guard let pageNo = payload["page"] as? Int, pageNo >= 1 else {
        throw SidecarError(code: "invalid_payload", message: "page 必须是 >=1 的整数")
    }
    var dpi = DEFAULT_DPI
    if let raw = payload["dpi"] {
        guard let num = raw as? NSNumber else {
            throw SidecarError(code: "invalid_payload", message: "dpi 必须是数字")
        }
        dpi = num.doubleValue
    }
    guard dpi >= MIN_DPI, dpi <= MAX_DPI else {
        throw SidecarError(code: "invalid_payload", message: "dpi 必须在 \(Int(MIN_DPI))..\(Int(MAX_DPI))")
    }
    return RenderArgs(path: path, pageNo: pageNo, dpi: dpi)
}

// MARK: - PDF 光栅化（CGPDFDocument + CGContext，BGRA，纯内存无临时文件）

func renderPage(path: String, pageNo: Int, dpi: Double) throws -> CGImage {
    guard FileManager.default.fileExists(atPath: path) else {
        throw SidecarError(code: "pdf_open_failed", message: "PDF 文件不存在")
    }
    let url = URL(fileURLWithPath: path)
    guard let doc = CGPDFDocument(url as CFURL) else {
        throw SidecarError(code: "pdf_open_failed", message: "无法打开 PDF")
    }
    guard pageNo <= doc.numberOfPages else {
        throw SidecarError(code: "page_out_of_range", message: "page=\(pageNo) 超出页数 \(doc.numberOfPages)")
    }
    guard let page = doc.page(at: pageNo) else {
        throw SidecarError(code: "page_out_of_range", message: "取不到第 \(pageNo) 页")
    }
    return try renderCgPage(page, dpi: dpi)
}

func renderCgPage(_ page: CGPDFPage, dpi: Double) throws -> CGImage {
    let box = page.getBoxRect(.mediaBox)
    let rotated = (page.rotationAngle % 180) != 0
    let boxW = rotated ? box.height : box.width
    let boxH = rotated ? box.width : box.height
    guard boxW > 0, boxH > 0 else {
        throw SidecarError(code: "render_failed", message: "页面 mediaBox 为空")
    }
    let scale = dpi / 72.0
    let pixelW = Int((boxW * scale).rounded())
    let pixelH = Int((boxH * scale).rounded())
    guard pixelW > 0, pixelH > 0 else {
        throw SidecarError(code: "render_failed", message: "光栅化尺寸为 0")
    }
    guard pixelW * pixelH <= MAX_PIXELS else {
        throw SidecarError(code: "page_too_large", message: "\(pixelW)x\(pixelH) 超出像素上限 \(MAX_PIXELS)")
    }
    // BGRA：premultipliedFirst + byteOrder32Little（Vision / CGImage 的通用快速路径）。
    let colorSpace = CGColorSpaceCreateDeviceRGB()
    let bitmapInfo = CGBitmapInfo(
        rawValue: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)
    guard
        let ctx = CGContext(
            data: nil, width: pixelW, height: pixelH, bitsPerComponent: 8, bytesPerRow: 0,
            space: colorSpace, bitmapInfo: bitmapInfo.rawValue)
    else {
        throw SidecarError(code: "render_failed", message: "无法创建位图上下文")
    }
    // 白底：PDF 页面透明区域否则会是黑色，直接拖垮 OCR。
    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
    ctx.fill(CGRect(x: 0, y: 0, width: pixelW, height: pixelH))
    let dest = CGRect(x: 0, y: 0, width: pixelW, height: pixelH)
    let transform = page.getDrawingTransform(.mediaBox, rect: dest, rotate: 0, preserveAspectRatio: true)
    ctx.concatenate(transform)
    ctx.drawPDFPage(page)
    guard let image = ctx.makeImage() else {
        throw SidecarError(code: "render_failed", message: "无法生成 CGImage")
    }
    return image
}

// MARK: - Vision OCR

/// Vision boundingBox（归一化、左下原点）→ 千分比 0..1000、左上原点，clamp 到 0..1000。
func permilleBBox(_ rect: CGRect) -> [Int] {
    let x = Double(rect.origin.x)
    let y = Double(rect.origin.y)
    let w = Double(rect.size.width)
    let h = Double(rect.size.height)
    let x0 = (x * 1000).rounded()
    let y0 = ((1 - (y + h)) * 1000).rounded()
    let x1 = ((x + w) * 1000).rounded()
    let y1 = ((1 - y) * 1000).rounded()
    return [clampPermille(x0), clampPermille(y0), clampPermille(x1), clampPermille(y1)]
}

func clampPermille(_ v: Double) -> Int {
    return Int(min(max(v, 0), 1000))
}

struct OCRResult {
    let blocks: [[String: Any]]
    let text: String
}

func recognizeText(image: CGImage) throws -> OCRResult {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["zh-Hans", "en-US"]
    request.usesLanguageCorrection = true
    let handler = VNImageRequestHandler(cgImage: image, options: [:])
    do {
        try handler.perform([request])
    } catch {
        throw SidecarError(code: "ocr_failed", message: "Vision 识别失败: \(error.localizedDescription)")
    }
    var blocks: [[String: Any]] = []
    var lines: [String] = []
    for obs in request.results ?? [] {
        guard let cand = obs.topCandidates(1).first else { continue }
        let rawText = cand.string
        // 空文本块跳过（image 块才允许空 text；本条场景只有 text 块）。
        if rawText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { continue }
        blocks.append([
            "type": "text",
            "text": rawText,
            "text_level": NSNull(),
            "bbox": permilleBBox(obs.boundingBox),
        ])
        lines.append(rawText)
    }
    return OCRResult(blocks: blocks, text: lines.joined(separator: "\n"))
}

// MARK: - Vision 文档结构与表格网格（macOS 26+）

/// 把 async Vision 请求桥接成同步调用：sidecar 单连接串行处理，等结果不会阻塞其它请求。
func runVisionRequestSync<T>(_ operation: @escaping () async throws -> T) throws -> T {
    let semaphore = DispatchSemaphore(value: 0)
    var outcome: Result<T, Error>?
    Task.detached {
        do {
            outcome = .success(try await operation())
        } catch {
            outcome = .failure(error)
        }
        semaphore.signal()
    }
    semaphore.wait()
    guard let outcome else {
        throw SidecarError(code: "ocr_failed", message: "Vision 请求无结果")
    }
    return try outcome.get()
}

/// 千分比 bbox；矩形退化 / 非有限时返回 nil（调用方省略 bbox 键，不编坐标）。
func permilleBBoxOrNil(_ rect: CGRect) -> [Int]? {
    let values = [rect.origin.x, rect.origin.y, rect.size.width, rect.size.height]
    guard values.allSatisfy({ $0.isFinite }), rect.size.width > 0, rect.size.height > 0 else {
        return nil
    }
    return permilleBBox(rect)
}

/// 折叠连续空白（与 ``layout_backend.build_table_grids`` 的 ``" ".join(text.split())`` 同口径）。
func collapseWhitespace(_ raw: String) -> String {
    return raw.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
}

/// macOS 26+：`RecognizeDocumentsRequest` 一次拿到正文行 + 表格网格（低版本回落 VNRecognizeTextRequest）。
@available(macOS 26.0, *)
func recognizeDocument(image: CGImage) throws -> [DocumentObservation] {
    var request = RecognizeDocumentsRequest()
    request.textRecognitionOptions.recognitionLanguages = [
        Locale.Language(identifier: "zh-Hans"),
        Locale.Language(identifier: "en-US"),
    ]
    request.textRecognitionOptions.useLanguageCorrection = true
    // 默认 0.03125（1/32 页高）会滤掉正常字号正文（实测 37 页卷宗 page 2 从 12 行掉到 2 行）；
    // 显式归零与 VNRecognizeTextRequest 默认口径对齐。
    request.textRecognitionOptions.minimumTextHeightFraction = 0
    return try runVisionRequestSync {
        let handler = ImageRequestHandler(image)
        return try await handler.perform(request)
    }
}

/// `DocumentObservation` 的正文行 → 与 ``recognizeText`` 同形状的块（type 恒 text、text_level 恒 null）。
@available(macOS 26.0, *)
func documentTextResult(from observations: [DocumentObservation]) -> OCRResult {
    var blocks: [[String: Any]] = []
    var lines: [String] = []
    for observation in observations {
        for line in observation.document.text.lines {
            let rawText = line.topCandidates(1).first?.string ?? line.transcript
            // 空文本块跳过（与 VNRecognizeTextRequest 路径同口径）。
            if rawText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { continue }
            var block: [String: Any] = [
                "type": "text",
                "text": rawText,
                "text_level": NSNull(),
            ]
            if let bbox = permilleBBoxOrNil(line.boundingRegion.boundingBox.cgRect) {
                block["bbox"] = bbox
            }
            blocks.append(block)
            lines.append(rawText)
        }
    }
    return OCRResult(blocks: blocks, text: lines.joined(separator: "\n"))
}

/// `DocumentObservation` 的表格 → `layout_backend.build_table_grids` 同形（CONTRACT §4.3）：
/// `{"page_no", "bbox": [x0,y0,x1,y1]|null（键恒在）, "rows", "cols",
///   "cells": [{"row", "col", "text", "bbox"?}]}`，坐标千分比 0..1000 左上原点。
@available(macOS 26.0, *)
func documentTableGrids(from observations: [DocumentObservation], pageNo: Int) -> [[String: Any]] {
    var grids: [[String: Any]] = []
    for observation in observations {
        for table in observation.document.tables {
            let rows = table.rows
            let cols = max(table.columns.count, rows.map { $0.count }.max() ?? 0)
            guard !rows.isEmpty, cols > 0 else { continue }
            var cells: [[String: Any]] = []
            for (rowIndex, row) in rows.enumerated() {
                for (colIndex, cell) in row.enumerated() {
                    var item: [String: Any] = [
                        "row": rowIndex,
                        "col": colIndex,
                        "text": collapseWhitespace(cell.content.text.transcript),
                    ]
                    if let bbox = permilleBBoxOrNil(cell.content.boundingRegion.boundingBox.cgRect) {
                        item["bbox"] = bbox
                    }
                    cells.append(item)
                }
            }
            let tableBBox: Any = permilleBBoxOrNil(table.boundingRegion.boundingBox.cgRect) ?? NSNull()
            grids.append([
                "page_no": pageNo,
                "bbox": tableBBox,
                "rows": rows.count,
                "cols": cols,
                "cells": cells,
            ])
        }
    }
    return grids
}

// MARK: - 图像预处理算子（Accelerate vImage + CoreImage + Vision，Phase 3 切片 C）

// 方向分类器张量边长：只产出形状描述，不真的物化 float 数组。
let TENSOR_SIDE = 384

func rounded2(_ value: Double) -> Double {
    return (value * 100).rounded() / 100
}

func parsePreprocessArgs(_ payload: [String: Any]) throws -> String {
    guard let path = payload["image_path"] as? String, !path.isEmpty else {
        throw SidecarError(code: "invalid_payload", message: "缺少 image_path")
    }
    if let raw = payload["mode"] {
        guard let mode = raw as? String, mode == "auto" else {
            throw SidecarError(code: "invalid_payload", message: "mode 仅支持 auto")
        }
    }
    return path
}

struct PreprocessInput {
    let image: CGImage
    let orientationValue: Int
}

func loadImageForPreprocess(path: String) throws -> PreprocessInput {
    guard FileManager.default.fileExists(atPath: path) else {
        throw SidecarError(code: "image_open_failed", message: "图片文件不存在")
    }
    let url = URL(fileURLWithPath: path)
    guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
        CGImageSourceGetCount(source) > 0
    else {
        throw SidecarError(code: "image_open_failed", message: "无法打开图片")
    }
    guard let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
        throw SidecarError(code: "image_decode_failed", message: "无法解码图片")
    }
    guard image.width > 0, image.height > 0 else {
        throw SidecarError(code: "image_decode_failed", message: "图片尺寸为 0")
    }
    guard image.width * image.height <= MAX_PIXELS else {
        throw SidecarError(code: "image_too_large", message: "\(image.width)x\(image.height) 超出像素上限 \(MAX_PIXELS)")
    }
    let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [String: Any]
    let rawOrientation = (properties?[kCGImagePropertyOrientation as String] as? NSNumber)?.intValue ?? 1
    let orientationValue = (1...8).contains(rawOrientation) ? rawOrientation : 1
    return PreprocessInput(image: image, orientationValue: orientationValue)
}

/// EXIF 方向归一：orientation=1 直接返回原图；其余用 `CIImage.oriented(forExifOrientation:)` 转正（宽高随之交换）。
func normalizeExifOrientation(_ image: CGImage, orientationValue: Int) throws -> CGImage {
    guard orientationValue != 1 else { return image }
    let oriented = CIImage(cgImage: image).oriented(forExifOrientation: Int32(orientationValue))
    let context = CIContext(options: nil)
    guard let normalized = context.createCGImage(oriented, from: oriented.extent) else {
        throw SidecarError(code: "preprocess_failed", message: "EXIF 方向归一失败")
    }
    return normalized
}

/// 倾斜角检测：Vision `VNDetectHorizonRequest` 的 `angle`（弧度）→ 度；无结果/请求失败返回 nil（响应 skew_deg 为 null）。
func detectSkewDegrees(_ image: CGImage) -> Double? {
    let request = VNDetectHorizonRequest()
    let handler = VNImageRequestHandler(cgImage: image, options: [:])
    do {
        try handler.perform([request])
    } catch {
        return nil
    }
    guard let angle = request.results?.first?.angle else { return nil }
    return Double(angle) * 180.0 / .pi
}

/// 转 8 位灰度平面缓冲（白底，Alpha 透明区不拖垮直方图）。
func grayPixels(of image: CGImage) throws -> [UInt8] {
    let width = image.width
    let height = image.height
    var pixels = [UInt8](repeating: 0, count: width * height)
    let colorSpace = CGColorSpaceCreateDeviceGray()
    let drawn: Bool = pixels.withUnsafeMutableBytes { raw in
        guard
            let ctx = CGContext(
                data: raw.baseAddress, width: width, height: height, bitsPerComponent: 8,
                bytesPerRow: width, space: colorSpace, bitmapInfo: CGImageAlphaInfo.none.rawValue)
        else { return false }
        ctx.setFillColor(CGColor(gray: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return true
    }
    guard drawn else {
        throw SidecarError(code: "preprocess_failed", message: "无法创建灰度位图上下文")
    }
    return pixels
}

func meanLuma(_ histogram: [vImagePixelCount]) -> Double {
    var total = 0.0
    var weighted = 0.0
    for (value, count) in histogram.enumerated() {
        let n = Double(count)
        total += n
        weighted += n * Double(value)
    }
    return total > 0 ? weighted / total : 0
}

/// 自适应对比度增强（`vImageContrastStretch_Planar8` 直方图拉伸）前后平均亮度（0..255）。
func contrastStretchMetrics(pixels: inout [UInt8], width: Int, height: Int) throws -> (
    before: Double, after: Double
) {
    var stretched = [UInt8](repeating: 0, count: pixels.count)
    var meanBefore = 0.0
    var meanAfter = 0.0
    try pixels.withUnsafeMutableBytes { srcRaw in
        try stretched.withUnsafeMutableBytes { dstRaw in
            var src = vImage_Buffer(
                data: srcRaw.baseAddress, height: vImagePixelCount(height),
                width: vImagePixelCount(width), rowBytes: width)
            var dst = vImage_Buffer(
                data: dstRaw.baseAddress, height: vImagePixelCount(height),
                width: vImagePixelCount(width), rowBytes: width)
            var histogramBefore = [vImagePixelCount](repeating: 0, count: 256)
            var err = vImageHistogramCalculation_Planar8(&src, &histogramBefore, vImage_Flags(kvImageNoFlags))
            guard err == kvImageNoError else {
                throw SidecarError(code: "preprocess_failed", message: "直方图计算失败 err=\(err)")
            }
            meanBefore = meanLuma(histogramBefore)
            err = vImageContrastStretch_Planar8(&src, &dst, vImage_Flags(kvImageNoFlags))
            guard err == kvImageNoError else {
                throw SidecarError(code: "preprocess_failed", message: "对比度拉伸失败 err=\(err)")
            }
            var histogramAfter = [vImagePixelCount](repeating: 0, count: 256)
            err = vImageHistogramCalculation_Planar8(&dst, &histogramAfter, vImage_Flags(kvImageNoFlags))
            guard err == kvImageNoError else {
                throw SidecarError(code: "preprocess_failed", message: "直方图计算失败 err=\(err)")
            }
            meanAfter = meanLuma(histogramAfter)
        }
    }
    return (meanBefore, meanAfter)
}

/// 384×384 张量预处理：BGRA 位图 + `vImageScale_ARGB8888` 高质缩放，只返回形状描述。
func prepareTensor(_ image: CGImage, side: Int) throws -> [Int] {
    let width = image.width
    let height = image.height
    let rowBytes = width * 4
    var source = [UInt8](repeating: 0, count: rowBytes * height)
    let colorSpace = CGColorSpaceCreateDeviceRGB()
    let bitmapInfo = CGBitmapInfo(
        rawValue: CGImageAlphaInfo.premultipliedFirst.rawValue | CGBitmapInfo.byteOrder32Little.rawValue)
    let drawn: Bool = source.withUnsafeMutableBytes { raw in
        guard
            let ctx = CGContext(
                data: raw.baseAddress, width: width, height: height, bitsPerComponent: 8,
                bytesPerRow: rowBytes, space: colorSpace, bitmapInfo: bitmapInfo.rawValue)
        else { return false }
        ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: width, height: height))
        return true
    }
    guard drawn else {
        throw SidecarError(code: "preprocess_failed", message: "无法创建张量源位图上下文")
    }
    let dstRowBytes = side * 4
    var target = [UInt8](repeating: 0, count: dstRowBytes * side)
    try source.withUnsafeMutableBytes { srcRaw in
        try target.withUnsafeMutableBytes { dstRaw in
            var src = vImage_Buffer(
                data: srcRaw.baseAddress, height: vImagePixelCount(height),
                width: vImagePixelCount(width), rowBytes: rowBytes)
            var dst = vImage_Buffer(
                data: dstRaw.baseAddress, height: vImagePixelCount(side), width: vImagePixelCount(side),
                rowBytes: dstRowBytes)
            let err = vImageScale_ARGB8888(&src, &dst, nil, vImage_Flags(kvImageHighQualityResampling))
            guard err == kvImageNoError else {
                throw SidecarError(code: "preprocess_failed", message: "缩放 \(side)x\(side) 失败 err=\(err)")
            }
        }
    }
    return [1, 3, side, side]
}

// MARK: - op 处理

func handleHealthz() -> [String: Any] {
    return [
        "ok": true,
        "schema_version": SCHEMA_VERSION,
        "result": ["pid": Int(getpid())],
    ]
}

func handleLayoutPage(_ payload: [String: Any]) -> [String: Any] {
    do {
        let args = try parseRenderArgs(payload)
        let t0 = Date()
        var result: [String: Any] = [:]
        var tablesCount = 0
        var cellsCount = 0
        try autoreleasepool {
            let image = try renderPage(path: args.path, pageNo: args.pageNo, dpi: args.dpi)
            let ocr: OCRResult
            let tableGrids: [[String: Any]]
            if #available(macOS 26.0, *) {
                do {
                    let observations = try recognizeDocument(image: image)
                    ocr = documentTextResult(from: observations)
                    tableGrids = documentTableGrids(from: observations, pageNo: args.pageNo)
                } catch {
                    // 文档结构请求失败不能拖垮既有文字路径：退回 VNRecognizeTextRequest，表格网格留空。
                    logLine("op=layout_page doc_ocr_fallback reason=recognize_documents_failed")
                    ocr = try recognizeText(image: image)
                    tableGrids = []
                }
            } else {
                // macOS 26 以下没有 RecognizeDocumentsRequest：回落文字 OCR，table_grids 恒为空列表。
                ocr = try recognizeText(image: image)
                tableGrids = []
            }
            tablesCount = tableGrids.count
            cellsCount = tableGrids.reduce(0) { $0 + (($1["cells"] as? [[String: Any]])?.count ?? 0) }
            result = [
                "page_no": args.pageNo,
                "width": 1000.0,
                "height": 1000.0,
                "blocks": ocr.blocks,
                "text": ocr.text,
                "table_grids": tableGrids,
            ]
        }
        let ms = Int((Date().timeIntervalSince(t0) * 1000).rounded())
        let blocksCount = (result["blocks"] as? [[String: Any]])?.count ?? 0
        let textLen = (result["text"] as? String)?.count ?? 0
        logLine(
            "op=layout_page page=\(args.pageNo) blocks=\(blocksCount) text_len=\(textLen) tables=\(tablesCount) cells=\(cellsCount) ms=\(ms)"
        )
        return ["ok": true, "schema_version": SCHEMA_VERSION, "result": result]
    } catch let e as SidecarError {
        logLine("op=layout_page error code=\(e.code)")
        return makeError(e.code, e.message)
    } catch {
        logLine("op=layout_page internal_error")
        return makeError("internal_error", "\(error)")
    }
}

func handleRasterize(_ payload: [String: Any]) -> [String: Any] {
    do {
        let args = try parseRenderArgs(payload)
        let t0 = Date()
        var result: [String: Any] = [:]
        try autoreleasepool {
            let image = try renderPage(path: args.path, pageNo: args.pageNo, dpi: args.dpi)
            result = [
                "page_no": args.pageNo,
                "pixel_width": image.width,
                "pixel_height": image.height,
                "dpi": args.dpi,
            ]
        }
        let ms = Int((Date().timeIntervalSince(t0) * 1000).rounded())
        result["render_ms"] = ms
        logLine("op=rasterize page=\(args.pageNo) ms=\(ms)")
        return ["ok": true, "schema_version": SCHEMA_VERSION, "result": result]
    } catch let e as SidecarError {
        logLine("op=rasterize error code=\(e.code)")
        return makeError(e.code, e.message)
    } catch {
        logLine("op=rasterize internal_error")
        return makeError("internal_error", "\(error)")
    }
}

func handlePreprocess(_ payload: [String: Any]) -> [String: Any] {
    do {
        let path = try parsePreprocessArgs(payload)
        let t0 = Date()
        var result: [String: Any] = [:]
        var orientationValue = 1
        var skewDeg: Double?
        try autoreleasepool {
            let input = try loadImageForPreprocess(path: path)
            orientationValue = input.orientationValue
            let normalized = try normalizeExifOrientation(input.image, orientationValue: input.orientationValue)
            let width = normalized.width
            let height = normalized.height
            var gray = try grayPixels(of: normalized)
            let means = try contrastStretchMetrics(pixels: &gray, width: width, height: height)
            let tensorShape = try prepareTensor(normalized, side: TENSOR_SIDE)
            skewDeg = detectSkewDegrees(normalized)
            let skewValue: Any = skewDeg.map { rounded2($0) } ?? NSNull()
            result = [
                "width": width,
                "height": height,
                "orientation": orientationValue,
                "skew_deg": skewValue,
                "enhance": [
                    "mean_before": rounded2(means.before),
                    "mean_after": rounded2(means.after),
                ],
                "tensor_shape": tensorShape,
            ]
        }
        let ms = Int((Date().timeIntervalSince(t0) * 1000).rounded())
        result["ms"] = ms
        let width = result["width"] as? Int ?? 0
        let height = result["height"] as? Int ?? 0
        let skewLog = skewDeg.map { String(format: "%.2f", $0) } ?? "null"
        logLine(
            "op=preprocess orientation=\(orientationValue) width=\(width) height=\(height) skew_deg=\(skewLog) ms=\(ms)"
        )
        return ["ok": true, "schema_version": SCHEMA_VERSION, "result": result]
    } catch let e as SidecarError {
        logLine("op=preprocess error code=\(e.code)")
        return makeError(e.code, e.message)
    } catch {
        logLine("op=preprocess internal_error")
        return makeError("internal_error", "\(error)")
    }
}

func handleRequestLine(_ line: Data) -> [String: Any] {
    let parsed: Any
    do {
        parsed = try JSONSerialization.jsonObject(with: line, options: [])
    } catch {
        return makeError("bad_request", "请求行不是合法 JSON")
    }
    guard let req = parsed as? [String: Any] else {
        return makeError("bad_request", "请求顶层必须是 JSON 对象")
    }
    if let rawVersion = req["schema_version"] {
        guard let num = rawVersion as? NSNumber, num.intValue == SCHEMA_VERSION,
            num.doubleValue == Double(SCHEMA_VERSION)
        else {
            return makeError("unsupported_schema_version", "仅支持 schema_version=\(SCHEMA_VERSION)")
        }
    }
    guard let op = req["op"] as? String else {
        return makeError("bad_request", "缺少 op")
    }
    let payload = req["payload"] as? [String: Any] ?? [:]
    switch op {
    case "healthz":
        return handleHealthz()
    case "layout_page":
        return handleLayoutPage(payload)
    case "rasterize":
        return handleRasterize(payload)
    case "preprocess":
        return handlePreprocess(payload)
    default:
        return makeError("unknown_op", "未知 op: \(op)")
    }
}

// MARK: - UDS 服务（单实例、串行 Accept 循环）

func writeAll(_ fd: Int32, _ data: Data) {
    data.withUnsafeBytes { raw in
        guard let base = raw.baseAddress else { return }
        var sent = 0
        while sent < raw.count {
            let n = send(fd, base.advanced(by: sent), raw.count - sent, 0)
            if n <= 0 {
                if errno == EINTR { continue }
                break
            }
            sent += n
        }
    }
}

func writeJSONLine(_ fd: Int32, _ obj: [String: Any]) {
    let body: Data
    do {
        body = try JSONSerialization.data(
            withJSONObject: obj, options: [.sortedKeys, .withoutEscapingSlashes])
    } catch {
        let fallback =
            "{\"ok\":false,\"schema_version\":1,\"error\":{\"code\":\"internal_error\",\"message\":\"response serialization failed\"}}\n"
        writeAll(fd, Data(fallback.utf8))
        return
    }
    var line = body
    line.append(0x0A)
    writeAll(fd, line)
}

func readRequestLine(_ fd: Int32) -> Data {
    var data = Data()
    var buf = [UInt8](repeating: 0, count: 4096)
    while data.count < MAX_REQUEST_BYTES {
        let n = recv(fd, &buf, buf.count, 0)
        if n <= 0 { break }
        data.append(buf, count: n)
        if data.contains(0x0A) { break }
    }
    if let nl = data.firstIndex(of: 0x0A) {
        return data.subdata(in: data.startIndex..<nl)
    }
    return data
}

func handleConnection(_ fd: Int32) {
    let line = readRequestLine(fd)
    if line.isEmpty {
        writeJSONLine(fd, makeError("bad_request", "未收到请求行"))
        return
    }
    writeJSONLine(fd, handleRequestLine(line))
}

func runServer(sockPath: String) -> Never {
    // 客户端提前断开时 send 不能把守护进程带走。
    signal(SIGPIPE, SIG_IGN)

    // 清理上次遗留 socket（同路径只能有一个监听者）。
    unlink(sockPath)

    let listenFD = socket(AF_UNIX, SOCK_STREAM, 0)
    guard listenFD >= 0 else {
        logLine("socket() 失败 errno=\(errno)")
        exit(1)
    }
    var addr = sockaddr_un()
    addr.sun_family = sa_family_t(AF_UNIX)
    addr.sun_len = UInt8(MemoryLayout<sockaddr_un>.size)
    let pathBytes = Array(sockPath.utf8CString)
    withUnsafeMutableBytes(of: &addr.sun_path) { raw in
        let n = min(pathBytes.count, raw.count)
        pathBytes.withUnsafeBytes { src in
            raw.copyMemory(from: UnsafeRawBufferPointer(rebasing: src[0..<n]))
        }
    }
    let bindRC = withUnsafePointer(to: &addr) { ptr in
        ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
            bind(listenFD, sa, socklen_t(MemoryLayout<sockaddr_un>.size))
        }
    }
    guard bindRC == 0 else {
        logLine("bind() 失败 errno=\(errno) path=\(sockPath)")
        close(listenFD)
        exit(1)
    }
    guard chmod(sockPath, 0o600) == 0 else {
        logLine("chmod(0600) 失败 errno=\(errno)")
        close(listenFD)
        unlink(sockPath)
        exit(1)
    }
    guard listen(listenFD, 16) == 0 else {
        logLine("listen() 失败 errno=\(errno)")
        close(listenFD)
        unlink(sockPath)
        exit(1)
    }
    logLine("listening path=\(sockPath) pid=\(getpid())")

    while true {
        var clientAddr = sockaddr_un()
        var clientLen = socklen_t(MemoryLayout<sockaddr_un>.size)
        let clientFD = withUnsafeMutablePointer(to: &clientAddr) { ptr in
            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) { sa in
                accept(listenFD, sa, &clientLen)
            }
        }
        if clientFD < 0 {
            if errno == EINTR { continue }
            logLine("accept() 失败 errno=\(errno)")
            continue
        }
        var tv = timeval(tv_sec: CLIENT_RECV_TIMEOUT_SEC, tv_usec: 0)
        setsockopt(
            clientFD, SOL_SOCKET, SO_RCVTIMEO, &tv,
            socklen_t(MemoryLayout<timeval>.size))
        autoreleasepool {
            handleConnection(clientFD)
        }
        close(clientFD)
    }
}

// MARK: - 入口

let sockPath = "/tmp/fachuan-accel-\(getuid()).sock"
runServer(sockPath: sockPath)
