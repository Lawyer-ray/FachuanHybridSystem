// 扫描件 PDF 的端侧 Apple Vision 透明文本层识别器与调度器。
// - 光栅化只走 `PDFPage.thumbnail(of:for: .cropBox)`（纯内存 CGImage，0 临时 PNG 落盘）。
// - 并发上限 2 页，保护 16GB 统一内存峰值；结果经账号加密缓存（VisionOCRPageCache）二次打开 0ms 回放。
import CoreGraphics
import Foundation
import PDFKit
import Vision
import FachuanKit

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

public enum PDFVisionRecognizerError: LocalizedError, Equatable, Sendable {
    case unreadableDocument
    case pageUnavailable
    case renderFailed
    case visionUnavailable
    case recognitionFailed

    public var errorDescription: String? {
        switch self {
        case .unreadableDocument: return "无法打开该 PDF 文档"
        case .pageUnavailable: return "无法读取该 PDF 页面"
        case .renderFailed: return "页面渲染失败"
        case .visionUnavailable: return "当前平台不支持本地文字识别"
        case .recognitionFailed: return "本地文字识别失败"
        }
    }
}

public enum PDFVisionRecognizer {
    /// Vision 语言顺序：中文在前（Vision 对语言顺序敏感）。
    public static let recognitionLanguages = ["zh-Hans", "en-US"]
    /// 光栅化上限：等比缩放进 1800×2400，A4 扫描页约 2.85× 采样（~1700×2400px）。
    public static let maxRenderSize = CGSize(width: 1800, height: 2400)

    /// 纯函数：按显示页尺寸算 `thumbnail(of:for: .cropBox)` 的目标尺寸（等比、不超上限、保持宽高比）。
    public static func thumbnailSize(
        for displaySize: CGSize,
        maxRenderSize: CGSize = PDFVisionRecognizer.maxRenderSize
    ) -> CGSize {
        guard displaySize.width > 0, displaySize.height > 0,
              maxRenderSize.width > 0, maxRenderSize.height > 0 else { return .zero }
        let scale = min(maxRenderSize.width / displaySize.width, maxRenderSize.height / displaySize.height)
        return CGSize(
            width: max(1, (displaySize.width * scale).rounded()),
            height: max(1, (displaySize.height * scale).rounded())
        )
    }

    /// 读取一页的几何快照：未旋转 cropBox 取自 `CGPDFPage.getBoxRect`（最稳，不受 `bounds(for:)`
    /// 旋转语义差异影响），再按 `page.rotation` 推导正向显示尺寸。
    public static func pageGeometry(for page: PDFPage) -> VisionCoordinateTransform.PageGeometry {
        let rotation = VisionCoordinateTransform.normalizedRotation(page.rotation)
        let swapsAxes = rotation == 90 || rotation == 270
        if let pageRef = page.pageRef {
            let rawCrop = pageRef.getBoxRect(.cropBox)
                .intersection(pageRef.getBoxRect(.mediaBox))
            if rawCrop.width > 0, rawCrop.height > 0 {
                return VisionCoordinateTransform.PageGeometry(cropBox: rawCrop, rotation: rotation)
            }
        }
        let bounds = page.bounds(for: .cropBox)
        let unrotated = swapsAxes
            ? CGRect(x: bounds.minX, y: bounds.minY, width: bounds.height, height: bounds.width)
            : bounds
        return VisionCoordinateTransform.PageGeometry(cropBox: unrotated, rotation: rotation)
    }

    /// 识别 PDF 单页：纯内存光栅化 → `VNRecognizeTextRequest`（accurate / zh-Hans + en-US / 语言纠正）。
    /// 非隔离 async：在全局并发执行器上跑，不阻塞主线程与调用方 actor。
    public static func recognizePage(
        pdfData: Data,
        docSHA256: String,
        pageIndex: Int
    ) async throws -> RecognizedPageIndex {
        try Task.checkCancellation()
        guard pageIndex >= 0, let document = PDFDocument(data: pdfData) else {
            throw PDFVisionRecognizerError.unreadableDocument
        }
        guard let page = document.page(at: pageIndex) else {
            throw PDFVisionRecognizerError.pageUnavailable
        }
        let geometry = pageGeometry(for: page)
        let targetSize = thumbnailSize(for: geometry.displaySize)
        guard targetSize.width > 0, targetSize.height > 0 else {
            throw PDFVisionRecognizerError.renderFailed
        }
        let thumbnail = page.thumbnail(of: targetSize, for: .cropBox)
        guard let image = cgImage(from: thumbnail) else {
            throw PDFVisionRecognizerError.renderFailed
        }
        try Task.checkCancellation()
        let spans = try recognizeTextSpans(in: image)
        return RecognizedPageIndex(
            docSHA256: docSHA256,
            pageIndex: pageIndex,
            fullText: spans.map(\.text).joined(separator: "\n"),
            spans: spans
        )
    }

    // MARK: Private

    private static func recognizeTextSpans(in image: CGImage) throws -> [RecognizedTextSpan] {
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.recognitionLanguages = recognitionLanguages
        request.usesLanguageCorrection = true
        if #available(macOS 13.0, iOS 16.0, *) {
            request.automaticallyDetectsLanguage = false
        }
        let handler = VNImageRequestHandler(cgImage: image, options: [:])
        do {
            try handler.perform([request])
        } catch {
            throw PDFVisionRecognizerError.recognitionFailed
        }
        let observations = request.results ?? []
        return observations.compactMap { observation in
            guard let candidate = observation.topCandidates(1).first else { return nil }
            let trimmed = candidate.string.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return nil }
            return RecognizedTextSpan(
                text: candidate.string,
                normalizedRect: observation.boundingBox,
                confidence: candidate.confidence
            )
        }
    }

    #if os(macOS)
    private static func cgImage(from thumbnail: NSImage) -> CGImage? {
        var proposedRect = CGRect(origin: .zero, size: thumbnail.size)
        return thumbnail.cgImage(forProposedRect: &proposedRect, context: nil, hints: nil)
    }
    #elseif os(iOS)
    private static func cgImage(from thumbnail: UIImage) -> CGImage? {
        thumbnail.cgImage
    }
    #endif
}

// MARK: - 调度优先级（纯逻辑）

public enum PDFVisionPagePriority: Int, Sendable, Comparable {
    case visible = 0
    case anchor = 1
    case prewarm = 2
    case background = 3

    public static func < (lhs: PDFVisionPagePriority, rhs: PDFVisionPagePriority) -> Bool {
        lhs.rawValue < rhs.rawValue
    }
}

public enum PDFVisionSchedulePlanner {
    /// 预热页：可视页前后各 `radius` 页（不含可视页），由近到远、同距先前再后。
    public static func prewarmPages(
        around pageIndex: Int,
        pageCount: Int,
        radius: Int = PDFVisionCoordinator.prewarmRadius
    ) -> [Int] {
        guard pageCount > 0, radius > 0, (0..<pageCount).contains(pageIndex) else { return [] }
        var pages: [Int] = []
        for distance in 1...radius {
            let before = pageIndex - distance
            let after = pageIndex + distance
            if before >= 0 { pages.append(before) }
            if after < pageCount { pages.append(after) }
        }
        return pages
    }

    /// 单次调度计划：可视页 → 锚点页 → 前后各 2 页预热（按页去重，保留最高优先级）。
    public static func immediatePlan(
        visiblePage: Int,
        anchorPage: Int?,
        pageCount: Int,
        radius: Int = PDFVisionCoordinator.prewarmRadius
    ) -> [(page: Int, priority: PDFVisionPagePriority)] {
        guard pageCount > 0 else { return [] }
        var plan: [(page: Int, priority: PDFVisionPagePriority)] = []
        var seen = Set<Int>()
        func append(_ page: Int, _ priority: PDFVisionPagePriority) {
            guard (0..<pageCount).contains(page), seen.insert(page).inserted else { return }
            plan.append((page: page, priority: priority))
        }
        append(visiblePage, .visible)
        if let anchorPage { append(anchorPage, .anchor) }
        for page in prewarmPages(around: visiblePage, pageCount: pageCount, radius: radius) {
            append(page, .prewarm)
        }
        return plan
    }

    /// 搜索补扫：未完成页按页码升序（后台优先级）。
    public static func searchPlan(pageCount: Int, completed: Set<Int>) -> [(page: Int, priority: PDFVisionPagePriority)] {
        guard pageCount > 0 else { return [] }
        return (0..<pageCount)
            .filter { !completed.contains($0) }
            .map { (page: $0, priority: PDFVisionPagePriority.background) }
    }
}

// MARK: - 页级并发调度器

/// 扫描件透明层的识别调度器：最大并发 2 页；按「可视页 → 锚点页 → 前后 2 页预热 → 搜索后台补扫」
/// 出队；命中 `VisionOCRPageCache` 直接回放；结果经 `nonisolated static` 桥回主线程。
public actor PDFVisionCoordinator {
    public static let maxConcurrentPages = 2
    public static let prewarmRadius = 2

    public typealias PageRecognizer = @Sendable (_ pdfData: Data, _ docSHA256: String, _ pageIndex: Int) async throws -> RecognizedPageIndex
    public typealias PageDelivery = @MainActor @Sendable (RecognizedPageIndex) -> Void
    public typealias FailureDelivery = @MainActor @Sendable (Int, String) -> Void
    public typealias IdleDelivery = @MainActor @Sendable () -> Void

    private enum Outcome: Sendable {
        case success(RecognizedPageIndex)
        case failure(String)
        case cancelled
    }

    private struct DocumentContext {
        let docSHA256: String
        let pdfData: Data
        let pageCount: Int
        let account: AccountNamespace?
    }

    private struct PendingEntry {
        let priority: PDFVisionPagePriority
        let order: Int
    }

    private let maxConcurrentPages: Int
    private let cache: VisionOCRPageCache
    private let recognize: PageRecognizer

    private var context: DocumentContext?
    private var onPage: PageDelivery?
    private var onFailure: FailureDelivery?
    private var onIdle: IdleDelivery?
    private var anchorPage: Int?
    private var pending: [Int: PendingEntry] = [:]
    private var inFlight: Set<Int> = []
    private var completed: Set<Int> = []
    private var tasks: [Int: Task<Void, Never>] = [:]
    private var orderCounter = 0
    private var generation = 0

    public init(
        maxConcurrentPages: Int = PDFVisionCoordinator.maxConcurrentPages,
        cache: VisionOCRPageCache = VisionOCRPageCache(),
        recognize: @escaping PageRecognizer = { data, docSHA256, pageIndex in
            try await PDFVisionRecognizer.recognizePage(pdfData: data, docSHA256: docSHA256, pageIndex: pageIndex)
        }
    ) {
        self.maxConcurrentPages = max(1, maxConcurrentPages)
        self.cache = cache
        self.recognize = recognize
    }

    // MARK: Public API

    /// 切换文档：取消旧任务、清空队列与完成记录并登记回调（旧代际的迟到结果会被丢弃）。
    public func begin(
        docSHA256: String,
        pdfData: Data,
        pageCount: Int,
        account: AccountNamespace? = nil,
        onPage: @escaping PageDelivery,
        onFailure: @escaping FailureDelivery = { _, _ in },
        onIdle: @escaping IdleDelivery = {}
    ) {
        cancelPendingWork()
        generation += 1
        context = DocumentContext(
            docSHA256: docSHA256,
            pdfData: pdfData,
            pageCount: max(0, pageCount),
            account: account
        )
        self.onPage = onPage
        self.onFailure = onFailure
        self.onIdle = onIdle
        anchorPage = nil
        pending.removeAll()
        completed.removeAll()
        orderCounter = 0
    }

    /// 当前可视页变化：可视页最高优，其次锚点页，再预热前后各 2 页。
    public func setVisiblePage(_ pageIndex: Int) {
        guard let context else { return }
        let plan = PDFVisionSchedulePlanner.immediatePlan(
            visiblePage: pageIndex,
            anchorPage: anchorPage,
            pageCount: context.pageCount,
            radius: Self.prewarmRadius
        )
        for item in plan { enqueue(item.page, priority: item.priority) }
        drain()
    }

    /// `[Kn]` 引用锚点页：锚点页次高优，并预热其前后各 2 页。
    public func setAnchorPage(_ pageIndex: Int?) {
        guard let context else { return }
        if let pageIndex, (0..<context.pageCount).contains(pageIndex) {
            anchorPage = pageIndex
            enqueue(pageIndex, priority: .anchor)
            let prewarm = PDFVisionSchedulePlanner.prewarmPages(
                around: pageIndex,
                pageCount: context.pageCount,
                radius: Self.prewarmRadius
            )
            for page in prewarm { enqueue(page, priority: .prewarm) }
        } else {
            anchorPage = nil
        }
        drain()
    }

    /// ⌘F 搜索：把尚未识别的页全部排进后台队列，完成一页即回调一页（增量刷新命中）。
    public func scanRemainingPages() {
        guard let context else { return }
        for item in PDFVisionSchedulePlanner.searchPlan(pageCount: context.pageCount, completed: completed) {
            enqueue(item.page, priority: item.priority)
        }
        if pending.isEmpty && inFlight.isEmpty {
            Self.deliverIdle(onIdle)
        } else {
            drain()
        }
    }

    /// 关闭预览/切换文件：取消所有排队与在途任务（已交出的结果由调用方清空）。
    public func cancelAll() {
        generation += 1
        cancelPendingWork()
        pending.removeAll()
    }

    /// 屏锁/退后台：连 OCR 缓存的内存密钥一并擦除（请与 `EncryptedSQLiteCacheStore.evictKey` 同步调用）。
    public func evictCacheKey(for account: AccountNamespace) async {
        await cache.evictKey(for: account)
    }

    /// 退登：物理销毁账号缓存密文与密钥（请与 `EncryptedSQLiteCacheStore.destroyKey` 同步调用）。
    public func destroyCacheKey(for account: AccountNamespace) async {
        await cache.destroyKey(for: account)
    }

    public var completedPageIndexes: Set<Int> { completed }
    public var isIdle: Bool { pending.isEmpty && inFlight.isEmpty }

    // MARK: Queue

    private func enqueue(_ pageIndex: Int, priority: PDFVisionPagePriority) {
        guard let context, (0..<context.pageCount).contains(pageIndex) else { return }
        guard !completed.contains(pageIndex), !inFlight.contains(pageIndex) else { return }
        if let existing = pending[pageIndex], existing.priority <= priority { return }
        orderCounter += 1
        pending[pageIndex] = PendingEntry(priority: priority, order: orderCounter)
    }

    private func nextPendingPage() -> Int? {
        pending.min { lhs, rhs in
            if lhs.value.priority != rhs.value.priority {
                return lhs.value.priority < rhs.value.priority
            }
            return lhs.value.order < rhs.value.order
        }?.key
    }

    private func drain() {
        guard let context else { return }
        while inFlight.count < maxConcurrentPages, let pageIndex = nextPendingPage() {
            pending.removeValue(forKey: pageIndex)
            guard !completed.contains(pageIndex), !inFlight.contains(pageIndex) else { continue }
            inFlight.insert(pageIndex)
            let jobGeneration = generation
            let data = context.pdfData
            let docSHA256 = context.docSHA256
            let account = context.account
            let recognizer = recognize
            let cache = self.cache
            let task = Task.detached(priority: .userInitiated) {
                var result: RecognizedPageIndex?
                if let account,
                   let cached = await cache.load(docSHA256: docSHA256, pageIndex: pageIndex, for: account) {
                    result = cached
                }
                if result == nil {
                    do {
                        let fresh = try await recognizer(data, docSHA256, pageIndex)
                        if let account {
                            await cache.save(fresh, for: account)
                        }
                        result = fresh
                    } catch is CancellationError {
                        await self.finish(pageIndex: pageIndex, generation: jobGeneration, outcome: .cancelled)
                        return
                    } catch {
                        await self.finish(
                            pageIndex: pageIndex,
                            generation: jobGeneration,
                            outcome: .failure(error.localizedDescription)
                        )
                        return
                    }
                }
                await self.finish(
                    pageIndex: pageIndex,
                    generation: jobGeneration,
                    outcome: result.map(Outcome.success) ?? .cancelled
                )
            }
            tasks[pageIndex] = task
        }
    }

    private func finish(pageIndex: Int, generation jobGeneration: Int, outcome: Outcome) {
        guard jobGeneration == generation else { return }
        inFlight.remove(pageIndex)
        tasks.removeValue(forKey: pageIndex)
        switch outcome {
        case .success(let page):
            completed.insert(pageIndex)
            Self.deliverPage(page, to: onPage)
        case .failure(let message):
            Self.deliverFailure(pageIndex, message: message, to: onFailure)
        case .cancelled:
            break
        }
        if pending.isEmpty && inFlight.isEmpty {
            Self.deliverIdle(onIdle)
        }
        drain()
    }

    private func cancelPendingWork() {
        for task in tasks.values { task.cancel() }
        tasks.removeAll()
        inFlight.removeAll()
    }

    // MARK: Nonisolated Callback Bridges（Swift 6 严格并发）

    /// Vision/后台回调统一经 `nonisolated static` 封装再 `Task { @MainActor in }` 回主线程。
    nonisolated static func deliverPage(_ page: RecognizedPageIndex, to callback: PageDelivery?) {
        guard let callback else { return }
        Task { @MainActor in callback(page) }
    }

    nonisolated static func deliverFailure(_ pageIndex: Int, message: String, to callback: FailureDelivery?) {
        guard let callback else { return }
        Task { @MainActor in callback(pageIndex, message) }
    }

    nonisolated static func deliverIdle(_ callback: IdleDelivery?) {
        guard let callback else { return }
        Task { @MainActor in callback() }
    }
}
