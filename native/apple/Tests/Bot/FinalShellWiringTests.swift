// 壳层收尾单测：LocalWordEditCoordinator 沙箱生命周期 + SafariWebExtensionHandler 原生桥接校验。
import Foundation
import XCTest

final class FinalShellWiringTests: XCTestCase {
    // MARK: - SafariWebExtensionHandler (MAC-11)

    func testSafariWebExtensionHandlerPingAndPayloadStaging() throws {
        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-safari-ext-test-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tempDir) }

        let ping = SafariWebExtensionHandler.handleIncomingMessage(
            ["type": "fachuan.capture.ping"],
            containerURL: tempDir
        )
        XCTAssertEqual(ping["ok"] as? Bool, true)
        XCTAssertEqual(ping["channel"] as? String, "safari-native")

        let validMessage: [String: Any] = [
            "type": "fachuan.capture.payload",
            "payload": [
                "canonical_url": "https://example.com/judgment/demo-001",
                "page_title": "示例网页固证标题",
                "site_name": "示例站点",
                "selected_excerpt": "示例摘录段落",
                "content_markdown": "# 示例正文\n\n这是用于单测的虚拟正文内容。",
                "status": "complete",
                "captured_at": "2026-12-28T10:00:00Z",
            ],
        ]
        let reply = SafariWebExtensionHandler.handleIncomingMessage(validMessage, containerURL: tempDir)
        XCTAssertEqual(reply["ok"] as? Bool, true)
        XCTAssertEqual(reply["staged"] as? Bool, true)
        XCTAssertEqual(reply["needsAppUpload"] as? Bool, true)
        XCTAssertNotNil(reply["captureID"] as? String)

        let stagedFiles = WebCaptureStaging.pendingFileURLs(containerURL: tempDir)
        XCTAssertEqual(stagedFiles.count, 1)
        let loaded = WebCaptureStaging.loadPayload(from: stagedFiles[0])
        XCTAssertEqual(loaded?.canonicalURL, "https://example.com/judgment/demo-001")
    }

    func testSafariWebExtensionHandlerRejectsInvalidSchemeFailClosed() throws {
        let tempDir = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-safari-ext-invalid-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: tempDir) }

        let invalidMessage: [String: Any] = [
            "type": "fachuan.capture.payload",
            "payload": [
                "canonical_url": "javascript:alert(1)",
                "page_title": "恶意链接",
                "content_markdown": "正文",
                "status": "complete",
            ],
        ]
        let reply = SafariWebExtensionHandler.handleIncomingMessage(invalidMessage, containerURL: tempDir)
        XCTAssertEqual(reply["ok"] as? Bool, false)
        XCTAssertEqual(reply["staged"] as? Bool, false)
        XCTAssertTrue(WebCaptureStaging.pendingFileURLs(containerURL: tempDir).isEmpty)
    }

    // MARK: - LocalWordEditCoordinator (MAC-10)

    func testLocalWordEditCoordinatorHelpers() {
        XCTAssertEqual(LocalWordEditCoordinator.parentDirectory(of: "01-合同/主合同.docx"), "01-合同")
        XCTAssertEqual(LocalWordEditCoordinator.parentDirectory(of: "主合同.docx"), "")
        XCTAssertEqual(
            LocalWordEditCoordinator.mimeType(for: "review.docx"),
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        )
        XCTAssertEqual(LocalWordEditCoordinator.mimeType(for: "evidence.pdf"), "application/pdf")
    }
}
