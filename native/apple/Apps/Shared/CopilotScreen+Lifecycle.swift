import SwiftUI
import FachuanKit
import FachuanKitUI
#if os(macOS)
import AppKit
import ObjectiveC
#endif

// MARK: - QUALITY §0 #5 投影缓存（纯值，供单测钉住「同键命中不重算」）

/// `sessionStatusIDs` 的输入签名：只包含旧实现实际读到的四类输入（`store.sessions`、
/// `store.activeStreamingSessionIDs`、`taskMonitor.pending`、`taskMonitor.tasks`），
/// 任一变化即产生新键；未变时复用上次扫描结果，避免流式每 33ms 重跑全量遍历。
struct SessionStatusKey: Equatable, Sendable {
    var sessions: [AgentSession]
    var activeStreaming: Set<String>
    var pending: PendingIndex
    var tasks: [TaskItem]
}

/// `sessionStatusIDs` 的一次扫描结果（待处理与运行中在源头互斥：待处理 > 运行中）。
struct SessionStatusSnapshot: Equatable, Sendable {
    var pending: Set<String>
    var running: Set<String>

    /// 与旧 `CopilotScreen.sessionStatusIDs()` 逐行等价：
    /// 1) activeStreaming 先入 running；2) 可行动待办按 sessionID 入 pending；
    /// 3) 已核验 task：queued → pending，running → running；
    /// 4) 会话自身 pending / running 任务态；5) 最后 running 减去 pending。
    static func compute(
        sessions: [AgentSession],
        activeStreaming: Set<String>,
        pendingEntries: [PendingKey: PendingEntry],
        tasks: [TaskItem]
    ) -> SessionStatusSnapshot {
        var pending = Set<String>()
        var running = activeStreaming
        for entry in pendingEntries.values where entry.isActionable {
            let sid = entry.key.sessionID
            if !sid.isEmpty { pending.insert(sid) }
        }
        for task in tasks where task.verification == .verifiedTask && !task.sessionId.isEmpty {
            if task.state == .queued {
                pending.insert(task.sessionId)
            } else if task.state == .running {
                running.insert(task.sessionId)
            }
        }
        for session in sessions {
            if SessionFilter.isPending(session) {
                pending.insert(session.sessionId)
            } else if SessionFilter.isRunning(session) {
                running.insert(session.sessionId)
            }
        }
        running.subtract(pending)
        return SessionStatusSnapshot(pending: pending, running: running)
    }

    static func compute(key: SessionStatusKey) -> SessionStatusSnapshot {
        compute(
            sessions: key.sessions,
            activeStreaming: key.activeStreaming,
            pendingEntries: key.pending.entries,
            tasks: key.tasks
        )
    }
}

/// 纯值缓存（与 `SessionListDerivedCache` 同模式）：同键直接复用上次快照，`buildCount` 供测试钉住不重算。
struct SessionStatusCache: Equatable, Sendable {
    struct Entry: Equatable, Sendable {
        var key: SessionStatusKey
        var snapshot: SessionStatusSnapshot
    }

    private(set) var entry: Entry?
    private(set) var buildCount = 0

    func cached(for key: SessionStatusKey) -> SessionStatusSnapshot? {
        guard let entry, entry.key == key else { return nil }
        return entry.snapshot
    }

    @discardableResult
    mutating func refresh(for key: SessionStatusKey) -> SessionStatusSnapshot {
        if let entry, entry.key == key { return entry.snapshot }
        buildCount += 1
        let next = SessionStatusSnapshot.compute(key: key)
        entry = Entry(key: key, snapshot: next)
        return next
    }
}

extension CopilotScreen {
    func taskCenterSessionScopes(store: CopilotStore) -> [String: SessionScope] {
        var out: [String: SessionScope] = [:]
        for session in store.sessions {
            if let scope = session.businessScope { out[session.sessionId] = scope }
        }
        if let monitor = model.taskMonitor {
            for task in monitor.tasks {
                if let scope = task.scope { out[task.sessionId] = scope }
            }
        }
        return out
    }

    /// 当前缓存的输入签名；与旧 `sessionStatusIDs()` 读的输入逐一对应（无遗漏字段，绝不返回旧值）。
    func sessionStatusKey(store: CopilotStore, sessions: [AgentSession]? = nil) -> SessionStatusKey {
        SessionStatusKey(
            sessions: sessions ?? store.sessions,
            activeStreaming: store.activeStreamingSessionIDs,
            pending: model.taskMonitor?.pending ?? PendingIndex(),
            tasks: model.taskMonitor?.tasks ?? []
        )
    }

    /// 缓存读路径：同键命中缓存，未命中同步兜底计算但不写 `@State`（body 中禁止写状态）。
    func sessionStatusSnapshot(store: CopilotStore, key: SessionStatusKey? = nil) -> SessionStatusSnapshot {
        let resolvedKey = key ?? sessionStatusKey(store: store)
        if let cached = statusCache.cached(for: resolvedKey) { return cached }
        return SessionStatusSnapshot.compute(key: resolvedKey)
    }

    /// 状态变化（输入键变化 / onAppear）时刷新缓存；同键时 `refresh` 不重算、不写状态。
    func refreshSessionStatusCache(store: CopilotStore, key: SessionStatusKey? = nil) {
        let resolvedKey = key ?? sessionStatusKey(store: store)
        var next = statusCache
        next.refresh(for: resolvedKey)
        if next != statusCache { statusCache = next }
    }

    /// 单次扫描会话与任务状态，同时产出互斥的待处理与运行中会话集合（待处理 > 运行中）。
    /// 保留给测试/其他调用方：默认走缓存读路径（键不匹配时同步重算，绝不返回旧值）。
    func sessionStatusIDs() -> (pending: Set<String>, running: Set<String>) {
        // 状态优先级统一（待处理 > 运行中）：两集合在源头就互斥，行内点、命令面板、
        // 快捷筛选与底部/实时活动计数自然同口径，不会同一条会话既算待处理又算运行中。
        let snapshot = sessionStatusSnapshot(store: store)
        return (snapshot.pending, snapshot.running)
    }

    var pendingSessionIDs: Set<String> { sessionStatusSnapshot(store: store).pending }

    var runningSessionIDs: Set<String> { sessionStatusSnapshot(store: store).running }

    func crossDeviceBannerModel(accountKey: String) -> CrossDeviceBannerModel? {
        guard let monitor = model.taskMonitor else { return nil }
        // 离线/可达性统一由 NetworkStatusBanner 承担；跨设备横幅只承接对端已处理通知。
        let peerHandled = monitor.peerHandledNoticeCount > 0
        guard peerHandled else { return nil }
        let state = CrossDeviceState(deviceID: "apple-client", accountID: accountKey)
        let notices: [CrossDeviceNotice] = [CrossDeviceNotice(kind: .peerHandled)]
        return CrossDeviceBannerModel.make(state: state, notices: notices, isOffline: false, push: .available)
    }

    /// 待决工作判定：只读布尔，不传业务内容。
    static func hasPendingWork(_ store: CopilotStore) -> Bool {
        if store.isStreaming { return true }
        guard let status = store.runStatus else { return false }
        return status.canRetry || status.canSync || status.needsCreationDecision || status.retryAfter != nil
    }

    /// 恢复/「重新核对」只发读请求：
    /// 任务监控重拉 + 会话列表刷新 + 在可核对时同步本轮状态；绝不调用发送/重试/审批/写回。
    func readOnlyRecheck(store: CopilotStore, owner: DraftOwner) async {
        guard model.isOwnedStore(store), store.draftOwner == owner else { return }
        model.taskMonitor?.requestRefresh()
        await store.refreshSessionsSilently()
        if let status = store.runStatus, status.canSync {
            _ = store.synchronize(status.id, for: owner)
        }
    }

    func networkStatusModel(store: CopilotStore) -> NetworkStatusModel? {
        let monitor = model.networkMonitor
        let hasErrorBanner = (store.errorMessage?.isEmpty == false)
            || (model.taskMonitor?.actionMessage?.isEmpty == false)
        let statusModel = NetworkStatusModel.make(
            path: monitor.effectivePath,
            lastFailureKind: monitor.lastFailureKind,
            lastFailureAt: monitor.lastFailureAt,
            lastSuccessAt: monitor.lastSuccessAt,
            cacheState: store.cacheState,
            isStreaming: store.isStreaming,
            runStatus: store.runStatus,
            taskSyncStaleConnectivity: model.taskMonitor?.lastSyncFailureKind != nil,
            hasErrorBanner: hasErrorBanner,
            justRecovered: recoveredContext
        )
        if let statusModel,
           statusModel.isSuppressed(by: dismissedNetworkStatus,
                                    currentOfflineEpoch: monitor.offlineEpoch) {
            return nil
        }
        return statusModel
    }

    @ViewBuilder
    func attachSheets<Content: View>(to content: Content, accountKey: String) -> some View {
        content
        #if os(iOS)
        .sheet(isPresented: $showIOSSettings) {
            iOSSettingsView(settings: model.settings, model: model)
        }
        #endif
        .userActivity(
            HandoffCoordinator.viewSessionActivityType,
            isActive: isActive && store.currentSessionId != nil
        ) { activity in
            guard let sessionID = store.currentSessionId else { return }
            let title = store.sessions.first(where: { $0.sessionId == sessionID })?.title ?? ""
            HandoffCoordinator.configure(activity, sessionID: sessionID, accountID: accountKey, title: title)
        }
        .sheet(isPresented: $showCaseContext) {
            CaseContextSheet(
                title: store.currentScope?.title ?? "当前会话",
                notes: caseNotes,
                snapshotText: caseSnapshotText,
                isLoading: isLoadingCaseNotes,
                errorMessage: caseNotesError,
                onRefresh: { Task { @MainActor in await loadCaseNotes(store: store) } },
                onNewNote: {
                    let scope = store.currentScope
                    let target: MemoryNoteTarget? = scope.flatMap { s in
                        guard s.kind != .chat, let id = s.refId, id > 0 else { return nil }
                        return MemoryNoteTarget(scope: s.kind == .caseGroup ? .caseFile : .contract, id: id, isTrusted: true)
                    }
                    newNoteDraft = MemoryNoteDraft(content: "", target: target, sessionID: store.currentSessionId, kind: .inference, classification: .teamCaseNote)
                    newNoteRetainReason = nil
                    showNewNoteEditor = true
                },
                onConfirmFact: { note in
                    guard confirmingCaseNoteIDs.insert(note.id).inserted else { return }
                    Task { @MainActor in
                        defer { confirmingCaseNoteIDs.remove(note.id) }
                        await confirmMemoryNote(noteID: note.id, content: nil)
                        await loadCaseNotes(store: store)
                    }
                },
                onSupersede: { note in
                    let target: MemoryNoteTarget? = {
                        if let cid = note.caseId, cid > 0 { return MemoryNoteTarget(scope: .caseFile, id: cid, isTrusted: true) }
                        if let tid = note.contractId, tid > 0 { return MemoryNoteTarget(scope: .contract, id: tid, isTrusted: true) }
                        return nil
                    }()
                    newNoteDraft = MemoryNoteDraft(content: note.content, target: target, sessionID: store.currentSessionId, kind: .correction, supersedeID: note.id, classification: .teamCaseNote)
                    newNoteRetainReason = nil
                    showNewNoteEditor = true
                },
                confirmingNoteIDs: confirmingCaseNoteIDs
            )
            .sheet(isPresented: $showNewNoteEditor) {
                let targets: [MemoryNoteTarget] = {
                    guard let s = store.currentScope, s.kind != .chat, let id = s.refId, id > 0 else { return [] }
                    return [MemoryNoteTarget(scope: s.kind == .caseGroup ? .caseFile : .contract, id: id, isTrusted: true)]
                }()
                MemoryNoteEditorView(
                    draft: $newNoteDraft,
                    availableTargets: targets,
                    retainReason: newNoteRetainReason,
                    onPublish: { draft in
                        Task { @MainActor in
                            await publishMemoryNote(draft, store: store)
                            await loadCaseNotes(store: store)
                        }
                    },
                    onCancel: { showNewNoteEditor = false }
                )
                .frame(minWidth: 420, minHeight: 480)
            }
        }
        .sheet(isPresented: Binding(
            get: { writeConfirmModel != nil },
            set: { if !$0 { writeConfirmModel = nil } }
        )) {
            if let wm = writeConfirmModel {
                WriteConfirmView(
                    model: wm,
                    onConfirm: {
                        Task { @MainActor in await submitWriteBack(store: store) }
                    },
                    onCancel: { writeConfirmModel = nil },
                    onReopenWorkspace: {
                        Task { @MainActor in await reopenWorkspaceForVerification(store: store) }
                    }
                )
                .frame(minWidth: 440, minHeight: 380)
            }
        }
    }

    @ViewBuilder
    func attachLifecycle<Content: View>(
        to content: Content,
        accountKey: String,
        windowCommands: FachuanWindowCommandHandler,
        newDraft: @escaping (SessionScope) -> Void,
        messages: [CopilotMessage],
        statusKey: SessionStatusKey,
        reviewKey: ReviewResolutionKey?,
        pendingCount: Int,
        runningCount: Int
    ) -> some View {
        #if os(macOS)
        // 隐私遮罩（锁屏 / lockOnInactive 切后台 / 生物识别锁）任一成立即屏蔽 Spotlight 域，
        // 遮罩真正撤下才重建；iOS 切后台是 Spotlight 正常使用场景，不在此清索引。
        let spotlightShielded = model.biometricLock.shieldState(
            accountID: accountKey,
            sceneShielded: shouldShowPrivacyShield,
            deviceLocked: model.isMacScreenLocked
        ).isShielded
        #endif
        let base = attachProjectionCaches(
            to: content
                .background(WindowTokenAttachment(token: commandWindowToken))
                .focusedSceneValue(\.fachuanWindowCommands, isActive ? windowCommands : nil),
            messages: messages,
            statusKey: statusKey,
            reviewKey: reviewKey
        )
            .task {
                setupReviewModelsIfNeeded(store: store)
                async let o: Void = loadReviewOptionsIfNeeded()
                async let s: Void = store.loadSkills()
                async let m: Void = store.loadMcpServers()
                async let a: Void = store.loadGlobalApprovalMode()
                async let u: Void = store.loadUsage(days: 30)
                async let b: Void = store.loadBots()
                async let w: Void = store.loadWeChatIntake(limit: 20)
                _ = await (o, s, m, a, u, b, w)
                syncReviewScope(store: store)
            }
            .task(id: deadlineLoadKey(store: store, accountKey: accountKey)) {
                await reloadCaseDeadlines(store: store)
            }
            .onDisappear {
                store.flushDrafts()
                model.removePresence(token: presenceToken)
            }
            .onChange(of: scenePhase) { _, phase in
                if phase != .active {
                    store.flushDrafts()
                    model.biometricLock.noteBackgrounded(enabled: model.settings.biometricLockEnabled)
                    // 先 flush 再驱逐：锁屏/切后台后内存不再驻留对称密钥，解锁时按需从 Keychain 重取。
                    model.evictSensitiveMemoryKeys()
                    #if os(iOS)
                    PushNotificationManager.shared.scheduleBackgroundRefresh()
                    #endif
                } else {
                    model.biometricLock.noteBecameActive(
                        enabled: model.settings.biometricLockEnabled,
                        timeoutMinutes: model.settings.biometricLockTimeoutMinutes
                    )
                }
                appActive = phase == .active
                model.updatePresence(token: presenceToken, windowVisible: windowVisible,
                                     appActive: appActive, botVisible: isActive)
            }
            #if os(macOS)
            .onChange(of: spotlightShielded) { _, shielded in
                model.setSpotlightPrivacyShielded(shielded, accountID: accountKey)
            }
            #endif
            .onChange(of: model.networkMonitor.effectivePath) { oldPath, newPath in
                if oldPath == .unsatisfied, newPath == .satisfied {
                    let pending = Self.hasPendingWork(store)
                    recoveredContext = NetworkRecoveredContext(hadPendingWork: pending)
                    recoveryHideTask?.cancel()
                    let hideDelay: Duration = pending ? .seconds(4) : .seconds(2)
                    recoveryHideTask = Task { @MainActor in
                        try? await Task.sleep(for: hideDelay)
                        guard !Task.isCancelled else { return }
                        recoveredContext = nil
                    }
                    // 恢复只做只读核对；不自动重发 POST。
                    Task { await readOnlyRecheck(store: store, owner: store.draftOwner) }
                } else if newPath == .unsatisfied {
                    recoveredContext = nil
                    recoveryHideTask?.cancel()
                }
            }
            .onChange(of: isActive) { _, active in
                botVisible = active
                model.updatePresence(token: presenceToken, windowVisible: windowVisible,
                                     appActive: appActive, botVisible: active)
                if active {
                    model.updateBotSelection(sessionId: store.currentSessionId, streaming: store.isStreaming || store.hasActiveRuns)
                    // 从 Web 标签切回 Bot：显式令牌让 Composer 异步拿回第一响应者。
                    composerFocusTrigger = UUID()
                    // 期限只读快照：切回 Bot 时重拉一次，反映 Web 上的改动。
                    Task { @MainActor in await reloadCaseDeadlines(store: store) }
                }
            }
            .onAppear {
                appActive = scenePhase == .active
                botVisible = isActive
                model.updatePresence(token: presenceToken, windowVisible: windowVisible,
                                     appActive: appActive, botVisible: isActive)
                model.updateBotSelection(sessionId: store.currentSessionId, streaming: store.isStreaming || store.hasActiveRuns)
                if model.store === store, model.requestedOpenTaskCenter != nil {
                    model.taskMonitor?.requestRefresh()
                }
                #if os(macOS)
                // 遮罩在视图出现前已生效（如冷启动时锁屏）则补一次屏蔽；已撤下则恢复重建。
                model.setSpotlightPrivacyShielded(spotlightShielded, accountID: accountKey)
                #endif
            }

        let liveActivityKey = "\(runningCount):\(pendingCount)"
        base
            #if os(iOS)
            .onChange(of: liveActivityKey) { _, _ in
                LiveActivityCoordinator.shared.sync(
                    runningCount: runningCount,
                    pendingApprovals: model.taskMonitor?.pending.entries.values.filter(\.isActionable).count ?? 0,
                    accountTag: String(accountKey.prefix(8))
                )
            }
            #endif
            .onChange(of: model.requestedOpenTaskCenter) { _, trigger in
                if model.store === store, trigger != nil {
                    model.taskMonitor?.requestRefresh()
                }
            }
            .onChange(of: store.currentSessionId) { _, id in
                model.updateBotSelection(sessionId: id, streaming: store.isStreaming || store.hasActiveRuns)
                syncReviewScope(store: store)
            }
            .onChange(of: store.isStreaming) { _, streaming in
                model.updateBotSelection(sessionId: store.currentSessionId, streaming: streaming || store.hasActiveRuns)
                if !streaming { syncReviewScope(store: store) }
            }
            .onChange(of: store.hasActiveRuns) { _, hasRuns in
                model.updateBotSelection(sessionId: store.currentSessionId, streaming: store.isStreaming || hasRuns)
            }
            .onChange(of: store.messages.count) { _, _ in
                syncReviewScope(store: store)
            }
            .onChange(of: store.messages.map(\.serverId)) { _, _ in
                // 历史刷新/user 主键回填会改变 serverId 而不改 count，需重新解析权威轮次。
                syncReviewScope(store: store)
            }
            .onChange(of: store.noMoreHistory) { _, _ in
                syncReviewScope(store: store)
            }
            .onChange(of: store.selectedAgents) { _, _ in
                syncReviewScope(store: store)
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanNewSession)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: commandWindowToken,
                                                             isActive: isActive) else { return }
                newDraft(store.selectedScope)
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenTaskCenter)) { note in
                guard SessionWindowNotification.shouldHandle(notificationObject: note.object,
                                                             userInfo: note.userInfo,
                                                             windowToken: commandWindowToken,
                                                             isActive: isActive) else { return }
                model.taskMonitor?.requestRefresh()
            }
    }

    /// QUALITY §0 #5：仅在缓存输入变化时刷新投影缓存（独立修饰符避免主链类型推断超时）。
    /// 注意：读路径（`sessionStatusSnapshot` / `reviewScopeResolution`）始终先比 key，
    /// 未命中时同步回退计算，所以即使某一路 onChange 未触发也绝不会读旧值。
    func attachProjectionCaches<Content: View>(
        to content: Content,
        messages: [CopilotMessage],
        statusKey: SessionStatusKey,
        reviewKey: ReviewResolutionKey?
    ) -> some View {
        content
            .onAppear {
                refreshSessionStatusCache(store: store, key: statusKey)
                if let reviewKey { refreshReviewResolutionCache(store: store, messages: messages, key: reviewKey) }
            }
            .onChange(of: store.sessions) { _, _ in
                refreshSessionStatusCache(store: store)
            }
            .onChange(of: store.activeStreamingSessionIDs) { _, _ in
                refreshSessionStatusCache(store: store)
            }
            .onChange(of: model.taskMonitor?.pending) { _, _ in
                refreshSessionStatusCache(store: store)
            }
            .onChange(of: model.taskMonitor?.tasks) { _, _ in
                refreshSessionStatusCache(store: store)
            }
            .onChange(of: store.currentSessionId) { _, _ in
                refreshSessionStatusCache(store: store)
                refreshReviewResolutionCacheIfNeeded(store: store)
            }
            .onChange(of: store.isStreaming) { _, streaming in
                if !streaming { refreshReviewResolutionCacheIfNeeded(store: store) }
            }
            .onChange(of: store.isLoadingHistory) { _, _ in
                refreshReviewResolutionCacheIfNeeded(store: store)
            }
            .onChange(of: store.selectedBackend) { _, _ in
                refreshReviewResolutionCacheIfNeeded(store: store)
            }
            .onChange(of: store.selectedAgents) { _, _ in
                refreshReviewResolutionCacheIfNeeded(store: store)
            }
            .onChange(of: store.messages.count) { _, _ in
                refreshReviewResolutionCacheIfNeeded(store: store)
            }
            .onChange(of: store.messages.map(\.serverId)) { _, _ in
                refreshReviewResolutionCacheIfNeeded(store: store)
            }
            .onChange(of: store.noMoreHistory) { _, _ in
                refreshReviewResolutionCacheIfNeeded(store: store)
            }
            .onChange(of: reviewModel?.options) { _, _ in
                // maxLanes 变化会改变超限阻断判定；options 加载完成后刷新缓存。
                refreshReviewResolutionCacheIfNeeded(store: store)
            }
    }

    /// 仅已接线评审 API 且评审模型已建立时刷新范围缓存（period 早退，与旧 body 调用条件同口径）。
    func refreshReviewResolutionCacheIfNeeded(store: CopilotStore) {
        guard model.reviewSynthesisAPI != nil, reviewModel != nil else { return }
        refreshReviewResolutionCache(store: store)
    }

    var shouldShowPrivacyShield: Bool {
        #if os(macOS)
        // AUDIT P1-8：与主窗 / 菜单栏共用 `AppModel.isPrivacyShielded` 同源判据。
        return model.isPrivacyShielded
        #else
        return scenePhase != .active
        #endif
    }
}

#if os(macOS)
@MainActor
private var fachuanWindowTokenAssociationKey: UInt8 = 0

extension NSWindow {
    /// 当前窗口的 Bot 命令令牌：供 `FachuanCommands` 在 FocusedValue 不可用时按窗口兜底。
    var fachuanWindowToken: UUID? {
        get {
            (objc_getAssociatedObject(self, &fachuanWindowTokenAssociationKey) as? String)
                .flatMap(UUID.init(uuidString:))
        }
        set {
            objc_setAssociatedObject(self, &fachuanWindowTokenAssociationKey,
                                     newValue?.uuidString, .OBJC_ASSOCIATION_RETAIN_NONATOMIC)
        }
    }
}

/// 把当前 Bot 窗口令牌挂到所在 `NSWindow` 上（不改窗口 identifier，避免干扰系统状态恢复）。
struct WindowTokenAttachment: NSViewRepresentable {
    let token: UUID

    func makeNSView(context: Context) -> TokenView {
        let view = TokenView(frame: .zero)
        view.token = token
        return view
    }

    func updateNSView(_ nsView: TokenView, context: Context) {
        nsView.token = token
        nsView.attach()
    }

    static func dismantleNSView(_ nsView: TokenView, coordinator: ()) {
        nsView.detach()
    }

    final class TokenView: NSView {
        var token: UUID?

        override init(frame frameRect: NSRect) {
            super.init(frame: frameRect)
        }

        required init?(coder: NSCoder) {
            fatalError("init(coder:) has not been implemented")
        }

        override func viewDidMoveToWindow() {
            super.viewDidMoveToWindow()
            attach()
        }

        func attach() {
            guard let token, let window else { return }
            window.fachuanWindowToken = token
        }

        func detach() {
            guard let token, let window, window.fachuanWindowToken == token else { return }
            window.fachuanWindowToken = nil
        }
    }
}
#else
struct WindowTokenAttachment: View {
    let token: UUID
    var body: some View { EmptyView() }
}
#endif
