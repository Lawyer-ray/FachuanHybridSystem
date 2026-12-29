import CoreGraphics
import CryptoKit
import Foundation
import PDFKit
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-16 真插电线：端侧识别入口（加密缓存优先 + 锚点/隐私计划）、命中框→PDFAnnotation、
/// 徽标/空态/隐私边界与源码守卫。夹具只用虚构名称与合成 PDF，不含真实案号、人名或文件名。
final class PDFVisionPreviewWiringTests: XCTestCase {
    private final class RecognizerCallRecorder: @unchecked Sendable {
        private let lock = NSLock()
        private var storage: [Int] = []
        func record(_ pageIndex: Int) { lock.lock(); storage.append(pageIndex); lock.unlock() }
        var recordedPages: [Int] { lock.lock(); defer { lock.unlock() }; return storage }
    }

    private final class DeliveredPageCollector: @unchecked Sendable {
        private let lock = NSLock()
        private var storage: [RecognizedPageIndex] = []
        func append(_ page: RecognizedPageIndex) { lock.lock(); storage.append(page); lock.unlock() }
        var pages: [RecognizedPageIndex] { lock.lock(); defer { lock.unlock() }; return storage }
    }

    private func persistentAccount(_ userID: Int) -> AccountNamespace {
        AccountNamespace(apiURL: URL(string: "https://vision.test/api/v1")!, userID: userID)
    }

    private static func sampleSpan(
        _ text: String,
        rect: CGRect = CGRect(x: 0.1, y: 0.2, width: 0.7, height: 0.08),
        confidence: Float = 0.92
    ) -> RecognizedTextSpan {
        RecognizedTextSpan(text: text, normalizedRect: rect, confidence: confidence)
    }

    private static func samplePage(
        pageIndex: Int,
        docSHA256: String,
        spans: [RecognizedTextSpan]
    ) -> RecognizedPageIndex {
        RecognizedPageIndex(
            docSHA256: docSHA256,
            pageIndex: pageIndex,
            fullText: spans.map(\.text).joined(separator: "\n"),
            spans: spans
        )
    }

    /// 合成空白 PDF（mediaBox 600×800），不落磁盘。
    private static func makePDFData(
        pageCount: Int,
        size: CGSize = CGSize(width: 600, height: 800)
    ) throws -> Data {
        let data = NSMutableData()
        let consumer = try XCTUnwrap(CGDataConsumer(data: data as CFMutableData))
        var box = CGRect(origin: .zero, size: size)
        let context = try XCTUnwrap(CGContext(consumer: consumer, mediaBox: &box, nil))
        for _ in 0..<pageCount {
            context.beginPDFPage(nil)
            context.endPDFPage()
        }
        context.closePDF()
        return data as Data
    }

    @MainActor
    private func waitUntil(
        timeout: Duration = .seconds(5),
        condition: @escaping @MainActor () async -> Bool
    ) async throws {
        let deadline = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= deadline {
                XCTFail("等待条件超时")
                return
            }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    // MARK: - 1. 端侧识别入口：纯值计划 + 加密缓存优先

    @MainActor
    func testPreviewEntryPlanAndEncryptedCacheFirst() async throws {
        // 空页数 / 隐私锁：不启动端侧识别
        XCTAssertNil(PDFVisionPreviewEntry.plan(
            pageCount: 0, visiblePage: 0, anchor: .physicalPage(1),
            searchSeed: "", isPrivacyShielded: false
        ))
        XCTAssertNil(PDFVisionPreviewEntry.plan(
            pageCount: 3, visiblePage: 0, anchor: nil, searchSeed: "示例", isPrivacyShielded: true
        ))

        // 可视页越界夹紧、1 基物理页转 0 基锚点、节选种子触发全量补扫
        let anchored = try XCTUnwrap(PDFVisionPreviewEntry.plan(
            pageCount: 10, visiblePage: 99, anchor: .physicalPage(7),
            searchSeed: " 示例条款 ", isPrivacyShielded: false
        ))
        XCTAssertEqual(anchored.visiblePage, 9)
        XCTAssertEqual(anchored.anchorPage, 6)
        XCTAssertEqual(anchored.searchSeed, "示例条款")
        XCTAssertTrue(anchored.scansAllPages)

        let excerpt = try XCTUnwrap(PDFVisionPreviewEntry.plan(
            pageCount: 5, visiblePage: 2, anchor: .findInExcerpt("示例节选"),
            searchSeed: "", isPrivacyShielded: false
        ))
        XCTAssertNil(excerpt.anchorPage, "节选锚点没有物理页，不应设置锚点页")
        XCTAssertFalse(excerpt.scansAllPages)

        // 加密缓存优先：第 0 页命中缓存直接回放，第 1 页未命中才调端侧识别器
        let dir = URL.temporaryDirectory.appending(
            path: "fachuan-vision-wiring-\(UUID().uuidString)", directoryHint: .isDirectory
        )
        defer { try? FileManager.default.removeItem(at: dir) }
        let key = SymmetricKey(size: .bits256)
        let account = persistentAccount(501)
        let cache = VisionOCRPageCache(directory: dir, maxPages: 10) { _, _ in key }
        let cached = Self.samplePage(
            pageIndex: 0, docSHA256: "doc-wiring",
            spans: [Self.sampleSpan("示例甲公司在七日内支付货款")]
        )
        await cache.save(cached, for: account)

        let recognizerCalls = RecognizerCallRecorder()
        let coordinator = PDFVisionCoordinator(cache: cache) { _, docSHA256, pageIndex in
            recognizerCalls.record(pageIndex)
            return Self.samplePage(
                pageIndex: pageIndex, docSHA256: docSHA256,
                spans: [Self.sampleSpan("第\(pageIndex)页 示例条款")]
            )
        }
        let delivered = DeliveredPageCollector()
        await coordinator.begin(
            docSHA256: "doc-wiring", pdfData: Data(), pageCount: 2, account: account,
            onPage: { page in delivered.append(page) }
        )
        await coordinator.setVisiblePage(0)
        try await waitUntil { await coordinator.isIdle }

        XCTAssertEqual(delivered.pages.first(where: { $0.pageIndex == 0 }), cached, "缓存命中页必须原样回放")
        let called = recognizerCalls.recordedPages
        XCTAssertFalse(called.contains(0), "加密缓存命中时不得重复跑端侧识别")
        XCTAssertTrue(called.contains(1), "缓存未命中页必须走端侧识别")
        let completed = await coordinator.completedPageIndexes
        XCTAssertEqual(completed, Set([0, 1]))
    }

    // MARK: - 2. 搜索命中 → PDFAnnotation(.highlight) 叠画与清理

    @MainActor
    func testSearchHighlightsBecomeHighlightAnnotationsAndClear() throws {
        let data = try Self.makePDFData(pageCount: 1)
        let document = try XCTUnwrap(PDFDocument(data: data))
        let page = try XCTUnwrap(document.page(at: 0))

        // 原文档已有的人工批注：清理端侧高亮时不得误删
        let userAnnotation = PDFAnnotation(
            bounds: CGRect(x: 5, y: 5, width: 12, height: 12), forType: .square, withProperties: nil
        )
        userAnnotation.userName = "示例律师"
        page.addAnnotation(userAnnotation)

        let pageIndex = Self.samplePage(
            pageIndex: 0, docSHA256: "doc-annot",
            spans: [
                Self.sampleSpan("示例甲公司在七日内支付", rect: CGRect(x: 0.1, y: 0.8, width: 0.6, height: 0.05)),
                Self.sampleSpan("货款给示例乙公司", rect: CGRect(x: 0.1, y: 0.7, width: 0.5, height: 0.05)),
            ]
        )
        let model = PDFVisionOverlayModel()
        model.reset(docSHA256: "doc-annot", pageCount: 1)
        model.ingest(pageIndex)
        model.setQuery("七日内支付 货款") // 跨 span 命中
        XCTAssertEqual(model.highlights.map(\.id), ["0:0", "0:1"])
        XCTAssertEqual(model.activeHighlight?.id, "0:0")

        let added = PDFVisionAnnotationBuilder.apply(
            model.highlights, to: document, activeID: model.activeHighlight?.id
        )
        XCTAssertEqual(added, 2)
        let tagged = page.annotations.filter { $0.userName == PDFVisionAnnotationBuilder.author }
        XCTAssertEqual(tagged.count, 2)
        for annotation in tagged {
            XCTAssertEqual(annotation.type?.lowercased(), "highlight")
            XCTAssertTrue(annotation.shouldDisplay)
        }
        let first = try XCTUnwrap(tagged.first { $0.contents == "示例甲公司在七日内支付" })
        XCTAssertEqual(first.bounds.origin.x, 60, accuracy: 0.5)
        XCTAssertEqual(first.bounds.origin.y, 640, accuracy: 0.5)
        XCTAssertEqual(first.bounds.width, 360, accuracy: 0.5)
        XCTAssertEqual(first.bounds.height, 40, accuracy: 0.5)

        // 清空关键词 / 越界页：端侧高亮全部移除，人工批注保留
        model.setQuery("")
        XCTAssertTrue(model.highlights.isEmpty)
        let outOfRange = VisionHighlightBox(
            id: "9:0", pageIndex: 9, spanIndex: 0, text: "越界",
            normalizedRect: CGRect(x: 0.1, y: 0.1, width: 0.2, height: 0.05),
            pdfRect: .zero, confidence: 0.9
        )
        let cleared = PDFVisionAnnotationBuilder.apply(
            model.highlights + [outOfRange], to: document, activeID: nil
        )
        XCTAssertEqual(cleared, 0)
        XCTAssertTrue(page.annotations.filter { $0.userName == PDFVisionAnnotationBuilder.author }.isEmpty)
        XCTAssertTrue(page.annotations.contains { $0.userName == "示例律师" }, "清理端侧高亮不得误删人工批注")
    }

    // MARK: - 3. 徽标状态机 + 隐私/空态引用边界

    @MainActor
    func testIncrementalSearchMatchesFullSearchAfterOutOfOrderUpdates() {
        let model = PDFVisionOverlayModel()
        model.reset(docSHA256: "sample", pageCount: 6)
        model.setQuery("货 款")
        func checkPage(_ index: Int, _ lines: [String]) {
            let page = Self.samplePage(pageIndex: index, docSHA256: "sample", spans: lines.map { Self.sampleSpan($0) })
            model.ingest(page)
            let expected = PDFVisionSearchEngine.highlights(in: model.pages, query: model.query, geometries: model.geometries)
            XCTAssertEqual(model.highlights, expected)
            XCTAssertEqual(model.highlights(onPage: index), expected.filter { $0.pageIndex == index })
        }
        checkPage(4, ["货款", "货款"])
        model.nextMatch()
        checkPage(0, ["货", "款"])
        checkPage(5, ["其余条款"])
        checkPage(2, ["货款"])
        XCTAssertEqual(model.activeHighlight?.id, "4:1")
        XCTAssertEqual(model.activeMatchIndex, 4)
        checkPage(0, [])
        checkPage(4, ["其余条款", "货款"])
        XCTAssertEqual(model.activeHighlight?.id, "4:1")
        XCTAssertEqual(model.activeMatchIndex, 1)
        let geometry = VisionCoordinateTransform.PageGeometry(cropBox: CGRect(x: 0, y: 0, width: 600, height: 800), rotation: 90)
        model.attachGeometry(geometry, forPage: 4)
        XCTAssertEqual(model.highlights, PDFVisionSearchEngine.highlights(
            in: model.pages, query: model.query, geometries: model.geometries
        ))
        checkPage(4, [])
        XCTAssertEqual(model.activeHighlight?.id, "2:0")
        model.reset(docSHA256: "next", pageCount: 1)
        model.ingest(Self.samplePage(pageIndex: 0, docSHA256: "sample", spans: [Self.sampleSpan("货款")]))
        XCTAssertTrue(model.pages.isEmpty)
        XCTAssertTrue(model.highlights.isEmpty)
    }

    @MainActor
    func testAnnotationSyncPreservesUntouchedPagesAndUnrelatedAnnotations() throws {
        let data = try Self.makePDFData(pageCount: 4)
        let document = try XCTUnwrap(PDFDocument(data: data))
        let page = try XCTUnwrap(document.page(at: 0))
        let original = PDFAnnotation(bounds: CGRect(x: 1, y: 1, width: 10, height: 10), forType: .square, withProperties: nil)
        original.userName = PDFVisionAnnotationBuilder.author
        page.addAnnotation(original)
        let sync = PDFVisionAnnotationSync()
        let model = PDFVisionOverlayModel()
        model.reset(docSHA256: "sample", pageCount: 4)
        model.setQuery("货款")
        XCTAssertFalse(sync.update(model: model, document: document))
        func add(_ index: Int, text: String = "货款") {
            model.ingest(Self.samplePage(pageIndex: index, docSHA256: "sample", spans: [Self.sampleSpan(text)]))
        }
        add(0)
        XCTAssertTrue(sync.update(model: model, document: document))
        let first = try XCTUnwrap(page.annotations.first { $0 !== original })
        XCTAssertFalse(sync.update(model: model, document: document))
        add(2)
        XCTAssertTrue(sync.update(model: model, document: document))
        XCTAssertTrue(page.annotations.contains { $0 === first })
        add(1)
        add(3)
        XCTAssertTrue(sync.update(model: model, document: document))
        XCTAssertTrue(page.annotations.contains { $0 === first })
        for i in 1..<4 { XCTAssertEqual(document.page(at: i)?.annotations.count, 1) }
        let untouched = try XCTUnwrap(document.page(at: 2)?.annotations.first)
        model.nextMatch()
        XCTAssertTrue(sync.update(model: model, document: document))
        XCTAssertTrue(document.page(at: 2)?.annotations.first === untouched)
        XCTAssertEqual(model.activeHighlight?.id, "1:0")
        add(1, text: "货款已付")
        XCTAssertTrue(sync.update(model: model, document: document))
        XCTAssertEqual(document.page(at: 1)?.annotations.first?.contents, "货款已付")
        model.isPrivacyShielded = true
        XCTAssertTrue(sync.update(model: model, document: document))
        XCTAssertEqual(page.annotations.count, 1)
        XCTAssertTrue(page.annotations.first === original)
        model.isPrivacyShielded = false
        XCTAssertTrue(sync.update(model: model, document: document))
        let second = try XCTUnwrap(PDFDocument(data: data))
        XCTAssertTrue(sync.update(model: model, document: second))
        XCTAssertEqual(page.annotations.count, 1)
        XCTAssertTrue(sync.update(model: nil, document: second))
        XCTAssertEqual(second.page(at: 0)?.annotations.count, 0)
    }

    @MainActor
    func testScanMetadataComputesDigestOnlyWhenAllowed() async throws {
        let data = try Self.makePDFData(pageCount: 4)
        let (status, count, digest) = await NativeFilePreviewView.pdfMetadata(data, allowVision: true)
        XCTAssertEqual(status, .none)
        XCTAssertEqual(count, 4)
        XCTAssertEqual(digest, VisionOCRPageCache.documentDigest(of: data))
        let (_, _, hidden) = await NativeFilePreviewView.pdfMetadata(data, allowVision: false)
        XCTAssertNil(hidden)
    }

    @MainActor
    func testPDFSearchAcceptsOnlyCurrentBatchesAndKeepsFinalMatches() {
        let coordinator = NativePDFRepresentable.Coordinator()
        let document = PDFDocument()
        let selection = PDFSelection(document: document)
        coordinator.generation = 4
        coordinator.isSearching = true
        coordinator.handleBatch(PDFMatchBatch(generation: 3, selections: [selection]))
        coordinator.handleEnd(3)
        XCTAssertTrue(coordinator.isSearching)
        XCTAssertTrue(coordinator.selections.isEmpty)
        coordinator.handleBatch(PDFMatchBatch(generation: 4, selections: [selection]))
        coordinator.handleBatch(PDFMatchBatch(generation: 4, selections: [selection]))
        coordinator.handleEnd(4)
        XCTAssertFalse(coordinator.isSearching)
        XCTAssertEqual(coordinator.selections.count, 2)
    }

    @MainActor
    func testVisionBadgeStateAndPrivacyQuoteBoundary() {
        let model = PDFVisionOverlayModel()
        XCTAssertEqual(model.badgeState, .hidden, "未检测页数时不显示徽标")
        model.reset(docSHA256: "doc-ui", pageCount: 3)
        XCTAssertEqual(model.badgeState, .recognizing)
        model.ingest(Self.samplePage(
            pageIndex: 0, docSHA256: "doc-ui",
            spans: [Self.sampleSpan("示例甲公司在七日内支付货款")]
        ))
        XCTAssertEqual(model.badgeState, .recognizing)
        XCTAssertEqual(model.scannedPageCount, 1)
        model.markScanFinished()
        XCTAssertEqual(model.badgeState, .searchable)

        // 识别结束但零页：空态边界
        model.reset(docSHA256: "doc-empty", pageCount: 2)
        model.markScanFinished()
        XCTAssertEqual(model.badgeState, .empty)
        XCTAssertTrue(model.highlights.isEmpty)
        XCTAssertNil(model.resolvedQuoteText(hovered: "  "))

        // 引用候选：悬停片段优先 → 当前高亮 → 空态 nil
        model.reset(docSHA256: "doc-quote", pageCount: 1)
        model.ingest(Self.samplePage(
            pageIndex: 0, docSHA256: "doc-quote",
            spans: [Self.sampleSpan("示例甲公司在七日内支付货款")]
        ))
        model.setQuery("七日内支付")
        XCTAssertEqual(model.activeHighlight?.text, "示例甲公司在七日内支付货款")
        XCTAssertEqual(model.resolvedQuoteText(hovered: "  "), "示例甲公司在七日内支付货款")
        XCTAssertEqual(model.resolvedQuoteText(hovered: " 示例片段 "), "示例片段")
        XCTAssertEqual(model.activeHighlightID(onPage: 0), "0:0")

        // 隐私锁：全部引用候选立即失效
        model.isPrivacyShielded = true
        XCTAssertNil(model.resolvedQuoteText(hovered: "示例片段"))
        XCTAssertNil(model.resolvedQuoteText(hovered: nil))
        model.isPrivacyShielded = false

        // 空态/无命中：悬停空串不产生引用
        model.setQuery("不存在的词")
        XCTAssertEqual(model.matchCount, 0)
        XCTAssertNil(model.resolvedQuoteText(hovered: "   "))

        // 右键引用回调：命中文本原样回传宿主
        var quoted: String?
        model.onQuoteText = { quoted = $0 }
        model.onQuoteText?("示例片段")
        XCTAssertEqual(quoted, "示例片段")

        // 账号注入：识别入口会带入加密缓存命名空间
        let account = persistentAccount(501)
        XCTAssertEqual(PDFVisionOverlayModel(account: account).account, account)
    }

    // MARK: - 4. 源码守卫：接线点、隐私环境与行数水位

    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    func testVisionPreviewWiringSourceGuards() throws {
        let preview = try source("FachuanKit/Sources/FachuanKitUI/NativePDFPreviewView.swift")
        let overlay = try source("FachuanKit/Sources/FachuanKitUI/NativePDFPreviewView+VisionOverlay.swift")
        XCTAssertTrue(preview.contains("var visionOverlay: PDFVisionOverlayModel? = nil"))
        XCTAssertTrue(preview.contains("coordinator.syncVisionOverlay(visionOverlay, in: pdfView)"))
        XCTAssertTrue(preview.contains("VisionPDFQuoteMenu.inject(into: super.menu(for: event)"))
        XCTAssertLessThanOrEqual(
            preview.split(whereSeparator: \.isNewline).count, 552,
            "NativePDFPreviewView.swift 不得超过 552 行存量水位"
        )
        XCTAssertTrue(overlay.contains("visionAnnotations.update(model: overlay, document: document)"))
        XCTAssertTrue(overlay.contains("PDFAnnotation(bounds: rect, forType: .highlight, withProperties: nil)"))
        XCTAssertTrue(overlay.contains("FachuanFilePreviewAccess.isPrivacyShielded()"))
        XCTAssertTrue(overlay.contains("Image(systemName: icon).fachuanFont(.micro).accessibilityHidden(true)"))
        XCTAssertLessThanOrEqual(
            overlay.split(whereSeparator: \.isNewline).count, 500,
            "NativePDFPreviewView+VisionOverlay.swift 不得超过 500 行硬上限"
        )
    }
}
