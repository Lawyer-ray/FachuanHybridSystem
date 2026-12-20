import Foundation
import Observation

/// 纯函数式的 SSE 事件归并：把一帧 `AgentStreamEvent` 应用到转录与待办卡片。
public enum StreamAccumulator {
    /// 把一帧事件应用到消息/审批/提问列表（单栏：取最后一条 streaming assistant）。
    public static func apply(
        _ event: AgentStreamEvent,
        to messages: inout [CopilotMessage],
        approvals: inout [PendingApproval],
        questions: inout [PendingQuestion]
    ) {
        applyCore(
            event,
            to: &messages,
            approvals: &approvals,
            questions: &questions,
            assistantIndex: { currentAssistantIndex(in: $0) }
        )
    }

    /// 多栏：把一帧事件写进 `event.agent` 对应的那一栏（`agentKind` 相同且仍在 streaming）。
    /// 返回 false = 没有匹配的栏，调用方改走单栏 `apply`。
    public static func applyLane(
        _ event: AgentStreamEvent,
        to messages: inout [CopilotMessage],
        approvals: inout [PendingApproval],
        questions: inout [PendingQuestion]
    ) -> Bool {
        guard let agent = event.agent, !agent.isEmpty,
              laneAssistantIndex(in: messages, agent: agent) != nil else { return false }
        applyCore(
            event,
            to: &messages,
            approvals: &approvals,
            questions: &questions,
            assistantIndex: { laneAssistantIndex(in: $0, agent: agent) }
        )
        return true
    }

    /// `apply` / `applyLane` 的唯一实现：差别只在「哪一条 assistant 是目标栏」。
    private static func applyCore(
        _ event: AgentStreamEvent,
        to messages: inout [CopilotMessage],
        approvals: inout [PendingApproval],
        questions: inout [PendingQuestion],
        assistantIndex: ([CopilotMessage]) -> Int?
    ) {
        switch event.type {
        case "delta":
            guard let chunk = event.content, !chunk.isEmpty,
                  let index = assistantIndex(messages) else { return }
            messages[index].content += chunk
            messages[index].thinkingDone = true

        case "thinking":
            guard let index = assistantIndex(messages) else { return }
            if let chunk = event.content, !chunk.isEmpty {
                messages[index].thinking += chunk
            }
            messages[index].thinkingDone = false

        case "tool_call":
            applyToolCall(event, to: &messages)

        case "tool_result":
            applyToolResult(event, to: &messages)

        case "tool_cancelled":
            guard let index = toolIndex(matching: event.toolCallId, in: messages) else { return }
            messages[index].streaming = false
            if messages[index].toolState == nil || messages[index].toolState == .running || messages[index].toolState == .paused {
                messages[index].toolState = .stopped
            }
            if messages[index].toolEndedAt == nil { messages[index].toolEndedAt = Date() }

        case "citations":
            let incoming = Transcript.narrowCitations(event.citations)
            guard !incoming.isEmpty,
                  let index = assistantIndex(messages) else { return }
            messages[index].citations = Transcript.mergeCitations(messages[index].citations, incoming)

        case "approval_request":
            guard let approvalId = event.approvalId, !approvalId.isEmpty else { return }
            if approvals.contains(where: { $0.approvalId == approvalId }) { return }
            approvals.append(PendingApproval(
                approvalId: approvalId,
                sessionId: event.sessionId,
                toolName: event.toolName ?? "",
                toolArgs: event.toolArgs ?? [:],
                message: event.message ?? "",
                riskLevel: event.riskLevel,
                needsSecondConfirmation: event.needsSecondConfirmation ?? false,
                agent: event.agent
            ))

        case "question_request":
            guard let questionId = event.questionId, !questionId.isEmpty,
                  let specs = event.questions, !specs.isEmpty else { return }
            if questions.contains(where: { $0.questionId == questionId }) { return }
            questions.append(PendingQuestion(
                questionId: questionId,
                sessionId: event.sessionId ?? "",
                questions: specs,
                timeoutSeconds: event.timeoutSeconds,
                agentKind: event.agent
            ))

        case "error":
            guard let index = assistantIndex(messages) else { return }
            messages[index].failed = true

        case "done":
            guard let index = assistantIndex(messages) else { return }
            messages[index].streaming = false
            if let messageId = event.messageId {
                messages[index].serverId = messageId
            }
            messages[index].finishReason = event.finishReason ?? "ok"
            if let used = event.contextUsedTokens { messages[index].contextUsedTokens = used }
            if let total = event.contextTotalTokens { messages[index].contextTotalTokens = total }

        case "usage":
            // 由 store 通过 `usageFrom` 归集到 turn 统计。
            break

        default:
            // meta / activity / compaction / ui_action / ui_snapshot_request / unknown 不入转录
            break
        }
    }

    /// 从 `usage` 事件提取四个 token 计数；非 usage 或全空返回 nil。
    public static func usageFrom(_ event: AgentStreamEvent) -> (output: Int, input: Int, cacheRead: Int, cacheWrite: Int)? {
        guard event.type == "usage" else { return nil }
        guard event.outputTokens != nil || event.inputTokens != nil
            || event.cacheReadTokens != nil || event.cacheWriteTokens != nil else { return nil }
        return (
            output: event.outputTokens ?? 0,
            input: event.inputTokens ?? 0,
            cacheRead: event.cacheReadTokens ?? 0,
            cacheWrite: event.cacheWriteTokens ?? 0
        )
    }

    // MARK: - Tool helpers

    private static func applyToolCall(_ event: AgentStreamEvent, to messages: inout [CopilotMessage]) {
        let state: ToolState = event.status == "paused" ? .paused : .running
        if let index = toolIndex(matching: event.toolCallId, in: messages) {
            if let name = event.name, !name.isEmpty {
                messages[index].toolName = name
            }
            if let agent = event.agent, !agent.isEmpty {
                messages[index].agentKind = agent
            }
            messages[index].streaming = true
            messages[index].toolState = state
            if messages[index].toolStartedAt == nil { messages[index].toolStartedAt = Date() }
            if let args = event.arguments { messages[index].toolArgs = args }
            return
        }
        messages.append(CopilotMessage(
            role: .tool,
            content: "",
            streaming: true,
            agentKind: nonEmpty(event.agent),
            toolName: nonEmpty(event.name),
            toolCallId: nonEmpty(event.toolCallId),
            toolState: state,
            toolStartedAt: Date(),
            toolArgs: event.arguments
        ))
    }

    private static func applyToolResult(_ event: AgentStreamEvent, to messages: inout [CopilotMessage]) {
        let result = event.result ?? ""
        let state: ToolState = event.isError == true ? .error : .ok
        if let index = toolIndex(matching: event.toolCallId, in: messages) {
            messages[index].content = result
            messages[index].truncated = false
            messages[index].streaming = false
            // 先到终态胜：已 stopped 的保持 stopped（与 Web applyToolResult 幂等同口径）
            if messages[index].toolState != .stopped {
                messages[index].toolState = state
            }
            messages[index].toolEndedAt = Date()
            if let name = event.name, !name.isEmpty, messages[index].toolName == nil {
                messages[index].toolName = name
            }
            return
        }
        messages.append(CopilotMessage(
            role: .tool,
            content: result,
            streaming: false,
            truncated: false,
            agentKind: nonEmpty(event.agent),
            toolName: nonEmpty(event.name),
            toolCallId: nonEmpty(event.toolCallId),
            toolState: state,
            toolEndedAt: Date()
        ))
    }

    // MARK: - Lookup helpers

    private static func currentAssistantIndex(in messages: [CopilotMessage]) -> Int? {
        messages.lastIndex { $0.role == .assistant && $0.streaming }
    }

    /// 多栏目标栏：agentKind 相同且仍在 streaming 的 assistant。
    private static func laneAssistantIndex(in messages: [CopilotMessage], agent: String) -> Int? {
        messages.lastIndex { $0.role == .assistant && $0.agentKind == agent && $0.streaming }
    }

    private static func toolIndex(matching callId: String?, in messages: [CopilotMessage]) -> Int? {
        guard let callId, !callId.isEmpty else { return nil }
        return messages.lastIndex { $0.role == .tool && $0.toolCallId == callId }
    }

    private static func nonEmpty(_ value: String?) -> String? {
        guard let value, !value.isEmpty else { return nil }
        return value
    }
}

/// 法穿 Bot 的会话状态机（Swift Observation）。
@MainActor
@Observable
public final class CopilotStore {
    public private(set) var sessions: [AgentSession] = []
    public var currentSessionId: String? { selection.key.sessionID }
    let drafts: DraftBook
    private var sessionsRequest = UUID()
    private var searchRequest = UUID()
    private var folderRequests: [String: UUID] = [:]
    private var creating: Set<DraftKey> = []
    private var deleting: Set<String> = []
    private var pendingSubmissions: [UUID: Task<Void, Never>] = [:]
    private var latestTurn = UUID()
    private var activeSnapshot: SendSnapshot?
    private var submittedRun = false
    private var unsubmittedBubbleIDs: Set<String> = []
    private var runSupportsSteering = false
    public var canSteer: Bool { isStreaming && submittedRun && runSupportsSteering }
    public var isCreatingSession: Bool { creating.contains(selection.key) }
    public var messages: [CopilotMessage] = []
    public var approvals: [PendingApproval] = []
    public var questions: [PendingQuestion] = []
    public var isStreaming: Bool = false
    public var isLoadingHistory: Bool = false
    public var errorMessage: String?
    public var backends: [BackendOption] = []
    public var selectedBackend: String?
    public var selectedModel: String?
    /// 思考强度（off/low/high/xhigh/max；空串 = 不指定，走后端默认）。
    public var selectedThinkingLevel: String = ""
    /// 侧栏显示当前真实归属；选择新范围会切到新的本地草稿，不重绑旧会话。
    public var selectedScope: SessionScope { currentScope ?? .chat }
    /// 新建会话归属候选（项目=合同 / 子项目=案件）。
    public var scopeOptions: [ScopeOption] = []
    /// 上下文水位（done 事件或 stats 回填）。
    public var contextUsage = ContextUsage()
    public var isCompacting = false
    /// 已排队（插话 / 追问）的原文（流式中有效；撤回后清空）。
    public var queuedSteers: [String] = []
    /// 当前轮 SSE 的帧号游标（`id:` 行；断线回放 `events/replay?last_event_id=` 用）。
    public private(set) var lastEventId: Int = 0
    /// 正在等待插话/追问回执（防重入）。
    public var isSteering: Bool = false

    public private(set) var turnOutputTokens: Int = 0
    public private(set) var turnInputTokens: Int = 0
    public private(set) var turnCacheReadTokens: Int = 0
    public private(set) var turnCacheWriteTokens: Int = 0

    /// 该会话「后台还有什么在跑」（refreshBackground 回填）。
    public private(set) var background: BackgroundOut?
    /// 正在往前翻历史（防重入）。
    public private(set) var isLoadingOlder = false
    /// 历史已翻到头（最近一页或更早一页不足 200 条）。
    public private(set) var noMoreHistory = false
    /// error 帧错误码 / 作用域 / 可操作参数（`error.code` / `error.scope` / `error.detail`）。
    public private(set) var lastErrorCode: String?
    public private(set) var lastErrorScope: String?
    public private(set) var lastErrorDetail: [String: JSONValue]?
    /// 技能列表（loadSkills 回填）。
    public var skills: [SkillOut] = []
    /// 用量汇总（loadUsage 回填）。
    public var usage: UsageSummary?
    /// 当前会话归属（selectSession / newSession 回填）。
    public private(set) var currentScope: SessionScope?
    public var currentScopeTitle: String? { currentScope?.title }
    /// 本轮参与栏（由 UI 勾选）；count >= 2 走多栏并排，<= 1 走单栏。
    public var selectedAgents: [AgentSpec] = []
    /// 多栏本轮尚未 done 的栏 agent（空 = 单栏或本轮已收尾）。
    public private(set) var activeLaneAgents: Set<String> = []
    public var pendingQuote: SelectionQuote? { draft.quote }
    public var pendingMentions: [MentionCandidate] { draft.mentions }
    /// UI 动作帧的当前横幅（action + running/ok/error），1.2s 后自清。
    public private(set) var uiActionBanner: (action: String, state: String)?
    /// 轮询随视图启停；切会话时沿用同一任务，旧选择的结果按代次丢弃。
    public private(set) var pollingRequested = false

    private let api: any CopilotAPI
    private var streamTask: Task<Void, Never>?
    private var activeRunToken: UUID?
    private var pollingTask: Task<Void, Never>?
    /// 文件夹条目缓存：key = `origin:refId:subpath` 存文件行，`row:origin:refId` 存聚合行。
    private var folderCache: [String: [FolderFileEntry]] = [:]

    /// 一轮最多并排的栏数。
    public static let maxAnswerAgents = 5

    public init(api: any CopilotAPI, account: AccountNamespace = .temporary, storage: (any DraftStorage)? = nil) {
        self.api = api
        drafts = DraftBook(account: account, storage: storage)
    }

    // MARK: - Sessions

    public func loadSessions() async { await refreshSessions(reportError: true) }

    private func refreshSessions(reportError: Bool = false) async {
        guard drafts.isActive else { return }
        let request = UUID(), epoch = selection
        sessionsRequest = request
        do {
            let rows = try await api.listSessions(limit: 200, origin: nil, caseId: nil, contractId: nil)
            guard drafts.isActive, sessionsRequest == request, !Task.isCancelled else { return }
            sessions = rows
            // 列表刷新也可能改变可见范围。封存原稿，不让旧投影留在新归属下，亦不向已不可信的 ID 发 abort。
            if let id = currentSessionId, selection.key.kind != nil {
                guard let scope = selectedSession?.businessScope, selection.key.matches(scope) else {
                    detachStream()
                    activate(.session(id), scope: nil)
                    errorMessage = "会话归属已变化或暂时无法确认，原稿已保留，请重新选择会话。"
                    return
                }
                currentScope = scope.kind == .chat ? nil : scope
            }
        } catch {
            if reportError, drafts.matches(epoch), sessionsRequest == request { errorMessage = Self.errorMessage(for: error) }
        }
    }

    // MARK: - Background / polling

    /// 该会话后台还有什么在跑（增强信息，失败静默；切会话后迟到的结果丢弃）。
    public func refreshBackground() async {
        let epoch = selection
        guard isScopeConfirmed, let sessionId = currentSessionId,
              let result = try? await api.fetchBackground(sessionId: sessionId),
              drafts.matches(epoch), !Task.isCancelled, result.sessionId == sessionId else { return }
        background = result
    }

    /// 开始轮询待处理项与后台进度（默认不自动启动，由调用方显式开启）。
    public func startPolling(intervalNanoseconds: UInt64 = 8_000_000_000) {
        guard drafts.isActive else { return }
        pollingRequested = true
        pollingTask?.cancel()
        pollingTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: intervalNanoseconds)
                guard let self, self.drafts.isActive, !Task.isCancelled else { return }
                guard !self.isStreaming, self.currentSessionId != nil else { continue }
                let epoch = self.selection
                await self.loadPending()
                guard self.drafts.matches(epoch), !Task.isCancelled else { continue }
                await self.refreshBackground()
            }
        }
    }

    public func stopPolling() {
        pollingRequested = false
        pollingTask?.cancel()
        pollingTask = nil
    }

    public func loadScopeOptions() async {
        guard drafts.isActive, let rows = try? await api.fetchScopeOptions(), drafts.isActive else { return }
        scopeOptions = rows
    }

    public func compactContext() async {
        guard let sessionId = currentSessionId, !isCompacting, !isStreaming else { return }
        let epoch = selection
        isCompacting = true
        defer { if drafts.matches(epoch) { isCompacting = false } }
        do {
            let receipt = try await api.compact(sessionId: sessionId)
            guard drafts.matches(epoch) else { return }
            if receipt.compacted {
                contextUsage = ContextUsage(used: receipt.contextUsedTokens, total: receipt.contextTotalTokens)
            } else {
                errorMessage = "会话还没有对话历史，无需压缩"
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 切换时先同步移走旧投影。即使两次选择的是同一个字符串，也不能复用旧请求的代次。
    private func activate(_ destination: DraftKey.Destination, scope: SessionScope?) {
        if isStreaming { stop() }
        drafts.select(destination, scope: scope)
        currentScope = scope?.kind == .chat ? nil : scope
        clearProjection()
    }

    private func clearProjection() {
        messages = []
        approvals = []
        questions = []
        queuedSteers = []
        isSteering = false
        isCompacting = false
        background = nil
        uiActionBanner = nil
        contextUsage = ContextUsage()
        lastEventId = 0
        turnOutputTokens = 0
        turnInputTokens = 0
        turnCacheReadTokens = 0
        turnCacheWriteTokens = 0
        dismissError()
        isLoadingOlder = false
        isLoadingHistory = false
        noMoreHistory = false
        folderCache.removeAll()
        folderRequests.removeAll()
    }

    public func selectSession(_ sessionId: String) async {
        await beginSelection(sessionId)?.value
    }

    @discardableResult
    public func beginSelection(_ sessionId: String) -> Task<Void, Never>? {
        guard drafts.isActive, !sessionId.isEmpty, !deleting.contains(sessionId) else { return nil }
        if currentSessionId == sessionId, isStreaming { return nil }
        activate(.session(sessionId), scope: nil)
        let loading = selection
        isLoadingHistory = true
        return Task { await loadSelection(sessionId, loading: loading) }
    }

    private func loadSelection(_ sessionId: String, loading: SelectionEpoch) async {
        guard drafts.matches(loading) else { return }
        let destination = loading.key.destination
        if !sessions.contains(where: { $0.sessionId == sessionId }) {
            await refreshSessions(reportError: true)
            guard drafts.matches(loading) else { return }
        }
        guard let expected = selectedSession?.businessScope else {
            isLoadingHistory = false
            if errorMessage == nil { errorMessage = "未能确认会话归属，请刷新列表后重新选择。" }
            return
        }
        let rows: [AgentHistoryMessage]
        do {
            rows = try await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: nil)
        } catch {
            guard drafts.matches(loading) else { return }
            errorMessage = Self.errorMessage(for: error)
            isLoadingHistory = false
            return
        }
        guard drafts.matches(loading) else { return }
        isLoadingHistory = false
        // 历史没有业务锚；在请求期间列表可能刷新。同名或同号合同都不是原案件。
        guard let session = selectedSession, let scope = session.businessScope,
              expected.kind == scope.kind, expected.refId == scope.refId else {
            errorMessage = "会话归属已变化，请重新选择会话。"
            return
        }
        drafts.select(destination, scope: scope)
        currentScope = scope.kind == .chat ? nil : scope
        messages = Transcript.historyToMessages(rows)
        noMoreHistory = rows.count < 200
        if (selectedModel ?? "").isEmpty, !session.llmModel.isEmpty { selectedModel = session.llmModel }
        if (selectedBackend ?? "").isEmpty, !session.agentKind.isEmpty { selectedBackend = session.agentKind }
        let epoch = selection
        await loadPending()
        guard drafts.matches(epoch) else { return }
        await refreshContextUsage(sessionId: sessionId)
    }

    public func startDraft(scope: SessionScope) {
        guard drafts.isActive else { return }
        activate(.local(UUID()), scope: scope)
    }

    public func selectLocalDraft(_ key: DraftKey) {
        guard drafts.isActive, drafts.localDrafts.contains(where: { $0.key == key }),
              let scope = localScope(for: key) else { return }
        activate(key.destination, scope: scope)
    }

    /// 仅显式新建。普通发送无会话时仍留稿，不隐式建会话。
    public func newSession(agentKind: String? = nil, scope: SessionScope? = nil) async {
        guard drafts.isActive else { return }
        let target = scope ?? selectedScope
        guard target.kind == .chat ? target.refId == nil : (target.refId ?? 0) > 0 else {
            errorMessage = "请先确认新会话归属"
            return
        }
        if currentSessionId != nil || !selection.key.matches(target) { startDraft(scope: target) }
        let epoch = selection
        guard !drafts.hasSubmission(for: epoch.key), creating.insert(epoch.key).inserted else { return }
        defer { creating.remove(epoch.key) }
        stopPolling()
        do {
            let session = try await api.createSession(title: "", agentKind: agentKind, scope: target)
            guard drafts.isActive else { return }
            guard let actual = session.businessScope, epoch.key.matches(actual),
                  !sessions.contains(where: { $0.sessionId == session.sessionId }) else {
                throw SendIssue("新会话归属未确认，原稿已保留，请核对会话列表。")
            }
            sessionsRequest = UUID()
            sessions.insert(session, at: 0)
            guard drafts.matches(epoch) else { return }
            drafts.bindLocal(epoch.key, to: session.sessionId, scope: actual)
            activate(.session(session.sessionId), scope: actual.title.isEmpty ? target : actual)
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func deleteSession(_ sessionId: String) async {
        guard drafts.isActive, !deleting.contains(sessionId) else { return }
        let state = sessions.first { $0.sessionId == sessionId }?.taskState
        guard !(currentSessionId == sessionId && isStreaming), state != "queued", state != "running",
              !drafts.hasSubmission(sessionID: sessionId) else {
            errorMessage = "该会话正在运行，请先明确停止或等待完成后再删除。"
            return
        }
        let epoch = selection
        deleting.insert(sessionId)
        defer { deleting.remove(sessionId) }
        do {
            let count = try await api.deleteSession(sessionId: sessionId)
            guard drafts.isActive else { return }
            guard count > 0 else { throw SendIssue("未确认删除，草稿已保留。") }
            sessionsRequest = UUID()
            sessions.removeAll { $0.sessionId == sessionId }
            if currentSessionId == sessionId { activate(.local(UUID()), scope: .chat) }
            drafts.discardSession(sessionId)
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func renameSession(id: String, title: String) async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let updated = try await api.renameSession(sessionId: id, title: title)
            guard drafts.isActive, updated.sessionId == id else { return }
            // 重命名只确认标题，不用它覆盖同时刷新过的归属和任务状态。
            if let index = sessions.firstIndex(where: { $0.sessionId == updated.sessionId }) {
                sessions[index].title = updated.title
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func loadBackends() async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let options = try await api.fetchBackends()
            guard drafts.isActive else { return }
            backends = options
            if selectedBackend == nil {
                if let first = options.first(where: { $0.available }) ?? options.first {
                    selectedBackend = first.kind
                    selectedModel = first.defaultModel
                }
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    // MARK: - 统一发送入口

    public func intent(_ mode: SendMode? = nil) -> SendIntent {
        SendIntent(owner: draftOwner, revision: draft.revision, mode: mode ?? draft.sendMode, targetRun: activeRunToken)
    }

    public func preview(_ intent: SendIntent) -> SendSnapshot? {
        guard validate(intent) else { return nil }
        return SendSnapshot(intent: intent, draft: draft, scope: sendScope, agents: agentSpecs)
    }

    private func checkDestination() throws {
        guard !isLoadingHistory, isScopeConfirmed else { throw SendIssue("正在确认归属，草稿已保留。") }
        guard selectedSession?.status != "archived" else { throw SendIssue("会话已归档，不能发送。草稿已保留。") }
    }

    private func validate(_ intent: SendIntent) -> Bool {
        guard drafts.matches(intent.owner) else { return false }
        do {
            guard intent.revision == draft.revision else { throw SendIssue("草稿已更改，请重新确认。") }
            try checkDestination()
            guard !isCreatingSession, !isSubmitting, !deleting.contains(currentSessionId ?? "") else {
                throw SendIssue("正在处理上一次操作，请稍候。")
            }
            try OutgoingBuilder.validate(draft, mode: intent.mode, scope: sendScope)
            switch intent.mode {
            case .message:
                guard currentSessionId != nil else { throw SendIssue("请先选择或新建会话，草稿已保留。") }
                guard !isStreaming else { throw SendIssue("请等待当前回答完成。") }
            case .background:
                let standard = backends.first(where: { $0.available })
                let customModel = !(selectedModel ?? "").isEmpty && selectedModel != standard?.defaultModel
                guard !isStreaming, selectedAgents.isEmpty, selectedThinkingLevel.isEmpty, !customModel,
                      selectedBackend == nil || selectedBackend == standard?.kind else {
                    throw SendIssue("后台任务不支持当前运行或指定模型配置，请改为普通发送。")
                }
            case .steer, .followUp:
                guard let target = intent.targetRun, target == activeRunToken, canSteer, !isSteering else {
                    throw SendIssue("本轮已结束或不支持排队，草稿已保留。")
                }
            }
            return true
        } catch {
            errorMessage = error.localizedDescription
            return false
        }
    }

    @discardableResult
    public func submit(_ intent: SendIntent) -> Task<Void, Never>? {
        guard let snapshot = preview(intent) else { return nil }
        return start(snapshot)
    }

    @discardableResult
    public func confirm(_ snapshot: SendSnapshot) -> Task<Void, Never>? {
        guard validate(snapshot.intent) else { return nil }
        guard snapshot.draft == draft, snapshot.agents == agentSpecs, snapshot.scope == sendScope else {
            errorMessage = "内容、归属或模型已更改，请重新预览。"
            return nil
        }
        return start(snapshot)
    }

    private func start(_ snapshot: SendSnapshot) -> Task<Void, Never>? {
        dismissError()
        drafts.stage(snapshot)
        if snapshot.intent.mode == .message {
            startStream(snapshot)
            return streamTask
        }
        if snapshot.intent.mode != .background { isSteering = true }
        let task = Task { [weak self] in
            guard let self else { return }
            defer { self.pendingSubmissions[snapshot.id] = nil }
            if snapshot.intent.mode == .background { await self.sendTask(snapshot) }
            else { await self.enqueue(snapshot) }
        }
        pendingSubmissions[snapshot.id] = task
        return task
    }

    public func send(text: String, attachments: [OutgoingAttachment] = []) {
        guard prepareInput(text: text, attachments: attachments) else { return }
        submit(intent(.message))
    }

    private func supportsSteering(_ specs: [AgentSpec]) -> Bool {
        guard specs.count == 1, let kind = specs.first?.kind else { return false }
        return backends.first(where: { $0.kind == kind && $0.available })?.capabilities?.steer == true
    }

    // MARK: - Send / stream

    private func startStream(_ snapshot: SendSnapshot) {
        guard let sessionId = snapshot.draft.key.sessionID, let idempotencyKey = snapshot.idempotencyKey else {
            drafts.finish(snapshot, confirmed: false)
            return
        }
        let epoch = snapshot.intent.owner.selection
        let userMessageId = UUID().uuidString
        let runToken = snapshot.id
        latestTurn = runToken
        activeSnapshot = snapshot
        submittedRun = false
        runSupportsSteering = supportsSteering(snapshot.agents)
        let specs = snapshot.agents
        let multi = specs.count > 1
        let laneBubbleIds = multi ? specs.map { _ in UUID().uuidString } : []
        let assistantId = laneBubbleIds.first ?? UUID().uuidString
        unsubmittedBubbleIDs = Set(laneBubbleIds + [userMessageId, assistantId])
        uiActionBanner = nil
        messages.append(Transcript.userBubble(id: userMessageId, content: OutgoingBuilder.base(snapshot)))
        if multi {
            for (index, spec) in specs.enumerated() {
                messages.append(CopilotMessage(
                    id: laneBubbleIds[index], role: .assistant, content: "",
                    streaming: true, agentKind: spec.kind, model: spec.model
                ))
            }
            activeLaneAgents = Set(specs.map(\.kind))
        } else {
            messages.append(CopilotMessage(id: assistantId, role: .assistant, content: "", streaming: true))
            activeLaneAgents = []
        }
        isStreaming = true
        queuedSteers = []
        lastEventId = 0
        errorMessage = nil
        clearLastError()
        activeRunToken = runToken
        turnOutputTokens = 0
        turnInputTokens = 0
        turnCacheReadTokens = 0
        turnCacheWriteTokens = 0

        let api = self.api

        streamTask = Task { [weak self] in
            guard let self, self.drafts.matches(epoch), self.activeRunToken == runToken else { return }
            var attempt = SendAttempt()
            do {
                try Task.checkCancellation()
                try self.checkDestination()
                for attachment in snapshot.draft.attachments {
                    guard let data = attachment.data else { throw SendIssue("附件需重新选择") }
                    let receipt = try await api.uploadAttachment(
                        sessionId: sessionId, filename: attachment.filename, mime: attachment.mime, data: data
                    )
                    try Task.checkCancellation()
                    guard self.drafts.matches(epoch), self.activeRunToken == runToken else { return }
                    try self.checkDestination()
                    attempt.receipts[attachment.id] = receipt
                }
                let outgoing = try OutgoingBuilder.message(snapshot, receipts: attempt.receipts)
                if let index = self.messages.firstIndex(where: { $0.id == userMessageId }) {
                    self.messages[index] = Transcript.userBubble(id: userMessageId, content: outgoing)
                }
                attempt.submitted = true
                self.submittedRun = true
                self.unsubmittedBubbleIDs = []
                let stream = try await api.sendMessage(
                    sessionId: sessionId, message: outgoing, agents: specs, idempotencyKey: idempotencyKey
                )
                // 返回流对象不是接收证明。只认当前轮、当前会话、带服务端消息 ID 的成功终帧。
                for try await frame in stream {
                    guard self.activeRunToken == runToken, self.drafts.matches(epoch), !Task.isCancelled else { break }
                    var event = frame.event
                    guard event.sessionId == nil || event.sessionId == sessionId else { continue }
                    event.sessionId = sessionId
                    attempt.receivedFrame = true
                    if let id = frame.id, id > self.lastEventId { self.lastEventId = id }
                    if event.type == "error" { attempt.sawError = true }
                    if event.type == "done", !attempt.sawError, (event.messageId ?? 0) > 0,
                       ["ok", "degraded"].contains(event.finishReason ?? "ok"),
                       !multi || self.activeLaneAgents.contains(event.agent ?? "") {
                        attempt.confirmedLanes.insert(event.agent ?? "")
                        if !multi || attempt.confirmedLanes.count == specs.count {
                            self.drafts.finish(snapshot, confirmed: true)
                            self.activeSnapshot = nil
                        }
                    }
                    if multi {
                        if event.type == "done", let agent = event.agent, self.activeLaneAgents.contains(agent) {
                            _ = StreamAccumulator.applyLane(
                                event, to: &self.messages, approvals: &self.approvals, questions: &self.questions
                            )
                            self.activeLaneAgents.remove(agent)
                            if self.activeLaneAgents.isEmpty {
                                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: false)
                            }
                        } else if !StreamAccumulator.applyLane(
                            event, to: &self.messages, approvals: &self.approvals, questions: &self.questions
                        ) && (event.agent ?? "").isEmpty {
                            // 不带 agent 的轮级帧（审批/提问/usage）仍走单栏归并；带了 agent
                            // 但栏已收尾的帧（迟到 delta / 重复 done）丢掉，不污染其它栏。
                            StreamAccumulator.apply(
                                event, to: &self.messages, approvals: &self.approvals, questions: &self.questions
                            )
                        }
                    } else {
                        StreamAccumulator.apply(
                            event,
                            to: &self.messages,
                            approvals: &self.approvals,
                            questions: &self.questions
                        )
                    }
                    self.handleUIFrame(event)
                    if let usage = StreamAccumulator.usageFrom(event) {
                        self.turnOutputTokens += usage.output
                        self.turnInputTokens += usage.input
                        self.turnCacheReadTokens += usage.cacheRead
                        self.turnCacheWriteTokens += usage.cacheWrite
                    }
                    if event.type == "error" {
                        self.errorMessage = event.message ?? "请求失败"
                        self.lastErrorCode = event.code
                        self.lastErrorScope = event.scope
                        self.lastErrorDetail = event.detail
                    }
                    if event.type == "done", let used = event.contextUsedTokens {
                        self.contextUsage = ContextUsage(
                            used: used,
                            total: event.contextTotalTokens ?? self.contextUsage.total
                        )
                    }
                }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: false)
            } catch {
                guard self.drafts.matches(epoch), self.activeRunToken == runToken else { return }
                let cancelled = error is CancellationError || (error as? FachuanAPIError) == .cancelled
                if !cancelled { self.errorMessage = Self.errorMessage(for: error) }
                if !attempt.submitted {
                    self.removeLocalTurn(userMessageId: userMessageId, assistantIds: laneBubbleIds + [assistantId])
                }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: !cancelled)
                if attempt.receivedFrame && !cancelled && !Task.isCancelled {
                    await self.recoverFromDisconnect(sessionId: sessionId, lastEventId: self.lastEventId)
                }
            }
        }
    }

    /// 撤掉本轮本地未落库的气泡（用户气泡 + 各栏占位）。
    private func removeLocalTurn(userMessageId: String, assistantIds: [String]) {
        let ids = Set([userMessageId] + assistantIds)
        messages.removeAll { ids.contains($0.id) }
    }

    /// `ui_action` / `ui_snapshot_request` 帧：置横幅、回执。原生端只支持打开 Copilot。
    private func handleUIFrame(_ event: AgentStreamEvent) {
        let epoch = selection, turn = latestTurn
        switch event.type {
        case "ui_action":
            let action = event.action ?? ""
            uiActionBanner = (action: action, state: "running")
            guard let callId = event.callId, !callId.isEmpty else { return }
            let supported = action == "ui_copilot_open"
            Task { [weak self] in
                guard let self, self.drafts.matches(epoch), self.latestTurn == turn else { return }
                try? await self.api.submitUiActionResult(
                    callId: callId,
                    outcome: supported ? "ok" : "aborted",
                    code: supported ? "" : "unsupported",
                    detail: supported ? "" : "原生端不支持该页面动作",
                    observedLocation: "native"
                )
                guard self.drafts.matches(epoch), self.latestTurn == turn else { return }
                self.uiActionBanner = (action: action, state: supported ? "ok" : "error")
                try? await Task.sleep(nanoseconds: 1_200_000_000)
                guard self.drafts.matches(epoch), self.latestTurn == turn else { return }
                if self.uiActionBanner?.action == action { self.uiActionBanner = nil }
            }

        case "ui_snapshot_request":
            guard let requestId = event.requestId, !requestId.isEmpty else { return }
            Task { [weak self] in
                guard let self, self.drafts.matches(epoch), self.latestTurn == turn else { return }
                try? await self.api.submitUiSnapshot(
                    requestId: requestId,
                    state: [:],
                    route: "native",
                    note: "原生端无页面状态",
                    availableActions: [],
                    blockedActions: [],
                    privateState: [:]
                )
            }

        default:
            break
        }
    }

    /// 仅断开本地订阅，并把未确认的稿件交回原所有者。
    private func detachStream() {
        streamTask?.cancel()
        streamTask = nil
        if let activeSnapshot { drafts.finish(activeSnapshot, confirmed: false) }
        activeSnapshot = nil
        activeRunToken = nil
        submittedRun = false
        unsubmittedBubbleIDs = []
        isStreaming = false
        activeLaneAgents = []
        queuedSteers = []
    }

    public func stop() {
        guard let turn = activeRunToken else { return }
        let epoch = selection, shouldAbort = submittedRun
        if !unsubmittedBubbleIDs.isEmpty {
            messages.removeAll { unsubmittedBubbleIDs.contains($0.id) }
        }
        detachStream()
        for index in messages.indices where messages[index].streaming {
            messages[index].streaming = false
            if messages[index].role == .assistant {
                // 停止 = 截断：标 truncated，让「继续写」（canContinue）可用（与 Web markInterrupted 同口径）
                messages[index].truncated = true
            }
        }
        for index in messages.indices where messages[index].role == .tool {
            if messages[index].toolState == .running || messages[index].toolState == .paused || messages[index].streaming {
                messages[index].streaming = false
                messages[index].toolState = .stopped
                if messages[index].toolEndedAt == nil { messages[index].toolEndedAt = Date() }
            }
        }
        guard shouldAbort, let sessionId = currentSessionId else { return }
        let api = self.api
        Task { [weak self] in
            guard let self, self.drafts.isActive else { return }
            _ = try? await api.abort(sessionId: sessionId)
            try? await Task.sleep(nanoseconds: 400_000_000)
            guard self.drafts.matches(epoch), self.latestTurn == turn else { return }
            if let rows = try? await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: nil),
               self.drafts.matches(epoch), self.latestTurn == turn {
                self.messages = Transcript.historyToMessages(rows)
                await self.refreshContextUsage(sessionId: sessionId)
            }
            await self.refreshSessions()
        }
    }

    public func refreshContextUsage(sessionId: String) async {
        let epoch = selection, turn = latestTurn
        if currentSessionId == sessionId, let stats = try? await api.sessionStats(sessionId: sessionId),
           drafts.matches(epoch), latestTurn == turn {
            contextUsage = ContextUsage(used: stats.contextUsedTokens, total: stats.contextTotalTokens)
        }
    }

    private func completeRun(sessionId: String, assistantId: String, runToken: UUID, failed: Bool) {
        guard activeRunToken == runToken, currentSessionId == sessionId else { return }
        if let snapshot = activeSnapshot {
            drafts.finish(snapshot, confirmed: false)
            activeSnapshot = nil
            if errorMessage == nil { errorMessage = "未收到完成确认，原稿已保留。请先核对会话，避免重复提交。" }
        }
        unsubmittedBubbleIDs = []
        if let index = messages.firstIndex(where: { $0.id == assistantId }) {
            if messages[index].streaming {
                messages[index].streaming = false
            }
            if failed {
                messages[index].failed = true
            }
        }
        // 收尾结算：仍在 running/paused 的工具行（断线/停止时 tool_result 不会再来）
        for index in messages.indices where messages[index].role == .tool {
            if messages[index].toolState == .running || messages[index].toolState == .paused || messages[index].streaming {
                messages[index].streaming = false
                messages[index].toolState = failed ? .error : .stopped
                if messages[index].toolEndedAt == nil { messages[index].toolEndedAt = Date() }
            }
        }
        activeRunToken = nil
        streamTask = nil
        isStreaming = false
        activeLaneAgents = []
        queuedSteers = []
        Task { [weak self] in await self?.refreshSessions() }
    }

    /// 断线恢复：按 `last_event_id` 回放漏掉的控制帧（审批/提问/done 等），再把转录与
    /// 服务端历史对齐（历史刷新会带回落库的 assistant 行）。与 Web `replayMissedFrames` 同口径。
    private func recoverFromDisconnect(sessionId: String, lastEventId: Int) async {
        guard currentSessionId == sessionId else { return }
        let epoch = selection, turn = latestTurn
        if lastEventId > 0, let events = try? await api.replayEvents(sessionId: sessionId, lastEventId: lastEventId) {
            guard drafts.matches(epoch), latestTurn == turn else { return }
            for var event in events where event.sessionId == nil || event.sessionId == sessionId {
                event.sessionId = sessionId
                StreamAccumulator.apply(event, to: &messages, approvals: &approvals, questions: &questions)
                if event.type == "done", let used = event.contextUsedTokens {
                    contextUsage = ContextUsage(used: used, total: event.contextTotalTokens ?? contextUsage.total)
                }
            }
        }
        guard drafts.matches(epoch), latestTurn == turn else { return }
        if let rows = try? await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: nil),
           drafts.matches(epoch), latestTurn == turn, !rows.isEmpty || messages.isEmpty {
            messages = Transcript.historyToMessages(rows)
            await refreshContextUsage(sessionId: sessionId)
        }
        await refreshSessions()
    }

    // MARK: - Live controls (steer / follow-up / queue / tool cancel / regenerate)

    public func steer(text: String) async {
        guard prepareInput(text: text) else { return }
        await submit(intent(.steer))?.value
    }

    public func followUp(text: String) async {
        guard prepareInput(text: text) else { return }
        await submit(intent(.followUp))?.value
    }

    private func enqueue(_ snapshot: SendSnapshot) async {
        let epoch = snapshot.intent.owner.selection
        let turn = snapshot.intent.targetRun
        let followUp = snapshot.intent.mode == .followUp
        let label = followUp ? "追问" : "插话"
        var confirmed = false
        defer {
            drafts.finish(snapshot, confirmed: confirmed)
            if drafts.matches(epoch) { isSteering = false }
        }
        guard drafts.matches(epoch), let id = snapshot.draft.key.sessionID, turn == activeRunToken,
              canSteer, !Task.isCancelled else { return }
        do {
            try checkDestination()
            let receipt = try await (followUp ? api.followUp(sessionId: id, message: snapshot.text)
                                              : api.steer(sessionId: id, message: snapshot.text))
            let queued = receipt.disposition == "queued" || receipt.disposition == "follow_up"
            confirmed = receipt.success && (queued || receipt.disposition == "handled")
            guard drafts.matches(epoch), activeRunToken == turn else { return }
            if !confirmed { errorMessage = "\(label)未被接受，草稿已保留。" }
            else if queued { queuedSteers.append(snapshot.text) }
        } catch {
            guard drafts.matches(epoch), latestTurn == turn else { return }
            if case FachuanAPIError.http(409, _) = error {
                errorMessage = "本轮对话已结束，\(label)未送达"
            } else { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 撤回已排队的插话 / 追问。
    public func revokeQueuedSteers() async {
        guard let sessionId = currentSessionId, !queuedSteers.isEmpty else { return }
        let epoch = selection, turn = latestTurn
        do {
            let receipt = try await api.clearQueue(sessionId: sessionId)
            guard drafts.matches(epoch), latestTurn == turn, receipt.success else { return }
            queuedSteers = []
        } catch {
            if drafts.matches(epoch), latestTurn == turn { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 单点取消一个运行中的工具调用（不影响整轮）。
    public func cancelTool(_ toolCallId: String) async {
        guard let sessionId = currentSessionId, !toolCallId.isEmpty else { return }
        let epoch = selection, turn = latestTurn
        do {
            let receipt = try await api.cancelTool(sessionId: sessionId, toolCallId: toolCallId)
            guard drafts.matches(epoch), latestTurn == turn else { return }
            if receipt.ok {
                if let index = messages.lastIndex(where: { $0.role == .tool && $0.toolCallId == toolCallId }) {
                    messages[index].toolState = .stopped
                    messages[index].toolEndedAt = Date()
                }
            } else if !receipt.reason.isEmpty {
                errorMessage = receipt.reason
            }
        } catch {
            if drafts.matches(epoch), latestTurn == turn { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 重生成 / 续写（复用原提问，旧回答由服务端标 superseded；流结束后刷新历史去旧）。
    public func regenerate(fromMessageId: Int, mode: RegenerateMode) {
        guard let sessionId = currentSessionId, !isStreaming, !isSubmitting, !deleting.contains(sessionId) else { return }
        guard fromMessageId > 0, let target = messages.first(where: { $0.serverId == fromMessageId && $0.role == .assistant }) else {
            errorMessage = "这条回答还没落库，暂时不能重生成"
            return
        }
        do { try checkDestination() } catch { errorMessage = error.localizedDescription; return }
        let epoch = selection
        let lane = target.agentKind
        let assistantId = UUID().uuidString
        let runToken = UUID()
        messages.append(CopilotMessage(
            id: assistantId, role: .assistant, content: "", streaming: true,
            agentKind: lane, model: target.model
        ))
        isStreaming = true
        errorMessage = nil
        clearLastError()
        activeRunToken = runToken
        latestTurn = runToken
        submittedRun = true
        runSupportsSteering = supportsSteering(lane.map { [AgentSpec(kind: $0)] } ?? agentSpecs)
        lastEventId = 0
        uiActionBanner = nil
        let api = self.api
        streamTask = Task { [weak self] in
            guard let self, self.drafts.matches(epoch), self.activeRunToken == runToken else { return }
            var receivedFrame = false
            do {
                let stream = try await api.regenerate(
                    sessionId: sessionId, fromMessageId: fromMessageId,
                    mode: mode, agent: lane
                )
                for try await frame in stream {
                    guard !Task.isCancelled, self.activeRunToken == runToken, self.drafts.matches(epoch) else { return }
                    guard frame.event.sessionId == nil || frame.event.sessionId == sessionId else { continue }
                    receivedFrame = true
                    if let id = frame.id, id > self.lastEventId { self.lastEventId = id }
                    var event = frame.event
                    if event.sessionId == nil { event.sessionId = sessionId }
                    StreamAccumulator.apply(event, to: &self.messages, approvals: &self.approvals, questions: &self.questions)
                    self.handleUIFrame(event)
                    if let usage = StreamAccumulator.usageFrom(event) {
                        self.turnOutputTokens += usage.output
                        self.turnInputTokens += usage.input
                        self.turnCacheReadTokens += usage.cacheRead
                        self.turnCacheWriteTokens += usage.cacheWrite
                    }
                    if event.type == "error" {
                        self.errorMessage = event.message ?? "重生成失败"
                        self.lastErrorCode = event.code
                        self.lastErrorScope = event.scope
                        self.lastErrorDetail = event.detail
                    }
                    if event.type == "done", let used = event.contextUsedTokens {
                        self.contextUsage = ContextUsage(used: used, total: event.contextTotalTokens ?? self.contextUsage.total)
                    }
                }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: false)
                // 服务端是真相：superseded 旧气泡与新主键都在那边 → 重拉历史
                if self.drafts.matches(epoch), self.latestTurn == runToken,
                   let rows = try? await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: nil),
                   self.drafts.matches(epoch), self.latestTurn == runToken {
                    self.messages = Transcript.historyToMessages(rows)
                }
            } catch is CancellationError {
                if !receivedFrame, self.activeRunToken == runToken { self.messages.removeAll { $0.id == assistantId } }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: false)
            } catch {
                let cancelled = (error as? FachuanAPIError) == .cancelled
                if self.activeRunToken == runToken, self.currentSessionId == sessionId {
                    self.errorMessage = Self.errorMessage(for: error)
                }
                if !receivedFrame, self.activeRunToken == runToken { self.messages.removeAll { $0.id == assistantId } }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: !cancelled)
            }
        }
    }

    // MARK: - Approvals / questions

    public func loadPending() async {
        guard isScopeConfirmed, let sessionId = currentSessionId else { return }

        let epoch = selection, turn = latestTurn
        let pendingApprovalRows = try? await api.pendingApprovals()
        guard drafts.matches(epoch), latestTurn == turn, !Task.isCancelled else { return }
        if let pendingApprovalRows {
            // 严格相等：审批是合规闸门，缺 session_id 的项宁可丢弃也不能跨会话展示
            for approval in pendingApprovalRows where approval.sessionId == sessionId {
                if !approvals.contains(where: { $0.approvalId == approval.approvalId }) {
                    approvals.append(approval)
                }
            }
        }

        let pendingQuestionRows = try? await api.pendingQuestions()
        guard drafts.matches(epoch), latestTurn == turn, !Task.isCancelled else { return }
        if let pendingQuestionRows {
            for question in pendingQuestionRows where question.sessionId == sessionId {
                if !questions.contains(where: { $0.questionId == question.questionId }) {
                    questions.append(question)
                }
            }
        }
    }

    /// 给一条已落库消息点赞/点踩（`rating`: `up` / `down` / `none`）。
    public func rate(messageId: Int, rating: String) async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let receipt = try await api.rateMessage(messageId: messageId, rating: rating)
            guard drafts.matches(epoch) else { return }
            if let index = messages.firstIndex(where: { $0.serverId == receipt.messageId }) {
                messages[index].rating = receipt.rating.isEmpty ? nil : receipt.rating
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func approve(_ approval: PendingApproval, approved: Bool, reason: String = "") async {
        guard isScopeConfirmed, let id = currentSessionId, id == approval.sessionId, approvals.contains(approval) else { return }
        let epoch = selection
        do {
            let result = try await api.decideApproval(
                approvalId: approval.approvalId,
                approved: approved,
                reason: reason
            )
            guard drafts.matches(epoch) else { return }
            if result.success {
                approvals.removeAll { $0.approvalId == approval.approvalId }
            } else {
                errorMessage = result.error ?? "审批提交失败"
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func answer(question: PendingQuestion, answers: [QuestionAnswerItem], skipped: Bool = false) async {
        guard isScopeConfirmed, let id = currentSessionId, id == question.sessionId, questions.contains(question) else { return }
        let epoch = selection
        do {
            let receipt = try await api.answerQuestion(
                questionId: question.questionId,
                answers: answers,
                skipped: skipped
            )
            guard drafts.matches(epoch) else { return }
            if receipt.success || receipt.accepted == true {
                // 超时后补交：后端 success=false 但 accepted=true（答案已记录，本轮已继续）
                questions.removeAll { $0.questionId == question.questionId }
                if let note = receipt.note, !note.isEmpty {
                    errorMessage = note
                }
            } else {
                errorMessage = receipt.error ?? receipt.note ?? "提交答案失败"
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    // MARK: - History paging

    /// 往更早翻一页历史（`beforeId` = 当前最早一条已落库消息的主键）。
    public func loadOlderHistory() async {
        guard let sessionId = currentSessionId, !isLoadingOlder, !noMoreHistory,
              !isLoadingHistory, !isStreaming else { return }
        guard let beforeId = messages.first(where: { $0.serverId != nil })?.serverId else { return }
        let epoch = selection
        isLoadingOlder = true
        defer { if drafts.matches(epoch) { isLoadingOlder = false } }
        let rows = try? await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: beforeId)
        guard drafts.matches(epoch), let rows else { return }
        if rows.count < 200 { noMoreHistory = true }
        let older = Transcript.historyToMessages(rows)
        let existing = Set(messages.compactMap(\.serverId))
        let unique = older.filter { item in
            guard let serverId = item.serverId else { return true }
            return !existing.contains(serverId)
        }
        messages.insert(contentsOf: unique, at: 0)
    }

    // MARK: - Background tasks

    public func submitTask(text: String) async {
        guard prepareInput(text: text) else { return }
        await submit(intent(.background))?.value
    }

    private func sendTask(_ snapshot: SendSnapshot) async {
        let epoch = snapshot.intent.owner.selection
        guard drafts.matches(epoch), !Task.isCancelled else {
            drafts.finish(snapshot, confirmed: false)
            return
        }
        do {
            try checkDestination()
            let receipt = try await api.submitTask(message: snapshot.text, title: "", scope: snapshot.scope)
            guard !receipt.sessionId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  !receipt.taskId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  ["queued", "running", "succeeded"].contains(receipt.taskState) else {
                throw FachuanAPIError.invalidResponse
            }
            drafts.finish(snapshot, confirmed: true)
            await refreshSessions()
            guard drafts.matches(epoch), draft.revision == snapshot.draft.revision &+ 1, !isStreaming,
                  let task = sessions.first(where: { $0.sessionId == receipt.sessionId && $0.origin == "task" }),
                  let scope = task.businessScope, snapshot.draft.key.matches(scope) else { return }
            await selectSession(receipt.sessionId)
        } catch {
            drafts.finish(snapshot, confirmed: false)
            if drafts.matches(epoch) { errorMessage = "未确认后台任务是否提交，草稿已保留。请先核对任务列表。" }
        }
    }

    /// 取消当前会话的后台任务（仅任务会话且排队/运行中可取消）。
    public func cancelTask() async {
        guard let sessionId = currentSessionId,
              let session = sessions.first(where: { $0.sessionId == sessionId }),
              session.origin == "task",
              session.taskState == "queued" || session.taskState == "running" else { return }
        let epoch = selection
        do {
            let receipt = try await api.cancelTask(sessionId: sessionId)
            guard drafts.matches(epoch) else { return }
            if !receipt.success, !receipt.message.isEmpty {
                errorMessage = receipt.message
            }
            await refreshSessions()
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    // MARK: - Skills / usage

    public func loadSkills() async {
        if drafts.isActive, let list = try? await api.fetchSkills(), drafts.isActive {
            skills = list
        }
    }

    public func toggleSkill(key: String, enabled: Bool) async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let receipt = try await api.toggleSkill(key: key, enabled: enabled)
            guard drafts.matches(epoch) else { return }
            if let index = skills.firstIndex(where: { $0.key == key }) {
                skills[index].enabled = receipt.enabled
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func loadUsage(days: Int = 30) async {
        if drafts.isActive, let result = try? await api.fetchUsage(days: days), drafts.isActive {
            usage = result
        }
    }

    // MARK: - Scope folders / global search

    private static func folderCacheKey(scope: SessionScope, subpath: String) -> String {
        "\(scope.origin):\(scope.refId ?? 0):\(subpath)"
    }

    public func loadFolderEntries(scope: SessionScope, subpath: String) async -> FolderEntries? {
        guard isScopeConfirmed, selection.key.matches(scope), scope.kind != .chat else { return nil }
        let owner = draftOwner, request = UUID()
        let key = Self.folderCacheKey(scope: scope, subpath: subpath)
        folderRequests[key] = request
        let result = try? await api.fetchFolderEntries(scope: scope, subpath: subpath)
        guard drafts.matches(owner), folderRequests[key] == request, !Task.isCancelled else { return nil }
        return result
    }

    /// 缓存只在本次登录、当前选择内有效。拒绝晚到的同目录旧响应和不可浏览子项。
    public func loadScopeFolderRows(scope: SessionScope) async -> [FolderFileEntry] {
        guard isScopeConfirmed, selection.key.matches(scope), scope.kind != .chat else { return [] }
        let owner = draftOwner, request = UUID()
        let key = "row:\(scope.origin):\(scope.refId ?? 0)"
        if let cached = folderCache[key] { return cached }
        folderRequests[key] = request
        guard let root = try? await api.fetchFolderEntries(scope: scope, subpath: ""), root.browsable,
              drafts.matches(owner), folderRequests[key] == request, !Task.isCancelled else { return [] }
        var rows = root.files
        for folder in root.folders.prefix(6) {
            let child = try? await api.fetchFolderEntries(scope: scope, subpath: folder.subpath)
            guard drafts.matches(owner), folderRequests[key] == request, !Task.isCancelled else { return [] }
            if let child, child.browsable { rows.append(contentsOf: child.files) }
        }
        folderCache[key] = rows
        return rows
    }

    private func search(_ query: String) async -> GlobalSearchResult? {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let owner = draftOwner, request = UUID()
        searchRequest = request
        guard !trimmed.isEmpty, drafts.isActive, !Task.isCancelled else { return nil }
        let result = try? await api.globalSearch(query: trimmed, limit: 5)
        guard drafts.matches(owner), searchRequest == request, !Task.isCancelled else { return nil }
        return result
    }

    public func globalSearch(query: String) async -> [SearchResultItem] {
        guard let result = await search(query) else { return [] }
        return result.cases + result.contracts
    }

    public func globalSearchCandidates(query: String) async -> [MentionCandidate] {
        guard let result = await search(query) else { return [] }
        var out: [MentionCandidate] = []
        for item in result.cases {
            out.append(MentionCandidate(
                kind: "case", refId: item.id, label: item.title, sublabel: item.subtitle,
                subpath: ".", ownerKind: "case", ownerId: item.id
            ))
        }
        for item in result.contracts {
            out.append(MentionCandidate(
                kind: "contract", refId: item.id, label: item.title, sublabel: item.subtitle,
                subpath: ".", ownerKind: "contract", ownerId: item.id
            ))
        }
        return out
    }

    /// 退登/换号不等于替用户中止服务端任务。先封存，再使所有订阅和迟到回调失效。
    public func invalidate() {
        guard drafts.isActive else { return }
        stopPolling()
        detachStream()
        for task in pendingSubmissions.values { task.cancel() }
        pendingSubmissions.removeAll()
        drafts.invalidate()
        clearProjection()
        currentScope = nil
        sessions = []
        scopeOptions = []
        skills = []
        usage = nil
        backends = []
        selectedAgents = []
        selectedBackend = nil
        selectedModel = nil
        selectedThinkingLevel = ""
    }

    // MARK: - Errors

    public func dismissError() {
        errorMessage = nil
        clearLastError()
    }

    private func clearLastError() {
        lastErrorCode = nil
        lastErrorScope = nil
        lastErrorDetail = nil
    }

    // MARK: - Helpers

    private static func errorMessage(for error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            return apiError.errorDescription ?? "请求失败"
        }
        return error.localizedDescription
    }
}
