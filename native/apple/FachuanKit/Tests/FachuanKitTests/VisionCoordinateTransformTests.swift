import CoreGraphics
import CryptoKit
import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

private let sampleCropBox = CGRect(x: 50, y: 70, width: 600, height: 800)

private func persistentAccount(_ userID: Int) -> AccountNamespace {
    AccountNamespace(apiURL: URL(string: "https://vision.test/api/v1")!, userID: userID)
}

private func makeTempDirectory(_ label: String) -> URL {
    URL.temporaryDirectory.appending(path: "fachuan-vision-\(label)-\(UUID().uuidString)", directoryHint: .isDirectory)
}

private func samplePage(
    pageIndex: Int,
    docSHA256: String,
    text: String = "示例甲公司在七日内支付货款"
) -> RecognizedPageIndex {
    RecognizedPageIndex(
        docSHA256: docSHA256,
        pageIndex: pageIndex,
        fullText: text,
        spans: [RecognizedTextSpan(
            text: text,
            normalizedRect: CGRect(x: 0.1, y: 0.2, width: 0.7, height: 0.08),
            confidence: 0.92
        )]
    )
}

private final class ProviderCallCounter: @unchecked Sendable {
    private let lock = NSLock()
    private var count = 0
    func bump() { lock.lock(); count += 1; lock.unlock() }
    var value: Int { lock.lock(); defer { lock.unlock() }; return count }
}

private actor ConcurrencyProbe {
    private var active = 0
    private var peak = 0
    private var pages: [Int] = []
    func begin(_ pageIndex: Int) { active += 1; peak = max(peak, active); pages.append(pageIndex) }
    func end() { active -= 1 }
    var peakConcurrent: Int { peak }
    var startedPages: [Int] { pages }
}

final class VisionCoordinateTransformTests: XCTestCase {
    private func assertRect(
        _ actual: CGRect,
        _ expected: CGRect,
        label: String = "",
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertEqual(actual.origin.x, expected.origin.x, accuracy: 0.5, "origin.x \(label)", file: file, line: line)
        XCTAssertEqual(actual.origin.y, expected.origin.y, accuracy: 0.5, "origin.y \(label)", file: file, line: line)
        XCTAssertEqual(actual.size.width, expected.size.width, accuracy: 0.5, "width \(label)", file: file, line: line)
        XCTAssertEqual(actual.size.height, expected.size.height, accuracy: 0.5, "height \(label)", file: file, line: line)
    }

    @MainActor
    private func waitUntil(
        timeout: Duration = .seconds(5),
        condition: @escaping @MainActor () async -> Bool
    ) async throws {
        let deadline = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= deadline { XCTFail("等待条件超时"); return }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    // MARK: - 1. rotation 0/90/180/270（含非零 cropBox.origin）

    func testRotation0Through270MapNormalizedRectIntoUnrotatedPageCoordinates() {
        let rect = CGRect(x: 0.25, y: 0.5, width: 0.5, height: 0.25)
        let cases: [(rotation: Int, expected: CGRect, displaySize: CGSize)] = [
            (0, CGRect(x: 200, y: 470, width: 300, height: 200), CGSize(width: 600, height: 800)),
            (90, CGRect(x: 200, y: 270, width: 150, height: 400), CGSize(width: 800, height: 600)),
            (180, CGRect(x: 200, y: 270, width: 300, height: 200), CGSize(width: 600, height: 800)),
            (270, CGRect(x: 350, y: 270, width: 150, height: 400), CGSize(width: 800, height: 600)),
        ]
        for item in cases {
            let viaCropBox = VisionCoordinateTransform.pdfRect(
                forNormalizedRect: rect, cropBox: sampleCropBox, rotation: item.rotation
            )
            assertRect(viaCropBox, item.expected, label: "rotation \(item.rotation)")

            let geometry = VisionCoordinateTransform.PageGeometry(cropBox: sampleCropBox, rotation: item.rotation)
            XCTAssertEqual(geometry.displaySize, item.displaySize)
            assertRect(
                VisionCoordinateTransform.pdfRect(forNormalizedRect: rect, geometry: geometry),
                item.expected, label: "geometry \(item.rotation)"
            )
            let viaBounds = VisionCoordinateTransform.pdfRect(
                forNormalizedRect: rect,
                pageBounds: CGRect(origin: .zero, size: item.displaySize),
                rotation: item.rotation,
                cropBoxOrigin: sampleCropBox.origin
            )
            assertRect(viaBounds, item.expected, label: "pageBounds \(item.rotation)")
        }

        // cropBox.origin 偏移：平移原点只平移结果原点，不改尺寸
        let zeroOrigin = VisionCoordinateTransform.pdfRect(
            forNormalizedRect: rect, cropBox: CGRect(origin: .zero, size: sampleCropBox.size), rotation: 0
        )
        assertRect(zeroOrigin, CGRect(x: 150, y: 400, width: 300, height: 200), label: "zero origin")
        let shifted = VisionCoordinateTransform.pdfRect(forNormalizedRect: rect, cropBox: sampleCropBox, rotation: 0)
        XCTAssertEqual(shifted.origin.x - zeroOrigin.origin.x, 50, accuracy: 0.001)
        XCTAssertEqual(shifted.origin.y - zeroOrigin.origin.y, 70, accuracy: 0.001)
    }

    // MARK: - 2. 归一化边界 (0,0)/(1,1)/中心

    func testBoundaryCornersAndCenterAcrossAllRotations() {
        let bottomLeft = CGRect(x: 0, y: 0, width: 0.1, height: 0.1)
        let topRight = CGRect(x: 0.9, y: 0.9, width: 0.1, height: 0.1)
        let center = CGRect(x: 0.45, y: 0.45, width: 0.1, height: 0.1)
        let bottomLeftExpected: [Int: CGRect] = [
            0: CGRect(x: 50, y: 70, width: 60, height: 80),
            90: CGRect(x: 590, y: 70, width: 60, height: 80),
            180: CGRect(x: 590, y: 790, width: 60, height: 80),
            270: CGRect(x: 50, y: 790, width: 60, height: 80),
        ]
        let topRightExpected: [Int: CGRect] = [
            0: CGRect(x: 590, y: 790, width: 60, height: 80),
            90: CGRect(x: 50, y: 790, width: 60, height: 80),
            180: CGRect(x: 50, y: 70, width: 60, height: 80),
            270: CGRect(x: 590, y: 70, width: 60, height: 80),
        ]
        for rotation in [0, 90, 180, 270] {
            assertRect(
                VisionCoordinateTransform.pdfRect(forNormalizedRect: bottomLeft, cropBox: sampleCropBox, rotation: rotation),
                bottomLeftExpected[rotation]!, label: "bottomLeft \(rotation)"
            )
            assertRect(
                VisionCoordinateTransform.pdfRect(forNormalizedRect: topRight, cropBox: sampleCropBox, rotation: rotation),
                topRightExpected[rotation]!, label: "topRight \(rotation)"
            )
            assertRect(
                VisionCoordinateTransform.pdfRect(forNormalizedRect: center, cropBox: sampleCropBox, rotation: rotation),
                CGRect(x: 320, y: 430, width: 60, height: 80), label: "center \(rotation)"
            )
        }
    }

    // MARK: - 3. 角度清洗、空/越界框与叠加层屏幕坐标（Y 翻转）

    func testRotationSanitizationBoundaryGuardsAndScreenRect() {
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(0), 0)
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(90), 90)
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(180), 180)
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(270), 270)
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(360), 0)
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(450), 90)
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(-90), 270)
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(-270), 90)
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(45), 0)
        XCTAssertEqual(VisionCoordinateTransform.normalizedRotation(-45), 0)

        XCTAssertEqual(VisionCoordinateTransform.pdfRect(forNormalizedRect: .zero, cropBox: sampleCropBox, rotation: 0), .zero)
        let outside = CGRect(x: 1.2, y: 0.2, width: 0.3, height: 0.3)
        XCTAssertEqual(VisionCoordinateTransform.pdfRect(forNormalizedRect: outside, cropBox: sampleCropBox, rotation: 90), .zero)
        let zeroSize = CGRect(x: 0.3, y: 0.3, width: 0, height: 0.2)
        XCTAssertEqual(VisionCoordinateTransform.pdfRect(forNormalizedRect: zeroSize, cropBox: sampleCropBox, rotation: 180), .zero)
        let clipped = VisionCoordinateTransform.pdfRect(
            forNormalizedRect: CGRect(x: 0.9, y: 0.9, width: 0.5, height: 0.5), cropBox: sampleCropBox, rotation: 0
        )
        assertRect(clipped, CGRect(x: 590, y: 790, width: 60, height: 80), label: "clipped")

        let frame = CGRect(x: 10, y: 20, width: 200, height: 400)
        assertRect(
            VisionCoordinateTransform.screenRect(
                forNormalizedRect: CGRect(x: 0.25, y: 0.5, width: 0.5, height: 0.25), inDisplayedPageFrame: frame
            ),
            CGRect(x: 60, y: 120, width: 100, height: 100), label: "screen rect"
        )
        assertRect(
            VisionCoordinateTransform.screenRect(
                forNormalizedRect: CGRect(x: 0, y: 0, width: 0.1, height: 0.1), inDisplayedPageFrame: frame
            ),
            CGRect(x: 10, y: 380, width: 20, height: 40), label: "screen bottom-left"
        )
        XCTAssertEqual(VisionCoordinateTransform.screenRect(forNormalizedRect: .zero, inDisplayedPageFrame: frame), .zero)
    }

    // MARK: - 4. Codable 与空 spans

    func testRecognizedSpanAndPageIndexCodableRoundTrip() throws {
        let spans = [
            RecognizedTextSpan(text: "示例甲公司在七日内支付", normalizedRect: CGRect(x: 0.125, y: 0.25, width: 0.5, height: 0.0625), confidence: 0.93),
            RecognizedTextSpan(text: "Payment within 30 days", normalizedRect: CGRect(x: 0.1, y: 0.1, width: 0.2, height: 0.05), confidence: 0.5),
        ]
        let page = RecognizedPageIndex(docSHA256: "abc123", pageIndex: 4, fullText: spans.map(\.text).joined(separator: "\n"), spans: spans)
        let decoded = try JSONDecoder().decode(RecognizedPageIndex.self, from: JSONEncoder().encode(page))
        XCTAssertEqual(decoded, page)
        XCTAssertEqual(decoded.spans.count, 2)
        XCTAssertEqual(decoded.spans[0].normalizedRect, spans[0].normalizedRect)
        XCTAssertEqual(decoded.spans[1].confidence, 0.5, accuracy: 0.0001)
        XCTAssertEqual(decoded.docSHA256, "abc123")
        XCTAssertEqual(decoded.pageIndex, 4)

        let empty = RecognizedPageIndex(docSHA256: "empty", pageIndex: 0, fullText: "", spans: [])
        let emptyDecoded = try JSONDecoder().decode(RecognizedPageIndex.self, from: JSONEncoder().encode(empty))
        XCTAssertEqual(emptyDecoded, empty)
        XCTAssertTrue(emptyDecoded.isEmpty)
    }

    // MARK: - 5. 缓存：加密往返、AAD 隔离、LRU、密钥生命周期

    func testVisionOCRPageCacheRoundTripEncryptsDiskPayloadAndRejectsWrongKey() async throws {
        let dir = makeTempDirectory("roundtrip")
        defer { try? FileManager.default.removeItem(at: dir) }
        let key = SymmetricKey(size: .bits256)
        let account = persistentAccount(101)
        let store = VisionOCRPageCache(directory: dir, maxPages: 10) { _, _ in key }
        let page = samplePage(pageIndex: 2, docSHA256: "doc-a")

        await store.save(page, for: account)
        let loaded = await store.load(docSHA256: "doc-a", pageIndex: 2, for: account)
        XCTAssertEqual(loaded, page)

        // 磁盘任何文件都不得出现识别正文（真 AES-GCM 落盘）
        let files = try FileManager.default.contentsOfDirectory(at: dir, includingPropertiesForKeys: nil)
        XCTAssertFalse(files.isEmpty)
        for file in files {
            let raw = String(decoding: try Data(contentsOf: file), as: UTF8.self)
            XCTAssertFalse(raw.contains("示例甲公司"), "\(file.lastPathComponent) 泄露明文")
            XCTAssertFalse(raw.contains("七日内支付货款"), "\(file.lastPathComponent) 泄露明文")
        }

        // 错误密钥被 AES-GCM 认证拒绝；不同页 / 不同文档键互不串
        let wrongStore = VisionOCRPageCache(directory: dir, maxPages: 10) { _, _ in SymmetricKey(size: .bits256) }
        let wrongLoaded = await wrongStore.load(docSHA256: "doc-a", pageIndex: 2, for: account)
        let otherPage = await store.load(docSHA256: "doc-a", pageIndex: 3, for: account)
        let otherDoc = await store.load(docSHA256: "doc-b", pageIndex: 2, for: account)
        XCTAssertNil(wrongLoaded)
        XCTAssertNil(otherPage)
        XCTAssertNil(otherDoc)
    }

    func testVisionOCRPageCacheAADBindsAccount() async throws {
        let dir = makeTempDirectory("aad")
        defer { try? FileManager.default.removeItem(at: dir) }
        let sharedKey = SymmetricKey(size: .bits256)
        let accountA = persistentAccount(201)
        let accountB = persistentAccount(202)
        let store = VisionOCRPageCache(directory: dir, maxPages: 10) { _, _ in sharedKey }
        let page = samplePage(pageIndex: 0, docSHA256: "doc-x")

        await store.save(page, for: accountA)
        let fromB = await store.load(docSHA256: "doc-x", pageIndex: 0, for: accountB)
        XCTAssertNil(fromB)

        // 同钥匙 + 跨账号复制密文库：AAD 不同 → 认证失败读不出
        let fileA = dir.appending(path: "\(accountA.identifier).sqlite")
        let fileB = dir.appending(path: "\(accountB.identifier).sqlite")
        for suffix in ["", "-wal", "-shm"] {
            let source = URL(fileURLWithPath: fileA.path + suffix)
            if FileManager.default.fileExists(atPath: source.path) {
                try FileManager.default.copyItem(at: source, to: URL(fileURLWithPath: fileB.path + suffix))
            }
        }
        let fromSwapped = await store.load(docSHA256: "doc-x", pageIndex: 0, for: accountB)
        let stillA = await store.load(docSHA256: "doc-x", pageIndex: 0, for: accountA)
        XCTAssertNil(fromSwapped, "跨账号复制的密文必须被 AAD 拒绝")
        XCTAssertEqual(stillA, page)

        let cacheKey = VisionOCRPageCache.cacheKey(docSHA256: "doc-x", pageIndex: 0)
        let aadA = VisionOCRPageCache.aad(for: accountA, cacheKey: cacheKey)
        let aadB = VisionOCRPageCache.aad(for: accountB, cacheKey: cacheKey)
        XCTAssertNotEqual(aadA, aadB)
        let sealed = try AES.GCM.seal(Data("示例甲公司".utf8), using: sharedKey, authenticating: aadA)
        let combined = try XCTUnwrap(sealed.combined)
        XCTAssertThrowsError(try AES.GCM.open(try AES.GCM.SealedBox(combined: combined), using: sharedKey, authenticating: aadB))
    }

    func testVisionOCRPageCacheLRUEvictsLeastRecentlyUsedWithLoadRefresh() async throws {
        let dir = makeTempDirectory("lru")
        defer { try? FileManager.default.removeItem(at: dir) }
        let key = SymmetricKey(size: .bits256)
        let account = persistentAccount(301)
        let store = VisionOCRPageCache(directory: dir, maxPages: 3) { _, _ in key }

        for page in 0..<3 {
            await store.save(samplePage(pageIndex: page, docSHA256: "doc-lru"), for: account)
        }
        // load 命中刷新第 0 页时间戳（真 LRU 而非 FIFO）
        let touched = await store.load(docSHA256: "doc-lru", pageIndex: 0, for: account)
        XCTAssertEqual(touched?.pageIndex, 0)
        await store.save(samplePage(pageIndex: 3, docSHA256: "doc-lru"), for: account)

        let evicted = await store.load(docSHA256: "doc-lru", pageIndex: 1, for: account)
        let kept0 = await store.load(docSHA256: "doc-lru", pageIndex: 0, for: account)
        let kept2 = await store.load(docSHA256: "doc-lru", pageIndex: 2, for: account)
        let kept3 = await store.load(docSHA256: "doc-lru", pageIndex: 3, for: account)
        XCTAssertNil(evicted, "最久未使用的第 1 页必须被淘汰")
        XCTAssertEqual(kept0?.pageIndex, 0, "load 命中刷新过的第 0 页必须保留")
        XCTAssertEqual(kept2?.pageIndex, 2)
        XCTAssertEqual(kept3?.pageIndex, 3)
    }

    func testVisionOCRPageCacheClearEvictKeyAndDestroyKeyLifecycle() async throws {
        let dir = makeTempDirectory("lifecycle")
        defer { try? FileManager.default.removeItem(at: dir) }
        let key = SymmetricKey(size: .bits256)
        let account = persistentAccount(401)
        let counter = ProviderCallCounter()
        let store = VisionOCRPageCache(directory: dir, maxPages: 10) { _, _ in counter.bump(); return key }
        let page = samplePage(pageIndex: 1, docSHA256: "doc-life")
        await store.save(page, for: account)
        XCTAssertEqual(counter.value, 1, "首次写入取一次密钥")
        let loaded = await store.load(docSHA256: "doc-life", pageIndex: 1, for: account)
        XCTAssertEqual(loaded, page)
        XCTAssertEqual(counter.value, 1, "未驱逐前命中内存密钥")

        // 屏锁：只擦内存密钥；磁盘密文仍在，解锁后重取密钥可读回
        await store.evictKey(for: account)
        let reloaded = await store.load(docSHA256: "doc-life", pageIndex: 1, for: account)
        XCTAssertEqual(counter.value, 2, "驱逐后必须重新取密钥")
        XCTAssertEqual(reloaded, page, "evictKey 不得丢磁盘密文")

        // clear 只清 OCR 行，库文件与密钥保留
        await store.clear(for: account)
        let cleared = await store.load(docSHA256: "doc-life", pageIndex: 1, for: account)
        XCTAssertNil(cleared)
        let dbFile = dir.appending(path: "\(account.identifier).sqlite")
        XCTAssertTrue(FileManager.default.fileExists(atPath: dbFile.path))

        // 退登 destroyKey：物理删密文库 + 擦内存密钥
        await store.save(page, for: account)
        let beforeDestroy = await store.load(docSHA256: "doc-life", pageIndex: 1, for: account)
        XCTAssertEqual(beforeDestroy, page)
        await store.destroyKey(for: account)
        XCTAssertFalse(FileManager.default.fileExists(atPath: dbFile.path))
        let afterDestroy = await store.load(docSHA256: "doc-life", pageIndex: 1, for: account)
        XCTAssertNil(afterDestroy)
    }

    // MARK: - 6. 检索 / 模型 / 调度 / 识别器纯逻辑

    func testThumbnailSizeAndSchedulePlannerPriority() {
        let portrait = PDFVisionRecognizer.thumbnailSize(for: CGSize(width: 595, height: 842))
        XCTAssertEqual(portrait.height, 2400, accuracy: 0.5)
        XCTAssertEqual(portrait.width, 1696, accuracy: 1.5)
        XCTAssertEqual(portrait.width / portrait.height, 595 / 842, accuracy: 0.002)
        let landscape = PDFVisionRecognizer.thumbnailSize(for: CGSize(width: 842, height: 595))
        XCTAssertEqual(landscape.width, 1800, accuracy: 0.5)
        XCTAssertEqual(landscape.height, 1272, accuracy: 1.5)
        XCTAssertEqual(landscape.width / landscape.height, 842 / 595, accuracy: 0.002)
        XCTAssertEqual(PDFVisionRecognizer.thumbnailSize(for: .zero), .zero)

        let plan = PDFVisionSchedulePlanner.immediatePlan(visiblePage: 5, anchorPage: 7, pageCount: 10, radius: 2)
        XCTAssertEqual(plan.map { $0.page }, [5, 7, 4, 6, 3])
        XCTAssertEqual(plan.map { $0.priority }, [.visible, .anchor, .prewarm, .prewarm, .prewarm])
        XCTAssertEqual(PDFVisionSchedulePlanner.prewarmPages(around: 0, pageCount: 3, radius: 2), [1, 2])
        XCTAssertEqual(PDFVisionSchedulePlanner.prewarmPages(around: 2, pageCount: 3, radius: 2), [1, 0])

        // 锚点与预热重叠：去重并保留更高优先级（anchor）
        let overlap = PDFVisionSchedulePlanner.immediatePlan(visiblePage: 5, anchorPage: 6, pageCount: 10, radius: 2)
        XCTAssertEqual(overlap.map { $0.page }, [5, 6, 4, 3, 7])
        XCTAssertEqual(overlap.first(where: { $0.page == 6 })?.priority, .anchor)

        let search = PDFVisionSchedulePlanner.searchPlan(pageCount: 6, completed: [0, 2, 5])
        XCTAssertEqual(search.map { $0.page }, [1, 3, 4])
        XCTAssertTrue(search.allSatisfy { $0.priority == .background })
    }

    func testVisionSearchEngineMatchesSpansCrossSpanAndEmptyPages() {
        let empty = RecognizedPageIndex(docSHA256: "doc-empty", pageIndex: 0, fullText: "", spans: [])
        XCTAssertTrue(empty.isEmpty)
        XCTAssertTrue(PDFVisionSearchEngine.highlights(in: [0: empty], query: "货款").isEmpty)
        XCTAssertTrue(PDFVisionSearchEngine.highlights(in: [0: empty], query: "   ").isEmpty)

        let page0 = RecognizedPageIndex(
            docSHA256: "doc-search",
            pageIndex: 0,
            fullText: "示例甲公司在七日内支付\n货款给示例乙公司\nPayment within 30 days",
            spans: [
                RecognizedTextSpan(text: "示例甲公司在七日内支付", normalizedRect: CGRect(x: 0.1, y: 0.8, width: 0.6, height: 0.05), confidence: 0.9),
                RecognizedTextSpan(text: "货款给示例乙公司", normalizedRect: CGRect(x: 0.1, y: 0.7, width: 0.5, height: 0.05), confidence: 0.85),
                RecognizedTextSpan(text: "Payment within 30 days", normalizedRect: CGRect(x: 0.1, y: 0.6, width: 0.5, height: 0.05), confidence: 0.9),
            ]
        )
        let page1 = RecognizedPageIndex(
            docSHA256: "doc-search",
            pageIndex: 1,
            fullText: "签约日期：二〇二六年一月一日",
            spans: [
                RecognizedTextSpan(text: "签约日期：二〇二六年一月一日", normalizedRect: CGRect(x: 0.2, y: 0.5, width: 0.4, height: 0.04), confidence: 0.8)
            ]
        )
        let pages = [0: page0, 1: page1]
        let geometry = VisionCoordinateTransform.PageGeometry(cropBox: sampleCropBox, rotation: 0)

        // 跨 span（跨行）节选：覆盖到的两个 span 各返回一个框，并带出 PDF 坐标
        let crossSpan = PDFVisionSearchEngine.highlights(in: pages, query: "七日内支付 货款", geometries: [0: geometry])
        XCTAssertEqual(crossSpan.map(\.id), ["0:0", "0:1"])
        XCTAssertEqual(crossSpan[0].pdfRect.origin.x, 50 + 0.1 * 600, accuracy: 0.5)
        XCTAssertEqual(crossSpan[0].pdfRect.origin.y, 70 + 0.8 * 800, accuracy: 0.5)
        XCTAssertEqual(crossSpan[0].pdfRect.width, 0.6 * 600, accuracy: 0.5)
        XCTAssertEqual(crossSpan[0].pdfRect.height, 0.05 * 800, accuracy: 0.5)

        // 大小写不敏感 + 去空白
        let english = PDFVisionSearchEngine.highlights(in: pages, query: "payment WITHIN 30days")
        XCTAssertEqual(english.map(\.id), ["0:2"])
        XCTAssertEqual(english.first?.pdfRect, CGRect.zero, "未传几何时 pdfRect 为 .zero，不影响 normalizedRect")

        // 跨页按页升序
        let dated = PDFVisionSearchEngine.highlights(in: pages, query: "二〇二六年一月一日")
        XCTAssertEqual(dated.map(\.id), ["1:0"])
    }

    @MainActor
    func testVisionOverlayModelFindsMatchesAndWrapsNavigation() {
        let model = PDFVisionOverlayModel()
        model.reset(docSHA256: "doc-model", pageCount: 2)
        let page0 = samplePage(pageIndex: 0, docSHA256: "doc-model", text: "示例甲公司七日内支付货款，示例乙公司收款。")
        let page1 = samplePage(pageIndex: 1, docSHA256: "doc-model", text: "签约日期：二〇二六年一月一日")
        model.ingest(page0)

        model.setQuery("示例")
        XCTAssertEqual(model.matchCount, 1)
        XCTAssertEqual(model.activeHighlight?.id, "0:0")
        XCTAssertEqual(model.scannedPageCount, 1)
        model.nextMatch()
        XCTAssertEqual(model.activeHighlight?.id, "0:0", "单条命中时 next 折返自身")
        model.previousMatch()
        XCTAssertEqual(model.activeHighlight?.id, "0:0")

        model.setQuery("")
        XCTAssertEqual(model.matchCount, 0)
        XCTAssertNil(model.activeHighlight)

        model.setQuery("二〇二六年")
        XCTAssertEqual(model.matchCount, 0)
        model.beginBackgroundScan()
        XCTAssertTrue(model.isSearching)
        model.ingest(page1)
        XCTAssertEqual(model.matchCount, 1)
        XCTAssertEqual(model.activeHighlight?.id, "1:0")
        XCTAssertEqual(model.highlights(onPage: 1).count, 1)
        XCTAssertNil(model.activeHighlightID(onPage: 0))
        model.markScanFinished()
        XCTAssertFalse(model.isSearching)
    }

    @MainActor
    func testVisionCoordinatorCapsConcurrencyAndCompletesPrewarmAndScan() async throws {
        let probe = ConcurrencyProbe()
        let recognizer: PDFVisionCoordinator.PageRecognizer = { _, docSHA256, pageIndex in
            await probe.begin(pageIndex)
            do {
                try await Task.sleep(for: .milliseconds(40))
            } catch {
                await probe.end()
                throw CancellationError()
            }
            await probe.end()
            return RecognizedPageIndex(
                docSHA256: docSHA256,
                pageIndex: pageIndex,
                fullText: "第\(pageIndex)页 示例条款",
                spans: [RecognizedTextSpan(
                    text: "第\(pageIndex)页 示例条款",
                    normalizedRect: CGRect(x: 0.1, y: 0.1, width: 0.5, height: 0.1),
                    confidence: 0.9
                )]
            )
        }
        let coordinator = PDFVisionCoordinator(maxConcurrentPages: 2, recognize: recognizer)
        await coordinator.begin(docSHA256: "doc-concurrency", pdfData: Data(), pageCount: 10, onPage: { _ in })
        await coordinator.setVisiblePage(5)

        try await waitUntil { await coordinator.completedPageIndexes.count == 5 }
        let completed = await coordinator.completedPageIndexes
        XCTAssertEqual(completed, Set([3, 4, 5, 6, 7]))
        let peak = await probe.peakConcurrent
        XCTAssertLessThanOrEqual(peak, 2, "并发不得超过 maxConcurrentPages = 2")
        XCTAssertEqual(peak, 2, "两页应真正并发而非串行")
        let started = await probe.startedPages
        XCTAssertEqual(Set(started), Set([3, 4, 5, 6, 7]), "可视页 + 前后 2 页预热全部启动")

        await coordinator.scanRemainingPages()
        try await waitUntil { await coordinator.completedPageIndexes.count == 10 }
        let allCompleted = await coordinator.completedPageIndexes
        XCTAssertEqual(allCompleted, Set(0..<10))
        let peakAfterScan = await probe.peakConcurrent
        XCTAssertLessThanOrEqual(peakAfterScan, 2)
        let idle = await coordinator.isIdle
        XCTAssertTrue(idle)
    }
}
