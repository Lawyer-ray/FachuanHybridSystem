import Foundation

/// 成果区页签：原文 / 修订 / 草稿。
public enum WorkspaceTab: String, Codable, CaseIterable, Hashable, Sendable {
    case original
    case revision
    case draft

    public var title: String {
        switch self {
        case .original: return "原文"
        case .revision: return "修订"
        case .draft: return "草稿"
        }
    }
}

/// 一条入站引用在“哪条消息的哪一栏的 K 几”上的稳定身份。
///
/// `citeNo` 每轮从 1 重新编号、多栏可同时出现 `K1`，所以只有同时带上
/// 会话、本地稳定消息 ID 与栏位，`K1` 才只在它所属的那条消息内有效。
public struct SourceKey: Codable, Hashable, Sendable {
    public let account: AccountNamespace
    public let session: String
    /// `CopilotMessage.id`：绑定服务端 ID 也不改写，是引用的稳定锚点。
    public let stableMessageID: String
    /// 多 Agent 分栏标识（`agentKind`）；单栏消息为 nil。
    public let lane: String?
    public let citeNo: Int

    public init(
        account: AccountNamespace,
        session: String,
        stableMessageID: String,
        lane: String? = nil,
        citeNo: Int
    ) {
        self.account = account
        self.session = session
        self.stableMessageID = stableMessageID
        self.lane = lane
        self.citeNo = citeNo
    }

    public var isValid: Bool {
        citeNo > 0
            && !session.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !stableMessageID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }
}

/// 文档归属：合同或案件绑定文件夹。只由可信业务上下文提供，不从模型文本猜。
public enum WorkspaceOwnerKind: String, Codable, Hashable, Sendable {
    case contract
    case caseGroup = "case"
}

public struct WorkspaceOwner: Codable, Hashable, Sendable {
    public let kind: WorkspaceOwnerKind
    public let id: Int

    public init(kind: WorkspaceOwnerKind, id: Int) {
        self.kind = kind
        self.id = id
    }

    public var isValid: Bool { id > 0 }
}

/// 绑定文件夹下一份具体文档的稳定身份。
///
/// `baseVersion` 参与身份：原文件换了版本就是另一份基准，不能把旧修订安到新正文上。
/// `subpath` 必须是绑定根下的相对路径（见 `trustedSubpath`）。
public struct DocumentKey: Codable, Hashable, Sendable {
    public let account: AccountNamespace
    public let ownerKind: WorkspaceOwnerKind
    public let ownerID: Int
    public let subpath: String
    public let baseVersion: String?

    public init(
        account: AccountNamespace,
        ownerKind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String,
        baseVersion: String? = nil
    ) {
        self.account = account
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.subpath = subpath
        self.baseVersion = baseVersion
    }

    /// 只接受绑定文件夹根下的规范相对路径：
    /// 拒绝空白、前后空格、绝对路径、空段（`//` / 结尾 `/`）、`.`/`..` 段、反斜杠与控制字符。
    public static func trustedSubpath(_ raw: String?) -> String? {
        guard let raw else { return nil }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, trimmed == raw else { return nil }
        guard !trimmed.hasPrefix("/"), !trimmed.contains("\\"), !trimmed.contains("\0") else { return nil }
        guard !trimmed.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) else { return nil }
        for component in trimmed.split(separator: "/", omittingEmptySubsequences: false) {
            if component.isEmpty || component == "." || component == ".." { return nil }
        }
        return trimmed
    }

    public var isValid: Bool {
        ownerID > 0 && Self.trustedSubpath(subpath) == subpath
    }
}

/// 成果区里的一个目标：引用来源（消息内的 K 号）或可定位文档。
public struct WorkspaceSelection: Codable, Hashable, Sendable {
    public enum Target: Codable, Hashable, Sendable {
        case citation(SourceKey)
        case document(DocumentKey)
    }

    public var target: Target
    public var tab: WorkspaceTab

    public init(target: Target, tab: WorkspaceTab = .original) {
        self.target = target
        self.tab = tab
    }
}

/// 成果区草稿产物的身份：账号 + 会话 + 目标。
///
/// 包含会话是为了隔离：同一文档在两个会话里各有各的草稿，切会话不会串；
/// 目标用 `stableMessageID` 与 `DocumentKey`，所以绑定服务端 ID 后身份不变。
public struct DraftArtifactID: Codable, Hashable, Sendable {
    public let account: AccountNamespace
    public let session: String
    public let target: WorkspaceSelection.Target

    public init(account: AccountNamespace, session: String, target: WorkspaceSelection.Target) {
        self.account = account
        self.session = session
        self.target = target
    }
}

/// 成果区正文状态：空正文字段不等于空文本，而是“原文未随本轮保存”。
public enum WorkspaceBodyState: Equatable, Sendable {
    case loading
    case available(String)
    case missing
    case failed(String)

    /// 入站引用 `text` 为空/纯空白 → `.missing`，其余原样保留。
    public static func from(text: String?) -> WorkspaceBodyState {
        guard let text, !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return .missing
        }
        return .available(text)
    }

    public var text: String? {
        if case .available(let text) = self { return text }
        return nil
    }

    public var isMissing: Bool {
        if case .missing = self { return true }
        return false
    }
}

/// 单份成果（修订与草稿）在场的全部内容；面板关闭后仍按 `DraftArtifactID` 保留。
public struct WorkspaceDraft: Equatable, Sendable {
    public var text: String
    public var revision: UInt64

    public init(text: String = "", revision: UInt64 = 0) {
        self.text = text
        self.revision = revision
    }

    public var isEmpty: Bool { text.isEmpty }
}

public struct WorkspaceArtifact: Equatable, Sendable {
    public var body: WorkspaceBodyState
    public var draft: WorkspaceDraft
    public var revision: RewriteArgs?
    /// 最近一次停留的页签；关闭面板或换引用后回来仍落在这一页。
    public var lastTab: WorkspaceTab

    public init(
        body: WorkspaceBodyState = .missing,
        draft: WorkspaceDraft = WorkspaceDraft(),
        revision: RewriteArgs? = nil,
        lastTab: WorkspaceTab = .original
    ) {
        self.body = body
        self.draft = draft
        self.revision = revision
        self.lastTab = lastTab
    }
}

/// 引用点击后的去向：只有可信 owner+subpath 且归属一致才开 `DocumentKey`，
/// 法条/裁判文书/缺归属/子路径不可信一律降级为文字摘录。
public enum WorkspaceRoute: Equatable, Sendable {
    public enum ExcerptReason: String, Equatable, Sendable {
        case statute
        case judgment
        case unsupportedKind
        case missingOwner
        case invalidSubpath
        case ownerMismatch
    }

    public struct TextExcerpt: Equatable, Sendable {
        public let title: String
        public let location: String
        public let body: WorkspaceBodyState
        public let reason: ExcerptReason

        public init(title: String, location: String, body: WorkspaceBodyState, reason: ExcerptReason) {
            self.title = title
            self.location = location
            self.body = body
            self.reason = reason
        }
    }

    case document(DocumentKey)
    case textExcerpt(TextExcerpt)

    /// - Parameters:
    ///   - citation: 入站引用（`kind`/`refId` 是它声称的归属）。
    ///   - trustedOwner: 来自会话业务上下文/已授权目录的可信归属；缺或非法就降级。
    ///   - subpath: 来自可信目录条目的相对路径；不取自引用 `name`。
    ///   - baseVersion: 原文件版本（如 `modifiedAt`），未提供为 nil。
    public static func resolve(
        account: AccountNamespace,
        citation: Citation,
        trustedOwner: WorkspaceOwner? = nil,
        subpath: String? = nil,
        baseVersion: String? = nil
    ) -> WorkspaceRoute {
        let kind = citation.kind
        let title = citation.name.trimmingCharacters(in: .whitespacesAndNewlines)
        let displayTitle = title.isEmpty ? CitationView.kindLabel(kind: kind) : title
        let location = CitationView.locationNote(page: citation.page, clause: citation.clause, kind: kind)
        let body = WorkspaceBodyState.from(text: citation.text)

        func excerpt(_ reason: ExcerptReason) -> WorkspaceRoute {
            .textExcerpt(TextExcerpt(title: displayTitle, location: location, body: body, reason: reason))
        }

        // 法条/裁判文书永远只给文字摘录，即使调用方误传了 owner+subpath。
        if kind == "statute" { return excerpt(.statute) }
        if kind == "judgment" { return excerpt(.judgment) }

        guard kind == "case" || kind == "contract" || kind == "file" else {
            return excerpt(.unsupportedKind)
        }
        guard let trustedOwner, trustedOwner.isValid else { return excerpt(.missingOwner) }

        // 引用自己声称的归属（case/contract + ref_id）必须与可信 owner 完全一致。
        if kind == "case" || kind == "contract" {
            guard let refId = citation.refId, refId > 0 else { return excerpt(.missingOwner) }
            let claimedKind: WorkspaceOwnerKind = kind == "case" ? .caseGroup : .contract
            guard claimedKind == trustedOwner.kind, refId == trustedOwner.id else {
                return excerpt(.ownerMismatch)
            }
        }
        guard let trustedSubpath = DocumentKey.trustedSubpath(subpath) else {
            return excerpt(.invalidSubpath)
        }
        return .document(DocumentKey(
            account: account,
            ownerKind: trustedOwner.kind,
            ownerID: trustedOwner.id,
            subpath: trustedSubpath,
            baseVersion: baseVersion
        ))
    }
}

/// 单窗口“同一个可返回的成果区”的纯状态模型。
///
/// 约束：
/// - 无选中时不占位：`selection == nil`，所有“当前”访问器为 nil，页签/编辑操作不生效；
/// - 同一引用重复打开幂等：不改页签、不丢草稿与修订；
/// - 换引用/关面板不删稿：旧目标内容按 `DraftArtifactID` 留在模型里，返回时恢复；
/// - 切会话隔离：`switchSession` 清空当前选择，旧会话产物与 serverID 映射按会话保留但不可跨会话读取；
/// - `bindServerID` 只补 serverID → 本地稳定消息 ID 映射，不改写 `SourceKey`。
public struct WindowWorkspaceState: Equatable, Sendable {
    public let account: AccountNamespace
    public private(set) var session: String
    public private(set) var selection: WorkspaceSelection?

    private var artifacts: [DraftArtifactID: WorkspaceArtifact] = [:]
    /// 会话 → (server messageId → 本地稳定消息 ID)。切会话不丢，但不跨会话共享。
    private var serverBindings: [String: [Int: String]] = [:]

    public init(account: AccountNamespace, session: String) {
        self.account = account
        self.session = session
    }

    // MARK: - 当前展示

    public var isOpen: Bool { selection != nil }
    public var currentTarget: WorkspaceSelection.Target? { selection?.target }
    public var currentTab: WorkspaceTab? { selection?.tab }

    public func artifactID(for target: WorkspaceSelection.Target) -> DraftArtifactID {
        DraftArtifactID(account: account, session: session, target: target)
    }

    public func artifact(for target: WorkspaceSelection.Target) -> WorkspaceArtifact? {
        artifacts[artifactID(for: target)]
    }

    public var currentArtifactID: DraftArtifactID? {
        selection.map { artifactID(for: $0.target) }
    }

    public var currentArtifact: WorkspaceArtifact? {
        currentArtifactID.flatMap { artifacts[$0] }
    }

    public var currentBody: WorkspaceBodyState? { currentArtifact?.body }
    public var currentDraft: WorkspaceDraft? { currentArtifact?.draft }
    public var currentRevision: RewriteArgs? { currentArtifact?.revision }

    // MARK: - 打开与切换

    /// 打开一条入站引用（只按 `SourceKey` 定位；正文状态缺省为 `.missing`）。
    /// 跨账号、跨会话、`citeNo <= 0` 或空消息 ID 的 key 一律拒绝。
    @discardableResult
    public mutating func openCitation(_ key: SourceKey) -> Bool {
        guard accepts(key) else { return false }
        activate(.citation(key), newBody: .missing)
        return true
    }

    /// 带引用载荷打开：先过 `WorkspaceRoute`，可定位文档就开文档，否则开本条消息的文字摘录。
    /// `citation.citeNo` 必须与 `key.citeNo` 一致，避免把别的 K 号正文挂到这条角标上。
    @discardableResult
    public mutating func openCitation(
        _ key: SourceKey,
        citation: Citation,
        trustedOwner: WorkspaceOwner? = nil,
        subpath: String? = nil,
        baseVersion: String? = nil
    ) -> Bool {
        guard accepts(key), citation.citeNo == key.citeNo else { return false }
        let route = WorkspaceRoute.resolve(
            account: account,
            citation: citation,
            trustedOwner: trustedOwner,
            subpath: subpath,
            baseVersion: baseVersion
        )
        switch route {
        case .document(let document):
            return openDocument(document)
        case .textExcerpt(let excerpt):
            activate(.citation(key), newBody: excerpt.body, replacingBody: true)
            return true
        }
    }

    /// 打开一个已确认归属与子路径的文档。新文档先标 `.loading`，已有文档保留已加载正文。
    @discardableResult
    public mutating func openDocument(_ key: DocumentKey) -> Bool {
        guard key.account == account, key.isValid else { return false }
        activate(.document(key), newBody: .loading)
        return true
    }

    @discardableResult
    public mutating func selectTab(_ tab: WorkspaceTab) -> Bool {
        guard let selection else { return false }
        let id = artifactID(for: selection.target)
        var artifact = artifacts[id] ?? WorkspaceArtifact()
        artifact.lastTab = tab
        artifacts[id] = artifact
        self.selection = WorkspaceSelection(target: selection.target, tab: tab)
        return true
    }

    /// 关面板只清当前选择，不删任何草稿、修订或正文状态。
    public mutating func close() {
        selection = nil
    }

    /// 切会话清空当前选择；旧会话产物保留在各自 `DraftArtifactID` 下，新会话读不到。
    public mutating func switchSession(_ sessionID: String) {
        guard sessionID != session else { return }
        session = sessionID
        selection = nil
    }

    // MARK: - 稿件与修订

    /// 写入当前目标的草稿正文；无选中时不建占位、不生效。
    @discardableResult
    public mutating func editDraft(_ text: String) -> Bool {
        guard let selection else { return false }
        let id = artifactID(for: selection.target)
        var artifact = artifacts[id] ?? WorkspaceArtifact()
        guard artifact.draft.text != text else { return true }
        artifact.draft.text = text
        artifact.draft.revision &+= 1
        artifacts[id] = artifact
        return true
    }

    /// 为当前目标设置（或清除）修订；不覆盖草稿。
    @discardableResult
    public mutating func setRevision(_ revision: RewriteArgs?) -> Bool {
        guard let selection else { return false }
        let id = artifactID(for: selection.target)
        var artifact = artifacts[id] ?? WorkspaceArtifact()
        artifact.revision = revision
        artifacts[id] = artifact
        return true
    }

    /// 更新当前目标的正文状态（例如文档加载完成/失败）。
    @discardableResult
    public mutating func setBodyState(_ state: WorkspaceBodyState) -> Bool {
        guard let selection else { return false }
        let id = artifactID(for: selection.target)
        var artifact = artifacts[id] ?? WorkspaceArtifact()
        artifact.body = state
        artifacts[id] = artifact
        return true
    }

    // MARK: - 消息 ID 绑定

    /// 服务端回执拿到 `messageId` 后，把它映射到本地稳定消息 ID；不修改已打开的引用身份。
    /// 同 serverID 已映射到别的本地 ID 时拒绝覆盖，保留先到的本地稳定映射。
    @discardableResult
    public mutating func bindServerID(_ serverID: Int, to stableMessageID: String) -> Bool {
        guard serverID > 0,
              !session.isEmpty,
              !stableMessageID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return false
        }
        var bindings = serverBindings[session] ?? [:]
        if let existing = bindings[serverID] {
            return existing == stableMessageID
        }
        bindings[serverID] = stableMessageID
        serverBindings[session] = bindings
        return true
    }

    /// 当前会话内 serverID 对应的本地稳定消息 ID。
    public func stableMessageID(forServerID serverID: Int) -> String? {
        serverBindings[session]?[serverID]
    }

    /// 用当前会话已绑定的 serverID 还原同一条消息的引用 key（K1 仍只落在这条消息上）。
    public func sourceKey(forServerID serverID: Int, lane: String? = nil, citeNo: Int) -> SourceKey? {
        guard let stable = serverBindings[session]?[serverID] else { return nil }
        let key = SourceKey(
            account: account,
            session: session,
            stableMessageID: stable,
            lane: lane,
            citeNo: citeNo
        )
        return key.isValid ? key : nil
    }

    // MARK: - Private

    private func accepts(_ key: SourceKey) -> Bool {
        key.account == account && key.session == session && key.isValid
    }

    private mutating func activate(
        _ target: WorkspaceSelection.Target,
        newBody: WorkspaceBodyState,
        replacingBody: Bool = false
    ) {
        let id = artifactID(for: target)
        var artifact = artifacts[id] ?? WorkspaceArtifact(body: newBody)
        if replacingBody { artifact.body = newBody }
        artifacts[id] = artifact
        // 同目标重复打开：保留当前页签（与 artifact.lastTab 一致）及全部稿件。
        guard selection?.target != target else { return }
        selection = WorkspaceSelection(target: target, tab: artifact.lastTab)
    }
}
