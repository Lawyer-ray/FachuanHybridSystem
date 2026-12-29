// 扫描件 PDF 的端侧 Vision 透明文本层：命中模型、增量检索与 PDFAnnotation 高亮叠画。
// 仅在 `PDFTextLayerStatus == .none`（方案里的 `.missing`）时启用；只读不改写原 PDF，识别文本仅进加密缓存。
import CoreGraphics
import Foundation
import Observation
import PDFKit
import SwiftUI
import FachuanKit

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

public extension PDFTextLayerStatus {
    /// 只有无文本层的扫描件才启用端侧 Vision 透明文本层（`PDFTextLayerStatus.none` 对应方案里的 `.missing`）。
    var usesVisionTextLayer: Bool { self == .none }
}

// MARK: - 预览端侧识别入口（纯值）
/// 扫描件进入预览时的端侧识别计划：隐私锁开启或空页数返回 nil（不启动识别）。
public struct PDFVisionPreviewPlan: Equatable, Sendable {
    public let visiblePage: Int
    public let anchorPage: Int?
    public let searchSeed: String
    public let scansAllPages: Bool
}

public enum PDFVisionPreviewEntry {
    public static func plan(
        pageCount: Int, visiblePage: Int, anchor: EvidencePageAnchor?,
        searchSeed: String, isPrivacyShielded: Bool
    ) -> PDFVisionPreviewPlan? {
        guard !isPrivacyShielded, pageCount > 0 else { return nil }
        let seed = searchSeed.trimmingCharacters(in: .whitespacesAndNewlines)
        return PDFVisionPreviewPlan(
            visiblePage: PDFPageNavigator.clampedIndex(visiblePage, pageCount: pageCount),
            anchorPage: anchor?.pageIndex(pageCount: pageCount),
            searchSeed: seed,
            scansAllPages: !seed.isEmpty
        )
    }
}

// MARK: - NativeFilePreviewView 接线
extension NativeFilePreviewView {
    /// 复用后台探测的摘要和页数，回到主线程再次检查隐私锁。
    func startVisionTextLayerIfNeeded(digest: String, total: Int) async {
        guard let plan = PDFVisionPreviewEntry.plan(
            pageCount: total, visiblePage: currentPageIndex, anchor: activeAnchor,
            searchSeed: cleanedSearchSeed,
            isPrivacyShielded: environmentPrivacyShielded || visionModel.isPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        ) else {
            visionModel.reset()
            return
        }
        // 即使重开相同内容，旧识别任务排到主线程的回调也只能触达旧模型。
        let model = PDFVisionOverlayModel(account: visionAccount)
        model.onQuoteText = onQuoteVisionText
        model.reset(docSHA256: digest, pageCount: total)
        model.setQuery(plan.searchSeed)
        if plan.scansAllPages { model.beginBackgroundScan() }
        visionModel = model
        visionLoadID = file.loadID
        let coordinator = visionCoordinator
        await coordinator.begin(
            docSHA256: digest, pdfData: file.data, pageCount: total, account: visionAccount,
            onPage: { [weak model] page in model?.ingest(page) },
            onIdle: { [weak model] in model?.markScanFinished() }
        )
        guard !Task.isCancelled else { return }
        if let anchorPage = plan.anchorPage { await coordinator.setAnchorPage(anchorPage) }
        await coordinator.setVisiblePage(plan.visiblePage)
        if plan.scansAllPages { await coordinator.scanRemainingPages() }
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
/// 一处 Vision 文本命中：保留归一化框与 PDF 页面坐标框（跳转/注释）。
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
        id: String, pageIndex: Int, spanIndex: Int, text: String,
        normalizedRect: CGRect, pdfRect: CGRect, confidence: Float
    ) {
        self.id = id; self.pageIndex = pageIndex; self.spanIndex = spanIndex; self.text = text
        self.normalizedRect = normalizedRect; self.pdfRect = pdfRect; self.confidence = confidence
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
        in pages: [Int: RecognizedPageIndex], query: String,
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

    fileprivate static func highlights(
        in page: RecognizedPageIndex, needle: String, geometry: VisionCoordinateTransform.PageGeometry?
    ) -> [VisionHighlightBox] {
        guard !needle.isEmpty else { return [] }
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
                id: "\(page.pageIndex):\(spanIndex)", pageIndex: page.pageIndex, spanIndex: spanIndex,
                text: span.text, normalizedRect: span.normalizedRect, pdfRect: pdfRect, confidence: span.confidence
            )
        }
    }
}

// MARK: - 命中框 → PDFAnnotation（搜索 / [Kn] 定位叠画）
/// 把 Vision 命中框转成内存 PDFAnnotation(.highlight)：只改内存文档，不改写原 PDF。
@MainActor
public enum PDFVisionAnnotationBuilder {
    public static let author = "fachuan.vision"
    public static func annotation(
        for highlight: VisionHighlightBox, pageGeometry: VisionCoordinateTransform.PageGeometry?,
        isActive: Bool
    ) -> PDFAnnotation? {
        let rect = pageGeometry.map {
            VisionCoordinateTransform.pdfRect(forNormalizedRect: highlight.normalizedRect, geometry: $0)
        } ?? highlight.pdfRect
        guard rect.width > 0.5, rect.height > 0.5 else { return nil }
        let annotation = PDFAnnotation(bounds: rect, forType: .highlight, withProperties: nil)
        let alpha: CGFloat = isActive ? 0.55 : 0.28
        #if os(macOS)
        annotation.color = NSColor(FachuanColor.statusYellow).withAlphaComponent(alpha)
        #elseif os(iOS)
        annotation.color = UIColor(FachuanColor.statusYellow).withAlphaComponent(alpha)
        #endif
        annotation.contents = highlight.text
        annotation.userName = author
        annotation.shouldDisplay = true
        return annotation
    }
    /// 先移除上一次端侧高亮（按 author 标记）再按当前命中重建；返回本次挂载数量。
    @discardableResult
    public static func apply(_ highlights: [VisionHighlightBox], to document: PDFDocument, activeID: String?) -> Int {
        for index in 0..<document.pageCount {
            guard let page = document.page(at: index) else { continue }
            let stale = page.annotations.filter { $0.userName == author }
            stale.forEach { page.removeAnnotation($0) }
        }
        var added = 0
        for highlight in highlights {
            guard highlight.pageIndex >= 0, highlight.pageIndex < document.pageCount,
                  let page = document.page(at: highlight.pageIndex),
                  let annotation = annotation(
                      for: highlight, pageGeometry: PDFVisionRecognizer.pageGeometry(for: page),
                      isActive: highlight.id == activeID
                  ) else { continue }
            page.addAnnotation(annotation)
            added += 1
        }
        return added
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
    public private(set) var isRecognizing = false
    /// 账号命名空间：非空时端侧识别优先回放加密缓存并落库 `VisionOCRPageCache`。
    public var account: AccountNamespace?
    /// 隐私锁同源状态：开启时禁止启动识别、叠画高亮与右键引用。
    public var isPrivacyShielded = false
    /// 右键「引用此段证据到输入框」回调，由宿主接回草稿。
    @ObservationIgnored public var onQuoteText: ((String) -> Void)?
    private(set) var highlightRevision = 0
    @ObservationIgnored private(set) var changedPage: Int?
    public init(account: AccountNamespace? = nil) { self.account = account }
    public var scannedPageCount: Int { pages.count }
    public var matchCount: Int { highlights.count }
    public var isSearching: Bool { isScanningRemainingPages && !query.isEmpty }
    public var activeHighlight: VisionHighlightBox? {
        highlights.indices.contains(activeMatchIndex) ? highlights[activeMatchIndex] : nil
    }
    /// 顶栏徽标状态：尚未识别前 hidden → 识别中 → 可检索 / 未识别到文字。
    public var badgeState: VisionTextLayerBadgeState {
        guard totalPageCount > 0 else { return .hidden }
        if isRecognizing { return .recognizing }
        return scannedPageCount > 0 ? .searchable : .empty
    }
    /// 右键引用候选：悬停片段优先、其次当前高亮；隐私锁或空态返回 nil。
    public func resolvedQuoteText(hovered: String?) -> String? {
        guard !isPrivacyShielded, !FachuanFilePreviewAccess.isPrivacyShielded() else { return nil }
        let hoveredText = hovered?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !hoveredText.isEmpty { return hoveredText }
        let activeText = activeHighlight?.text.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return activeText.isEmpty ? nil : activeText
    }
    public func reset(docSHA256: String = "", pageCount: Int = 0) {
        self.docSHA256 = docSHA256
        totalPageCount = max(0, pageCount)
        pages = [:]
        geometries = [:]
        highlights = []
        changedPage = nil
        highlightRevision += 1
        activeMatchIndex = 0
        query = ""
        isScanningRemainingPages = false
        isRecognizing = totalPageCount > 0
    }
    /// 增量收页：命中列表立即刷新；当前高亮 id 尽量保持不变，避免搜索结果跳动。
    public func ingest(_ page: RecognizedPageIndex, geometry: VisionCoordinateTransform.PageGeometry? = nil) {
        guard docSHA256.isEmpty || page.docSHA256 == docSHA256 else { return }
        pages[page.pageIndex] = page
        if let geometry { geometries[page.pageIndex] = geometry }
        refreshHighlights(on: page)
    }
    /// 页面识别完成后补挂几何（用于把 `normalizedRect` 换成可跳转的 PDF 坐标）。
    public func attachGeometry(_ geometry: VisionCoordinateTransform.PageGeometry, forPage pageIndex: Int) {
        geometries[pageIndex] = geometry
        if let page = pages[pageIndex] { refreshHighlights(on: page) }
    }
    public func setQuery(_ raw: String) {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed != query else { return }
        query = trimmed
        activeMatchIndex = 0
        highlights = PDFVisionSearchEngine.highlights(in: pages, query: query, geometries: geometries)
        changedPage = nil
        highlightRevision += 1
    }
    /// 进入后台补扫态；若已全部识别则无需显示扫描中（命中已由 `setQuery` 同步更新）。
    public func beginBackgroundScan() {
        isScanningRemainingPages = totalPageCount > 0 && pages.count < totalPageCount
    }
    public func markScanFinished() {
        isScanningRemainingPages = false
        isRecognizing = false
    }
    public func nextMatch() { activeMatchIndex = PDFFindMatchNavigator.nextIndex(from: activeMatchIndex, count: highlights.count) }
    public func previousMatch() { activeMatchIndex = PDFFindMatchNavigator.previousIndex(from: activeMatchIndex, count: highlights.count) }
    public func highlights(onPage pageIndex: Int) -> [VisionHighlightBox] {
        Array(highlights[highlights.pageRange(pageIndex)])
    }
    public func activeHighlightID(onPage pageIndex: Int) -> String? {
        guard let activeHighlight, activeHighlight.pageIndex == pageIndex else { return nil }
        return activeHighlight.id
    }
    private func refreshHighlights(on page: RecognizedPageIndex) {
        guard !query.isEmpty else { return }
        let range = highlights.pageRange(page.pageIndex)
        let replacement = PDFVisionSearchEngine.highlights(
            in: page, needle: PDFVisionSearchEngine.normalize(query), geometry: geometries[page.pageIndex]
        )
        guard !highlights[range].elementsEqual(replacement) else { return }
        // 识别可能乱序返回。当前页之前的插入只平移索引，当前页重识别优先保留原片段。
        var index = activeMatchIndex
        if let active = activeHighlight {
            if active.pageIndex > page.pageIndex {
                index += replacement.count - range.count
            } else if active.pageIndex == page.pageIndex,
                      let offset = replacement.firstIndex(where: { $0.id == active.id }) {
                index = range.lowerBound + offset
            }
        }
        highlights.replaceSubrange(range, with: replacement)
        activeMatchIndex = PDFFindMatchNavigator.clampedIndex(index, count: highlights.count)
        changedPage = page.pageIndex
        highlightRevision += 1
    }
}

// MARK: - PDFView 高亮同步与右键引用
extension NativePDFRepresentable.Coordinator {
    /// 把扫描件命中同步为 PDFAnnotation 叠画（隐私锁开启时清空），并把当前模型挂到 PDFView 供右键引用。
    func syncVisionOverlay(_ overlay: PDFVisionOverlayModel?, in pdfView: PDFView) {
        #if os(macOS)
        (pdfView as? FachuanPDFView)?.visionOverlay = overlay
        #endif
        guard let document = pdfView.document,
              visionAnnotations.update(model: overlay, document: document) else { return }
        #if os(macOS)
        pdfView.needsDisplay = true
        #else
        pdfView.setNeedsDisplay()
        #endif
    }
}

#if os(macOS)
/// PDFView 右键注入「引用此段证据到输入框（带页码锚点）」：仅命中识别片段且宿主提供回调时出现。
@MainActor
enum VisionPDFQuoteMenu {
    static func inject(into baseMenu: NSMenu?, event: NSEvent, in pdfView: PDFView) -> NSMenu? {
        guard let view = pdfView as? FachuanPDFView, let overlay = view.visionOverlay,
              overlay.onQuoteText != nil, let text = quoteText(at: event, in: view, overlay: overlay)
        else { return baseMenu }
        let menu = baseMenu ?? NSMenu()
        let item = NSMenuItem(
            title: "引用此段证据到输入框（带页码锚点）",
            action: #selector(FachuanPDFView.quoteVisionTextFromMenu(_:)),
            keyEquivalent: ""
        )
        item.target = view
        item.representedObject = text
        if #available(macOS 27.0, *) { item.attributedTitle = NSAttributedString(string: item.title) }
        menu.insertItem(NSMenuItem.separator(), at: 0)
        menu.insertItem(item, at: 0)
        return menu
    }
    private static func quoteText(at event: NSEvent, in pdfView: PDFView, overlay: PDFVisionOverlayModel) -> String? {
        let viewPoint = pdfView.convert(event.locationInWindow, from: nil)
        var hovered: String?
        if let page = pdfView.page(for: viewPoint, nearest: true), let document = pdfView.document,
           let recognized = overlay.pages[document.index(for: page)] {
            let point = pdfView.convert(viewPoint, to: page)
            let geometry = PDFVisionRecognizer.pageGeometry(for: page)
            hovered = recognized.spans.first { span in
                let rect = VisionCoordinateTransform.pdfRect(forNormalizedRect: span.normalizedRect, geometry: geometry)
                return rect.width > 0 && rect.height > 0 && rect.insetBy(dx: -4, dy: -4).contains(point)
            }?.text
        }
        return overlay.resolvedQuoteText(hovered: hovered)
    }
}
extension FachuanPDFView {
    /// 右键菜单「引用此段证据到输入框」：把命中识别文本回传宿主草稿回调。
    @objc func quoteVisionTextFromMenu(_ sender: NSMenuItem) {
        guard let text = sender.representedObject as? String else { return }
        visionOverlay?.onQuoteText?(text)
    }
}
#endif

// MARK: - 顶栏状态徽标
public enum VisionTextLayerBadgeState: Equatable, Sendable {
    case hidden, recognizing, searchable, empty
}

extension NativeFilePreviewView {
    var visionBadgeState: VisionTextLayerBadgeState {
        pdfLayer?.usesVisionTextLayer == true ? visionModel.badgeState : .hidden
    }
    /// 扫描件顶栏徽标：端侧识别中 / 扫描件可检索 / 端侧未识别到文字（只用既有设计令牌）。
    @ViewBuilder
    var visionTextLayerBadge: some View {
        switch visionBadgeState {
        case .hidden:
            EmptyView()
        case .recognizing:
            visionBadge("端侧识别中…", icon: nil, progress: true, fg: FachuanColor.mutedForeground, bg: FachuanColor.muted)
        case .searchable:
            visionBadge("扫描件可检索", icon: "text.viewfinder", progress: false,
                       fg: FachuanColor.statusGreenFg, bg: FachuanColor.statusGreenBg)
        case .empty:
            visionBadge("端侧未识别到文字", icon: "text.viewfinder", progress: false,
                       fg: FachuanColor.mutedForeground, bg: FachuanColor.muted)
        }
    }
    private func visionBadge(_ text: LocalizedStringKey, icon: String?, progress: Bool, fg: Color, bg: Color) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            if progress {
                ProgressView().controlSize(.mini).accessibilityHidden(true)
            } else if let icon {
                Image(systemName: icon).fachuanFont(.micro).accessibilityHidden(true)
            }
            Text(text).fachuanFont(.micro)
        }
        .foregroundStyle(fg)
        .padding(.horizontal, FachuanSpacing.xs)
        .padding(.vertical, 1)
        .background(bg, in: Capsule())
        .accessibilityElement(children: .combine)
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
        scannedPageCount: Int, totalPageCount: Int, matchCount: Int, activeMatchIndex: Int, isScanning: Bool,
        onPrevious: @escaping () -> Void, onNext: @escaping () -> Void, onScanRemaining: @escaping () -> Void
    ) {
        self.scannedPageCount = scannedPageCount; self.totalPageCount = totalPageCount
        self.matchCount = matchCount; self.activeMatchIndex = activeMatchIndex; self.isScanning = isScanning
        self.onPrevious = onPrevious; self.onNext = onNext; self.onScanRemaining = onScanRemaining
    }
    public var body: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "magnifyingglass")
                .fachuanFont(.micro)
                .accessibilityHidden(true)
            statusText
            Spacer(minLength: 0)
            if !isScanning && scannedPageCount < totalPageCount {
                Button("扫描剩余页") { onScanRemaining() }.buttonStyle(.borderless).fachuanFont(.micro)
            }
            if matchCount > 0 {
                Button("上一处") { onPrevious() }.buttonStyle(.borderless).fachuanFont(.micro)
                Button("下一处") { onNext() }.buttonStyle(.borderless).fachuanFont(.micro)
            }
        }
        .foregroundStyle(FachuanColor.mutedForeground)
    }
    @ViewBuilder
    private var statusText: some View {
        if isScanning {
            ProgressView().controlSize(.mini)
            Text("本机识别中… 已扫 \(scannedPageCount)/\(totalPageCount) 页").fachuanFont(.micro).monospacedDigit()
        } else if matchCount > 0 {
            Text("扫描件命中 \(activeMatchIndex + 1)/\(matchCount)").fachuanFont(.micro).monospacedDigit()
        } else if totalPageCount > 0, scannedPageCount >= totalPageCount {
            Text("未找到关键词").fachuanFont(.micro)
        } else {
            Text("已本机识别 \(scannedPageCount)/\(totalPageCount) 页").fachuanFont(.micro).monospacedDigit()
        }
    }
}
