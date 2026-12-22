import Foundation
import Security

public enum KeychainStoreError: Error, Equatable, Sendable {
    case unexpectedStatus(OSStatus)
    case encodingFailed
}

/// 把 `TokenPair` 以 JSON 存进系统钥匙串（`kSecClassGenericPassword`）。
/// macOS 与 iOS 通用；不设 access group（同一 bundle id 的 App 与扩展共享）。
public struct KeychainStore: Sendable {
    public static let defaultService = "top.xlaw.fachuan"
    public static let defaultAccount = "tokens"

    public let service: String
    public let account: String
    /// 启用 Apple Data Protection Keychain（macOS 签名/沙盒环境消除旧版钥匙串授权弹窗；
    /// iOS 始终为 Data Protection；未签名 CLI/单测环境传 false 避免 errSecMissingEntitlement）。
    public let useDataProtectionKeychain: Bool

    public init(
        service: String = KeychainStore.defaultService,
        account: String = KeychainStore.defaultAccount,
        useDataProtectionKeychain: Bool = false
    ) {
        self.service = service
        self.account = account
        self.useDataProtectionKeychain = useDataProtectionKeychain
    }

    private func queryDictionary(dataProtection: Bool) -> [String: Any] {
        var q: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        #if os(macOS)
        if dataProtection {
            q[kSecUseDataProtectionKeychain as String] = true
        }
        #endif
        return q
    }

    private var baseQuery: [String: Any] {
        queryDictionary(dataProtection: useDataProtectionKeychain)
    }

    public func load() -> TokenPair? {
        if let pair = load(query: baseQuery) { return pair }
        #if os(macOS)
        // 兼容升级路径：开启 Data Protection Keychain 后首次读取若未命中，回读旧 login keychain。
        if useDataProtectionKeychain {
            return load(query: queryDictionary(dataProtection: false))
        }
        #endif
        return nil
    }

    private func load(query base: [String: Any]) -> TokenPair? {
        var query = base
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess, let data = item as? Data else { return nil }
        return try? JSONDecoder().decode(TokenPair.self, from: data)
    }

    public func save(_ tokens: TokenPair) throws {
        let data: Data
        do {
            data = try JSONEncoder().encode(tokens)
        } catch {
            throw KeychainStoreError.encodingFailed
        }

        do {
            try save(data, query: baseQuery)
        } catch KeychainStoreError.unexpectedStatus(errSecMissingEntitlement) where useDataProtectionKeychain {
            // 未签名/无 entitlement 运行时（如本地 Debug 无签名构建）自动回退，不阻塞登录。
            FachuanLog.record(.auth, level: .warning, event: "keychain_dp_fallback_missing_entitlement")
            try save(data, query: queryDictionary(dataProtection: false))
        }
    }

    private func save(_ data: Data, query base: [String: Any]) throws {
        let updateAttributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
        ]
        let updateStatus = SecItemUpdate(
            base as CFDictionary,
            updateAttributes as CFDictionary
        )
        if updateStatus == errSecSuccess { return }

        if updateStatus == errSecItemNotFound {
            var addQuery = base
            addQuery[kSecValueData as String] = data
            addQuery[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly
            let addStatus = SecItemAdd(addQuery as CFDictionary, nil)
            guard addStatus == errSecSuccess else {
                throw KeychainStoreError.unexpectedStatus(addStatus)
            }
            return
        }
        throw KeychainStoreError.unexpectedStatus(updateStatus)
    }

    public func clear() {
        SecItemDelete(baseQuery as CFDictionary)
        #if os(macOS)
        if useDataProtectionKeychain {
            SecItemDelete(queryDictionary(dataProtection: false) as CFDictionary)
        }
        #endif
    }
}
