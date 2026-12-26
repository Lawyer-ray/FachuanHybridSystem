import CryptoKit
import Foundation
import Observation
import XCTest
import FachuanKit

/// MAC-R1-001 回归：打开「独立办案窗口」后主线程 100% CPU / AX 无响应的死循环。
///
/// 根因：`AppModel` 是 `@Observable`；旧 `isOwnedStore(_:)` 在 body 求值路径上执行
/// `secondaryStores.removeAll { $0.value == nil }`，`_modify` 访问器每次都会调用
/// `ObservationRegistrar.willSet`，使「body 读取 → 观察失效 → 重建 → 再读取」自激。
/// 修复后 `secondaryStores` / `monitorPresence` 是内部缓存（`@ObservationIgnored`），
/// `isOwnedStore(_:)` 纯只读，清理只发生在创建副窗口与退登/换号路径。
@MainActor
final class SecondaryWindowObservationTests: XCTestCase {
    private let directory = URL.temporaryDirectory
        .appending(path: "secondary-window-observation-\(UUID().uuidString)", directoryHint: .isDirectory)
    private let key = SymmetricKey(size: .bits256)
    private let auth = SecondaryWindowFixtureAuth()

    // MARK: - Fixtures

    private func makeModel() -> AppModel {
        let defaults = UserDefaults(suiteName: "secondary-window-observation-\(UUID().uuidString)")!
        let settings = SettingsStore(defaults: defaults, environment: [
            "FACHUAN_API_BASE_URL": "https://h1.test/api/v1",
            "FACHUAN_WEB_URL": "https://h1.test",
        ])
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [SecondaryWindowFixtureTransport.self]
        let directory = self.directory
        let key = self.key
        return AppModel(
            settings: settings,
            session: URLSession(configuration: config),
            auth: auth,
            draftStorage: { EmptyDraftStorage() },
            cacheStore: EncryptedSQLiteCacheStore(
                directory: directory.appending(path: "cache", directoryHint: .isDirectory),
                keyProvider: { _, _ in key }
            )
        )
    }

    private func waitFor(
        timeout: Duration = .seconds(5),
        _ condition: @MainActor () async -> Bool
    ) async throws {
        let end = ContinuousClock.now + timeout
        while !(await condition()) {
            if ContinuousClock.now >= end { throw URLError(.timedOut) }
            try await Task.sleep(for: .milliseconds(5))
        }
    }

    // MARK: - Regression

    /// `BotTabView.resolvedStore` 在每次 SwiftUI body 求值都会调用 `isOwnedStore(_:)`。
    /// 修复前 `secondaryStores.removeAll` 即使没有可清理项也会经 `_modify` 触发 `willSet`，
    /// 使刚读取的观察立即失效；这里手动模拟 SwiftUI 的「读取 → 失效 → 再次求值」循环。
    func testIsOwnedStoreDoesNotSelfInvalidateObservedState() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        let primary = try XCTUnwrap(app.store)
        let secondary = try XCTUnwrap(app.makeSecondaryWindowStore(), "登录后应可派生独立办案窗口 Store")
        XCTAssertTrue(app.isOwnedStore(primary))
        XCTAssertTrue(app.isOwnedStore(secondary))

        let invalidations = Counter()
        withObservationTracking {
            _ = app.isOwnedStore(primary)
            _ = app.isOwnedStore(secondary)
        } onChange: {
            invalidations.increment()
        }
        // 模拟 body 被反复求值：修复前第一次循环就会触发 onChange，之后每次重建再失效。
        for _ in 0..<200 {
            _ = app.isOwnedStore(primary)
            _ = app.isOwnedStore(secondary)
        }
        XCTAssertEqual(invalidations.count, 0, "isOwnedStore 必须纯只读，不得触发 SwiftUI 观察失效 (MAC-R1-001)")
        await app.logout()
    }

    /// 创建副窗口 Store 时 `secondaryStores` 的清理/追加是纯内部缓存写入：
    /// 修复前会经被观察属性 `secondaryStores` 的 `_modify`/`set` 触发 `willSet`；
    /// 由于 `BotTabView.body` 在 `isOwnedStore` 中读过该属性，窗口生命周期回调里的
    /// 每次写入都会把 body 再次标脏。
    func testMakingSecondaryWindowStoreDoesNotInvalidateOwnershipObservers() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        let secondary = try XCTUnwrap(app.makeSecondaryWindowStore())

        let invalidations = Counter()
        withObservationTracking {
            _ = app.isOwnedStore(secondary)
        } onChange: {
            invalidations.increment()
        }
        _ = try XCTUnwrap(app.makeSecondaryWindowStore())
        XCTAssertEqual(invalidations.count, 0, "副窗口创建写入内部弱引用缓存不得触发观察失效")
        await app.logout()
    }

    /// 窗口可见性登记（`onAppear` / `onChange(scenePhase)` / `onChange(isActive)` 每次都会调用）
    /// 与副窗口弱引用缓存都只用于内部管理，不应进入 SwiftUI 观察。
    func testInternalPresenceAndSecondaryStoreCachesAreNotObserved() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        let token = UUID()
        app.updatePresence(token: token, windowVisible: true, appActive: true, botVisible: true)

        let invalidations = Counter()
        withObservationTracking {
            _ = app.monitorPresence[token]
            _ = app.secondaryStores.count
        } onChange: {
            invalidations.increment()
        }
        app.updatePresence(token: token, windowVisible: true, appActive: false, botVisible: true)
        app.removePresence(token: token)
        _ = app.makeSecondaryWindowStore()
        XCTAssertEqual(invalidations.count, 0, "presence 与 secondaryStores 是内部缓存，读写不得触发观察失效")
        await app.logout()
    }

    /// 弱引用清理只发生在创建新副窗口 / 退登换号路径：
    /// - `isOwnedStore` 只读，不清理已释放的弱引用（body 期零写入）；
    /// - `makeSecondaryWindowStore()` 会剪枝已释放项再追加；
    /// - 退登会吊销全部副窗口 Store，重新登录后可重新派生。
    func testSecondaryStoresPruneOnlyOnCreationAndLogoutRevokesOwnership() async throws {
        let app = makeModel()
        await app.login(username: "1", password: "")
        let primary = try XCTUnwrap(app.store)

        var released: CopilotStore? = try XCTUnwrap(app.makeSecondaryWindowStore())
        let kept = try XCTUnwrap(app.makeSecondaryWindowStore())
        XCTAssertTrue(app.isOwnedStore(try XCTUnwrap(released)))
        XCTAssertTrue(app.isOwnedStore(kept))
        released = nil

        // 等待后台加载任务释放最后一个强引用，弱引用槽变为 nil。
        try await waitFor {
            app.secondaryStores.count == 2 && app.secondaryStores.first?.value == nil
        }

        // 读取路径不得清理（修复前 isOwnedStore 内的 removeAll 会把 count 降到 1）。
        _ = app.isOwnedStore(kept)
        XCTAssertEqual(app.secondaryStores.count, 2, "只读 isOwnedStore 不得在 body 路径清理内部缓存")

        let replacement = try XCTUnwrap(app.makeSecondaryWindowStore())
        XCTAssertEqual(app.secondaryStores.count, 2, "创建新副窗口 Store 时剪枝已释放弱引用再追加")
        XCTAssertTrue(app.isOwnedStore(primary))
        XCTAssertTrue(app.isOwnedStore(kept))
        XCTAssertTrue(app.isOwnedStore(replacement))

        await app.logout()
        XCTAssertFalse(app.isOwnedStore(kept))
        XCTAssertFalse(app.isOwnedStore(replacement))
        XCTAssertTrue(app.secondaryStores.isEmpty, "退登后副窗口弱引用缓存应清空")

        // 重新登录仍可派生副窗口 Store，证明清理不影响后续登录代次。
        await app.login(username: "1", password: "")
        let again = try XCTUnwrap(app.makeSecondaryWindowStore())
        XCTAssertTrue(app.isOwnedStore(again))
        await app.logout()
    }
}

// MARK: - Test doubles

@MainActor
private final class EmptyDraftStorage: DraftStorage {
    func read(for account: AccountNamespace) throws -> Data? { nil }
    func write(_ data: Data, for account: AccountNamespace) throws {}
}

/// 锁保护的调用计数：`withObservationTracking` 的 `onChange` 是 `@Sendable` 闭包。
private final class Counter: @unchecked Sendable {
    private let lock = NSLock()
    private var value = 0
    func increment() { lock.lock(); value += 1; lock.unlock() }
    var count: Int { lock.lock(); defer { lock.unlock() }; return value }
}

private actor SecondaryWindowFixtureAuth: AppAuthentication {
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
    func register(
        username: String,
        password: String,
        realName: String?,
        phone: String?
    ) throws -> RegisterResponse {
        RegisterResponse(success: true)
    }
    func restoreSession() async -> LawyerUser? {
        guard let name = pair?.access else { return nil }
        return LawyerUser(id: Int(name) ?? 1, username: name, isActive: true)
    }
}

/// 离线只读传输：登录装配与副窗口 bootstrap 只会发 GET，全部返回空集合。
private final class SecondaryWindowFixtureTransport: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func stopLoading() {}

    override func startLoading() {
        guard let url = request.url, url.host == "h1.test" else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        let body: String
        if url.path.hasSuffix("/contracts/contracts") {
            body = #"{"items":[]}"#
        } else {
            body = "[]"
        }
        let response = HTTPURLResponse(url: url, statusCode: 200, httpVersion: nil, headerFields: nil)!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: Data(body.utf8))
        client?.urlProtocolDidFinishLoading(self)
    }
}
