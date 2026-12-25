import CryptoKit
import Security
import XCTest
@testable import FachuanKit

/// 本地加密密钥（缓存 `cache.v1` / 草稿 `drafts.v1`）的 Keychain 生命周期回归：
/// - 首次创建、重复读取幂等、删除幂等、create=false 不存在时抛错；
/// - macOS 旧 login 区已有密钥（升级前写的）时能读到（并且有 DP entitlement 时迁到 DP、删旧项）。
/// 每次用随机 service，测试结束清理，不碰真实账号的 `top.xlaw.fachuan.*` 项。
final class LocalKeychainKeyStoreTests: XCTestCase {
    private func randomService() -> String {
        "top.xlaw.fachuan.tests.key.\(UUID().uuidString)"
    }

    func testLoadOrCreateLifecycle() throws {
        let service = randomService()
        let account = "acct"
        defer { LocalKeychainKeyStore.delete(service: service, account: account) }

        // create=false 且不存在：抛错而不是生成新密钥。
        XCTAssertThrowsError(try LocalKeychainKeyStore.loadOrCreate(service: service, account: account, create: false))

        let key = try LocalKeychainKeyStore.loadOrCreate(service: service, account: account, create: true)
        XCTAssertEqual(key.withUnsafeBytes { Data($0) }.count, 32)

        // 再次读取拿到同一把钥匙（无论落 DP 区还是回退到旧 login 区）。
        let again = try LocalKeychainKeyStore.loadOrCreate(service: service, account: account, create: false)
        XCTAssertEqual(again.withUnsafeBytes { Data($0) }, key.withUnsafeBytes { Data($0) })

        // 删除幂等，删后回到「不存在」。
        XCTAssertEqual(LocalKeychainKeyStore.delete(service: service, account: account), errSecSuccess)
        XCTAssertEqual(LocalKeychainKeyStore.delete(service: service, account: account), errSecSuccess)
        // 删掉旧 login 区后：若 DP 区也无项，create=false 抛错；有 DP 项则能读回（无 entitlement 的测试环境不会出现）。
        if let leftover = try? LocalKeychainKeyStore.loadOrCreate(service: service, account: account, create: false) {
            XCTAssertEqual(leftover.withUnsafeBytes { Data($0) }, key.withUnsafeBytes { Data($0) })
        }
    }

    func testReadsLegacyLoginKeyAndMigratesWhenPossible() throws {
        let service = randomService()
        let account = "legacy-acct"
        defer { LocalKeychainKeyStore.delete(service: service, account: account) }

        // 模拟升级前的旧项：直接写旧 login 区（不带 kSecUseDataProtectionKeychain）。
        let legacyKey = SymmetricKey(size: .bits256)
        var add: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecAttrSynchronizable as String: false,
            kSecAttrAccessible as String: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
            kSecValueData as String: legacyKey.withUnsafeBytes { Data($0) },
        ]
        #if os(macOS)
        add[kSecUseDataProtectionKeychain as String] = false
        #endif
        SecItemDelete(add as CFDictionary)
        XCTAssertEqual(SecItemAdd(add as CFDictionary, nil), errSecSuccess)

        // loadOrCreate 必须能读到旧项（并尽力迁移；无 DP entitlement 时保留旧项、值不变）。
        let loaded = try LocalKeychainKeyStore.loadOrCreate(service: service, account: account, create: false)
        XCTAssertEqual(loaded.withUnsafeBytes { Data($0) }, legacyKey.withUnsafeBytes { Data($0) })
    }
}
