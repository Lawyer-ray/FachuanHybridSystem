import XCTest
@testable import FachuanKit

@MainActor
final class RecordingDraftStorage: DraftStorage {
    var files: [AccountNamespace: Data] = [:]
    var reads: [AccountNamespace] = []
    var writes: [AccountNamespace] = []
    var locked = false
    var full = false

    func read(for account: AccountNamespace) throws -> Data? {
        reads.append(account)
        if locked { throw CocoaError(.fileReadNoPermission) }
        return files[account]
    }

    func write(_ data: Data, for account: AccountNamespace) throws {
        writes.append(account)
        if full { throw CocoaError(.fileWriteOutOfSpace) }
        files[account] = data
    }
}

@MainActor
final class StateDraftBookTests: XCTestCase {
    private func namespace(_ url: String = "https://h1.test/api/v1", user: Int? = 1, tenant: String? = nil) -> AccountNamespace {
        AccountNamespace(apiURL: URL(string: url)!, userID: user, tenantID: tenant)
    }

    func testR02DeploymentIdentityUsesOriginPathStableUserAndTenant() async {
        let h1 = namespace()
        XCTAssertEqual(h1, namespace("https://H1.TEST:443/api/v1/"))
        XCTAssertEqual(namespace("http://h1.test:80/"), namespace("http://h1.test"))
        for other in [namespace("http://h1.test/api/v1"), namespace("https://h1.test:9443/api/v1"),
                      namespace("https://h1.test/other/api/v1"), namespace("https://h2.test/api/v1"),
                      namespace("https://h1.test/api/v1//"), namespace("https://h1.test/api//v1"),
                      namespace(user: 2), namespace(tenant: "other")] {
            XCTAssertNotEqual(h1, other)
        }
        XCTAssertEqual(h1.identifier.count, 64)
        XCTAssertFalse(h1.identifier.contains("h1"))
        XCTAssertNotEqual(namespace(user: nil), namespace(user: nil))
        let storage = RecordingDraftStorage()
        for transient in [namespace(user: nil), namespace(user: 0), namespace("https://h1.test/api?site=2")] {
            let book = DraftBook(account: transient, storage: storage)
            XCTAssertTrue(book.memoryOnly)
            book.edit(book.owner) { $0.text = "临时问句" }
            book.invalidate()
            XCTAssertTrue(book.current.isEmpty)
        }
        XCTAssertTrue(storage.reads.isEmpty)
        XCTAssertTrue(storage.writes.isEmpty)
    }

    func testR02EmptyBackgroundDraftStillHasItsOwnLocalDestination() async throws {
        let storage = RecordingDraftStorage(), account = namespace()
        let book = DraftBook(account: account, storage: storage)
        let key = book.current.key
        book.edit(book.owner) { $0.sendMode = .background }
        book.select(.local(UUID()), scope: .chat)
        XCTAssertEqual(book.localDrafts.map(\.key), [key])
        book.invalidate()
        let reopened = DraftBook(account: account, storage: storage)
        let saved = try XCTUnwrap(reopened.localDrafts.first)
        XCTAssertEqual(saved.key, key)
        XCTAssertTrue(saved.isEmpty)
        XCTAssertEqual(saved.sendMode, .background)
    }

    func testR02CannotOverwriteUnreadableCorruptOrForeignArchive() async throws {
        let storage = RecordingDraftStorage()
        let account = namespace()
        let original = DraftBook(account: account, storage: storage)
        original.edit(original.owner) { $0.text = "应保留的档案" }
        original.invalidate()
        let data = try XCTUnwrap(storage.files[account])
        for (owner, bytes, locked) in [(account, data, true), (namespace(user: 2), data, false),
                                       (account, Data([0xff]), false)] {
            storage.files[owner] = bytes
            storage.locked = locked
            let book = DraftBook(account: owner, storage: storage)
            XCTAssertTrue(book.memoryOnly)
            XCTAssertNil(book.lastKey)
            XCTAssertTrue(book.localDrafts.isEmpty)
            book.edit(book.owner) { $0.text = "仅本次可用" }
            book.flush()
            XCTAssertEqual(book.current.text, "仅本次可用")
            book.invalidate()
            XCTAssertEqual(storage.files[owner], bytes)
        }
        XCTAssertEqual(storage.writes, [account])
    }

    func testR02FailedWriteKeepsMemoryAndCanFlushAfterProtectionRecovers() async {
        let storage = RecordingDraftStorage()
        let account = namespace()
        storage.full = true
        let book = DraftBook(account: account, storage: storage)
        let owner = book.owner
        book.edit(owner) { $0.text = "留在本机" }
        book.flush()
        XCTAssertTrue(book.memoryOnly)
        XCTAssertEqual(book.current.text, "留在本机")
        XCTAssertNil(storage.files[account])
        storage.full = false
        book.flush()
        XCTAssertFalse(book.memoryOnly)
        book.invalidate()
        let next = DraftBook(account: account, storage: storage)
        next.select(owner.selection.key.destination, scope: .chat)
        XCTAssertEqual(next.current.text, "留在本机")
        XCTAssertNotEqual(next.owner, owner)
        next.edit(owner) { $0.text = "迟到的编辑" }
        XCTAssertEqual(next.current.text, "留在本机")
    }

    func testR02UnacknowledgedSnapshotSurvivesRelaunchWithoutBinaryAndCannotOverwriteNewDraft() async throws {
        let storage = RecordingDraftStorage()
        let account = namespace()
        let book = DraftBook(account: account, storage: storage)
        book.select(.session("A"), scope: .chat)
        let bytes = Data("模拟本地附件原文".utf8)
        book.edit(book.owner) {
            $0.text = "原稿"
            $0.attachments = [DraftAttachment(OutgoingAttachment(filename: "附件.txt", mime: "text/plain", data: bytes))]
        }
        let intent = SendIntent(owner: book.owner, revision: book.current.revision, mode: .message, targetRun: nil)
        let snapshot = SendSnapshot(intent: intent, draft: book.current, scope: .chat, agents: [])
        book.stage(snapshot)
        XCTAssertTrue(book.recoverable.isEmpty)
        book.edit(book.owner) { $0.text = "下一稿" }
        book.invalidate()
        let raw = try XCTUnwrap(storage.files[account])
        XCTAssertNil(raw.range(of: bytes))
        XCTAssertNil(raw.range(of: bytes.base64EncodedData()))
        let next = DraftBook(account: account, storage: storage)
        next.select(.session("A"), scope: .chat)
        XCTAssertEqual(next.recoverable.map(\.id), [snapshot.id])
        XCTAssertEqual(next.recoverable.first?.idempotencyKey, snapshot.idempotencyKey)
        next.recover(snapshot.id)
        XCTAssertEqual(next.current.text, "下一稿")
        next.edit(next.owner) { $0.text = "" }
        next.recover(snapshot.id)
        XCTAssertEqual(next.current.text, "原稿")
        XCTAssertTrue(next.recoverable.isEmpty)
        let file = try XCTUnwrap(next.current.attachments.first)
        XCTAssertTrue(file.needsReselection)
        XCTAssertEqual(file.size, bytes.count)
        XCTAssertEqual(file.filename, "附件.txt")
    }
}
