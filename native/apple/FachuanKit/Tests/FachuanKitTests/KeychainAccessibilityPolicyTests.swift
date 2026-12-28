import Security
import XCTest
@testable import FachuanKit

/// C-16（Apple Keychain 可访问性）：钉死两类条目的保护等级与「为什么 token 不能降到 WhenUnlocked」。
///
/// 取证（源码级，离线可跑）：
/// - 后台读 token 的链路真实存在：`PushNotificationManager` 的 APNs 静默推送
///   (`content-available=1`) 与 iOS `BGAppRefreshTask` 都调 `onSilentRefreshRequested`
///   → `AppModel` 里该闭包调 `taskMonitor?.requestRefresh()` → `APIClient` 取 token
///   → `AuthManager.accessToken()` → `currentTokens()` → `KeychainStore.load()`。
/// - `KeychainStore.load()` 在 `SecItemCopyMatching` 非成功时一律返回 nil；`AuthManager`
///   在 `restoreSessionOutcome()` 见到 `currentTokens() == nil` 会 `clearCachedUser()` 并返回
///   `.unauthenticated`。若 token 用 `WhenUnlocked`，设备重启后首次解锁前的后台唤醒会拿到
///   `errSecInteractionNotAllowed` → 被当作无凭证误登出，故 token 必须保持 `AfterFirstUnlock`。
final class KeychainAccessibilityPolicyTests: XCTestCase {
    func testProtectionLevelsArePinnedToTheirDocumentedValues() {
        XCTAssertEqual(KeychainAccessibilityPolicy.localEncryptionKey, kSecAttrAccessibleWhenUnlockedThisDeviceOnly as String)
        XCTAssertEqual(KeychainAccessibilityPolicy.token, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly as String)
        XCTAssertNotEqual(KeychainAccessibilityPolicy.token, KeychainAccessibilityPolicy.localEncryptionKey)
    }

    func testTokenAndLocalKeyStoresUseThePolicyConstants() throws {
        let root = Self.repoRoot()
        let kit = root.appendingPathComponent("native/apple/FachuanKit/Sources/FachuanKit")
        let store = try String(contentsOf: kit.appendingPathComponent("KeychainStore.swift"), encoding: .utf8)
        let local = try String(contentsOf: kit.appendingPathComponent("LocalKeychainKeyStore.swift"), encoding: .utf8)

        // Token 条目必须走 policy 常量，且源码里不得再出现直接写死的 WhenUnlocked。
        XCTAssertTrue(store.contains("KeychainAccessibilityPolicy.token"))
        XCTAssertFalse(store.contains("kSecAttrAccessibleWhenUnlockedThisDeviceOnly"))
        XCTAssertFalse(store.contains("kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly"))
        // 本地加密密钥条目必须走 policy 常量。
        XCTAssertTrue(local.contains("KeychainAccessibilityPolicy.localEncryptionKey"))
        XCTAssertFalse(local.contains("kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly"))
    }

    func testBackgroundTokenReadersStillExistAndStillFlowIntoKeychainLoad() throws {
        let root = Self.repoRoot()
        let shared = root.appendingPathComponent("native/apple/Apps/Shared")
        let push = try String(contentsOf: shared.appendingPathComponent("PushNotificationManager.swift"), encoding: .utf8)
        let appModel = try String(contentsOf: shared.appendingPathComponent("AppModel.swift"), encoding: .utf8)
        let auth = try String(
            contentsOf: root.appendingPathComponent("native/apple/FachuanKit/Sources/FachuanKit/AuthManager.swift"),
            encoding: .utf8
        )

        // 后台入口：APNs 静默推送 + BGAppRefresh 都会请求刷新（从而读 token）。
        XCTAssertTrue(push.contains("content-available"))
        XCTAssertTrue(push.contains("onSilentRefreshRequested?()"))
        XCTAssertTrue(push.contains("BGAppRefreshTask"))
        // AppModel 把静默刷新接到 TaskMonitor（TaskMonitor → APIClient → AuthManager.accessToken → store.load）。
        XCTAssertTrue(appModel.contains("onSilentRefreshRequested"))
        XCTAssertTrue(appModel.contains("taskMonitor?.requestRefresh()"))
        XCTAssertTrue(auth.contains("store.load()"))
    }

    private static func repoRoot() -> URL {
        // Tests/FachuanKitTests/KeychainAccessibilityPolicyTests.swift → 上溯到仓库根。
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // FachuanKitTests
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // FachuanKit
            .deletingLastPathComponent() // apple
            .deletingLastPathComponent() // native
            .deletingLastPathComponent() // repo root
    }
}
