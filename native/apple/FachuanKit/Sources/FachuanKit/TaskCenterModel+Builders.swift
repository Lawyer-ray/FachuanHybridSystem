import Foundation

extension TaskCenterModel {
    // MARK: Entry builders

    static func entry(forSynthesis job: SynthesisTaskCenterRegistration, tasks: [TaskItem], sessionScopes: [String: SessionScope]) -> TaskCenterEntry {
        let category: TaskCenterCategory = job.isActive ? .running : .ended
        let statusText: String
        let tone: TaskCenterStatusTone
        if job.isCancelled {
            statusText = "已取消"
            tone = .muted
        } else {
            switch job.status {
            case .queued, .running:
                statusText = job.progressText
                tone = .running
            case .succeeded:
                statusText = "已完成"
                tone = .success
            case .failed:
                statusText = "失败"
                tone = .failure
            case .cancelled:
                statusText = "已取消"
                tone = .muted
            }
        }
        let error = job.error.trimmingCharacters(in: .whitespacesAndNewlines)
        let failureReason = error.isEmpty ? nil : error
        let nextStep: String
        if job.isActive {
            nextStep = !job.cancelRequested
                ? "生成中；可回原会话查看或取消"
                : "正在取消；回原会话确认终态"
        } else if job.status == .failed {
            nextStep = "失败：\(failureReason ?? "未提供原因")；回原会话查看或重新生成"
        } else if job.status == .cancelled {
            nextStep = "已取消，无需处理"
        } else {
            nextStep = "已完成；回原会话查看综合结论"
        }
        let taskScope = Self.scope(for: job.sessionId, tasks: tasks, sessionScopes: sessionScopes)
        let priority: Int
        if category == .running {
            priority = job.status == .running ? 0 : 1
        } else if job.status == .failed {
            priority = 0
        } else if job.status == .succeeded {
            priority = 2
        } else {
            priority = 3
        }
        return TaskCenterEntry(
            id: "synthesis|\(job.sessionId)|\(job.turn)|\(job.jobId)",
            kind: .followUpJob,
            category: category,
            scopeText: scopeText(taskScope),
            caseId: Self.caseId(from: taskScope),
            title: job.title,
            typeText: TaskCenterEntryKind.followUpJob.displayName,
            updatedAt: job.updatedAt,
            statusText: statusText,
            statusTone: tone,
            nextStepText: nextStep,
            failureReason: failureReason,
            sessionId: job.sessionId,
            isFailed: job.status == .failed,
            supportsCancel: false,
            requiresResync: false,
            sortPriority: priority,
            sortTimestamp: job.updatedAt,
            sortSequence: 0
        )
    }

    static func isOrderedBefore(_ lhs: TaskCenterEntry, _ rhs: TaskCenterEntry) -> Bool {
        if lhs.sortPriority != rhs.sortPriority { return lhs.sortPriority < rhs.sortPriority }
        let leftTime = lhs.sortTimestamp.trimmingCharacters(in: .whitespacesAndNewlines)
        let rightTime = rhs.sortTimestamp.trimmingCharacters(in: .whitespacesAndNewlines)
        if leftTime != rightTime {
            if leftTime.isEmpty { return false }
            if rightTime.isEmpty { return true }
            return leftTime > rightTime
        }
        if lhs.sortSequence != rhs.sortSequence { return lhs.sortSequence > rhs.sortSequence }
        return lhs.id < rhs.id
    }

    private static func scopeText(_ scope: SessionScope?) -> String {
        guard let scope else { return "范围未提供" }
        let title = scope.title.trimmingCharacters(in: .whitespacesAndNewlines)
        switch scope.kind {
        case .chat:
            return "通用对话"
        case .contract:
            if !title.isEmpty { return "合同 · \(title)" }
            if let id = scope.refId { return "合同 #\(id)" }
            return "合同"
        case .caseGroup:
            if !title.isEmpty { return "案件 · \(title)" }
            if let id = scope.refId { return "案件 #\(id)" }
            return "案件"
        }
    }

    private static func caseId(from scope: SessionScope?) -> Int? {
        guard let scope, scope.kind == .caseGroup else { return nil }
        return scope.refId
    }

    private static func scope(for sessionId: String?, tasks: [TaskItem], sessionScopes: [String: SessionScope] = [:]) -> SessionScope? {
        guard let sessionId, !sessionId.isEmpty else { return nil }
        return tasks.first { $0.sessionId == sessionId }?.scope ?? sessionScopes[sessionId]
    }

    static func entry(for task: TaskItem) -> TaskCenterEntry {
        let state = task.state
        let category: TaskCenterCategory = state.isActive ? .running : .ended
        var statusText: String
        var tone: TaskCenterStatusTone
        switch state {
        case .queued:
            statusText = "排队中"
            tone = .pending
        case .running:
            statusText = "运行中"
            tone = .running
        case .succeeded:
            statusText = "已完成"
            tone = .success
        case .failed:
            statusText = "失败"
            tone = .failure
        case .cancelled:
            statusText = "已取消"
            tone = .muted
        case .unknown:
            statusText = "状态未知"
            tone = .muted
        }
        if task.verification == .unavailable {
            statusText = "状态不可用"
            tone = .muted
        }

        let failureReason = (task.taskError ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let reason = failureReason.isEmpty ? nil : failureReason
        let title: String
        if !task.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            title = task.title
        } else if let id = task.taskId?.trimmingCharacters(in: .whitespacesAndNewlines), !id.isEmpty {
            title = "任务 \(id)"
        } else {
            title = "后台任务"
        }

        let nextStep: String
        if task.verification == .unavailable {
            nextStep = "任务状态不可用，请重新同步确认"
        } else {
            switch state {
            case .queued:
                nextStep = "等待执行；可取消排队（以服务端回执为准）"
            case .running:
                nextStep = "正在运行，不支持强停；回原会话查看进度"
            case .succeeded:
                nextStep = "已完成；打开原会话查看结果"
            case .failed:
                if let reason {
                    nextStep = "失败：\(reason)；可重新同步或查看原会话"
                } else {
                    nextStep = "任务失败；可重新同步或查看原会话"
                }
            case .cancelled:
                nextStep = "已取消，无需处理"
            case .unknown:
                nextStep = "状态未知；请重新同步确认"
            }
        }

        let supportsCancel = state == .queued && task.verification == .verifiedTask
        let requiresResync = state == .failed || state == .unknown || task.verification == .unavailable
        let priority: Int
        if category == .running {
            priority = state == .running ? 0 : 1
        } else {
            if state == .failed { priority = 0 }
            else if state == .unknown || task.verification == .unavailable { priority = 1 }
            else if state == .succeeded { priority = 2 }
            else { priority = 3 }
        }

        return TaskCenterEntry(
            id: "task|\(task.sessionId)",
            kind: .standaloneTask,
            category: category,
            scopeText: scopeText(task.scope),
            caseId: caseId(from: task.scope),
            title: title,
            typeText: TaskCenterEntryKind.standaloneTask.displayName,
            updatedAt: task.updatedAt ?? task.taskFinishedAt,
            statusText: statusText,
            statusTone: tone,
            nextStepText: nextStep,
            failureReason: reason,
            sessionId: task.sessionId,
            isFailed: state == .failed,
            supportsCancel: supportsCancel,
            requiresResync: requiresResync,
            sortPriority: priority,
            sortTimestamp: task.updatedAt ?? task.taskFinishedAt ?? "",
            sortSequence: 0
        )
    }

    static func entry(for item: BackgroundItem, sessionId: String, tasks: [TaskItem], sessionScopes: [String: SessionScope] = [:]) -> TaskCenterEntry {
        let kind = TaskCenterEntryKind.backgroundKind(item.kind)
        let rawStatus = item.status.trimmingCharacters(in: .whitespacesAndNewlines)
        let lower = rawStatus.lowercased()
        let isActive = lower == "queued" || lower == "running"
        let isFailure = lower == "failed" || lower == "error"
        let isSuccess = lower == "succeeded" || lower == "success" || lower == "done"
        let isCancelled = lower == "cancelled" || lower == "canceled" || lower == "stopped"
        let category: TaskCenterCategory = isActive ? .running : .ended

        let statusText: String
        let tone: TaskCenterStatusTone
        switch lower {
        case "queued":
            statusText = "排队中"
            tone = .pending
        case "running":
            statusText = "运行中"
            tone = .running
        case "succeeded", "success", "done":
            statusText = "已完成"
            tone = .success
        case "failed", "error":
            statusText = "失败"
            tone = .failure
        case "cancelled", "canceled", "stopped":
            statusText = "已取消"
            tone = .muted
        default:
            statusText = rawStatus.isEmpty ? "状态未知" : rawStatus
            tone = .muted
        }

        let nextStep: String
        if lower == "queued" {
            nextStep = "排队中；暂不支持在此取消，回原会话查看"
        } else if lower == "running" {
            switch kind {
            case .chatRun:
                nextStep = "在线聊天轮次仍在后台继续，回原会话查看"
            case .sessionSubtask:
                nextStep = "会话内后台子任务运行中，回原会话查看"
            case .standaloneTask:
                nextStep = "运行中，不支持强停；回原会话查看进度"
            case .followUpJob:
                nextStep = "后续综合任务生成中，完成后回原会话查看"
            default:
                nextStep = "后台工作运行中，回原会话查看"
            }
        } else if isFailure {
            nextStep = "后台工作失败；可重新同步或回原会话查看"
        } else if isSuccess {
            nextStep = "已完成；回原会话查看结果"
        } else if isCancelled {
            nextStep = "已取消，无需处理"
        } else {
            nextStep = "状态未知；请重新同步确认"
        }

        let title: String
        let label = item.label.trimmingCharacters(in: .whitespacesAndNewlines)
        if !label.isEmpty {
            title = label
        } else if !item.id.isEmpty {
            title = item.id
        } else {
            title = "后台工作"
        }

        let taskScope = Self.scope(for: sessionId, tasks: tasks, sessionScopes: sessionScopes)
        let requiresResync = !isActive && !isFailure && !isSuccess && !isCancelled
        let priority: Int
        if category == .running {
            priority = lower == "running" ? 0 : 1
        } else {
            if isFailure { priority = 0 }
            else if !isSuccess && !isCancelled { priority = 1 }
            else if isSuccess { priority = 2 }
            else { priority = 3 }
        }

        return TaskCenterEntry(
            id: "background|\(sessionId)|\(item.kind)|\(item.id)",
            kind: kind,
            category: category,
            scopeText: scopeText(taskScope),
            caseId: Self.caseId(from: taskScope),
            title: title,
            typeText: kind.displayName,
            updatedAt: item.startedAt,
            statusText: statusText,
            statusTone: tone,
            nextStepText: nextStep,
            failureReason: nil,
            sessionId: sessionId.isEmpty ? nil : sessionId,
            isFailed: isFailure,
            supportsCancel: false,
            requiresResync: requiresResync,
            sortPriority: priority,
            sortTimestamp: item.startedAt,
            sortSequence: 0
        )
    }

    static func entry(for pending: PendingEntry, tasks: [TaskItem], sessionScopes: [String: SessionScope] = [:]) -> TaskCenterEntry? {
        let sessionId = pending.key.sessionID.isEmpty ? nil : pending.key.sessionID
        let taskScope = Self.scope(for: sessionId, tasks: tasks, sessionScopes: sessionScopes)
        let kind: TaskCenterEntryKind = pending.key.kind == .approval ? .approval : .question
        let title: String
        var statusText: String
        var tone: TaskCenterStatusTone
        var updatedAt: String?
        var waiterDead = false

        if pending.key.kind == .approval {
            let approval = pending.approval
            waiterDead = approval?.waiterDead ?? false
            let message = (approval?.message ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if !message.isEmpty {
                title = message
            } else if let approval {
                title = "工具审批：\(ToolView.shortName(approval.toolName))"
            } else {
                title = "工具审批"
            }
            updatedAt = approval?.createdAt
            if waiterDead {
                statusText = "等待进程已失效"
                tone = .failure
            } else if pending.stale {
                statusText = "可能已失效"
                tone = .muted
            } else if pending.ownership != .verifiedSession {
                statusText = "归属未确认"
                tone = .muted
            } else {
                statusText = "待审批"
                tone = .pending
            }
        } else {
            let question = pending.question
            let first = question?.questions.first?.question.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            title = first.isEmpty ? "待答提问" : first
            updatedAt = question?.createdAt
            if pending.ownership != .verifiedSession {
                statusText = "归属未确认"
                tone = .muted
            } else if pending.stale {
                statusText = "可能已失效"
                tone = .muted
            } else {
                statusText = "待回答"
                tone = .pending
            }
        }

        let nextStep: String
        if !pending.isActionable {
            if pending.ownership == .unassigned {
                nextStep = "归属不明，暂不能处理；请重新同步确认"
            } else if pending.ownership == .unverifiedSession {
                nextStep = "会话归属尚未确认，暂不能处理；请回原会话或重新同步"
            } else if waiterDead {
                nextStep = "等待进程已失效，审批可能已超时；请重新同步确认"
            } else if pending.key.kind == .approval {
                nextStep = "审批可能已超时或失效；请重新同步确认"
            } else {
                nextStep = "提问可能已失效；请重新同步确认"
            }
        } else if pending.key.kind == .approval {
            nextStep = "打开原会话处理审批"
        } else {
            nextStep = "打开原会话回答问题"
        }

        return TaskCenterEntry(
            id: "pending|\(pending.id)",
            kind: kind,
            category: .pending,
            scopeText: scopeText(taskScope),
            caseId: Self.caseId(from: taskScope),
            title: title,
            typeText: kind.displayName,
            updatedAt: updatedAt,
            statusText: statusText,
            statusTone: tone,
            nextStepText: nextStep,
            failureReason: nil,
            sessionId: sessionId,
            isFailed: false,
            supportsCancel: false,
            requiresResync: !pending.isActionable,
            sortPriority: pending.isActionable ? 0 : 1,
            sortTimestamp: updatedAt ?? "",
            sortSequence: pending.arrivedSeq
        )
    }
}
