import Foundation

// MARK: - Auth

public struct TokenPair: Codable, Equatable, Sendable {
    public var access: String
    public var refresh: String

    public init(access: String, refresh: String) {
        self.access = access
        self.refresh = refresh
    }
}

public struct LoginResponse: Codable, Equatable, Sendable {
    public var access: String
    public var refresh: String
    public var username: String?
}

/// `POST /organization/register` 的响应（对齐生成物 `RegisterOut`）。
///
/// 业务失败（`success=false`）也是 HTTP 200，必须看 `success` 而不是状态码；
/// `requiresApproval=true` 表示账号已创建但未激活，需要管理员审批后才能登录；
/// 首位用户注册即激活（`requiresApproval=false`），随后可直接走登录链路。
public struct RegisterResponse: Codable, Equatable, Sendable {
    public var success: Bool
    public var user: LawyerUser?
    public var requiresApproval: Bool
    public var setupInProgress: Bool
    public var message: String

    public init(
        success: Bool,
        user: LawyerUser? = nil,
        requiresApproval: Bool = true,
        setupInProgress: Bool = false,
        message: String = ""
    ) {
        self.success = success
        self.user = user
        self.requiresApproval = requiresApproval
        self.setupInProgress = setupInProgress
        self.message = message
    }

    private enum CodingKeys: String, CodingKey {
        case success, user, requiresApproval, setupInProgress, message
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        success = try container.decode(Bool.self, forKey: .success)
        user = try container.decodeIfPresent(LawyerUser.self, forKey: .user)
        // 后端 schema 带默认值，但省略字段时仍应按默认语义解码，而不是整包判失败。
        requiresApproval = try container.decodeIfPresent(Bool.self, forKey: .requiresApproval) ?? true
        setupInProgress = try container.decodeIfPresent(Bool.self, forKey: .setupInProgress) ?? false
        message = try container.decodeIfPresent(String.self, forKey: .message) ?? ""
    }
}

public struct LawyerUser: Codable, Equatable, Sendable {
    public var id: Int?
    public var username: String
    public var realName: String?
    public var phone: String?
    public var isAdmin: Bool?
    public var isActive: Bool?
    public var avatarUrl: String?

    public init(id: Int? = nil, username: String, realName: String? = nil, phone: String? = nil,
                isAdmin: Bool? = nil, isActive: Bool? = nil, avatarUrl: String? = nil) {
        self.id = id
        self.username = username
        self.realName = realName
        self.phone = phone
        self.isAdmin = isAdmin
        self.isActive = isActive
        self.avatarUrl = avatarUrl
    }
}

public struct TokenRefreshResponse: Codable, Equatable, Sendable {
    /// 后端 schema 里 `access` 可为 null（`str | None`），刷新失败时可能为 null。
    public var access: String?
    public var refresh: String?
}

// MARK: - Agent sessions / messages

public struct AgentSession: Codable, Equatable, Identifiable, Sendable {
    public var sessionId: String
    public var title: String
    public var status: String
    public var llmModel: String
    public var agentKind: String
    public var botId: String?
    public var origin: String?
    public var caseId: Int?
    public var contractId: Int?
    public var scopeName: String?
    public var taskState: String?
    public var taskId: String?
    public var taskFinishedAt: String?
    public var taskError: String?
    public var createdAt: String
    public var updatedAt: String

    public var id: String { sessionId }

    public init(sessionId: String, title: String = "", status: String = "", llmModel: String = "",
                agentKind: String = "pi", botId: String? = nil, origin: String? = nil,
                caseId: Int? = nil, contractId: Int? = nil, scopeName: String? = nil,
                taskState: String? = nil, taskId: String? = nil, taskFinishedAt: String? = nil,
                taskError: String? = nil,
                createdAt: String = "", updatedAt: String = "") {
        self.sessionId = sessionId
        self.title = title
        self.status = status
        self.llmModel = llmModel
        self.agentKind = agentKind
        self.botId = botId
        self.origin = origin
        self.caseId = caseId
        self.contractId = contractId
        self.scopeName = scopeName
        self.taskState = taskState
        self.taskId = taskId
        self.taskFinishedAt = taskFinishedAt
        self.taskError = taskError
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }
}

public struct AgentHistoryMessage: Codable, Equatable, Sendable {
    public var messageId: Int
    public var role: String
    public var content: String
    public var toolName: String
    public var agentKind: String?
    public var rating: String?
    public var createdAt: String
    public var metadata: [String: JSONValue]?

    public init(messageId: Int, role: String, content: String, toolName: String = "",
                agentKind: String? = nil, rating: String? = nil, createdAt: String = "",
                metadata: [String: JSONValue]? = nil) {
        self.messageId = messageId
        self.role = role
        self.content = content
        self.toolName = toolName
        self.agentKind = agentKind
        self.rating = rating
        self.createdAt = createdAt
        self.metadata = metadata
    }
}

public struct AgentSpec: Codable, Equatable, Sendable {
    public var kind: String
    public var model: String?
    /// 思考档位（off/low/high/xhigh/max；nil = 平台默认）。
    public var thinkingLevel: String?

    public init(kind: String, model: String? = nil, thinkingLevel: String? = nil) {
        self.kind = kind
        self.model = model
        self.thinkingLevel = thinkingLevel
    }
}

public struct BackendCapabilities: Codable, Equatable, Sendable {
    public var streaming: Bool?
    public var toolCalls: Bool?
    public var approval: Bool?
    public var compaction: Bool?
    public var manualCompaction: Bool?
    public var steer: Bool?
    public var concurrentInSession: Bool?
    public var skillDelivery: String?
}

public struct BackendOption: Codable, Equatable, Identifiable, Sendable {
    public var kind: String
    public var label: String
    public var description: String
    public var available: Bool
    public var reason: String
    public var capabilities: BackendCapabilities?
    public var models: [String]?
    public var defaultModel: String?
    public var modelsAgeSeconds: Int?
    public var modelsStale: Bool?
    public var action: String?
    public var actionLabel: String?
    /// 可选思考档位（后端 `gateway_profile.selectable_efforts()`，如 off/low/high/xhigh/max）。
    public var thinkingLevels: [String]?

    public var id: String { kind }
}

/// 新建会话的归属范围（通用 / 项目=合同 / 子项目=案件）。
public struct SessionScope: Codable, Equatable, Sendable {
    public enum Kind: String, Codable, Sendable {
        case chat
        case contract
        case caseGroup = "case"
    }

    public var kind: Kind
    public var refId: Int?
    public var title: String

    public init(kind: Kind, refId: Int? = nil, title: String = "") {
        self.kind = kind
        self.refId = refId
        self.title = title
    }

    public static let chat = SessionScope(kind: .chat)

    /// 后端 `SessionIn` 的 origin 值
    public var origin: String {
        switch kind {
        case .chat: return "chat"
        case .contract: return "contract"
        case .caseGroup: return "case"
        }
    }
}

/// 项目（合同）或子项目（案件）的选项（新建会话选择归属时用）。
public struct ScopeOption: Codable, Equatable, Identifiable, Sendable {
    public var id: String
    public var kind: String // "contract" | "case"
    public var name: String
    public var contractId: Int?
    public var status: String?

    public init(id: String, kind: String, name: String, contractId: Int? = nil, status: String? = nil) {
        self.id = id
        self.kind = kind
        self.name = name
        self.contractId = contractId
        self.status = status
    }
}

/// 上下文水位（来自 `done` 事件或 `GET /sessions/{id}/stats`；未知为 nil）。
public struct ContextUsage: Equatable, Sendable {
    public var used: Int?
    public var total: Int?

    public init(used: Int? = nil, total: Int? = nil) {
        self.used = used
        self.total = total
    }

    /// 整数百分比（MAC-R1-004）：非零真实用量不足 1% 时至少显示 1%，不再把 0.2% 四舍五入成 0%（圆环会画成空环）。
    /// `used == 0` 仍为 0；`used < 0` 夹到 0；≥1% 维持既有四舍五入（如 1/3 → 33）；
    /// 超过 100% 保持真实值（不夹顶，交由 UI 绘制时 clamp）。`total <= 0` 或任一未知仍为 nil。
    public var percent: Int? {
        guard let used, let total, total > 0 else { return nil }
        guard used > 0 else { return 0 }
        let raw = Double(used) / Double(total) * 100
        if raw < 1 { return 1 }
        return Int(raw.rounded())
    }

    /// 仅 used/total 均已知时给出真实用量；未知返回 nil，绝不补 0。
    public var tokenDetailText: String? {
        guard let used, let total, total > 0 else { return nil }
        return "\(used) / \(total) tokens"
    }
}

public struct SteerReceipt: Codable, Equatable, Sendable {
    public var success: Bool
    public var disposition: String

    public init(success: Bool, disposition: String) {
        self.success = success
        self.disposition = disposition
    }
}

public struct ClearQueueReceipt: Codable, Equatable, Sendable {
    public var success: Bool
    public var messages: [String]

    public init(success: Bool, messages: [String]) {
        self.success = success
        self.messages = messages
    }
}

public struct ToolCancelReceipt: Codable, Equatable, Sendable {
    public var ok: Bool
    public var reason: String
    public var toolCallId: String

    public init(ok: Bool, reason: String = "", toolCallId: String = "") {
        self.ok = ok
        self.reason = reason
        self.toolCallId = toolCallId
    }
}

/// 工具调用运行态（对齐 Web `ToolRunState.toolState` 六态）。
public enum ToolState: String, Codable, Sendable {
    case preparing
    case running
    case paused
    case ok
    case error
    case stopped
}

/// 重生成 / 续写模式（后端 `RegenerateIn.mode`）。
public enum RegenerateMode: String, Codable, Sendable {
    case regenerate
    case `continue`
}

public struct CompactReceipt: Codable, Equatable, Sendable {
    public var compacted: Bool
    public var contextUsedTokens: Int?
    public var contextTotalTokens: Int?
}

public struct SessionStats: Codable, Equatable, Sendable {
    public var outputTokens: Int
    public var inputTokens: Int
    public var cacheReadTokens: Int
    public var cacheWriteTokens: Int
    public var contextUsedTokens: Int?
    public var contextTotalTokens: Int?
    public var contextPercent: Double?
}

/// 待发送附件（带真实文件名与 MIME —— 后端按扩展名白名单校验，写死名字会被 400）。
public struct OutgoingAttachment: Identifiable, Equatable, Sendable {
    public var id: String
    public var filename: String
    public var mime: String
    public var data: Data

    public init(id: String = UUID().uuidString, filename: String, mime: String, data: Data) {
        self.id = id
        self.filename = filename
        self.mime = mime
        self.data = data
    }
}

public struct AttachmentReceipt: Codable, Equatable, Sendable {
    public var attachmentId: String
    public var filename: String
    public var size: Int
    public var mime: String
    /// 引用型附件（拖拽绑定文件夹文件）的归属：合同或案件 + 相对路径；上传型为 nil。
    public var refOwnerKind: String?
    public var refContractId: Int?
    public var refSubpath: String?

    public init(
        attachmentId: String,
        filename: String,
        size: Int,
        mime: String,
        refOwnerKind: String? = nil,
        refContractId: Int? = nil,
        refSubpath: String? = nil
    ) {
        self.attachmentId = attachmentId
        self.filename = filename
        self.size = size
        self.mime = mime
        self.refOwnerKind = refOwnerKind
        self.refContractId = refContractId
        self.refSubpath = refSubpath
    }
}

public struct AbortReceipt: Codable, Equatable, Sendable {
    public var success: Bool
    public var disposition: String
}

public struct RatingReceipt: Codable, Equatable, Sendable {
    public var messageId: Int
    public var rating: String
}

public struct ApprovalDecideResult: Codable, Equatable, Sendable {
    public var success: Bool
    public var approved: Bool
    public var error: String?
}

public struct QuestionAnswerItem: Codable, Equatable, Sendable {
    public var id: String
    public var selections: [String]
    public var text: String
    public var comment: String

    public init(id: String, selections: [String] = [], text: String = "", comment: String = "") {
        self.id = id
        self.selections = selections
        self.text = text
        self.comment = comment
    }
}

public struct QuestionAnswerReceipt: Codable, Equatable, Sendable {
    public var success: Bool
    public var accepted: Bool?
    public var note: String?
    public var error: String?
}

// MARK: - Citations / questions

public struct Citation: Codable, Equatable, Sendable {
    public var citeNo: Int
    public var kind: String
    public var refId: Int?
    public var name: String
    public var page: Int?
    public var clause: String?
    public var chunkId: Int?
    public var attachmentId: String?
    public var text: String?
    public var keywords: [String]?
}

public struct QuestionOption: Codable, Equatable, Sendable {
    public var label: String
    public var description: String?
}

public struct QuestionSpec: Codable, Equatable, Sendable {
    public var id: String
    public var question: String
    public var context: String?
    public var options: [QuestionOption]?
    public var allowFreeform: Bool?
    public var allowMultiple: Bool?
    public var allowComment: Bool?
}
