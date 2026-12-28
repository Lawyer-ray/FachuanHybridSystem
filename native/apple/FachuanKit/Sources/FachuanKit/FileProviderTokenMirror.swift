import Foundation
import Security

/// MAC-09：主 App → FileProvider 扩展的只读 Access Token 镜像（共享 Keychain 访问组）。
///
/// 安全边界：扩展绝不持有 Refresh Token、绝不刷新。镜像只写 `pair.access` 纯字符串，
/// 写入失败（无签名 / 缺 entitlement / 受限测试环境）静默忽略，绝不影响主 App 登录链路。
public enum FileProviderTokenMirror {
    /// 与 `FachuanMac.entitlements` / `FachuanFileProvider.entitlements` 的 `keychain-access-groups`
    /// 第二项一致（`$(AppIdentifierPrefix)top.xlaw.fachuan.shared`）。
    public static let accessGroupSuffix = ".shared"
    /// 镜像条目在共享组内的 account 键。
    public static let mirrorAccount = "fileprovider.access"

    /// 由 `FachuanAppGroupIdentifier`（`$(TeamIdentifierPrefix)top.xlaw.fachuan`）派生共享钥匙串访问组：
    /// 保留团队前缀，把 App Group 后缀改为 `.shared`（纯函数，可单测）。
    static func sharedAccessGroup(fromAppGroupIdentifier raw: String?) -> String? {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty, !raw.contains("/"),
              !raw.lowercased().hasPrefix("group."),
              raw.hasSuffix("top.xlaw.fachuan") else { return nil }
        let prefix = String(raw.dropLast("top.xlaw.fachuan".count))
        return "\(prefix)top.xlaw.fachuan.shared"
    }

    /// 当前主 App 的共享钥匙串访问组（由 Info.plist 的 `FachuanAppGroupIdentifier` 推导；
    /// 未签名 / 无 Info.plist 的测试进程返回 nil）。
    public static var currentAccessGroup: String? {
        sharedAccessGroup(
            fromAppGroupIdentifier: Bundle.main.object(forInfoDictionaryKey: "FachuanAppGroupIdentifier") as? String
        )
    }

    /// 存储 key：`service` 与主 `KeychainStore` 相同，`account` 按部署身份区分，
    /// 与主 App 的 token / 身份缓存条目完全不重叠（避免误读 Refresh Token 或身份缓存）。
    public struct Key: Equatable, Sendable {
        public let service: String
        public let account: String

        public init(service: String = KeychainStore.defaultService, account: String) {
            self.service = service
            self.account = account
        }

        /// 按部署 URL 生成镜像 key（与 `DeploymentIdentity.keychainPlan` 同源命名空间）。
        public static func deployment(apiURL: URL) -> Key? {
            guard DeploymentIdentity(apiURL: apiURL) != nil else { return nil }
            let plan = DeploymentIdentity.keychainPlan(apiURL: apiURL)
            return Key(service: KeychainStore.defaultService, account: "\(mirrorAccount):\(plan.account)")
        }
    }

    /// 仅接受非空、无控制字符的 Access Token；绝不接受 Refresh Token 语义的值。
    static func acceptsAccessToken(_ token: String) -> Bool {
        guard !token.isEmpty, token.utf8.count <= 16 * 1024 else { return false }
        return !token.unicodeScalars.contains { $0.value < 0x20 || $0.value == 0x7F }
    }

    /// 写镜像：只写 `access`。`accessGroup` 为 nil（未签名/测试）或写失败时静默返回 false。
    @discardableResult
    public static func write(
        accessToken: String,
        apiURL: URL,
        accessGroup: String? = FileProviderTokenMirror.currentAccessGroup
    ) -> Bool {
        guard acceptsAccessToken(accessToken), let key = Key.deployment(apiURL: apiURL) else { return false }
        let data = Data(accessToken.utf8)
        var base = query(key: key, accessGroup: accessGroup)
        SecItemDelete(base as CFDictionary)
        base[kSecValueData as String] = data
        base[kSecAttrAccessible as String] = KeychainAccessibilityPolicy.token
        return SecItemAdd(base as CFDictionary, nil) == errSecSuccess
    }

    /// 读镜像（扩展侧使用；越界/空返回 nil）。未提供 accessGroup 时使用进程默认访问组。
    public static func read(apiURL: URL, accessGroup: String? = FileProviderTokenMirror.currentAccessGroup) -> String? {
        guard let key = Key.deployment(apiURL: apiURL) else { return nil }
        var q = query(key: key, accessGroup: accessGroup)
        q[kSecReturnData as String] = true
        q[kSecMatchLimit as String] = kSecMatchLimitOne
        var item: CFTypeRef?
        guard SecItemCopyMatching(q as CFDictionary, &item) == errSecSuccess,
              let data = item as? Data,
              let token = String(data: data, encoding: .utf8),
              acceptsAccessToken(token) else { return nil }
        return token
    }

    /// 退登 / 换号 / 卸载 Domain：立即删除共享组镜像（幂等）。
    @discardableResult
    public static func clear(apiURL: URL, accessGroup: String? = FileProviderTokenMirror.currentAccessGroup) -> Bool {
        guard let key = Key.deployment(apiURL: apiURL) else { return false }
        let status = SecItemDelete(query(key: key, accessGroup: accessGroup) as CFDictionary)
        return status == errSecSuccess || status == errSecItemNotFound
    }

    private static func query(key: Key, accessGroup: String?) -> [String: Any] {
        var q: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: key.service,
            kSecAttrAccount as String: key.account,
            kSecUseDataProtectionKeychain as String: true,
        ]
        if let accessGroup, !accessGroup.isEmpty { q[kSecAttrAccessGroup as String] = accessGroup }
        return q
    }
}
