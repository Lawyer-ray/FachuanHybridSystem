import XCTest
@testable import FachuanKit

final class StateStreamAccumulatorTests: XCTestCase {
    private func makeEvent(_ type: String, _ configure: (inout AgentStreamEvent) -> Void = { _ in }) -> AgentStreamEvent {
        var event = AgentStreamEvent(type: type)
        configure(&event)
        return event
    }

    func testR10SameToolIDIsScopedToLaneAndSubscriptionAndDoesNotLeaveTerminalState() {
        var messages: [CopilotMessage] = []
        var approvals: [PendingApproval] = [], questions: [PendingQuestion] = []
        let first = UUID(), second = UUID()
        func apply(_ type: String, _ turn: UUID, _ agent: String, result: String? = nil) {
            let frame = makeEvent(type) { $0.agent = agent; $0.toolCallId = "same"; $0.result = result }
            StreamAccumulator.apply(frame, turnID: turn, bubbleID: nil, to: &messages, approvals: &approvals, questions: &questions)
        }
        apply("tool_call", first, "left")
        apply("tool_call", first, "right")
        apply("tool_result", first, "left", result: "左")
        apply("tool_cancelled", first, "right")
        let settled = messages
        apply("tool_call", first, "left")
        apply("tool_result", first, "left", result: "迟到")
        apply("tool_result", first, "right", result: "迟到")
        XCTAssertEqual(messages, settled)
        apply("tool_call", second, "right")
        XCTAssertEqual(messages.map(\.toolState), [.ok, .stopped, .running])
        XCTAssertEqual(messages.map(\.localTurn), [first, first, second])
    }

    func testFullEventSequenceAccumulatesTranscript() {
        var messages: [CopilotMessage] = [
            CopilotMessage(id: "u1", role: .user, content: "问"),
            CopilotMessage(id: "a1", role: .assistant, content: "", streaming: true),
        ]
        var approvals: [PendingApproval] = []
        var questions: [PendingQuestion] = []

        // meta / activity(thinking) 不产生消息
        StreamAccumulator.apply(
            makeEvent("meta") { $0.sessionId = "s1"; $0.agent = "pi" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        StreamAccumulator.apply(
            makeEvent("activity") { $0.status = "thinking"; $0.sessionId = "s1" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages.count, 2)
        XCTAssertEqual(messages[1].content, "")

        // thinking → delta → delta
        StreamAccumulator.apply(
            makeEvent("thinking") { $0.content = "先想"; $0.sessionId = "s1" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages[1].thinking, "先想")
        XCTAssertFalse(messages[1].thinkingDone)

        StreamAccumulator.apply(
            makeEvent("delta") { $0.content = "答"; $0.sessionId = "s1" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages[1].content, "答")
        XCTAssertTrue(messages[1].thinkingDone)

        StreamAccumulator.apply(
            makeEvent("delta") { $0.content = "案"; $0.sessionId = "s1" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages[1].content, "答案")
        XCTAssertEqual(messages[1].thinking, "先想")

        // tool_call → tool_result
        StreamAccumulator.apply(
            makeEvent("tool_call") {
                $0.toolCallId = "call-1"
                $0.name = "lookup"
                $0.agent = "pi"
                $0.sessionId = "s1"
            },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages.count, 3)
        XCTAssertEqual(messages[2].role, .tool)
        XCTAssertEqual(messages[2].toolName, "lookup")
        XCTAssertEqual(messages[2].toolCallId, "call-1")
        XCTAssertEqual(messages[2].agentKind, "pi")
        XCTAssertTrue(messages[2].streaming)
        XCTAssertEqual(messages[2].content, "")

        StreamAccumulator.apply(
            makeEvent("tool_result") {
                $0.toolCallId = "call-1"
                $0.name = "lookup"
                $0.result = "工具结果"
                $0.sessionId = "s1"
            },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages.count, 3)
        XCTAssertEqual(messages[2].content, "工具结果")
        XCTAssertFalse(messages[2].streaming)
        XCTAssertFalse(messages[2].truncated)

        // citations：增量合并，按 citeNo 去重后到覆盖，位置保持首次出现处
        let firstCitation = Citation(citeNo: 1, kind: "statute", refId: 1, name: "先到",
                                     page: nil, clause: nil, chunkId: nil, text: nil, keywords: nil)
        let secondCitation = Citation(citeNo: 2, kind: "case", refId: 2, name: "二号",
                                      page: nil, clause: nil, chunkId: nil, text: nil, keywords: nil)
        let invalidCitation = Citation(citeNo: 0, kind: "file", refId: nil, name: "无效",
                                       page: nil, clause: nil, chunkId: nil, text: nil, keywords: nil)
        StreamAccumulator.apply(
            makeEvent("citations") {
                $0.citations = [firstCitation, invalidCitation, secondCitation]
                $0.sessionId = "s1"
            },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages[1].citations.map(\.citeNo), [1, 2])

        let updatedCitation = Citation(citeNo: 1, kind: "statute", refId: 1, name: "后到",
                                       page: 3, clause: nil, chunkId: nil, text: nil, keywords: nil)
        StreamAccumulator.apply(
            makeEvent("citations") {
                $0.citations = [updatedCitation]
                $0.sessionId = "s1"
            },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages[1].citations.map(\.citeNo), [1, 2])
        XCTAssertEqual(messages[1].citations[0].name, "后到")
        XCTAssertEqual(messages[1].citations[0].page, 3)

        // usage：apply 不改转录；usageFrom 返回给 store
        let usageEvent = makeEvent("usage") {
            $0.outputTokens = 10
            $0.inputTokens = 20
            $0.cacheReadTokens = 3
            $0.cacheWriteTokens = 4
            $0.sessionId = "s1"
        }
        let beforeUsage = messages
        StreamAccumulator.apply(usageEvent, to: &messages, approvals: &approvals, questions: &questions)
        XCTAssertEqual(messages, beforeUsage)
        let usage = StreamAccumulator.usageFrom(usageEvent)
        XCTAssertEqual(usage?.output, 10)
        XCTAssertEqual(usage?.input, 20)
        XCTAssertEqual(usage?.cacheRead, 3)
        XCTAssertEqual(usage?.cacheWrite, 4)

        // approval_request
        StreamAccumulator.apply(
            makeEvent("approval_request") {
                $0.approvalId = "ap-1"
                $0.sessionId = "s1"
                $0.agent = "pi"
                $0.toolName = "delete_file"
                $0.toolArgs = ["path": .string("示例.txt")]
                $0.message = "确认删除？"
                $0.riskLevel = "high"
                $0.needsSecondConfirmation = true
            },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(approvals.count, 1)
        XCTAssertEqual(approvals[0].approvalId, "ap-1")
        XCTAssertEqual(approvals[0].sessionId, "s1")
        XCTAssertEqual(approvals[0].toolName, "delete_file")
        XCTAssertEqual(approvals[0].toolArgs["path"], .string("示例.txt"))
        XCTAssertEqual(approvals[0].message, "确认删除？")
        XCTAssertEqual(approvals[0].riskLevel, "high")
        XCTAssertTrue(approvals[0].needsSecondConfirmation)
        XCTAssertEqual(approvals[0].agent, "pi")

        // 同 approval_id 不重复入列
        StreamAccumulator.apply(
            makeEvent("approval_request") { $0.approvalId = "ap-1"; $0.sessionId = "s1"; $0.toolName = "delete_file" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(approvals.count, 1)

        // question_request
        let spec = QuestionSpec(
            id: "q1",
            question: "请选择",
            context: "上下文",
            options: [QuestionOption(label: "选项A", description: "说明")],
            allowFreeform: true,
            allowMultiple: false,
            allowComment: true
        )
        StreamAccumulator.apply(
            makeEvent("question_request") {
                $0.questionId = "q-1"
                $0.sessionId = "s1"
                $0.agent = "pi"
                $0.questions = [spec]
                $0.timeoutSeconds = 60
            },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(questions.count, 1)
        XCTAssertEqual(questions[0].questionId, "q-1")
        XCTAssertEqual(questions[0].sessionId, "s1")
        XCTAssertEqual(questions[0].timeoutSeconds, 60)
        XCTAssertEqual(questions[0].questions.count, 1)
        XCTAssertEqual(questions[0].agentKind, "pi")

        StreamAccumulator.apply(
            makeEvent("question_request") {
                $0.questionId = "q-1"
                $0.sessionId = "s1"
                $0.questions = [spec]
            },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(questions.count, 1)

        // error：标 failed，不终止流
        StreamAccumulator.apply(
            makeEvent("error") { $0.message = "示例错误"; $0.sessionId = "s1" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertTrue(messages[1].failed)
        XCTAssertTrue(messages[1].streaming)
        XCTAssertEqual(messages[1].content, "答案")

        // done：收尾、回填 serverId
        StreamAccumulator.apply(
            makeEvent("done") {
                $0.messageId = 42
                $0.finishReason = "ok"
                $0.sessionId = "s1"
            },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertFalse(messages[1].streaming)
        XCTAssertEqual(messages[1].serverId, 42)
        XCTAssertTrue(messages[1].failed)
        XCTAssertEqual(messages.map(\.role), [.user, .assistant, .tool])
    }

    func testToolCancelledMarksToolRowStopped() {
        var messages: [CopilotMessage] = [
            CopilotMessage(id: "a1", role: .assistant, content: "", streaming: true)
        ]
        var approvals: [PendingApproval] = []
        var questions: [PendingQuestion] = []

        StreamAccumulator.apply(
            makeEvent("tool_call") { $0.toolCallId = "call-2"; $0.name = "slow_tool" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages.count, 2)
        XCTAssertTrue(messages[1].streaming)

        StreamAccumulator.apply(
            makeEvent("tool_cancelled") { $0.toolCallId = "call-2"; $0.name = "slow_tool" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertFalse(messages[1].streaming)
        XCTAssertEqual(messages[1].toolName, "slow_tool")
        XCTAssertEqual(messages[1].content, "")

        StreamAccumulator.apply(
            makeEvent("tool_cancelled") { $0.toolCallId = "missing" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages.count, 2)
    }

    func testToolResultWithoutCallCreatesToolMessageAndToolCallUpdatesExisting() {
        var messages: [CopilotMessage] = []
        var approvals: [PendingApproval] = []
        var questions: [PendingQuestion] = []

        StreamAccumulator.apply(
            makeEvent("tool_result") {
                $0.toolCallId = "call-x"
                $0.name = "read_file"
                $0.result = "内容"
                $0.agent = "pi"
            },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages.count, 1)
        XCTAssertEqual(messages[0].role, .tool)
        XCTAssertEqual(messages[0].content, "内容")
        XCTAssertFalse(messages[0].streaming)
        XCTAssertFalse(messages[0].truncated)
        XCTAssertEqual(messages[0].toolName, "read_file")
        XCTAssertEqual(messages[0].toolCallId, "call-x")
        XCTAssertEqual(messages[0].agentKind, "pi")

        StreamAccumulator.apply(
            makeEvent("tool_call") { $0.toolCallId = "call-y"; $0.name = "first_name" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        StreamAccumulator.apply(
            makeEvent("tool_call") { $0.toolCallId = "call-y"; $0.name = "updated_name" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages.count, 2)
        XCTAssertEqual(messages[1].toolName, "updated_name")
        XCTAssertEqual(messages[1].streaming, true)
    }

    func testThinkingAfterDeltaResetsThinkingDoneAndDeltaNeedsStreamingAssistant() {
        var messages: [CopilotMessage] = [
            CopilotMessage(id: "a1", role: .assistant, content: "", streaming: true)
        ]
        var approvals: [PendingApproval] = []
        var questions: [PendingQuestion] = []

        StreamAccumulator.apply(
            makeEvent("delta") { $0.content = "正文" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertTrue(messages[0].thinkingDone)

        StreamAccumulator.apply(
            makeEvent("thinking") { $0.content = "补充思考" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages[0].thinking, "补充思考")
        XCTAssertFalse(messages[0].thinkingDone)

        messages[0].streaming = false
        let before = messages
        StreamAccumulator.apply(
            makeEvent("delta") { $0.content = "不应追加" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertEqual(messages, before)
    }

    func testUsageFromOnlyAcceptsUsageEventsWithTokens() {
        XCTAssertNil(StreamAccumulator.usageFrom(makeEvent("delta") { $0.content = "x" }))
        XCTAssertNil(StreamAccumulator.usageFrom(makeEvent("usage")))

        let outputOnly = makeEvent("usage") { $0.outputTokens = 7 }
        let value = StreamAccumulator.usageFrom(outputOnly)
        XCTAssertEqual(value?.output, 7)
        XCTAssertEqual(value?.input, 0)
        XCTAssertEqual(value?.cacheRead, 0)
        XCTAssertEqual(value?.cacheWrite, 0)
    }

    func testApplyLaneWritesOnlyTheMatchingLane() {
        var messages: [CopilotMessage] = [
            CopilotMessage(id: "a1", role: .assistant, content: "", streaming: true, agentKind: "pi"),
            CopilotMessage(id: "a2", role: .assistant, content: "", streaming: true, agentKind: "dsh"),
        ]
        var approvals: [PendingApproval] = []
        var questions: [PendingQuestion] = []

        let handled = StreamAccumulator.applyLane(
            makeEvent("delta") { $0.agent = "dsh"; $0.content = "乙" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertTrue(handled)
        XCTAssertEqual(messages[0].content, "")
        XCTAssertEqual(messages[1].content, "乙")

        let doneHandled = StreamAccumulator.applyLane(
            makeEvent("done") { $0.agent = "pi"; $0.messageId = 9; $0.finishReason = "ok" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertTrue(doneHandled)
        XCTAssertFalse(messages[0].streaming)
        XCTAssertEqual(messages[0].serverId, 9)
        XCTAssertTrue(messages[1].streaming, "done 只收自己那一栏")
    }

    func testApplyLaneReturnsFalseWithoutMatchingLane() {
        var messages: [CopilotMessage] = [
            CopilotMessage(id: "a1", role: .assistant, content: "", streaming: true, agentKind: "pi"),
        ]
        var approvals: [PendingApproval] = []
        var questions: [PendingQuestion] = []

        let noAgent = StreamAccumulator.applyLane(
            makeEvent("delta") { $0.content = "不应写入" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertFalse(noAgent)

        let unknownLane = StreamAccumulator.applyLane(
            makeEvent("delta") { $0.agent = "dsh"; $0.content = "不应写入" },
            to: &messages, approvals: &approvals, questions: &questions
        )
        XCTAssertFalse(unknownLane)
        XCTAssertEqual(messages[0].content, "")
    }
}
