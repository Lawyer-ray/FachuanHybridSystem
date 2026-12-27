import Foundation
import UniformTypeIdentifiers
import XCTest
@testable import FachuanKit

/// MAC-12：跨平台 ShareItemExtractor + App Group 分流 + macOS 扩展 entitlement 源码守卫。
final class ShareItemExtractorTests: XCTestCase {
    private static let pdfMime = "application/pdf"
    private static let docxMime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    // MARK: - 文件提取

    func testExtractsPDFAndSanitizesDirtySuggestedFilename() async {
        let provider = NSItemProvider()
        provider.suggestedName = "../evil.pdf"
        let data = Data("%PDF-1.4 sample".utf8)
        provider.registerDataRepresentation(forTypeIdentifier: UTType.pdf.identifier, visibility: .all) { completion in
            // 部分 SDK 将 completion 标注为 @MainActor：统一回主 actor 调用（跨 SDK 兼容）。
            Task { @MainActor in completion(data, nil) }
            return nil
        }

        let payload = await ShareItemExtractor.extract(from: [provider])
        XCTAssertEqual(payload.files.count, 1)
        XCTAssertEqual(payload.files.first?.filename, "evil.pdf")
        XCTAssertEqual(payload.files.first?.mime, Self.pdfMime)
        XCTAssertEqual(payload.files.first?.data, data)
        XCTAssertTrue(payload.rejected.isEmpty)
    }

    func testRejectsFileOver50MBLimit() async {
        XCTAssertEqual(ShareItemExtractor.maxBytes, 50 * 1024 * 1024)
        XCTAssertNil(ShareItemExtractor.sizeRejection(byteCount: ShareItemExtractor.maxBytes, filename: "示例甲公司.pdf"))
        XCTAssertEqual(
            ShareItemExtractor.sizeRejection(byteCount: ShareItemExtractor.maxBytes + 1, filename: "示例甲公司.pdf"),
            "示例甲公司.pdf：超过 50MB"
        )

        let oversize = Data(count: ShareItemExtractor.maxBytes + 1)
        let provider = NSItemProvider()
        provider.suggestedName = "示例甲公司.pdf"
        provider.registerDataRepresentation(forTypeIdentifier: UTType.pdf.identifier, visibility: .all) { completion in
            Task { @MainActor in completion(oversize, nil) }
            return nil
        }
        let payload = await ShareItemExtractor.extract(from: [provider])
        XCTAssertTrue(payload.files.isEmpty)
        XCTAssertEqual(payload.rejected, ["示例甲公司.pdf：超过 50MB"])
    }

    func testExtensionWhitelistAndDocxSupport() async throws {
        for ext in ["pdf", "docx", "doc", "png", "jpg", "jpeg", "tif", "tiff", "txt"] {
            XCTAssertTrue(ShareItemExtractor.allowedExtensions.contains(ext), "缺少白名单扩展名：\(ext)")
        }
        XCTAssertFalse(ShareItemExtractor.allowedExtensions.contains("exe"))
        XCTAssertEqual(
            ShareItemExtractor.validate(data: Data("MZ".utf8), filename: "恶意.exe"),
            .rejected("恶意.exe：不支持的格式")
        )
        XCTAssertEqual(
            ShareItemExtractor.validate(data: Data(), filename: "空文件.pdf"),
            .rejected("空文件.pdf：无法读取或超过 50MB")
        )

        let docxType = try XCTUnwrap(UTType(filenameExtension: "docx"))
        let docxData = Data("PK-docx-sample".utf8)
        let provider = NSItemProvider()
        provider.suggestedName = "示例甲公司起诉状"
        provider.registerDataRepresentation(
            forTypeIdentifier: docxType.identifier,
            visibility: .all
        ) { completion in
            Task { @MainActor in completion(docxData, nil) }
            return nil
        }
        let payload = await ShareItemExtractor.extract(from: [provider])
        XCTAssertEqual(payload.files.count, 1)
        XCTAssertEqual(payload.files.first?.filename, "示例甲公司起诉状.docx")
        XCTAssertEqual(payload.files.first?.mime, Self.docxMime)
        XCTAssertEqual(
            ShareItemExtractor.normalizedFilename(suggestedName: nil, defaultExtension: "png", fallbackSeed: 7),
            "shared-7.png"
        )
    }

    // MARK: - 文本 / 链接 / 空输入

    func testExtractsPlainTextAndWebURL() async {
        let textProvider = NSItemProvider(object: NSString(string: "   示例甲公司的条款文本   "))
        let urlString = "https://example.com/terms"
        let urlProvider = NSItemProvider(object: NSURL(string: urlString)!)

        let payload = await ShareItemExtractor.extract(from: [textProvider, urlProvider])
        XCTAssertEqual(payload.text, "示例甲公司的条款文本")
        XCTAssertEqual(payload.urls.map(\.absoluteString), [urlString])
        XCTAssertTrue(payload.files.isEmpty)
        XCTAssertEqual(payload.mergedText, "示例甲公司的条款文本\n\(urlString)")
    }

    func testEmptyInputReturnsSafeEmptyPayload() async {
        let empty = await ShareItemExtractor.extract(from: [] as [NSItemProvider])
        XCTAssertEqual(empty, ShareExtractedPayload())
        XCTAssertNil(empty.mergedText)
        XCTAssertTrue(empty.rejected.isEmpty)

        let untyped = NSItemProvider()
        let untypedPayload = await ShareItemExtractor.extract(from: [untyped])
        XCTAssertEqual(untypedPayload, ShareExtractedPayload())
    }

    // MARK: - App Group 分流与批次 ID

    func testEffectiveSuiteNameRoutingAndBatchIDValidation() {
        XCTAssertEqual(AppGroupHandoff.suiteName, "group.top.xlaw.fachuan")
        XCTAssertTrue(AppGroupHandoff.isValidBatchID("batch-01"))
        XCTAssertFalse(AppGroupHandoff.isValidBatchID("../escape"))
        XCTAssertFalse(AppGroupHandoff.isValidBatchID("a/b"))
        XCTAssertFalse(AppGroupHandoff.isValidBatchID(""))
        XCTAssertFalse(AppGroupHandoff.isValidBatchID(String(repeating: "a", count: 65)))

        #if os(macOS)
        XCTAssertEqual(
            AppGroupHandoff.effectiveSuiteName(infoPlistValue: "ABCDE12345.top.xlaw.fachuan"),
            "ABCDE12345.top.xlaw.fachuan"
        )
        XCTAssertNil(AppGroupHandoff.effectiveSuiteName(infoPlistValue: nil))
        XCTAssertNil(AppGroupHandoff.effectiveSuiteName(infoPlistValue: "   "))
        XCTAssertNil(AppGroupHandoff.effectiveSuiteName(infoPlistValue: "group.top.xlaw.fachuan"))
        XCTAssertNil(AppGroupHandoff.effectiveSuiteName(infoPlistValue: "ABCDE12345.top.xlaw.fachuan/evil"))
        let bundleValue = Bundle.main.object(
            forInfoDictionaryKey: AppGroupHandoff.appGroupIdentifierInfoPlistKey
        ) as? String
        XCTAssertEqual(AppGroupHandoff.effectiveSuiteName, AppGroupHandoff.effectiveSuiteName(infoPlistValue: bundleValue))
        #else
        XCTAssertEqual(AppGroupHandoff.effectiveSuiteName(infoPlistValue: nil), AppGroupHandoff.suiteName)
        XCTAssertEqual(AppGroupHandoff.effectiveSuiteName, AppGroupHandoff.suiteName)
        #endif
    }

    func testStageBatchRoundTripsDestinationSelection() throws {
        let container = URL.temporaryDirectory.appending(
            path: "fachuan-share-destination-\(UUID().uuidString)",
            directoryHint: .isDirectory
        )
        try FileManager.default.createDirectory(at: container, withIntermediateDirectories: true)
        addTeardownBlock { try? FileManager.default.removeItem(at: container) }

        let batchID = try AppGroupHandoff.stageBatch(
            text: "示例甲公司分享文本",
            attachments: [],
            destination: .courtSmsMaterial,
            containerURL: container
        )
        let loaded = try XCTUnwrap(AppGroupHandoff.consumeBatch(batchID: batchID, containerURL: container))
        XCTAssertEqual(loaded.destination, .courtSmsMaterial)
        XCTAssertEqual(loaded.text, "示例甲公司分享文本")
        XCTAssertNil(AppGroupHandoff.consumeBatch(batchID: batchID, containerURL: container))

        let defaultID = try AppGroupHandoff.stageBatch(text: "默认落点", attachments: [], containerURL: container)
        let defaultLoaded = try XCTUnwrap(AppGroupHandoff.consumeBatch(batchID: defaultID, containerURL: container))
        XCTAssertNil(defaultLoaded.destination)
    }

    // MARK: - macOS 扩展配置源码守卫

    func testMacExtensionEntitlementsAndInfoPlistGuards() throws {
        let appleRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // FachuanKitTests
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // FachuanKit
            .deletingLastPathComponent() // apple

        let shareEntitlements = try String(
            contentsOf: appleRoot.appendingPathComponent("Apps/MacShareExtension/FachuanMacShare.entitlements"),
            encoding: .utf8
        )
        let quickEntitlements = try String(
            contentsOf: appleRoot.appendingPathComponent("Apps/MacQuickAction/FachuanMacQuickAction.entitlements"),
            encoding: .utf8
        )
        for text in [shareEntitlements, quickEntitlements] {
            XCTAssertTrue(text.contains("<string>$(TeamIdentifierPrefix)top.xlaw.fachuan</string>"))
            XCTAssertTrue(text.contains("<key>com.apple.security.app-sandbox</key>"))
            XCTAssertFalse(text.contains("group."))
        }

        let shareInfo = try String(
            contentsOf: appleRoot.appendingPathComponent("Apps/MacShareExtension/Info.plist"),
            encoding: .utf8
        )
        let quickInfo = try String(
            contentsOf: appleRoot.appendingPathComponent("Apps/MacQuickAction/Info.plist"),
            encoding: .utf8
        )
        for text in [shareInfo, quickInfo] {
            XCTAssertTrue(text.contains("<key>FachuanAppGroupIdentifier</key>"))
            XCTAssertTrue(text.contains("<string>$(TeamIdentifierPrefix)top.xlaw.fachuan</string>"))
            XCTAssertFalse(text.contains("group."))
        }
        XCTAssertTrue(shareInfo.contains("<string>com.apple.share-services</string>"))
        XCTAssertTrue(shareInfo.contains("$(PRODUCT_MODULE_NAME).MacShareViewController"))
        XCTAssertTrue(quickInfo.contains("<string>com.apple.services</string>"))
        XCTAssertTrue(quickInfo.contains("$(PRODUCT_MODULE_NAME).MacQuickActionViewController"))
    }
}
