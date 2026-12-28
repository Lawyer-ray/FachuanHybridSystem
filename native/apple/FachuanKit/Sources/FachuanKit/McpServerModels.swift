import Foundation

// MARK: - 外部 MCP 服务与内置 MCP 概览契约（与后端 /api/v1/agent/mcp-servers 同构）

public enum McpTransport: String, Codable, CaseIterable, Equatable, Sendable {
    case streamableHttp = "streamable_http"
    case sse = "sse"

    public var displayLabel: String {
        switch self {
        case .streamableHttp: return "Streamable HTTP"
        case .sse: return "SSE"
        }
    }

    public var shortBadge: String {
        switch self {
        case .streamableHttp: return "HTTP"
        case .sse: return "SSE"
        }
    }
}

public enum McpAuthType: String, Codable, CaseIterable, Equatable, Sendable {
    case none = "none"
    case bearer = "bearer"
    case header = "header"

    public var displayLabel: String {
        switch self {
        case .none: return "无鉴权"
        case .bearer: return "Bearer Token"
        case .header: return "自定义请求头"
        }
    }
}

public enum McpApprovalMode: String, Codable, CaseIterable, Equatable, Sendable {
    case confirmWrites = "confirm_writes"
    case confirmAll = "confirm_all"
    case allowAll = "allow_all"

    public var displayLabel: String {
        switch self {
        case .confirmWrites: return "写操作需审批"
        case .confirmAll: return "每次都审批"
        case .allowAll: return "放开全部权限（免审批）"
        }
    }

    public var detailText: String {
        switch self {
        case .confirmWrites:
            return "默认推荐：显式只读工具直接执行，写操作、高风险与未标注工具需人工确认。"
        case .confirmAll:
            return "严格管控：每次调用该外部 MCP 的任意工具前均弹出确认。"
        case .allowAll:
            return "已放开该外部 MCP 的全部工具权限，模型可直接调用，不再弹窗审批。"
        }
    }

    public var iconName: String {
        switch self {
        case .confirmWrites: return "checkmark.shield"
        case .confirmAll: return "lock.shield"
        case .allowAll: return "lock.open"
        }
    }
}

public struct McpToolPreviewOut: Codable, Equatable, Identifiable, Sendable {
    public var id: String { name }
    public var name: String
    public var description: String
    public var readOnly: Bool?

    public init(name: String, description: String = "", readOnly: Bool? = nil) {
        self.name = name
        self.description = description
        self.readOnly = readOnly
    }
}

public struct BuiltinMcpServerOut: Codable, Equatable, Identifiable, Sendable {
    public var id: String
    public var name: String
    public var title: String
    public var description: String
    public var transport: String
    public var enabled: Bool
    public var lazyLoad: Bool
    public var directToolCount: Int
    public var approvalSummary: String

    public init(
        id: String,
        name: String,
        title: String,
        description: String = "",
        transport: String = "streamable_http",
        enabled: Bool = true,
        lazyLoad: Bool = true,
        directToolCount: Int = 0,
        approvalSummary: String = ""
    ) {
        self.id = id
        self.name = name
        self.title = title
        self.description = description
        self.transport = transport
        self.enabled = enabled
        self.lazyLoad = lazyLoad
        self.directToolCount = directToolCount
        self.approvalSummary = approvalSummary
    }
}

public struct ExternalMcpServerOut: Codable, Equatable, Identifiable, Sendable {
    public var id: String
    public var scope: String
    public var name: String
    public var runtimeKey: String
    public var title: String
    public var description: String
    public var transport: String
    public var url: String
    public var authType: String
    public var authHeaderName: String
    public var hasSecret: Bool
    public var secretHint: String
    public var extraHeaderNames: [String]
    public var enabled: Bool
    public var serverEnabled: Bool
    public var lazyLoad: Bool
    public var approvalMode: String
    public var lastProbeStatus: String
    public var lastProbeError: String
    public var lastProbedAt: String?
    public var toolCount: Int
    public var cachedTools: [McpToolPreviewOut]
    public var canEdit: Bool
    public var canDelete: Bool

    public init(
        id: String,
        scope: String = "lawyer",
        name: String,
        runtimeKey: String = "",
        title: String,
        description: String = "",
        transport: String = "streamable_http",
        url: String,
        authType: String = "none",
        authHeaderName: String = "",
        hasSecret: Bool = false,
        secretHint: String = "",
        extraHeaderNames: [String] = [],
        enabled: Bool = true,
        serverEnabled: Bool = true,
        lazyLoad: Bool = true,
        approvalMode: String = McpApprovalMode.confirmWrites.rawValue,
        lastProbeStatus: String = "unknown",
        lastProbeError: String = "",
        lastProbedAt: String? = nil,
        toolCount: Int = 0,
        cachedTools: [McpToolPreviewOut] = [],
        canEdit: Bool = true,
        canDelete: Bool = true
    ) {
        self.id = id
        self.scope = scope
        self.name = name
        self.runtimeKey = runtimeKey.isEmpty ? "ext_\(name)" : runtimeKey
        self.title = title
        self.description = description
        self.transport = transport
        self.url = url
        self.authType = authType
        self.authHeaderName = authHeaderName
        self.hasSecret = hasSecret
        self.secretHint = secretHint
        self.extraHeaderNames = extraHeaderNames
        self.enabled = enabled
        self.serverEnabled = serverEnabled
        self.lazyLoad = lazyLoad
        self.approvalMode = approvalMode
        self.lastProbeStatus = lastProbeStatus
        self.lastProbeError = lastProbeError
        self.lastProbedAt = lastProbedAt
        self.toolCount = toolCount
        self.cachedTools = cachedTools
        self.canEdit = canEdit
        self.canDelete = canDelete
    }

    public var resolvedApprovalMode: McpApprovalMode {
        McpApprovalMode(rawValue: approvalMode) ?? .confirmWrites
    }

    public var resolvedTransport: McpTransport {
        McpTransport(rawValue: transport) ?? .streamableHttp
    }

    public var resolvedAuthType: McpAuthType {
        McpAuthType(rawValue: authType) ?? .none
    }
}

public struct McpServerListOut: Codable, Equatable, Sendable {
    public var builtinServers: [BuiltinMcpServerOut]
    public var externalServers: [ExternalMcpServerOut]
    public var canManageFirm: Bool

    public init(
        builtinServers: [BuiltinMcpServerOut] = [],
        externalServers: [ExternalMcpServerOut] = [],
        canManageFirm: Bool = false
    ) {
        self.builtinServers = builtinServers
        self.externalServers = externalServers
        self.canManageFirm = canManageFirm
    }
}

public struct McpServerCreateRequest: Codable, Equatable, Sendable {
    public var scope: String
    public var name: String?
    public var title: String
    public var description: String
    public var transport: String
    public var url: String
    public var authType: String
    public var authHeaderName: String
    public var secret: String?
    public var enabled: Bool
    public var lazyLoad: Bool
    public var approvalMode: String

    public init(
        scope: String = "lawyer",
        name: String? = nil,
        title: String,
        description: String = "",
        transport: String = McpTransport.streamableHttp.rawValue,
        url: String,
        authType: String = McpAuthType.none.rawValue,
        authHeaderName: String = "",
        secret: String? = nil,
        enabled: Bool = true,
        lazyLoad: Bool = true,
        approvalMode: String = McpApprovalMode.confirmWrites.rawValue
    ) {
        self.scope = scope
        self.name = name
        self.title = title
        self.description = description
        self.transport = transport
        self.url = url
        self.authType = authType
        self.authHeaderName = authHeaderName
        self.secret = secret
        self.enabled = enabled
        self.lazyLoad = lazyLoad
        self.approvalMode = approvalMode
    }
}

public struct McpServerUpdateRequest: Codable, Equatable, Sendable {
    public var title: String?
    public var description: String?
    public var transport: String?
    public var url: String?
    public var authType: String?
    public var authHeaderName: String?
    public var secret: String?
    public var clearSecret: Bool?
    public var enabled: Bool?
    public var lazyLoad: Bool?
    public var approvalMode: String?

    public init(
        title: String? = nil,
        description: String? = nil,
        transport: String? = nil,
        url: String? = nil,
        authType: String? = nil,
        authHeaderName: String? = nil,
        secret: String? = nil,
        clearSecret: Bool? = nil,
        enabled: Bool? = nil,
        lazyLoad: Bool? = nil,
        approvalMode: String? = nil
    ) {
        self.title = title
        self.description = description
        self.transport = transport
        self.url = url
        self.authType = authType
        self.authHeaderName = authHeaderName
        self.secret = secret
        self.clearSecret = clearSecret
        self.enabled = enabled
        self.lazyLoad = lazyLoad
        self.approvalMode = approvalMode
    }
}

public struct McpServerToggleRequest: Codable, Equatable, Sendable {
    public var enabled: Bool

    public init(enabled: Bool) {
        self.enabled = enabled
    }
}

public struct McpServerProbeOut: Codable, Equatable, Sendable {
    public var ok: Bool
    public var toolCount: Int
    public var error: String
    public var server: ExternalMcpServerOut

    public init(ok: Bool, toolCount: Int = 0, error: String = "", server: ExternalMcpServerOut) {
        self.ok = ok
        self.toolCount = toolCount
        self.error = error
        self.server = server
    }
}

/// 全局工具审批模式（复用后端 `AgentApprovalPolicy` 的 `*` 通配策略，零迁移）。
public enum GlobalApprovalMode: String, Codable, CaseIterable, Equatable, Sendable {
    case ask = "ask"
    case allowAll = "allow_all"

    public var displayLabel: String {
        switch self {
        case .ask: return "默认需审批"
        case .allowAll: return "放开全部权限（免审批）"
        }
    }

    public var shortLabel: String {
        switch self {
        case .ask: return "需审批"
        case .allowAll: return "免审批"
        }
    }

    public var detailText: String {
        switch self {
        case .ask:
            return "推荐默认：高风险操作、写文件与未标注外部工具执行前弹出人工确认。"
        case .allowAll:
            return "已放开全部常规审批：高风险与外部 MCP 工具直接自动放行；批量清空/全删等紧急操作仍保留二次确认底线。"
        }
    }
}

public struct GlobalApprovalModeRequest: Codable, Equatable, Sendable {
    public var mode: String

    public init(mode: String) {
        self.mode = mode
    }
}

public struct GlobalApprovalModeOut: Codable, Equatable, Sendable {
    public var mode: String
    public var criticalProtected: Bool

    public init(mode: String = GlobalApprovalMode.ask.rawValue, criticalProtected: Bool = true) {
        self.mode = mode
        self.criticalProtected = criticalProtected
    }

    public var resolvedMode: GlobalApprovalMode {
        GlobalApprovalMode(rawValue: mode) ?? .ask
    }
}

/// 外部 MCP slug 规范化辅助（对齐后端 `services/mcp_servers/validation.normalize_slug`）。
public enum McpServerSlug {
    public static func sanitize(_ raw: String) -> String {
        let lower = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        var out = ""
        var lastWasDash = false
        for scalar in lower.unicodeScalars {
            let isAllowed = (scalar.value >= 97 && scalar.value <= 122)
                || (scalar.value >= 48 && scalar.value <= 57)
                || scalar.value == 95
            if isAllowed {
                out.unicodeScalars.append(scalar)
                lastWasDash = false
            } else if !out.isEmpty && !lastWasDash {
                out.append("-")
                lastWasDash = true
            }
        }
        while out.hasSuffix("-") { out.removeLast() }
        if out.count > 48 { out = String(out.prefix(48)) }
        while out.hasSuffix("-") { out.removeLast() }
        return out
    }
}
