import Foundation
import Observation

/// 法穿 Bot 的会话状态机（Swift Observation）。
@MainActor
@Observable
public final class CopilotStore {
    public private(set) var sessions: [AgentSession] = []
    public var currentSessionId: String? { selection.key.sessionID }
    let drafts: DraftBook
    private var sessionsRequest = UUID()
    private var searchRequest = UUID()
    private var folderRequests: [String: UUID] = [:]
    private var creating: Set<DraftKey> = []
    private var deleting: Set<String> = []
    private var pendingSubmissions: [UUID: Task<Void, Never>] = [:]
    let runs = RunRegistry()
    private(set) var runtime: SessionRuntime
    var latestTurn: UUID? { runtime.turn?.id }
    var activeRunToken: UUID? { isStreaming ? latestTurn : nil }
    public var canSteer: Bool {
        isStreaming && runtime.turn?.submitted == true && runtime.turn?.supportsSteering == true
    }
    public var isCreatingSession: Bool { creating.contains(selection.key) || runtime.turn?.phase == .creating }
    public var messages: [CopilotMessage] {
        get { runtime.messages }
        set { runtime.messages = newValue }
    }
    public var approvals: [PendingApproval] {
        get { runtime.approvals }
        set { runtime.approvals = newValue }
    }
    public var questions: [PendingQuestion] {
        get { runtime.questions }
        set { runtime.questions = newValue }
    }
    public var isStreaming: Bool { runtime.turn?.isStreaming == true }
    /// 当前账号在飞的并发会话 ID（不含空白未建会话），供侧栏「运行中」筛选与状态指示。
    public var activeStreamingSessionIDs: Set<String> { runs.activeSessionIDs }
    /// 是否仍有任一会话处于活跃流式/上传/停止中，供 `TaskMonitor` 保持活跃轮询节奏。
    public var hasActiveRuns: Bool { runs.activeCount > 0 }
    public var isLoadingHistory = false
    public var errorMessage: String? {
        get { runtime.errorMessage }
        set { runtime.errorMessage = newValue }
    }
    public var backends: [BackendOption] = []
    public var selectedBackend: String?
    public var selectedModel: String?
    /// 思考强度（off/low/high/xhigh/max；空串 = 不指定，走后端默认）。
    public var selectedThinkingLevel: String = ""
    /// 侧栏显示当前真实归属；选择新范围会切到新的本地草稿，不重绑旧会话。
    public var selectedScope: SessionScope { currentScope ?? .chat }
    /// 新建会话归属候选（项目=合同 / 子项目=案件）。
    public var scopeOptions: [ScopeOption] = []
    /// 上下文水位（done 事件或 stats 回填）。
    public var contextUsage: ContextUsage {
        get { runtime.contextUsage }
        set { runtime.contextUsage = newValue }
    }
    public var isCompacting = false
    /// 已排队（插话 / 追问）的原文（流式中有效；撤回后清空）。
    public var queuedSteers: [String] {
        get { runtime.queuedSteers }
        set { runtime.queuedSteers = newValue }
    }
    /// 当前轮 SSE 的帧号游标（`id:` 行；断线回放 `events/replay?last_event_id=` 用）。
    public var lastEventId: Int { runtime.turn?.lastEventID ?? 0 }
    /// 正在等待插话/追问回执（防重入）。
    public var isSteering: Bool = false

    public var turnOutputTokens: Int { runtime.turn?.outputTokens ?? 0 }
    public var turnInputTokens: Int { runtime.turn?.inputTokens ?? 0 }
    public var turnCacheReadTokens: Int { runtime.turn?.cacheReadTokens ?? 0 }
    public var turnCacheWriteTokens: Int { runtime.turn?.cacheWriteTokens ?? 0 }

    /// 该会话「后台还有什么在跑」（refreshBackground 回填）。
    public private(set) var background: BackgroundOut?
    /// 正在往前翻历史（防重入）。
    public private(set) var isLoadingOlder = false
    /// 历史已翻到头（最近一页或更早一页不足 200 条）。
    public var noMoreHistory: Bool { runtime.noMoreHistory }
    /// error 帧错误码 / 作用域 / 可操作参数（`error.code` / `error.scope` / `error.detail`）。
    public var lastErrorCode: String? { runtime.lastErrorCode }
    public var lastErrorScope: String? { runtime.lastErrorScope }
    public var lastErrorDetail: [String: JSONValue]? { runtime.lastErrorDetail }
    /// 技能列表（loadSkills 回填）。
    public var skills: [SkillOut] = []
    /// 专业 Bot 清单（loadBots 回填）。
    public var bots: [AgentBotSummary] = []
    /// 微信来件最近记录（loadWeChatIntake 回填）。
    public var wechatIntakeRecords: [WeChatIntakeRecord] = []
    /// 微信来件服务端总数（`page.total`；成功加载前为 nil，避免把「未加载」说成 0）。
    public var wechatIntakeTotal: Int?
    /// 用量汇总（loadUsage 回填）。
    public var usage: UsageSummary?
    /// 当前会话归属（selectSession / newSession 回填）。
    public private(set) var currentScope: SessionScope?
    public var currentScopeTitle: String? { currentScope?.title }
    /// 本轮参与栏（由 UI 勾选）；count >= 2 走多栏并排，<= 1 走单栏。
    public var selectedAgents: [AgentSpec] = []
    /// 已有选段时的待确认替换：`askReplace` 不能静默覆盖原选段，必须由用户确认或取消。
    public var pendingQuoteReplacement: PendingQuoteReplacement?
    /// 多栏本轮尚未 done 的栏 agent（空 = 单栏或本轮已收尾）。
    public var activeLaneAgents: Set<String> {
        guard let run = runtime.turn, run.multi, run.isStreaming else { return [] }
        return Set(run.bubbles.keys).subtracting(run.closed)
    }
    public var pendingQuote: SelectionQuote? { draft.quote }
    public var pendingMentions: [MentionCandidate] { draft.mentions }
    /// UI 动作帧的当前横幅（action + running/ok/error），完成 1.2s 或非支持类 8s 后自清。
    public var uiActionBanner: (action: String, state: String)? { runtime.uiActionBanner }
    /// 当前 UI 动作对应的站内目标路径（可用于「在 Web 标签打开」精准落页）。
    public var uiActionPath: String? { runtime.uiActionPath }

    /// 应用级监控器钩子：待办来自 SSE 或恢复快照时同步到全局索引，不在视图层另存一份。
    public var onPendingEvent: ((PendingEvent) -> Void)?
    public var onPendingSnapshot: (([PendingApproval], [PendingQuestion]) -> Void)?
    public var onPendingHandled: ((PendingKind, String, String?) -> Void)?
    public var onTaskReceipt: ((AgentTaskReceipt) -> Void)?
    public var onTaskMutation: (() -> Void)?
    public var onSessionsRefreshed: (([AgentSession]) -> Void)?

    /// 离线缓存展示状态（冷启动先秒开本地加密缓存，联网成功自动切回实时数据）。
    public private(set) var isShowingCachedSessions = false
    public private(set) var isShowingCachedHistory = false
    public var offlineCacheBanner: String? {
        if isShowingCachedHistory || isShowingCachedSessions {
            return "正在显示本地加密只读缓存，联网后自动同步最新内容"
        }
        return nil
    }

    /// 结构化缓存展示状态，供单一网络横幅使用（不拼错误原文）。
    public var cacheState: NetworkCacheState {
        if isShowingCachedHistory { return .cachedHistory }
        if isShowingCachedSessions { return .cachedSessions }
        return .none
    }

    let api: any CopilotAPI
    let cache: (any CopilotCacheStore)?
    let account: AccountNamespace
    /// 文件夹条目缓存：key = `origin:refId:subpath` 存文件行，`row:origin:refId` 存聚合行。
    private var folderCache: [String: [FolderFileEntry]] = [:]

    /// 一轮最多并排的栏数。
    public static let maxAnswerAgents = 5

    public init(
        api: any CopilotAPI,
        account: AccountNamespace = .temporary,
        storage: (any DraftStorage)? = nil,
        cache: (any CopilotCacheStore)? = nil
    ) {
        self.api = api
        self.cache = cache
        self.account = account
        let book = DraftBook(account: account, storage: storage)
        drafts = book
        runtime = SessionRuntime(key: book.selection.key)
    }

    /// 清除本账号本地加密缓存（设置页手工清理或退登触发）。
    public func clearOfflineCache() async {
        guard let cache else { return }
        await cache.clear(for: account)
        isShowingCachedSessions = false
        isShowingCachedHistory = false
    }

    // MARK: - Sessions

    public func loadSessions() async { await refreshSessions(reportError: true) }

    /// 网络恢复/「重新核对」专用：只刷新会话列表，不把离线失败写到 `errorMessage`。
    public func refreshSessionsSilently() async { await refreshSessions(reportError: false) }

    func refreshSessions(reportError: Bool = false) async {
        guard drafts.isActive else { return }
        let request = UUID(), epoch = selection
        sessionsRequest = request
        if sessions.isEmpty, let cache, let cached = await cache.loadSessions(for: account),
           !cached.isEmpty, drafts.isActive, sessionsRequest == request {
            sessions = cached
            isShowingCachedSessions = true
            FachuanLog.record(.sessions_hydrated_from_cache, level: .info, metadata: [
                "count": "\(cached.count)"
            ])
        }
        do {
            let rows = try await api.listSessions(limit: 200, origin: nil, caseId: nil, contractId: nil)
            guard drafts.isActive, sessionsRequest == request, !Task.isCancelled else { return }
            sessions = rows
            isShowingCachedSessions = false
            if let cache {
                let targetAccount = account
                Task.detached(priority: .utility) {
                    await cache.saveSessions(rows, for: targetAccount)
                }
            }
            onSessionsRefreshed?(rows)
            let byID = Dictionary(rows.map { ($0.sessionId, $0) }, uniquingKeysWith: { first, _ in first })
            runs.remove(where: { key in
                guard let id = key.sessionID else { return false }
                guard let scope = byID[id]?.businessScope else { return true }
                return !key.matches(scope)
            }, drafts: drafts)
            // 列表刷新也可能改变可见范围。封存原稿，不让旧投影留在新归属下，亦不向已不可信的 ID 发 abort。
            if let id = currentSessionId, selection.key.kind != nil {
                guard let scope = selectedSession?.businessScope, selection.key.matches(scope) else {
                    activate(.session(id), scope: nil)
                    errorMessage = "会话归属已变化或暂时无法确认，原稿已保留，请重新选择会话。"
                    return
                }
                currentScope = scope.kind == .chat ? nil : scope
            }
        } catch {
            if drafts.matches(epoch), sessionsRequest == request { onTaskMutation?() }
            if reportError, drafts.matches(epoch), sessionsRequest == request { errorMessage = Self.errorMessage(for: error) }
        }
    }

    // MARK: - Background / polling

    /// 该会话后台还有什么在跑（增强信息，失败静默；切会话后迟到的结果丢弃）。
    public func refreshBackground() async {
        let epoch = selection
        guard isScopeConfirmed, let sessionId = currentSessionId,
              let result = try? await api.fetchBackground(sessionId: sessionId),
              drafts.matches(epoch), !Task.isCancelled, result.sessionId == sessionId else { return }
        background = result
    }


    public func loadScopeOptions() async {
        guard drafts.isActive, let rows = try? await api.fetchScopeOptions(), drafts.isActive else { return }
        scopeOptions = rows
    }

    public func loadBots() async {
        guard drafts.isActive, let rows = try? await api.fetchBots(), drafts.isActive else { return }
        bots = rows
    }

    public func loadWeChatIntake(limit: Int = 20) async {
        guard drafts.isActive, let page = try? await api.fetchWeChatIntakeRecords(limit: limit, status: nil), drafts.isActive else { return }
        wechatIntakeRecords = page.items
        wechatIntakeTotal = page.total
    }

    public func fetchFolderFile(ownerKind: String, ownerId: Int, subpath: String) async throws -> DownloadedFolderFile {
        guard drafts.isActive else { throw CancellationError() }
        return try await api.fetchFolderFile(ownerKind: ownerKind, ownerId: ownerId, subpath: subpath)
    }

    /// 切换后端时同步校验模型与思考强度：不把不支持的档位（例如某些网关拒收的 `medium`）带到下一个后端。
    public func selectBackend(_ kind: String) {
        selectedBackend = kind
        guard let backend = backends.first(where: { $0.kind == kind }) else { return }
        selectedModel = backend.defaultModel
        if !selectedThinkingLevel.isEmpty,
           let levels = backend.thinkingLevels, !levels.isEmpty,
           !levels.contains(selectedThinkingLevel) {
            selectedThinkingLevel = ""
        }
    }

    /// 思考强度：若当前后端已返回显式白名单，忽略不支持的档位，避免网关返回 HTTP 400。
    public func selectThinkingLevel(_ level: String) {
        if let backend = backends.first(where: { $0.kind == selectedBackend }),
           !level.isEmpty,
           let levels = backend.thinkingLevels, !levels.isEmpty,
           !levels.contains(level) {
            selectedThinkingLevel = ""
            return
        }
        selectedThinkingLevel = level
    }

    public func compactContext() async {
        guard let sessionId = currentSessionId, !isCompacting, !isStreaming else { return }
        let epoch = selection
        isCompacting = true
        defer { if drafts.matches(epoch) { isCompacting = false } }
        do {
            let receipt = try await api.compact(sessionId: sessionId)
            guard drafts.matches(epoch) else { return }
            if receipt.compacted {
                contextUsage = ContextUsage(used: receipt.contextUsedTokens, total: receipt.contextTotalTokens)
            } else {
                errorMessage = "会话还没有对话历史，无需压缩"
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 切换时先同步移走旧投影。即使两次选择的是同一个字符串，也不能复用旧请求的代次。
    private func activate(_ destination: DraftKey.Destination, scope: SessionScope?) {
        // 本地附件还没有提交时离开，按原稿撤回；已发出的问答继续订阅，不发 abort。
        if let run = runtime.turn, run.isStreaming, !run.submitted, run.phase != .creating {
            cancelBeforeSubmission(runtime, run)
        }
        drafts.select(destination, scope: scope)
        currentScope = scope?.kind == .chat ? nil : scope
        clearProjection()
    }

    private func clearProjection() {
        runtime = runs.project(selection.key)
        pendingQuoteReplacement = nil
        isSteering = false
        isCompacting = false
        background = nil
        isLoadingOlder = false
        isLoadingHistory = false
        isShowingCachedHistory = false
        folderCache.removeAll()
        folderRequests.removeAll()
    }

    public func selectSession(_ sessionId: String) async {
        await beginSelection(sessionId)?.value
    }

    @discardableResult
    public func beginSelection(_ sessionId: String) -> Task<Void, Never>? {
        guard drafts.isActive, !sessionId.isEmpty, !deleting.contains(sessionId) else { return nil }
        if currentSessionId == sessionId, isStreaming { return nil }
        activate(.session(sessionId), scope: nil)
        let loading = selection
        isLoadingHistory = true
        return Task { await loadSelection(sessionId, loading: loading) }
    }

    private func loadSelection(_ sessionId: String, loading: SelectionEpoch) async {
        guard drafts.matches(loading) else { return }
        let destination = loading.key.destination
        if !sessions.contains(where: { $0.sessionId == sessionId }) {
            await refreshSessions(reportError: true)
            guard drafts.matches(loading) else { return }
        }
        guard let expected = selectedSession?.businessScope else {
            isLoadingHistory = false
            if errorMessage == nil { errorMessage = "未能确认会话归属，请刷新列表后重新选择。" }
            return
        }
        let key = DraftKey(account: loading.key.account, destination: destination, scope: expected)
        let target = runs.project(key)
        let request = UUID()
        target.historyRequest = request

        // Local-First 秒开：若本地加密 SQLite 有该会话缓存，先立即渲染只读历史，同时后台拉取最新权威页。
        var hydratedFromCache = false
        if target.messages.isEmpty, let cache,
           let cachedRows = await cache.loadHistory(sessionId: sessionId, for: account),
           !cachedRows.isEmpty, drafts.matches(loading), target.historyRequest == request {
            mergeHistory(cachedRows, into: target)
            runtime = target
            isShowingCachedHistory = true
            hydratedFromCache = true
            FachuanLog.record(.history_hydrated_from_cache, level: .info, metadata: [
                "rows": "\(cachedRows.count)"
            ])
        }

        let rows: [AgentHistoryMessage]
        do {
            rows = try await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: nil)
        } catch {
            guard drafts.matches(loading) else { return }
            if hydratedFromCache {
                // 弱网/离线时保留已解密缓存供律师继续查阅，仅展示非阻断错误提示。
                isShowingCachedHistory = true
            }
            errorMessage = Self.errorMessage(for: error)
            isLoadingHistory = false
            return
        }
        guard drafts.matches(loading) else { return }
        isLoadingHistory = false
        isShowingCachedHistory = false
        // 历史没有业务锚；在请求期间列表可能刷新。同名或同号合同都不是原案件。
        guard let session = selectedSession, let scope = session.businessScope,
              expected.kind == scope.kind, expected.refId == scope.refId else {
            errorMessage = "会话归属已变化，请重新选择会话。"
            return
        }
        drafts.select(destination, scope: scope)
        currentScope = scope.kind == .chat ? nil : scope
        runtime = target
        if target.historyRequest == request {
            mergeHistory(rows, into: target)
            if rows.count < 200 { target.noMoreHistory = true }
            if let cache {
                let targetAccount = account
                Task.detached(priority: .utility) {
                    await cache.saveHistory(rows, sessionId: sessionId, for: targetAccount)
                }
            }
        }
        if (selectedModel ?? "").isEmpty, !session.llmModel.isEmpty { selectedModel = session.llmModel }
        if (selectedBackend ?? "").isEmpty, !session.agentKind.isEmpty { selectedBackend = session.agentKind }
        let epoch = selection
        await loadPending()
        guard drafts.matches(epoch) else { return }
        await refreshContextUsage(sessionId: sessionId)
    }

    public func startDraft(scope: SessionScope) {
        guard drafts.isActive else { return }
        activate(.local(UUID()), scope: scope)
    }

    public func selectLocalDraft(_ key: DraftKey) {
        guard drafts.isActive, drafts.localDrafts.contains(where: { $0.key == key }),
              let scope = localScope(for: key) else { return }
        activate(key.destination, scope: scope)
    }

    /// 显式 API 与首发共用创建闸门。界面上的「新建」只选一个独立本地稿，不预建空会话。
    public func newSession(agentKind: String? = nil, scope: SessionScope? = nil) async {
        guard drafts.isActive else { return }
        let target = scope ?? selectedScope
        guard target.kind == .chat ? target.refId == nil : (target.refId ?? 0) > 0 else {
            errorMessage = "请先确认新会话归属"
            return
        }
        if currentSessionId != nil || !selection.key.matches(target) { startDraft(scope: target) }
        guard !isCreatingSession, !isSubmitting, runtime.turn?.phase != .creationUnknown else { return }
        let epoch = selection
        do {
            let session = try await ensureSession(epoch.key, scope: target, agentKind: agentKind)
            guard drafts.matches(epoch), let actual = session.businessScope,
                  let key = drafts.bindLocal(epoch.key, to: session.sessionId, scope: actual) else { return }
            activate(key.destination, scope: actual.title.isEmpty ? target : actual)
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    func ensureSession(_ local: DraftKey, scope: SessionScope, agentKind: String?) async throws -> AgentSession {
        guard drafts.isActive, local.sessionID == nil, local.matches(scope), creating.insert(local).inserted else {
            throw SendIssue("新会话正在创建，请稍候。")
        }
        defer { creating.remove(local) }
        let session = try await api.createSession(title: "", agentKind: agentKind, scope: scope)
        try Task.checkCancellation()
        guard drafts.isActive, !session.sessionId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              session.origin == scope.origin, session.status != "archived",
              let actual = session.businessScope, local.matches(actual),
              !sessions.contains(where: { $0.sessionId == session.sessionId }) else {
            throw SendIssue("新会话归属未确认，原稿已保留，请核对会话列表。")
        }
        sessionsRequest = UUID()
        sessions.insert(session, at: 0)
        return session
    }

    public func deleteSession(_ sessionId: String) async {
        guard drafts.isActive, !deleting.contains(sessionId) else { return }
        let state = sessions.first { $0.sessionId == sessionId }?.taskState
        guard !runs.hasActiveRun(sessionID: sessionId), state != "queued", state != "running",
              !drafts.hasSubmission(sessionID: sessionId) else {
            errorMessage = "该会话正在运行，请先明确停止或等待完成后再删除。"
            return
        }
        let epoch = selection
        deleting.insert(sessionId)
        defer { deleting.remove(sessionId) }
        do {
            let count = try await api.deleteSession(sessionId: sessionId)
            guard drafts.isActive else { return }
            guard count > 0 else { throw SendIssue("未确认删除，草稿已保留。") }
            sessionsRequest = UUID()
            sessions.removeAll { $0.sessionId == sessionId }
            if currentSessionId == sessionId { activate(.local(UUID()), scope: .chat) }
            runs.remove(where: { $0.sessionID == sessionId }, drafts: drafts)
            drafts.discardSession(sessionId)
            if let cache {
                let targetAccount = account
                Task.detached(priority: .utility) {
                    await cache.deleteSession(sessionId, for: targetAccount)
                }
            }
            onTaskMutation?()
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
            onTaskMutation?()
        }
    }

    public func renameSession(id: String, title: String) async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let updated = try await api.renameSession(sessionId: id, title: title)
            guard drafts.isActive, updated.sessionId == id else { return }
            // 重命名只确认标题，不用它覆盖同时刷新过的归属和任务状态。
            if let index = sessions.firstIndex(where: { $0.sessionId == updated.sessionId }) {
                sessions[index].title = updated.title
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 默认优先开启当前后端支持的最高思考档位（max → xhigh → high），无白名单时回退平台默认。
    static func defaultThinkingLevel(for backend: BackendOption?) -> String {
        guard let levels = backend?.thinkingLevels, !levels.isEmpty else { return "" }
        for preferred in ["max", "xhigh", "high"] where levels.contains(preferred) {
            return preferred
        }
        return ""
    }

    public func loadBackends() async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let options = try await api.fetchBackends()
            guard drafts.isActive else { return }
            backends = options
            if selectedBackend == nil {
                if let first = options.first(where: { $0.available }) ?? options.first {
                    selectedBackend = first.kind
                    selectedModel = first.defaultModel
                    if selectedThinkingLevel.isEmpty {
                        selectedThinkingLevel = Self.defaultThinkingLevel(for: first)
                    }
                }
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    // MARK: - 统一发送入口

    public func intent(_ mode: SendMode? = nil) -> SendIntent {
        SendIntent(owner: draftOwner, revision: draft.revision, mode: mode ?? draft.sendMode, targetRun: activeRunToken)
    }

    public func preview(_ intent: SendIntent) -> SendSnapshot? {
        guard validate(intent) else { return nil }
        if let run = runtime.turn, canResumeUpload(run, intent: intent), let id = run.sendID {
            return SendSnapshot(intent: intent, draft: draft, scope: run.scope, agents: run.agents,
                                id: id, idempotencyKey: run.idempotencyKey)
        }
        return SendSnapshot(intent: intent, draft: draft, scope: sendScope, agents: agentSpecs)
    }

    func checkDestination() throws {
        guard !isLoadingHistory, isScopeConfirmed else { throw SendIssue("正在确认归属，草稿已保留。") }
        guard selectedSession?.status != "archived" else { throw SendIssue("会话已归档，不能发送。草稿已保留。") }
    }

    private func validate(_ intent: SendIntent) -> Bool {
        guard drafts.matches(intent.owner) else { return false }
        do {
            guard intent.revision == draft.revision else { throw SendIssue("草稿已更改，请重新确认。") }
            try checkDestination()
            guard !isCreatingSession, !isSubmitting, !deleting.contains(currentSessionId ?? "") else {
                throw SendIssue("正在处理上一次操作，请稍候。")
            }
            try OutgoingBuilder.validate(draft, mode: intent.mode, scope: sendScope)
            switch intent.mode {
            case .message:
                try checkRunSlot()
                let specs = agentSpecs
                guard specs.count <= Self.maxAnswerAgents else {
                    throw SendIssue("最多同时选择 \(Self.maxAnswerAgents) 栏回答（当前 \(specs.count) 栏），请先减少参与者。")
                }
                let kinds = specs.map(\.kind)
                guard Set(kinds).count == kinds.count, !kinds.contains("") else {
                    throw SendIssue("请选择不同的可用后端，避免多栏回答无法区分。")
                }
            case .background:
                let standard = backends.first(where: { $0.available })
                let customModel = !(selectedModel ?? "").isEmpty && selectedModel != standard?.defaultModel
                let defaultThinking = Self.defaultThinkingLevel(for: standard)
                let customThinking = !selectedThinkingLevel.isEmpty && selectedThinkingLevel != defaultThinking
                guard !isStreaming, selectedAgents.isEmpty, !customThinking, !customModel,
                      selectedBackend == nil || selectedBackend == standard?.kind else {
                    throw SendIssue("后台任务不支持当前运行或指定模型配置，请改为普通发送。")
                }
            case .steer, .followUp:
                guard let target = intent.targetRun, target == activeRunToken, canSteer, !isSteering else {
                    throw SendIssue("本轮已结束或不支持排队，草稿已保留。")
                }
            }
            return true
        } catch {
            errorMessage = error.localizedDescription
            return false
        }
    }

    @discardableResult
    public func submit(_ intent: SendIntent) -> Task<Void, Never>? {
        guard let snapshot = preview(intent) else { return nil }
        return start(snapshot)
    }

    @discardableResult
    public func confirm(_ snapshot: SendSnapshot) -> Task<Void, Never>? {
        guard validate(snapshot.intent) else { return nil }
        guard snapshot.draft == draft, snapshot.agents == agentSpecs, snapshot.scope == sendScope else {
            errorMessage = "内容、归属或模型已更改，请重新预览。"
            return nil
        }
        return start(snapshot)
    }

    private func start(_ snapshot: SendSnapshot) -> Task<Void, Never>? {
        dismissError()
        drafts.stage(snapshot)
        if snapshot.intent.mode == .message {
            return startStream(snapshot)
        }
        if snapshot.intent.mode != .background { isSteering = true }
        let task = Task { [weak self] in
            guard let self else { return }
            defer { self.pendingSubmissions[snapshot.id] = nil }
            if snapshot.intent.mode == .background { await self.sendTask(snapshot) }
            else { await self.enqueue(snapshot) }
        }
        pendingSubmissions[snapshot.id] = task
        return task
    }

    public func send(text: String, attachments: [OutgoingAttachment] = []) {
        guard prepareInput(text: text, attachments: attachments) else { return }
        submit(intent(.message))
    }

    func supportsSteering(_ specs: [AgentSpec]) -> Bool {
        guard specs.count == 1, let kind = specs.first?.kind else { return false }
        return backends.first(where: { $0.kind == kind && $0.available })?.capabilities?.steer == true
    }

    public func refreshContextUsage(sessionId: String) async {
        let epoch = selection, turn = latestTurn
        if currentSessionId == sessionId, !isStreaming, let stats = try? await api.sessionStats(sessionId: sessionId),
           drafts.matches(epoch), latestTurn == turn, !isStreaming {
            contextUsage = ContextUsage(used: stats.contextUsedTokens, total: stats.contextTotalTokens)
        }
    }

    // MARK: - Live controls (steer / follow-up / queue / tool cancel / regenerate)

    public func steer(text: String) async {
        guard prepareInput(text: text) else { return }
        await submit(intent(.steer))?.value
    }

    public func followUp(text: String) async {
        guard prepareInput(text: text) else { return }
        await submit(intent(.followUp))?.value
    }

    private func enqueue(_ snapshot: SendSnapshot) async {
        let epoch = snapshot.intent.owner.selection
        let turn = snapshot.intent.targetRun
        let followUp = snapshot.intent.mode == .followUp
        let label = followUp ? "追问" : "插话"
        var confirmed = false
        defer {
            drafts.finish(snapshot, confirmed: confirmed)
            if drafts.matches(epoch) { isSteering = false }
        }
        guard drafts.matches(epoch), let id = snapshot.draft.key.sessionID, turn == activeRunToken,
              canSteer, !Task.isCancelled else { return }
        do {
            try checkDestination()
            let receipt = try await (followUp ? api.followUp(sessionId: id, message: snapshot.text)
                                              : api.steer(sessionId: id, message: snapshot.text))
            let queued = receipt.disposition == "queued" || receipt.disposition == "follow_up"
            confirmed = receipt.success && (queued || receipt.disposition == "handled")
            guard drafts.matches(epoch), activeRunToken == turn else { return }
            if !confirmed { errorMessage = "\(label)未被接受，草稿已保留。" }
            else if queued { queuedSteers.append(snapshot.text) }
        } catch {
            guard drafts.matches(epoch), latestTurn == turn else { return }
            if case FachuanAPIError.http(409, _) = error {
                errorMessage = "本轮对话已结束，\(label)未送达"
            } else { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 撤回已排队的插话 / 追问。
    public func revokeQueuedSteers() async {
        guard let sessionId = currentSessionId, !queuedSteers.isEmpty else { return }
        let epoch = selection, turn = latestTurn
        do {
            let receipt = try await api.clearQueue(sessionId: sessionId)
            guard drafts.matches(epoch), latestTurn == turn, receipt.success else { return }
            queuedSteers = []
        } catch {
            if drafts.matches(epoch), latestTurn == turn { errorMessage = Self.errorMessage(for: error) }
        }
    }

    /// 单点取消一个运行中的工具调用（不影响整轮）。
    public func cancelTool(_ toolCallId: String) async {
        guard let sessionId = currentSessionId, !toolCallId.isEmpty else { return }
        let epoch = selection, turn = latestTurn
        do {
            let receipt = try await api.cancelTool(sessionId: sessionId, toolCallId: toolCallId)
            guard drafts.matches(epoch), latestTurn == turn else { return }
            if receipt.ok {
                if let index = messages.lastIndex(where: {
                    $0.role == .tool && $0.toolCallId == toolCallId && $0.localTurn == turn && $0.toolEndedAt == nil
                }) {
                    messages[index].toolState = .stopped
                    messages[index].toolEndedAt = Date()
                }
            } else if !receipt.reason.isEmpty {
                errorMessage = receipt.reason
            }
        } catch {
            if drafts.matches(epoch), latestTurn == turn { errorMessage = Self.errorMessage(for: error) }
        }
    }

    // MARK: - Approvals / questions

    public func loadPending() async {
        guard isScopeConfirmed, currentSessionId != nil else { return }
        await refreshPending(in: runtime)
    }

    /// 应用级监控器处理完待办后，把当前会话 runtime 的已处理标记同步回来，防止 SSE 回放复活。
    public func markPendingHandled(kind: PendingKind, itemID: String, sessionID: String?) {
        guard let sessionID, sessionID == currentSessionId else { return }
        switch kind {
        case .approval:
            runtime.decided.insert(itemID)
            approvals.removeAll { $0.approvalId == itemID }
        case .question:
            runtime.answered.insert(itemID)
            questions.removeAll { $0.questionId == itemID }
        }
    }

    /// 给一条已落库消息点赞/点踩（`rating`: `up` / `down` / `none`）。
    public func rate(messageId: Int, rating: String) async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let receipt = try await api.rateMessage(messageId: messageId, rating: rating)
            guard drafts.matches(epoch) else { return }
            if let index = messages.firstIndex(where: { $0.serverId == receipt.messageId }) {
                messages[index].rating = receipt.rating.isEmpty ? nil : receipt.rating
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func approve(_ approval: PendingApproval, approved: Bool, reason: String = "") async {
        guard isScopeConfirmed, let id = currentSessionId, id == approval.sessionId, approvals.contains(approval) else { return }
        let epoch = selection
        do {
            let result = try await api.decideApproval(
                approvalId: approval.approvalId,
                approved: approved,
                reason: reason
            )
            guard drafts.matches(epoch) else { return }
            if result.success {
                runtime.decided.insert(approval.approvalId)
                approvals.removeAll { $0.approvalId == approval.approvalId }
                onPendingHandled?(.approval, approval.approvalId, approval.sessionId)
            } else {
                errorMessage = result.error ?? "审批提交失败"
            }
            onTaskMutation?()
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
            onTaskMutation?()
        }
    }

    public func answer(question: PendingQuestion, answers: [QuestionAnswerItem], skipped: Bool = false) async {
        guard isScopeConfirmed, let id = currentSessionId, id == question.sessionId, questions.contains(question) else { return }
        let epoch = selection
        do {
            let receipt = try await api.answerQuestion(
                questionId: question.questionId,
                answers: answers,
                skipped: skipped
            )
            guard drafts.matches(epoch) else { return }
            if receipt.success || receipt.accepted == true {
                // 超时后补交：后端 success=false 但 accepted=true（答案已记录，本轮已继续）
                runtime.answered.insert(question.questionId)
                questions.removeAll { $0.questionId == question.questionId }
                onPendingHandled?(.question, question.questionId, question.sessionId)
                if let note = receipt.note, !note.isEmpty {
                    errorMessage = note
                }
            } else {
                errorMessage = receipt.error ?? receipt.note ?? "提交答案失败"
            }
            onTaskMutation?()
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
            onTaskMutation?()
        }
    }

    // MARK: - History paging

    /// 往更早翻一页历史（`beforeId` = 当前最早一条已落库消息的主键）。
    public func loadOlderHistory() async {
        guard let sessionId = currentSessionId, !isLoadingOlder, !noMoreHistory,
              !isLoadingHistory, !isStreaming else { return }
        guard let beforeId = messages.first(where: { $0.serverId != nil })?.serverId else { return }
        let epoch = selection, turn = latestTurn
        isLoadingOlder = true
        defer { if drafts.matches(epoch) { isLoadingOlder = false } }
        let rows = try? await api.fetchHistory(sessionId: sessionId, limit: 200, beforeId: beforeId)
        guard drafts.matches(epoch), turn == latestTurn, let rows else { return }
        if rows.count < 200 { runtime.noMoreHistory = true }
        runtime.messages = TranscriptReconciler.merge(messages, rows: rows, page: .older, superseded: runtime.superseded)
    }

    // MARK: - Background tasks

    public func submitTask(text: String) async {
        guard prepareInput(text: text) else { return }
        await submit(intent(.background))?.value
    }

    private func sendTask(_ snapshot: SendSnapshot) async {
        let epoch = snapshot.intent.owner.selection
        guard drafts.matches(epoch), !Task.isCancelled else {
            drafts.finish(snapshot, confirmed: false)
            return
        }
        do {
            try checkDestination()
            let receipt = try await api.submitTask(message: snapshot.text, title: "", scope: snapshot.scope)
            guard !receipt.sessionId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  !receipt.taskId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  ["queued", "running", "succeeded"].contains(receipt.taskState) else {
                throw FachuanAPIError.invalidResponse
            }
            drafts.finish(snapshot, confirmed: true)
            await refreshSessions()
            onTaskReceipt?(receipt)
            guard drafts.matches(epoch), draft.revision == snapshot.draft.revision &+ 1, !isStreaming,
                  let task = sessions.first(where: { $0.sessionId == receipt.sessionId && $0.origin == "task" }),
                  let scope = task.businessScope, snapshot.draft.key.matches(scope) else { return }
            await selectSession(receipt.sessionId)
        } catch {
            drafts.finish(snapshot, confirmed: false)
            onTaskMutation?()
            if drafts.matches(epoch) { errorMessage = "未确认后台任务是否提交，草稿已保留。请先核对任务列表。" }
        }
    }

    /// 取消指定会话的后台任务：目标必须显式传入，绝不偷用当前选择。
    @discardableResult
    public func cancelTask(sessionId: String) async -> TaskCancelReceipt? {
        guard let session = sessions.first(where: { $0.sessionId == sessionId }),
              session.origin == "task",
              session.taskState == "queued" || session.taskState == "running" else {
            if currentSessionId == sessionId { errorMessage = "任务已结束或不是后台任务。" }
            return nil
        }
        guard drafts.isActive else { return nil }
        do {
            let receipt = try await api.cancelTask(sessionId: sessionId)
            guard drafts.isActive else { return receipt }
            if !receipt.success, !receipt.message.isEmpty, selection.key.sessionID == sessionId {
                errorMessage = receipt.message
            }
            onTaskMutation?()
            await refreshSessions()
            return receipt
        } catch {
            if drafts.isActive, selection.key.sessionID == sessionId { errorMessage = Self.errorMessage(for: error) }
            onTaskMutation?()
            return nil
        }
    }

    /// 兼容旧调用：只取消当前会话的后台任务；新代码请显式传目标 sessionId。
    public func cancelTask() async {
        guard let sessionId = currentSessionId else { return }
        _ = await cancelTask(sessionId: sessionId)
    }

    // MARK: - Skills / usage

    public func loadSkills() async {
        if drafts.isActive, let list = try? await api.fetchSkills(), drafts.isActive {
            skills = list
        }
    }

    public func toggleSkill(key: String, enabled: Bool) async {
        guard drafts.isActive else { return }
        let epoch = selection
        do {
            let receipt = try await api.toggleSkill(key: key, enabled: enabled)
            guard drafts.matches(epoch) else { return }
            if let index = skills.firstIndex(where: { $0.key == key }) {
                skills[index].enabled = receipt.enabled
            }
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    public func createSkill(_ payload: SkillCreateRequest) async throws -> SkillOut {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        let created = try await api.createSkill(payload)
        await loadSkills()
        return created
    }

    public func deleteSkill(key: String) async throws {
        guard drafts.isActive else { throw FachuanAPIError.cancelled }
        try await api.deleteSkill(key: key)
        skills.removeAll { $0.key == key }
        await loadSkills()
    }

    public func loadUsage(days: Int = 30) async {
        if drafts.isActive, let result = try? await api.fetchUsage(days: days), drafts.isActive {
            usage = result
        }
    }

    // MARK: - Scope folders / global search

    private static func folderCacheKey(scope: SessionScope, subpath: String) -> String {
        "\(scope.origin):\(scope.refId ?? 0):\(subpath)"
    }

    public func loadFolderEntries(scope: SessionScope, subpath: String) async -> FolderEntries? {
        guard isScopeConfirmed, selection.key.matches(scope), scope.kind != .chat else { return nil }
        let owner = draftOwner, request = UUID()
        let key = Self.folderCacheKey(scope: scope, subpath: subpath)
        folderRequests[key] = request
        let result = try? await api.fetchFolderEntries(scope: scope, subpath: subpath)
        guard drafts.matches(owner), folderRequests[key] == request, !Task.isCancelled else { return nil }
        return result
    }

    /// 缓存只在本次登录、当前选择内有效。拒绝晚到的同目录旧响应和不可浏览子项。
    public func loadScopeFolderRows(scope: SessionScope) async -> [FolderFileEntry] {
        guard isScopeConfirmed, selection.key.matches(scope), scope.kind != .chat else { return [] }
        let owner = draftOwner, request = UUID()
        let key = "row:\(scope.origin):\(scope.refId ?? 0)"
        if let cached = folderCache[key] { return cached }
        folderRequests[key] = request
        guard let root = try? await api.fetchFolderEntries(scope: scope, subpath: ""), root.browsable,
              drafts.matches(owner), folderRequests[key] == request, !Task.isCancelled else { return [] }
        var rows = root.files
        for folder in root.folders.prefix(6) {
            let child = try? await api.fetchFolderEntries(scope: scope, subpath: folder.subpath)
            guard drafts.matches(owner), folderRequests[key] == request, !Task.isCancelled else { return [] }
            if let child, child.browsable { rows.append(contentsOf: child.files) }
        }
        folderCache[key] = rows
        return rows
    }

    private func search(_ query: String) async -> GlobalSearchResult? {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let owner = draftOwner, request = UUID()
        searchRequest = request
        guard !trimmed.isEmpty, drafts.isActive, !Task.isCancelled else { return nil }
        let result = try? await api.globalSearch(query: trimmed, limit: 5)
        guard drafts.matches(owner), searchRequest == request, !Task.isCancelled else { return nil }
        return result
    }

    public func globalSearch(query: String) async -> [SearchResultItem] {
        guard let result = await search(query) else { return [] }
        return result.cases + result.contracts
    }

    public func globalSearchCandidates(query: String) async -> [MentionCandidate] {
        guard let result = await search(query) else { return [] }
        var out: [MentionCandidate] = []
        for item in result.cases {
            out.append(MentionCandidate(
                kind: "case", refId: item.id, label: item.title, sublabel: item.subtitle,
                subpath: ".", ownerKind: "case", ownerId: item.id
            ))
        }
        for item in result.contracts {
            out.append(MentionCandidate(
                kind: "contract", refId: item.id, label: item.title, sublabel: item.subtitle,
                subpath: ".", ownerKind: "contract", ownerId: item.id
            ))
        }
        return out
    }

    /// 退登/换号不等于替用户中止服务端任务。先封存，再使所有订阅和迟到回调失效。
    public func invalidate() {
        guard drafts.isActive else { return }
        runs.remove(where: { _ in true }, drafts: drafts)
        for task in pendingSubmissions.values { task.cancel() }
        pendingSubmissions.removeAll()
        drafts.invalidate()
        clearProjection()
        currentScope = nil
        sessions = []
        scopeOptions = []
        skills = []
        usage = nil
        wechatIntakeRecords = []
        wechatIntakeTotal = nil
        backends = []
        selectedAgents = []
        pendingQuoteReplacement = nil
        selectedBackend = nil
        selectedModel = nil
        selectedThinkingLevel = ""
    }

    // MARK: - Errors

    public func dismissError() {
        errorMessage = nil
        clearLastError()
    }

    private func clearLastError() {
        runtime.lastErrorCode = nil
        runtime.lastErrorScope = nil
        runtime.lastErrorDetail = nil
    }

    // MARK: - Helpers

    static func errorMessage(for error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            return apiError.errorDescription ?? "请求失败"
        }
        return error.localizedDescription
    }
}
