import Foundation

// MARK: - 审批卡片纯模型

public enum ApprovalImpact: String, Equatable, Sendable {
    case readOnly
    case write
    case delete
    case external
    case unknown

    public var label: String {
        switch self {
        case .readOnly: return "只读"
        case .write: return "写入"
        case .delete: return "删除"
        case .external: return "对外"
        case .unknown: return "影响未知"
        }
    }

    public var detail: String {
        switch self {
        case .readOnly: return "不改变业务数据"
        case .write: return "可能修改文件或业务数据"
        case .delete: return "会删除文件或业务数据"
        case .external: return "会向外部服务发送请求或数据"
        case .unknown: return "无法仅从工具名判断影响，请人工核对"
        }
    }

    public var reversibilityText: String {
        switch self {
        case .readOnly: return "只读操作，不修改数据，无需撤回"
        case .write: return "写入类操作；能否撤回取决于服务端是否保留原版本（未确认）"
        case .delete: return "删除类操作，通常无法撤回"
        case .external: return "对外发送 / 请求，发出后可能无法撤回"
        case .unknown: return "撤回能力未知，请核对工具与参数后再决定"
        }
    }
}

public enum ApprovalSubmitState: Equatable, Sendable {
    case idle
    case submitting(approved: Bool)
    case decided(approved: Bool)
    case stale(message: String)
    case rejected(message: String)
    case networkFailed(message: String)

    public var message: String? {
        switch self {
        case .idle:
            return nil
        case .submitting(let approved):
            return approved ? "正在提交同意决定…" : "正在提交拒绝决定…"
        case .decided(let approved):
            if approved {
                return "同意决定已提交。这只代表决定已送达，不代表工具已执行成功；工具结果以原会话的执行记录为准。"
            }
            return "拒绝决定已提交。等待进程收到后不会执行该工具；若等待已超时则按拒绝处理。"
        case .stale(let message):
            return message
        case .rejected(let message):
            return "服务端未接受该决定：\(message)"
        case .networkFailed(let message):
            return "网络或服务异常，决定是否送达未知：\(message)。请重新同步确认，不要假定已生效。"
        }
    }

    public var blocksActions: Bool {
        if case .idle = self { return false }
        return true
    }

    public var tone: TaskCenterStatusTone {
        switch self {
        case .idle, .submitting: return .muted
        case .decided: return .success
        case .stale: return .pending
        case .rejected, .networkFailed: return .failure
        }
    }
}

public struct ApprovalCardModel: Equatable, Sendable {
    public let approval: PendingApproval
    public let scopeText: String
    public let objectText: String?
    public let actionText: String
    public let impact: ApprovalImpact
    public let riskText: String
    public let needsSecondConfirmation: Bool
    public let offline: Bool
    public let windowSeconds: Int
    public let windowBasisText: String
    public let waiterDead: Bool
    public let peerHandled: Bool
    public let actionable: Bool
    public let actionabilityNote: String?
    /// 仅禁用「同意」而不禁用「拒绝」的原因（对象不明时仍可安全拒绝）。
    public let approveBlockedReason: String?

    public var canApprove: Bool { actionable && approveBlockedReason == nil }
    public var canReject: Bool { actionable }
    public var reversibilityText: String { impact.reversibilityText }

    public init(
        approval: PendingApproval,
        entry: PendingEntry? = nil,
        isActionable: Bool? = nil,
        ownershipNote: String? = nil,
        peerHandled: Bool = false
    ) {
        self.approval = approval
        let args = approval.toolArgs
        self.scopeText = Self.scopeText(from: args)
        let object = Self.objectText(from: args)
        self.objectText = object
        let classified = Self.classify(toolName: approval.toolName)
        self.actionText = classified.action
        self.impact = classified.impact

        let trimmedRisk = (approval.riskLevel ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        self.riskText = trimmedRisk.isEmpty ? "未知风险" : trimmedRisk.uppercased()
        self.needsSecondConfirmation = approval.needsSecondConfirmation
            || trimmedRisk.lowercased() == "critical"
        let offline = TaskCenterTime.parse(approval.createdAt) != nil
        self.offline = offline
        let window = ApprovalWindow.seconds(riskLevel: approval.riskLevel, offline: offline)
        self.windowSeconds = window
        self.windowBasisText = Self.windowBasisText(
            offline: offline,
            riskLevel: approval.riskLevel,
            windowSeconds: window
        )
        self.waiterDead = approval.waiterDead
        self.peerHandled = peerHandled

        var actionable = true
        var note: String?
        let providedNote = ownershipNote?.trimmingCharacters(in: .whitespacesAndNewlines)
        if peerHandled {
            actionable = false
            note = "该审批已在其他端处理，请勿重复操作。"
        } else if approval.waiterDead {
            actionable = false
            note = "等待进程已失效，该审批可能已超时；请重新同步确认。"
        } else if let isActionable, !isActionable {
            actionable = false
            note = (providedNote?.isEmpty == false ? providedNote : nil) ?? "审批归属尚未确认，暂不能处理。"
        } else if let entry, !entry.isActionable {
            actionable = false
            if let providedNote, !providedNote.isEmpty {
                note = providedNote
            } else if entry.ownership == .unassigned {
                note = "审批未关联会话，归属不明，暂不能处理。"
            } else if entry.ownership == .unverifiedSession {
                note = "审批所属会话尚未确认，暂不能处理。"
            } else {
                note = "审批可能已超时或失效，请重新同步确认。"
            }
        } else if isActionable == nil && entry == nil {
            let sid = (approval.sessionId ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            if sid.isEmpty {
                actionable = false
                note = (providedNote?.isEmpty == false ? providedNote : nil) ?? "会话身份未确认，暂不能批准。"
            }
        }
        self.actionable = actionable
        self.actionabilityNote = note
        self.approveBlockedReason = actionable && object == nil
            ? "操作对象未确认，请核对参数后再同意。"
            : nil
    }

    public func remainingSeconds(at now: Date, receivedAt: Date) -> Int {
        let start = TaskCenterTime.parse(approval.createdAt) ?? receivedAt
        return max(0, windowSeconds - Int(now.timeIntervalSince(start)))
    }

    public func isTimedOut(at now: Date, receivedAt: Date) -> Bool {
        remainingSeconds(at: now, receivedAt: receivedAt) <= 0
    }

    public static func submitState(for outcome: TaskDecisionOutcome, approved: Bool) -> ApprovalSubmitState {
        switch outcome {
        case .decided:
            return .decided(approved: approved)
        case .rejected(let message):
            return .rejected(message: message.isEmpty ? "服务端未给出原因" : message)
        case .stale:
            return .stale(message: "该审批已处理、已超时或已在其他端处理，决定未提交。请重新同步确认。")
        case .failed(let message):
            return .networkFailed(message: message.isEmpty ? "网络或服务异常" : message)
        }
    }

    static func classify(toolName: String) -> (action: String, impact: ApprovalImpact) {
        let short = ToolView.shortName(toolName)
        let lower = short.lowercased()
        if lower.contains("delete") || lower.contains("remove") {
            return ("删除（\(short)）", .delete)
        }
        switch ToolView.kind(of: toolName) {
        case .read:
            return ("读取（\(short)）", .readOnly)
        case .search:
            return ("检索（\(short)）", .readOnly)
        case .write:
            return ("写入 / 修改（\(short)）", .write)
        case .fetch:
            return ("对外请求（\(short)）", .external)
        case .execute:
            return ("执行命令（\(short)）", .unknown)
        case .other:
            return ("调用工具（\(short)）", .unknown)
        }
    }

    static func scopeText(from args: [String: JSONValue]) -> String {
        var parts: [String] = []
        if let caseId = positiveID(args["case_id"]) {
            parts.append("案件 #\(caseId)")
        }
        if let contractId = positiveID(args["contract_id"]) {
            parts.append("合同 #\(contractId)")
        }
        if parts.isEmpty,
           let ownerKind = scalarString(args["owner_kind"])?.lowercased(),
           let ownerId = positiveID(args["owner_id"]) {
            if ownerKind == "case" { parts.append("案件 #\(ownerId)") }
            if ownerKind == "contract" { parts.append("合同 #\(ownerId)") }
        }
        if parts.isEmpty {
            for key in ["scope", "business", "case_title", "contract_title"] {
                if let value = scalarString(args[key]), !value.isEmpty {
                    parts.append(ToolRedaction.redactText(value))
                    break
                }
            }
        }
        return parts.isEmpty ? "范围未提供" : parts.joined(separator: " · ")
    }

    static func objectText(from args: [String: JSONValue]) -> String? {
        guard !args.isEmpty else { return nil }
        let redactedValue = ToolRedaction.redactArgs(.object(args))
        guard case .object(let redacted) = redactedValue else { return nil }
        let preferred = [
            "subpath", "path", "filename", "file", "name", "url", "query",
            "prompt", "title", "subject", "key", "recipient", "to", "email", "command",
        ]
        for key in preferred {
            if let value = scalarString(redacted[key]), !value.isEmpty {
                return value.count > 80 ? String(value.prefix(80)) + "…" : value
            }
        }
        let idKeys = redacted.keys.sorted().filter { key in
            guard key.hasSuffix("_id") else { return false }
            return scalarString(redacted[key]) != nil
        }
        if !idKeys.isEmpty {
            let pairs = idKeys.prefix(2).compactMap { key -> String? in
                guard let value = scalarString(redacted[key]), !value.isEmpty else { return nil }
                return "\(key)=\(value)"
            }
            if !pairs.isEmpty { return pairs.joined(separator: " · ") }
        }
        // 只有布尔/数字开关（如 recursive=true）不足以确认操作对象，不拿它冒充对象。
        let hasStringValue = redacted.values.contains { value in
            if case .string(let text) = value {
                return !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            }
            return false
        }
        return hasStringValue ? ToolView.argsSummary(redactedValue) : nil
    }

    private static func positiveID(_ value: JSONValue?) -> Int? {
        switch value {
        case .int(let number)?:
            return number > 0 ? number : nil
        case .double(let number)?:
            let rounded = Int(number)
            return rounded > 0 && Double(rounded) == number ? rounded : nil
        case .string(let text)?:
            guard let number = Int(text.trimmingCharacters(in: .whitespacesAndNewlines)), number > 0 else { return nil }
            return number
        default:
            return nil
        }
    }

    private static func scalarString(_ value: JSONValue?) -> String? {
        switch value {
        case .string(let text)?:
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? nil : trimmed
        case .int(let number)?:
            return String(number)
        case .double(let number)?:
            return String(number)
        case .bool(let flag)?:
            return flag ? "true" : "false"
        default:
            return nil
        }
    }

    private static func windowBasisText(offline: Bool, riskLevel: String?, windowSeconds: Int) -> String {
        if offline {
            return "离线补拉：\(windowSeconds) 秒窗口，自服务端创建时间起算"
        }
        let risk = (riskLevel ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if risk == "critical" {
            return "紧急审批：\(windowSeconds) 秒窗口，自收到时刻起算"
        }
        return "默认：\(windowSeconds) 秒窗口，自收到时刻起算"
    }
}

// MARK: - 提问卡片纯模型

public enum QuestionSubmitState: Equatable, Sendable {
    case idle
    case submitting
    case answered(note: String?)
    case acceptedAfterTimeout(note: String)
    case stale(message: String)
    case rejected(message: String)
    case networkFailed(message: String)

    public var message: String? {
        switch self {
        case .idle:
            return nil
        case .submitting:
            return "正在提交答案…"
        case .answered(let note):
            if let note, !note.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return note }
            return "回答已提交，等待原会话继续。"
        case .acceptedAfterTimeout(let note):
            let trimmed = note.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.isEmpty {
                return "已超时，本轮已按假设继续，仍可补交：你的回答已记录，可在原会话查看。"
            }
            return "已超时，本轮已按假设继续，仍可补交：\(trimmed)"
        case .stale(let message):
            return message
        case .rejected(let message):
            return "服务端未接受答案：\(message)"
        case .networkFailed(let message):
            return "提交失败（网络或服务异常），答案是否送达未知：\(message)。请重新同步确认。"
        }
    }

    public var blocksActions: Bool {
        if case .idle = self { return false }
        return true
    }

    public var tone: TaskCenterStatusTone {
        switch self {
        case .idle, .submitting: return .muted
        case .answered: return .success
        case .acceptedAfterTimeout: return .pending
        case .stale: return .pending
        case .rejected, .networkFailed: return .failure
        }
    }
}

public struct QuestionCardModel: Equatable, Sendable {
    public let question: PendingQuestion
    public let scopeText: String
    public let timeoutSeconds: Int?
    public let windowBasisText: String
    public let timeoutExplanation: String
    public let peerHandled: Bool
    public let peerHandledNote: String?
    public let actionable: Bool
    public let actionabilityNote: String?

    public var canSubmit: Bool { actionable && !peerHandled }

    public init(
        question: PendingQuestion,
        entry: PendingEntry? = nil,
        scopeText: String? = nil,
        isActionable: Bool? = nil,
        ownershipNote: String? = nil,
        peerHandled: Bool = false
    ) {
        self.question = question
        let scope = scopeText?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        self.scopeText = scope.isEmpty ? "范围未提供" : scope
        let timeout = question.timeoutSeconds.flatMap { $0 > 0 ? Int($0.rounded()) : nil }
        self.timeoutSeconds = timeout
        let hasCreated = TaskCenterTime.parse(question.createdAt) != nil
        if let timeout {
            let basis = hasCreated ? "自服务端创建时间起算" : "自收到时刻起算"
            self.windowBasisText = "服务端超时 \(timeout) 秒，\(basis)；超时后本轮按假设继续，仍可补交"
        } else {
            self.windowBasisText = "未设置超时：本轮会等待你的回答"
        }
        self.timeoutExplanation = "提问超时后本轮按假设继续，但仍可补交答案；补交只记录答案，不会让已继续的轮次重来。"

        let submitted = question.submitted?.trimmingCharacters(in: .whitespacesAndNewlines)
        let submittedFlag = submitted?.isEmpty == false
        let handled = peerHandled || submittedFlag
        self.peerHandled = handled
        let handledNote: String?
        if let submitted, !submitted.isEmpty {
            switch submitted.lowercased() {
            case "answered": handledNote = "该提问已在其他端回答，请勿重复提交。"
            case "skipped": handledNote = "该提问已在其他端跳过，本轮按假设继续。"
            default: handledNote = "该提问已在其他端提交（\(submitted)），请勿重复提交。"
            }
        } else if peerHandled {
            handledNote = "该提问已在其他端处理，请勿重复提交。"
        } else {
            handledNote = nil
        }
        self.peerHandledNote = handledNote

        var actionable = true
        var note: String?
        let providedNote = ownershipNote?.trimmingCharacters(in: .whitespacesAndNewlines)
        if handled {
            actionable = false
            note = handledNote
        } else if let isActionable, !isActionable {
            actionable = false
            note = (providedNote?.isEmpty == false ? providedNote : nil) ?? "提问归属尚未确认，暂不能回答。"
        } else if let entry, !entry.isActionable {
            actionable = false
            if let providedNote, !providedNote.isEmpty {
                note = providedNote
            } else if entry.ownership == .unassigned {
                note = "提问未关联会话，归属不明，暂不能回答。"
            } else if entry.ownership == .unverifiedSession {
                note = "提问所属会话尚未确认，暂不能回答。"
            } else {
                note = "提问可能已失效，请重新同步确认。"
            }
        } else if isActionable == nil && entry == nil {
            let sid = question.sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
            if sid.isEmpty {
                actionable = false
                note = (providedNote?.isEmpty == false ? providedNote : nil) ?? "会话身份未确认，暂不能回答。"
            }
        }
        self.actionable = actionable
        self.actionabilityNote = note
    }

    public func remainingSeconds(at now: Date, receivedAt: Date) -> Int? {
        guard let timeoutSeconds else { return nil }
        let start = TaskCenterTime.parse(question.createdAt) ?? receivedAt
        return max(0, timeoutSeconds - Int(now.timeIntervalSince(start)))
    }

    public func isTimedOut(at now: Date, receivedAt: Date) -> Bool {
        guard let remaining = remainingSeconds(at: now, receivedAt: receivedAt) else { return false }
        return remaining <= 0
    }

    public static func submitState(for outcome: TaskAnswerOutcome, skipped: Bool) -> QuestionSubmitState {
        switch outcome {
        case .answered:
            return .answered(note: skipped ? "已跳过，本轮按假设继续。" : "回答已提交，等待原会话继续。")
        case .acceptedAfterTimeout(let note):
            return .acceptedAfterTimeout(note: note)
        case .stale:
            return .stale(message: "该提问已处理、已超时或已在其他端处理，答案未提交。请重新同步确认。")
        case .failed(let message):
            return .networkFailed(message: message.isEmpty ? "网络或服务异常" : message)
        }
    }
}
