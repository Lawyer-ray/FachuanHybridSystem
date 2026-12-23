import Foundation
import PDFKit
#if os(macOS)
import AppKit
#endif
#if canImport(Vision)
import Vision
#endif

/// 文档预览的纯文本抽取结果（只用于端内预览/检索高亮，不作为证据或引用依据）。
public enum DocumentTextResult: Equatable, Sendable {
    case text(String)
    case unsupported
    case encrypted
    case failed(String)
}

/// PDF 文本层探测结果（先判 `isLocked`，再抽查前若干页 `attributedString`）。
public enum PDFTextLayerStatus: Equatable, Sendable {
    case present
    case none
    case locked
    case unreadable
}

public enum DocumentTextExtractionError: LocalizedError, Equatable, Sendable {
    case pageUnavailable
    case renderFailed
    case ocrUnavailable

    public var errorDescription: String? {
        switch self {
        case .pageUnavailable: return "无法读取该 PDF 页面"
        case .renderFailed: return "页面渲染失败"
        case .ocrUnavailable: return "当前平台不支持本地文字识别"
        }
    }
}

/// macOS 文档预览文本抽取（docx/rtf/rtfd/odt/doc）+ PDF 文本层探测 + 本地 Vision OCR 回退。
/// 只接受白名单扩展名，显式传 `DocumentType`（绝不使用 `.html` importer）。
public enum DocumentTextExtractor {
    /// 与后端文本抽取同口径的输出上限。
    public static let maxCharacters = 200_000
    /// PDF 文本层抽查页数。
    public static let textLayerSamplePages = 3
    /// 允许进入 `NSAttributedString` 的扩展名白名单（html/svg/xml/js 等永不进入）。
    public static let extractableExtensions: Set<String> = ["docx", "rtf", "rtfd", "odt", "doc"]
    /// OCR 语言顺序：中文在前（Vision 语言顺序敏感）。
    public static let ocrLanguages = ["zh-Hans", "en-US"]

    public static func supports(filename: String) -> Bool {
        let ext = (filename as NSString).pathExtension.lowercased()
        return extractableExtensions.contains(ext)
    }

    // MARK: - docx / rtf 文本抽取

    /// 同步、CPU 密集：调用方必须放到后台任务（见 `extractInBackground`）。
    public static func extract(data: Data, filename: String) -> DocumentTextResult {
        let ext = (filename as NSString).pathExtension.lowercased()
        #if os(macOS)
        guard let documentType = documentType(forExtension: ext) else { return .unsupported }
        do {
            let attributed = try NSAttributedString(
                data: data,
                options: [.documentType: documentType],
                documentAttributes: nil
            )
            let trimmed = attributed.string.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return .failed("未能从该文档提取到文本") }
            let capped = trimmed.count > maxCharacters ? String(trimmed.prefix(maxCharacters)) : trimmed
            return .text(capped)
        } catch {
            let message = error.localizedDescription
            if isEncryptionError(message) { return .encrypted }
            return .failed(message)
        }
        #else
        _ = ext
        return .unsupported
        #endif
    }

    /// 后台抽取入口：不阻塞主线程。
    public static func extractInBackground(data: Data, filename: String) async -> DocumentTextResult {
        await Task.detached(priority: .userInitiated) {
            extract(data: data, filename: filename)
        }.value
    }

    #if os(macOS)
    private static func documentType(forExtension ext: String) -> NSAttributedString.DocumentType? {
        switch ext {
        case "docx": return .officeOpenXML
        case "rtf", "rtfd": return .rtf
        case "odt": return .openDocument
        case "doc": return .docFormat
        default: return nil
        }
    }
    #endif

    private static func isEncryptionError(_ message: String) -> Bool {
        let lowered = message.lowercased()
        return lowered.contains("password") || lowered.contains("encrypted") || message.contains("加密") || message.contains("密码")
    }

    // MARK: - PDF 文本层探测

    /// 同步探测：`isLocked` 优先，再抽查前 `samplePages` 页是否有非空白文本。
    public static func pdfTextLayerStatus(of document: PDFDocument, samplePages: Int = textLayerSamplePages) -> PDFTextLayerStatus {
        if document.isLocked { return .locked }
        guard document.pageCount > 0 else { return .none }
        let limit = min(max(1, samplePages), document.pageCount)
        for index in 0..<limit {
            guard let page = document.page(at: index) else { continue }
            let text = (page.attributedString?.string ?? page.string ?? "")
                .trimmingCharacters(in: .whitespacesAndNewlines)
            if !text.isEmpty { return .present }
        }
        return .none
    }

    /// 后台探测入口（在独立任务里重新建 `PDFDocument`，不跨 actor 传 PDFKit 对象）。
    public static func pdfTextLayerStatus(pdfData: Data, samplePages: Int = textLayerSamplePages) async -> PDFTextLayerStatus {
        await Task.detached(priority: .userInitiated) {
            guard let document = PDFDocument(data: pdfData) else { return PDFTextLayerStatus.unreadable }
            return pdfTextLayerStatus(of: document, samplePages: samplePages)
        }.value
    }

    // MARK: - 本地 Vision OCR 回退

    /// 对单张 CGImage 做本机文字识别；macOS 15 / iOS 18 起走 Swift 新 API，旧系统回落 `VNRecognizeTextRequest`。
    public static func recognizeText(in image: CGImage, languages: [String] = ocrLanguages) async throws -> String {
        #if canImport(Vision)
        if #available(macOS 15.0, iOS 18.0, *) {
            var request = RecognizeTextRequest()
            request.recognitionLevel = .accurate
            request.usesLanguageCorrection = true
            request.recognitionLanguages = languages.map { Locale.Language(identifier: $0) }
            request.automaticallyDetectsLanguage = false
            let handler = ImageRequestHandler(image)
            let observations = try await handler.perform(request)
            return observations
                .compactMap { $0.topCandidates(1).first?.string }
                .joined(separator: "\n")
        } else {
            let request = VNRecognizeTextRequest()
            request.recognitionLevel = .accurate
            request.usesLanguageCorrection = true
            request.recognitionLanguages = languages
            if #available(macOS 13.0, iOS 16.0, *) {
                request.automaticallyDetectsLanguage = false
            }
            let handler = VNImageRequestHandler(cgImage: image, options: [:])
            try handler.perform([request])
            let observations = request.results ?? []
            return observations
                .compactMap { $0.topCandidates(1).first?.string }
                .joined(separator: "\n")
        }
        #else
        _ = image
        _ = languages
        throw DocumentTextExtractionError.ocrUnavailable
        #endif
    }

    /// 识别 PDF 指定页（首版只识别单页，结果只在内存，不写回 PDF、不落盘）。
    public static func recognizePage(pdfData: Data, pageIndex: Int) async throws -> String {
        try Task.checkCancellation()
        let rendered = await Task.detached(priority: .userInitiated) { () -> CGImage? in
            guard let document = PDFDocument(data: pdfData),
                  let page = document.page(at: pageIndex) else { return nil }
            return renderPageImage(page)
        }.value
        guard let image = rendered else { throw DocumentTextExtractionError.pageUnavailable }
        try Task.checkCancellation()
        let text = try await recognizeText(in: image)
        try Task.checkCancellation()
        return text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// 以约 2x 渲染单页（上限 2400 像素边、200MP 像素），避免大页拖垮内存。
    static func renderPageImage(_ page: PDFPage, maxDimension: CGFloat = 2400, maxPixels: Int = 200_000_000) -> CGImage? {
        let bounds = page.bounds(for: .mediaBox)
        guard bounds.width > 0, bounds.height > 0 else { return nil }
        let scale = min(2.0, maxDimension / max(bounds.width, bounds.height))
        let width = Int((bounds.width * scale).rounded())
        let height = Int((bounds.height * scale).rounded())
        guard width > 0, height > 0, width <= maxPixels / height else { return nil }
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        guard let context = CGContext(
            data: nil,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: 0,
            space: colorSpace,
            bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ) else { return nil }
        context.setFillColor(CGColor(gray: 1, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: width, height: height))
        context.scaleBy(x: scale, y: scale)
        page.draw(with: .mediaBox, to: context)
        return context.makeImage()
    }

    // MARK: - 文本命中（供预览高亮复用）

    /// 大小写不敏感地找出查询串在文本中的所有命中区间（最多 500 处）。
    public static func matchRanges(of query: String, in text: String) -> [Range<String.Index>] {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !needle.isEmpty else { return [] }
        var ranges: [Range<String.Index>] = []
        var cursor = text.startIndex
        while cursor < text.endIndex,
              let range = text.range(of: needle, options: [.caseInsensitive], range: cursor..<text.endIndex) {
            ranges.append(range)
            cursor = range.upperBound
            if ranges.count >= 500 { break }
        }
        return ranges
    }
}
