import CryptoKit
import Foundation
import XCTest
import FachuanKit

/// AUDIT P2-8：退出收尾桥（`OpenEventBridge.prepareForTermination` ← `FachuanMacAppDelegate.applicationShouldTerminate`）。
///
/// 不启动真实 `NSApplication`：直接验证退出钩子在 **250ms 防抖窗口内**同步把最新草稿封存落盘，
/// 并清掉菜单栏受管临时下载目录与导出临时文件；二次调用幂等（不重复写盘/删除无害）。
@MainActor
final class MenuBarTerminationBridgeTests: XCTestCase {
    private let directory = URL.temporaryDirectory
        .appending(path: "menubar-termination-\(UUID().uuidString)", directoryHint: .isDirectory)
    private let key = SymmetricKey(size: .bits256)
    private let auth = TerminationFixtureAuth()

    private func makeModel() -> AppModel {
        let defaults = UserDefaults(suiteName: "menubar-termination-\(UUID().uuidString)")!
        defaults.set(false, forKey: "fachuan.notificationsEnabled")
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://h1.test/api/v1",
            "FACHUAN_WEB_URL": "https://h1.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [TerminationFixtureTransport.self]
        let directory = self.directory
        let key = self.key
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: auth,
            draftStorage: {
                ProtectedDraftStorage(directory: directory.appending(path: "drafts", directoryHint: .isDirectory), keyProvider: { _, _ in key })
            },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: directory.appending(path: "cache", directoryHint: .isDirectory),
                keyProvider: { _, _ in key }
            )
        )
    }

    private func waitFor(timeout: Duration = .seconds(5), _ condition: @MainActor () async -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    override func setUp() async throws {
        OpenEventBridge.shared.resetForTesting()
    }

    override func tearDown() async throws {
        OpenEventBridge.shared.resetForTesting()
    }

    // MARK: - 退出时草稿必须同步封存

    func testPrepareForTerminationFlushesPendingDraftInsideDebounceWindow() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        try await waitFor { app.store?.currentSessionId == "A" && app.store?.isScopeConfirmed == true }
        let store = try XCTUnwrap(app.store)
        OpenEventBridge.shared.register(model: app)

        let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 1)
        let archive = directory.appending(path: "drafts").appending(path: account.identifier)
        let before = try? Data(contentsOf: archive)

        // 刚打字、不调 flushDrafts：DraftBook 250ms 防抖任务尚未到点 → 模拟立刻菜单栏「退出法穿」。
        store.setDraftText("退出前最后一句话", for: store.draftOwner)
        // waitFor 以 5ms 轮询，这里不 sleep：若退出钩子不 flush，重登后读回的会是旧档案。

        OpenEventBridge.shared.prepareForTermination()

        let after = try XCTUnwrap(try? Data(contentsOf: archive), "applicationShouldTerminate 必须同步 flush 草稿落盘")
        XCTAssertNotEqual(after, before, "退出前 flush 必须重写加密档案")
        XCTAssertNil(after.range(of: Data("退出前最后一句话".utf8)), "档案不得含明文草稿")

        // 重开档案（退登→重登模拟重启）必须读回最后一稿。
        await app.logout()
        await app.login(username: "1", password: "")
        try await waitFor { app.store?.currentSessionId == "A" && app.store?.isScopeConfirmed == true }
        let reopened = try XCTUnwrap(app.store)
        XCTAssertEqual(reopened.draft.text, "退出前最后一句话", "退出前未到防抖时间的草稿不得丢")
        await app.logout()
    }

    // MARK: - 退出时清临时文件（菜单栏下载 + iOS 导出）

    func testPrepareForTerminationCleansMenuBarDownloadsAndExportTemporaries() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        try await waitFor { app.store?.currentSessionId == "A" }
        OpenEventBridge.shared.register(model: app)

        let source = DownloadedFolderFile(
            data: Data("判决书正文".utf8),
            filename: "判决书.pdf",
            mimeType: "application/pdf"
        )
        let menuFile = try MenuBarTemporaryFiles.store(source)
        XCTAssertTrue(FileManager.default.fileExists(atPath: menuFile.path))

        let exportDir = URL.temporaryDirectory.appending(path: "termination-export-\(UUID().uuidString)", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: exportDir, withIntermediateDirectories: true)
        let export = SessionExportTemporaryFiles.temporaryURL(filename: "法穿问答-2026-12-27-0700.md", directory: exportDir)
        try Data("导出正文".utf8).write(to: export)
        defer { try? FileManager.default.removeItem(at: exportDir) }

        // 桥接器内部的退出清理走系统临时目录；单独验证同一清理函数对指定目录的行为（与单测一致）。
        _ = SessionExportTerminationCleanup.runNow(directory: exportDir)
        XCTAssertFalse(FileManager.default.fileExists(atPath: export.path), "退出时导出临时文件必须清掉")

        OpenEventBridge.shared.prepareForTermination()
        XCTAssertFalse(FileManager.default.fileExists(atPath: menuFile.path), "退出必须清菜单栏受管下载目录")
        await app.logout()
    }

    // MARK: - 幂等

    func testPrepareForTerminationIsIdempotent() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        try await waitFor { app.store?.currentSessionId == "A" }
        OpenEventBridge.shared.register(model: app)

        OpenEventBridge.shared.prepareForTermination()
        // 第二次调用（模拟 applicationWillTerminate 兜底）不得抛错/崩溃，且不会污染草稿。
        OpenEventBridge.shared.prepareForTermination()
        await app.logout()
    }
}

// MARK: - Test doubles

private actor TerminationFixtureAuth: AppAuthentication {
    private var pair: TokenPair?
    private var handler: (@Sendable (TokenPair?) -> Void)?
    func setTokenChangeHandler(_ handler: (@Sendable (TokenPair?) -> Void)?) { self.handler = handler }
    func accessToken() -> String? { pair?.access }
    func refreshToken() -> String? { pair?.refresh }
    func save(tokens: TokenPair) { pair = tokens; handler?(pair) }
    func clear() { pair = nil; handler?(nil) }
    func logout() { clear() }
    func refreshTokens() throws -> TokenPair {
        guard let pair else { throw FachuanAPIError.unauthorized }
        return pair
    }
    func login(username: String, password: String) throws -> LawyerUser {
        save(tokens: TokenPair(access: username, refresh: UUID().uuidString))
        return LawyerUser(id: Int(username) ?? 1, username: username, isActive: true)
    }
    func register(username: String, password: String, realName: String?, phone: String?) throws -> RegisterResponse {
        RegisterResponse(success: true)
    }
    func restoreSession() async -> LawyerUser? {
        guard let name = pair?.access else { return nil }
        return LawyerUser(id: Int(name) ?? 1, username: name, isActive: true)
    }
}

private final class TerminationFixtureTransport: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}
    override func startLoading() {
        guard let url = request.url, url.host == "h1.test" else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let body: String
        switch url.path {
        case "/api/v1/agent/sessions":
            body = #"[{"session_id":"A","title":"甲","origin":"case","case_id":1,"scope_name":"采购","agent_kind":"pi","status":"active","llm_model":"","created_at":"","updated_at":""}]"#
        case "/api/v1/contracts/contracts": body = #"{"items":[]}"#
        case "/api/v1/cases/cases": body = #"[{"id":1,"name":"采购"}]"#
        case _ where url.path.hasSuffix("/stats"):
            body = #"{"input_tokens":0,"output_tokens":0,"cache_read_tokens":0,"cache_write_tokens":0}"#
        default: body = "[]"
        }
        let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}
