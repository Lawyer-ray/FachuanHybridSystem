import Foundation

// MARK: - 纯函数合并器

public enum CrossDeviceReconciler {
    // MARK: 账号隔离与本地键

    public static func localKey(
        accountID: String,
        deviceID: String,
        type: CrossDeviceLocalDataType,
        itemID: String
    ) -> CrossDeviceLocalKey {
        CrossDeviceLocalKey(
            accountID: accountID.trimmingCharacters(in: .whitespacesAndNewlines),
            deviceID: deviceID.trimmingCharacters(in: .whitespacesAndNewlines),
            type: type,
            itemID: itemID.trimmingCharacters(in: .whitespacesAndNewlines)
        )
    }

    // MARK: 服务端权威合并

    /// 将本机状态与一次服务端权威快照合并。只按服务端结果计数，不做乐观执行。
    public static func merge(
        state: CrossDeviceState,
        server: CrossDeviceServerSnapshot
    ) -> CrossDeviceMergeResult {
        guard !state.accountID.isEmpty,
              !server.accountID.isEmpty,
              state.accountID == server.accountID else {
            return CrossDeviceMergeResult(
                state: state,
                retainedOpIDs: state.pendingLocalOps.map(\.id),
                notices: [CrossDeviceNotice(kind: .accountMismatch)],
                accountMismatch: true
            )
        }

        let approvalsByID = Dictionary(
            server.pendingApprovals.map { ($0.approvalId, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        let questionsByID = Dictionary(
            server.pendingQuestions.map { ($0.questionId, $0) },
            uniquingKeysWith: { first, _ in first }
        )

        var keptOps: [CrossDevicePendingOp] = []
        var resolutions: [CrossDeviceOpResolution] = []
        var appliedOpIDs: [String] = []
        var peerHandledOpIDs: [String] = []
        var peerHandledEntities: [CrossDeviceEntityRef] = []
        var noticeKinds: [CrossDeviceNoticeKind] = []

        func appendNotice(_ kind: CrossDeviceNoticeKind) {
            if !noticeKinds.contains(kind) { noticeKinds.append(kind) }
        }

        for op in state.pendingLocalOps {
            let outcome: CrossDeviceOpOutcome
            if let result = server.opResults[op.id] {
                outcome = result.outcome
            } else {
                outcome = inferredOutcome(
                    for: op,
                    server: server,
                    approvalsByID: approvalsByID,
                    questionsByID: questionsByID
                )
            }
            let resolution = CrossDeviceOpResolution(
                opID: op.id,
                entity: op.entity,
                action: op.action,
                outcome: outcome
            )
            resolutions.append(resolution)

            if outcome.removesPendingOp {
                if outcome.isAppliedByServer { appliedOpIDs.append(op.id) }
                if case .peerHandled = outcome {
                    peerHandledOpIDs.append(op.id)
                    peerHandledEntities.append(op.entity)
                    appendNotice(.peerHandled)
                }
                switch outcome {
                case .expired:
                    appendNotice(.expired)
                case .acceptedAfterTimeout:
                    appendNotice(.questionTimeoutReceipt)
                case .notApplied, .rejected:
                    appendNotice(.notApplied)
                default:
                    break
                }
            } else {
                keptOps.append(op)
                switch outcome {
                case .conflict:
                    appendNotice(.versionConflict)
                default:
                    appendNotice(.pendingLocalOps)
                }
            }
        }

        if !keptOps.isEmpty && !noticeKinds.contains(.pendingLocalOps) && !noticeKinds.contains(.versionConflict) {
            appendNotice(.pendingLocalOps)
        }

        var nextState = state
        nextState.pendingLocalOps = keptOps
        nextState.confirmedServerVersion = server.serverVersion
        nextState.lastSyncedAt = server.fetchedAt

        return CrossDeviceMergeResult(
            state: nextState,
            resolutions: resolutions,
            appliedOpIDs: appliedOpIDs,
            peerHandledOpIDs: peerHandledOpIDs,
            retainedOpIDs: keptOps.map(\.id),
            peerHandledEntities: peerHandledEntities,
            notices: noticeKinds.map { CrossDeviceNotice(kind: $0) },
            accountMismatch: false,
            requiresAuthoritativeRefresh: !keptOps.isEmpty
        )
    }

    /// 刷新待办时识别另一端已处理的条目：从本机待办移除并标 `peerHandled`，不误报成自己执行。
    public static func refreshPending(
        state: CrossDeviceState,
        localApprovals: [PendingApproval],
        localQuestions: [PendingQuestion],
        server: CrossDeviceServerSnapshot
    ) -> CrossDevicePendingRefresh {
        guard !state.accountID.isEmpty,
              !server.accountID.isEmpty,
              state.accountID == server.accountID else {
            return CrossDevicePendingRefresh(
                notices: [CrossDeviceNotice(kind: .accountMismatch)],
                accountMismatch: true
            )
        }

        let serverApprovalIDs = Set(server.pendingApprovals.map(\.approvalId))
        let serverQuestionByID = Dictionary(
            server.pendingQuestions.map { ($0.questionId, $0) },
            uniquingKeysWith: { first, _ in first }
        )

        var peerApprovals: [PendingApproval] = []
        var expiredApprovalIDs: [String] = []
        for approval in localApprovals {
            if serverApprovalIDs.contains(approval.approvalId) { continue }
            if server.handledApprovalIDs.contains(approval.approvalId) {
                peerApprovals.append(approval)
            } else {
                expiredApprovalIDs.append(approval.approvalId)
            }
        }

        var activeQuestions: [PendingQuestion] = []
        var peerQuestions: [PendingQuestion] = []
        var expiredQuestionIDs: [String] = []
        for question in server.pendingQuestions {
            let submitted = question.submitted?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if submitted.isEmpty {
                activeQuestions.append(question)
            } else {
                peerQuestions.append(question)
            }
        }
        for question in localQuestions {
            let submitted = serverQuestionByID[question.questionId]?.submitted?
                .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if !submitted.isEmpty {
                if !peerQuestions.contains(where: { $0.questionId == question.questionId }) {
                    peerQuestions.append(question)
                }
                continue
            }
            if serverQuestionByID[question.questionId] != nil { continue }
            if server.handledQuestionIDs.contains(question.questionId) {
                if !peerQuestions.contains(where: { $0.questionId == question.questionId }) {
                    peerQuestions.append(question)
                }
            } else {
                expiredQuestionIDs.append(question.questionId)
            }
        }

        var notices: [CrossDeviceNotice] = []
        if !peerApprovals.isEmpty || !peerQuestions.isEmpty {
            notices.append(CrossDeviceNotice(kind: .peerHandled))
        }
        if !expiredApprovalIDs.isEmpty || !expiredQuestionIDs.isEmpty {
            notices.append(CrossDeviceNotice(kind: .expired))
        }
        return CrossDevicePendingRefresh(
            activeApprovals: server.pendingApprovals,
            activeQuestions: activeQuestions,
            peerHandledApprovals: peerApprovals,
            peerHandledQuestions: peerQuestions,
            expiredApprovalIDs: expiredApprovalIDs,
            expiredQuestionIDs: expiredQuestionIDs,
            notices: notices,
            accountMismatch: false
        )
    }

    // MARK: 回执解释

    /// 提问回执：超时后补交只解释回执，绝不承诺改变正在生成的回答。
    public static func resolveQuestionAnswer(
        op: CrossDevicePendingOp,
        receipt: QuestionAnswerReceipt,
        question: PendingQuestion? = nil
    ) -> CrossDeviceOpResolution {
        let outcome: CrossDeviceOpOutcome
        if receipt.success {
            outcome = .confirmed
        } else if receipt.accepted == true {
            let note = receipt.note?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            outcome = .acceptedAfterTimeout(note: note)
        } else if let error = receipt.error?.trimmingCharacters(in: .whitespacesAndNewlines), !error.isEmpty {
            outcome = .rejected(message: error)
        } else if question?.submitted?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false {
            outcome = .peerHandled
        } else {
            outcome = .unknown(message: "回答是否送达未知，请重新同步确认，不自动重发原问题。")
        }
        return CrossDeviceOpResolution(opID: op.id, entity: op.entity, action: op.action, outcome: outcome)
    }

    /// 取消回执：只有服务端确认取消才算成功；未生效或任务已结束时不得冒充取消成功。
    public static func resolveCancel(
        op: CrossDevicePendingOp,
        receipt: TaskCancelReceipt,
        task: TaskItem? = nil
    ) -> CrossDeviceOpResolution {
        let receiptState = TaskItem.State.parse(receipt.taskState)
        let taskState = task?.state ?? .unknown
        let terminalState: TaskItem.State? = {
            if receiptState.isTerminal { return receiptState }
            if taskState.isTerminal { return taskState }
            return nil
        }()

        let outcome: CrossDeviceOpOutcome
        if receipt.success {
            if receiptState == .cancelled {
                outcome = .cancelled
            } else if receipt.taskState.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                      terminalState == nil || terminalState == .cancelled {
                // 服务端 success 且没有返回冲突的终态：按取消已确认处理。
                outcome = .cancelled
            } else if let terminalState, terminalState != .cancelled {
                outcome = .notApplied(message: "服务端任务状态为 \(terminalState.rawValue)，取消未生效。")
            } else {
                outcome = .unknown(message: "取消回执缺少已取消状态，待服务端补查。")
            }
        } else {
            let message = receipt.message.trimmingCharacters(in: .whitespacesAndNewlines)
            if let terminalState, terminalState != .cancelled {
                let detail = message.isEmpty ? "服务端任务状态为 \(terminalState.rawValue)。" : "\(message)（服务端任务状态为 \(terminalState.rawValue)）"
                outcome = .notApplied(message: detail)
            } else {
                outcome = .notApplied(message: message.isEmpty ? "服务端未确认取消。" : message)
            }
        }
        return CrossDeviceOpResolution(opID: op.id, entity: op.entity, action: op.action, outcome: outcome)
    }

    // MARK: 离线恢复 / 前台补查 / 推送说明

    /// 断网恢复：先重拉权威状态对齐未决操作；`lastEventID` 只用于连接恢复，不重发原问题。
    public static func recoveryPlan(
        state: CrossDeviceState,
        connectionLastEventID: Int? = nil
    ) -> CrossDeviceRecoveryPlan {
        let pendingIDs = state.pendingLocalOps.map(\.id)
        var steps: [CrossDeviceRecoveryStep] = [
            .refetchAuthoritativeState(accountID: state.accountID),
        ]
        if !pendingIDs.isEmpty {
            steps.append(.alignPendingOps(pendingIDs))
        }
        if let cursor = connectionLastEventID, cursor > 0 {
            steps.append(.resumeConnection(lastEventID: cursor))
        }
        return CrossDeviceRecoveryPlan(
            steps: steps,
            pendingOpIDs: pendingIDs,
            connectionLastEventID: connectionLastEventID,
            authoritativeRefreshFirst: true,
            shouldResendOriginalQuestion: false,
            notices: [CrossDeviceNotice(kind: .offlinePendingRecheck)]
        )
    }

    /// iOS 挂起后回到前台一律补查；推送不可用时明确提示不保证实时提醒。
    public static func foregroundRecheck(
        state: CrossDeviceState,
        push: CrossDevicePushAvailability = .unavailable
    ) -> CrossDeviceForegroundCheck {
        var notices: [CrossDeviceNotice] = [CrossDeviceNotice(kind: .foregroundRecheck)]
        if push == .unavailable {
            notices.append(CrossDeviceNotice(kind: .pushUnavailable))
        }
        if !state.pendingLocalOps.isEmpty {
            notices.append(CrossDeviceNotice(kind: .pendingLocalOps))
        }
        let reason: String
        if state.pendingLocalOps.isEmpty {
            reason = "回到前台补查：进程挂起期间可能错过状态变化，先重新拉取服务端权威状态。"
        } else {
            reason = "回到前台补查：先重新拉取服务端权威状态，再对齐 \(state.pendingLocalOps.count) 项未决操作。"
        }
        return CrossDeviceForegroundCheck(shouldRecheck: true, reason: reason, notices: notices)
    }

    public static func pushNotice(for availability: CrossDevicePushAvailability) -> String? {
        switch availability {
        case .available:
            return nil
        case .unavailable:
            return CrossDeviceNoticeKind.pushUnavailable.defaultMessage
        }
    }

    // MARK: 草稿合并（默认关闭）

    /// 草稿正文默认不同步；显式开启后，双端各自修改产生冲突时保留本机草稿，不自动覆盖。
    public static func mergeDraft(
        local: CrossDeviceDraftVersion?,
        server: CrossDeviceDraftVersion?,
        policy: CrossDeviceSyncPolicy = .default
    ) -> CrossDeviceDraftMergeResult {
        guard policy.allows(.draftBody) else {
            return CrossDeviceDraftMergeResult(
                outcome: .blocked(message: "草稿正文默认仅保存在本机，不参与跨设备同步。"),
                keptDraft: local,
                notices: [CrossDeviceNotice(kind: .draftLocalOnly)]
            )
        }

        switch (local, server) {
        case (nil, nil):
            return CrossDeviceDraftMergeResult(outcome: .unchanged)
        case (let local?, nil):
            return CrossDeviceDraftMergeResult(
                outcome: .useLocal(localRevision: local.revision, serverRevision: 0),
                keptDraft: local
            )
        case (nil, let server?):
            return CrossDeviceDraftMergeResult(
                outcome: .useServer(serverRevision: server.revision),
                keptDraft: server
            )
        case (let local?, let server?):
            guard local.draftID == server.draftID, local.accountID == server.accountID else {
                let sameAccount = local.accountID == server.accountID
                let kind: CrossDeviceNoticeKind = sameAccount ? .draftConflict : .accountMismatch
                let message = sameAccount
                    ? "草稿标识不一致：已保留本机草稿，未合并。"
                    : "账号不一致：草稿保持本机隔离，未合并。"
                return CrossDeviceDraftMergeResult(
                    outcome: .blocked(message: message),
                    keptDraft: local,
                    notices: [CrossDeviceNotice(kind: kind)]
                )
            }
            if local.revision == server.revision {
                return CrossDeviceDraftMergeResult(outcome: .unchanged, keptDraft: local)
            }
            if local.revision == local.baseRevision, server.revision != local.baseRevision {
                return CrossDeviceDraftMergeResult(
                    outcome: .useServer(serverRevision: server.revision),
                    keptDraft: server
                )
            }
            if server.revision == local.baseRevision, local.revision != local.baseRevision {
                return CrossDeviceDraftMergeResult(
                    outcome: .useLocal(localRevision: local.revision, serverRevision: server.revision),
                    keptDraft: local
                )
            }
            return CrossDeviceDraftMergeResult(
                outcome: .conflictPreserved(
                    local: local,
                    server: server,
                    message: "草稿版本冲突：已保留本机草稿与服务端版本，未自动覆盖。"
                ),
                keptDraft: local,
                notices: [CrossDeviceNotice(kind: .draftConflict)]
            )
        }
    }

    // MARK: 无回执时的推断

    private static func inferredOutcome(
        for op: CrossDevicePendingOp,
        server: CrossDeviceServerSnapshot,
        approvalsByID: [String: PendingApproval],
        questionsByID: [String: PendingQuestion]
    ) -> CrossDeviceOpOutcome {
        let entity = op.entity
        switch entity.kind {
        case .approval:
            guard let approvalID = entity.approvalID, !approvalID.isEmpty else {
                return .unknown(message: "审批 ID 缺失，无法对齐。")
            }
            if approvalsByID[approvalID] != nil {
                return .unknown(message: "服务端仍显示待处理，等待确认。")
            }
            if server.handledApprovalIDs.contains(approvalID) {
                return .peerHandled
            }
            return .expired

        case .question:
            guard let questionID = entity.questionID, !questionID.isEmpty else {
                return .unknown(message: "提问 ID 缺失，无法对齐。")
            }
            if let question = questionsByID[questionID] {
                let submitted = question.submitted?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
                if !submitted.isEmpty {
                    return .peerHandled
                }
                return .unknown(message: "服务端仍显示待回答，等待确认。")
            }
            if server.handledQuestionIDs.contains(questionID) {
                return .peerHandled
            }
            return .expired

        case .task:
            let task = server.tasks.first { item in
                if let sid = entity.sessionID, item.sessionId == sid { return true }
                if let tid = entity.taskID, item.taskId == tid { return true }
                return false
            }
            guard let task else { return .expired }
            switch op.action {
            case .cancelTask:
                switch task.state {
                case .cancelled:
                    // 没拿到本操作的确认回执时不把它算作本机生效，按服务端已处理对待。
                    return .peerHandled
                case .succeeded, .failed:
                    return .notApplied(message: "服务端任务状态为 \(task.state.rawValue)，取消未生效。")
                case .queued, .running, .unknown:
                    return .unknown(message: "服务端任务仍在进行，等待取消确认。")
                }
            default:
                return .unknown(message: "等待服务端确认任务操作。")
            }

        case .review:
            guard let reviewID = entity.reviewID, !reviewID.isEmpty else {
                return .unknown(message: "评审 ID 缺失，无法对齐。")
            }
            return server.reviewIDs.contains(reviewID)
                ? .unknown(message: "评审仍存在，等待服务端确认采纳结果。")
                : .expired

        case .synthesisJob:
            guard let jobID = entity.synthesisJobID, !jobID.isEmpty else {
                return .unknown(message: "综合任务 ID 缺失，无法对齐。")
            }
            return server.synthesisJobIDs.contains(jobID)
                ? .unknown(message: "综合任务仍存在，等待服务端确认状态。")
                : .expired

        case .synthesis:
            guard let synthesisID = entity.synthesisID, !synthesisID.isEmpty else {
                return .unknown(message: "综合结论 ID 缺失，无法对齐。")
            }
            return server.synthesisIDs.contains(synthesisID)
                ? .unknown(message: "综合结论已存在，等待服务端确认。")
                : .expired

        case .session:
            guard let sessionID = entity.sessionID, !sessionID.isEmpty else {
                return .unknown(message: "会话 ID 缺失，无法对齐。")
            }
            return server.sessions.contains(where: { $0.sessionId == sessionID })
                ? .unknown(message: "会话仍存在，等待服务端确认。")
                : .expired
        }
    }
}
