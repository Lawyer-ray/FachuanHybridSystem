import Foundation

// MARK: - 团队案件记忆：值模型与服务
//
// 与 Web 的「存进项目笔记 / AI 上下文」和后端 `agent/memory/notes` 同口径：
// 笔记挂在案件或合同上，同团队可见；写入只产生「判断」，人工单独确认后才算
// 案件事实。这里不联网、不落盘，只做可测试的草稿校验、发布与确认决策。

private func nonEmptyText(_ raw: String?) -> String? {
    guard let raw else { return nil }
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    return trimmed.isEmpty ? nil : trimmed
}

private func normalizedNoteContent(_ raw: String) -> String {
    raw.split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
}

// MARK: - 目标与分类

/// 团队案件笔记的落点：案件或合同（项目）。
public enum MemoryNoteTargetScope: String, CaseIterable, Codable, Sendable {
    case caseFile = "case"
    case contract

    public var displayName: String {
        switch self {
        case .caseFile: return "案件"
        case .contract: return "合同"
        }
    }
}

/// 笔记目标。`isTrusted` 必须由显式选择或服务端按会话归属确认后置为 true；
/// 从文本猜出来的 ID 一律不可信，不能用于发布。
public struct MemoryNoteTarget: Hashable, Codable, Sendable {
    public let scope: MemoryNoteTargetScope
    public let id: Int
    public let isTrusted: Bool

    public init(scope: MemoryNoteTargetScope, id: Int, isTrusted: Bool = false) {
        self.scope = scope
        self.id = id
        self.isTrusted = isTrusted
    }

    public var isValid: Bool { id > 0 && isTrusted }

    public var displayText: String {
        "\(scope.displayName) #\(id)"
    }
}

/// 一条记忆属于哪一类：当前会话临时信息 / 团队案件笔记 / 个人偏好。
/// 三者可见性和落库规则不同，不能混成一种「记忆」。
public enum MemoryNoteClassification: String, CaseIterable, Codable, Sendable, Identifiable {
    case sessionTemporary = "session_temporary"
    case teamCaseNote = "team_case_note"
    case personalPreference = "personal_preference"

    public var id: String { rawValue }

    public var displayName: String {
        switch self {
        case .sessionTemporary: return "当前会话临时信息"
        case .teamCaseNote: return "团队案件笔记"
        case .personalPreference: return "个人偏好"
        }
    }

    public var summary: String {
        switch self {
        case .sessionTemporary:
            return "只在当前会话临时使用，不保存、不对团队可见。"
        case .teamCaseNote:
            return "挂在案件或合同上，同团队所有律师可见，需要明确且可信的目标。"
        case .personalPreference:
            return "只作为你的个人偏好，不写入团队案件笔记，也不需要案件目标。"
        }
    }

    public var isTeamVisible: Bool { self == .teamCaseNote }

    public var requiresTrustedTarget: Bool { self == .teamCaseNote }

    public var isPersisted: Bool { self != .sessionTemporary }
}

/// 笔记性质。默认是未核验的推论，不能默认冒充已核验事实。
public enum MemoryNoteKind: String, CaseIterable, Codable, Sendable, Identifiable {
    case inference
    case fact
    case preference
    case procedure
    case correction

    public var id: String { rawValue }

    public var displayName: String {
        switch self {
        case .inference: return "推论 / 判断"
        case .fact: return "事实线索"
        case .preference: return "偏好"
        case .procedure: return "惯例"
        case .correction: return "纠正"
        }
    }

    public var summary: String {
        switch self {
        case .inference: return "未核验的推论，不会自动升格为已确认事实。"
        case .fact: return "材料里读到的事实线索，仍需人工单独确认为案件事实。"
        case .preference: return "工作偏好（例如文书先给结论）。"
        case .procedure: return "团队惯例或操作步骤。"
        case .correction: return "对旧结论的纠正；旧结论保留在历史里。"
        }
    }

    /// 服务端 `AgentMemory.Kind` 只接受 fact/preference/procedure/correction/playbook，
    /// 没有 `inference`。不映射直接发 `"inference"` 会被后端 400 `未知的记忆类型`。
    /// 「推论」在服务端最接近「尚未确认的事实线索」，是否成事实仍靠独立的 confirm 动作。
    public var wireKind: String {
        switch self {
        case .inference: return "fact"
        case .fact: return "fact"
        case .preference: return "preference"
        case .procedure: return "procedure"
        case .correction: return "correction"
        }
    }
}

// MARK: - 会话归属锚点

/// 已由服务端核验的会话归属：`sessionID` 可以用来锚定这条笔记的来源与目标。
/// 会话不属于当前律师时不能拿它当锚点，也不把别人的会话写成来源。
public struct MemoryNoteSessionAnchor: Equatable, Sendable {
    public let sessionID: String
    public let ownerID: String?
    public let target: MemoryNoteTarget?
    public let isOwnershipVerified: Bool

    public init(
        sessionID: String,
        ownerID: String? = nil,
        target: MemoryNoteTarget? = nil,
        isOwnershipVerified: Bool = false
    ) {
        self.sessionID = sessionID
        self.ownerID = ownerID
        self.target = target
        self.isOwnershipVerified = isOwnershipVerified
    }

    public var normalizedSessionID: String {
        sessionID.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    public func isOwned(by userID: String?) -> Bool {
        guard isOwnershipVerified,
              !normalizedSessionID.isEmpty,
              let owner = nonEmptyText(ownerID),
              let user = nonEmptyText(userID) else {
            return false
        }
        return owner == user
    }
}

// MARK: - 草稿

/// 可编辑的笔记草稿。纯值类型：内容超长只判为不满足条件，绝不截断；
/// `isConfirmedFact` 默认 false，`kind` 默认未核验推论，确认是独立动作。
public struct MemoryNoteDraft: Equatable, Sendable {
    /// 与后端 `write.NOTE_MAX_CHARS` 一致；超限由用户删减，不替用户截断。
    public static let maxContentLength = 300

    public var content: String
    /// 显式目标；团队案件笔记发布时必须可信且存在。
    public var target: MemoryNoteTarget?
    /// 来源会话；归属已核验时用来锚定归属，未核验/不属于当前律师时发布会保留草稿。
    public var sessionID: String?
    public var kind: MemoryNoteKind
    public var isConfirmedFact: Bool
    /// 推翻哪条旧笔记；旧笔记保留在历史里，不静默覆盖。
    public var supersedeID: String?
    public var classification: MemoryNoteClassification
    /// 若草稿来自一条已发布笔记（用于独立确认动作），这里是该笔记 ID。
    public var existingNoteID: String?
    /// 载入草稿时看到的旧版本标识；与当前笔记不一致说明其他设备改过。
    public var baseRevision: String?

    public init(
        content: String = "",
        target: MemoryNoteTarget? = nil,
        sessionID: String? = nil,
        kind: MemoryNoteKind = .inference,
        isConfirmedFact: Bool = false,
        supersedeID: String? = nil,
        classification: MemoryNoteClassification = .teamCaseNote,
        existingNoteID: String? = nil,
        baseRevision: String? = nil
    ) {
        self.content = content
        self.target = target
        self.sessionID = sessionID
        self.kind = kind
        self.isConfirmedFact = isConfirmedFact
        self.supersedeID = supersedeID
        self.classification = classification
        self.existingNoteID = existingNoteID
        self.baseRevision = baseRevision
    }

    public var trimmedContent: String {
        content.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// 按 Unicode 标量计字数，与服务端 Python `len(str)`（码点）同口径。
    /// 用 Swift `Character` 会把 ZWJ emoji / 国旗算成 1，本地放过而服务端 400。
    public var characterCount: Int { content.unicodeScalars.count }

    public var remainingCharacters: Int { Self.maxContentLength - characterCount }

    public var isContentEmpty: Bool { trimmedContent.isEmpty }

    public var isContentTooLong: Bool { characterCount > Self.maxContentLength }

    public var countText: String { "\(characterCount)/\(Self.maxContentLength)" }

    public var remainingText: String {
        if remainingCharacters >= 0 {
            return "剩余 \(remainingCharacters) 字"
        }
        return "超出 \(-remainingCharacters) 字"
    }

    public var hasTrustedTarget: Bool { target?.isValid == true }

    public var targetText: String { target?.displayText ?? "未选择目标" }

    public var isTeamVisible: Bool { classification.isTeamVisible }

    /// 团队可见警示只有团队案件笔记才出现。
    public func visibilityWarning(teamName: String? = nil) -> String? {
        guard classification.isTeamVisible else { return nil }
        let team = nonEmptyText(teamName).map { "「\($0)」" } ?? "同团队"
        return "\(team)所有律师在该案件/项目的会话里都会看到这条笔记——不要写不该给同事看的内容。"
    }

    /// 本地可发布条件（不含服务端的权限、冲突、跨案重复与版本检查）。
    public var publishBlockReason: String? {
        if classification == .sessionTemporary {
            return "当前会话临时信息不会保存为团队案件笔记。"
        }
        if isContentEmpty {
            return "请先填写笔记内容。"
        }
        if isContentTooLong {
            return "超出 \(-remainingCharacters) 字，请删减到 \(Self.maxContentLength) 字以内（不会自动截断）。"
        }
        if let target {
            if target.id <= 0 {
                return "案件或合同目标无效，请重新选择。"
            }
            if !target.isTrusted {
                return "当前目标未经可信归属确认，请重新选择。"
            }
        } else if classification.requiresTrustedTarget {
            return "请先明确选择可信的案件或合同目标。"
        }
        return nil
    }

    public var canPublish: Bool { publishBlockReason == nil }

    /// 独立确认事实的本地条件：只针对已发布且尚未确认的团队案件笔记。
    public var confirmBlockReason: String? {
        if classification != .teamCaseNote {
            return "只有团队案件笔记可以确认为事实。"
        }
        if isConfirmedFact {
            return "这条笔记已确认为事实。"
        }
        if nonEmptyText(existingNoteID) == nil {
            return "发布并拿到笔记 ID 后，才能单独确认为事实。"
        }
        if isContentEmpty {
            return "确认的内容不能为空。"
        }
        if isContentTooLong {
            return "超出 \(-remainingCharacters) 字，请删减到 \(Self.maxContentLength) 字以内（不会自动截断）。"
        }
        guard let target else {
            return "请先明确选择可信的案件或合同目标。"
        }
        if target.id <= 0 || !target.isTrusted {
            return "当前目标未经可信归属确认，请重新选择。"
        }
        return nil
    }

    public var canConfirmFact: Bool { confirmBlockReason == nil }

    /// 无回调时必须禁用按钮；有回调时还要草稿本身满足条件。
    public func publishDisabled(hasCallback: Bool) -> Bool {
        !hasCallback || !canPublish
    }

    public func confirmFactDisabled(hasCallback: Bool) -> Bool {
        !hasCallback || !canConfirmFact
    }
}

// MARK: - 已保存的笔记

/// 一条团队案件记忆/个人偏好笔记。缺失的来源、时间、确认人一律保持 nil，
/// 显示时明说「未提供」，绝不拿当前时间或当前用户补齐。
public struct MemoryNote: Identifiable, Equatable, Sendable {
    public let id: String
    public var content: String
    public let target: MemoryNoteTarget?
    public let classification: MemoryNoteClassification
    public var kind: MemoryNoteKind
    public var isConfirmedFact: Bool
    public var confirmedAt: String?
    public var confirmedBy: String?
    public let sourceSessionID: String?
    public var createdAt: String?
    public var revision: String?
    public let supersedesID: String?
    public var supersededByID: String?
    public var isSuperseded: Bool

    public init(
        id: String,
        content: String,
        target: MemoryNoteTarget? = nil,
        classification: MemoryNoteClassification = .teamCaseNote,
        kind: MemoryNoteKind = .inference,
        isConfirmedFact: Bool = false,
        confirmedAt: String? = nil,
        confirmedBy: String? = nil,
        sourceSessionID: String? = nil,
        createdAt: String? = nil,
        revision: String? = nil,
        supersedesID: String? = nil,
        supersededByID: String? = nil,
        isSuperseded: Bool = false
    ) {
        self.id = id
        self.content = content
        self.target = target
        self.classification = classification
        self.kind = kind
        self.isConfirmedFact = isConfirmedFact
        self.confirmedAt = confirmedAt
        self.confirmedBy = confirmedBy
        self.sourceSessionID = sourceSessionID
        self.createdAt = createdAt
        self.revision = revision
        self.supersedesID = supersedesID
        self.supersededByID = supersededByID
        self.isSuperseded = isSuperseded
    }

    public var targetText: String { target?.displayText ?? "未指定案件或合同" }

    public var sourceText: String {
        guard let source = nonEmptyText(sourceSessionID) else { return "来源未提供" }
        return "来源会话 \(source)"
    }

    public var createdAtText: String {
        nonEmptyText(createdAt) ?? "创建时间未提供"
    }

    /// 确认人与时间缺失时只如实说「未提供」，不虚构确认人或确认时间。
    public var confirmationText: String {
        guard isConfirmedFact else { return "未确认 · 只是判断" }
        switch (nonEmptyText(confirmedBy), nonEmptyText(confirmedAt)) {
        case let (by?, at?):
            return "\(by) 于 \(at) 确认"
        case let (by?, nil):
            return "\(by) 确认"
        case let (nil, at?):
            return "已确认 · \(at)"
        case (nil, nil):
            return "已确认（确认人与时间未提供）"
        }
    }
}

/// 发布成功时服务端可能带回的字段；缺省就保持 nil，不伪造时间或版本。
public struct MemoryNoteReceipt: Equatable, Sendable {
    public let id: String?
    public let createdAt: String?
    public let revision: String?

    public init(id: String? = nil, createdAt: String? = nil, revision: String? = nil) {
        self.id = id
        self.createdAt = createdAt
        self.revision = revision
    }
}

/// 独立确认动作的服务端回执；确认人/时间/新版本都是可选的。
public struct MemoryNoteConfirmation: Equatable, Sendable {
    public let confirmedBy: String?
    public let confirmedAt: String?
    public let revision: String?

    public init(confirmedBy: String? = nil, confirmedAt: String? = nil, revision: String? = nil) {
        self.confirmedBy = confirmedBy
        self.confirmedAt = confirmedAt
        self.revision = revision
    }
}

// MARK: - 保留草稿的原因

/// 发布/确认被拒时都保留原草稿，并带回一个可读原因。
public enum MemoryNoteRetainReason: String, CaseIterable, Equatable, Sendable {
    case missingTarget
    case untrustedTarget
    case anchorConflict
    case crossCaseDuplicate
    case duplicateOnSameTarget
    case permissionDenied
    case modifiedOnOtherDevice
    case emptyContent
    case contentTooLong
    case sessionOnlyNotPublishable
    case noteNotFound
    case noteAlreadySuperseded
    case alreadyConfirmed

    public var title: String {
        switch self {
        case .missingTarget: return "缺少明确目标"
        case .untrustedTarget: return "目标不可信"
        case .anchorConflict: return "锚点冲突"
        case .crossCaseDuplicate: return "同文跨案"
        case .duplicateOnSameTarget: return "内容重复"
        case .permissionDenied: return "权限不足"
        case .modifiedOnOtherDevice: return "其他设备已修改"
        case .emptyContent: return "内容为空"
        case .contentTooLong: return "内容超长"
        case .sessionOnlyNotPublishable: return "仅限当前会话"
        case .noteNotFound: return "笔记不存在"
        case .noteAlreadySuperseded: return "旧笔记已被推翻"
        case .alreadyConfirmed: return "已确认为事实"
        }
    }

    public var message: String {
        switch self {
        case .missingTarget:
            return "未明确可信的案件或合同目标，草稿已保留。"
        case .untrustedTarget:
            return "目标未经可信归属确认，草稿已保留。请重新选择目标。"
        case .anchorConflict:
            return "目标与来源会话、被推翻笔记或原笔记的锚点冲突，草稿已保留。"
        case .crossCaseDuplicate:
            return "相同内容的笔记已挂在其他案件或合同上，草稿已保留。请改写措辞后再保存。"
        case .duplicateOnSameTarget:
            return "当前目标下已有相同内容的笔记，草稿已保留。如需更正请推翻旧笔记。"
        case .permissionDenied:
            return "当前账号无权写入该案件或合同笔记，草稿已保留。"
        case .modifiedOnOtherDevice:
            return "这条笔记已在其他设备被修改，草稿已保留。请刷新后合并再提交。"
        case .emptyContent:
            return "笔记内容不能为空，草稿已保留。"
        case .contentTooLong:
            return "笔记超过 \(MemoryNoteDraft.maxContentLength) 字上限，草稿已保留。请删减到上限内（不会自动截断）。"
        case .sessionOnlyNotPublishable:
            return "这是当前会话的临时信息，不会保存为团队案件笔记，草稿已保留。"
        case .noteNotFound:
            return "找不到对应的已发布笔记，草稿已保留。"
        case .noteAlreadySuperseded:
            return "该笔记已被后来的条目推翻，只能作为历史线索，草稿已保留。"
        case .alreadyConfirmed:
            return "该笔记已确认为案件事实，草稿已保留。"
        }
    }

    /// 所有被拒原因都保留草稿，调用方不得清空编辑器。
    public var retainsDraft: Bool { true }
}

// MARK: - 结果

public enum MemoryNotePublishOutcome: Equatable, Sendable {
    case published(note: MemoryNote, superseded: MemoryNote?)
    case retained(draft: MemoryNoteDraft, reason: MemoryNoteRetainReason)

    public var publishedNote: MemoryNote? {
        if case let .published(note, _) = self { return note }
        return nil
    }

    public var supersededNote: MemoryNote? {
        if case let .published(_, superseded) = self { return superseded }
        return nil
    }

    public var retainedDraft: MemoryNoteDraft? {
        if case let .retained(draft, _) = self { return draft }
        return nil
    }

    public var retainReason: MemoryNoteRetainReason? {
        if case let .retained(_, reason) = self { return reason }
        return nil
    }
}

public enum MemoryNoteConfirmOutcome: Equatable, Sendable {
    case confirmed(MemoryNote)
    case retained(draft: MemoryNoteDraft, reason: MemoryNoteRetainReason)

    public var confirmedNote: MemoryNote? {
        if case let .confirmed(note) = self { return note }
        return nil
    }

    public var retainedDraft: MemoryNoteDraft? {
        if case let .retained(draft, _) = self { return draft }
        return nil
    }

    public var retainReason: MemoryNoteRetainReason? {
        if case let .retained(_, reason) = self { return reason }
        return nil
    }
}

// MARK: - 服务

/// 团队案件记忆的纯逻辑服务：只预填不保存；发布只创建未确认的判断；
/// 确认是独立动作；推翻旧笔记保留历史；任何拒绝都保留完整草稿与原因。
public struct MemoryNoteService: Equatable, Sendable {
    public private(set) var notes: [MemoryNote]
    public let currentUserID: String?
    public let sessions: [String: MemoryNoteSessionAnchor]
    /// 当前律师可写的案件/合同目标；nil 表示不做目标级限制（仍受 canPublish 约束）。
    public let writableTargets: Set<MemoryNoteTarget>?
    public let canPublish: Bool
    public let canConfirmFacts: Bool

    public init(
        notes: [MemoryNote] = [],
        currentUserID: String? = nil,
        sessions: [String: MemoryNoteSessionAnchor] = [:],
        writableTargets: Set<MemoryNoteTarget>? = nil,
        canPublish: Bool = true,
        canConfirmFacts: Bool = true
    ) {
        self.notes = notes
        self.currentUserID = currentUserID
        self.sessions = sessions
        self.writableTargets = writableTargets
        self.canPublish = canPublish
        self.canConfirmFacts = canConfirmFacts
    }

    /// 当前生效的团队案件笔记（不含个人偏好和已被推翻的历史）。
    public var teamNotes: [MemoryNote] {
        notes.filter { $0.classification == .teamCaseNote && !$0.isSuperseded }
    }

    /// 含被推翻旧条目的团队笔记历史。
    public var teamHistory: [MemoryNote] {
        notes.filter { $0.classification == .teamCaseNote }
    }

    public var personalPreferences: [MemoryNote] {
        notes.filter { $0.classification == .personalPreference && !$0.isSuperseded }
    }

    // MARK: 预填（不保存）

    /// 从模型回答或一段文字预填草稿：只构造值，不写入 `notes`。
    /// 超过 300 字也原样保留，由编辑器标出超限并让律师自己删减。
    public func prefill(
        from source: String,
        sessionID: String? = nil,
        classification: MemoryNoteClassification = .teamCaseNote,
        kind: MemoryNoteKind = .inference,
        supersedeID: String? = nil,
        baseRevision: String? = nil
    ) -> MemoryNoteDraft {
        let sid = nonEmptyText(sessionID)
        let ownedTarget = ownedAnchor(for: sid)?.target.flatMap { $0.isValid ? $0 : nil }
        return MemoryNoteDraft(
            content: source.trimmingCharacters(in: .whitespacesAndNewlines),
            target: ownedTarget,
            sessionID: sid,
            kind: kind,
            isConfirmedFact: false,
            supersedeID: supersedeID,
            classification: classification,
            existingNoteID: nil,
            baseRevision: baseRevision
        )
    }

    /// 从一条已发布笔记预填确认/改写草稿：复制原字段与版本，不修改服务里的笔记。
    public func prefill(editing note: MemoryNote, content: String? = nil) -> MemoryNoteDraft {
        MemoryNoteDraft(
            content: content ?? note.content,
            target: note.target,
            sessionID: note.sourceSessionID,
            kind: note.kind,
            isConfirmedFact: note.isConfirmedFact,
            supersedeID: nil,
            classification: note.classification,
            existingNoteID: note.id,
            baseRevision: note.revision
        )
    }

    // MARK: 发布

    /// 发布一条新笔记。成功只创建未确认条目；若带 `supersedeID`，旧条目标记
    /// `isSuperseded` 并留在 `notes` 里。失败返回保留的草稿与原因。
    @discardableResult
    public mutating func publish(
        _ draft: MemoryNoteDraft,
        receipt: MemoryNoteReceipt = MemoryNoteReceipt()
    ) -> MemoryNotePublishOutcome {
        if draft.classification == .sessionTemporary {
            return .retained(draft: draft, reason: .sessionOnlyNotPublishable)
        }
        if draft.isContentEmpty {
            return .retained(draft: draft, reason: .emptyContent)
        }
        if draft.isContentTooLong {
            return .retained(draft: draft, reason: .contentTooLong)
        }
        guard canPublish else {
            return .retained(draft: draft, reason: .permissionDenied)
        }

        if let target = draft.target {
            if target.id <= 0 {
                return .retained(draft: draft, reason: .missingTarget)
            }
            if !target.isTrusted {
                return .retained(draft: draft, reason: .untrustedTarget)
            }
        }

        let sessionID = nonEmptyText(draft.sessionID)
        var sessionTarget: MemoryNoteTarget?
        if let sessionID {
            guard let anchor = anchor(for: sessionID), anchor.isOwned(by: currentUserID) else {
                return .retained(draft: draft, reason: .permissionDenied)
            }
            sessionTarget = anchor.target.flatMap { $0.isValid ? $0 : nil }
        }

        var effectiveTarget = draft.target
        if let explicit = draft.target, let sessionTarget, explicit != sessionTarget {
            return .retained(draft: draft, reason: .anchorConflict)
        }
        if effectiveTarget == nil {
            effectiveTarget = sessionTarget
        }
        if draft.classification == .teamCaseNote, effectiveTarget == nil {
            return .retained(draft: draft, reason: .missingTarget)
        }
        if let target = effectiveTarget, let writableTargets, !writableTargets.contains(target) {
            return .retained(draft: draft, reason: .permissionDenied)
        }

        var supersedeIndex: Int?
        if let supersedeID = nonEmptyText(draft.supersedeID) {
            guard let index = notes.firstIndex(where: { $0.id == supersedeID }) else {
                return .retained(draft: draft, reason: .noteNotFound)
            }
            let old = notes[index]
            if old.isSuperseded {
                return .retained(draft: draft, reason: .noteAlreadySuperseded)
            }
            if old.classification != draft.classification {
                return .retained(draft: draft, reason: .anchorConflict)
            }
            if draft.classification == .teamCaseNote, old.target != effectiveTarget {
                return .retained(draft: draft, reason: .anchorConflict)
            }
            supersedeIndex = index
        }

        let normalized = normalizedNoteContent(draft.content)
        for (index, note) in notes.enumerated() {
            guard index != supersedeIndex else { continue }
            guard note.classification == draft.classification, !note.isSuperseded else { continue }
            guard normalizedNoteContent(note.content) == normalized else { continue }
            if draft.classification == .teamCaseNote, note.target != effectiveTarget {
                return .retained(draft: draft, reason: .crossCaseDuplicate)
            }
            return .retained(draft: draft, reason: .duplicateOnSameTarget)
        }

        if let index = supersedeIndex {
            let old = notes[index]
            if let oldRevision = nonEmptyText(old.revision),
               nonEmptyText(draft.baseRevision) != oldRevision {
                return .retained(draft: draft, reason: .modifiedOnOtherDevice)
            }
        }

        let newNote = MemoryNote(
            id: nonEmptyText(receipt.id) ?? UUID().uuidString,
            content: draft.trimmedContent,
            target: effectiveTarget,
            classification: draft.classification,
            kind: draft.kind,
            // 发布只是写入一条判断：确认必须走独立的 confirmFact。
            isConfirmedFact: false,
            confirmedAt: nil,
            confirmedBy: nil,
            sourceSessionID: sessionID,
            createdAt: nonEmptyText(receipt.createdAt),
            revision: nonEmptyText(receipt.revision),
            supersedesID: supersedeIndex.map { notes[$0].id },
            supersededByID: nil,
            isSuperseded: false
        )

        var updatedOld: MemoryNote?
        if let index = supersedeIndex {
            // 旧笔记不删除、不改正文，只标记被哪条新笔记推翻，保留历史线索。
            notes[index].isSuperseded = true
            notes[index].supersededByID = newNote.id
            updatedOld = notes[index]
        }
        notes.append(newNote)
        return .published(note: newNote, superseded: updatedOld)
    }

    // MARK: 确认事实（独立动作）

    /// 把一条已发布笔记升为「案件事实」，可顺手改写内容。与发布严格分离：
    /// 发布永远不会调用它；只有这里能把 `isConfirmedFact` 置为 true。
    @discardableResult
    public mutating func confirmFact(
        _ draft: MemoryNoteDraft,
        noteID: String? = nil,
        expectedRevision: String? = nil,
        confirmation: MemoryNoteConfirmation = MemoryNoteConfirmation()
    ) -> MemoryNoteConfirmOutcome {
        guard let resolvedID = nonEmptyText(noteID ?? draft.existingNoteID) else {
            return .retained(draft: draft, reason: .noteNotFound)
        }
        guard canConfirmFacts else {
            return .retained(draft: draft, reason: .permissionDenied)
        }
        guard let index = notes.firstIndex(where: { $0.id == resolvedID }) else {
            return .retained(draft: draft, reason: .noteNotFound)
        }
        let note = notes[index]
        if note.isSuperseded {
            return .retained(draft: draft, reason: .noteAlreadySuperseded)
        }
        if note.isConfirmedFact || draft.isConfirmedFact {
            return .retained(draft: draft, reason: .alreadyConfirmed)
        }
        if note.classification == .sessionTemporary {
            return .retained(draft: draft, reason: .sessionOnlyNotPublishable)
        }
        if draft.isContentEmpty {
            return .retained(draft: draft, reason: .emptyContent)
        }
        if draft.isContentTooLong {
            return .retained(draft: draft, reason: .contentTooLong)
        }
        if let target = draft.target {
            if target.id <= 0 {
                return .retained(draft: draft, reason: .missingTarget)
            }
            if !target.isTrusted {
                return .retained(draft: draft, reason: .untrustedTarget)
            }
        }
        if note.classification == .teamCaseNote {
            guard let noteTarget = note.target, noteTarget.isValid, let draftTarget = draft.target else {
                return .retained(draft: draft, reason: .missingTarget)
            }
            if draftTarget != noteTarget {
                return .retained(draft: draft, reason: .anchorConflict)
            }
        } else if let draftTarget = draft.target, let noteTarget = note.target, draftTarget != noteTarget {
            return .retained(draft: draft, reason: .anchorConflict)
        }
        if let target = note.target, let writableTargets, !writableTargets.contains(target) {
            return .retained(draft: draft, reason: .permissionDenied)
        }
        if let noteRevision = nonEmptyText(note.revision) {
            let base = nonEmptyText(expectedRevision ?? draft.baseRevision)
            if base != noteRevision {
                return .retained(draft: draft, reason: .modifiedOnOtherDevice)
            }
        }

        var updated = note
        updated.content = draft.trimmedContent
        updated.isConfirmedFact = true
        // 字段缺省就保持 nil，不用当前用户或当前时间补齐确认人/确认时间。
        updated.confirmedBy = nonEmptyText(confirmation.confirmedBy)
        updated.confirmedAt = nonEmptyText(confirmation.confirmedAt)
        updated.revision = nonEmptyText(confirmation.revision)
        notes[index] = updated
        return .confirmed(updated)
    }

    // MARK: 私有

    private func anchor(for sessionID: String) -> MemoryNoteSessionAnchor? {
        if let direct = sessions[sessionID] {
            return direct
        }
        return sessions.values.first { $0.normalizedSessionID == sessionID }
    }

    private func ownedAnchor(for sessionID: String?) -> MemoryNoteSessionAnchor? {
        guard let sessionID, let anchor = anchor(for: sessionID), anchor.isOwned(by: currentUserID) else {
            return nil
        }
        return anchor
    }
}


// MARK: - 接口回执 → 纯模型（D3 壳层接线用）

public extension MemoryNoteWire {
    /// 服务端回执映射回客户端纯模型；缺失字段保持 nil，不虚构时间/确认人。
    func makeMemoryNote(fallbackClassification: MemoryNoteClassification = .teamCaseNote) -> MemoryNote {
        // 后端 `create_note` 只给 case_id 时会顺手补上所属项目的 contract_id，
        // 案件笔记回执两者都有；必须优先认 case_id，否则会被误当成合同笔记丢回案件面板。
        let target: MemoryNoteTarget? = {
            if let caseId, caseId > 0 {
                return MemoryNoteTarget(scope: .caseFile, id: caseId, isTrusted: true)
            }
            if let contractId, contractId > 0 {
                return MemoryNoteTarget(scope: .contract, id: contractId, isTrusted: true)
            }
            return nil
        }()
        // 服务端 `scope` 只有 lawyer/team/law_firm；项目笔记同样落 scope=lawyer，
        // 靠 contract_id/case_id 锚点与跨项目个人记忆区分。没锚点的 lawyer 记忆
        // 属于个人偏好/习惯，不能叫团队案件笔记；有锚点的归案件笔记。
        let classification: MemoryNoteClassification
        if target != nil {
            classification = .teamCaseNote
        } else {
            classification = .personalPreference
        }
        let kindValue: MemoryNoteKind
        switch kind.lowercased() {
        case "fact": kindValue = .fact
        case "preference", "rule", "instruction": kindValue = .preference
        case "procedure": kindValue = .procedure
        case "correction": kindValue = .correction
        case "playbook": kindValue = .procedure
        default: kindValue = .inference
        }
        return MemoryNote(
            id: id,
            content: content,
            target: target,
            classification: classification,
            kind: kindValue,
            isConfirmedFact: !confirmedAt.isEmpty,
            confirmedAt: confirmedAt.isEmpty ? nil : confirmedAt,
            confirmedBy: confirmedBy.isEmpty ? nil : confirmedBy,
            sourceSessionID: sourceSessionId.isEmpty ? nil : sourceSessionId,
            createdAt: createdAt.isEmpty ? nil : createdAt,
            revision: nil,
            supersedesID: supersedesId.isEmpty ? nil : supersedesId,
            supersededByID: nil,
            isSuperseded: isSuperseded
        )
    }

    func makeReceipt() -> MemoryNoteReceipt {
        MemoryNoteReceipt(id: id, createdAt: createdAt.isEmpty ? nil : createdAt, revision: nil)
    }

    func makeConfirmation() -> MemoryNoteConfirmation {
        MemoryNoteConfirmation(confirmedBy: confirmedBy.isEmpty ? nil : confirmedBy,
                               confirmedAt: confirmedAt.isEmpty ? nil : confirmedAt, revision: nil)
    }
}
