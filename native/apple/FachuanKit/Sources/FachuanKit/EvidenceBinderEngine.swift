import CoreGraphics
import CoreImage
import CoreText
import Foundation
import ImageIO
import Vision

// MARK: - 模型

/// 证据册中的一页：图片、已有 PDF 的某一页（0 基），或用户主动插入的空白页。
public struct BinderPage: Equatable, Sendable {
    public enum Content: Equatable, Sendable { case imageData(Data), pdfPage(pdfData: Data, pageIndex: Int), blank }
    public var content: Content
    public init(content: Content) { self.content = content }
    public static func image(_ data: Data) -> BinderPage { BinderPage(content: .imageData(data)) }
    public static func pdf(_ data: Data, pageIndex: Int = 0) -> BinderPage { BinderPage(content: .pdfPage(pdfData: data, pageIndex: pageIndex)) }
    public static let blank = BinderPage(content: .blank)
}

/// 一份证据材料（法院《证据目录》的一行）。
public struct BinderEvidenceItem: Identifiable, Equatable, Sendable {
    public var id: UUID; public var title: String; public var purpose: String; public var source: String; public var isOriginal: Bool; public var pages: [BinderPage]
    public init(id: UUID = UUID(), title: String, purpose: String = "", source: String = "", isOriginal: Bool = false, pages: [BinderPage]) {
        self.id = id; self.title = title; self.purpose = purpose; self.source = source; self.isOriginal = isOriginal; self.pages = pages }
}

/// 证据册合成配置（默认 48 MB 单卷上限，为法院 50 MB 硬门禁留 2 MB 余量）。
public struct BinderConfig: Equatable, Sendable {
    public var enforceOddPageStartForDuplex: Bool; public var stampPageNumbers: Bool; public var targetMaxBytes: Int; public var insertBlankBackLabel: Bool
    public init(enforceOddPageStartForDuplex: Bool = true, stampPageNumbers: Bool = true, targetMaxBytes: Int = 48 * 1024 * 1024, insertBlankBackLabel: Bool = true) {
        self.enforceOddPageStartForDuplex = enforceOddPageStartForDuplex; self.stampPageNumbers = stampPageNumbers
        self.targetMaxBytes = targetMaxBytes; self.insertBlankBackLabel = insertBlankBackLabel }
}

public enum BinderComposeError: Error, Equatable, LocalizedError {
    case noEvidence, emptyBinder, pdfContextFailed, invalidPDFData, unreadableImage, unreadablePDFPage(pageIndex: Int)
    public var errorDescription: String? {
        switch self {
        case .noEvidence: return "请先添加至少一份证据材料"
        case .emptyBinder: return "证据册没有可排版的页面"
        case .pdfContextFailed: return "无法创建 PDF 输出上下文"
        case .invalidPDFData: return "证据页 PDF 数据无效"
        case .unreadableImage: return "无法读取证据图片"
        case .unreadablePDFPage(let pageIndex): return "无法读取证据 PDF 第 \(pageIndex + 1) 页"
        }
    }
}

// MARK: - 纯值排版计划（100% 可单测）

public struct BinderLayoutPlan: Equatable, Sendable {
    public enum PageKind: Equatable, Sendable {
        case cover, tableOfContents(pageIndex: Int, pageCount: Int), evidence(documentIndex: Int, pageIndex: Int), blankBack(nextEvidenceNumber: Int?)
    }
    public struct Page: Equatable, Sendable {
        public let physicalPage: Int; public let kind: PageKind; public let blankBackLabel: String?; public let stampText: String?
    }
    public struct EvidenceSpan: Equatable, Sendable {
        public let documentIndex: Int; public let evidenceNumber: Int; public let pageCount: Int
        public let logicalPages: ClosedRange<Int>?; public let physicalPages: ClosedRange<Int>?; public let startPhysicalPage: Int?
        public var insertedBlankBack: Bool; public var blankPhysicalPage: Int?
    }
    public let config: BinderConfig; public let pages: [Page]; public let evidenceSpans: [EvidenceSpan]; public let coverPhysicalPage: Int?
    public let tocPageCount: Int; public let tocPhysicalPages: ClosedRange<Int>?; public let blankAfterTOCPhysicalPage: Int?; public let frontMatterRange: ClosedRange<Int>?

    public var totalPhysicalPages: Int { pages.count }
    public var insertedBlankBackCount: Int {
        pages.filter { if case .blankBack = $0.kind { return true }; return false }.count
    }

    /// 双面强制奇数起印：在目录或非末份证据后、下一份有页证据前，若下一页为偶数物理面则插一页空白背面。
    /// 0 页证据保留目录行但不占页、不插入空白；空证据列表返回空计划。
    public static func make(evidencePageCounts: [Int], tocPageCount: Int = 1, config: BinderConfig = BinderConfig()) -> BinderLayoutPlan {
        let counts = evidencePageCounts.map { max(0, $0) }
        guard !counts.isEmpty else {
            return BinderLayoutPlan(config: config, pages: [], evidenceSpans: [], coverPhysicalPage: nil, tocPageCount: 0, tocPhysicalPages: nil, blankAfterTOCPhysicalPage: nil, frontMatterRange: nil)
        }
        let tocPages = max(1, tocPageCount)
        var raw: [(kind: PageKind, blankLabel: String?)] = [(.cover, nil)]
        for pageIndex in 0..<tocPages { raw.append((.tableOfContents(pageIndex: pageIndex, pageCount: tocPages), nil)) }
        var spans: [EvidenceSpan] = []
        var previousNonEmptySpan: Int?
        var blankAfterTOC: Int?
        for (documentIndex, count) in counts.enumerated() {
            guard count > 0 else {
                spans.append(EvidenceSpan(documentIndex: documentIndex, evidenceNumber: documentIndex + 1, pageCount: 0, logicalPages: nil, physicalPages: nil, startPhysicalPage: nil, insertedBlankBack: false, blankPhysicalPage: nil))
                continue
            }
            if config.enforceOddPageStartForDuplex, raw.count % 2 == 1 {
                let blankPhysical = raw.count + 1, nextNumber = documentIndex + 1
                let label = config.insertBlankBackLabel ? BinderPaginationLayout.blankBackLabel(nextEvidenceNumber: nextNumber) : nil
                raw.append((.blankBack(nextEvidenceNumber: nextNumber), label))
                if let previousNonEmptySpan {
                    spans[previousNonEmptySpan].insertedBlankBack = true
                    spans[previousNonEmptySpan].blankPhysicalPage = blankPhysical
                } else { blankAfterTOC = blankPhysical }
            }
            let start = raw.count + 1
            for pageIndex in 0..<count { raw.append((.evidence(documentIndex: documentIndex, pageIndex: pageIndex), nil)) }
            let end = raw.count
            spans.append(EvidenceSpan(documentIndex: documentIndex, evidenceNumber: documentIndex + 1, pageCount: count, logicalPages: 1...count, physicalPages: start...end, startPhysicalPage: start, insertedBlankBack: false, blankPhysicalPage: nil))
            previousNonEmptySpan = spans.count - 1
        }
        let total = raw.count
        let pages = raw.enumerated().map { offset, entry in
            Page(physicalPage: offset + 1, kind: entry.kind, blankBackLabel: entry.blankLabel,
                 stampText: config.stampPageNumbers ? BinderPaginationLayout.stampText(for: entry.kind, physicalPage: offset + 1, totalPages: total) : nil)
        }
        let firstStart = spans.compactMap(\.startPhysicalPage).min()
        return BinderLayoutPlan(config: config, pages: pages, evidenceSpans: spans, coverPhysicalPage: 1, tocPageCount: tocPages,
                                tocPhysicalPages: 2...(1 + tocPages), blankAfterTOCPhysicalPage: blankAfterTOC,
                                frontMatterRange: 1...(firstStart.map { $0 - 1 } ?? (1 + tocPages)))
    }
}

// MARK: - 页码烙印与页面渲染

public enum BinderPaginationLayout {
    /// 空白背面居中极浅灰提示。
    public static func blankBackLabel(nextEvidenceNumber: Int) -> String { "[此页背面空白 · 下接证据 \(String(format: "%02d", nextEvidenceNumber))]" }

    /// 右上角半透白底等宽编码：`证据 03 · 第 015 / 218 页`。
    public static func stampText(for kind: BinderLayoutPlan.PageKind, physicalPage: Int, totalPages: Int) -> String {
        let prefix: String
        switch kind {
        case .cover: prefix = "证据册"
        case .tableOfContents: prefix = "证据目录"
        case .evidence(let documentIndex, _): prefix = "证据 \(String(format: "%02d", documentIndex + 1))"
        case .blankBack: prefix = "空白背面"
        }
        return "\(prefix) · 第 \(String(format: "%03d", physicalPage)) / \(String(format: "%03d", totalPages)) 页"
    }

    public static func renderEvidencePagePDF(placement: BinderLayoutPlan.Page, page: BinderPage, imageOptions: BinderImageNormalizer.Options = BinderImageNormalizer.Options(), pageSize: CGSize = CGSize(width: 595, height: 842)) throws -> Data {
        try BinderPDF.pageData(size: pageSize) { context, size in
            context.setFillColor(BinderPDF.white); context.fill(CGRect(origin: .zero, size: size))
            let contentRect = CGRect(x: 24, y: 24, width: size.width - 48, height: size.height - 76)
            switch page.content {
            case .imageData(let data):
                let image = try BinderImageNormalizer.normalizedCGImage(from: data, options: imageOptions)
                let target = BinderPDF.aspectFit(CGSize(width: image.width, height: image.height), in: contentRect)
                context.interpolationQuality = .high; context.draw(image, in: target)
            case .pdfPage(let pdfData, let pageIndex):
                guard let provider = CGDataProvider(data: pdfData as CFData), let document = CGPDFDocument(provider), let pdfPage = document.page(at: pageIndex + 1)
                else { throw BinderComposeError.unreadablePDFPage(pageIndex: pageIndex) }
                let target = BinderPDF.aspectFit(pdfPage.getBoxRect(.mediaBox).size, in: contentRect)
                context.saveGState()
                context.concatenate(pdfPage.getDrawingTransform(.mediaBox, rect: target, rotate: 0, preserveAspectRatio: true))
                context.drawPDFPage(pdfPage); context.restoreGState()
            case .blank: break
            }
            if let stamp = placement.stampText { drawStamp(stamp, in: context, pageSize: size) }
        }
    }

    public static func renderBlankBackPagePDF(placement: BinderLayoutPlan.Page, pageSize: CGSize = CGSize(width: 595, height: 842)) throws -> Data {
        try BinderPDF.pageData(size: pageSize) { context, size in
            context.setFillColor(BinderPDF.white); context.fill(CGRect(origin: .zero, size: size))
            if let label = placement.blankBackLabel {
                BinderPDF.drawCentered(label, font: BinderPDF.font("PingFangSC-Regular", 10), color: BinderPDF.faint, centerX: size.width / 2, baselineY: size.height / 2, in: context)
            }
            if let stamp = placement.stampText { drawStamp(stamp, in: context, pageSize: size) }
        }
    }

    /// 右上角半透白底 + 等宽编码；不遮挡正文。
    public static func drawStamp(_ text: String, in context: CGContext, pageSize: CGSize) {
        let line = CTLineCreateWithAttributedString(BinderPDF.stampAttributed(text))
        let width = CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))
        let padX: CGFloat = 4, padY: CGFloat = 2.5
        let box = CGRect(x: pageSize.width - 24 - width - padX * 2, y: pageSize.height - 20 - 8.5 - padY * 2, width: width + padX * 2, height: 8.5 + padY * 2)
        context.saveGState(); context.setFillColor(BinderPDF.stampBackground); context.fill(box)
        context.textPosition = CGPoint(x: box.minX + padX, y: box.minY + padY + 0.8)
        CTLineDraw(line, context); context.restoreGState()
    }
}

// MARK: - 证据目录（CoreText 排版）

public struct BinderTOCRow: Equatable, Sendable {
    public let evidenceNumber: Int; public let title: String; public let purpose: String; public let source: String
    public let isOriginal: Bool; public let physicalPageText: String; public let logicalPageText: String
}

public enum BinderTOCGenerator {
    public static let rowsPerPage = 8

    public static func pageCount(forRowCount rowCount: Int) -> Int { rowCount > 0 ? (rowCount + rowsPerPage - 1) / rowsPerPage : 1 }

    public static func rows(evidence: [BinderEvidenceItem], plan: BinderLayoutPlan) -> [BinderTOCRow] {
        evidence.enumerated().map { index, item in
            let span = plan.evidenceSpans.first(where: { $0.documentIndex == index })
            let physicalText = span?.physicalPages.map { "第 \(String(format: "%03d", $0.lowerBound))–\(String(format: "%03d", $0.upperBound)) 页" } ?? "无页面"
            let logicalText = span?.logicalPages.map { "逻辑 \($0.lowerBound)–\($0.upperBound) 页" } ?? "逻辑 0 页"
            return BinderTOCRow(evidenceNumber: index + 1, title: item.title, purpose: item.purpose, source: item.source, isOriginal: item.isOriginal, physicalPageText: physicalText, logicalPageText: logicalText)
        }
    }

    public static func renderCoverPDF(evidenceCount: Int, totalPages: Int, stampText: String?, pageSize: CGSize = CGSize(width: 595, height: 842)) throws -> Data {
        try BinderPDF.pageData(size: pageSize) { context, size in
            context.setFillColor(BinderPDF.white); context.fill(CGRect(origin: .zero, size: size))
            let centerY = size.height * 0.62
            BinderPDF.drawCentered("证据册", font: BinderPDF.font("PingFangSC-Semibold", 34), color: BinderPDF.ink, centerX: size.width / 2, baselineY: centerY, in: context)
            BinderPDF.drawCentered("出庭质证用", font: BinderPDF.font("PingFangSC-Regular", 16), color: BinderPDF.mutedInk, centerX: size.width / 2, baselineY: centerY - 38, in: context)
            BinderPDF.drawCentered("证据 \(evidenceCount) 件 · 物理页 \(totalPages) 页", font: BinderPDF.font("PingFangSC-Regular", 11), color: BinderPDF.mutedInk, centerX: size.width / 2, baselineY: centerY - 62, in: context)
            context.setStrokeColor(BinderPDF.gridLine); context.setLineWidth(1)
            context.move(to: CGPoint(x: size.width * 0.34, y: centerY - 84)); context.addLine(to: CGPoint(x: size.width * 0.66, y: centerY - 84)); context.strokePath()
            if let stampText { BinderPaginationLayout.drawStamp(stampText, in: context, pageSize: size) }
        }
    }

    public static func renderPagePDF(rows: [BinderTOCRow], pageIndex: Int, pageCount: Int, stampText: String?, pageSize: CGSize = CGSize(width: 595, height: 842)) throws -> Data {
        try BinderPDF.pageData(size: pageSize) { context, size in
            context.setFillColor(BinderPDF.white); context.fill(CGRect(origin: .zero, size: size))
            BinderPDF.drawCentered("证据目录", font: BinderPDF.font("PingFangSC-Semibold", 20), color: BinderPDF.ink, centerX: size.width / 2, baselineY: size.height - 58, in: context)
            BinderPDF.drawCentered("第 \(pageIndex + 1) / \(pageCount) 页", font: BinderPDF.font("PingFangSC-Regular", 9), color: BinderPDF.mutedInk, centerX: size.width / 2, baselineY: size.height - 78, in: context)
            let margin: CGFloat = 42, headerHeight: CGFloat = 28, rowHeight: CGFloat = 68
            let tableWidth = size.width - margin * 2
            let tableRect = CGRect(x: margin, y: size.height - 112 - headerHeight - rowHeight * CGFloat(rowsPerPage), width: tableWidth, height: headerHeight + rowHeight * CGFloat(rowsPerPage))
            let widths = [0.07, 0.23, 0.29, 0.17, 0.09, 0.15].map { $0 * tableWidth }
            let headers = ["序号", "证据名称", "证明目的", "证据来源", "原件/复印件", "页码"]
            context.setStrokeColor(BinderPDF.gridLine); context.setLineWidth(0.75)
            context.stroke(tableRect)
            var lineX = margin
            for width in widths { lineX += width; context.move(to: CGPoint(x: lineX, y: tableRect.minY)); context.addLine(to: CGPoint(x: lineX, y: tableRect.maxY)) }
            context.strokePath()
            for row in 0...rowsPerPage {
                let y = tableRect.maxY - headerHeight - rowHeight * CGFloat(row)
                context.move(to: CGPoint(x: margin, y: row == 0 ? tableRect.maxY - headerHeight : y)); context.addLine(to: CGPoint(x: margin + tableWidth, y: row == 0 ? tableRect.maxY - headerHeight : y))
            }
            context.strokePath()
            let headerFont = BinderPDF.font("PingFangSC-Semibold", 9)
            var headerX = margin
            for (index, title) in headers.enumerated() {
                BinderPDF.drawCenteredInRect(title, font: headerFont, color: BinderPDF.ink, rect: CGRect(x: headerX, y: tableRect.maxY - headerHeight, width: widths[index], height: headerHeight), in: context)
                headerX += widths[index]
            }
            let bodyFont = BinderPDF.font("PingFangSC-Regular", 8.5)
            let start = pageIndex * rowsPerPage
            for offset in 0..<rowsPerPage {
                let rowIndex = start + offset
                guard rowIndex < rows.count else { break }
                let row = rows[rowIndex]
                let texts = [String(format: "%02d", row.evidenceNumber), row.title, row.purpose, row.source, row.isOriginal ? "原件" : "复印件", "\(row.physicalPageText)\n\(row.logicalPageText)"]
                var cellX = margin
                for (index, text) in texts.enumerated() {
                    BinderPDF.drawCellText(text, font: bodyFont, color: BinderPDF.ink, rect: CGRect(x: cellX, y: tableRect.maxY - headerHeight - rowHeight * CGFloat(offset + 1), width: widths[index], height: rowHeight), in: context)
                    cellX += widths[index]
                }
            }
            if let stampText { BinderPaginationLayout.drawStamp(stampText, in: context, pageSize: size) }
        }
    }
}

// MARK: - 图像预处理与自动扶正

public enum BinderImageNormalizer {
    public struct Options: Equatable, Sendable {
        public var applyExifOrientation: Bool; public var autoDeskew: Bool; public var manualDeskewDegrees: Double; public var enhanceDocumentContrast: Bool
        public init(applyExifOrientation: Bool = true, autoDeskew: Bool = true, manualDeskewDegrees: Double = 0, enhanceDocumentContrast: Bool = false) {
            self.applyExifOrientation = applyExifOrientation; self.autoDeskew = autoDeskew
            self.manualDeskewDegrees = manualDeskewDegrees; self.enhanceDocumentContrast = enhanceDocumentContrast }
    }

    /// 纯值旋转/方向后的输出尺寸（EXIF 5...8 宽高互换，叠加扶正角外接矩形）。
    public static func orientedSize(for size: CGSize, exifOrientation: CGImagePropertyOrientation, deskewDegrees: Double = 0) -> CGSize {
        var width = max(0, size.width), height = max(0, size.height)
        if (5...8).contains(Int(exifOrientation.rawValue)) { swap(&width, &height) }
        let radians = abs(deskewDegrees) * .pi / 180
        let cosV = abs(cos(radians)), sinV = abs(sin(radians))
        // 90° 的 cos 有 ~6e-17 浮点残差：接近整数的结果先吸附再向上取整，避免 20 → 21。
        func snappedCeil(_ value: Double) -> CGFloat {
            let rounded = value.rounded()
            return CGFloat(abs(value - rounded) < 1e-6 ? rounded : ceil(value))
        }
        return CGSize(
            width: snappedCeil(width * cosV + height * sinV),
            height: snappedCeil(width * sinV + height * cosV)
        )
    }

    /// 读取 EXIF 方向 + Vision 地平线检测 + CoreImage 扶正/黑白增强，返回正向 CGImage。
    public static func normalizedCGImage(from data: Data, options: Options = Options()) throws -> CGImage {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil), let image = CGImageSourceCreateImageAtIndex(source, 0, nil)
        else { throw BinderComposeError.unreadableImage }
        let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [String: Any]
        let raw = (properties?[kCGImagePropertyOrientation as String] as? NSNumber)?.uint32Value ?? 1
        let orientation = CGImagePropertyOrientation(rawValue: raw) ?? .up
        let degrees = abs(options.manualDeskewDegrees) > 0.001 ? options.manualDeskewDegrees : (options.autoDeskew ? detectDeskewDegrees(imageData: data) : 0)
        return try normalizedCGImage(image, orientation: options.applyExifOrientation ? orientation : .up, deskewDegrees: degrees, enhanceDocumentContrast: options.enhanceDocumentContrast)
    }

    public static func normalizedCGImage(_ image: CGImage, orientation: CGImagePropertyOrientation, deskewDegrees: Double, enhanceDocumentContrast: Bool) throws -> CGImage {
        var output = CIImage(cgImage: image)
        if orientation != .up { output = output.oriented(forExifOrientation: Int32(orientation.rawValue)) }
        if abs(deskewDegrees) > 0.001 {
            let rotated = output.transformed(by: CGAffineTransform(rotationAngle: deskewDegrees * .pi / 180))
            let extent = rotated.extent.integral
            let moved = rotated.transformed(by: CGAffineTransform(translationX: -extent.minX, y: -extent.minY))
            let white = CIImage(color: CIColor(red: 1, green: 1, blue: 1, alpha: 1)).cropped(to: CGRect(origin: .zero, size: extent.size))
            output = moved.composited(over: white)
        }
        if enhanceDocumentContrast, let filter = CIFilter(name: "CIColorControls") {
            filter.setValue(output, forKey: kCIInputImageKey)
            filter.setValue(1.18, forKey: kCIInputContrastKey)
            filter.setValue(0.88, forKey: kCIInputSaturationKey)
            filter.setValue(0.02, forKey: kCIInputBrightnessKey)
            if let filtered = filter.outputImage { output = filtered }
        }
        let context = CIContext()
        guard let rendered = context.createCGImage(output, from: output.extent.integral) else { throw BinderComposeError.unreadableImage }
        return rendered
    }

    /// Vision `VNDetectHorizonRequest` 检测水平线并返回扶正角（度，clamp ±15°）。
    public static func detectDeskewDegrees(imageData: Data) -> Double {
        let request = VNDetectHorizonRequest()
        let handler = VNImageRequestHandler(data: imageData, options: [:])
        guard (try? handler.perform([request])) != nil, let observation = request.results?.first else { return 0 }
        let degrees = atan2(Double(observation.transform.b), Double(observation.transform.a)) * 180 / .pi
        guard degrees.isFinite else { return 0 }
        return min(15, max(-15, degrees))
    }
}

// MARK: - 无损分卷

public enum BinderSizeSplitter {
    /// 贪心按页切分：每卷估算字节严格 `< targetMaxBytes`；单页本身超限时独占一卷，绝不劈碎单页。
    public static func splitRanges(pageByteEstimates: [Int], targetMaxBytes: Int) -> [ClosedRange<Int>] {
        guard !pageByteEstimates.isEmpty else { return [] }
        let limit = max(1, targetMaxBytes)
        var ranges: [ClosedRange<Int>] = [], start = 0, sum = 0
        for (index, bytes) in pageByteEstimates.enumerated() {
            let estimate = max(0, bytes)
            if index > start, sum + estimate >= limit {
                ranges.append(start...(index - 1)); start = index; sum = 0
            }
            sum += estimate
        }
        ranges.append(start...(pageByteEstimates.count - 1))
        return ranges
    }
}

// MARK: - 输出与引擎

public struct BinderVolume: Equatable, Sendable {
    public let volumeNumber: Int; public let fileName: String; public let physicalPageRange: ClosedRange<Int>; public let data: Data
    public var pageCount: Int { physicalPageRange.count }
}

public struct BinderComposeResult: Equatable, Sendable {
    public let mergedData: Data; public let tocPDFData: Data; public let splitVolumes: [BinderVolume]; public let pagePlan: BinderLayoutPlan
}

public typealias BinderFileNameProvider = @Sendable (_ volumeNumber: Int, _ physicalPageRange: ClosedRange<Int>) -> String

public enum EvidenceBinderEngine {
    /// 完整合成：封面 + 目录 + 证据页 + 空白背面 → 合并 PDF / 前置目录 PDF / 分卷 PDF。
    /// `textRepair` 由 FachuanKitUI 注入 `PdfTextRepair.repair(_:)`，保证目录/页码 CMap 无康熙部首乱码。
    public static func compose(evidence: [BinderEvidenceItem], config: BinderConfig = BinderConfig(), fileNameProvider: BinderFileNameProvider? = nil, textRepair: (@Sendable (Data) -> Data)? = nil) throws -> BinderComposeResult {
        guard !evidence.isEmpty else { throw BinderComposeError.noEvidence }
        let tocPageCount = BinderTOCGenerator.pageCount(forRowCount: evidence.count)
        let plan = BinderLayoutPlan.make(evidencePageCounts: evidence.map(\.pages.count), tocPageCount: tocPageCount, config: config)
        let rows = BinderTOCGenerator.rows(evidence: evidence, plan: plan)
        let repair = textRepair ?? { $0 }
        var pageData: [Data] = []
        pageData.reserveCapacity(plan.totalPhysicalPages)
        for placement in plan.pages {
            switch placement.kind {
            case .cover:
                pageData.append(try BinderTOCGenerator.renderCoverPDF(evidenceCount: evidence.count, totalPages: plan.totalPhysicalPages, stampText: placement.stampText))
            case .tableOfContents(let pageIndex, let pageCount):
                pageData.append(try BinderTOCGenerator.renderPagePDF(rows: rows, pageIndex: pageIndex, pageCount: pageCount, stampText: placement.stampText))
            case .evidence(let documentIndex, let pageIndex):
                let item = evidence[documentIndex]
                pageData.append(try BinderPaginationLayout.renderEvidencePagePDF(placement: placement, page: item.pages[pageIndex]))
            case .blankBack:
                pageData.append(try BinderPaginationLayout.renderBlankBackPagePDF(placement: placement))
            }
        }
        guard !pageData.isEmpty else { throw BinderComposeError.emptyBinder }
        let mergedData = repair(try merge(pageData: pageData, pageSize: BinderPDF.a4))
        let frontPages = plan.frontMatterRange.map { Array(pageData[($0.lowerBound - 1)..<$0.upperBound]) } ?? []
        let tocPDFData = repair(try merge(pageData: frontPages.isEmpty ? Array(pageData.prefix(1)) : frontPages, pageSize: BinderPDF.a4))
        let volumes = try buildVolumes(pageData: pageData, config: config, fileNameProvider: fileNameProvider, repair: repair)
        return BinderComposeResult(mergedData: mergedData, tocPDFData: tocPDFData, splitVolumes: volumes, pagePlan: plan)
    }

    private static func merge(pageData: [Data], pageSize: CGSize) throws -> Data {
        let data = NSMutableData()
        guard let consumer = CGDataConsumer(data: data as CFMutableData) else { throw BinderComposeError.pdfContextFailed }
        var box = CGRect(origin: .zero, size: pageSize)
        guard let context = CGContext(consumer: consumer, mediaBox: &box, nil) else { throw BinderComposeError.pdfContextFailed }
        for pageDatum in pageData {
            guard let provider = CGDataProvider(data: pageDatum as CFData), let document = CGPDFDocument(provider), let page = document.page(at: 1)
            else { throw BinderComposeError.invalidPDFData }
            context.beginPDFPage(nil)
            context.concatenate(page.getDrawingTransform(.mediaBox, rect: CGRect(origin: .zero, size: pageSize), rotate: 0, preserveAspectRatio: true))
            context.drawPDFPage(page); context.endPDFPage()
        }
        context.closePDF()
        return data as Data
    }

    private static func buildVolumes(pageData: [Data], config: BinderConfig, fileNameProvider: BinderFileNameProvider?, repair: @Sendable (Data) -> Data) throws -> [BinderVolume] {
        let limit = max(1, config.targetMaxBytes)
        var ranges = BinderSizeSplitter.splitRanges(pageByteEstimates: pageData.map(\.count), targetMaxBytes: limit)
        var built: [(range: ClosedRange<Int>, data: Data)] = []
        var index = 0
        while index < ranges.count {
            var range = ranges[index]
            while true {
                let repaired = repair(try merge(pageData: Array(pageData[range]), pageSize: BinderPDF.a4))
                if repaired.count < limit || range.count == 1 {
                    built.append((range, repaired)); index += 1; break
                }
                let keep = max(1, min(range.count - 1, Int(Double(range.count) * Double(limit) / Double(max(repaired.count, 1)))))
                let newEnd = range.lowerBound + keep - 1
                let remainderStart = newEnd + 1
                if index + 1 < ranges.count { ranges[index + 1] = remainderStart...ranges[index + 1].upperBound }
                else { ranges.append(remainderStart...range.upperBound) }
                range = range.lowerBound...newEnd
            }
        }
        return built.enumerated().map { offset, entry in
            let volumeNumber = offset + 1
            let physicalRange = (entry.range.lowerBound + 1)...(entry.range.upperBound + 1)
            let fileName = fileNameProvider?(volumeNumber, physicalRange)
                ?? "证据册_第\(volumeNumber)卷(P\(BinderPDF.pad(physicalRange.lowerBound, 3))-P\(BinderPDF.pad(physicalRange.upperBound, 3))).pdf"
            return BinderVolume(volumeNumber: volumeNumber, fileName: fileName, physicalPageRange: physicalRange, data: entry.data)
        }
    }
}

// MARK: - CoreGraphics/CoreText 页面辅助

enum BinderPDF {
    static let a4 = CGSize(width: 595, height: 842)
    static var white: CGColor { CGColor(red: 1, green: 1, blue: 1, alpha: 1) }
    static var ink: CGColor { CGColor(red: 0.09, green: 0.09, blue: 0.11, alpha: 1) }
    static var mutedInk: CGColor { CGColor(red: 0.42, green: 0.42, blue: 0.46, alpha: 1) }
    static var gridLine: CGColor { CGColor(red: 0.72, green: 0.72, blue: 0.76, alpha: 1) }
    static var faint: CGColor { CGColor(red: 0.55, green: 0.55, blue: 0.60, alpha: 0.65) }
    static var stampInk: CGColor { CGColor(red: 0.20, green: 0.20, blue: 0.24, alpha: 0.85) }
    static var stampBackground: CGColor { CGColor(red: 1, green: 1, blue: 1, alpha: 0.72) }

    static func font(_ name: String, _ size: CGFloat) -> CTFont { CTFontCreateWithName(name as CFString, size, nil) }
    static func pad(_ value: Int, _ width: Int) -> String { String(repeating: "0", count: max(0, width - String(max(0, value)).count)) + String(max(0, value)) }
    static func attributes(font: CTFont, color: CGColor) -> [NSAttributedString.Key: Any] {
        [NSAttributedString.Key(kCTFontAttributeName as String): font, NSAttributedString.Key(kCTForegroundColorAttributeName as String): color] }
    /// 编码/数字走 Menlo 等宽，中文走 PingFang 回退，避免 Menlo 缺字。
    static func stampAttributed(_ text: String) -> NSAttributedString {
        let attributed = NSMutableAttributedString(string: text, attributes: attributes(font: font("Menlo-Regular", 8.5), color: stampInk))
        let cjkFont = font("PingFangSC-Regular", 8.5)
        let key = NSAttributedString.Key(kCTFontAttributeName as String)
        let ns = text as NSString
        for index in 0..<ns.length where ns.character(at: index) > 0x7F {
            attributed.addAttribute(key, value: cjkFont, range: NSRange(location: index, length: 1))
        }
        return attributed
    }
    static func aspectFit(_ size: CGSize, in rect: CGRect) -> CGRect {
        guard size.width > 0, size.height > 0, rect.width > 0, rect.height > 0 else { return rect }
        let scale = min(rect.width / size.width, rect.height / size.height)
        let width = size.width * scale, height = size.height * scale
        return CGRect(x: rect.midX - width / 2, y: rect.midY - height / 2, width: width, height: height)
    }
    static func drawCentered(_ text: String, font: CTFont, color: CGColor, centerX: CGFloat, baselineY: CGFloat, in context: CGContext) {
        let line = CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attributes(font: font, color: color)))
        let width = CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))
        context.textPosition = CGPoint(x: centerX - width / 2, y: baselineY)
        CTLineDraw(line, context)
    }
    static func drawCenteredInRect(_ text: String, font: CTFont, color: CGColor, rect: CGRect, in context: CGContext) {
        let line = CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attributes(font: font, color: color)))
        let width = CGFloat(CTLineGetTypographicBounds(line, nil, nil, nil))
        let baseline = rect.midY - (CTFontGetAscent(font) - CTFontGetDescent(font)) / 2
        context.textPosition = CGPoint(x: rect.midX - width / 2, y: baseline)
        CTLineDraw(line, context)
    }
    static func drawCellText(_ text: String, font: CTFont, color: CGColor, rect: CGRect, in context: CGContext) {
        let inset = rect.insetBy(dx: 4, dy: 3)
        guard !text.isEmpty, inset.width > 2, inset.height > 2 else { return }
        let attributed = NSAttributedString(string: text, attributes: attributes(font: font, color: color))
        let framesetter = CTFramesetterCreateWithAttributedString(attributed)
        let frame = CTFramesetterCreateFrame(framesetter, CFRange(location: 0, length: 0), CGPath(rect: inset, transform: nil), nil)
        context.saveGState(); context.clip(to: inset); CTFrameDraw(frame, context); context.restoreGState()
    }
    static func pageData(size: CGSize = a4, draw: (CGContext, CGSize) throws -> Void) throws -> Data {
        let data = NSMutableData()
        guard let consumer = CGDataConsumer(data: data as CFMutableData) else { throw BinderComposeError.pdfContextFailed }
        var box = CGRect(origin: .zero, size: size)
        guard let context = CGContext(consumer: consumer, mediaBox: &box, nil) else { throw BinderComposeError.pdfContextFailed }
        context.beginPDFPage(nil); try draw(context, size); context.endPDFPage(); context.closePDF()
        return data as Data
    }
}
