import CryptoKit
import Foundation

/// 部署身份的唯一归一化来源（PR-8 B）。
///
/// 只能从 URL 派生确定性身份（跨重启复用旧草稿/离线缓存/Keychain）；
/// `key` 仅用于展示与 Keychain account，`path` 保留实际 API 路径（不合并重复斜杠）。
public struct DeploymentIdentity: Hashable, Sendable {
    /// 正式站 API 部署的唯一常量来源（`SettingsStore.defaultAPIBaseURL` 与 AppModel 共用）。
    public static let productionAPIBaseURLString = "https://app.xlaw.top/api/v1"
    public static let productionKey = "https://app.xlaw.top/api/v1"

    public let origin: String   // OriginPolicy.key(of:)：scheme/host 小写、省略默认端口
    public let path: String     // FachuanEndpoint.url(baseURL:path:"").path(percentEncoded: true)
    public let key: String      // origin + visiblePath（仅展示/Keychain account 层去一个尾斜杠）

    /// fail-closed：带 userinfo / query / fragment / port==0 / 非 http(s) 一律返回 nil。
    public init?(apiURL: URL) {
        guard let origin = OriginPolicy.key(of: apiURL),
              apiURL.user == nil, apiURL.password == nil,
              apiURL.query == nil, apiURL.fragment == nil,
              apiURL.port != 0 else { return nil }
        let path = FachuanEndpoint.url(baseURL: apiURL, path: "").path(percentEncoded: true)
        let visible: String
        if path == "/" {
            visible = ""
        } else if path.hasSuffix("/") {
            visible = String(path.dropLast())
        } else {
            visible = path
        }
        self.origin = origin
        self.path = path
        self.key = origin + visible
    }

    public var isProduction: Bool { key == Self.productionKey }

    public var keychainAccount: String {
        isProduction ? KeychainStore.defaultAccount : "tokens:\(key)"
    }

    /// 无效 URL 的独立命名空间（fail-closed）：永不回退到 `tokens` 或其他部署的 legacy。
    public static func invalidKeychainAccount(for apiURL: URL) -> String {
        let digest = SHA256.hash(data: Data(apiURL.absoluteString.utf8))
            .map { String(format: "%02x", $0) }
            .joined()
        return "tokens:invalid:\(digest)"
    }
}

/// AppModel 构造 `KeychainStore` 所需的命名空间计划（可单测的纯函数）。
public struct DeploymentKeychainPlan: Equatable, Sendable {
    public let account: String
    public let legacyAccounts: [String]

    public init(account: String, legacyAccounts: [String]) {
        self.account = account
        self.legacyAccounts = legacyAccounts
    }
}

extension DeploymentIdentity {
    /// 生成 primary + legacy account：
    /// - 生产变体（如 `https://APP.xlaw.top:443/api/v1/`）归一到 `tokens`，
    ///   旧串 `tokens:<raw>` 只作为 legacy 回退候选（仅当 raw 与生产 canonical 不同且旧表达式 != 新 primary）；
    /// - 非生产部署 primary 为 `tokens:<key>`，旧 `tokens:<raw>` 在归一前后不同时才作 legacy（如尾斜杠变体）；
    /// - 无效 URL 用 `tokens:invalid:<sha256(raw)>` 且 legacy 为空，永不碰 `tokens`；
    /// - 永不把 `user:pass@` 拼进 legacy candidate。
    public static func keychainPlan(apiURL: URL) -> DeploymentKeychainPlan {
        guard let deployment = DeploymentIdentity(apiURL: apiURL) else {
            return DeploymentKeychainPlan(
                account: invalidKeychainAccount(for: apiURL),
                legacyAccounts: []
            )
        }
        let raw = apiURL.absoluteString
        let old = "tokens:\(raw)"
        var legacy: [String] = []
        if raw != productionAPIBaseURLString,
           old != deployment.keychainAccount,
           apiURL.user == nil, apiURL.password == nil {
            legacy.append(old)
        }
        return DeploymentKeychainPlan(account: deployment.keychainAccount, legacyAccounts: legacy)
    }
}
