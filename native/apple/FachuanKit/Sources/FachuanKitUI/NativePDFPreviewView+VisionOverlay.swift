// 扫描件 PDF 的端侧 Vision 透明文本层：命中模型、增量检索与纯 SwiftUI Canvas 高亮叠加层。
// 仅在 `PDFTextLayerStatus == .none`（方案里的 `.missing`）时启用；只读不改写原 PDF，识别文本仅进加密缓存。
import CoreGraphics
import Foundation
import Observation
import PDFKit
import SwiftUI
import FachuanKit

public extension PDFTextLayerStatus {
    /// 只有无文本层的扫描件才启用端侧 Vision 透明文本层（`PDFTextLayerStatus.none` 对应方案里的 `.missing`）。
    var usesVisionTextLayer: Bool { self == .none }
}

// MARK: - NativeFilePreviewView 接线

extension NativeFilePreviewView {
    /// 扫描件打开：算文档摘要与页数，启动并发限 2 的端侧识别队列，逐页增量回投给叠加模型。
    func startVisionTextLayerIfNeeded() {
        let data = file.data
        let digest = VisionOCRPageCache.documentDigest(of: data)
        let total = PDFDocument(data: data)?.pageCount ?? 0
        visionModel.reset(docSHA256: digest, pageCount: total)
        let model = visionModel
        Task { [visionCoordinator] in
            await visionCoordinator.begin(
                docSHA256: digest,
                pdfData: data,
                pageCount: total,
                account: nil,
                onPage: { page in model.ingest(page) },
                onIdle: { model.markScanFinished() }
            )
            await visionCoordinator.setVisiblePage(currentPageIndex)
        }
    }
}

// MARK: - PDFView 跳转

extension NativePDFRepresentable.Coordinator {
    /// 扫描件命中框跳转：先把页面切到 `pageIndex`，再按坐标变换框高亮居中。
    static func goToVisionRect(_ pageIndex: Int, _ normalizedRect: CGRect, pdfView: PDFView) {
        guard let document = pdfView.document, document.pageCount > 0 else { return }
        let target = PDFPageNavigator.clampedIndex(pageIndex, pageCount: document.pageCount)
        guard let page = document.page(at: target) else { return }
        pdfView.go(to: page)
        let geometry = PDFVisionRecognizer.pageGeometry(for: page)
        let rect = VisionCoordinateTransform.pdfRect(forNormalizedRect: normalizedRect, geometry: geometry)
        if rect.width > 0, rect.height > 0 {
            pdfView.go(to: rect.insetBy(dx: -24, dy: -48), on: page)
        }
    }
}

// MARK: - 命中框

/// 一处 Vision 文本命中：保留归一化框（画 Canvas 叠加层）与 PDF 页面坐标框（跳转/注释）。
public struct VisionHighlightBox: Identifiable, Equatable, Sendable {
    public let id: String
    public let pageIndex: Int
    public let spanIndex: Int
    public let text: String
    /// Vision 正向图归一化框（左下原点，x/y ∈ 0...1）。
    public let normalizedRect: CGRect
    /// 未旋转 PDF 页面坐标框（左下原点）；未提供页面几何时为 `.zero`。
    public let pdfRect: CGRect
    public let confidence: Float

    public init(
        id: String,
        pageIndex: Int,
        spanIndex: Int,
        text: String,
        normalizedRect: CGRect,
        pdfRect: CGRect,
        confidence: Float
    ) {
        self.id = id
        self.pageIndex = pageIndex
        self.spanIndex = spanIndex
        self.text = text
        self.normalizedRect = normalizedRect
        self.pdfRect = pdfRect
        self.confidence = confidence
    }
}

// MARK: - 检索引擎（纯函数）

public enum PDFVisionSearchEngine {
    /// 折叠大小写/全半角/变音符号并去掉所有空白：跨行、带空格的节选检索同样命中。
    public static func normalize(_ text: String) -> String {
        text.folding(options: [.caseInsensitive, .diacriticInsensitive, .widthInsensitive], locale: nil)
            .filter { !$0.isWhitespace }
    }

    /// 在已识别页中检索 `query`：按页升序、页内按 span 升序返回高亮框。
    /// 命中跨多个 span（如跨行节选）时，覆盖到的每个 span 各返回一个框。
    public static func highlights(
        in pages: [Int: RecognizedPageIndex],
        query: String,
        geometries: [Int: VisionCoordinateTransform.PageGeometry] = [:]
    ) -> [VisionHighlightBox] {
        let needle = normalize(query)
        guard !needle.isEmpty else { return [] }
        var boxes: [VisionHighlightBox] = []
        for pageIndex in pages.keys.sorted() {
            guard let page = pages[pageIndex] else { continue }
            boxes.append(contentsOf: highlights(in: page, needle: needle, geometry: geometries[pageIndex]))
        }
        return boxes
    }

    private static func highlights(
        in page: RecognizedPageIndex,
        needle: String,
        geometry: VisionCoordinateTransform.PageGeometry?
    ) -> [VisionHighlightBox] {
        var haystack = ""
        var owners: [Int] = []
        for (spanIndex, span) in page.spans.enumerated() {
            let piece = normalize(span.text)
            haystack += piece
            owners.append(contentsOf: repeatElement(spanIndex, count: piece.count))
        }
        guard !haystack.isEmpty else { return [] }

        var hitSpanIndexes = Set<Int>()
        var cursor = haystack.startIndex
        while cursor < haystack.endIndex,
              let range = haystack.range(of: needle, options: [.literal], range: cursor..<haystack.endIndex) {
            let start = haystack.distance(from: haystack.startIndex, to: range.lowerBound)
            let end = haystack.distance(from: haystack.startIndex, to: range.upperBound)
            for offset in start..<end where owners.indices.contains(offset) {
                hitSpanIndexes.insert(owners[offset])
            }
            cursor = range.upperBound
            if hitSpanIndexes.count >= page.spans.count { break }
        }
        guard !hitSpanIndexes.isEmpty else { return [] }
        return hitSpanIndexes.sorted().compactMap { spanIndex in
            guard page.spans.indices.contains(spanIndex) else { return nil }
            let span = page.spans[spanIndex]
            let pdfRect = geometry.map {
                VisionCoordinateTransform.pdfRect(forNormalizedRect: span.normalizedRect, geometry: $0)
            } ?? .zero
            return VisionHighlightBox(
                id: "\(page.pageIndex):\(spanIndex)",
                pageIndex: page.pageIndex,
                spanIndex: spanIndex,
                text: span.text,
                normalizedRect: span.normalizedRect,
                pdfRect: pdfRect,
                confidence: span.confidence
            )
        }
    }
}

// MARK: - 叠加层状态模型

/// 扫描件透明层的 `@Observable` 状态：增量收页、关键词命中与上/下一处跳转。
/// 只由主线程持有；识别器回调用 `Task { @MainActor in model.ingest(...) }` 投递。
@MainActor
@Observable
public final class PDFVisionOverlayModel {
    public private(set) var docSHA256 = ""
    public private(set) var totalPageCount = 0
    public private(set) var pages: [Int: RecognizedPageIndex] = [:]
    public private(set) var geometries: [Int: VisionCoordinateTransform.PageGeometry] = [:]
    public private(set) var highlights: [VisionHighlightBox] = []
    public private(set) var activeMatchIndex = 0
    public private(set) var query = ""
    public private(set) var isScanningRemainingPages = false

    public init() {}

    public var scannedPageCount: Int { pages.count }
    public var matchCount: Int { highlights.count }
    public var isSearching: Bool { isScanningRemainingPages && !query.isEmpty }

    public var activeHighlight: VisionHighlightBox? {
        highlights.indices.contains(activeMatchIndex) ? highlights[activeMatchIndex] : nil
    }

    public func reset(docSHA256: String = "", pageCount: Int = 0) {
        self.docSHA256 = docSHA256
        totalPageCount = max(0, pageCount)
        pages = [:]
        geometries = [:]
        highlights = []
        activeMatchIndex = 0
        query = ""
        isScanningRemainingPages = false
    }

    /// 增量收页：命中列表立即刷新；当前高亮 id 尽量保持不变，避免搜索结果跳动。
    public func ingest(
        _ page: RecognizedPageIndex,
        geometry: VisionCoordinateTransform.PageGeometry? = nil
    ) {
        pages[page.pageIndex] = page
        if let geometry { geometries[page.pageIndex] = geometry }
        rebuildHighlights()
    }

    /// 页面识别完成后补挂几何（用于把 `normalizedRect` 换成可跳转的 PDF 坐标）。
    public func attachGeometry(_ geometry: VisionCoordinateTransform.PageGeometry, forPage pageIndex: Int) {
        geometries[pageIndex] = geometry
        rebuildHighlights()
    }

    public func setQuery(_ raw: String) {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed != query else { return }
        query = trimmed
        activeMatchIndex = 0
        rebuildHighlights()
    }

    /// 进入后台补扫态；若已全部识别则无需显示扫描中（命中已由 `setQuery` 同步更新）。
    public func beginBackgroundScan() {
        isScanningRemainingPages = totalPageCount > 0 && pages.count < totalPageCount
    }

    public func markScanFinished() {
        isScanningRemainingPages = false
    }

    public func nextMatch() {
        activeMatchIndex = PDFFindMatchNavigator.nextIndex(from: activeMatchIndex, count: highlights.count)
    }

    public func previousMatch() {
        activeMatchIndex = PDFFindMatchNavigator.previousIndex(from: activeMatchIndex, count: highlights.count)
    }

    public func highlights(onPage pageIndex: Int) -> [VisionHighlightBox] {
        highlights.filter { $0.pageIndex == pageIndex }
    }

    public func activeHighlightID(onPage pageIndex: Int) -> String? {
        guard let activeHighlight, activeHighlight.pageIndex == pageIndex else { return nil }
        return activeHighlight.id
    }

    private func rebuildHighlights() {
        guard !query.isEmpty else {
            highlights = []
            activeMatchIndex = 0
            return
        }
        let previousActiveID = activeHighlight?.id
        highlights = PDFVisionSearchEngine.highlights(in: pages, query: query, geometries: geometries)
        if let previousActiveID,
           let index = highlights.firstIndex(where: { $0.id == previousActiveID }) {
            activeMatchIndex = index
        } else {
            activeMatchIndex = PDFFindMatchNavigator.clampedIndex(activeMatchIndex, count: highlights.count)
        }
    }
}

// MARK: - SwiftUI Canvas 高亮叠加层

/// 扫描件页的透明高亮叠加层：按当前显示页的 `pageFrame`（叠加层坐标系、左上原点）把
/// Vision 归一化框画成半透明黄框；纯 SwiftUI Canvas，无私有 API，iOS/macOS 共用。
public struct VisionSearchOverlay: View {
    public let pageIndex: Int
    /// 当前显示页在叠加层坐标系中的矩形（SwiftUI 左上原点、单位 pt）。
    public let pageFrame: CGRect
    public let highlights: [VisionHighlightBox]
    public let activeHighlightID: String?

    public init(
        pageIndex: Int,
        pageFrame: CGRect,
        highlights: [VisionHighlightBox],
        activeHighlightID: String?
    ) {
        self.pageIndex = pageIndex
        self.pageFrame = pageFrame
        self.highlights = highlights
        self.activeHighlightID = activeHighlightID
    }

    public var body: some View {
        Canvas { context, _ in
            guard pageFrame.width > 0, pageFrame.height > 0 else { return }
            for highlight in highlights where highlight.pageIndex == pageIndex {
                let rect = VisionCoordinateTransform.screenRect(
                    forNormalizedRect: highlight.normalizedRect,
                    inDisplayedPageFrame: pageFrame
                )
                guard rect.width > 0.5, rect.height > 0.5 else { continue }
                let isActive = highlight.id == activeHighlightID
                let path = Path(roundedRect: rect, cornerRadius: FachuanRadius.tag)
                context.fill(
                    path,
                    with: .color(FachuanColor.statusYellow.opacity(isActive ? 0.5 : 0.25))
                )
                context.stroke(
                    path,
                    with: .color(FachuanColor.statusYellowFg),
                    lineWidth: isActive ? 1.5 : 1
                )
            }
        }
        .allowsHitTesting(false)
        .accessibilityHidden(true)
    }
}

// MARK: - 扫描件搜索状态条

/// `.none`（无文本层）扫描件的 Vision 搜索状态条：识别进度 + 命中数 + 上/下一处 + 扫描剩余页。
public struct VisionSearchStatusBar: View {
    public let scannedPageCount: Int
    public let totalPageCount: Int
    public let matchCount: Int
    public let activeMatchIndex: Int
    public let isScanning: Bool
    public let onPrevious: () -> Void
    public let onNext: () -> Void
    public let onScanRemaining: () -> Void

    public init(
        scannedPageCount: Int,
        totalPageCount: Int,
        matchCount: Int,
        activeMatchIndex: Int,
        isScanning: Bool,
        onPrevious: @escaping () -> Void,
        onNext: @escaping () -> Void,
        onScanRemaining: @escaping () -> Void
    ) {
        self.scannedPageCount = scannedPageCount
        self.totalPageCount = totalPageCount
        self.matchCount = matchCount
        self.activeMatchIndex = activeMatchIndex
        self.isScanning = isScanning
        self.onPrevious = onPrevious
        self.onNext = onNext
        self.onScanRemaining = onScanRemaining
    }

    public var body: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "magnifyingglass")
                .fachuanFont(.micro)
                .accessibilityHidden(true)
            statusText
            Spacer(minLength: 0)
            if !isScanning && scannedPageCount < totalPageCount {
                Button("扫描剩余页") { onScanRemaining() }
                    .buttonStyle(.borderless)
                    .fachuanFont(.micro)
            }
            if matchCount > 0 {
                Button("上一处") { onPrevious() }
                    .buttonStyle(.borderless)
                    .fachuanFont(.micro)
                Button("下一处") { onNext() }
                    .buttonStyle(.borderless)
                    .fachuanFont(.micro)
            }
        }
        .foregroundStyle(FachuanColor.mutedForeground)
    }

    @ViewBuilder
    private var statusText: some View {
        if isScanning {
            ProgressView()
                .controlSize(.mini)
            Text("本机识别中… 已扫 \(scannedPageCount)/\(totalPageCount) 页")
                .fachuanFont(.micro)
                .monospacedDigit()
        } else if matchCount > 0 {
            Text("扫描件命中 \(activeMatchIndex + 1)/\(matchCount)")
                .fachuanFont(.micro)
                .monospacedDigit()
        } else if totalPageCount > 0, scannedPageCount >= totalPageCount {
            Text("未找到关键词")
                .fachuanFont(.micro)
        } else {
            Text("已本机识别 \(scannedPageCount)/\(totalPageCount) 页")
                .fachuanFont(.micro)
                .monospacedDigit()
        }
    }
}
