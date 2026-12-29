import Foundation
import Observation

/// 法穿 Bot 的会话状态机（Swift Observation）。
@MainActor
@Observable
public final class CopilotStore {
    public internal(set) var sessions: [AgentSession] = []
    public var currentSessionId: String? { selection.key.sessionID }
    let drafts: DraftBook
    var sessionsRequest = UUID()
    var searchRequest = UUID()
    var folderRequests: [String: UUID] = [:]
    var creating: Set<DraftKey> = []
    var deleting: Set<String> = []
    var pendingSubmissions: [UUID: Task<Void, Never>] = [:]
    let runs = RunRegistry()
    @ObservationIgnored public var webBridgeRelay: NativeWebBridgeRelay?
    var runtime: SessionRuntime
    var latestTurn: UUID? { runtime.turn?.id }
    var activeRunToken: UUID? { isStreaming ? latestTurn : nil }
    public var canSteer: Bool {
        isStreaming && runtime.turn?.submitted == true && runtime.turn?.supportsSteering == true
    }
    public var isCreatingSession: Bool { creating.contains(selection.key) || runtime.turn?.phase == .creating }
    /// 整表替换转录（显式清空/替换）：会丢弃当前会话所有活跃流式叶子缓冲，
    /// 改写单条消息请用 `mutateMessage(where:_:)`，不要通过 `messages[index] = ...` 触发整表写回。
    public var messages: [CopilotMessage] {
        get { runtime.resolvedMessages() }
        set {
            runtime.liveBuffers.removeAll()
            runtime.messages = newValue
        }
    }
    /// 定向修改底层转录中的一条消息，不触碰 `liveBuffers`（流式叶子缓冲实例保持不变）。
    /// 仅用于工具状态、评分等单字段回写；整表替换/历史合并仍走 `runtime.messages` 或 `messages` setter。
    @discardableResult
    func mutateMessage(where predicate: (CopilotMessage) -> Bool, _ change: (inout CopilotMessage) -> Void) -> Bool {
        guard let index = runtime.messages.lastIndex(where: predicate) else { return false }
        change(&runtime.messages[index])
        return true
    }
    /// 当前活跃流式气泡的叶子文本缓冲：仅由正在生成的 `MessageRow` 订阅，外层视图树不因此重绘。
    public func liveStreamBuffer(for messageID: String) -> StreamingMessageBuffer? {
        runtime.liveBuffers[messageID]
    }
    /// 用户是否正在交互式滚动（触控板/滚轮/惯性减速）：
    /// 滚动期间暂停把流式增量推送到 UI `@Observable` 字段，数据仍即时落入影子缓冲，停滚立刻补齐。
    @ObservationIgnored private(set) var isScrollInteracting = false
    public func setScrollInteracting(_ interacting: Bool) {
        guard isScrollInteracting != interacting else { return }
        isScrollInteracting = interacting
        if !interacting {
            if let run = runtime.turn, (!run.pendingDeltas.isEmpty || !run.pendingThinking.isEmpty) {
                flushPendingStreamText(in: runtime, run: run)
            }
            for buffer in runtime.liveBuffers.values {
                buffer.publishPendingIfNeeded()
            }
        }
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
    /// 活跃 run 数（NOW-3 防睡眠判据：> 0 期间持有空闲睡眠断言）。
    public var activeRunCount: Int { runs.activeCount }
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
    public internal(set) var background: BackgroundOut?
    /// 正在往前翻历史（防重入）。
    public internal(set) var isLoadingOlder = false
    /// 历史已翻到头（最近一页或更早一页不足 200 条）。
    public var noMoreHistory: Bool { runtime.noMoreHistory }
    /// error 帧错误码 / 作用域 / 可操作参数（`error.code` / `error.scope` / `error.detail`）。
    public var lastErrorCode: String? { runtime.lastErrorCode }
    public var lastErrorScope: String? { runtime.lastErrorScope }
    public var lastErrorDetail: [String: JSONValue]? { runtime.lastErrorDetail }
    /// 技能列表（loadSkills 回填）。
    public var skills: [SkillOut] = []
    /// MCP 服务概览（内置 + 个人/所内外部 MCP，loadMcpServers 回填）。
    public var mcpOverview: McpServerListOut = McpServerListOut()
    /// 全局审批模式（默认 `ask` 需审批；可一键切换 `allowAll` 放开全部权限）。
    public var globalApprovalMode: GlobalApprovalMode = .ask
    /// 专业 Bot 清单（loadBots 回填）。
    public var bots: [AgentBotSummary] = []
    /// 微信来件最近记录（loadWeChatIntake 回填）。
    public var wechatIntakeRecords: [WeChatIntakeRecord] = []
    /// 微信来件服务端总数（`page.total`；成功加载前为 nil，避免把「未加载」说成 0）。
    public var wechatIntakeTotal: Int?
    /// 用量汇总（loadUsage 回填）。
    public var usage: UsageSummary?
    /// 当前会话归属（selectSession / newSession 回填）。
    public internal(set) var currentScope: SessionScope?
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
    /// 当前会话最近收到的结构化工作进展卡（`activity.work`）。
    public var activeWorkReport: WorkReport? { runtime.activeWorkReport }
    /// 当前会话的活动/排队/降级/压缩实时提示条。
    public var activityNotice: String? { runtime.activityNotice }

    /// 应用级监控器钩子：待办来自 SSE 或恢复快照时同步到全局索引，不在视图层另存一份。
    public var onPendingEvent: ((PendingEvent) -> Void)?
    public var onPendingSnapshot: (([PendingApproval], [PendingQuestion]) -> Void)?
    public var onPendingHandled: ((PendingKind, String, String?) -> Void)?
    public var onTaskReceipt: ((AgentTaskReceipt) -> Void)?
    public var onTaskMutation: (() -> Void)?
    public var onSessionsRefreshed: (([AgentSession]) -> Void)?
    /// NOW-2：一轮回答到达终态时回调一次（只带不透明 ID + 结果枚举，绝不带正文/提问/标题）。
    public var onRunFinished: ((RunFinishNotice) -> Void)?
    /// NOW-3：活跃 run 数变化（开始/结束/退登/删除），供 AppModel 维护防睡眠断言。
    public var onActiveRunCountChanged: ((Int) -> Void)?
    /// 已回答终态回调的 run 去重（同一 run 只回调一次）。
    var finalizedNoticeRuns = NoticeDeduplicator(capacity: 256)

    /// 离线缓存展示状态（冷启动先秒开本地加密缓存，联网成功自动切回实时数据）。
    public internal(set) var isShowingCachedSessions = false
    public internal(set) var isShowingCachedHistory = false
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
    var folderCache: [String: [FolderFileEntry]] = [:]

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

    // MARK: - Backend & Thinking Selection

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

    // MARK: - Projection & Lifecycle

    /// 切换时先同步移走旧投影。即使两次选择的是同一个字符串，也不能复用旧请求的代次。
    func activate(_ destination: DraftKey.Destination, scope: SessionScope?) {
        // 本地附件还没有提交时离开，按原稿撤回；已发出的问答继续订阅，不发 abort。
        if let run = runtime.turn, run.isStreaming, !run.submitted, run.phase != .creating {
            cancelBeforeSubmission(runtime, run)
        }
        drafts.select(destination, scope: scope)
        currentScope = scope?.kind == .chat ? nil : scope
        clearProjection()
    }

    func clearProjection() {
        runtime = runs.project(selection.key)
        // P1-11：切会话后顺手裁掉最久未用的空闲会话运行时；当前选中键与在飞/未终态会话永不回收。
        runs.trimIdle(limit: RunRegistry.idleSessionLimit, keeping: [selection.key])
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

    /// 退登/换号不等于替用户中止服务端任务。先封存，再使所有订阅和迟到回调失效。
    public func invalidate() {
        guard drafts.isActive else { return }
        runs.remove(where: { _ in true }, drafts: drafts)
        publishActiveRunCount()
        finalizedNoticeRuns.removeAll()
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

    // MARK: - Errors & Helpers

    public func dismissError() {
        errorMessage = nil
        clearLastError()
    }

    private func clearLastError() {
        runtime.lastErrorCode = nil
        runtime.lastErrorScope = nil
        runtime.lastErrorDetail = nil
    }

    // MARK: - NOW-2/3 通知与防睡眠钩子

    /// 回答终态通知唯一出口：同一 run 只回调一次。只传不透明 ID 与结果枚举。
    func finalizeRunNotice(_ session: SessionRuntime, _ run: SessionRun, outcome: RunFinishOutcome) {
        guard let sessionID = session.key.sessionID, !sessionID.isEmpty else { return }
        guard finalizedNoticeRuns.insert(run.id.uuidString) else { return }
        onRunFinished?(RunFinishNotice(sessionId: sessionID, runId: run.id, outcome: outcome))
    }

    /// 活跃 run 数变化广播（幂等；未挂监听时为 no-op）。
    func publishActiveRunCount() {
        onActiveRunCountChanged?(runs.activeCount)
    }

    static func errorMessage(for error: Error) -> String {
        if let apiError = error as? FachuanAPIError {
            return apiError.errorDescription ?? "请求失败"
        }
        return error.localizedDescription
    }
}
