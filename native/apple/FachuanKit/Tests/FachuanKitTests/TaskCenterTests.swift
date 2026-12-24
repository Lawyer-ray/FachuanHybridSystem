import XCTest
@testable import FachuanKit

final class TaskCenterTests: XCTestCase {
    // MARK: - Helpers

    private func toolMessage(
        id: String,
        name: String,
        state: ToolState,
        content: String = "",
        args: JSONValue? = nil,
        callId: String? = nil,
        startedAt: Date? = nil,
        endedAt: Date? = nil
    ) -> CopilotMessage {
        CopilotMessage(
            id: id,
            role: .tool,
            content: content,
            toolName: name,
            toolCallId: callId,
            toolState: state,
            toolStartedAt: startedAt,
            toolEndedAt: endedAt,
            toolArgs: args
        )
    }

    private func plainMessage(_ id: String, role: CopilotMessage.Role) -> CopilotMessage {
        CopilotMessage(id: id, role: role, content: "正文")
    }

    private func approvalEntry(
        id: String,
        sessionID: String? = "session-a",
        ownership: PendingOwnership = .verifiedSession,
        stale: Bool = false,
        waiterDead: Bool = false,
        seq: UInt64,
        approval: PendingApproval? = nil
    ) -> PendingEntry {
        let row = approval ?? PendingApproval(
            approvalId: id,
            sessionId: sessionID,
            toolName: "mcp__fachuan__rewrite_folder_file",
            toolArgs: [
                "case_id": .int(12),
                "subpath": .string("一审/代理词.docx"),
            ],
            message: "改写代理词",
            riskLevel: "high",
            waiterDead: waiterDead,
            createdAt: "2026-12-20T09:00:00Z"
        )
        return PendingEntry(
            key: PendingKey(accountID: "acc", sessionID: sessionID, kind: .approval, itemID: id),
            approval: row,
            question: nil,
            sources: [.sse],
            ownership: ownership,
            stale: stale,
            arrivedSeq: seq
        )
    }

    private func questionEntry(
        id: String,
        sessionID: String? = "session-b",
        ownership: PendingOwnership = .verifiedSession,
        seq: UInt64
    ) -> PendingEntry {
        let spec = QuestionSpec(
            id: "scope",
            question: "需要审查合同的哪些范围？",
            context: nil,
            options: nil,
            allowFreeform: true,
            allowMultiple: nil,
            allowComment: nil
        )
        let row = PendingQuestion(
            questionId: id,
            sessionId: sessionID ?? "",
            questions: [spec],
            timeoutSeconds: 120,
            agentKind: "pi",
            submitted: nil,
            createdAt: "2026-12-20T09:05:00Z"
        )
        return PendingEntry(
            key: PendingKey(accountID: "acc", sessionID: sessionID, kind: .question, itemID: id),
            approval: nil,
            question: row,
            sources: [.snapshot],
            ownership: ownership,
            stale: false,
            arrivedSeq: seq
        )
    }

    // MARK: 1. 工具分组

    func testToolActivitySummaryGroupsConsecutiveToolsByRealAction() {
        let read1 = toolMessage(
            id: "t1",
            name: "mcp__fachuan__read_contract",
            state: .ok,
            content: "合同正文",
            args: .object(["path": .string("材料/采购合同.pdf")]),
            startedAt: Date(timeIntervalSince1970: 100),
            endedAt: Date(timeIntervalSince1970: 101.2)
        )
        let read2 = toolMessage(
            id: "t2",
            name: "mcp__fachuan__read_folder_file",
            state: .ok,
            content: "证据目录",
            args: .object(["subpath": .string("一审/证据目录.docx")]),
            startedAt: Date(timeIntervalSince1970: 102),
            endedAt: Date(timeIntervalSince1970: 102.5)
        )
        let runningRewrite = toolMessage(
            id: "t3",
            name: "mcp__fachuan__rewrite_folder_file",
            state: .running,
            args: .object([
                "subpath": .string("一审/合同.docx"),
                "original": .string("第一条 原"),
                "replacement": .string("第一条 改"),
            ]),
            callId: "call-rewrite"
        )

        let summary = ToolActivitySummary.summarize([read1, read2, runningRewrite])
        XCTAssertNotNil(summary)
        guard let summary else { return }

        XCTAssertTrue(summary.headline.contains("已查阅 2 份材料"), summary.headline)
        XCTAssertTrue(summary.headline.contains("正在比对条款"), summary.headline)
        XCTAssertFalse(summary.headline.contains("核实"), "读取不能写成已核实")
        XCTAssertFalse(summary.headline.contains("%"), "无计划数据不造百分比")
        XCTAssertEqual(summary.readCount, 2)
        XCTAssertEqual(summary.runningCount, 1)
        XCTAssertEqual(summary.steps.count, 3)
        XCTAssertEqual(summary.steps[0].objectText, "材料/采购合同.pdf")
        XCTAssertEqual(summary.steps[0].durationText, "1.2s")
        XCTAssertEqual(summary.steps[1].objectText, "一审/证据目录.docx")
        XCTAssertEqual(summary.steps[2].objectText, "一审/合同.docx")
        XCTAssertEqual(summary.cancelableCallIds, ["call-rewrite"])
        XCTAssertTrue(summary.isActive)
        XCTAssertFalse(summary.hasFailure)

        // 同轮连续工具被切为一组，跨过非工具消息后另起一组。
        let runs = ToolActivitySummary.consecutiveToolRuns(in: [
            plainMessage("a1", role: .assistant),
            read1, read2,
            plainMessage("a2", role: .assistant),
            runningRewrite,
        ])
        XCTAssertEqual(runs.count, 2)
        XCTAssertEqual(runs[0].map(\.id), ["t1", "t2"])
        XCTAssertEqual(runs[1].map(\.id), ["t3"])
        XCTAssertNil(ToolActivitySummary.summarize([plainMessage("a3", role: .assistant)]))
    }

    // MARK: 2. 失败不改写成功

    func testToolActivitySummaryFailedRewriteNeverClaimsSuccess() {
        let failedRewrite = toolMessage(
            id: "w1",
            name: "mcp__fachuan__rewrite_folder_file",
            state: .error,
            content: "写入失败：文件被占用",
            args: .object([
                "subpath": .string("一审/合同.docx"),
                "original": .string("第一条 原"),
                "replacement": .string("第一条 改"),
            ])
        )
        let unconfirmedRewrite = toolMessage(
            id: "w2",
            name: "mcp__fachuan__rewrite_folder_file",
            state: .ok,
            content: #"{"ok":true}"#,
            args: .object([
                "subpath": .string("一审/补充协议.docx"),
                "original": .string("原条款"),
                "replacement": .string("新条款"),
            ])
        )
        let failedRead = toolMessage(
            id: "r1",
            name: "mcp__fachuan__read_contract",
            state: .error,
            content: "无法打开文件：不存在",
            args: .object(["path": .string("材料/缺失材料.pdf")])
        )

        let summary = ToolActivitySummary.summarize([failedRewrite, unconfirmedRewrite, failedRead])
        guard let summary else { return XCTFail("应有摘要") }

        XCTAssertEqual(summary.appliedWriteCount, 0)
        XCTAssertEqual(summary.unconfirmedWriteCount, 1)
        XCTAssertEqual(summary.failedWriteCount, 1)
        XCTAssertEqual(summary.failedReadCount, 1)
        XCTAssertTrue(summary.hasFailure)
        XCTAssertTrue(summary.headline.contains("1 项尝试修改 · 工具失败，未确认写回"), summary.headline)
        XCTAssertTrue(summary.headline.contains("1 项尝试修改 · 未确认写回"), summary.headline)
        XCTAssertTrue(summary.headline.contains("1 项未能读取"), summary.headline)
        XCTAssertFalse(summary.headline.contains("已写回"), "失败或未确认的改写不能显示已写回")
        XCTAssertFalse(summary.headline.contains("已完成"), "失败改写不能改写为完成")
        XCTAssertTrue(summary.steps[0].rewriteCaption?.contains("工具失败，未确认写回") == true)
        XCTAssertTrue(summary.steps[0].failureReason?.contains("文件被占用") == true)
        XCTAssertTrue(summary.steps[1].rewriteCaption?.contains("未确认写回") == true)
        XCTAssertTrue(summary.steps[2].failureReason?.contains("不存在") == true)

        // 正对照：只有服务端 applied=true + 归属 id + subpath 才算已写回。
        let applied = toolMessage(
            id: "w3",
            name: "mcp__fachuan__rewrite_folder_file",
            state: .ok,
            content: #"{"applied":true,"contract_id":7,"subpath":"一审/合同.docx"}"#,
            args: .object([
                "subpath": .string("一审/合同.docx"),
                "original": .string("第一条 原"),
                "replacement": .string("第一条 改"),
            ])
        )
        let appliedSummary = ToolActivitySummary.summarize([applied])
        XCTAssertEqual(appliedSummary?.appliedWriteCount, 1)
        XCTAssertTrue(appliedSummary?.headline.contains("已写回 1 份文件") == true)
    }

    // MARK: 3. 任务分类与排序

    func testTaskCenterModelClassifiesPendingRunningEndedAndSorts() {
        let pendingApproval = approvalEntry(id: "ap-1", seq: 2)
        let pendingQuestion = questionEntry(id: "q-1", ownership: .unassigned, seq: 3)

        let runningTask = TaskItem(
            sessionId: "task-a",
            taskId: "job-a",
            title: "整理证据目录",
            state: .running,
            updatedAt: "2026-12-20T10:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件")
        )
        let queuedTask = TaskItem(
            sessionId: "task-b",
            taskId: "job-b",
            title: "排队任务",
            state: .queued,
            updatedAt: "2026-12-20T11:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件")
        )
        let failedTask = TaskItem(
            sessionId: "task-c",
            taskId: "job-c",
            title: "批量生成回款提醒",
            state: .failed,
            taskError: "源材料不可读",
            taskFinishedAt: "2026-12-20T09:00:00Z",
            updatedAt: "2026-12-20T09:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件")
        )
        let succeededTask = TaskItem(
            sessionId: "task-d",
            taskId: "job-d",
            title: "合同要素提取",
            state: .succeeded,
            taskFinishedAt: "2026-12-20T12:00:00Z",
            updatedAt: "2026-12-20T12:00:00Z",
            scope: SessionScope(kind: .contract, refId: 5, title: "委托合同")
        )

        let backgrounds: [String: BackgroundOut] = [
            "task-a": BackgroundOut(
                sessionId: "task-a",
                items: [
                    // 与 tasks 重复的 kind=task 条目应被去重。
                    BackgroundItem(kind: "task", id: "job-a", label: "整理证据目录", status: "running", agent: "pi", startedAt: "2026-12-20T09:30:00Z"),
                ],
                running: 1
            ),
            "chat-1": BackgroundOut(
                sessionId: "chat-1",
                items: [
                    BackgroundItem(kind: "turn", id: "run-1", label: "pi 第 2 轮（断线续跑）", status: "running", agent: "pi", startedAt: "2026-12-20T09:20:00Z"),
                    BackgroundItem(kind: "subtask", id: "sub-1", label: "检索类案", status: "queued", agent: "", startedAt: "2026-12-20T09:25:00Z"),
                    BackgroundItem(kind: "synthesis_job", id: "syn-1", label: "生成综合结论", status: "running", agent: "pi", startedAt: "2026-12-20T09:10:00Z"),
                ],
                running: 3
            ),
        ]

        let model = TaskCenterModel(
            tasks: [runningTask, queuedTask, failedTask, succeededTask],
            pendingEntries: [pendingApproval, pendingQuestion],
            backgroundById: backgrounds
        )

        // 待处理：可处理优先，未确认归属的提问排在其后。
        let pending = model.entries(in: .pending)
        XCTAssertEqual(pending.count, 2)
        XCTAssertEqual(pending.first?.kind, .approval)
        XCTAssertEqual(pending.first?.statusText, "待审批")
        XCTAssertEqual(pending.first?.nextStepText, "打开原会话处理审批")
        XCTAssertEqual(pending.last?.statusText, "归属未确认")
        XCTAssertTrue(pending.last?.nextStepText.contains("归属不明") == true)
        XCTAssertTrue(pending.last?.requiresResync == true)

        // 运行中：独立 task（去重后 2 条）+ 在线聊天 + 会话内子任务 + 后续综合。
        let running = model.entries(in: .running)
        XCTAssertEqual(running.count, 5)
        XCTAssertEqual(running.filter { $0.kind == .standaloneTask }.count, 2, "kind=task 的 background 条目不应与 TaskItem 重复")
        XCTAssertEqual(running.first(where: { $0.kind == .chatRun })?.typeText, "在线聊天")
        XCTAssertEqual(running.first(where: { $0.kind == .sessionSubtask })?.typeText, "会话内后台子任务")
        XCTAssertEqual(running.first(where: { $0.kind == .followUpJob })?.typeText, "后续综合")
        XCTAssertEqual(running.first?.sessionId, "task-a", "运行中按时间倒序，running 优先于 queued")
        let queuedEntry = running.first(where: { $0.title == "排队任务" })
        XCTAssertNotNil(queuedEntry)
        XCTAssertEqual(queuedEntry?.supportsCancel, true)
        XCTAssertEqual(running.first?.supportsCancel, false)
        XCTAssertTrue(running.first?.nextStepText.contains("不支持强停") == true)
        XCTAssertTrue(running.first(where: { $0.kind == .sessionSubtask })?.nextStepText.contains("暂不支持在此取消") == true)
        XCTAssertTrue(running.first(where: { $0.kind == .chatRun })?.nextStepText.contains("在线聊天") == true)
        XCTAssertEqual(running.first(where: { $0.kind == .chatRun })?.scopeText, "范围未提供")

        // 已结束：失败排最前，含失败原因与可执行下一步。
        let ended = model.entries(in: .ended)
        XCTAssertEqual(ended.count, 2)
        XCTAssertEqual(ended.first?.title, "批量生成回款提醒")
        XCTAssertEqual(ended.first?.isFailed, true)
        XCTAssertEqual(ended.first?.failureReason, "源材料不可读")
        XCTAssertTrue(ended.first?.nextStepText.contains("重新同步") == true)
        XCTAssertTrue(ended.first?.showsResyncAction == true)
        XCTAssertEqual(ended.last?.statusText, "已完成")
        XCTAssertEqual(ended.last?.statusTone, .success)

        XCTAssertEqual(model.caseOptions, [TaskCenterCaseOption(id: 12, title: "示例案件")])
        XCTAssertEqual(model.emptyStateText(for: .ended), "还没有已结束的任务")
        XCTAssertEqual(model.emptyStateText(for: .ended, caseId: 99), "该案件还没有已结束的任务")
        XCTAssertEqual(model.sections().count, TaskCenterCategory.allCases.count)
    }

    // MARK: 4. 按案件筛选

    func testTaskCenterModelFiltersByCase() {
        let case12 = TaskItem(
            sessionId: "case12-task",
            title: "案件 12 任务",
            state: .running,
            updatedAt: "2026-12-20T10:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件A")
        )
        let case13 = TaskItem(
            sessionId: "case13-task",
            title: "案件 13 任务",
            state: .failed,
            taskError: "失败",
            updatedAt: "2026-12-20T09:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 13, title: "示例案件B")
        )
        let contract = TaskItem(
            sessionId: "contract-task",
            title: "合同任务",
            state: .succeeded,
            updatedAt: "2026-12-20T08:00:00Z",
            scope: SessionScope(kind: .contract, refId: 5, title: "示例委托合同")
        )
        let chat = TaskItem(
            sessionId: "chat-task",
            title: "通用任务",
            state: .succeeded,
            updatedAt: "2026-12-20T07:00:00Z",
            scope: .chat
        )
        let model = TaskCenterModel(
            tasks: [case12, case13, contract, chat],
            pendingEntries: [],
            backgroundById: [
                "case12-task": BackgroundOut(
                    sessionId: "case12-task",
                    items: [
                        BackgroundItem(kind: "turn", id: "run-1", label: "断线续跑", status: "running", agent: "pi", startedAt: "2026-12-20T10:05:00Z"),
                    ],
                    running: 1
                ),
            ]
        )

        XCTAssertEqual(model.caseOptions.map(\.id), [12, 13])
        XCTAssertEqual(model.caseOptions.map(\.title), ["示例案件A", "示例案件B"])

        let case12Running = model.entries(in: .running, caseId: 12)
        XCTAssertEqual(case12Running.map(\.sessionId), ["case12-task", "case12-task"])
        XCTAssertTrue(case12Running.allSatisfy { $0.caseId == 12 })
        XCTAssertEqual(case12Running.last?.scopeText, "案件 · 示例案件A")

        let case13Ended = model.entries(in: .ended, caseId: 13)
        XCTAssertEqual(case13Ended.map(\.sessionId), ["case13-task"])

        XCTAssertTrue(model.entries(in: .ended, caseId: 12).isEmpty)
        XCTAssertEqual(model.emptyStateText(for: .ended, caseId: 12), "该案件还没有已结束的任务")

        let allEnded = model.entries(in: .ended)
        XCTAssertEqual(allEnded.count, 3, "不筛案件时包含合同与通用对话任务")
        XCTAssertEqual(allEnded.first(where: { $0.sessionId == "contract-task" })?.scopeText, "合同 · 示例委托合同")
        XCTAssertEqual(allEnded.first(where: { $0.sessionId == "chat-task" })?.scopeText, "通用对话")
    }

    // MARK: 5. 审批禁用条件

    func testApprovalCardDisablesApproveForPeerHandledWaiterDeadAndUnknownOwner() {
        let base = PendingApproval(
            approvalId: "ap-1",
            sessionId: "session-a",
            toolName: "mcp__fachuan__delete_contract_file",
            toolArgs: [
                "case_id": .int(12),
                "path": .string("材料/采购合同.docx"),
            ],
            message: "确认删除？",
            riskLevel: "high",
            createdAt: "2026-12-20T10:00:00Z"
        )
        let model = ApprovalCardModel(approval: base)
        XCTAssertTrue(model.actionable)
        XCTAssertTrue(model.canApprove)
        XCTAssertTrue(model.canReject)
        XCTAssertEqual(model.scopeText, "案件 #12")
        XCTAssertEqual(model.objectText, "材料/采购合同.docx")
        XCTAssertEqual(model.impact, .delete)
        XCTAssertTrue(model.actionText.contains("删除"))
        XCTAssertTrue(model.reversibilityText.contains("无法撤回"))
        XCTAssertTrue(model.windowBasisText.contains("7200"))
        XCTAssertTrue(model.windowBasisText.contains("离线"))
        XCTAssertEqual(model.windowSeconds, 7200)
        let received = Date(timeIntervalSince1970: 0)
        let start = ISO8601DateFormatter().date(from: "2026-12-20T10:00:00Z")!
        XCTAssertEqual(model.remainingSeconds(at: start.addingTimeInterval(100), receivedAt: received), 7100)

        // 别端已处理：同意与拒绝都禁用。
        let peer = ApprovalCardModel(approval: base, peerHandled: true)
        XCTAssertFalse(peer.canApprove)
        XCTAssertFalse(peer.canReject)
        XCTAssertTrue(peer.actionabilityNote?.contains("其他端") == true)

        // waiterDead：禁用批准，即使调用方乐观传入 isActionable = true 也不放行。
        var dead = base
        dead.waiterDead = true
        let deadModel = ApprovalCardModel(approval: dead, isActionable: true)
        XCTAssertFalse(deadModel.canApprove)
        XCTAssertFalse(deadModel.canReject)
        XCTAssertTrue(deadModel.actionabilityNote?.contains("等待进程已失效") == true)

        // 调用方传入 isActionable = false + 归属说明。
        let blocked = ApprovalCardModel(approval: base, isActionable: false, ownershipNote: "会话归属尚未核实")
        XCTAssertFalse(blocked.canApprove)
        XCTAssertEqual(blocked.actionabilityNote, "会话归属尚未核实")

        // 待办索引归属未确认时同样禁用。
        let entry = approvalEntry(id: "ap-2", sessionID: "session-a", ownership: .unverifiedSession, seq: 1)
        let unverified = ApprovalCardModel(approval: entry.approval!, entry: entry)
        XCTAssertFalse(unverified.canApprove)
        XCTAssertTrue(unverified.actionabilityNote?.contains("尚未确认") == true)

        // 身份不明（无 sessionId 且未显式确认）不可乐观批准。
        var anonymous = base
        anonymous.sessionId = nil
        let anonymousModel = ApprovalCardModel(approval: anonymous)
        XCTAssertFalse(anonymousModel.actionable)
        XCTAssertFalse(anonymousModel.canApprove)
        XCTAssertTrue(anonymousModel.actionabilityNote?.contains("身份") == true)

        // 对象不明：禁用同意但仍可拒绝。
        let noObject = PendingApproval(
            approvalId: "ap-3",
            sessionId: "session-a",
            toolName: "mcp__fachuan__delete_contract_file",
            toolArgs: [:],
            riskLevel: "critical"
        )
        let noObjectModel = ApprovalCardModel(approval: noObject)
        XCTAssertTrue(noObjectModel.actionable)
        XCTAssertFalse(noObjectModel.canApprove)
        XCTAssertTrue(noObjectModel.canReject)
        XCTAssertTrue(noObjectModel.approveBlockedReason?.contains("对象未确认") == true)
        XCTAssertTrue(noObjectModel.needsSecondConfirmation)
        XCTAssertEqual(noObjectModel.windowSeconds, 900)
        XCTAssertTrue(noObjectModel.windowBasisText.contains("紧急"))
    }

    // MARK: 6. 审批成功 ≠ 工具成功

    func testApprovalDecidedMeansDecisionSubmittedNotToolSuccess() {
        let decided = ApprovalCardModel.submitState(for: .decided, approved: true)
        XCTAssertEqual(decided, .decided(approved: true))
        let message = decided.message ?? ""
        XCTAssertTrue(message.contains("决定已提交"), message)
        XCTAssertTrue(message.contains("不代表工具已执行成功"), message)
        XCTAssertTrue(message.contains("执行记录"), message)
        XCTAssertTrue(decided.blocksActions)
        XCTAssertEqual(decided.tone, .success)

        let rejectedDecision = ApprovalCardModel.submitState(for: .decided, approved: false)
        XCTAssertTrue(rejectedDecision.message?.contains("拒绝决定已提交") == true)

        // 服务端拒绝 vs 网络/传输失败必须区分。
        let serverRejected = ApprovalCardModel.submitState(for: .rejected(message: "审批已关闭"), approved: true)
        let networkFailed = ApprovalCardModel.submitState(for: .failed(message: "请求超时"), approved: true)
        XCTAssertNotEqual(serverRejected, networkFailed)
        XCTAssertTrue(serverRejected.message?.contains("服务端未接受该决定") == true)
        XCTAssertTrue(serverRejected.message?.contains("审批已关闭") == true)
        XCTAssertTrue(networkFailed.message?.contains("网络或服务异常") == true)
        XCTAssertTrue(networkFailed.message?.contains("是否送达未知") == true)
        XCTAssertNotEqual(networkFailed, .decided(approved: true))

        let stale = ApprovalCardModel.submitState(for: .stale, approved: true)
        XCTAssertTrue(stale.message?.contains("其他端处理") == true)
        XCTAssertTrue(stale.message?.contains("重新同步") == true)
        XCTAssertTrue(stale.message?.contains("决定未提交") == true)
    }

    // MARK: 7. 提问超时补交解释

    func testQuestionTimeoutAcceptedExplainsContinuation() {
        let spec = QuestionSpec(
            id: "scope",
            question: "需要审查哪些范围？",
            context: nil,
            options: nil,
            allowFreeform: true,
            allowMultiple: nil,
            allowComment: nil
        )
        let question = PendingQuestion(
            questionId: "q-1",
            sessionId: "session-b",
            questions: [spec],
            timeoutSeconds: 120,
            agentKind: "pi",
            submitted: nil,
            createdAt: "2026-12-20T10:00:00Z"
        )
        let model = QuestionCardModel(question: question, scopeText: "案件 · 示例案件")
        XCTAssertEqual(model.scopeText, "案件 · 示例案件")
        XCTAssertEqual(model.timeoutSeconds, 120)
        XCTAssertTrue(model.windowBasisText.contains("120"))
        XCTAssertTrue(model.windowBasisText.contains("创建时间"))
        XCTAssertTrue(model.timeoutExplanation.contains("按假设继续"))
        XCTAssertTrue(model.timeoutExplanation.contains("仍可补交"))
        XCTAssertTrue(model.timeoutExplanation.contains("不会让已继续的轮次重来"))
        XCTAssertTrue(model.canSubmit)

        let start = ISO8601DateFormatter().date(from: "2026-12-20T10:00:00Z")!
        XCTAssertEqual(model.remainingSeconds(at: start.addingTimeInterval(30), receivedAt: start), 90)
        XCTAssertFalse(model.isTimedOut(at: start.addingTimeInterval(30), receivedAt: start))
        XCTAssertTrue(model.isTimedOut(at: start.addingTimeInterval(121), receivedAt: start))

        // 超时后仍可补交：后端 accepted=true 时必须解释「本轮已按假设继续、答案已记录」。
        let timeoutAccepted = QuestionCardModel.submitState(
            for: .acceptedAfterTimeout(note: "回答已记录，但本轮对话已按超时继续。"),
            skipped: false
        )
        let text = timeoutAccepted.message ?? ""
        XCTAssertTrue(text.contains("已超时"), text)
        XCTAssertTrue(text.contains("按假设继续"), text)
        XCTAssertTrue(text.contains("仍可补交"), text)
        XCTAssertTrue(text.contains("已记录"), text)
        XCTAssertNotEqual(timeoutAccepted, QuestionCardModel.submitState(for: .answered, skipped: false))
        XCTAssertTrue(QuestionCardModel.submitState(for: .answered, skipped: false).message?.contains("回答已提交") == true)

        let networkFailed = QuestionCardModel.submitState(for: .failed(message: "连接中断"), skipped: false)
        XCTAssertTrue(networkFailed.message?.contains("是否送达未知") == true)
        XCTAssertTrue(networkFailed.message?.contains("连接中断") == true)
        XCTAssertNotEqual(networkFailed, timeoutAccepted)

        let stale = QuestionCardModel.submitState(for: .stale, skipped: false)
        XCTAssertTrue(stale.message?.contains("答案未提交") == true)

        // 别端已处理（submitted）禁用提交；身份/归属不明同样禁用。
        var submitted = question
        submitted.submitted = "answered"
        let handled = QuestionCardModel(question: submitted)
        XCTAssertTrue(handled.peerHandled)
        XCTAssertFalse(handled.canSubmit)
        XCTAssertTrue(handled.peerHandledNote?.contains("其他端回答") == true)

        let peer = QuestionCardModel(question: question, peerHandled: true)
        XCTAssertFalse(peer.canSubmit)
        XCTAssertTrue(peer.peerHandledNote?.contains("其他端处理") == true)

        let blocked = QuestionCardModel(question: question, isActionable: false, ownershipNote: "提问归属未确认")
        XCTAssertFalse(blocked.canSubmit)
        XCTAssertEqual(blocked.actionabilityNote, "提问归属未确认")
    }

    // MARK: 8. 取消排队按回执

    func testTaskCenterCancelFeedbackUsesReceipt() {
        let cancelled = TaskCenterModel.cancelFeedback(for: .cancelled)
        XCTAssertTrue(cancelled.text.contains("回执"))
        XCTAssertEqual(cancelled.tone, .muted)
        XCTAssertTrue(cancelled.isSettled)

        let notCancelled = TaskCenterModel.cancelFeedback(for: .notCancelled(message: "任务已结束，无需取消。"))
        XCTAssertEqual(notCancelled.text, "任务已结束，无需取消。")
        XCTAssertEqual(notCancelled.tone, .failure)

        let runningUnsupported = TaskCenterModel.cancelFeedback(
            for: .runningUnsupported(message: "任务已开始，暂不支持中止。")
        )
        XCTAssertEqual(runningUnsupported.text, "任务已开始，暂不支持中止。")
        XCTAssertTrue(runningUnsupported.isSettled)

        let failed = TaskCenterModel.cancelFeedback(for: .failed(message: "请求超时"))
        XCTAssertTrue(failed.text.contains("取消请求失败：请求超时"))
        XCTAssertTrue(failed.text.contains("「重新同步」"))
        XCTAssertFalse(failed.isSettled)
        XCTAssertTrue(failed.needsResync)
        XCTAssertFalse(cancelled.needsResync)
        XCTAssertFalse(notCancelled.needsResync)
        XCTAssertFalse(runningUnsupported.needsResync)

        // 回执 message 自带句号时不得拼出双句号。
        let punctuated = TaskCenterModel.cancelFeedback(for: .failed(message: "取消请求正在处理中。"))
        XCTAssertFalse(punctuated.text.contains("。。"))
        XCTAssertTrue(punctuated.text.contains("取消请求失败：取消请求正在处理中。请点「重新同步」确认任务状态。"))
    }

    // MARK: 9. 运行中锁提示按结构化状态判断（不比较展示文案）

    func testRunningLockHintUsesStructuredStateNotStatusText() {
        let runningTask = TaskItem(
            sessionId: "task-run",
            taskId: "job-run",
            title: "整理证据目录",
            state: .running,
            updatedAt: "2026-12-20T10:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件")
        )
        let queuedTask = TaskItem(
            sessionId: "task-queued",
            taskId: "job-queued",
            title: "排队任务",
            state: .queued,
            updatedAt: "2026-12-20T11:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件")
        )
        let unverifiedTask = TaskItem(
            sessionId: "task-unverified",
            taskId: "job-unverified",
            title: "状态不可用任务",
            state: .running,
            updatedAt: "2026-12-20T12:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件"),
            verification: .unavailable
        )
        let model = TaskCenterModel(
            tasks: [runningTask, queuedTask, unverifiedTask],
            pendingEntries: [],
            backgroundById: [
                "chat-1": BackgroundOut(
                    sessionId: "chat-1",
                    items: [
                        BackgroundItem(kind: "task", id: "bg-task", label: "独立后台任务", status: "running", agent: "pi", startedAt: "2026-12-20T09:30:00Z"),
                        BackgroundItem(kind: "turn", id: "turn-1", label: "在线聊天轮次", status: "running", agent: "pi", startedAt: "2026-12-20T09:20:00Z"),
                    ],
                    running: 2
                ),
            ]
        )
        let byId = Dictionary(uniqueKeysWithValues: model.entries(in: .running, caseId: nil).map { ($0.id, $0) })

        // 运行中的独立任务：statusTone == .running → 提示运行中不支持强停。
        XCTAssertEqual(byId["task|task-run"]?.statusText, "运行中")
        XCTAssertEqual(byId["task|task-run"]?.showsRunningLockHint, true)
        // 排队中的独立任务（同属 running 分类，tone 为 pending）→ 不提示。
        XCTAssertEqual(byId["task|task-queued"]?.showsRunningLockHint, false)
        // 状态不可用（tone 已降级为 muted）→ 不提示，也不冒充运行中。
        XCTAssertEqual(byId["task|task-unverified"]?.showsRunningLockHint, false)
        // /background 的 kind=task 运行中项同样是独立任务 → 提示；kind=turn 不是。
        XCTAssertEqual(byId["background|chat-1|task|bg-task"]?.showsRunningLockHint, true)
        XCTAssertEqual(byId["background|chat-1|turn|turn-1"]?.showsRunningLockHint, false)

        // 回归：展示文案被改写为「评审中…」但 tone 仍为 running 时，锁提示仍在
        // （旧实现比较 statusText == "运行中" 会静默消失）。
        let renamed = TaskCenterEntry(
            id: "task|renamed",
            kind: .standaloneTask,
            category: .running,
            scopeText: "",
            caseId: nil,
            title: "改名任务",
            typeText: "独立任务",
            updatedAt: nil,
            statusText: "评审中…",
            statusTone: .running,
            nextStepText: "",
            failureReason: nil,
            sessionId: "renamed",
            isFailed: false,
            supportsCancel: false,
            requiresResync: false,
            sortPriority: 0,
            sortTimestamp: "",
            sortSequence: 0
        )
        XCTAssertTrue(renamed.showsRunningLockHint)
    }

    // MARK: 10. W31-03 取消回执合并谓词 / 空态动作（栈上追加，保留 MARK 9）

    func testTaskCenterResyncPredicateCombinesEntryAndFeedback() {
        let queuedTask = TaskItem(
            sessionId: "task-b",
            taskId: "job-b",
            title: "排队任务",
            state: .queued,
            updatedAt: "2026-12-20T11:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件")
        )
        let failedTask = TaskItem(
            sessionId: "task-c",
            taskId: "job-c",
            title: "批量生成回款提醒",
            state: .failed,
            taskError: "源材料不可读",
            taskFinishedAt: "2026-12-20T09:00:00Z",
            updatedAt: "2026-12-20T09:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件")
        )
        let model = TaskCenterModel(tasks: [queuedTask, failedTask])
        guard let queued = model.entries(in: .running).first(where: { $0.supportsCancel }),
              let failed = model.entries(in: .ended).first else {
            return XCTFail("应能定位排队任务与失败任务")
        }

        XCTAssertFalse(queued.showsResyncAction)
        XCTAssertFalse(queued.showsResyncAction(feedback: nil))
        let failedFeedback = TaskCenterModel.cancelFeedback(for: .failed(message: "请求超时"))
        XCTAssertTrue(failedFeedback.needsResync)
        XCTAssertTrue(queued.showsResyncAction(feedback: failedFeedback))

        let settledOutcomes: [TaskCancelOutcome] = [
            .cancelled,
            .notCancelled(message: "任务已结束，无需取消。"),
            .runningUnsupported(message: "任务已开始，暂不支持中止。"),
        ]
        for outcome in settledOutcomes {
            let feedback = TaskCenterModel.cancelFeedback(for: outcome)
            XCTAssertTrue(feedback.isSettled)
            XCTAssertFalse(feedback.needsResync)
            XCTAssertFalse(queued.showsResyncAction(feedback: feedback))
        }

        XCTAssertTrue(failed.showsResyncAction)
        XCTAssertTrue(failed.showsResyncAction(feedback: nil))
    }

    func testTaskCenterEmptyStateActionOffersResyncOrClearCaseFilter() {
        let queuedCase12 = TaskItem(
            sessionId: "case12-task",
            title: "案件 12 排队任务",
            state: .queued,
            updatedAt: "2026-12-20T10:00:00Z",
            scope: SessionScope(kind: .caseGroup, refId: 12, title: "示例案件A")
        )
        let model = TaskCenterModel(tasks: [queuedCase12])

        XCTAssertEqual(model.emptyStateAction(for: .pending), .resync)
        XCTAssertEqual(model.emptyStateAction(for: .pending, caseId: nil), .resync)
        XCTAssertEqual(model.emptyStateAction(for: .running, caseId: 99), .clearCaseFilter)
        XCTAssertEqual(model.emptyStateAction(for: .running, caseId: 12), .resync)
        XCTAssertEqual(model.emptyStateAction(for: .ended, caseId: 12), .resync)
        XCTAssertEqual(model.emptyStateAction(for: .ended, caseId: 99), .resync)
        XCTAssertEqual(TaskCenterEmptyAction.resync.title, "重新同步")
        XCTAssertEqual(TaskCenterEmptyAction.clearCaseFilter.title, "查看全部案件")
    }

    func testWeChatIntakeSummaryTextNeverClaimsLoadedAsTotal() {
        // 服务端 total 已知：报「共 N 条」，并说明只加载了最近 M 条。
        XCTAssertEqual(TaskCenterModel.wechatIntakeSummaryText(loaded: 20, total: 300), "共 300 条 · 已加载最近 20 条")
        // 刚好全量：不啰嗦「已加载」。
        XCTAssertEqual(TaskCenterModel.wechatIntakeSummaryText(loaded: 3, total: 3), "共 3 条")
        // total 未知（旧调用方 / 未加载）：只说「已加载最近 N 条」，不冒充总数。
        XCTAssertEqual(TaskCenterModel.wechatIntakeSummaryText(loaded: 20, total: nil), "已加载最近 20 条")
        // 漂移保护：total < loaded（两次查询不同源）时退回「已加载」。
        XCTAssertEqual(TaskCenterModel.wechatIntakeSummaryText(loaded: 20, total: 5), "已加载最近 20 条")
    }
}
