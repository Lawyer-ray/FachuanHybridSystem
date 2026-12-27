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
    /// 旧命名空间 account（如部署 URL 归一化前的 `tokens:<raw>`）：只读回退 + 迁到 primary。
    public let legacyAccounts: [String]
    /// 启用 Apple Data Protection Keychain（macOS 签名/沙盒环境消除旧版钥匙串授权弹窗；
    /// iOS 始终为 Data Protection；未签名 CLI/单测环境传 false 避免 errSecMissingEntitlement）。
    public let useDataProtectionKeychain: Bool

    public init(
        service: String = KeychainStore.defaultService,
        account: String = KeychainStore.defaultAccount,
        legacyAccounts: [String] = [],
        useDataProtectionKeychain: Bool = false
    ) {
        self.service = service
        self.account = account
        self.legacyAccounts = legacyAccounts.filter { $0 != account }
        self.useDataProtectionKeychain = useDataProtectionKeychain
    }

    /// 显式限定查询区域（`@testable` 可单测）：macOS 上必须写 `true` / `false`。
    /// 缺省（不写该键）时 `SecItemDelete` 会同时命中 DP 区与旧 login 区，
    /// 旧 login 项迁到 DP 后立刻删旧项会把刚写入 DP 的 token 一起删掉。
    func queryDictionary(dataProtection: Bool, account: String) -> [String: Any] {
        var q: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        #if os(macOS)
        q[kSecUseDataProtectionKeychain as String] = dataProtection
        #endif
        return q
    }

    /// 某 account 的查找区域序列：
    /// 开启 DP 时 = `[DP, 旧 login]`（沿用既有升级兼容路径）；未开启 DP（未签名/单测）只查当前区。
    private func zoneQueries(for account: String) -> [[String: Any]] {
        let current = queryDictionary(dataProtection: useDataProtectionKeychain, account: account)
        #if os(macOS)
        if useDataProtectionKeychain {
            return [current, queryDictionary(dataProtection: false, account: account)]
        }
        #endif
        return [current]
    }

    public func load() -> TokenPair? {
        // 1) primary 区（DP → 旧 login 回退）
        #if os(macOS)
        if useDataProtectionKeychain {
            if let pair = load(query: queryDictionary(dataProtection: true, account: account)) {
                return pair
            }
            // DP 未命中：旧 login 区命中后迁到 DP，以后不再走 cdhash ACL 的老条目
            // （否则旧 Debug 构建的 ldhash ACL 在每次重编译后仍会弹密码框）。
            if let pair = load(query: queryDictionary(dataProtection: false, account: account)) {
                migrateZone(pair)
                return pair
            }
        } else {
            for query in zoneQueries(for: account) {
                if let pair = load(query: query) { return pair }
            }
        }
        #else
        for query in zoneQueries(for: account) {
            if let pair = load(query: query) { return pair }
        }
        #endif
        // 2) legacy account 回退：命中后尽力迁移到 primary；迁移失败仍返回 token。
        for legacy in legacyAccounts {
            for query in zoneQueries(for: legacy) {
                if let pair = load(query: query) {
                    migrate(pair, from: legacy)
                    return pair
                }
            }
        }
        return nil
    }

    #if os(macOS)
    /// 同一 account 的旧 login 条目迁到 DP：写 DP 成功才删旧区（仅旧区，显式 scoped），失败保留旧项下次再试。
    private func migrateZone(_ tokens: TokenPair) {
        guard let data = try? JSONEncoder().encode(tokens) else { return }
        do {
            try save(data, query: queryDictionary(dataProtection: true, account: account))
            delete(account: account, dataProtection: false)
        } catch {
            // DP 仍不可用（无 entitlement）或写失败：保留旧项，行为与之前一致。
            FachuanLog.record(.keychain_legacy_migration_failed, level: .warning)
        }
    }
    #endif

    private func load(query base: [String: Any]) -> TokenPair? {
        var query = base
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        guard status == errSecSuccess, let data = item as? Data else { return nil }
        return try? JSONDecoder().decode(TokenPair.self, from: data)
    }

    /// 命中 legacy 后尽力迁移：save primary 成功才删 legacy 双区；失败保留 legacy 并记事件。
    private func migrate(_ tokens: TokenPair, from legacy: String) {
        do {
            try save(tokens)
            delete(account: legacy, dataProtection: true)
            #if os(macOS)
            delete(account: legacy, dataProtection: false)
            #endif
        } catch {
            // 迁移失败不阻塞登录：不删旧项，下次 load() 会再次命中并重试。
            FachuanLog.record(.keychain_legacy_migration_failed, level: .warning)
        }
    }

    public func save(_ tokens: TokenPair) throws {
        let data: Data
        do {
            data = try JSONEncoder().encode(tokens)
        } catch {
            throw KeychainStoreError.encodingFailed
        }

        let primary = queryDictionary(dataProtection: useDataProtectionKeychain, account: account)
        do {
            try save(data, query: primary)
        } catch KeychainStoreError.unexpectedStatus(errSecMissingEntitlement) where useDataProtectionKeychain {
            // 未签名/无 entitlement 运行时（如本地 Debug 无签名构建）自动回退，不阻塞登录。
            FachuanLog.record(.keychain_dp_fallback_missing_entitlement, level: .warning)
            try save(data, query: queryDictionary(dataProtection: false, account: account))
        }
    }

    private func save(_ data: Data, query base: [String: Any]) throws {
        // C-16：token 用 `AfterFirstUnlockThisDeviceOnly`（后台静默推送 / BGAppRefresh 在锁屏时
        // 经 TaskMonitor → APIClient → AuthManager.accessToken() → load() 读 token，改
        // `WhenUnlocked` 会返回 errSecInteractionNotAllowed 导致误判未登录）。
        // 详见 `KeychainAccessibilityPolicy`。
        let updateAttributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: KeychainAccessibilityPolicy.token,
        ]
        let updateStatus = SecItemUpdate(
            base as CFDictionary,
            updateAttributes as CFDictionary
        )
        if updateStatus == errSecSuccess { return }

        if updateStatus == errSecItemNotFound {
            var addQuery = base
            addQuery[kSecValueData as String] = data
            addQuery[kSecAttrAccessible as String] = KeychainAccessibilityPolicy.token
            let addStatus = SecItemAdd(addQuery as CFDictionary, nil)
            guard addStatus == errSecSuccess else {
                throw KeychainStoreError.unexpectedStatus(addStatus)
            }
            return
        }
        throw KeychainStoreError.unexpectedStatus(updateStatus)
    }

    private func delete(account: String, dataProtection: Bool) {
        let query = queryDictionary(dataProtection: dataProtection, account: account)
        SecItemDelete(query as CFDictionary)
    }

    /// 登出清理必须覆盖 primary + 全部 legacy 的双区，否则下次 `load()` 会从 legacy 读回 → 「登出复活」。
    public func clear() {
        for target in [account] + legacyAccounts {
            delete(account: target, dataProtection: true)
            #if os(macOS)
            delete(account: target, dataProtection: false)
            #endif
        }
    }
}
