import Foundation

/// 可选能力：建会话时携带 ``bot_id``（后端 ``SessionIn.bot_id``，P2-6）。
///
/// 不把四参 `createSession` 加进 `CopilotAPI` 协议本体：几十个既存 mock 只实现三参，
/// 改协议会逼着所有替身一起改；这里用可选协议 + 下方协议扩展的运行时降级，
/// 真客户端（`LiveCopilotAPI`）实现四参，裸 mock 回落三参（请求不带 bot_id，行为不变）。
public protocol BotScopedSessionCreating: Sendable {
    func createSession(
        title: String,
        agentKind: String?,
        scope: SessionScope,
        botId: String?
    ) async throws -> AgentSession
}

public extension CopilotAPI {
    /// 建会话并指定专业 Bot（`/agent/bots` 的 `bot_id`）；`nil`/空串 = 裸会话。
    ///
    /// 后端语义：传了 `bot_id` 就以 Bot 的 `agent_kind` / `model` 为准并覆盖请求里的
    /// `agent_kind`，同时决定本轮技能清单、instructions 与审批档位；Bot 不存在/不可见时
    /// 404（不静默回退到裸会话）。
    func createSession(
        title: String,
        agentKind: String?,
        scope: SessionScope,
        botId: String?
    ) async throws -> AgentSession {
        if let scoped = self as? any BotScopedSessionCreating {
            return try await scoped.createSession(title: title, agentKind: agentKind, scope: scope, botId: botId)
        }
        return try await createSession(title: title, agentKind: agentKind, scope: scope)
    }
}

/// 可选能力：按当前会话下载历史提问里的附件（`GET /agent/sessions/{sid}/attachments/{aid}/download`）。
///
/// 与 `BotScopedSessionCreating` 同一模式：不把方法塞进 `CopilotAPI` 协议本体，
/// 既存测试 mock 不必逐个补实现；未实现该能力的替身走协议扩展默认抛出「未实现」。
/// 历史 `attachment_id` 只作当前会话内的下载标识（后端按登录用户 + 会话归属校验，
/// 跨会话/跨用户都会 404），不能当成可复用授权。
public protocol SessionAttachmentDownloading: Sendable {
    func downloadAttachment(sessionId: String, attachmentId: String) async throws -> DownloadedFolderFile
}

public extension CopilotAPI {
    /// 下载历史提问里的附件原件（仅当前会话 + 附件下载标识）。
    func downloadAttachment(sessionId: String, attachmentId: String) async throws -> DownloadedFolderFile {
        if let downloading = self as? any SessionAttachmentDownloading {
            return try await downloading.downloadAttachment(sessionId: sessionId, attachmentId: attachmentId)
        }
        throw FachuanAPIError.network("未实现")
    }
}

/// `CopilotAPI` 的真实实现：JSON 走 `APIClient`，发消息走 `SSEClient`。
public struct LiveCopilotAPI: CopilotAPI {
    private let client: APIClient
    private let sse: SSEClient
    private let idleTimeout: TimeInterval

    /// SSE 空闲超时（等下一块数据，收到任何字节即重置；不是总时长）。
    /// 后端 `chat_api.py` 已每 20s 发 `: keepalive` 注释帧（PR #869，`with_keepalive`，
    /// 默认 20s，可由 `CHAT_SSE_KEEPALIVE_SECONDS` 覆盖）；75s 留足 3.75×20s 余量，
    /// 审批等待（300s / 900s）与长工具调用期间靠 keepalive 保活，不再需要 3600。
    /// 仅用于 SSE 流式请求（`sendMessage` / `regenerate`）；普通 REST 请求走 `APIClient`
    /// 的默认超时，不受此值影响。
    public static let defaultSSEIdleTimeout: TimeInterval = 75

    public init(
        baseURL: URL,
        tokenStore: any RequestCredentials,
        session: URLSession = .shared,
        idleTimeout: TimeInterval = LiveCopilotAPI.defaultSSEIdleTimeout,
        monitor: NetworkMonitor? = nil
    ) {
        self.client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session, monitor: monitor)
        self.sse = SSEClient(session: session, monitor: monitor)
        self.idleTimeout = idleTimeout
    }

    // MARK: - 会话

    public func listSessions(limit: Int, origin: String?, caseId: Int?, contractId: Int?) async throws -> [AgentSession] {
        var query = ["limit": String(limit)]
        if let origin, !origin.isEmpty { query["origin"] = origin }
        if let caseId { query["case_id"] = String(caseId) }
        if let contractId { query["contract_id"] = String(contractId) }
        return try await client.get("agent/sessions", query: query)
    }

    public func createSession(title: String, agentKind: String?, scope: SessionScope) async throws -> AgentSession {
        try await createSession(title: title, agentKind: agentKind, scope: scope, botId: nil)
    }

    public func createSession(
        title: String,
        agentKind: String?,
        scope: SessionScope,
        botId: String?
    ) async throws -> AgentSession {
        let kind = agentKind.flatMap { $0.isEmpty ? nil : $0 }
        // 空串不是有效 bot_id（后端 SessionOut 用空串表示裸会话）→ 不发送该键。
        let bot = botId?.trimmingCharacters(in: .whitespacesAndNewlines)
        let body = CreateSessionRequest(
            title: title,
            origin: scope.origin,
            caseId: scope.kind == .caseGroup ? scope.refId : nil,
            contractId: scope.kind == .contract ? scope.refId : nil,
            agentKind: kind,
            botId: (bot?.isEmpty ?? true) ? nil : bot
        )
        return try await client.post("agent/sessions", body: body)
    }

    public func renameSession(sessionId: String, title: String) async throws -> AgentSession {
        try await client.patch("agent/sessions/\(sessionId)", body: RenameSessionRequest(title: title))
    }

    public func deleteSession(sessionId: String) async throws -> Int {
        let receipt: DeleteSessionReceipt = try await client.delete("agent/sessions/\(sessionId)")
        return receipt.deleted
    }

    public func fetchHistory(sessionId: String, limit: Int, beforeId: Int?) async throws -> [AgentHistoryMessage] {
        var query = ["limit": String(limit)]
        if let beforeId {
            query["before_id"] = String(beforeId)
        }
        return try await client.get("agent/sessions/\(sessionId)/messages", query: query)
    }

    public func fetchBackends() async throws -> [BackendOption] {
        try await client.get("agent/backends")
    }

    public func sessionStats(sessionId: String) async throws -> SessionStats {
        try await client.get("agent/sessions/\(sessionId)/stats")
    }

    public func compact(sessionId: String) async throws -> CompactReceipt {
        // 后端 POST /sessions/{id}/compact 无请求体
        try await client.post("agent/sessions/\(sessionId)/compact")
    }

    /// 新建会话归属候选：项目（合同）列表 + 子项目（案件）列表。
    public func fetchScopeOptions() async throws -> [ScopeOption] {
        async let contracts: ContractListPage = client.get(
            "contracts/contracts",
            query: ["page_size": "200", "slim": "true", "include_facets": "false"]
        )
        async let cases: [CaseSlim] = client.get(
            "cases/cases",
            query: ["slim": "true", "limit": "200"]
        )
        var options: [ScopeOption] = []
        do {
            for item in try await contracts.items {
                guard let id = item.id else { continue }
                options.append(ScopeOption(
                    id: "contract:\(id)", kind: "contract", name: item.name,
                    contractId: id, status: item.status
                ))
            }
        } catch {
            // 合同列表失败不阻塞案件：能拿到哪一类就展示哪一类
        }
        do {
            for item in try await cases {
                guard let id = item.id else { continue }
                options.append(ScopeOption(
                    id: "case:\(id)", kind: "case", name: item.name,
                    contractId: item.contractId, status: item.status
                ))
            }
        } catch {
            // 同上
        }
        return options
    }

    // MARK: - 运行中控制

    public func steer(sessionId: String, message: String) async throws -> SteerReceipt {
        try await client.post("agent/sessions/\(sessionId)/steer", body: SteerRequest(message: message))
    }

    public func followUp(sessionId: String, message: String) async throws -> SteerReceipt {
        try await client.post("agent/sessions/\(sessionId)/follow-up", body: SteerRequest(message: message))
    }

    public func clearQueue(sessionId: String) async throws -> ClearQueueReceipt {
        try await client.delete("agent/sessions/\(sessionId)/queue")
    }

    public func cancelTool(sessionId: String, toolCallId: String) async throws -> ToolCancelReceipt {
        try await client.post("agent/sessions/\(sessionId)/tools/\(toolCallId)/cancel")
    }

    public func replayEvents(sessionId: String, lastEventId: Int) async throws -> [AgentStreamEvent] {
        let frames: [JSONValue] = try await client.get(
            "agent/sessions/\(sessionId)/events/replay",
            query: ["last_event_id": String(lastEventId)]
        )
        var events: [AgentStreamEvent] = []
        for frame in frames {
            guard let data = try? JSONValue.encodeValue(frame),
                  let event = try? FachuanJSON.decoder().decode(AgentStreamEvent.self, from: data) else { continue }
            events.append(event)
        }
        return events
    }

    // MARK: - 对话流

    public func regenerate(
        sessionId: String,
        fromMessageId: Int,
        mode: RegenerateMode,
        agent: String?
    ) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        var body = RegenerateRequest(fromMessageId: fromMessageId, mode: mode.rawValue)
        if let agent, !agent.isEmpty { body.agents = [agent] }
        let data: Data
        do { data = try FachuanJSON.encoder().encode(body) } catch {
            throw FachuanAPIError.decoding("请求体编码失败：\(error.localizedDescription)")
        }
        var baseRequest = client.makeRequest(
            method: "POST",
            path: "agent/sessions/\(sessionId)/regenerate",
            body: data,
            contentType: "application/json",
            accept: "text/event-stream"
        )
        baseRequest.timeoutInterval = idleTimeout
        let request = try await client.authorizedRequest(baseRequest)
        let tokenStore = client.tokenStore
        let retryTemplate = baseRequest
        return sse.stream(request: request) {
            let refreshed = try await tokenStore.refreshTokens()
            var retry = retryTemplate
            retry.setValue("Bearer \(refreshed.access)", forHTTPHeaderField: "Authorization")
            return retry
        }
    }

    public func sendMessage(
        sessionId: String,
        message: String,
        agents: [AgentSpec],
        idempotencyKey: String
    ) async throws -> AsyncThrowingStream<SSEFrame, Error> {
        let body = SendMessageRequest(
            message: message,
            agents: agents.isEmpty ? nil : agents,
            idempotencyKey: idempotencyKey.isEmpty ? nil : idempotencyKey
        )
        let data: Data
        do {
            // 手动重试会重新构建请求；同一不可变消息的 JSON 字节也保持一致。
            let encoder = FachuanJSON.encoder()
            encoder.outputFormatting.insert(.sortedKeys)
            data = try encoder.encode(body)
        } catch {
            throw FachuanAPIError.decoding("请求体编码失败：\(error.localizedDescription)")
        }
        var baseRequest = client.makeRequest(
            method: "POST",
            path: "agent/sessions/\(sessionId)/messages",
            body: data,
            contentType: "application/json",
            accept: "text/event-stream"
        )
        // SSE 流在审批等待（默认 300s / 紧急 900s）或长工具调用期间没有业务字节：
        // URLRequest 默认 60s 空闲超时会把连接掐断，后续 delta/done 全丢。
        // `idleTimeout` 是空闲超时（收到任何字节即重置），默认 75（后端 chat_api
        // 每 20s 发 `: keepalive` 注释帧，3.75× 余量）。
        baseRequest.timeoutInterval = idleTimeout
        let request = try await client.authorizedRequest(baseRequest)
        let tokenStore = client.tokenStore
        let retryTemplate = baseRequest
        return sse.stream(request: request) {
            // 401 → 单飞刷新 → 用新 token 重放一次（与 APIClient 同语义）。
            let refreshed = try await tokenStore.refreshTokens()
            var retry = retryTemplate
            retry.setValue("Bearer \(refreshed.access)", forHTTPHeaderField: "Authorization")
            return retry
        }
    }

    public func abort(sessionId: String) async throws -> AbortReceipt {
        try await client.post("agent/sessions/\(sessionId)/abort")
    }

    // MARK: - 审批 / 提问

    public func decideApproval(approvalId: String, approved: Bool, reason: String) async throws -> ApprovalDecideResult {
        try await client.post(
            "agent/approval/\(approvalId)/decide",
            body: ApprovalDecideRequest(approved: approved, reason: reason)
        )
    }

    public func pendingApprovals() async throws -> [PendingApproval] {
        let rows: [PendingApprovalDTO] = try await client.get("agent/approvals/pending")
        return rows.map { row in
            PendingApproval(
                approvalId: row.approvalId,
                sessionId: row.sessionId.flatMap { $0.isEmpty ? nil : $0 },
                toolName: row.toolName,
                toolArgs: row.toolArgs ?? [:],
                message: "",
                riskLevel: row.riskLevel,
                // P2-9：离线补拉字段与 SSE `approval_request` 同源（后端由 risk_level 算）；
                // 旧后端没有该键时 DTO 为 nil，回落 false（`ApprovalCardModel` 仍有 critical 补偿）。
                needsSecondConfirmation: row.needsSecondConfirmation ?? false,
                agent: nil,
                waiterDead: row.waiterDead ?? false,
                createdAt: row.createdAt
            )
        }
    }

    public func answerQuestion(
        questionId: String,
        answers: [QuestionAnswerItem],
        skipped: Bool
    ) async throws -> QuestionAnswerReceipt {
        try await client.post(
            "agent/question/\(questionId)/answer",
            body: QuestionAnswerRequest(answers: answers, skipped: skipped)
        )
    }

    public func pendingQuestions() async throws -> [PendingQuestion] {
        let rows: [PendingQuestionDTO] = try await client.get("agent/questions/pending")
        return rows.map { row in
            PendingQuestion(
                questionId: row.questionId,
                sessionId: row.sessionId ?? "",
                questions: row.questions ?? [],
                // timeout/agent/submitted 只在 SSE 事件里有；离线补拉端点只给 created_at
                createdAt: row.createdAt
            )
        }
    }

    // MARK: - 其它

    public func rateMessage(messageId: Int, rating: String) async throws -> RatingReceipt {
        try await client.post(
            "agent/messages/\(messageId)/rating",
            body: MessageRatingRequest(rating: rating)
        )
    }

    public func uploadAttachment(
        sessionId: String,
        filename: String,
        mime: String,
        data: Data
    ) async throws -> AttachmentReceipt {
        try await client.upload(
            "agent/sessions/\(sessionId)/attachments",
            filename: filename,
            mime: mime,
            data: data
        )
    }

    // MARK: - 域补充（后台任务 / 技能 / 用量 / 文件夹 / 全局搜索 / UI 回传）

    public func fetchBackground(sessionId: String) async throws -> BackgroundOut {
        try await client.get("agent/sessions/\(sessionId)/background")
    }

    public func submitTask(message: String, title: String, scope: SessionScope) async throws -> AgentTaskReceipt {
        // 后端 `TaskIn` 只有 case_id / contract_id 两个归属字段（origin 固定 task），
        // 归属口径与 createSession 一致：通用会话两项都不传。
        try await client.post(
            "agent/tasks",
            body: SubmitTaskRequest(
                message: message,
                title: title,
                caseId: scope.kind == .caseGroup ? scope.refId : nil,
                contractId: scope.kind == .contract ? scope.refId : nil
            )
        )
    }

    public func cancelTask(sessionId: String) async throws -> TaskCancelReceipt {
        try await client.delete("agent/tasks/\(sessionId)")
    }

    /// 定点查询后台任务状态（`GET /agent/tasks/{session_id}`）。
    /// 后端该端点不校验 origin，调用方只应对已由 `origin=task` 列表/回执验证过的会话使用。
    public func taskStatus(sessionId: String) async throws -> AgentTaskReceipt {
        try await client.get("agent/tasks/\(sessionId)")
    }

    public func fetchSkills() async throws -> [SkillOut] {
        // 端点回执是 {skills: [...]}，协议出口给裸列表。
        let list: SkillListOut = try await client.get("agent/skills")
        return list.skills
    }

    public func toggleSkill(key: String, enabled: Bool) async throws -> SkillToggleReceipt {
        // key 形如 `builtin:web-research` / `skill:<uuid>`。`FachuanEndpoint.url` 用
        // `URLComponents.path` 拼路径，预编码的 `%3A` 会被二次编码成 `%253A`（服务端解出
        // `builtin%3A...` 就查不到技能），所以传原始 key：`:` 是合法 pchar 原样保留，
        // `/ ? # %`、空格与中文由 URLComponents 各自编一次。
        try await client.patch("agent/skills/\(key)", body: SkillToggleRequest(enabled: enabled))
    }

    public func createSkill(_ payload: SkillCreateRequest) async throws -> SkillOut {
        try await client.post("agent/skills", body: payload)
    }

    public func deleteSkill(key: String) async throws {
        try await client.deleteVoid("agent/skills/\(key)")
    }

    public func fetchMcpServers() async throws -> McpServerListOut {
        try await client.get("agent/mcp-servers")
    }

    public func createMcpServer(_ payload: McpServerCreateRequest) async throws -> ExternalMcpServerOut {
        try await client.post("agent/mcp-servers", body: payload)
    }

    public func updateMcpServer(id: String, _ payload: McpServerUpdateRequest) async throws -> ExternalMcpServerOut {
        try await client.patch("agent/mcp-servers/\(id)", body: payload)
    }

    public func toggleMcpServer(id: String, enabled: Bool) async throws -> ExternalMcpServerOut {
        try await client.post("agent/mcp-servers/\(id)/toggle", body: McpServerToggleRequest(enabled: enabled))
    }

    public func probeMcpServer(id: String) async throws -> McpServerProbeOut {
        try await client.post("agent/mcp-servers/\(id)/probe")
    }

    public func deleteMcpServer(id: String) async throws {
        try await client.deleteVoid("agent/mcp-servers/\(id)")
    }

    public func fetchGlobalApprovalMode() async throws -> GlobalApprovalModeOut {
        try await client.get("agent/approval/mode")
    }

    public func setGlobalApprovalMode(_ mode: GlobalApprovalMode) async throws -> GlobalApprovalModeOut {
        try await client.put("agent/approval/mode", body: GlobalApprovalModeRequest(mode: mode.rawValue))
    }

    public func fetchUsage(days: Int) async throws -> UsageSummary {
        try await client.get("agent/usage", query: ["days": String(days)])
    }

    public func fetchFolderEntries(scope: SessionScope, subpath: String) async throws -> FolderEntries {
        // 合同 / 案件两个路由族（回执同构），都挂 `?subpath=`（空串省略，与 Web 同形）。
        let path: String
        switch scope.kind {
        case .contract:
            guard let id = scope.refId else {
                return FolderEntries(browsable: false, message: "未指定合同")
            }
            path = "contracts/\(id)/folder-entries"
        case .caseGroup:
            guard let id = scope.refId else {
                return FolderEntries(browsable: false, message: "未指定案件")
            }
            path = "cases/\(id)/folder-entries"
        case .chat:
            // 通用会话没有绑定文件夹：用后端自己那套「不可浏览 + 一句原因」表示，不当错误。
            return FolderEntries(browsable: false, message: "该会话没有绑定文件夹")
        }
        var query: [String: String] = [:]
        if !subpath.isEmpty { query["subpath"] = subpath }
        return try await client.get(path, query: query)
    }

    public func fetchFolderFile(ownerKind: String, ownerId: Int, subpath: String) async throws -> DownloadedFolderFile {
        let normalizedKind = ownerKind.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let path: String
        switch normalizedKind {
        case "case":
            path = "cases/\(ownerId)/folder-file"
        case "contract":
            path = "contracts/\(ownerId)/folder-file"
        default:
            throw FachuanAPIError.network("不支持的文件归属类型")
        }
        guard ownerId > 0, let trusted = DocumentKey.trustedSubpath(subpath), trusted == subpath else {
            throw FachuanAPIError.network("文件路径不可信，已阻止打开")
        }
        let (data, http) = try await client.getRaw(path, query: ["subpath": trusted])
        let rawMime = http.value(forHTTPHeaderField: "Content-Type")?
            .split(separator: ";").first
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() } ?? "application/octet-stream"
        let lastModified = http.value(forHTTPHeaderField: "Last-Modified")
        let filename = trusted.split(separator: "/").last.map(String.init) ?? "file"
        let ext = (filename as NSString).pathExtension.lowercased()
        let dangerousExts: Set<String> = ["html", "htm", "svg", "xhtml", "xml", "js", "mjs", "xsl", "xslt"]
        let isDangerous = dangerousExts.contains(ext) || rawMime.hasPrefix("text/html") || rawMime.contains("svg")
        return DownloadedFolderFile(
            data: data,
            filename: filename,
            mimeType: isDangerous ? "application/octet-stream" : rawMime,
            lastModified: lastModified,
            isDangerousInline: isDangerous
        )
    }

    /// 下载历史提问里的附件原件（按当前会话 + 附件下载标识）。
    ///
    /// - 鉴权走 `APIClient.getRaw`：自动注入 Bearer token，401 单飞刷新后重放一次，限制最大体量；
    /// - `sessionId` / `attachmentId` 先过字符白名单（字母/数字/下划线/连字符）再拼路径，
    ///   防止 `/`、`..`、`?`、`#`、`%` 改变请求目标；
    /// - `Content-Disposition` 文件名优先（RFC 5987 中文名），缺失时回落 `attachment-<id>`；
    /// - 复用 `LiveMenuBarDomainAPI.downloadedFile` 的 MIME 归一与危险格式禁内联判定。
    public func downloadAttachment(sessionId: String, attachmentId: String) async throws -> DownloadedFolderFile {
        let safeSession = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        let safeAttachment = attachmentId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard Self.isSafeAttachmentIdentifier(safeSession), Self.isSafeAttachmentIdentifier(safeAttachment) else {
            throw FachuanAPIError.network("附件标识无效")
        }
        let (data, http) = try await client.getRaw(
            "agent/sessions/\(safeSession)/attachments/\(safeAttachment)/download"
        )
        return LiveMenuBarDomainAPI.downloadedFile(
            data: data,
            http: http,
            fallbackFilename: "attachment-\(safeAttachment)"
        )
    }

    /// 只允许字母/数字/下划线/连字符进入 URL 路径（与 `Transcript` 附件块正则 `[\w-]+` 同口径），
    /// 拒绝空串、`..` 与一切路径分隔/查询/转义字符。
    static func isSafeAttachmentIdentifier(_ raw: String) -> Bool {
        guard !raw.isEmpty, raw.count <= 128 else { return false }
        return raw.allSatisfy { ch in
            ch == "-" || ch == "_" || ch.isLetter || ch.isNumber
        }
    }

    public func fetchWeChatIntakeRecords(limit: Int = 20, status: String? = nil) async throws -> WeChatIntakeRecordsPage {
        var query = ["limit": String(max(1, min(limit, 100)))]
        if let status, !status.isEmpty { query["status"] = status }
        return try await client.get("wechat-intake/records", query: query)
    }

    public func fetchBots() async throws -> [AgentBotSummary] {
        try await client.get("agent/bots")
    }

    public func createFolderRef(
        sessionId: String,
        kind: String,
        ownerId: Int,
        subpath: String
    ) async throws -> AttachmentReceipt {
        try await client.post(
            "agent/sessions/\(sessionId)/folder-refs",
            body: FolderRefRequest(kind: kind, ownerId: ownerId, subpath: subpath)
        )
    }

    public func globalSearch(query: String, limit: Int) async throws -> GlobalSearchResult {
        try await client.get("search", query: ["q": query, "limit": String(limit)])
    }

    public func submitUiActionResult(
        callId: String,
        outcome: String,
        code: String,
        detail: String,
        observedLocation: String
    ) async throws {
        let body = UiActionResultRequest(
            callId: callId,
            outcome: outcome,
            code: code,
            detail: detail,
            observedLocation: observedLocation
        )
        // 回执（accepted / success / note）只影响等待方，调用方不留；解成 JSONValue 后丢弃。
        let _: JSONValue = try await client.post("agent/ui-action-results", body: body)
    }

    public func submitUiSnapshot(
        requestId: String,
        state: [String: JSONValue],
        route: String,
        note: String?,
        availableActions: [String],
        blockedActions: [String],
        privateState: [String: JSONValue]
    ) async throws {
        let body = UiSnapshotRequest(
            state: state,
            route: route,
            note: note,
            availableActions: availableActions,
            blockedActions: blockedActions,
            privateState: privateState
        )
        let _: JSONValue = try await client.post("agent/ui-snapshots/\(requestId)", body: body)
    }
}

extension LiveCopilotAPI: TaskMonitorAPI {}

extension LiveCopilotAPI: SessionAttachmentDownloading {}

extension LiveCopilotAPI: BotScopedSessionCreating {}

// MARK: - Request DTOs

private struct CreateSessionRequest: Encodable {
    let title: String
    let origin: String
    let caseId: Int?
    let contractId: Int?
    let agentKind: String?
    /// 后端 `SessionIn.bot_id`（snake_case 由 `FachuanJSON.encoder()` 的 `.convertToSnakeCase` 得到）。
    let botId: String?
}

private struct ContractListPage: Decodable {
    struct Item: Decodable {
        let id: Int?
        let name: String
        let status: String?
    }
    let items: [Item]
}

private struct CaseSlim: Decodable {
    let id: Int?
    let name: String
    let status: String?
    let contractId: Int?
}

private struct RenameSessionRequest: Encodable {
    let title: String
}

private struct SteerRequest: Encodable {
    let message: String
}

private struct RegenerateRequest: Encodable {
    let fromMessageId: Int
    let mode: String
    var agents: [String]?
}

private struct SendMessageRequest: Encodable {
    let message: String
    let agents: [AgentSpec]?
    let idempotencyKey: String?
}

private struct ApprovalDecideRequest: Encodable {
    let approved: Bool
    let reason: String
}

private struct QuestionAnswerRequest: Encodable {
    let answers: [QuestionAnswerItem]
    let skipped: Bool
}

private struct MessageRatingRequest: Encodable {
    let rating: String
}

private struct SubmitTaskRequest: Encodable {
    let message: String
    let title: String
    let caseId: Int?
    let contractId: Int?
}

private struct SkillToggleRequest: Encodable {
    let enabled: Bool
}

private struct FolderRefRequest: Encodable {
    let kind: String
    let ownerId: Int
    let subpath: String
}

private struct UiActionResultRequest: Encodable {
    let callId: String
    let outcome: String
    let code: String
    let detail: String
    let observedLocation: String
}

/// `state` / `privateState` 是 `[String: JSONValue]`：`FachuanJSON.encoder()` 的
/// `.convertToSnakeCase` 只改 CodingKeys，不改字典键，页面状态里的 camelCase 键原样上行。
private struct UiSnapshotRequest: Encodable {
    let state: [String: JSONValue]
    let route: String
    let note: String?
    let availableActions: [String]
    let blockedActions: [String]
    let privateState: [String: JSONValue]
}

// MARK: - Response DTOs

private struct DeleteSessionReceipt: Decodable {
    let deleted: Int
}

private struct PendingApprovalDTO: Decodable {
    let approvalId: String
    let sessionId: String?
    let toolName: String
    let toolArgs: [String: JSONValue]?
    let riskLevel: String?
    /// P2-9：`GET /agent/approvals/pending` 的二次确认标记；旧后端无该键 → nil。
    let needsSecondConfirmation: Bool?
    let createdAt: String?
    let waiterDead: Bool?
}

private struct PendingQuestionDTO: Decodable {
    let questionId: String
    let sessionId: String?
    let questions: [QuestionSpec]?
    /// 该端点实际返回的只有 created_at（timeout/agent/submitted 仅 SSE 事件才有）
    let createdAt: String?
}
