import Foundation
import Observation

/// 纯函数式的 SSE 事件归并：把一帧 `AgentStreamEvent` 应用到转录与待办卡片。
public enum StreamAccumulator {
    /// 把一帧事件应用到消息/审批/提问列表。
    public static func apply(
        _ event: AgentStreamEvent,
        to messages: inout [CopilotMessage],
        approvals: inout [PendingApproval],
        questions: inout [PendingQuestion]
    ) {
        switch event.type {
        case "delta":
            guard let chunk = event.content, !chunk.isEmpty,
                  let index = currentAssistantIndex(in: messages) else { return }
            messages[index].content += chunk
            messages[index].thinkingDone = true

        case "thinking":
            guard let index = currentAssistantIndex(in: messages) else { return }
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
                  let index = currentAssistantIndex(in: messages) else { return }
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
            guard let index = currentAssistantIndex(in: messages) else { return }
            messages[index].failed = true

        case "done":
            guard let index = currentAssistantIndex(in: messages) else { return }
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
    public var sessions: [AgentSession] = []
    public var currentSessionId: String?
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
    /// 新会话归属（通用 / 项目 / 子项目）；send 时若当前会话为空先按它建会话。
    public var selectedScope: SessionScope = .chat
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

    private let api: any CopilotAPI
    private var streamTask: Task<Void, Never>?
    private var activeRunToken: UUID?

    public init(api: any CopilotAPI) {
        self.api = api
    }

    // MARK: - Sessions

    public func loadSessions() async {
        do {
            sessions = try await api.listSessions(limit: 200, origin: nil, caseId: nil, contractId: nil)
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    public func loadScopeOptions() async {
        do {
            scopeOptions = try await api.fetchScopeOptions()
        } catch {
            // 归属候选是增强信息，拉不到就只显示「通用」
        }
    }

    /// 手动压缩上下文（POST /sessions/{id}/compact）。
    public func compactContext() async {
        guard let sessionId = currentSessionId, !isCompacting, !isStreaming else { return }
        isCompacting = true
        defer { isCompacting = false }
        do {
            let receipt = try await api.compact(sessionId: sessionId)
            if receipt.compacted {
                contextUsage = ContextUsage(used: receipt.contextUsedTokens, total: receipt.contextTotalTokens)
            } else {
                errorMessage = "会话还没有对话历史，无需压缩"
            }
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    public func selectSession(_ sessionId: String) async {
        streamTask?.cancel()
        streamTask = nil
        activeRunToken = nil
        isStreaming = false

        currentSessionId = sessionId
        messages = []
        approvals = []
        questions = []
        queuedSteers = []
        contextUsage = ContextUsage()
        errorMessage = nil
        isLoadingHistory = true

        do {
            let rows = try await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: nil)
            if currentSessionId == sessionId {
                messages = Transcript.historyToMessages(rows)
            }
        } catch {
            if currentSessionId == sessionId {
                errorMessage = Self.errorMessage(for: error)
            }
        }
        guard currentSessionId == sessionId else { return }
        await loadPending()
        await refreshContextUsage(sessionId: sessionId)
        if currentSessionId == sessionId {
            isLoadingHistory = false
        }
    }

    public func newSession(agentKind: String? = nil, scope: SessionScope? = nil) async {
        do {
            let targetScope = scope ?? selectedScope
            let session = try await api.createSession(title: "", agentKind: agentKind, scope: targetScope)
            if let index = sessions.firstIndex(where: { $0.sessionId == session.sessionId }) {
                sessions[index] = session
            } else {
                sessions.insert(session, at: 0)
            }
            streamTask?.cancel()
            streamTask = nil
            activeRunToken = nil
            isStreaming = false
            currentSessionId = session.sessionId
            messages = []
            approvals = []
            questions = []
            queuedSteers = []
            contextUsage = ContextUsage()
            errorMessage = nil
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    public func deleteSession(_ sessionId: String) async {
        do {
            _ = try await api.deleteSession(sessionId: sessionId)
            sessions.removeAll { $0.sessionId == sessionId }
            if currentSessionId == sessionId {
                streamTask?.cancel()
                streamTask = nil
                activeRunToken = nil
                isStreaming = false
                currentSessionId = nil
                messages = []
                approvals = []
                questions = []
            }
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    public func renameSession(id: String, title: String) async {
        do {
            let updated = try await api.renameSession(sessionId: id, title: title)
            if let index = sessions.firstIndex(where: { $0.sessionId == updated.sessionId }) {
                sessions[index] = updated
            } else if let index = sessions.firstIndex(where: { $0.sessionId == id }) {
                sessions[index].title = title
            }
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    public func loadBackends() async {
        do {
            let options = try await api.fetchBackends()
            backends = options
            if selectedBackend == nil {
                if let first = options.first(where: { $0.available }) ?? options.first {
                    selectedBackend = first.kind
                    selectedModel = first.defaultModel
                }
            }
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    // MARK: - Send / stream

    public func send(text: String, attachments: [OutgoingAttachment] = []) {
        guard let sessionId = currentSessionId else {
            errorMessage = "请先选择或新建会话"
            return
        }
        guard !isStreaming, !isLoadingHistory else { return }

        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        let idempotencyKey = UUID().uuidString
        let userMessageId = UUID().uuidString
        let assistantId = UUID().uuidString
        let runToken = UUID()

        messages.append(CopilotMessage(id: userMessageId, role: .user, content: trimmed))
        messages.append(CopilotMessage(id: assistantId, role: .assistant, content: "", streaming: true))
        isStreaming = true
        queuedSteers = []
        lastEventId = 0
        errorMessage = nil
        activeRunToken = runToken
        turnOutputTokens = 0
        turnInputTokens = 0
        turnCacheReadTokens = 0
        turnCacheWriteTokens = 0

        let thinking = selectedThinkingLevel.isEmpty ? nil : selectedThinkingLevel
        let agents: [AgentSpec] = selectedBackend.map {
            [AgentSpec(kind: $0, model: selectedModel, thinkingLevel: thinking)]
        } ?? []
        let api = self.api

        streamTask = Task { [weak self] in
            guard let self else { return }
            // 阶段标记：附件阶段失败（还没落库、也没开流）要回滚气泡；
            // 开流之后失败只标 failed，保留用户气泡（与前端 turn-send 同口径）。
            var openedStream = false
            var receivedFrame = false
            do {
                // 附件按真实文件名/MIME 上传（后端按扩展名白名单校验），再拼引用块。
                var outgoing = trimmed
                for attachment in attachments {
                    let receipt = try await api.uploadAttachment(
                        sessionId: sessionId,
                        filename: attachment.filename,
                        mime: attachment.mime,
                        data: attachment.data
                    )
                    // 上传是 await：期间切会话 / 停止 → 丢弃本轮，不往新会话推消息
                    guard self.activeRunToken == runToken,
                          self.currentSessionId == sessionId,
                          !Task.isCancelled else {
                        self.messages.removeAll { $0.id == userMessageId || $0.id == assistantId }
                        self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: false)
                        return
                    }
                    outgoing = Transcript.appendAttachmentBlock(
                        outgoing,
                        filename: receipt.filename,
                        attachmentId: receipt.attachmentId
                    )
                }
                if let index = self.messages.firstIndex(where: { $0.id == userMessageId }) {
                    self.messages[index].content = outgoing
                }

                openedStream = true
                let stream = try await api.sendMessage(
                    sessionId: sessionId,
                    message: outgoing,
                    agents: agents,
                    idempotencyKey: idempotencyKey
                )
                for try await frame in stream {
                    if Task.isCancelled { break }
                    guard self.activeRunToken == runToken, self.currentSessionId == sessionId else { break }
                    receivedFrame = true
                    if let id = frame.id, id > self.lastEventId { self.lastEventId = id }
                    var event = frame.event
                    if event.sessionId == nil {
                        event.sessionId = sessionId
                    }
                    StreamAccumulator.apply(
                        event,
                        to: &self.messages,
                        approvals: &self.approvals,
                        questions: &self.questions
                    )
                    if let usage = StreamAccumulator.usageFrom(event) {
                        self.turnOutputTokens += usage.output
                        self.turnInputTokens += usage.input
                        self.turnCacheReadTokens += usage.cacheRead
                        self.turnCacheWriteTokens += usage.cacheWrite
                    }
                    if event.type == "error" {
                        self.errorMessage = event.message ?? "请求失败"
                    }
                    if event.type == "done", let used = event.contextUsedTokens {
                        self.contextUsage = ContextUsage(
                            used: used,
                            total: event.contextTotalTokens ?? self.contextUsage.total
                        )
                    }
                }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: false)
            } catch is CancellationError {
                if !openedStream {
                    self.messages.removeAll { $0.id == userMessageId || $0.id == assistantId }
                }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: false)
            } catch {
                let cancelled = (error as? FachuanAPIError) == .cancelled
                if self.activeRunToken == runToken, self.currentSessionId == sessionId {
                    self.errorMessage = Self.errorMessage(for: error)
                }
                // 附件阶段失败：本轮未落库也未开流 → 撤掉本地用户气泡与占位，避免重输后重复提问。
                // 开流后失败：保留用户气泡，占位标 failed（流可能已部分落库）。
                if !openedStream, self.activeRunToken == runToken {
                    self.messages.removeAll { $0.id == userMessageId || $0.id == assistantId }
                }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: !cancelled)
                // 真断线（非用户停止，且流已真正开始产出过帧）：按 lastEventId 回放控制帧，
                // 再对齐历史（与 Web 同口径）。开流即失败（根本没收到帧）不回放、不覆盖本地失败占位。
                if openedStream && receivedFrame && !cancelled && !Task.isCancelled {
                    await self.recoverFromDisconnect(sessionId: sessionId, lastEventId: self.lastEventId)
                }
            }
        }
    }

    public func stop() {
        streamTask?.cancel()
        streamTask = nil
        activeRunToken = nil
        isStreaming = false
        queuedSteers = []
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
        guard let sessionId = currentSessionId else { return }
        let api = self.api
        Task { [weak self] in
            _ = try? await api.abort(sessionId: sessionId)
            // 等服务端把已流出的部分冻结落库后对齐主键/内容（短暂延迟后重拉历史）
            try? await Task.sleep(nanoseconds: 400_000_000)
            guard let self, self.currentSessionId == sessionId, !self.isStreaming else { return }
            if let rows = try? await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: nil) {
                let loaded = Transcript.historyToMessages(rows)
                // 只替换已有部分：保留本地仍在的未落库气泡（理论上停止后服务端已落库）
                self.messages = loaded
                await self.refreshContextUsage(sessionId: sessionId)
            }
        }
    }

    /// 从 /stats 回填上下文水位（增强信息，失败静默）。
    public func refreshContextUsage(sessionId: String) async {
        if let stats = try? await api.sessionStats(sessionId: sessionId), currentSessionId == sessionId {
            contextUsage = ContextUsage(used: stats.contextUsedTokens, total: stats.contextTotalTokens)
        }
    }

    private func completeRun(sessionId: String, assistantId: String, runToken: UUID, failed: Bool) {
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
        guard activeRunToken == runToken else { return }
        activeRunToken = nil
        streamTask = nil
        isStreaming = false
    }

    /// 断线恢复：按 `last_event_id` 回放漏掉的控制帧（审批/提问/done 等），再把转录与
    /// 服务端历史对齐（历史刷新会带回落库的 assistant 行）。与 Web `replayMissedFrames` 同口径。
    private func recoverFromDisconnect(sessionId: String, lastEventId: Int) async {
        guard currentSessionId == sessionId else { return }
        var recovered = false
        if lastEventId > 0, let events = try? await api.replayEvents(sessionId: sessionId, lastEventId: lastEventId) {
            for var event in events {
                if event.sessionId == nil { event.sessionId = sessionId }
                StreamAccumulator.apply(event, to: &messages, approvals: &approvals, questions: &questions)
                if event.type == "done", let used = event.contextUsedTokens {
                    contextUsage = ContextUsage(used: used, total: event.contextTotalTokens ?? contextUsage.total)
                }
                recovered = true
            }
        }
        if let rows = try? await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: nil),
           !rows.isEmpty || messages.isEmpty {
            messages = Transcript.historyToMessages(rows)
            await refreshContextUsage(sessionId: sessionId)
        }
        _ = recovered
    }

    // MARK: - Live controls (steer / follow-up / queue / tool cancel / regenerate)

    /// 运行中插话：本轮工具调用后、下次模型调用前生效。失败写 errorMessage（409=本轮已结束）。
    public func steer(text: String) async {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let sessionId = currentSessionId, !trimmed.isEmpty, isStreaming, !isSteering else { return }
        isSteering = true
        defer { isSteering = false }
        do {
            let receipt = try await api.steer(sessionId: sessionId, message: trimmed)
            if receipt.success {
                queuedSteers.append(trimmed)
            } else {
                errorMessage = "插话未被接受"
            }
        } catch {
            if case FachuanAPIError.http(409, _) = error {
                errorMessage = "本轮对话已结束，插话未送达"
            } else {
                errorMessage = Self.errorMessage(for: error)
            }
        }
    }

    /// 本轮结束后自动续跑这条追加消息。
    public func followUp(text: String) async {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let sessionId = currentSessionId, !trimmed.isEmpty, isStreaming, !isSteering else { return }
        isSteering = true
        defer { isSteering = false }
        do {
            let receipt = try await api.followUp(sessionId: sessionId, message: trimmed)
            if receipt.success {
                queuedSteers.append(trimmed)
            } else {
                errorMessage = "追问未被接受"
            }
        } catch {
            if case FachuanAPIError.http(409, _) = error {
                errorMessage = "本轮对话已结束，追问未送达"
            } else {
                errorMessage = Self.errorMessage(for: error)
            }
        }
    }

    /// 撤回已排队的插话 / 追问。
    public func revokeQueuedSteers() async {
        guard let sessionId = currentSessionId, !queuedSteers.isEmpty else { return }
        do {
            _ = try await api.clearQueue(sessionId: sessionId)
            queuedSteers = []
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    /// 单点取消一个运行中的工具调用（不影响整轮）。
    public func cancelTool(_ toolCallId: String) async {
        guard let sessionId = currentSessionId, !toolCallId.isEmpty else { return }
        do {
            let receipt = try await api.cancelTool(sessionId: sessionId, toolCallId: toolCallId)
            if receipt.ok {
                if let index = messages.lastIndex(where: { $0.role == .tool && $0.toolCallId == toolCallId }) {
                    messages[index].toolState = .stopped
                    messages[index].toolEndedAt = Date()
                }
            } else if !receipt.reason.isEmpty {
                errorMessage = receipt.reason
            }
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    /// 重生成 / 续写（复用原提问，旧回答由服务端标 superseded；流结束后刷新历史去旧）。
    public func regenerate(fromMessageId: Int, mode: RegenerateMode) {
        guard let sessionId = currentSessionId, !isStreaming else { return }
        guard let target = messages.first(where: { $0.serverId == fromMessageId }) else {
            errorMessage = "这条回答还没落库，暂时不能重生成"
            return
        }
        let lane = target.agentKind
        let assistantId = UUID().uuidString
        let runToken = UUID()
        messages.append(CopilotMessage(
            id: assistantId, role: .assistant, content: "", streaming: true,
            agentKind: lane, model: target.model
        ))
        isStreaming = true
        errorMessage = nil
        activeRunToken = runToken
        let api = self.api
        streamTask = Task { [weak self] in
            guard let self else { return }
            var opened = false
            var receivedFrame = false
            do {
                opened = true
                let stream = try await api.regenerate(
                    sessionId: sessionId, fromMessageId: fromMessageId,
                    mode: mode, agent: lane
                )
                for try await frame in stream {
                    if Task.isCancelled { break }
                    guard self.activeRunToken == runToken, self.currentSessionId == sessionId else { break }
                    receivedFrame = true
                    if let id = frame.id, id > self.lastEventId { self.lastEventId = id }
                    var event = frame.event
                    if event.sessionId == nil { event.sessionId = sessionId }
                    StreamAccumulator.apply(event, to: &self.messages, approvals: &self.approvals, questions: &self.questions)
                    if let usage = StreamAccumulator.usageFrom(event) {
                        self.turnOutputTokens += usage.output
                        self.turnInputTokens += usage.input
                        self.turnCacheReadTokens += usage.cacheRead
                        self.turnCacheWriteTokens += usage.cacheWrite
                    }
                    if event.type == "error" { self.errorMessage = event.message ?? "重生成失败" }
                    if event.type == "done", let used = event.contextUsedTokens {
                        self.contextUsage = ContextUsage(used: used, total: event.contextTotalTokens ?? self.contextUsage.total)
                    }
                }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: false)
                // 服务端是真相：superseded 旧气泡与新主键都在那边 → 重拉历史
                if self.currentSessionId == sessionId {
                    if let rows = try? await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: nil) {
                        self.messages = Transcript.historyToMessages(rows)
                    }
                }
            } catch is CancellationError {
                if !opened { self.messages.removeAll { $0.id == assistantId } }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: false)
            } catch {
                let cancelled = (error as? FachuanAPIError) == .cancelled
                if self.activeRunToken == runToken, self.currentSessionId == sessionId {
                    self.errorMessage = Self.errorMessage(for: error)
                }
                if !opened, self.activeRunToken == runToken { self.messages.removeAll { $0.id == assistantId } }
                self.completeRun(sessionId: sessionId, assistantId: assistantId, runToken: runToken, failed: !cancelled)
            }
        }
    }

    // MARK: - Approvals / questions

    public func loadPending() async {
        guard let sessionId = currentSessionId else { return }

        let pendingApprovalRows = try? await api.pendingApprovals()
        guard currentSessionId == sessionId else { return }
        if let pendingApprovalRows {
            // 严格相等：审批是合规闸门，缺 session_id 的项宁可丢弃也不能跨会话展示
            for approval in pendingApprovalRows where approval.sessionId == sessionId {
                if !approvals.contains(where: { $0.approvalId == approval.approvalId }) {
                    approvals.append(approval)
                }
            }
        }

        let pendingQuestionRows = try? await api.pendingQuestions()
        guard currentSessionId == sessionId else { return }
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
        do {
            let receipt = try await api.rateMessage(messageId: messageId, rating: rating)
            if let index = messages.firstIndex(where: { $0.serverId == receipt.messageId }) {
                messages[index].rating = receipt.rating.isEmpty ? nil : receipt.rating
            }
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    public func approve(_ approval: PendingApproval, approved: Bool, reason: String = "") async {
        do {
            let result = try await api.decideApproval(
                approvalId: approval.approvalId,
                approved: approved,
                reason: reason
            )
            if result.success {
                approvals.removeAll { $0.approvalId == approval.approvalId }
            } else {
                errorMessage = result.error ?? "审批提交失败"
            }
        } catch {
            errorMessage = Self.errorMessage(for: error)
        }
    }

    public func answer(question: PendingQuestion, answers: [QuestionAnswerItem], skipped: Bool = false) async {
        do {
            let receipt = try await api.answerQuestion(
                questionId: question.questionId,
                answers: answers,
                skipped: skipped
            )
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
            errorMessage = Self.errorMessage(for: error)
        }
    }

    // MARK: - Helpers

    private static func errorMessage(for error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            return apiError.errorDescription ?? "请求失败"
        }
        return error.localizedDescription
    }
}
