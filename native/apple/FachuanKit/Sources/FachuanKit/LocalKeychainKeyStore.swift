import CryptoKit
import Foundation
import Security

/// 本地静态加密密钥的 Keychain 生命周期统一入口：读取 / 首次创建 / 销毁（幂等）。
///
/// - 缓存与草稿共用同一保护等级 `WhenUnlockedThisDeviceOnly`：仅本机、仅解锁后可读，
///   不随备份迁移到另一台设备；后台写入失败只降级为缓存未命中，不会阻塞业务提交。
/// - service 名自带版本号（`…cache.v1` / `…drafts.v1`），未来换键 = 升版本 + 迁移 + 删旧 service。
public enum LocalKeychainKeyStore {
    public static let cacheService = "top.xlaw.fachuan.cache.v1"
    public static let draftsService = "top.xlaw.fachuan.drafts.v1"

    private static func baseQuery(service: String, account: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecAttrSynchronizable as String: false,
        ]
    }

    /// 读取 32 字节对称密钥；`create == true` 且不存在时生成新密钥写入 Keychain。
    public static func loadOrCreate(service: String, account: String, create: Bool) throws -> SymmetricKey {
        let base = baseQuery(service: service, account: account)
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
        var add = base
        add[kSecAttrAccessible as String] = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
        add[kSecValueData as String] = key.withUnsafeBytes { Data($0) }
        let result = SecItemAdd(add as CFDictionary, nil)
        if result == errSecDuplicateItem {
            return try loadOrCreate(service: service, account: account, create: false)
        }
        guard result == errSecSuccess else { throw KeychainStoreError.unexpectedStatus(result) }
        return key
    }

    /// 销毁某账号密钥；不存在视为成功（幂等），便于 `clear` / `wipe` 重入。
    @discardableResult
    public static func delete(service: String, account: String) -> OSStatus {
        let status = SecItemDelete(baseQuery(service: service, account: account) as CFDictionary)
        return status == errSecItemNotFound ? errSecSuccess : status
    }
}
