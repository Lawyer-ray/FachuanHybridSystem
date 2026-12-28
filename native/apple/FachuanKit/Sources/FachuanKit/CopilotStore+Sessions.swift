import Foundation
import Observation
import ObjectiveC

// MARK: - 专业 Bot 收件人槽（P2-6）

/// `CopilotStore.selectedBotId` 的存储盒。
///
/// 为什么不直接给 `CopilotStore` 加存储属性：`CopilotStore.swift` 不在本批文件所有权内
/// （并行 worker 正在改它），Swift 扩展又不能声明存储属性。这里用关联对象把一个小型
/// `@Observable` 盒挂到 store 实例上：
/// - 每个 store 一份（退登换 store 自然丢弃，不污染新账号）；
/// - 视图读 `store.selectedBotId` 会订阅到盒的 `selectedBotId`（Observation 按对象跟踪），
///   改值照常驱动 SwiftUI 刷新；
/// - 语义对齐 Web `store/bot.ts`：这个槽是「下一个**新会话**交给哪条 Bot 服务」，
///   不是给当前会话换人（`bot_id` 只在 `POST /agent/sessions` 建会话时生效）。
@MainActor @Observable
private final class CopilotBotSelectionBox {
    /// 下一个新会话要带的 `bot_id`（`nil` = 裸会话，后端走部署默认）。
    var selectedBotId: String?
    /// 提交那一刻冻结的建会话 `bot_id`（key = `SessionRun.id`）：建会话在后台 Task 里
    /// 才发生，用户期间切了新对话/换了 Bot，在途这一轮仍按原 Bot 建会话，不漂移。
    @ObservationIgnored var creationBotByRun: [UUID: String] = [:]
}

@MainActor
private var fachuanBotSelectionBoxKey: UInt8 = 0

// MARK: - 历史分页显式状态（R2-006）

/// `CopilotStore` 的「服务端是否还有更早历史」分页状态盒（与 `CopilotBotSelectionBox` 同模式：
/// `CopilotStore.swift` / `RunRegistry.swift` 不在本批文件所有权内，扩展不能加存储属性）。
///
/// 为什么不把「是否还有更早历史」寄托在 `messages.count >= 200` 上：
/// - `TranscriptReconciler.merge` 会按 `superseded` 过滤、按 `serverId` 去重，
///   服务端返回恰好 200 行时本地合并后的条数可能 < 200（旧判据会把入口藏掉）；
/// - `noMoreHistory` 是单向标记，旧 `loadSelection` 首屏恰好满页时从未把它复位成
///   false——短会话 runtime 随流式增长越过 200 条后再次选中，入口永远不出现。
/// 这里把「服务端还有更早」与 `noMoreHistory` 双向显式同步：首屏/旧页满页 → 还有更早；
/// 不足一页 → 到头；新会话绑定 → 没有更早。`hasOlderHistory` 只读这两个显式状态。
@MainActor @Observable
private final class CopilotHistoryPagingBox {
    /// 最近一次权威回读返回完整一页（`historyPageSize` 条，大概率还有更早）的会话键集合。
    var serverHasOlderKeys: Set<DraftKey> = []
}

@MainActor
private var fachuanHistoryPagingBoxKey: UInt8 = 0

extension CopilotStore {
    /// 当前收件人（专业 Bot）：下一个**新会话**用它建（`CreateSessionRequest.bot_id`）。
    ///
    /// - 在新对话里选中某个专业 Bot：`CopilotScreen.onSelectBot` 写入；
    /// - 切到已绑定 Bot 的会话：由该会话的 `AgentSession.botId` 回填（见 `loadSelection`）；
    /// - 新对话（`startDraft`）/ 切到裸会话：清为 `nil`——上一次的选择不跨对话继承。
    /// 已创建的会话不能改绑 Bot（`bot_id` 只在建会话时生效）。
    public var selectedBotId: String? {
        get { botSelectionBox.selectedBotId }
        set { botSelectionBox.selectedBotId = Self.normalizedBotId(newValue) }
    }

    /// 后端 `SessionOut.bot_id` 用空串表示「未绑定任何 Bot」；空串/纯空白一律归一为 `nil`。
    static func normalizedBotId(_ raw: String?) -> String? {
        let trimmed = (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    /// 把收件人槽同步成某条会话自己的绑定（切会话 / 建会话成功后用）。
    func syncSelectedBot(with session: AgentSession?) {
        selectedBotId = Self.normalizedBotId(session?.botId)
    }

    /// 冻结本轮建会话的 Bot（在 `startStream` 用户点发送那一刻写入，见 `CopilotStore+Runs`）。
    func freezeCreationBot(for runID: UUID, botId: String?) {
        guard let botId = Self.normalizedBotId(botId) else { return }
        botSelectionBox.creationBotByRun[runID] = botId
    }

    /// 取出并移除本轮冻结的 Bot（只消费一次，不泄漏 UUID 条目）。
    func takeFrozenCreationBot(for runID: UUID) -> String? {
        botSelectionBox.creationBotByRun.removeValue(forKey: runID)
    }

    private var botSelectionBox: CopilotBotSelectionBox {
        if let existing = objc_getAssociatedObject(self, &fachuanBotSelectionBoxKey) as? CopilotBotSelectionBox {
            return existing
        }
        let box = CopilotBotSelectionBox()
        objc_setAssociatedObject(self, &fachuanBotSelectionBoxKey, box, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
        return box
    }

    private var historyPagingBox: CopilotHistoryPagingBox {
        if let existing = objc_getAssociatedObject(self, &fachuanHistoryPagingBoxKey) as? CopilotHistoryPagingBox {
            return existing
        }
        let box = CopilotHistoryPagingBox()
        objc_setAssociatedObject(self, &fachuanHistoryPagingBoxKey, box, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
        return box
    }

    /// 记录某会话最近一次权威回读是否满页（`historyPageSize` 条，大概率还有更早）。
    func setServerHasOlderHistory(_ hasOlder: Bool, for key: DraftKey) {
        if hasOlder {
            historyPagingBox.serverHasOlderKeys.insert(key)
        } else {
            historyPagingBox.serverHasOlderKeys.remove(key)
        }
    }

    func serverHasOlderHistory(for key: DraftKey) -> Bool {
        historyPagingBox.serverHasOlderKeys.contains(key)
    }

    /// 删除会话时清掉该会话的分页状态，避免残留键长期占用存储。
    func clearHistoryPaging(forSession sessionId: String) {
        let remaining = historyPagingBox.serverHasOlderKeys.filter { $0.sessionID != sessionId }
        if remaining.count != historyPagingBox.serverHasOlderKeys.count {
            historyPagingBox.serverHasOlderKeys = remaining
        }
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
            publishActiveRunCount()
            // 列表刷新也可能改变可见范围。封存原稿，不让旧投影留在新归属下，亦不向已不可信的 ID 发 abort。
            if let id = currentSessionId, selection.key.kind != nil {
                guard let scope = selectedSession?.businessScope, selection.key.matches(scope) else {
                    activate(.session(id), scope: nil)
                    syncSelectedBot(with: byID[id])
                    errorMessage = "会话归属已变化或暂时无法确认，原稿已保留，请重新选择会话。"
                    return
                }
                currentScope = scope.kind == .chat ? nil : scope
                syncSelectedBot(with: byID[id])
            }
        } catch {
            if drafts.matches(epoch), sessionsRequest == request { onTaskMutation?() }
            if reportError, drafts.matches(epoch), sessionsRequest == request { errorMessage = Self.errorMessage(for: error) }
        }
    }

    // MARK: - Background / catalog loading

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

    public func refreshContextUsage(sessionId: String) async {
        let epoch = selection, turn = latestTurn
        if currentSessionId == sessionId, !isStreaming, let stats = try? await api.sessionStats(sessionId: sessionId),
           drafts.matches(epoch), latestTurn == turn, !isStreaming {
            contextUsage = ContextUsage(used: stats.contextUsedTokens, total: stats.contextTotalTokens)
        }
    }

    // MARK: - Selection & History

    public func selectSession(_ sessionId: String) async {
        await beginSelection(sessionId)?.value
    }

    @discardableResult
    public func beginSelection(_ sessionId: String) -> Task<Void, Never>? {
        guard drafts.isActive, !sessionId.isEmpty, !deleting.contains(sessionId) else { return nil }
        if currentSessionId == sessionId, isStreaming { return nil }
        activate(.session(sessionId), scope: nil)
        // 先按列表缓存回填收件人槽（避免切会话瞬间 bot 胶囊闪空），
        // 历史加载确认会话后再以权威 `session.botId` 覆盖（见 `loadSelection`）。
        syncSelectedBot(with: sessions.first { $0.sessionId == sessionId })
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
            rows = try await api.fetchHistory(sessionId: sessionId, limit: Self.historyPageSize, beforeId: nil)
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
            // R2-006：首屏满页与否与「本地合并后的条数」解耦，并且**双向复位**：
            // 短会话 runtime 随流式增长越过一页、或再次选中已变长的会话时，
            // 旧逻辑只置 true 不复位，入口永远不出现。
            let serverHasOlder = rows.count >= Self.historyPageSize
            target.noMoreHistory = !serverHasOlder
            setServerHasOlderHistory(serverHasOlder, for: target.key)
            if let cache {
                let targetAccount = account
                Task.detached(priority: .utility) {
                    await cache.saveHistory(rows, sessionId: sessionId, for: targetAccount)
                }
            }
        }
        if (selectedModel ?? "").isEmpty, !session.llmModel.isEmpty { selectedModel = session.llmModel }
        if (selectedBackend ?? "").isEmpty, !session.agentKind.isEmpty { selectedBackend = session.agentKind }
        // P2-6：收件人槽是「会话自己的绑定」——切到哪个会话就回填它的 `bot_id`（裸会话为 nil）。
        syncSelectedBot(with: session)
        let epoch = selection
        await loadPending()
        guard drafts.matches(epoch) else { return }
        await refreshContextUsage(sessionId: sessionId)
    }

    /// 首页分页大小（与 `loadSelection` / `loadOlderHistory` 一致）。
    static let historyPageSize = 200

    /// 是否可向前翻页（MAC-R1-005 / R2-006）：
    /// - `loadSelection` 首页满页（`rows.count == historyPageSize`）→ 显式记「服务端还有更早」，
    ///   `noMoreHistory = false`；首页不足一页 → `noMoreHistory = true` 且清掉该标记；
    /// - 新会话首次绑定 / 显式 `newSession` → 同样 `noMoreHistory = true` 且无满页标记；
    /// - 再叠加「有可作 beforeId 的已落库消息」守卫（空/纯本地稿不误显入口）。
    ///
    /// 不再要求 `messages.count >= 200`：服务端恰好返回 200 行时，本地合并去重/过滤
    /// 后条数可能 < 200，真实分页会话（服务端还有更早历史）仍须显示入口。
    public var hasOlderHistory: Bool {
        guard !noMoreHistory, serverHasOlderHistory(for: runtime.key) else { return false }
        return messages.first(where: { $0.serverId != nil }) != nil
    }

    /// 已加载窗口是否覆盖会话全部历史（评审/综合权威轮次映射的前置条件）。
    /// 首屏满页但未翻到头 → 不完整（即使合并后本地条数 < 200 也不能误判完整）；
    /// 首屏不足一页 / 翻页到不足一页 / 新会话 → `noMoreHistory == true` → 完整。
    public var isHistoryWindowComplete: Bool {
        if noMoreHistory { return true }
        if serverHasOlderHistory(for: runtime.key) { return false }
        return messages.count < Self.historyPageSize
    }

    /// 往更早翻一页历史（`beforeId` = 当前最早一条已落库消息的主键）。
    public func loadOlderHistory() async {
        guard let sessionId = currentSessionId, !isLoadingOlder, !noMoreHistory,
              !isLoadingHistory, !isStreaming else { return }
        guard let beforeId = messages.first(where: { $0.serverId != nil })?.serverId else { return }
        let epoch = selection, turn = latestTurn
        isLoadingOlder = true
        defer { if drafts.matches(epoch) { isLoadingOlder = false } }
        let pageSize = Self.historyPageSize
        let rows = try? await api.fetchHistory(sessionId: sessionId, limit: pageSize, beforeId: beforeId)
        guard drafts.matches(epoch), turn == latestTurn, let rows else { return }
        let merged = TranscriptReconciler.merge(messages, rows: rows, page: .older, superseded: runtime.superseded)
        // 不足一页 → 到头；满页但合并后没多出任何新行（异常重叠/去重）也收口，
        // 否则同一个 beforeId 会被反复请求成死循环。
        if rows.count < pageSize || merged.count == messages.count {
            runtime.noMoreHistory = true
            setServerHasOlderHistory(false, for: runtime.key)
        } else {
            setServerHasOlderHistory(true, for: runtime.key)
        }
        runtime.messages = merged
    }

    // MARK: - Create / Delete / Rename

    public func startDraft(scope: SessionScope) {
        guard drafts.isActive else { return }
        activate(.local(UUID()), scope: scope)
        // 新对话从「不指定 Bot」起步（对齐 Web `store/bot.ts`）：上一次选的专业 Bot
        // 不跨对话继承；要某条 Bot 服务，在新对话里重新选（onSelectBot 会先 startDraft 再写入）。
        selectedBotId = nil
    }

    public func selectLocalDraft(_ key: DraftKey) {
        guard drafts.isActive, drafts.localDrafts.contains(where: { $0.key == key }),
              let scope = localScope(for: key) else { return }
        activate(key.destination, scope: scope)
        // 本地草稿是尚未建会话的新对话：收件人槽同样从「不指定」起步。
        selectedBotId = nil
    }

    /// 显式 API 与首发共用创建闸门。界面上的「新建」只选一个独立本地稿，不预建空会话。
    public func newSession(agentKind: String? = nil, scope: SessionScope? = nil) async {
        guard drafts.isActive else { return }
        let target = scope ?? selectedScope
        guard target.kind == .chat ? target.refId == nil : (target.refId ?? 0) > 0 else {
            errorMessage = "请先确认新会话归属"
            return
        }
        // 收件人槽必须在 startDraft 之前读：startDraft 会把槽清回「不指定」。
        let botId = selectedBotId
        if currentSessionId != nil || !selection.key.matches(target) { startDraft(scope: target) }
        guard !isCreatingSession, !isSubmitting, runtime.turn?.phase != .creationUnknown else { return }
        let epoch = selection
        do {
            let session = try await ensureSession(epoch.key, scope: target, agentKind: agentKind, botId: botId)
            guard drafts.matches(epoch), let actual = session.businessScope,
                  let key = drafts.bindLocal(epoch.key, to: session.sessionId, scope: actual) else { return }
            activate(key.destination, scope: actual.title.isEmpty ? target : actual)
            // P2-6：会话已由服务端落定 Bot，收件人槽回填服务端权威值（服务端可能改写了 scope）。
            syncSelectedBot(with: session)
            // 刚创建的会话没有任何历史；避免后续发送后误显「加载更早的消息」（MAC-R1-005）。
            runtime.noMoreHistory = true
            setServerHasOlderHistory(false, for: runtime.key)
        } catch {
            if drafts.matches(epoch) { errorMessage = Self.errorMessage(for: error) }
        }
    }

    func ensureSession(
        _ local: DraftKey,
        scope: SessionScope,
        agentKind: String?,
        botId: String? = nil
    ) async throws -> AgentSession {
        guard drafts.isActive, local.sessionID == nil, local.matches(scope), creating.insert(local).inserted else {
            throw SendIssue("新会话正在创建，请稍候。")
        }
        defer { creating.remove(local) }
        let session = try await api.createSession(
            title: "",
            agentKind: agentKind,
            scope: scope,
            botId: Self.normalizedBotId(botId)
        )
        try Task.checkCancellation()
        guard drafts.isActive, !session.sessionId.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
              session.origin == scope.origin, session.status != "archived",
              let actual = session.businessScope, local.matches(actual),
              !sessions.contains(where: { $0.sessionId == session.sessionId }) else {
            throw SendIssue("新会话归属未确认，原稿已保留，请核对会话列表。")
        }
        sessionsRequest = UUID()
        sessions.insert(session, at: 0)
        // P1-3：新会话刚由服务端创建并已核对归属（origin / businessScope / 未被归档），
        // 立即广播给 onSessionsRefreshed，让 TaskMonitor 把该 sessionID 注册进 verifiedSessions。
        // 否则首轮流式中 SSE 推来的 approval_request / question_request 会被标成 .unverifiedSession，
        // approvals(forSession:) / questions(forSession:) 返回空数组，内联审批条与提问 Sheet 要等
        // 下一轮 8s/30s 轮询才出现（高危工具挂起）。必须传完整 `sessions` 而不是 `[session]`：
        // AppModel 的回调同时驱动 SpotlightIndexer 按整表做 diff，只传单条会误删其它会话索引。
        onSessionsRefreshed?(sessions)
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
            if currentSessionId == sessionId {
                activate(.local(UUID()), scope: .chat)
                selectedBotId = nil
            }
            runs.remove(where: { $0.sessionID == sessionId }, drafts: drafts)
            clearHistoryPaging(forSession: sessionId)
            publishActiveRunCount()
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
}
