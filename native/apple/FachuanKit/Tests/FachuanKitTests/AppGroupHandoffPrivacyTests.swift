import Foundation
import XCTest
@testable import FachuanKit

/// C-13：App Group 分享暂存 `SharedInbox` 隐私加固回归。
/// - 目录（inbox / 批次目录）与全部暂存文件（附件原件 + manifest）均标记 `isExcludedFromBackup`
///   （不随 iCloud / iTunes 备份外流）；
/// - 目录 `0700`、文件 `0600`（不再受 umask 影响放宽到 0644）；
/// - `purgeAll` 清空全部未消费批次（退登/换号清理），`purgeExpired` 仍只清过期批次。
final class AppGroupHandoffPrivacyTests: XCTestCase {
    private func makeContainer() throws -> URL {
        let dir = URL.temporaryDirectory.appending(
            path: "fachuan-handoff-privacy-\(UUID().uuidString)",
            directoryHint: .isDirectory
        )
        try FileManager.default.createDirectory(
            at: dir,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o755]
        )
        addTeardownBlock { try? FileManager.default.removeItem(at: dir) }
        return dir
    }

    private func permissions(_ url: URL) throws -> Int {
        let attrs = try FileManager.default.attributesOfItem(atPath: url.path)
        return (attrs[.posixPermissions] as? NSNumber)?.intValue ?? -1
    }

    private func isExcludedFromBackup(_ url: URL) throws -> Bool {
        try url.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup == true
    }

    func testStageBatchExcludesBackupAndRestrictsPermissions() throws {
        let container = try makeContainer()
        let pdf = OutgoingAttachment(
            filename: "合同.pdf",
            mime: "application/pdf",
            data: Data("%PDF-1.4 demo".utf8)
        )
        let batchID = try AppGroupHandoff.stageBatch(
            text: "虚构分享条款文本",
            attachments: [pdf],
            containerURL: container
        )

        let inbox = container.appending(path: AppGroupHandoff.inboxFolderName, directoryHint: .isDirectory)
        let batchDir = inbox.appending(path: batchID, directoryHint: .isDirectory)
        let manifest = batchDir.appending(path: "manifest.json")
        let manifestData = try Data(contentsOf: manifest)
        let decoded = try JSONDecoder.iso8601.decode(
            AppGroupHandoff.SharedBatchManifest.self,
            from: manifestData
        )
        XCTAssertEqual(decoded.files.count, 1)
        let attachmentURL = batchDir.appending(path: try XCTUnwrap(decoded.files.first?.storedName))

        for directory in [inbox, batchDir] {
            XCTAssertEqual(try permissions(directory), 0o700, "目录必须 0700：\(directory.lastPathComponent)")
            XCTAssertTrue(try isExcludedFromBackup(directory), "目录必须排除备份：\(directory.lastPathComponent)")
        }
        for file in [manifest, attachmentURL] {
            XCTAssertEqual(try permissions(file), 0o600, "文件必须 0600：\(file.lastPathComponent)")
            XCTAssertTrue(try isExcludedFromBackup(file), "文件必须排除备份：\(file.lastPathComponent)")
        }
    }

    func testStageBatchHardensPreExistingWideInboxDirectory() throws {
        let container = try makeContainer()
        let inbox = container.appending(path: AppGroupHandoff.inboxFolderName, directoryHint: .isDirectory)
        try FileManager.default.createDirectory(
            at: inbox,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o755]
        )
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: inbox.path)

        _ = try AppGroupHandoff.stageBatch(text: "仅文本", attachments: [], containerURL: container)
        XCTAssertEqual(try permissions(inbox), 0o700, "已存在的宽权限 inbox 目录也必须被收紧")
        XCTAssertTrue(try isExcludedFromBackup(inbox))
    }

    func testPurgeAllRemovesEveryUnconsumedBatch() throws {
        let container = try makeContainer()
        let first = try AppGroupHandoff.stageBatch(text: "第一批", attachments: [], containerURL: container)
        let second = try AppGroupHandoff.stageBatch(text: "第二批", attachments: [], containerURL: container)
        let inbox = container.appending(path: AppGroupHandoff.inboxFolderName, directoryHint: .isDirectory)
        AppGroupHandoff.purgeAll(containerURL: container)
        let remaining = try FileManager.default.contentsOfDirectory(atPath: inbox.path)
        XCTAssertTrue(remaining.isEmpty, "purgeAll 必须清空全部未消费批次，残留：\(remaining)")
        XCTAssertNil(AppGroupHandoff.consumeBatch(batchID: first, containerURL: container))
        XCTAssertNil(AppGroupHandoff.consumeBatch(batchID: second, containerURL: container))
        // 清空后仍可继续写入新批次
        _ = try AppGroupHandoff.stageBatch(text: "清空后新批次", attachments: [], containerURL: container)
    }

    func testPurgeExpiredKeepsFreshBatchesAndMarksInboxExcluded() throws {
        let container = try makeContainer()
        let fresh = try AppGroupHandoff.stageBatch(text: "新的", attachments: [], containerURL: container)
        let stale = try AppGroupHandoff.stageBatch(text: "旧的", attachments: [], containerURL: container)
        let inbox = container.appending(path: AppGroupHandoff.inboxFolderName, directoryHint: .isDirectory)
        let staleDir = inbox.appending(path: stale, directoryHint: .isDirectory)
        let old = Date().addingTimeInterval(-2 * 86_400)
        try FileManager.default.setAttributes([.modificationDate: old], ofItemAtPath: staleDir.path)

        AppGroupHandoff.purgeExpired(containerURL: container)
        XCTAssertFalse(FileManager.default.fileExists(atPath: staleDir.path), "过期批次必须删除")
        XCTAssertTrue(
            FileManager.default.fileExists(atPath: inbox.appending(path: fresh, directoryHint: .isDirectory).path),
            "新鲜批次必须保留"
        )
        XCTAssertTrue(try isExcludedFromBackup(inbox))
    }
}

private extension JSONDecoder {
    static var iso8601: JSONDecoder {
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        return decoder
    }
}
