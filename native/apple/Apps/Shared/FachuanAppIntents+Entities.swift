import AppIntents
import Foundation
import FachuanKit

// MARK: - 同源隐私锁门禁与纯模型

/// AppIntents / AppleScript 业务入口的统一错误。`needsUnlock` 文案与主窗隐私锁同源：
/// 隐私锁（系统锁屏 / 生物识别锁 / 切后台遮罩）或未登录时，实体查询与动作一律返回该错误。
enum FachuanEcosystemError: Error, LocalizedError, Equatable, Sendable {
    case needsUnlock
    case invalidInput(String)
    case unavailable(String)
    case failed(String)

    var errorDescription: String? {
        switch self {
        case .needsUnlock: return "法穿已锁定，请先在 App 内解锁后再试。"
        case .invalidInput(let message): return message
        case .unavailable(let message): return message
        case .failed(let message): return message
        }
    }
}

/// 解锁态缓存里的最小案件/项目记录（只携带编号与标题，不含正文或当事人信息）。
struct FachuanCaseRecord: Equatable, Hashable, Sendable {
    let caseId: Int
    let title: String
}

struct FachuanContractRecord: Equatable, Hashable, Sendable {
    let contractId: Int
    let title: String
}

/// 待办三桶计数：待审批（已验证归属的审批/提问）、未读一张网（收件箱未读）、待认领款票（收款+发票）。
struct FachuanTriageCounts: Equatable, Sendable {
    let pendingApprovals: Int
    let inboxUnread: Int
    let financePending: Int

    static let zero = FachuanTriageCounts()

    init(pendingApprovals: Int = 0, inboxUnread: Int = 0, financePending: Int = 0) {
        self.pendingApprovals = max(0, pendingApprovals)
        self.inboxUnread = max(0, inboxUnread)
        self.financePending = max(0, financePending)
    }

    var total: Int { pendingApprovals + inboxUnread + financePending }

    var summary: String {
        "待审批 \(pendingApprovals)，未读一张网 \(inboxUnread)，待认领款票 \(financePending)"
    }
}

/// AppIntents 一次调用看到的「解锁态快照」。
/// `isLocked == true` 时对外可见集合恒为空（`visibleCases` / `visibleContracts` / `visibleTriage`），
/// 查询入口同时抛 `FachuanEcosystemError.needsUnlock`，绝不回传任何标题或计数。
struct FachuanEcosystemSnapshot: Equatable, Sendable {
    var isLocked: Bool
    var cases: [FachuanCaseRecord]
    var contracts: [FachuanContractRecord]
    var triage: FachuanTriageCounts

    static let locked = FachuanEcosystemSnapshot(isLocked: true, cases: [], contracts: [], triage: .zero)

    var visibleCases: [FachuanCaseRecord] { isLocked ? [] : cases }
    var visibleContracts: [FachuanContractRecord] { isLocked ? [] : contracts }
    var visibleTriage: FachuanTriageCounts { isLocked ? .zero : triage }

    /// 同源门禁：锁定时查询入口必须抛出 `needsUnlock`（系统据此提示用户回 App 解锁）。
    func requireUnlocked() throws {
        guard !isLocked else { throw FachuanEcosystemError.needsUnlock }
    }
}

extension FachuanEcosystemSnapshot {
    var caseEntities: [CaseAppEntity] {
        visibleCases.map(CaseAppEntity.init(record:))
    }

    var contractEntities: [ContractAppEntity] {
        visibleContracts.map(ContractAppEntity.init(record:))
    }

    /// 空查询返回全部候选（`suggestedEntities` 同口径）；否则按标题 / 编号不区分大小写匹配。
    func caseEntities(matching query: String) -> [CaseAppEntity] {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return caseEntities }
        return caseEntities.filter { entity in
            entity.title.localizedCaseInsensitiveContains(trimmed)
                || entity.id.localizedCaseInsensitiveContains(trimmed)
                || (entity.caseId.map { String($0) == trimmed } ?? false)
        }
    }

    func contractEntities(matching query: String) -> [ContractAppEntity] {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return contractEntities }
        return contractEntities.filter { entity in
            entity.title.localizedCaseInsensitiveContains(trimmed)
                || entity.id.localizedCaseInsensitiveContains(trimmed)
                || (entity.contractId.map { String($0) == trimmed } ?? false)
        }
    }
}

/// 从本机解锁态缓存（归属选项 ScopeOption + 最近会话 / 加密缓存会话）生成实体目录的纯函数。
enum FachuanEntityCatalog {
    static let maxEntities = 30

    static func cases(from options: [ScopeOption], sessions: [AgentSession], limit: Int = maxEntities) -> [FachuanCaseRecord] {
        guard limit > 0 else { return [] }
        var seen = Set<Int>()
        var records: [FachuanCaseRecord] = []
        func append(caseId: Int, name: String) {
            guard caseId > 0, records.count < limit, seen.insert(caseId).inserted else { return }
            let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
            records.append(FachuanCaseRecord(caseId: caseId, title: trimmed.isEmpty ? "案件 #\(caseId)" : trimmed))
        }
        for option in options where option.kind == "case" {
            if let id = numericId(option.id) { append(caseId: id, name: option.name) }
        }
        for session in SessionFilter.sortedByUpdatedAtDesc(sessions) where session.origin == "case" {
            guard let id = session.caseId else { continue }
            append(caseId: id, name: session.scopeName ?? session.title)
        }
        return records
    }

    static func contracts(from options: [ScopeOption], sessions: [AgentSession], limit: Int = maxEntities) -> [FachuanContractRecord] {
        guard limit > 0 else { return [] }
        var seen = Set<Int>()
        var records: [FachuanContractRecord] = []
        func append(contractId: Int, name: String) {
            guard contractId > 0, records.count < limit, seen.insert(contractId).inserted else { return }
            let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
            records.append(FachuanContractRecord(contractId: contractId, title: trimmed.isEmpty ? "项目 #\(contractId)" : trimmed))
        }
        for option in options where option.kind == "contract" {
            if let id = option.contractId ?? numericId(option.id) { append(contractId: id, name: option.name) }
        }
        for session in SessionFilter.sortedByUpdatedAtDesc(sessions) where session.origin == "contract" {
            guard let id = session.contractId else { continue }
            append(contractId: id, name: session.scopeName ?? session.title)
        }
        return records
    }

    private static func numericId(_ raw: String) -> Int? {
        let suffix = raw.split(separator: ":").last.map(String.init) ?? raw
        return Int(suffix)
    }
}

extension FachuanEcosystemSnapshot {
    /// 生产读取：仅当已登录、已装配账号且 `isPrivacyShielded == false` 时读取；
    /// 内存会话为空时回退本机加密缓存（`EncryptedSQLiteCacheStore`，隐私锁激活时其密钥已被驱逐）。
    @MainActor
    static func live() async -> FachuanEcosystemSnapshot {
        guard let model = OpenEventBridge.shared.currentModel else { return .locked }
        guard model.user != nil, model.monitorAccountID != nil, !model.isPrivacyShielded else { return .locked }
        var sessions = model.store?.sessions ?? []
        if sessions.isEmpty, let account = model.currentAccount,
           let cached = await model.cacheStore.loadSessions(for: account) {
            sessions = cached
        }
        return make(from: model, sessions: sessions)
    }

    /// 同步读取当前壳层状态（AppleScript 履约入口使用同一口径）。
    @MainActor
    static func make(from model: AppModel, sessions: [AgentSession]? = nil) -> FachuanEcosystemSnapshot {
        guard model.user != nil, model.monitorAccountID != nil, !model.isPrivacyShielded else { return .locked }
        let options = model.store?.scopeOptions ?? []
        let resolvedSessions = sessions ?? model.store?.sessions ?? []
        let counts = model.menuBarStore?.counts ?? MenuBarWorkbenchCounts()
        let pendingApprovals = model.taskMonitor?.pending.entries.values.filter(\.isActionable).count ?? 0
        return FachuanEcosystemSnapshot(
            isLocked: false,
            cases: FachuanEntityCatalog.cases(from: options, sessions: resolvedSessions),
            contracts: FachuanEntityCatalog.contracts(from: options, sessions: resolvedSessions),
            triage: FachuanTriageCounts(
                pendingApprovals: pendingApprovals,
                inboxUnread: counts.inboxUnread,
                financePending: counts.financePending
            )
        )
    }
}

// MARK: - AppEntity（案件 / 项目）

/// 案件实体：id 采用稳定 `"case:<caseId>"`，供快捷指令 / Siri 以字符串检索与选择。
struct CaseAppEntity: AppEntity, Equatable, Hashable, Sendable {
    static var typeDisplayRepresentation: TypeDisplayRepresentation { TypeDisplayRepresentation(name: "案件") }
    static var defaultQuery: CaseEntityQuery { CaseEntityQuery() }

    let id: String
    let title: String
    let caseId: Int?

    init(id: String, title: String, caseId: Int?) {
        self.id = id
        self.title = title
        self.caseId = caseId
    }

    init(record: FachuanCaseRecord) {
        self.id = "case:\(record.caseId)"
        self.title = record.title
        self.caseId = record.caseId
    }

    var displayRepresentation: DisplayRepresentation {
        if let caseId {
            return DisplayRepresentation(
                title: LocalizedStringResource("\(title)"),
                subtitle: LocalizedStringResource("案件 #\(caseId)")
            )
        }
        return DisplayRepresentation(title: LocalizedStringResource("\(title)"))
    }
}

struct ContractAppEntity: AppEntity, Equatable, Hashable, Sendable {
    static var typeDisplayRepresentation: TypeDisplayRepresentation { TypeDisplayRepresentation(name: "项目") }
    static var defaultQuery: ContractEntityQuery { ContractEntityQuery() }

    let id: String
    let title: String
    let contractId: Int?

    init(id: String, title: String, contractId: Int?) {
        self.id = id
        self.title = title
        self.contractId = contractId
    }

    init(record: FachuanContractRecord) {
        self.id = "contract:\(record.contractId)"
        self.title = record.title
        self.contractId = record.contractId
    }

    var displayRepresentation: DisplayRepresentation {
        if let contractId {
            return DisplayRepresentation(
                title: LocalizedStringResource("\(title)"),
                subtitle: LocalizedStringResource("项目 #\(contractId)")
            )
        }
        return DisplayRepresentation(title: LocalizedStringResource("\(title)"))
    }
}

/// 案件实体检索：从本机解锁态缓存读取；隐私锁激活时 `entities(matching:)` / `entities(for:)` /
/// `suggestedEntities()` 一律抛 `needsUnlock`（且快照可见集合恒为空）。
struct CaseEntityQuery: EntityStringQuery {
    func entities(for identifiers: [CaseAppEntity.ID]) async throws -> [CaseAppEntity] {
        let snapshot = await FachuanIntentRuntime.snapshot()
        try snapshot.requireUnlocked()
        return snapshot.caseEntities.filter { entity in
            identifiers.contains(entity.id) || (entity.caseId.map { identifiers.contains(String($0)) } ?? false)
        }
    }

    func entities(matching string: String) async throws -> [CaseAppEntity] {
        let snapshot = await FachuanIntentRuntime.snapshot()
        try snapshot.requireUnlocked()
        return snapshot.caseEntities(matching: string)
    }

    func suggestedEntities() async throws -> [CaseAppEntity] {
        let snapshot = await FachuanIntentRuntime.snapshot()
        try snapshot.requireUnlocked()
        return snapshot.caseEntities
    }
}

struct ContractEntityQuery: EntityStringQuery {
    func entities(for identifiers: [ContractAppEntity.ID]) async throws -> [ContractAppEntity] {
        let snapshot = await FachuanIntentRuntime.snapshot()
        try snapshot.requireUnlocked()
        return snapshot.contractEntities.filter { entity in
            identifiers.contains(entity.id)
                || (entity.contractId.map { identifiers.contains(String($0)) } ?? false)
        }
    }

    func entities(matching string: String) async throws -> [ContractAppEntity] {
        let snapshot = await FachuanIntentRuntime.snapshot()
        try snapshot.requireUnlocked()
        return snapshot.contractEntities(matching: string)
    }

    func suggestedEntities() async throws -> [ContractAppEntity] {
        let snapshot = await FachuanIntentRuntime.snapshot()
        try snapshot.requireUnlocked()
        return snapshot.contractEntities
    }
}

// MARK: - 运行时桥（默认直连壳层 AppModel；测试可注入）

/// AppIntents / AppleScript 的解锁态与业务出口。
/// 默认实现直接读取 `OpenEventBridge.shared.currentModel` 的真实状态；无 AppModel /
/// 未登录 / 隐私锁激活时 fail-closed（`.locked` / `needsUnlock`）。
@MainActor
enum FachuanIntentRuntime {
    typealias SnapshotProvider = @MainActor () async -> FachuanEcosystemSnapshot
    typealias CourtSMSSubmitter = @MainActor (
        _ smsText: String,
        _ tailDigits: String?
    ) async -> Result<String, FachuanEcosystemError>
    typealias MemoryNoteWriter = @MainActor (
        _ targetCase: CaseAppEntity,
        _ content: String
    ) async -> Result<String, FachuanEcosystemError>

    static var snapshotProvider: SnapshotProvider = { await FachuanEcosystemSnapshot.live() }
    static var courtSMSSubmitter: CourtSMSSubmitter = { smsText, tailDigits in
        await FachuanIntentRuntime.defaultCourtSMSSubmitter(smsText, tailDigits)
    }
    static var memoryNoteWriter: MemoryNoteWriter = { targetCase, content in
        await FachuanIntentRuntime.defaultMemoryNoteWriter(targetCase, content)
    }

    static func snapshot() async -> FachuanEcosystemSnapshot {
        await snapshotProvider()
    }

    /// 仅单测：恢复默认注入（不保留任何测试替身）。
    static func resetForTesting() {
        snapshotProvider = { await FachuanEcosystemSnapshot.live() }
        courtSMSSubmitter = { smsText, tailDigits in
            await FachuanIntentRuntime.defaultCourtSMSSubmitter(smsText, tailDigits)
        }
        memoryNoteWriter = { targetCase, content in
            await FachuanIntentRuntime.defaultMemoryNoteWriter(targetCase, content)
        }
    }

    static func defaultCourtSMSSubmitter(
        _ smsText: String,
        _ tailDigits: String?
    ) async -> Result<String, FachuanEcosystemError> {
        guard let model = OpenEventBridge.shared.currentModel else {
            return .failure(.unavailable("法院短信代收通道尚未就绪，请先打开法穿并保持登录。"))
        }
        guard model.user != nil, model.monitorAccountID != nil, !model.isPrivacyShielded else {
            return .failure(.needsUnlock)
        }
        guard let store = model.menuBarStore else {
            return .failure(.unavailable("法院短信代收通道尚未就绪，请先打开法穿并保持登录。"))
        }
        let normalized = CourtSmsClipboardDetector.normalizeTailDigits(tailDigits ?? "")
        let ok = await store.submitCourtSms(content: smsText, digits: normalized.isEmpty ? nil : normalized)
        if ok {
            let info = store.lastInfo?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return .success(info.isEmpty ? "已转发法院短信，法穿正在代收。" : info)
        }
        let error = store.lastError?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return .failure(.failed(error.isEmpty ? "法院短信提交失败，请打开法穿查看。" : error))
    }

    static func defaultMemoryNoteWriter(
        _ targetCase: CaseAppEntity,
        _ content: String
    ) async -> Result<String, FachuanEcosystemError> {
        guard let model = OpenEventBridge.shared.currentModel else {
            return .failure(.unavailable("法穿尚未就绪，请先打开法穿并保持登录。"))
        }
        guard model.user != nil, model.monitorAccountID != nil, !model.isPrivacyShielded else {
            return .failure(.needsUnlock)
        }
        guard let caseId = targetCase.caseId, caseId > 0 else {
            return .failure(.invalidInput("请选择有效的案件。"))
        }
        guard let api = model.memoryNoteAPI else {
            return .failure(.unavailable("案件记忆服务尚未就绪，请先打开法穿并保持登录。"))
        }
        let request = ProjectNoteRequest(
            content: content,
            contractId: nil,
            caseId: caseId,
            sessionId: nil,
            kind: MemoryNoteKind.inference.wireKind,
            supersedeId: nil
        )
        do {
            _ = try await api.writeProjectNote(request)
            return .success("已记入案件 #\(caseId) 的待确认办案线索。")
        } catch {
            let reason = MemoryNoteHTTPFailure.retainReason(for: error)
            return .failure(.failed("办案线索未记入：\(reason.title)。"))
        }
    }
}

/// 三个新增 Intent 的共用执行层：同源隐私锁门禁 → 参数校验 → 注入出口。
@MainActor
enum FachuanIntentActions {
    static func submitCourtSMS(smsText: String, tailDigits: String?) async throws -> String {
        let snapshot = await FachuanIntentRuntime.snapshot()
        try snapshot.requireUnlocked()
        let trimmed = smsText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw FachuanEcosystemError.invalidInput("法院短信正文不能为空。")
        }
        guard CourtSmsClipboardDetector.looksLikeCourtSms(trimmed) else {
            throw FachuanEcosystemError.invalidInput("这条短信缺少法院送达特征（如人民法院 / 12368 / zxfw）。")
        }
        let digits = tailDigits?.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalized = digits?.isEmpty == true ? nil : digits
        return try await FachuanIntentRuntime.courtSMSSubmitter(trimmed, normalized).get()
    }

    static func createCaseMemoryNote(targetCase: CaseAppEntity, content: String) async throws -> String {
        let snapshot = await FachuanIntentRuntime.snapshot()
        try snapshot.requireUnlocked()
        guard let caseId = targetCase.caseId, caseId > 0 else {
            throw FachuanEcosystemError.invalidInput("请选择有效的案件。")
        }
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            throw FachuanEcosystemError.invalidInput("办案线索内容不能为空。")
        }
        guard trimmed.unicodeScalars.count <= MemoryNoteDraft.maxContentLength else {
            throw FachuanEcosystemError.invalidInput("办案线索超出 \(MemoryNoteDraft.maxContentLength) 字，请删减后再记。")
        }
        return try await FachuanIntentRuntime.memoryNoteWriter(targetCase, trimmed).get()
    }

    static func pendingTriageCounts() async throws -> FachuanTriageCounts {
        let snapshot = await FachuanIntentRuntime.snapshot()
        try snapshot.requireUnlocked()
        return snapshot.triage
    }
}
