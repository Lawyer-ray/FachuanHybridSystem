import XCTest
import CoreGraphics
import CoreText
import ImageIO
import PDFKit
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-17 证据册合成与奇数页起印 + MAC-18 双屏导演纯值规划。
/// 夹具只使用虚构名称（示例甲公司 / 购销合同 / 送货单），不触碰真实案号、人名或手机号。
final class EvidenceBinderAndPresenterTests: XCTestCase {
    private final class RepairCounter: @unchecked Sendable {
        private let lock = NSLock()
        private var count = 0
        func increment() {
            lock.lock(); count += 1; lock.unlock()
        }
        var value: Int {
            lock.lock(); defer { lock.unlock() }; return count
        }
    }

    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()

    // MARK: - 夹具

    private func makePDFPage(text: String, size: CGSize = CGSize(width: 300, height: 400)) throws -> Data {
        let data = NSMutableData()
        guard let consumer = CGDataConsumer(data: data as CFMutableData) else {
            throw NSError(domain: "EvidenceBinderTests", code: 1)
        }
        var box = CGRect(origin: .zero, size: size)
        guard let context = CGContext(consumer: consumer, mediaBox: &box, nil) else {
            throw NSError(domain: "EvidenceBinderTests", code: 1)
        }
        context.beginPDFPage(nil)
        context.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 1))
        context.fill(box)
        let font = CTFontCreateWithName("PingFangSC-Regular" as CFString, 14, nil)
        let attributed = NSAttributedString(
            string: text,
            attributes: [NSAttributedString.Key(kCTFontAttributeName as String): font]
        )
        context.textPosition = CGPoint(x: 24, y: size.height - 60)
        CTLineDraw(CTLineCreateWithAttributedString(attributed), context)
        context.endPDFPage()
        context.closePDF()
        return data as Data
    }

    private func makeItem(_ title: String, pages: Int) throws -> BinderEvidenceItem {
        let pdf = try makePDFPage(text: title)
        return BinderEvidenceItem(
            title: title, purpose: "证明待证事实", source: "示例甲公司提供", isOriginal: false,
            pages: Array(repeating: .pdf(pdf, pageIndex: 0), count: pages)
        )
    }

    /// 确定性噪声 JPEG（120×160）用于真实体积分卷测试，单页远小于目标上限。
    private func makeNoiseJPEG(width: Int = 120, height: Int = 160) throws -> Data {
        var pixels = [UInt8](repeating: 255, count: width * height * 4)
        var seed: UInt32 = 0x1234ABCD
        for index in stride(from: 0, to: pixels.count, by: 4) {
            seed = seed &* 1_664_525 &+ 1_013_904_223
            pixels[index] = UInt8((seed >> 24) & 0xFF)
            pixels[index + 1] = UInt8((seed >> 16) & 0xFF)
            pixels[index + 2] = UInt8((seed >> 8) & 0xFF)
        }
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        let image: CGImage? = pixels.withUnsafeMutableBytes { raw in
            guard let context = CGContext(
                data: raw.baseAddress, width: width, height: height, bitsPerComponent: 8,
                bytesPerRow: width * 4, space: colorSpace,
                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
            ) else { return nil }
            return context.makeImage()
        }
        guard let image else { throw NSError(domain: "EvidenceBinderTests", code: 2) }
        let data = NSMutableData()
        guard let destination = CGImageDestinationCreateWithData(data as CFMutableData, "public.jpeg" as CFString, 1, nil) else {
            throw NSError(domain: "EvidenceBinderTests", code: 3)
        }
        CGImageDestinationAddImage(
            destination, image, [kCGImageDestinationLossyCompressionQuality: 0.92] as CFDictionary
        )
        guard CGImageDestinationFinalize(destination) else {
            throw NSError(domain: "EvidenceBinderTests", code: 4)
        }
        return data as Data
    }

    private func compact(_ text: String) -> String {
        text.filter { !$0.isWhitespace }
    }

    private func hasRadical(_ text: String) -> Bool {
        text.unicodeScalars.contains { (0x2E80...0x2FDF).contains($0.value) || (0x31C0...0x31EF).contains($0.value) }
    }

    // MARK: - MAC-17 纯值排版计划

    func testDuplexPlanEnsuresOddStartAndTOCPhysicalRangesMatch() {
        let plan = BinderLayoutPlan.make(
            evidencePageCounts: [3, 2, 5], tocPageCount: 1,
            config: BinderConfig(enforceOddPageStartForDuplex: true)
        )
        XCTAssertEqual(plan.totalPhysicalPages, 13)
        XCTAssertEqual(plan.coverPhysicalPage, 1)
        XCTAssertEqual(plan.tocPhysicalPages, 2...2)
        XCTAssertEqual(plan.frontMatterRange, 1...2)
        XCTAssertEqual(plan.evidenceSpans.map(\.startPhysicalPage), [3, 7, 9])
        XCTAssertEqual(plan.evidenceSpans[0].physicalPages, 3...5)
        XCTAssertEqual(plan.evidenceSpans[1].physicalPages, 7...8)
        XCTAssertEqual(plan.evidenceSpans[2].physicalPages, 9...13)
        XCTAssertEqual(plan.evidenceSpans.map(\.logicalPages), [1...3, 1...2, 1...5])
        XCTAssertEqual(plan.evidenceSpans.map(\.insertedBlankBack), [true, false, false])
        XCTAssertEqual(plan.evidenceSpans[0].blankPhysicalPage, 6)
        XCTAssertEqual(plan.insertedBlankBackCount, 1)
        XCTAssertEqual(plan.pages[0].kind, .cover)
        XCTAssertEqual(plan.pages[1].kind, .tableOfContents(pageIndex: 0, pageCount: 1))
        XCTAssertEqual(plan.pages[5].kind, .blankBack(nextEvidenceNumber: 2))
        for span in plan.evidenceSpans {
            XCTAssertEqual(span.startPhysicalPage! % 2, 1, "每份证据必须从奇数物理面（正面）起印")
            XCTAssertGreaterThan(span.startPhysicalPage!, previousEnd(plan, before: span.documentIndex))
        }
    }

    private func previousEnd(_ plan: BinderLayoutPlan, before documentIndex: Int) -> Int {
        plan.evidenceSpans.filter { $0.documentIndex < documentIndex }.compactMap { $0.physicalPages?.upperBound }.max() ?? 0
    }

    func testTwoTOCPagesInsertsBlankAfterFrontMatter() {
        let plan = BinderLayoutPlan.make(
            evidencePageCounts: [2, 2], tocPageCount: 2,
            config: BinderConfig(enforceOddPageStartForDuplex: true)
        )
        XCTAssertEqual(plan.totalPhysicalPages, 8)
        XCTAssertEqual(plan.tocPhysicalPages, 2...3)
        XCTAssertEqual(plan.blankAfterTOCPhysicalPage, 4)
        XCTAssertEqual(plan.frontMatterRange, 1...4)
        XCTAssertEqual(plan.pages[3].kind, .blankBack(nextEvidenceNumber: 1))
        XCTAssertEqual(plan.evidenceSpans.map(\.startPhysicalPage), [5, 7])
        XCTAssertEqual(plan.evidenceSpans.map(\.insertedBlankBack), [false, false])
    }

    func testDisablingOddEnforcementKeepsContinuousPages() {
        let plan = BinderLayoutPlan.make(
            evidencePageCounts: [3, 2, 5], tocPageCount: 1,
            config: BinderConfig(enforceOddPageStartForDuplex: false)
        )
        XCTAssertEqual(plan.totalPhysicalPages, 12)
        XCTAssertEqual(plan.insertedBlankBackCount, 0)
        XCTAssertEqual(plan.evidenceSpans.map(\.startPhysicalPage), [3, 6, 8])
        XCTAssertEqual(plan.evidenceSpans[0].physicalPages, 3...5)
        XCTAssertEqual(plan.evidenceSpans[1].physicalPages, 6...7)
        XCTAssertEqual(plan.evidenceSpans[2].physicalPages, 8...12)
        XCTAssertTrue(plan.pages.allSatisfy { if case .blankBack = $0.kind { return false }; return true })
    }

    func testLastOddEvidenceDoesNotGetTrailingBlank() {
        let single = BinderLayoutPlan.make(evidencePageCounts: [3], tocPageCount: 1, config: BinderConfig())
        XCTAssertEqual(single.totalPhysicalPages, 5)
        XCTAssertEqual(single.insertedBlankBackCount, 0)
        XCTAssertEqual(single.evidenceSpans[0].physicalPages, 3...5)
        XCTAssertFalse(single.evidenceSpans[0].insertedBlankBack)
        let twoOdd = BinderLayoutPlan.make(evidencePageCounts: [3, 3], tocPageCount: 1, config: BinderConfig())
        XCTAssertEqual(twoOdd.totalPhysicalPages, 9)
        XCTAssertEqual(twoOdd.evidenceSpans.map(\.startPhysicalPage), [3, 7])
        XCTAssertEqual(twoOdd.evidenceSpans[0].insertedBlankBack, true)
        XCTAssertFalse(twoOdd.evidenceSpans[1].insertedBlankBack, "最后一份奇数页不补空白")
    }

    func testEvenPageEvidenceNeverInsertsBlank() {
        let plan = BinderLayoutPlan.make(evidencePageCounts: [2, 2], tocPageCount: 1, config: BinderConfig())
        XCTAssertEqual(plan.totalPhysicalPages, 6)
        XCTAssertEqual(plan.insertedBlankBackCount, 0)
        XCTAssertEqual(plan.evidenceSpans.map(\.startPhysicalPage), [3, 5])
        XCTAssertEqual(plan.evidenceSpans.map(\.insertedBlankBack), [false, false])
    }

    func testZeroPageAndEmptyEvidenceBoundaries() throws {
        let empty = BinderLayoutPlan.make(evidencePageCounts: [], tocPageCount: 1, config: BinderConfig())
        XCTAssertTrue(empty.pages.isEmpty)
        XCTAssertEqual(empty.totalPhysicalPages, 0)
        XCTAssertNil(empty.tocPhysicalPages)
        XCTAssertTrue(empty.evidenceSpans.isEmpty)
        let withZero = BinderLayoutPlan.make(evidencePageCounts: [3, 0, 2], tocPageCount: 1, config: BinderConfig())
        XCTAssertEqual(withZero.evidenceSpans.map(\.pageCount), [3, 0, 2])
        XCTAssertNil(withZero.evidenceSpans[1].physicalPages)
        XCTAssertEqual(withZero.evidenceSpans[0].startPhysicalPage, 3)
        XCTAssertEqual(withZero.evidenceSpans[0].blankPhysicalPage, 6)
        XCTAssertEqual(withZero.evidenceSpans[2].startPhysicalPage, 7)
        XCTAssertEqual(withZero.evidenceSpans[2].physicalPages, 7...8)
        let trailingZero = BinderLayoutPlan.make(evidencePageCounts: [3, 0], tocPageCount: 1, config: BinderConfig())
        XCTAssertEqual(trailingZero.insertedBlankBackCount, 0, "末份为 0 页时不插多余空白")
        XCTAssertThrowsError(try EvidenceBinderEngine.compose(evidence: [], config: BinderConfig())) { error in
            XCTAssertEqual(error as? BinderComposeError, .noEvidence)
        }
        let zeroOnly = try EvidenceBinderEngine.compose(
            evidence: [BinderEvidenceItem(title: "空证据", pages: [])], config: BinderConfig()
        )
        XCTAssertEqual(zeroOnly.pagePlan.totalPhysicalPages, 2, "仅封皮+目录，不崩")
        XCTAssertEqual(Data(zeroOnly.mergedData.prefix(5)), Data("%PDF-".utf8))
    }

    func testStampAndBlankBackLabelRespectConfig() {
        let plan = BinderLayoutPlan.make(evidencePageCounts: [3, 2, 5], tocPageCount: 1, config: BinderConfig())
        XCTAssertEqual(plan.pages[0].stampText, "证据册 · 第 001 / 013 页")
        XCTAssertEqual(plan.pages[1].stampText, "证据目录 · 第 002 / 013 页")
        XCTAssertEqual(plan.pages[2].stampText, "证据 01 · 第 003 / 013 页")
        XCTAssertEqual(plan.pages[5].stampText, "空白背面 · 第 006 / 013 页")
        XCTAssertEqual(plan.pages[5].blankBackLabel, "[此页背面空白 · 下接证据 02]")
        let noStamp = BinderLayoutPlan.make(
            evidencePageCounts: [3, 2], tocPageCount: 1, config: BinderConfig(stampPageNumbers: false)
        )
        XCTAssertTrue(noStamp.pages.allSatisfy { $0.stampText == nil })
        XCTAssertTrue(noStamp.pages.contains { $0.blankBackLabel != nil })
        let noLabel = BinderLayoutPlan.make(
            evidencePageCounts: [3, 2], tocPageCount: 1, config: BinderConfig(insertBlankBackLabel: false)
        )
        XCTAssertTrue(noLabel.pages.contains { $0.kind == .blankBack(nextEvidenceNumber: 2) })
        XCTAssertTrue(noLabel.pages.allSatisfy { $0.blankBackLabel == nil })
    }

    // MARK: - MAC-17 真实 PDF 合成与分卷

    func testTOCRowsAndFrontMatterPDFCoverRanges() throws {
        let evidence = try [makeItem("购销合同", pages: 3), makeItem("送货单", pages: 2), makeItem("对账单", pages: 5)]
        let result = try EvidenceBinderComposer.compose(evidence: evidence, config: BinderConfig())
        let rows = BinderTOCGenerator.rows(evidence: evidence, plan: result.pagePlan)
        XCTAssertEqual(rows.map(\.physicalPageText), ["第 003–005 页", "第 007–008 页", "第 009–013 页"])
        XCTAssertEqual(rows.map(\.logicalPageText), ["逻辑 1–3 页", "逻辑 1–2 页", "逻辑 1–5 页"])
        let toc = try XCTUnwrap(PDFDocument(data: result.tocPDFData))
        XCTAssertEqual(toc.pageCount, 2, "目录 PDF 含封皮 + 目录页")
        let text = compact(toc.string ?? "")
        XCTAssertTrue(text.contains("证据册"), text)
        XCTAssertTrue(text.contains("证据目录"), text)
        XCTAssertTrue(text.contains("第003–005页"), "目录应回填物理页码：\(text)")
        XCTAssertTrue(text.contains("第009–013页"), "目录应回填末份证据物理页码：\(text)")
        XCTAssertFalse(hasRadical(text), "修复后目录不得残留康熙部首：\(text)")
    }

    func testComposeRealPDFsHeadersRepairAndBlankLabels() throws {
        let evidence = try [makeItem("购销合同", pages: 3), makeItem("送货单", pages: 2), makeItem("对账单", pages: 5)]
        let counter = RepairCounter()
        let result = try EvidenceBinderEngine.compose(
            evidence: evidence, config: BinderConfig(),
            textRepair: { data in
                counter.increment()
                return PdfTextRepair.repair(data)
            }
        )
        XCTAssertEqual(result.pagePlan.totalPhysicalPages, 13)
        XCTAssertEqual(result.pagePlan.insertedBlankBackCount, 1)
        XCTAssertEqual(Data(result.mergedData.prefix(5)), Data("%PDF-".utf8))
        XCTAssertGreaterThan(result.mergedData.count, 1_000)
        let merged = try XCTUnwrap(PDFDocument(data: result.mergedData))
        XCTAssertEqual(merged.pageCount, 13)
        let allText = compact(merged.string ?? "")
        XCTAssertTrue(allText.contains("证据01") && allText.contains("第003/013页"), "页码烙印缺失：\(allText)")
        XCTAssertTrue(allText.contains("此页背面空白"), "空白背面提示缺失：\(allText)")
        XCTAssertTrue(allText.contains("下接证据02"), "空白背面下接提示缺失：\(allText)")
        XCTAssertFalse(hasRadical(allText), "修复后不得残留部首：\(allText)")
        XCTAssertGreaterThan(counter.value, 0, "必须实际调用 PdfTextRepair.repair")
    }

    func testSizeSplitterRangesAndNeverSplitsSinglePage() {
        let ranges = BinderSizeSplitter.splitRanges(
            pageByteEstimates: [400, 400, 400, 400, 400], targetMaxBytes: 900
        )
        XCTAssertEqual(ranges, [0...1, 2...3, 4...4])
        for range in ranges {
            XCTAssertLessThan(range.count * 400, 900)
        }
        let oversized = BinderSizeSplitter.splitRanges(pageByteEstimates: [2000, 100, 100], targetMaxBytes: 900)
        XCTAssertEqual(oversized, [0...0, 1...2])
        XCTAssertTrue(BinderSizeSplitter.splitRanges(pageByteEstimates: [], targetMaxBytes: 900).isEmpty)
    }

    func testComposeSplitsVolumesStrictlyBelowTargetWithFileNameProvider() throws {
        let jpeg = try makeNoiseJPEG()
        let item = BinderEvidenceItem(
            title: "现场照片", purpose: "证明现场情况", source: "示例甲公司拍摄", isOriginal: true,
            pages: Array(repeating: BinderPage.image(jpeg), count: 8)
        )
        let config = BinderConfig(
            enforceOddPageStartForDuplex: true, stampPageNumbers: true,
            targetMaxBytes: 256 * 1024, insertBlankBackLabel: true
        )
        let result = try EvidenceBinderEngine.compose(
            evidence: [item], config: config,
            fileNameProvider: { volume, range in
                "示例案件_证据册_第\(volume)卷(P\(String(format: "%03d", range.lowerBound))-P\(String(format: "%03d", range.upperBound))).pdf"
            },
            textRepair: { PdfTextRepair.repair($0) }
        )
        XCTAssertEqual(result.pagePlan.totalPhysicalPages, 10)
        XCTAssertGreaterThanOrEqual(result.splitVolumes.count, 2)
        var expectedStart = 1
        for volume in result.splitVolumes {
            XCTAssertLessThan(volume.data.count, config.targetMaxBytes, "单卷必须严格小于上限")
            XCTAssertEqual(volume.physicalPageRange.lowerBound, expectedStart)
            expectedStart = volume.physicalPageRange.upperBound + 1
            XCTAssertEqual(Data(volume.data.prefix(5)), Data("%PDF-".utf8))
            XCTAssertTrue(volume.fileName.hasPrefix("示例案件_证据册_第\(volume.volumeNumber)卷("))
            let document = try XCTUnwrap(PDFDocument(data: volume.data))
            XCTAssertEqual(document.pageCount, volume.pageCount)
        }
        XCTAssertEqual(expectedStart, result.pagePlan.totalPhysicalPages + 1)
    }

    func testImageNormalizerEXIFOrientationAndDeskewSize() throws {
        XCTAssertEqual(
            BinderImageNormalizer.orientedSize(for: CGSize(width: 40, height: 20), exifOrientation: .up),
            CGSize(width: 40, height: 20)
        )
        XCTAssertEqual(
            BinderImageNormalizer.orientedSize(for: CGSize(width: 40, height: 20), exifOrientation: .right),
            CGSize(width: 20, height: 40)
        )
        let rotated = BinderImageNormalizer.orientedSize(
            for: CGSize(width: 40, height: 20), exifOrientation: .up, deskewDegrees: 90
        )
        XCTAssertEqual(rotated.width, 20, accuracy: 0.01)
        XCTAssertEqual(rotated.height, 40, accuracy: 0.01)
        let colorSpace = CGColorSpaceCreateDeviceRGB()
        let context = try XCTUnwrap(CGContext(
            data: nil, width: 4, height: 2, bitsPerComponent: 8, bytesPerRow: 0,
            space: colorSpace, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
        ))
        context.setFillColor(CGColor(red: 1, green: 0, blue: 0, alpha: 1))
        context.fill(CGRect(x: 0, y: 0, width: 4, height: 2))
        let source = try XCTUnwrap(context.makeImage())
        let oriented = try BinderImageNormalizer.normalizedCGImage(
            source, orientation: .right, deskewDegrees: 0, enhanceDocumentContrast: false
        )
        XCTAssertEqual(oriented.width, 2)
        XCTAssertEqual(oriented.height, 4)
        let enhanced = try BinderImageNormalizer.normalizedCGImage(
            source, orientation: .up, deskewDegrees: 1.5, enhanceDocumentContrast: true
        )
        XCTAssertGreaterThan(enhanced.width, 4)
        XCTAssertGreaterThan(enhanced.height, 2)
    }

    // MARK: - MAC-18 双屏导演纯值规划

    func testPlannerTopologyDualScreenAndSingleScreenPreview() {
        let main = PresenterScreenDescriptor(displayID: 1, frame: CGRect(x: 0, y: 0, width: 1512, height: 982), isMain: true)
        let external = PresenterScreenDescriptor(displayID: 2, frame: CGRect(x: 1512, y: 0, width: 1920, height: 1080), isMain: false)
        let third = PresenterScreenDescriptor(displayID: 3, frame: CGRect(x: 3432, y: 0, width: 1920, height: 1080), isMain: false)
        XCTAssertEqual(
            CourtroomPresenterPlanner.mode(for: [main, external]),
            .externalFullScreen(targetDisplayID: 2, mainDisplayID: 1)
        )
        XCTAssertTrue(CourtroomPresenterPlanner.canEnableDualScreen([main, external]))
        XCTAssertEqual(CourtroomPresenterPlanner.targetDisplayID(preferred: 3, screens: [main, external, third]), 3)
        XCTAssertEqual(CourtroomPresenterPlanner.stageFrame(for: external, screens: [main, external]), external.frame)
        XCTAssertEqual(CourtroomPresenterPlanner.mode(for: [main]), .singleScreenPreview(displayID: 1))
        XCTAssertFalse(CourtroomPresenterPlanner.canEnableDualScreen([main]))
        let preview = CourtroomPresenterPlanner.stageFrame(for: main, screens: [main])
        XCTAssertLessThan(preview.width, main.frame.width)
        XCTAssertGreaterThan(preview.width, 0)
        XCTAssertEqual(CourtroomPresenterPlanner.mode(for: []), .unavailable)
        XCTAssertNil(CourtroomPresenterPlanner.targetDisplayID(preferred: nil, screens: []))
    }

    func testPlannerDisconnectOrdersOutAndPrivacyShield() {
        XCTAssertEqual(
            CourtroomPresenterPlanner.disconnectAction(activeTargetDisplayID: 2, onlineDisplayIDs: [1, 2]),
            .keepStage
        )
        XCTAssertEqual(
            CourtroomPresenterPlanner.disconnectAction(activeTargetDisplayID: 2, onlineDisplayIDs: [1]),
            .orderOutAndDestroyStage
        )
        XCTAssertEqual(
            CourtroomPresenterPlanner.disconnectAction(activeTargetDisplayID: nil, onlineDisplayIDs: [1]),
            .keepStage
        )
        XCTAssertTrue(CourtroomPresenterPlanner.shouldOrderOutStage(activeTargetDisplayID: 2, onlineDisplayIDs: [1], privacyShielded: false))
        XCTAssertFalse(CourtroomPresenterPlanner.shouldOrderOutStage(activeTargetDisplayID: 2, onlineDisplayIDs: [1, 2], privacyShielded: false))
        XCTAssertTrue(CourtroomPresenterPlanner.shouldOrderOutStage(activeTargetDisplayID: 2, onlineDisplayIDs: [1, 2], privacyShielded: true))
    }

    func testPlannerReconnectDefaultsToBlackoutStandby() {
        let reconnected = CourtroomPresenterPlanner.stateAfterReconnect()
        XCTAssertEqual(reconnected.currentSlide, .blank)
        XCTAssertTrue(reconnected.isBlank)
        XCTAssertEqual(reconnected.standbyTitle, "投屏待机确认页")
        XCTAssertTrue(PresenterStageState().isBlank)
        XCTAssertTrue(CourtroomPresenterPlanner.initialState(privacyShielded: false).isBlank)
        XCTAssertTrue(CourtroomPresenterPlanner.initialState(privacyShielded: true).isBlank)
        let evidenceState = PresenterStageState(
            currentSlide: .evidence(page: 2, spotlightRect: CGRect(x: 0.1, y: 0.1, width: 0.3, height: 0.2))
        )
        XCTAssertFalse(evidenceState.isBlank)
    }

    func testPlannerClampsSpotlightRectAndConstants() {
        XCTAssertEqual(CourtroomPresenterPlanner.spotlightDimOpacity, 0.55, accuracy: 0.0001)
        XCTAssertEqual(CourtroomPresenterPlanner.spotlightZoomScale, 1.8, accuracy: 0.0001)
        let unit = CGRect(x: 0, y: 0, width: 1, height: 1)
        let clamped = CourtroomPresenterPlanner.clampedSpotlightRect(
            CGRect(x: -0.2, y: 0.2, width: 0.4, height: 0.4), within: unit
        )
        XCTAssertEqual(clamped?.origin.x ?? -1, 0, accuracy: 0.0001)
        XCTAssertEqual(clamped?.origin.y ?? -1, 0.2, accuracy: 0.0001)
        XCTAssertEqual(clamped?.width ?? -1, 0.2, accuracy: 0.0001)
        XCTAssertEqual(clamped?.height ?? -1, 0.4, accuracy: 0.0001)
        let right = CourtroomPresenterPlanner.clampedSpotlightRect(
            CGRect(x: 0.5, y: 0.5, width: 1, height: 1), within: unit
        )
        XCTAssertEqual(right ?? .zero, CGRect(x: 0.5, y: 0.5, width: 0.5, height: 0.5))
        XCTAssertNil(CourtroomPresenterPlanner.clampedSpotlightRect(CGRect(x: 2, y: 2, width: 0.5, height: 0.5), within: unit))
        XCTAssertNil(CourtroomPresenterPlanner.clampedSpotlightRect(CGRect(x: 0.2, y: 0.2, width: 0.001, height: 0.001), within: unit))
        let inverted = CourtroomPresenterPlanner.clampedSpotlightRect(
            CGRect(x: 0.6, y: 0.6, width: -0.4, height: -0.4), within: unit
        )
        XCTAssertEqual(inverted?.origin.x ?? -1, 0.2, accuracy: 0.0001)
        XCTAssertEqual(inverted?.width ?? -1, 0.4, accuracy: 0.0001)
        let page = CGRect(x: 0, y: 0, width: 595, height: 842)
        let pointRect = CourtroomPresenterPlanner.clampedSpotlightRect(
            CGRect(x: -10, y: 400, width: 100, height: 100), within: page
        )
        XCTAssertEqual(pointRect?.origin.x ?? -1, 0, accuracy: 0.0001)
        XCTAssertEqual(pointRect?.width ?? -1, 90, accuracy: 0.0001)
    }

    // MARK: - 隐私锁源码契约

    func testPresenterStageWindowHoldsOnlyStageStateAndOrdersOutInSameRunLoop() throws {
        let controller = try String(
            contentsOf: Self.appleRoot.appendingPathComponent("Apps/macOS/CourtroomPresenterController.swift"),
            encoding: .utf8
        )
        let start = try XCTUnwrap(controller.range(of: "final class PresenterStageWindow"))
        let end = try XCTUnwrap(controller.range(of: "// MARK: - 外屏三类白名单视图"))
        let stageBlock = String(controller[start.lowerBound..<end.lowerBound])
        XCTAssertTrue(stageBlock.contains("PresenterStageState"))
        XCTAssertFalse(stageBlock.contains("AppModel"))
        XCTAssertFalse(stageBlock.contains("CopilotStore"))
        XCTAssertTrue(controller.contains("NSApplication.didChangeScreenParametersNotification"))
        XCTAssertTrue(controller.contains("window.orderOut(nil)"))
        XCTAssertTrue(controller.contains("window.close()"))
        XCTAssertTrue(controller.contains("func privacyShieldChanged(isShielded: Bool)"))
        let workshop = try String(
            contentsOf: Self.appleRoot.appendingPathComponent("FachuanKit/Sources/FachuanKitUI/EvidenceBinderWorkshopView.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(workshop.contains("PdfTextRepair.repair"), "UI 合成路径必须调用 PdfTextRepair.repair")
    }
}
