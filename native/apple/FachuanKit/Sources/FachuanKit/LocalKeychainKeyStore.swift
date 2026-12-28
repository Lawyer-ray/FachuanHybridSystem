import CryptoKit
import Foundation
import Security

/// 本地静态加密密钥的 Keychain 生命周期统一入口：读取 / 首次创建 / 销毁（幂等）。
///
/// - 缓存与草稿共用同一保护等级 `WhenUnlockedThisDeviceOnly`：仅本机、仅解锁后可读，
///   不随备份迁移到另一台设备；后台写入失败只降级为缓存未命中，不会阻塞业务提交。
/// - service 名自带版本号（`…cache.v1` / `…drafts.v1`），未来换键 = 升版本 + 迁移 + 删旧 service。
/// - macOS 与 token 同口径优先走 Data Protection Keychain（`kSecUseDataProtectionKeychain = true`）：
///   旧版 login 钥匙串按 **cdhash** 记录 ACL，每次重新编译 Debug 都会弹「请输入登录钥匙串密码」；
///   没有 DP entitlement（未签名 CLI / 单测 / Release 无 profile）时写 DP 返回
///   `errSecMissingEntitlement`，自动回退旧 login 区（与 `KeychainStore` 相同策略）。
///   旧 login 项首次命中后尽力迁到 DP（写 DP 成功才删旧项，失败保留旧项下次重试）。
public enum LocalKeychainKeyStore {
    public static let cacheService = "top.xlaw.fachuan.cache.v1"
    public static let draftsService = "top.xlaw.fachuan.drafts.v1"

    /// 显式限定查询区域（`@testable` 可单测）：macOS 上必须写 `true` / `false`，
    /// 不能只在 DP 时写 `true`——缺省的 `SecItemDelete` 会同时命中 DP 区与旧 login 区，
    /// 迁移后删旧项会把刚写入 DP 的密钥一起删掉（草稿档案此后永久解不开 → memoryOnly）。
    static func scopedQuery(service: String, account: String, dataProtection: Bool) -> [String: Any] {
        var q: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecAttrSynchronizable as String: false,
        ]
        #if os(macOS)
        q[kSecUseDataProtectionKeychain as String] = dataProtection
        #endif
        return q
    }

    private static func baseQuery(service: String, account: String, dataProtection: Bool) -> [String: Any] {
        scopedQuery(service: service, account: account, dataProtection: dataProtection)
    }

    /// 读取 32 字节对称密钥；`create == true` 且不存在时生成新密钥写入 Keychain。
    public static func loadOrCreate(service: String, account: String, create: Bool) throws -> SymmetricKey {
        #if os(macOS)
        // 1) Data Protection 区优先。注意：无 DP entitlement 时「查不到项」仍返回
        //    errSecItemNotFound（-25300），只有写/删才返回 errSecMissingEntitlement；
        //    因此能不能写 DP 要到真正创建/迁移时才知道。
        if let bytes = try loadBytes(service: service, account: account, dataProtection: true) {
            return SymmetricKey(data: bytes)
        }
        // 2) 旧 login 区回退：命中就尽力迁到 DP（写 DP 成功才删旧项，且只删旧区）。
        if let bytes = try loadBytes(service: service, account: account, dataProtection: false) {
            let key = SymmetricKey(data: bytes)
            if save(key, service: service, account: account, dataProtection: true) {
                delete(service: service, account: account, dataProtection: false)
            } else {
                // DP 不可用（无 entitlement / 屏锁 / 写失败）：保留旧项下次重试，并记脱敏诊断。
                FachuanLog.record(.keychain_legacy_migration_failed, level: .warning)
            }
            return key
        }
        guard create else { throw KeychainStoreError.unexpectedStatus(errSecItemNotFound) }
        // 3) 首次创建：优先写 DP；无 entitlement 时自动回退旧 login 区（保持旧行为，不阻塞业务）。
        let key = SymmetricKey(size: .bits256)
        if save(key, service: service, account: account, dataProtection: true) {
            return key
        }
        if save(key, service: service, account: account, dataProtection: false) {
            return key
        }
        throw KeychainStoreError.unexpectedStatus(errSecMissingEntitlement)
        #else
        return try loadOrCreateLegacy(service: service, account: account, create: create)
        #endif
    }

    /// 读某一区；不存在返回 nil。DP 区无 entitlement 也按不存在处理（与 SecItemCopyMatching 实际行为一致）。
    /// 其它错误（如钥匙串锁定 -25308）抛给上层：调用方按「读不到密钥」降级，不能用空档案覆盖。
    private static func loadBytes(service: String, account: String, dataProtection: Bool) throws -> Data? {
        var query = baseQuery(service: service, account: account, dataProtection: dataProtection)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        switch status {
        case errSecSuccess:
            guard let bytes = item as? Data, bytes.count == 32 else {
                throw KeychainStoreError.unexpectedStatus(errSecDecode)
            }
            return bytes
        case errSecItemNotFound, errSecMissingEntitlement:
            return nil
        default:
            throw KeychainStoreError.unexpectedStatus(status)
        }
    }

    /// iOS（DP 区）与无 DP entitlement 的 macOS（旧 login 区）共用的单区路径。
    private static func loadOrCreateLegacy(service: String, account: String, create: Bool) throws -> SymmetricKey {
        let base = baseQuery(service: service, account: account, dataProtection: false)
        var query = base
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        let status = SecItemCopyMatching(query as CFDictionary, &item)
        if status == errSecSuccess, let bytes = item as? Data, bytes.count == 32 {
            return SymmetricKey(data: bytes)
        }
        guard status == errSecItemNotFound, create else {
            throw KeychainStoreError.unexpectedStatus(status)
        }
        let key = SymmetricKey(size: .bits256)
        if save(key, service: service, account: account, dataProtection: false) {
            return key
        }
        throw KeychainStoreError.unexpectedStatus(errSecMissingEntitlement)
    }

    /// 写入（更新优先，不存在则新增）。任何非成功都返回 false，由调用方决定是否回退。
    @discardableResult
    private static func save(
        _ key: SymmetricKey,
        service: String,
        account: String,
        dataProtection: Bool
    ) -> Bool {
        let data = key.withUnsafeBytes { Data($0) }
        let base = baseQuery(service: service, account: account, dataProtection: dataProtection)
        let attributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: KeychainAccessibilityPolicy.localEncryptionKey,
        ]
        let updateStatus = SecItemUpdate(base as CFDictionary, attributes as CFDictionary)
        if updateStatus == errSecSuccess { return true }
        guard updateStatus == errSecItemNotFound else { return false }
        var add = base
        add[kSecValueData as String] = data
        add[kSecAttrAccessible as String] = KeychainAccessibilityPolicy.localEncryptionKey
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }

    /// 销毁某账号密钥；不存在视为成功（幂等），便于 `clear` / `wipe` 重入。
    /// macOS 必须同时删 DP 区与旧 login 区：迁移过/未迁移的旧项都可能残留；
    /// 两区各用显式区域查询删除，互不误伤。
    @discardableResult
    public static func delete(service: String, account: String) -> OSStatus {
        #if os(macOS)
        let dp = delete(service: service, account: account, dataProtection: true)
        let legacy = delete(service: service, account: account, dataProtection: false)
        if dp == errSecSuccess || legacy == errSecSuccess { return errSecSuccess }
        return legacy != errSecItemNotFound ? legacy : dp
        #else
        return delete(service: service, account: account, dataProtection: false)
        #endif
    }

    @discardableResult
    private static func delete(service: String, account: String, dataProtection: Bool) -> OSStatus {
        let status = SecItemDelete(baseQuery(service: service, account: account, dataProtection: dataProtection) as CFDictionary)
        return status == errSecItemNotFound ? errSecSuccess : status
    }
}
