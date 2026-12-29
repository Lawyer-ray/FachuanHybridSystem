import Foundation

/// 部署地址校验问题：设置页显式报错用，每条对应一个可执行的修复动作。
///
/// 文案只说明怎么改，不回显用户输入，避免把误粘贴的凭据带进界面或日志。
public enum DeploymentURLIssue: Error, Equatable, Sendable {
    case empty
    case malformed
    case unsupportedScheme(String)
    case missingHost
    case credentialsNotAllowed
    case queryOrFragmentNotAllowed
    case invalidPort
    case plaintextHTTPNotAllowed
    case originMismatch

    public var message: String {
        switch self {
        case .empty:
            return "地址不能为空"
        case .malformed:
            return "地址格式不正确，示例：https://app.xlaw.top/api/v1"
        case let .unsupportedScheme(scheme):
            return "只支持 http / https，当前是 \(scheme.isEmpty ? "空 scheme" : "\(scheme)://")"
        case .missingHost:
            return "缺少主机名"
        case .credentialsNotAllowed:
            return "地址里不能包含用户名或密码"
        case .queryOrFragmentNotAllowed:
            return "地址里不能包含 ? 查询参数或 # 锚点"
        case .invalidPort:
            return "端口无效（需在 1–65535 之间）"
        case .plaintextHTTPNotAllowed:
            return "非本机地址必须使用 https；本机联调仅允许 127.0.0.1 / localhost / ::1"
        case .originMismatch:
            return "Web 地址必须与 API 地址同源（协议、主机、端口一致；本机回环地址之间可不同端口）"
        }
    }
}

/// 设置页 / 启动路径共用的部署 URL 校验（fail-closed、纯函数、可单测）。
///
/// 校验规则：
/// - 去首尾空白后必须是非空绝对 URL；
/// - scheme 仅 http / https，host 非空；
/// - 拒绝 userinfo / query / fragment / 越界端口（避免把凭据或参数拼进 Keychain 命名空间与缓存键）；
/// - 非回环地址强制 https（防明文凭据）；`http` 仅放行 127.0.0.1 / localhost / ::1。
public enum DeploymentURLValidator {
    public static func validate(_ raw: String) -> Result<URL, DeploymentURLIssue> {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return .failure(.empty) }
        guard let components = URLComponents(string: trimmed) else { return .failure(.malformed) }
        guard let scheme = components.scheme?.lowercased(), !scheme.isEmpty else {
            return .failure(.malformed)
        }
        guard scheme == "http" || scheme == "https" else {
            return .failure(.unsupportedScheme(scheme))
        }
        guard components.user == nil, components.password == nil else {
            return .failure(.credentialsNotAllowed)
        }
        guard components.query == nil, components.fragment == nil else {
            return .failure(.queryOrFragmentNotAllowed)
        }
        guard let host = components.host, !host.isEmpty else {
            return .failure(.missingHost)
        }
        if let port = components.port, !(1...65535).contains(port) {
            return .failure(.invalidPort)
        }
        guard let url = components.url else { return .failure(.malformed) }
        if scheme == "http" && !OriginPolicy.isLoopback(url) {
            return .failure(.plaintextHTTPNotAllowed)
        }
        return .success(url)
    }

    public static func validatedURL(_ raw: String) -> URL? {
        switch validate(raw) {
        case let .success(url): return url
        case .failure: return nil
        }
    }

    /// 同源绑定判定：Web 入口必须与 API 入口绑定同一站点（防 token 注入任意第三方域）。
    /// - 非回环：严格比较 `OriginPolicy.key`（scheme + 小写 host + 归一化端口），忽略路径与尾斜杠；
    /// - 双方均为本机回环（127.0.0.1 / localhost / ::1）：允许回环别名与不同端口（本地开发前端 :5090、
    ///   后端 :8002），但必须同 scheme，仍拒绝 https→http 降级。
    public static func originsAreBound(webURL: URL, apiBaseURL: URL) -> Bool {
        guard let webKey = OriginPolicy.key(of: webURL),
              let apiKey = OriginPolicy.key(of: apiBaseURL) else { return false }
        if OriginPolicy.isLoopback(webURL), OriginPolicy.isLoopback(apiBaseURL) {
            return webURL.scheme?.lowercased() == apiBaseURL.scheme?.lowercased()
        }
        return webKey == apiKey
    }

    /// Web 地址校验 + 同源绑定联合判定（fail-closed：任一失败都返回 issue，调用方不渲染 Web / 不注入 token）。
    public static func validateWebURL(_ raw: String, apiBaseURL: URL?) -> Result<URL, DeploymentURLIssue> {
        switch validate(raw) {
        case let .failure(issue):
            return .failure(issue)
        case let .success(webURL):
            guard let apiBaseURL, originsAreBound(webURL: webURL, apiBaseURL: apiBaseURL) else {
                return .failure(.originMismatch)
            }
            return .success(webURL)
        }
    }
}
