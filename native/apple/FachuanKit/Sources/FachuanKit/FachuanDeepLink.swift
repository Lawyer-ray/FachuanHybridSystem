import Foundation

/// `fachuan://` 深链的解析结果与校验入口。
///
/// URL scheme 是外部可触发的攻击面：解析前拒绝百分号编码的路径分隔符 / 点段，
/// 再按解码后的单段做白名单校验；只产出导航目的地，不携带任何「动作」参数。
public enum FachuanDeepLink: Equatable, Sendable {
    public static let scheme = "fachuan"
    public static let maxPathLength = 256
    public static let maxComponents = 8

    public enum Destination: Equatable, Sendable {
        case taskCenter
        case session(String)
        case caseDetail(Int)
        case contractDetail(Int)
        case web(String)
        case wechatIntake
        case newChat
        case shareIntake(batchID: String)
    }

    /// 与 `frontend/src/app/paths.ts` 的 `ROUTES` 首段对齐的站内路由白名单。
    public static let allowedWebRoots: Set<String> = [
        "cases", "projects", "clients", "settings", "bot",
        "material-prep", "inbox", "assistant", "demo",
    ]

    public static func parse(_ url: URL) -> Destination? {
        guard url.scheme?.lowercased() == scheme,
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return nil }
        let rawPath = components.percentEncodedPath
        guard rawPath.count <= maxPathLength else { return nil }
        let lowered = rawPath.lowercased()
        // 先看原始编码路径：任何编码的 `/`、`\`、`.` 都直接拒绝，避免解码后绕过段校验。
        if lowered.contains("%2f") || lowered.contains("%5c") || lowered.contains("%2e") { return nil }
        guard (components.query ?? "").isEmpty, (components.fragment ?? "").isEmpty else { return nil }

        let parts = url.pathComponents.filter { $0 != "/" }
        guard parts.count <= maxComponents else { return nil }
        for part in parts {
            guard isValidSegment(part) else { return nil }
        }

        let host = (components.host ?? "").lowercased()
        switch host {
        case "task-center", "tasks":
            guard parts.isEmpty else { return nil }
            return .taskCenter
        case "session":
            guard parts.count == 1, let sessionId = parts.first else { return nil }
            return .session(sessionId)
        case "case":
            guard parts.count == 1, let id = parts.first.flatMap(Int.init), id > 0 else { return nil }
            return .caseDetail(id)
        case "contract":
            guard parts.count == 1, let id = parts.first.flatMap(Int.init), id > 0 else { return nil }
            return .contractDetail(id)
        case "web":
            if parts.isEmpty { return .web("/") }
            guard let root = parts.first, allowedWebRoots.contains(root) else { return nil }
            return .web("/" + parts.joined(separator: "/"))
        case "wechat-intake":
            guard parts.isEmpty else { return nil }
            return .wechatIntake
        case "new-chat":
            guard parts.isEmpty else { return nil }
            return .newChat
        case "share-intake":
            guard parts.count == 1, let batchID = parts.first,
                  AppGroupHandoff.isValidBatchID(batchID) else { return nil }
            return .shareIntake(batchID: batchID)
        default:
            return nil
        }
    }

    /// 单段白名单：只允许 ASCII 字母数字与 `- . _ ~`，拒绝点段、空段、控制字符与 `% / \ ? #`。
    private static func isValidSegment(_ segment: String) -> Bool {
        guard !segment.isEmpty, segment != ".", segment != "..", segment.count <= 128 else { return false }
        return segment.unicodeScalars.allSatisfy { scalar in
            switch scalar.value {
            case 0x30...0x39, 0x41...0x5A, 0x61...0x7A: // 0-9 A-Z a-z
                return true
            case 0x2D, 0x2E, 0x5F, 0x7E: // - . _ ~
                return true
            default:
                return false
            }
        }
    }
}
