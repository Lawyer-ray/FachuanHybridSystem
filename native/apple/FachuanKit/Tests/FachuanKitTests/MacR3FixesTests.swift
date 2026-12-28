import CryptoKit
import Foundation
import XCTest
@testable import FachuanKit

/// macOS R3 真机深测（ROUND3.md）平台侧可修项回归：
/// - R3-002（P2 视觉）：`WebConfigurationErrorView` / `StartupConfigurationErrorView` 必须自带不透明整页底，
///   否则叠在恒为 opacity 1 的 Bot 层上文字糊成一团；
/// - R3-001（P2 诊断）：`DraftBook` 的 `draft_archive_open_failed` / `draft_archive_write_failed` 日志
///   类别以 `.public` 输出，且 `failureKind` 能把 AES-GCM 鉴权失败映射成稳定枚举名 `crypto_auth`
///   （不含路径/正文/`localizedDescription`）。
@MainActor
final class MacR3FixesTests: XCTestCase {
    /// `.../FachuanKit/Tests/FachuanKitTests/MacR3FixesTests.swift` → `.../native/apple`
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func body(of text: String, from startMarker: String, to endMarker: String) throws -> String {
        let start = try XCTUnwrap(text.range(of: startMarker), "找不到起点：\(startMarker)")
        let tail = text[start.upperBound...]
        let end = try XCTUnwrap(tail.range(of: endMarker), "找不到终点：\(endMarker)")
        return String(tail[..<end.lowerBound])
    }

    private func nonCommentLines(_ text: String) -> String {
        text.split(separator: "\n", omittingEmptySubsequences: false)
            .filter { !$0.trimmingCharacters(in: .whitespaces).hasPrefix("//") }
            .joined(separator: "\n")
    }

    // MARK: - R3-002：错误页必须不透明铺满

    func testWebConfigurationErrorViewPaintsOpaqueBackground() throws {
        let app = try source("Apps/Shared/FachuanApp.swift")
        let block = try body(of: app, from: "private struct WebConfigurationErrorView: View {",
                             to: "private struct StartupConfigurationErrorView: View {")
        XCTAssertTrue(
            block.contains(".frame(maxWidth: .infinity, maxHeight: .infinity)"),
            "WebConfigurationErrorView 必须铺满整页（否则只包住 ContentUnavailableView 内容尺寸）"
        )
        XCTAssertTrue(
            block.contains(".background(FachuanColor.background.ignoresSafeArea())"),
            "WebConfigurationErrorView 必须有不透明底：Bot 层恒为 opacity 1，透明会与底层对话正文叠字（R3-002）"
        )
        let chained = block.contains(".background(FachuanColor.background.ignoresSafeArea())")
            && block.range(of: ".frame(maxWidth: .infinity, maxHeight: .infinity)")!.lowerBound
                < block.range(of: ".background(FachuanColor.background.ignoresSafeArea())")!.lowerBound
        XCTAssertTrue(chained, "先铺满 frame 再叠不透明 background，保证底色覆盖整个 Web 区域")
    }

    func testStartupConfigurationErrorViewPaintsOpaqueBackground() throws {
        let app = try source("Apps/Shared/FachuanApp.swift")
        let block = try body(of: app, from: "private struct StartupConfigurationErrorView: View {",
                             to: "#if os(macOS)\nextension AppModel {")
        XCTAssertTrue(
            block.contains(".frame(maxWidth: .infinity, maxHeight: .infinity)"),
            "StartupConfigurationErrorView 必须铺满整页"
        )
        XCTAssertTrue(
            block.contains(".background(FachuanColor.background.ignoresSafeArea())"),
            "StartupConfigurationErrorView 同属 fail-closed 错误页，必须不透明（与 R3-002 同修）"
        )
    }

    // MARK: - R3-001：失败类别可诊断且脱敏

    func testFailureKindMapsCryptoAuthenticationFailureToStableEnumName() throws {
        let sealingKey = SymmetricKey(size: .bits128)
        let otherKey = SymmetricKey(size: .bits128)
        let account = Data("acct-fixture".utf8)
        let box = try AES.GCM.seal(Data("draft-fixture".utf8), using: sealingKey, authenticating: account)
        let combined = try XCTUnwrap(box.combined)
        XCTAssertThrowsError(
            try AES.GCM.open(AES.GCM.SealedBox(combined: combined), using: otherKey, authenticating: account)
        ) { error in
            // 密钥不配套 = R3-001 真机触发态：必须映射到稳定枚举名，而不是笼统 other。
            XCTAssertEqual(DraftBook.failureKind(error), "crypto_auth")
        }
        // 畸形密文（非鉴权失败）走 crypto_other，仍是稳定枚举名。
        XCTAssertThrowsError(
            try AES.GCM.open(AES.GCM.SealedBox(combined: Data([0x01, 0x02, 0x03])), using: sealingKey, authenticating: account)
        ) { error in
            XCTAssertEqual(DraftBook.failureKind(error), "crypto_other")
        }
    }

    func testFailureKindKeepsExistingClassifications() {
        XCTAssertEqual(DraftBook.failureKind(KeychainStoreError.unexpectedStatus(-34018)), "keychain_-34018")
        XCTAssertEqual(DraftBook.failureKind(KeychainStoreError.encodingFailed), "encoding")
        XCTAssertEqual(DraftBook.failureKind(CocoaError(.fileReadNoPermission)), "cocoa_257")
        XCTAssertEqual(DraftBook.failureKind(NSError(domain: "fixture.unknown", code: 7)), "other")
        // 任何分类都不含空格/路径分隔符，是可直接 grep 的稳定枚举名。
        for error: Error in [
            KeychainStoreError.unexpectedStatus(errSecItemNotFound),
            KeychainStoreError.encodingFailed,
            CocoaError(.fileReadCorruptFile),
            NSError(domain: "fixture.unknown", code: 1),
        ] {
            let kind = DraftBook.failureKind(error)
            XCTAssertFalse(kind.contains("/"), "failureKind 不得带路径：\(kind)")
            XCTAssertFalse(kind.contains(" "), "failureKind 应是稳定枚举名：\(kind)")
        }
    }

    func testDraftArchiveFailureLogsArePublicAndNeverIncludeLocalizedDescription() throws {
        let draftBook = try source("FachuanKit/Sources/FachuanKit/DraftBook.swift")
        let openLine = try XCTUnwrap(
            draftBook.split(separator: "\n").first { $0.contains("draft_archive_open_failed") }.map(String.init),
            "找不到 draft_archive_open_failed 日志行"
        )
        let writeLine = try XCTUnwrap(
            draftBook.split(separator: "\n").first { $0.contains("draft_archive_write_failed") }.map(String.init),
            "找不到 draft_archive_write_failed 日志行"
        )
        XCTAssertTrue(openLine.contains("privacy: .public)"), "R3-001：open 失败类别必须以 .public 落日志，否则系统日志只显示 <private>")
        XCTAssertTrue(writeLine.contains("privacy: .public)"), "write 失败类别同样以 .public 落日志")
        XCTAssertFalse(openLine.contains("privacy: .private"), "不得退回 .private 诊断盲区")
        XCTAssertFalse(writeLine.contains("privacy: .private"), "不得退回 .private 诊断盲区")

        let failureKind = try body(of: draftBook, from: "static func failureKind(_ error: Error) -> String {",
                                   to: "func invalidate()")
        let code = nonCommentLines(failureKind)
        XCTAssertFalse(code.contains("localizedDescription"), "failureKind 不许读 localizedDescription（可能带路径）")
        XCTAssertTrue(code.contains("crypto_auth"), "failureKind 应区分 AES-GCM 鉴权失败（crypto_auth）")
        XCTAssertTrue(code.contains("crypto_other"), "failureKind 应给其它 CryptoKitError 稳定名（crypto_other）")
    }

    func testDraftBookCryptoAuthFailureDegradesToMemoryOnlyAndKeepsArchive() async throws {
        let storage = CryptoFailingDraftStorage()
        let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 1)
        let book = DraftBook(account: account, storage: storage)
        XCTAssertTrue(book.memoryOnly, "读取抛 AES 鉴权失败时必须降级 memoryOnly，不能覆盖原档")
        book.edit(book.owner) { $0.text = "仅本次可用" }
        book.flush()
        XCTAssertEqual(book.current.text, "仅本次可用")
        XCTAssertTrue(storage.writes.isEmpty, "降级后不得写回原存储")
        book.invalidate()
    }
}

@MainActor
private final class CryptoFailingDraftStorage: DraftStorage {
    var writes: [AccountNamespace] = []
    func read(for account: AccountNamespace) throws -> Data? {
        throw CryptoKitError.authenticationFailure
    }
    func write(_ data: Data, for account: AccountNamespace) throws {
        writes.append(account)
    }
}
