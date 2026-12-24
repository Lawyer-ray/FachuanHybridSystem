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

    public var percent: Int? {
        guard let used, let total, total > 0 else { return nil }
        return Int((Double(used) / Double(total) * 100).rounded())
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

// MARK: - Transcript models (shared between store & UI)

public struct SentRefMeta: Equatable, Sendable {
    public var kind: String // "contract" | "case"
    public var ownerId: Int
    public var subpath: String
    public var name: String
    public var isFolder: Bool

    public init(kind: String, ownerId: Int, subpath: String, name: String, isFolder: Bool = false) {
        self.kind = kind
        self.ownerId = ownerId
        self.subpath = subpath
        self.name = name
        self.isFolder = isFolder
    }
}

public struct SelectionQuote: Codable, Equatable, Sendable {
    public var kind: String
    public var ownerId: Int
    public var subpath: String
    public var name: String
    public var text: String

    public init(kind: String, ownerId: Int, subpath: String, name: String, text: String) {
        self.kind = kind
        self.ownerId = ownerId
        self.subpath = subpath
        self.name = name
        self.text = text
    }
}

public struct BizHint: Equatable, Sendable {
    public var kind: String
    public var title: String
    public var refId: Int

    public init(kind: String, title: String, refId: Int) {
        self.kind = kind
        self.title = title
        self.refId = refId
    }
}

public enum ChatRole: String, Codable, Sendable {
    case user
    case assistant
    case tool
}

public struct CopilotMessage: Identifiable, Equatable, Sendable {
    public enum Role: String, Sendable {
        case user
        case assistant
        case tool
    }

    public var id: String
    public var serverId: Int?
    public var role: Role
    public var content: String
    public var createdAt: Date?
    public var streaming: Bool
    public var failed: Bool
    public var truncated: Bool
    public var thinking: String
    public var thinkingDone: Bool
    public var agentKind: String?
    public var model: String?
    public var toolName: String?
    public var toolCallId: String?
    public var citations: [Citation]
    public var rating: String?
    public var refs: [SentRefMeta]
    /// 只供展示，不把历史中的 attachment_id 当成可复用的授权。
    public var attachmentNames: [String] = []
    /// 仅本地分组使用。历史不承诺返回提问 ID，不能用相同正文合并两次提问。
    var localTurn: UUID?
    public internal(set) var isLocalCopy = false
    public var quote: SelectionQuote?
    public var pageHint: String?
    public var bizHint: BizHint?
    /// `done.finish_reason`（轮级结论：ok / degraded / error / cancelled）
    public var finishReason: String?
    public var contextUsedTokens: Int?
    public var contextTotalTokens: Int?
    /// 工具行：运行态 / 起止时刻 / 入参（仅 tool 角色使用）。
    public var toolState: ToolState?
    public var toolStartedAt: Date?
    public var toolEndedAt: Date?
    public var toolArgs: JSONValue?

    public init(id: String = UUID().uuidString, serverId: Int? = nil, role: Role, content: String = "",
                createdAt: Date? = nil, streaming: Bool = false, failed: Bool = false,
                truncated: Bool = false, thinking: String = "", thinkingDone: Bool = false,
                agentKind: String? = nil, model: String? = nil, toolName: String? = nil,
                toolCallId: String? = nil, citations: [Citation] = [], rating: String? = nil,
                refs: [SentRefMeta] = [], quote: SelectionQuote? = nil, pageHint: String? = nil,
                bizHint: BizHint? = nil, finishReason: String? = nil,
                contextUsedTokens: Int? = nil, contextTotalTokens: Int? = nil,
                toolState: ToolState? = nil, toolStartedAt: Date? = nil,
                toolEndedAt: Date? = nil, toolArgs: JSONValue? = nil) {
        self.id = id
        self.serverId = serverId
        self.role = role
        self.content = content
        self.createdAt = createdAt
        self.streaming = streaming
        self.failed = failed
        self.truncated = truncated
        self.thinking = thinking
        self.thinkingDone = thinkingDone
        self.agentKind = agentKind
        self.model = model
        self.toolName = toolName
        self.toolCallId = toolCallId
        self.citations = citations
        self.rating = rating
        self.refs = refs
        self.quote = quote
        self.pageHint = pageHint
        self.bizHint = bizHint
        self.finishReason = finishReason
        self.contextUsedTokens = contextUsedTokens
        self.contextTotalTokens = contextTotalTokens
        self.toolState = toolState
        self.toolStartedAt = toolStartedAt
        self.toolEndedAt = toolEndedAt
        self.toolArgs = toolArgs
    }
}

public struct PendingApproval: Identifiable, Equatable, Sendable {
    public var approvalId: String
    public var sessionId: String?
    public var toolName: String
    public var toolArgs: [String: JSONValue]
    public var message: String
    public var riskLevel: String?
    public var needsSecondConfirmation: Bool
    public var agent: String?
    /// 离线补拉时后端给的心跳状态：true = 等待进程已死，审批可能已失效。
    public var waiterDead: Bool
    public var createdAt: String?

    public var id: String { approvalId }

    public init(approvalId: String, sessionId: String? = nil, toolName: String,
                toolArgs: [String: JSONValue] = [:], message: String = "",
                riskLevel: String? = nil, needsSecondConfirmation: Bool = false, agent: String? = nil,
                waiterDead: Bool = false, createdAt: String? = nil) {
        self.approvalId = approvalId
        self.sessionId = sessionId
        self.toolName = toolName
        self.toolArgs = toolArgs
        self.message = message
        self.riskLevel = riskLevel
        self.needsSecondConfirmation = needsSecondConfirmation
        self.agent = agent
        self.waiterDead = waiterDead
        self.createdAt = createdAt
    }
}

public struct PendingQuestion: Identifiable, Equatable, Sendable {
    public var questionId: String
    public var sessionId: String
    public var questions: [QuestionSpec]
    public var timeoutSeconds: Double?
    public var agentKind: String?
    public var submitted: String?
    /// 离线补拉（`GET /questions/pending`）返回的创建时间。
    public var createdAt: String?

    public var id: String { questionId }

    public init(questionId: String, sessionId: String, questions: [QuestionSpec],
                timeoutSeconds: Double? = nil, agentKind: String? = nil, submitted: String? = nil,
                createdAt: String? = nil) {
        self.questionId = questionId
        self.sessionId = sessionId
        self.questions = questions
        self.timeoutSeconds = timeoutSeconds
        self.agentKind = agentKind
        self.submitted = submitted
        self.createdAt = createdAt
    }
}

// MARK: - SSE events

/// 一个 SSE 帧（`id:` 行 + `data:` JSON 帧）。
public struct SSEFrame: Equatable, Sendable {
    public var id: Int?
    public var event: AgentStreamEvent

    public init(id: Int? = nil, event: AgentStreamEvent) {
        self.id = id
        self.event = event
    }
}

/// 后端 `apps/agent/sse_types.py` 的 15 种事件统一承载结构。
///
/// 用「一个 struct + 全可选字段」而不是带关联值的 enum：后端契约会加字段，
/// 结构体解码对新字段天然宽容，且 `dispatch` 只需按 `type` 分派。
public struct AgentStreamEvent: Equatable, Sendable {
    public let type: String
    public var runId: String?
    public var agent: String?
    public var parentRunId: String?
    public var sessionId: String?
    public var agents: [String]?
    public var content: String?
    public var status: String?
    public var position: Int?
    public var reason: String?
    public var toolCallId: String?
    public var name: String?
    public var arguments: JSONValue?
    public var result: String?
    public var isError: Bool?
    public var approvalId: String?
    public var toolName: String?
    public var toolArgs: [String: JSONValue]?
    public var message: String?
    public var riskLevel: String?
    public var needsSecondConfirmation: Bool?
    public var outputTokens: Int?
    public var inputTokens: Int?
    public var cacheReadTokens: Int?
    public var cacheWriteTokens: Int?
    public var questionId: String?
    public var questions: [QuestionSpec]?
    public var timeoutSeconds: Double?
    public var callId: String?
    /// `ui_snapshot_request.request_id`（原生端回执 submitUiSnapshot 用）
    public var requestId: String?
    public var action: String?
    public var route: String?
    public var phase: String?
    public var citations: [Citation]?
    public var code: String?
    public var scope: String?
    public var messageId: Int?
    public var finishReason: String?
    public var contextUsedTokens: Int?
    public var contextTotalTokens: Int?
    /// `error.detail`（可操作参数：限流等待秒数 / 后端 / 模型等）
    public var detail: [String: JSONValue]?
    /// `unknown.raw`（未识别事件的原始载荷）
    public var raw: [String: JSONValue]?

    public init(type: String) {
        self.type = type
    }
}

extension AgentStreamEvent: Decodable {
    private enum CodingKeys: String, CodingKey {
        case type, agent, content, status, position, reason, name, result, message, phase, citations, code, scope, action, route, arguments
    }

    public init(from decoder: Decoder) throws {
        let obj = try decoder.singleValueContainer().decode([String: JSONValue].self)
        func str(_ key: String) -> String? {
            guard case .string(let value)? = obj[key] else { return nil }
            return value
        }
        func int(_ key: String) -> Int? {
            guard case .int(let value)? = obj[key] else { return nil }
            return value
        }
        func double(_ key: String) -> Double? {
            switch obj[key] {
            case .double(let value)?: return value
            case .int(let value)?: return Double(value)
            default: return nil
            }
        }
        func bool(_ key: String) -> Bool? {
            guard case .bool(let value)? = obj[key] else { return nil }
            return value
        }
        func strings(_ key: String) -> [String]? {
            guard case .array(let value)? = obj[key] else { return nil }
            return value.compactMap(\.stringValue)
        }
        func object(_ key: String) -> [String: JSONValue]? {
            guard case .object(let value)? = obj[key] else { return nil }
            return value
        }
        // 嵌套模型（Citation / QuestionSpec）同样按后端 snake_case 解码：
        // 用裸 JSONDecoder() 会让 cite_no / allow_freeform 等字段静默变 nil。
        func decodeJSON<T: Decodable>(_ type: T.Type, from value: JSONValue?, as key: String) -> T? {
            guard let value else { return nil }
            guard let data = try? JSONValue.encodeValue(value),
                  let decoded = try? FachuanJSON.decoder().decode(T.self, from: data) else { return nil }
            return decoded
        }

        self.init(type: str("type") ?? "unknown")
        runId = str("run_id")
        agent = str("agent")
        parentRunId = str("parent_run_id")
        sessionId = str("session_id")
        agents = strings("agents")
        content = str("content")
        status = str("status")
        position = int("position")
        reason = str("reason")
        toolCallId = str("tool_call_id")
        name = str("name")
        arguments = obj["arguments"]
        result = str("result")
        isError = bool("is_error")
        approvalId = str("approval_id")
        toolName = str("tool_name")
        toolArgs = object("tool_args")
        message = str("message")
        riskLevel = str("risk_level")
        needsSecondConfirmation = bool("needs_second_confirmation")
        outputTokens = int("output_tokens")
        inputTokens = int("input_tokens")
        cacheReadTokens = int("cache_read_tokens")
        cacheWriteTokens = int("cache_write_tokens")
        questionId = str("question_id")
        questions = decodeJSON([QuestionSpec].self, from: obj["questions"], as: "questions")
        timeoutSeconds = double("timeout_seconds")
        callId = str("call_id")
        requestId = str("request_id")
        action = str("action")
        route = str("route")
        phase = str("phase")
        citations = decodeJSON([Citation].self, from: obj["citations"], as: "citations")
        code = str("code")
        scope = str("scope")
        messageId = int("message_id")
        finishReason = str("finish_reason")
        contextUsedTokens = int("context_used_tokens")
        contextTotalTokens = int("context_total_tokens")
        detail = object("detail")
        raw = object("raw")
    }
}

extension JSONValue {
    /// 把已解码的 JSONValue 重新编码为 Data（供二次解码嵌套模型）。
    public static func encodeValue(_ value: JSONValue) throws -> Data {
        try JSONEncoder().encode(value)
    }
}

// MARK: - JSON coding helper

public enum FachuanJSON {
    /// 后端契约全部是 snake_case；统一用 `.convertFromSnakeCase` 解码。
    public static func decoder() -> JSONDecoder {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }

    /// 请求体编码同样用 snake_case（Swift 属性 camelCase → JSON snake_case）。
    public static func encoder() -> JSONEncoder {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return encoder
    }
}

// MARK: - 域补充契约（后台任务 / 技能 / 用量 / 文件夹 / 全局搜索）

public struct BackgroundItem: Codable, Equatable, Sendable {
    public var kind: String
    public var id: String
    public var label: String
    public var status: String
    public var agent: String
    public var startedAt: String

    public init(
        kind: String,
        id: String,
        label: String = "",
        status: String = "",
        agent: String = "",
        startedAt: String = ""
    ) {
        self.kind = kind
        self.id = id
        self.label = label
        self.status = status
        self.agent = agent
        self.startedAt = startedAt
    }
}

public struct BackgroundOut: Codable, Equatable, Sendable {
    public var sessionId: String
    public var items: [BackgroundItem]
    public var running: Int

    public init(sessionId: String, items: [BackgroundItem] = [], running: Int = 0) {
        self.sessionId = sessionId
        self.items = items
        self.running = running
    }
}

public struct SkillOut: Codable, Equatable, Sendable {
    public var key: String
    public var name: String
    public var title: String
    public var description: String
    public var scope: String
    public var scopeWeight: Int
    public var source: String
    public var enabled: Bool
    public var editable: Bool
    public var version: Int
    public var status: String
    public var reviewStatus: String
    public var reviewNote: String
    public var publishedVersion: Int
    public var hasUnpublishedChanges: Bool
    public var effective: Bool
    public var canEdit: Bool
    public var canSubmit: Bool
    public var canReview: Bool
    public var canArchive: Bool
    public var canRestore: Bool
    public var canPromote: Bool

    public init(
        key: String,
        name: String,
        title: String = "",
        description: String = "",
        scope: String = "",
        scopeWeight: Int = 0,
        source: String = "",
        enabled: Bool = true,
        editable: Bool = false,
        version: Int = 0,
        status: String = "active",
        reviewStatus: String = "none",
        reviewNote: String = "",
        publishedVersion: Int = 0,
        hasUnpublishedChanges: Bool = false,
        effective: Bool = true,
        canEdit: Bool = false,
        canSubmit: Bool = false,
        canReview: Bool = false,
        canArchive: Bool = false,
        canRestore: Bool = false,
        canPromote: Bool = false
    ) {
        self.key = key
        self.name = name
        self.title = title
        self.description = description
        self.scope = scope
        self.scopeWeight = scopeWeight
        self.source = source
        self.enabled = enabled
        self.editable = editable
        self.version = version
        self.status = status
        self.reviewStatus = reviewStatus
        self.reviewNote = reviewNote
        self.publishedVersion = publishedVersion
        self.hasUnpublishedChanges = hasUnpublishedChanges
        self.effective = effective
        self.canEdit = canEdit
        self.canSubmit = canSubmit
        self.canReview = canReview
        self.canArchive = canArchive
        self.canRestore = canRestore
        self.canPromote = canPromote
    }
}

public struct SkillListOut: Codable, Equatable, Sendable {
    public var skills: [SkillOut]

    public init(skills: [SkillOut] = []) {
        self.skills = skills
    }
}

public struct SkillToggleReceipt: Codable, Equatable, Sendable {
    public var key: String
    public var enabled: Bool

    public init(key: String, enabled: Bool) {
        self.key = key
        self.enabled = enabled
    }
}

public struct SkillCreateRequest: Codable, Equatable, Sendable {
    public var name: String?
    public var title: String
    public var description: String
    public var body: String
    public var scope: String

    public init(
        name: String? = nil,
        title: String,
        description: String,
        body: String,
        scope: String = "lawyer"
    ) {
        self.name = name
        self.title = title
        self.description = description
        self.body = body
        self.scope = scope
    }
}

/// 从本地 `SKILL.md` / `.md` 文件解析出的待安装技能草稿。
public struct ParsedSkillDraft: Equatable, Sendable {
    public var name: String
    public var title: String
    public var description: String
    public var body: String
    public var sourceFilename: String?

    public init(
        name: String,
        title: String,
        description: String,
        body: String,
        sourceFilename: String? = nil
    ) {
        self.name = name
        self.title = title
        self.description = description
        self.body = body
        self.sourceFilename = sourceFilename
    }
}

public enum SkillImportError: LocalizedError, Equatable, Sendable {
    case skillFileNotFoundInFolder
    case unreadableFile
    case emptyContent

    public var errorDescription: String? {
        switch self {
        case .skillFileNotFoundInFolder:
            return "所选文件夹内未找到 SKILL.md 文件"
        case .unreadableFile:
            return "无法读取所选技能文件（请确认是 UTF-8 编码的 Markdown 文件）"
        case .emptyContent:
            return "所选技能文件内容为空"
        }
    }
}

/// 解析标准 `SKILL.md`（YAML frontmatter + Markdown 正文）并规范化为后端 `/api/v1/agent/skills` 可直接接收的草稿。
public enum SkillMarkdownParser {
    public static func loadFromLocalURL(_ url: URL) throws -> ParsedSkillDraft {
        let accessed = url.startAccessingSecurityScopedResource()
        defer { if accessed { url.stopAccessingSecurityScopedResource() } }

        var isDirectory: ObjCBool = false
        let exists = FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory)
        guard exists else { throw SkillImportError.unreadableFile }

        let targetFile: URL
        let suggestedName: String
        if isDirectory.boolValue {
            let candidates = ["SKILL.md", "skill.md", "Skill.md"]
            guard let found = candidates
                .map({ url.appendingPathComponent($0) })
                .first(where: { FileManager.default.fileExists(atPath: $0.path) }) else {
                throw SkillImportError.skillFileNotFoundInFolder
            }
            targetFile = found
            suggestedName = url.lastPathComponent
        } else {
            targetFile = url
            let fileName = url.lastPathComponent
            if fileName.lowercased() == "skill.md" {
                suggestedName = url.deletingLastPathComponent().lastPathComponent
            } else {
                suggestedName = url.deletingPathExtension().lastPathComponent
            }
        }

        guard let data = try? Data(contentsOf: targetFile),
              let raw = String(data: data, encoding: .utf8) else {
            throw SkillImportError.unreadableFile
        }
        let cleaned = raw.replacingOccurrences(of: "\u{FEFF}", with: "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty else { throw SkillImportError.emptyContent }

        var draft = parse(markdown: cleaned, suggestedName: suggestedName)
        draft.sourceFilename = targetFile.lastPathComponent
        return draft
    }

    public static func parse(markdown raw: String, suggestedName: String? = nil) -> ParsedSkillDraft {
        let normalized = raw
            .replacingOccurrences(of: "\u{FEFF}", with: "")
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
            .trimmingCharacters(in: .whitespacesAndNewlines)

        let (frontmatter, bodyText) = extractFrontmatter(from: normalized)
        let body = bodyText.trimmingCharacters(in: .whitespacesAndNewlines)

        let rawName = frontmatter["name"] ?? suggestedName ?? ""
        let slug = sanitizeSlug(rawName)
        let headingTitle = firstMarkdownHeading(in: body)
        let title = firstNonEmpty([frontmatter["title"], headingTitle, rawName, slug])
            .trimmingCharacters(in: .whitespacesAndNewlines)

        let rawDesc = frontmatter["description"] ?? firstParagraph(in: body)
        let singleLineDesc = collapseSingleLine(rawDesc, maxLength: 180)

        return ParsedSkillDraft(
            name: slug,
            title: String(title.prefix(64)),
            description: singleLineDesc,
            body: body.isEmpty ? normalized : body
        )
    }

    public static func sanitizeSlug(_ raw: String) -> String {
        let lower = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        var out = ""
        var lastWasDash = false
        for scalar in lower.unicodeScalars {
            let isAlnum = (scalar.value >= 97 && scalar.value <= 122) || (scalar.value >= 48 && scalar.value <= 57)
            if isAlnum {
                out.unicodeScalars.append(scalar)
                lastWasDash = false
            } else if !out.isEmpty && !lastWasDash {
                out.append("-")
                lastWasDash = true
            }
        }
        while out.hasSuffix("-") { out.removeLast() }
        if out.count > 64 { out = String(out.prefix(64)) }
        while out.hasSuffix("-") { out.removeLast() }
        return out
    }

    private static func extractFrontmatter(from text: String) -> ([String: String], String) {
        let lines = text.components(separatedBy: "\n")
        guard lines.first?.trimmingCharacters(in: .whitespaces) == "---" else {
            return ([:], text)
        }
        guard let closingIdx = lines.dropFirst().firstIndex(where: {
            let t = $0.trimmingCharacters(in: .whitespaces)
            return t == "---" || t == "..."
        }) else {
            return ([:], text)
        }

        let fmLines = Array(lines[1..<closingIdx])
        let rest = lines[(closingIdx + 1)...].joined(separator: "\n")
        var fields: [String: String] = [:]

        var index = 0
        while index < fmLines.count {
            let line = fmLines[index]
            guard let colon = line.firstIndex(of: ":"), !line.hasPrefix(" "), !line.hasPrefix("\t") else {
                index += 1
                continue
            }
            let key = String(line[..<colon]).trimmingCharacters(in: .whitespaces).lowercased()
            let after = String(line[line.index(after: colon)...]).trimmingCharacters(in: .whitespaces)
            if after == "|" || after == ">" || after == "|-" || after == ">-" || after.isEmpty {
                var block: [String] = []
                index += 1
                while index < fmLines.count {
                    let sub = fmLines[index]
                    if sub.hasPrefix(" ") || sub.hasPrefix("\t") {
                        block.append(sub.trimmingCharacters(in: .whitespaces))
                        index += 1
                    } else if sub.trimmingCharacters(in: .whitespaces).isEmpty {
                        index += 1
                    } else {
                        break
                    }
                }
                if !block.isEmpty {
                    fields[key] = block.joined(separator: " ")
                }
            } else {
                fields[key] = stripQuotes(after)
                index += 1
            }
        }
        return (fields, rest)
    }

    private static func stripQuotes(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespaces)
        if trimmed.count >= 2,
           ((trimmed.hasPrefix("\"") && trimmed.hasSuffix("\""))
            || (trimmed.hasPrefix("'") && trimmed.hasSuffix("'"))) {
            return String(trimmed.dropFirst().dropLast())
        }
        return trimmed
    }

    private static func firstMarkdownHeading(in body: String) -> String? {
        for line in body.components(separatedBy: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.hasPrefix("#") {
                let heading = trimmed.drop(while: { $0 == "#" }).trimmingCharacters(in: .whitespaces)
                if !heading.isEmpty { return heading }
            }
        }
        return nil
    }

    private static func firstParagraph(in body: String) -> String {
        var buffer: [String] = []
        for line in body.components(separatedBy: "\n") {
            let trimmed = line.trimmingCharacters(in: .whitespaces)
            if trimmed.isEmpty {
                if !buffer.isEmpty { break }
                continue
            }
            if trimmed.hasPrefix("#") || trimmed.hasPrefix("```") {
                if !buffer.isEmpty { break }
                continue
            }
            buffer.append(trimmed)
        }
        return buffer.joined(separator: " ")
    }

    private static func collapseSingleLine(_ raw: String, maxLength: Int) -> String {
        let collapsed = raw
            .replacingOccurrences(of: "\n", with: " ")
            .replacingOccurrences(of: "\r", with: " ")
            .split(whereSeparator: { $0.isWhitespace })
            .joined(separator: " ")
        if collapsed.count <= maxLength { return collapsed }
        return String(collapsed.prefix(maxLength))
    }

    private static func firstNonEmpty(_ candidates: [String?]) -> String {
        for candidate in candidates {
            if let value = candidate?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty {
                return value
            }
        }
        return ""
    }
}

public struct UsageSummary: Codable, Equatable, Sendable {
    public var runs: Int
    public var okRuns: Int
    public var errorRuns: Int
    public var cancelledRuns: Int
    public var inputTokens: Int
    public var outputTokens: Int
    public var totalTokens: Int
    public var cacheReadTokens: Int
    public var cacheWriteTokens: Int
    public var cacheHitRate: Double
    public var toolCalls: Int
    public var avgDurationMs: Double
    public var errorRate: Double
    public var monthTokens: Int
    public var budgetTokens: Int
    public var budgetWarn: Bool

    public init(
        runs: Int = 0,
        okRuns: Int = 0,
        errorRuns: Int = 0,
        cancelledRuns: Int = 0,
        inputTokens: Int = 0,
        outputTokens: Int = 0,
        totalTokens: Int = 0,
        cacheReadTokens: Int = 0,
        cacheWriteTokens: Int = 0,
        cacheHitRate: Double = 0,
        toolCalls: Int = 0,
        avgDurationMs: Double = 0,
        errorRate: Double = 0,
        monthTokens: Int = 0,
        budgetTokens: Int = 0,
        budgetWarn: Bool = false
    ) {
        self.runs = runs
        self.okRuns = okRuns
        self.errorRuns = errorRuns
        self.cancelledRuns = cancelledRuns
        self.inputTokens = inputTokens
        self.outputTokens = outputTokens
        self.totalTokens = totalTokens
        self.cacheReadTokens = cacheReadTokens
        self.cacheWriteTokens = cacheWriteTokens
        self.cacheHitRate = cacheHitRate
        self.toolCalls = toolCalls
        self.avgDurationMs = avgDurationMs
        self.errorRate = errorRate
        self.monthTokens = monthTokens
        self.budgetTokens = budgetTokens
        self.budgetWarn = budgetWarn
    }
}

public struct AgentTaskReceipt: Codable, Equatable, Sendable {
    public var sessionId: String
    public var taskId: String
    public var taskState: String
    public var title: String

    public init(sessionId: String, taskId: String, taskState: String, title: String = "") {
        self.sessionId = sessionId
        self.taskId = taskId
        self.taskState = taskState
        self.title = title
    }
}

public struct TaskCancelReceipt: Codable, Equatable, Sendable {
    public var success: Bool
    public var taskState: String
    public var message: String

    public init(success: Bool, taskState: String = "", message: String = "") {
        self.success = success
        self.taskState = taskState
        self.message = message
    }
}

public struct FolderEntry: Codable, Equatable, Sendable {
    public var name: String
    public var subpath: String

    public init(name: String, subpath: String) {
        self.name = name
        self.subpath = subpath
    }
}

public struct FolderFileEntry: Codable, Equatable, Sendable {
    public var name: String
    public var subpath: String
    public var size: Int
    public var modifiedAt: String

    public init(name: String, subpath: String, size: Int = 0, modifiedAt: String = "") {
        self.name = name
        self.subpath = subpath
        self.size = size
        self.modifiedAt = modifiedAt
    }
}

public struct FolderEntries: Codable, Equatable, Sendable {
    public var browsable: Bool
    public var message: String?
    public var pathDisplay: String
    public var subpath: String
    public var parentSubpath: String
    public var folders: [FolderEntry]
    public var files: [FolderFileEntry]

    public init(
        browsable: Bool,
        message: String? = nil,
        pathDisplay: String = "",
        subpath: String = "",
        parentSubpath: String = "",
        folders: [FolderEntry] = [],
        files: [FolderFileEntry] = []
    ) {
        self.browsable = browsable
        self.message = message
        self.pathDisplay = pathDisplay
        self.subpath = subpath
        self.parentSubpath = parentSubpath
        self.folders = folders
        self.files = files
    }
}

public struct SearchResultItem: Codable, Equatable, Sendable {
    public var id: Int
    public var title: String
    public var subtitle: String
    public var side: String
    public var caseType: String
    public var contractId: Int?
    public var contractName: String

    public init(
        id: Int,
        title: String,
        subtitle: String = "",
        side: String = "",
        caseType: String = "",
        contractId: Int? = nil,
        contractName: String = ""
    ) {
        self.id = id
        self.title = title
        self.subtitle = subtitle
        self.side = side
        self.caseType = caseType
        self.contractId = contractId
        self.contractName = contractName
    }
}

public struct GlobalSearchResult: Codable, Equatable, Sendable {
    public var clients: [SearchResultItem]
    public var cases: [SearchResultItem]
    public var contracts: [SearchResultItem]
    public var inbox: [SearchResultItem]
    public var courtSms: [SearchResultItem]
    public var contacts: [SearchResultItem]

    public init(
        clients: [SearchResultItem] = [],
        cases: [SearchResultItem] = [],
        contracts: [SearchResultItem] = [],
        inbox: [SearchResultItem] = [],
        courtSms: [SearchResultItem] = [],
        contacts: [SearchResultItem] = []
    ) {
        self.clients = clients
        self.cases = cases
        self.contracts = contracts
        self.inbox = inbox
        self.courtSms = courtSms
        self.contacts = contacts
    }
}

// MARK: - 原件下载（folder-file）与微信来件（wechat-intake）

public struct DownloadedFolderFile: Equatable, Sendable {
    public var loadID: UUID
    public var data: Data
    public var filename: String
    public var mimeType: String
    public var lastModified: String?
    public var isDangerousInline: Bool

    public init(
        loadID: UUID = UUID(),
        data: Data,
        filename: String,
        mimeType: String,
        lastModified: String? = nil,
        isDangerousInline: Bool = false
    ) {
        self.loadID = loadID
        self.data = data
        self.filename = filename
        self.mimeType = mimeType
        self.lastModified = lastModified
        self.isDangerousInline = isDangerousInline
    }
}

public struct WeChatIntakeRecord: Codable, Equatable, Sendable, Identifiable {
    public var id: Int
    public var messageKey: String
    public var username: String
    public var localId: Int
    public var fileTitle: String
    public var filePath: String
    public var fileExt: String
    public var messageTimestamp: Int
    public var status: String
    public var clientId: Int?
    public var clientName: String
    public var contractId: Int?
    public var contractName: String
    public var contractLogId: Int?
    public var reviewTaskId: String?
    public var folderSubpath: String
    public var errorMessage: String
    public var createdAt: String

    public init(
        id: Int,
        messageKey: String = "",
        username: String = "",
        localId: Int = 0,
        fileTitle: String = "",
        filePath: String = "",
        fileExt: String = "",
        messageTimestamp: Int = 0,
        status: String = "",
        clientId: Int? = nil,
        clientName: String = "",
        contractId: Int? = nil,
        contractName: String = "",
        contractLogId: Int? = nil,
        reviewTaskId: String? = nil,
        folderSubpath: String = "",
        errorMessage: String = "",
        createdAt: String = ""
    ) {
        self.id = id
        self.messageKey = messageKey
        self.username = username
        self.localId = localId
        self.fileTitle = fileTitle
        self.filePath = filePath
        self.fileExt = fileExt
        self.messageTimestamp = messageTimestamp
        self.status = status
        self.clientId = clientId
        self.clientName = clientName
        self.contractId = contractId
        self.contractName = contractName
        self.contractLogId = contractLogId
        self.reviewTaskId = reviewTaskId
        self.folderSubpath = folderSubpath
        self.errorMessage = errorMessage
        self.createdAt = createdAt
    }
}

public struct WeChatIntakeRecordsPage: Codable, Equatable, Sendable {
    public var total: Int
    public var items: [WeChatIntakeRecord]

    public init(total: Int = 0, items: [WeChatIntakeRecord] = []) {
        self.total = total
        self.items = items
    }
}

public struct AgentBotSummary: Codable, Equatable, Sendable, Identifiable {
    public var botId: String
    public var name: String
    public var agentKind: String
    public var model: String
    public var scopeOrigin: String
    public var scopeRefId: Int?
    public var scopeTitle: String
    public var approvalTier: String
    public var skills: [String]
    public var instructions: String
    public var isBuiltin: Bool
    public var ownerId: Int?
    public var createdAt: String
    public var updatedAt: String

    public var id: String { botId }

    public init(
        botId: String,
        name: String,
        agentKind: String = "pi",
        model: String = "",
        scopeOrigin: String = "",
        scopeRefId: Int? = nil,
        scopeTitle: String = "",
        approvalTier: String = "",
        skills: [String] = [],
        instructions: String = "",
        isBuiltin: Bool = false,
        ownerId: Int? = nil,
        createdAt: String = "",
        updatedAt: String = ""
    ) {
        self.botId = botId
        self.name = name
        self.agentKind = agentKind
        self.model = model
        self.scopeOrigin = scopeOrigin
        self.scopeRefId = scopeRefId
        self.scopeTitle = scopeTitle
        self.approvalTier = approvalTier
        self.skills = skills
        self.instructions = instructions
        self.isBuiltin = isBuiltin
        self.ownerId = ownerId
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }
}
