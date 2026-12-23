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
}
