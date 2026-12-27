import SwiftUI
import FachuanKit
import FachuanKitUI
#if os(macOS)
import AppKit
import ObjectiveC
#endif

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

    /// 单次扫描会话与任务状态，同时产出互斥的待处理与运行中会话集合（待处理 > 运行中），
    /// 避免流式每 33ms 渲染时重复遍历数百条 `store.sessions`。
    func sessionStatusIDs() -> (pending: Set<String>, running: Set<String>) {
        var pending = Set<String>()
        var running = store.activeStreamingSessionIDs
        if let monitor = model.taskMonitor {
            for entry in monitor.pending.entries.values where entry.isActionable {
                let sid = entry.key.sessionID
                if !sid.isEmpty { pending.insert(sid) }
            }
            for task in monitor.tasks where task.verification == .verifiedTask && !task.sessionId.isEmpty {
                if task.state == .queued {
                    pending.insert(task.sessionId)
                } else if task.state == .running {
                    running.insert(task.sessionId)
                }
            }
        }
        for session in store.sessions {
            if SessionFilter.isPending(session) {
                pending.insert(session.sessionId)
            } else if SessionFilter.isRunning(session) {
                running.insert(session.sessionId)
            }
        }
        // 状态优先级统一（待处理 > 运行中）：两集合在源头就互斥，行内点、命令面板、
        // 快捷筛选与底部/实时活动计数自然同口径，不会同一条会话既算待处理又算运行中。
        running.subtract(pending)
        return (pending, running)
    }

    var pendingSessionIDs: Set<String> { sessionStatusIDs().pending }

    var runningSessionIDs: Set<String> { sessionStatusIDs().running }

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
        let base = content
            .background(WindowTokenAttachment(token: commandWindowToken))
            .focusedSceneValue(\.fachuanWindowCommands, isActive ? windowCommands : nil)
            .task {
                setupReviewModelsIfNeeded(store: store)
                async let o: Void = loadReviewOptionsIfNeeded()
                async let s: Void = store.loadSkills()
                async let u: Void = store.loadUsage(days: 30)
                async let b: Void = store.loadBots()
                async let w: Void = store.loadWeChatIntake(limit: 20)
                _ = await (o, s, u, b, w)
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
