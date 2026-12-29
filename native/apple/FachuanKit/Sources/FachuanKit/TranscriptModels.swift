import Foundation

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

/// 历史提问里的附件引用：`[已上传附件：name (attachment_id=…)]` 的解析结果。
///
/// `attachmentId` 只作**当前会话内**的下载标识（后端按登录用户 + 会话归属校验），
/// 不作为可复用授权：不能用于跨会话读取，也不能拿来重新发送/重新绑定上传。
public struct SentAttachmentRef: Codable, Equatable, Sendable {
    public var attachmentId: String
    public var name: String

    public init(attachmentId: String, name: String) {
        self.attachmentId = attachmentId
        self.name = name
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
    /// 历史附件引用（名称 + 下载标识）。`attachmentId` 仅作当前会话下载标识，
    /// 不作为可复用授权；`attachmentNames` 保留供展示与材料清单兼容。
    public var attachmentRefs: [SentAttachmentRef] = []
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

// MARK: - Structured Activity Work Report (aligns with apps/agent/sse_types.py WorkReport)

public struct WorkStep: Codable, Equatable, Sendable {
    public var label: String
    public var state: String

    public init(label: String, state: String) {
        self.label = label
        self.state = state
    }
}

public struct WorkDelivery: Codable, Equatable, Sendable {
    public var artifactId: String
    public var filename: String
    public var size: Int

    public init(artifactId: String, filename: String, size: Int) {
        self.artifactId = artifactId
        self.filename = filename
        self.size = size
    }
}

public struct WorkCheckedQuote: Codable, Equatable, Sendable {
    public var citeNo: Int
    public var quote: String

    public init(citeNo: Int, quote: String) {
        self.citeNo = citeNo
        self.quote = quote
    }
}

public struct WorkRenewalCheck: Codable, Equatable, Sendable {
    public var dates: [String]
    public var conflicts: [String]
    public var missing: [String]
    public var blocked: Bool
    public var degraded: Bool

    public init(
        dates: [String] = [],
        conflicts: [String] = [],
        missing: [String] = [],
        blocked: Bool = false,
        degraded: Bool = false
    ) {
        self.dates = dates
        self.conflicts = conflicts
        self.missing = missing
        self.blocked = blocked
        self.degraded = degraded
    }
}

public struct WorkReport: Codable, Equatable, Sendable {
    public var topic: String
    public var steps: [WorkStep]
    public var artifacts: [WorkDelivery]
    public var quotes: [WorkCheckedQuote]
    public var renewal: WorkRenewalCheck?
    public var notice: String
    public var resumed: Bool

    public init(
        topic: String,
        steps: [WorkStep] = [],
        artifacts: [WorkDelivery] = [],
        quotes: [WorkCheckedQuote] = [],
        renewal: WorkRenewalCheck? = nil,
        notice: String = "",
        resumed: Bool = false
    ) {
        self.topic = topic
        self.steps = steps
        self.artifacts = artifacts
        self.quotes = quotes
        self.renewal = renewal
        self.notice = notice
        self.resumed = resumed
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
    /// `ui_snapshot_request.page`（期望读取的页面标识，nil 表示当前已挂载页面）
    public var page: String?
    /// `activity.work`（结构化工作进展与交付产物清单）
    public var work: WorkReport?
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
    /// `device_tool_call.requires_approval`（MAC-15：本机白名单工具必须弹确认条）
    public var requiresApproval: Bool?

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
        page = str("page")
        work = decodeJSON(WorkReport.self, from: obj["work"], as: "work")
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
        requiresApproval = bool("requires_approval")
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
