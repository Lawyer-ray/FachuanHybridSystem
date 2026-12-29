import Foundation

// MARK: - Errors

public enum FachuanAPIError: Error, Equatable, Sendable, LocalizedError {
    case unauthorized
    case accessVerificationRequired
    case http(status: Int, body: String)
    case invalidResponse
    case decoding(String)
    /// 传输失败保留原始 `URLError.Code` 供上层做结构化分类（如 `TaskMonitor`）；
    /// 既有调用方仍可写 `.network("消息")`，`urlErrorCode` 默认为 nil。
    case network(String, urlErrorCode: URLError.Code? = nil)
    case cancelled

    public var errorDescription: String? {
        switch self {
        case .unauthorized:
            return "登录已过期，请重新登录"
        case .accessVerificationRequired:
            return "请先在 Web 中完成 Cloudflare 访问验证，再返回登录。"
        case .http(let status, _):
            // 不把服务端响应体回显到界面/截图（可能含业务参数）；body 仅供调试。
            return "请求失败（HTTP \(status)）"
        case .invalidResponse:
            return "服务器返回了无法识别的响应"
        case .decoding(let message):
            return "解析响应失败：\(message)"
        case .network(let message, _):
            return "网络错误：\(message)"
        case .cancelled:
            return "已取消"
        }
    }
}

// MARK: - Token storage contract

/// 请求只需要读和单飞刷新。登录代次失效时可以在发送（包括 401 重放）前直接取消。
public protocol RequestCredentials: Sendable {
    func accessToken() async throws -> String?
    func refreshTokens() async throws -> TokenPair
}

/// Token 读写与单飞刷新（由 `AuthManager` 实现；WebView 桥与 API 客户端共用同一实例）。
public protocol TokenStore: RequestCredentials {
    func accessToken() async -> String?
    func refreshToken() async -> String?
    func save(tokens: TokenPair) async
    func clear() async
    /// 单飞刷新：并发调用只发一次 `/token/refresh`。
    /// 后端 refresh 轮换 + 黑名单（见 frontend/src/lib/api.ts:67），所以**只能有一个刷新方**。
    func refreshTokens() async throws -> TokenPair
}

// MARK: - Copilot API contract

/// `/api/v1/agent/**` 全部端点。由 `LiveCopilotAPI`（kit-net lane 实现）提供，
/// `CopilotStore`（kit-state lane 消费）只依赖本协议。
public protocol CopilotAPI: Sendable {
    // 会话
    func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession]
    func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession
    /// 兼容便捷：建通用会话
    func renameSession(sessionId: String, title: String) async throws -> AgentSession
    func deleteSession(sessionId: String) async throws -> Int
    func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage]
    func fetchBackends() async throws -> [BackendOption]
    func sessionStats(sessionId: String) async throws -> SessionStats
    func compact(sessionId: String) async throws -> CompactReceipt
    /// 新建会话归属候选：项目（合同）与子项目（案件）。
    func fetchScopeOptions() async throws -> [ScopeOption]

    // 运行中控制（对齐 Web steer / follow-up / queue / abort）
    /// 运行中插话：本轮工具调用后、下次模型调用前生效。
    func steer(sessionId: String, message: String) async throws -> SteerReceipt
    /// 本轮结束后自动续跑这条消息。
    func followUp(sessionId: String, message: String) async throws -> SteerReceipt
    /// 撤回已排队的插话 / 追问。
    func clearQueue(sessionId: String) async throws -> ClearQueueReceipt
    /// 单点取消一个运行中的工具调用（不影响整轮）。
    func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt
    /// 断线重连：回放 `lastEventId` 之后的控制帧（无 Redis 时返回空）。
    func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent]

    // 对话流
    /// `POST /agent/sessions/{id}/messages`，返回逐帧 SSE 流。
    /// 非 2xx 抛 `FachuanAPIError`；用户点「停止」时取消调用方的 Task 即可。
    func sendMessage(
        sessionId: String,
        message: String,
        agents: [AgentSpec],
        idempotencyKey: String
    ) async throws -> AsyncThrowingStream<SSEFrame, Error>

    /// 重生成 / 续写（复用原提问，不新落用户消息）。
    func regenerate(
        sessionId: String,
        fromMessageId: Int,
        mode: RegenerateMode,
        agent: String?
    ) async throws -> AsyncThrowingStream<SSEFrame, Error>

    func abort(sessionId: String) async throws -> AbortReceipt

    // 审批 / 提问
    func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult
    func pendingApprovals() async throws -> [PendingApproval]
    func answerQuestion(questionId: String, answers: [QuestionAnswerItem], skipped: Bool) async throws -> QuestionAnswerReceipt
    func pendingQuestions() async throws -> [PendingQuestion]

    // 其它
    func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt
    func uploadAttachment(sessionId: String, filename: String, mime: String, data: Data) async throws -> AttachmentReceipt

    // 域补充（后台任务 / 技能 / 用量 / 文件夹 / 全局搜索 / UI 回传）
    /// 该会话「后台还有什么在跑」。
    func fetchBackground(sessionId: String) async throws -> BackgroundOut
    /// 把会话提交为后台任务。
    func submitTask(message: String, title: String, scope: SessionScope) async throws -> AgentTaskReceipt
    func cancelTask(sessionId: String) async throws -> TaskCancelReceipt
    func fetchSkills() async throws -> [SkillOut]
    func toggleSkill(key: String, enabled: Bool) async throws -> SkillToggleReceipt
    func createSkill(_ payload: SkillCreateRequest) async throws -> SkillOut
    func fetchSkillDetail(key: String) async throws -> SkillDetailOut
    func updateSkill(key: String, _ payload: SkillUpdateRequest) async throws -> SkillDetailOut
    func duplicateSkill(key: String) async throws -> SkillDetailOut
    func deleteSkill(key: String) async throws
    func fetchMcpServers() async throws -> McpServerListOut
    func createMcpServer(_ payload: McpServerCreateRequest) async throws -> ExternalMcpServerOut
    func updateMcpServer(id: String, _ payload: McpServerUpdateRequest) async throws -> ExternalMcpServerOut
    func toggleMcpServer(id: String, enabled: Bool) async throws -> ExternalMcpServerOut
    func probeMcpServer(id: String) async throws -> McpServerProbeOut
    func deleteMcpServer(id: String) async throws
    func fetchGlobalApprovalMode() async throws -> GlobalApprovalModeOut
    func setGlobalApprovalMode(_ mode: GlobalApprovalMode) async throws -> GlobalApprovalModeOut
    func fetchUsage(days: Int) async throws -> UsageSummary
    func fetchFolderEntries(scope: SessionScope, subpath: String) async throws -> FolderEntries
    func fetchFolderFile(ownerKind: String, ownerId: Int, subpath: String) async throws -> DownloadedFolderFile
    func createFolderRef(sessionId: String, kind: String, ownerId: Int, subpath: String) async throws -> AttachmentReceipt
    func globalSearch(query: String, limit: Int) async throws -> GlobalSearchResult
    func fetchWeChatIntakeRecords(limit: Int, status: String?) async throws -> WeChatIntakeRecordsPage
    func fetchBots() async throws -> [AgentBotSummary]
    func createBot(_ payload: BotCreateRequest) async throws -> AgentBotSummary
    func updateBot(id: String, _ payload: BotPatchRequest) async throws -> AgentBotSummary
    func deleteBot(id: String) async throws
    func submitUiActionResult(callId: String, outcome: String, code: String, detail: String, observedLocation: String) async throws
    func submitUiSnapshot(
        requestId: String,
        state: [String: JSONValue],
        route: String,
        note: String?,
        availableActions: [String],
        blockedActions: [String],
        privateState: [String: JSONValue]
    ) async throws
}


// MARK: - Convenience defaults

public extension CopilotAPI {
    func listSessions(limit: Int = 50) async throws -> [AgentSession] {
        try await listSessions(limit: limit, origin: nil, caseId: nil, contractId: nil)
    }

    func createSession(title: String = "", agentKind: String? = nil) async throws -> AgentSession {
        try await createSession(title: title, agentKind: agentKind, scope: .chat)
    }

    // 域补充默认实现：未实现的 API 客户端（含测试 mock）不必逐条补，调用即报「未实现」。
    func fetchBackground(sessionId: String) async throws -> BackgroundOut {
        throw FachuanAPIError.network("未实现")
    }

    func submitTask(message: String, title: String, scope: SessionScope) async throws -> AgentTaskReceipt {
        throw FachuanAPIError.network("未实现")
    }

    func cancelTask(sessionId: String) async throws -> TaskCancelReceipt {
        throw FachuanAPIError.network("未实现")
    }

    func fetchSkills() async throws -> [SkillOut] {
        throw FachuanAPIError.network("未实现")
    }

    func toggleSkill(key: String, enabled: Bool) async throws -> SkillToggleReceipt {
        throw FachuanAPIError.network("未实现")
    }

    func createSkill(_ payload: SkillCreateRequest) async throws -> SkillOut {
        throw FachuanAPIError.network("未实现")
    }

    func fetchSkillDetail(key: String) async throws -> SkillDetailOut {
        throw FachuanAPIError.network("未实现")
    }

    func updateSkill(key: String, _ payload: SkillUpdateRequest) async throws -> SkillDetailOut {
        throw FachuanAPIError.network("未实现")
    }

    func duplicateSkill(key: String) async throws -> SkillDetailOut {
        throw FachuanAPIError.network("未实现")
    }

    func deleteSkill(key: String) async throws {
        throw FachuanAPIError.network("未实现")
    }

    func fetchMcpServers() async throws -> McpServerListOut {
        throw FachuanAPIError.network("未实现")
    }

    func createMcpServer(_ payload: McpServerCreateRequest) async throws -> ExternalMcpServerOut {
        throw FachuanAPIError.network("未实现")
    }

    func updateMcpServer(id: String, _ payload: McpServerUpdateRequest) async throws -> ExternalMcpServerOut {
        throw FachuanAPIError.network("未实现")
    }

    func toggleMcpServer(id: String, enabled: Bool) async throws -> ExternalMcpServerOut {
        throw FachuanAPIError.network("未实现")
    }

    func probeMcpServer(id: String) async throws -> McpServerProbeOut {
        throw FachuanAPIError.network("未实现")
    }

    func deleteMcpServer(id: String) async throws {
        throw FachuanAPIError.network("未实现")
    }

    func fetchGlobalApprovalMode() async throws -> GlobalApprovalModeOut {
        throw FachuanAPIError.network("未实现")
    }

    func setGlobalApprovalMode(_ mode: GlobalApprovalMode) async throws -> GlobalApprovalModeOut {
        throw FachuanAPIError.network("未实现")
    }

    func fetchUsage(days: Int) async throws -> UsageSummary {
        throw FachuanAPIError.network("未实现")
    }

    func fetchFolderEntries(scope: SessionScope, subpath: String) async throws -> FolderEntries {
        throw FachuanAPIError.network("未实现")
    }

    func fetchFolderFile(ownerKind: String, ownerId: Int, subpath: String) async throws -> DownloadedFolderFile {
        throw FachuanAPIError.network("未实现")
    }

    func createFolderRef(sessionId: String, kind: String, ownerId: Int, subpath: String) async throws -> AttachmentReceipt {
        throw FachuanAPIError.network("未实现")
    }

    func globalSearch(query: String, limit: Int) async throws -> GlobalSearchResult {
        throw FachuanAPIError.network("未实现")
    }

    func fetchWeChatIntakeRecords(limit: Int = 20, status: String? = nil) async throws -> WeChatIntakeRecordsPage {
        throw FachuanAPIError.network("未实现")
    }

    func fetchBots() async throws -> [AgentBotSummary] {
        throw FachuanAPIError.network("未实现")
    }

    func createBot(_ payload: BotCreateRequest) async throws -> AgentBotSummary {
        throw FachuanAPIError.network("未实现")
    }

    func updateBot(id: String, _ payload: BotPatchRequest) async throws -> AgentBotSummary {
        throw FachuanAPIError.network("未实现")
    }

    func deleteBot(id: String) async throws {
        throw FachuanAPIError.network("未实现")
    }

    func submitUiActionResult(callId: String, outcome: String, code: String, detail: String, observedLocation: String) async throws {
        throw FachuanAPIError.network("未实现")
    }

    func submitUiSnapshot(
        requestId: String,
        state: [String: JSONValue],
        route: String,
        note: String?,
        availableActions: [String],
        blockedActions: [String],
        privateState: [String: JSONValue]
    ) async throws {
        throw FachuanAPIError.network("未实现")
    }
}
