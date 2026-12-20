import Foundation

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
    /// 返回 false = 没有匹配的栏，带栏标识的迟到帧不能回退写入别栏。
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

    /// 正常流和控制帧回放都绑定本轮的确切占位。回放时占位已经不再 streaming。
    static func apply(_ event: AgentStreamEvent, turnID: UUID, bubbleID: String?,
                      to messages: inout [CopilotMessage], approvals: inout [PendingApproval],
                      questions: inout [PendingQuestion]) {
        let count = messages.count
        applyCore(event, to: &messages, approvals: &approvals, questions: &questions, turnID: turnID) { rows in
            guard let bubbleID else { return nil }
            return rows.lastIndex { $0.role == .assistant && $0.id == bubbleID }
        }
        if messages.count > count { messages[count].localTurn = turnID }
    }

    private static func applyCore(
        _ event: AgentStreamEvent,
        to messages: inout [CopilotMessage],
        approvals: inout [PendingApproval],
        questions: inout [PendingQuestion],
        turnID: UUID? = nil,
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
            applyToolCall(event, turnID: turnID, to: &messages)

        case "tool_result":
            applyToolResult(event, turnID: turnID, to: &messages)

        case "tool_cancelled":
            guard let index = toolIndex(event, turnID: turnID, in: messages) else { return }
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

    private static func applyToolCall(_ event: AgentStreamEvent, turnID: UUID?, to messages: inout [CopilotMessage]) {
        let state: ToolState = event.status == "paused" ? .paused : .running
        if let index = toolIndex(event, turnID: turnID, in: messages) {
            guard messages[index].toolEndedAt == nil else { return }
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

    private static func applyToolResult(_ event: AgentStreamEvent, turnID: UUID?, to messages: inout [CopilotMessage]) {
        let result = event.result ?? ""
        let state: ToolState = event.isError == true ? .error : .ok
        if let index = toolIndex(event, turnID: turnID, in: messages) {
            // 本地撤销回执只表示已请求，仍可收取第一次结果；服务端终帧之后不再改正文和时间。
            guard messages[index].streaming || messages[index].toolEndedAt == nil else { return }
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

    private static func toolIndex(_ event: AgentStreamEvent, turnID: UUID?, in messages: [CopilotMessage]) -> Int? {
        guard let callId = event.toolCallId, !callId.isEmpty else { return nil }
        return messages.lastIndex {
            $0.role == .tool && $0.toolCallId == callId && (turnID == nil || $0.localTurn == turnID) &&
                (event.agent == nil || $0.agentKind == nil || event.agent == $0.agentKind)
        }
    }

    private static func nonEmpty(_ value: String?) -> String? {
        guard let value, !value.isEmpty else { return nil }
        return value
    }
}
