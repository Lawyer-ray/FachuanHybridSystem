import CoreSpotlight
import Foundation
import FachuanKit
import FachuanKitUI
#if os(macOS)
import AppKit
#endif

/// 同一 AppModel 自动检查的并发去重闸门（主线程隔离，进/出成对清理）。
@MainActor
private enum AutoUpdateCheckGate {
    static var inFlight: Set<ObjectIdentifier> = []
}

extension AppModel {
    // MARK: - Shell settings & notifications

    var lastSessionId: String? { store?.lastDraftKey?.sessionID }

    func selectSession(_ id: String) async { await store?.selectSession(id) }

    func postNotification(title: String, body: String, userInfo: [String: String] = [:]) {
        guard user != nil, settings.notificationsEnabled else { return }
        let id = UUID().uuidString
        notificationIDs.append(id)
        notificationSink.post(title: title, body: body, identifier: id, userInfo: userInfo)
    }

    /// 设置页显式请求系统通知授权（走注入 sink，授权结束后由设置页刷新三态回显）。
    func requestNotificationPermission() async {
        await notificationSink.requestAuthorization()
    }

    // MARK: - NOW-2：回答完成 / 审批到达 / 提问到达三类通知

    /// 当前是不是「应用在前台且正在看这个会话」（温和跳过回答完成提醒用）。
    /// 判据与 TaskMonitor 的 `isForeground` 同源：任一窗口 presence 为 appActive && botVisible，
    /// 且主 store 当前选中该 session。| 多个窗口时只要有一个在会话页即算在看。
    func isViewingSessionInForeground(_ sessionId: String, in store: CopilotStore) -> Bool {
        let seeingBot = monitorPresence.values.contains { $0.appActive && $0.botVisible && $0.windowVisible }
        guard seeingBot else { return false }
        return self.store?.currentSessionId == sessionId || store.currentSessionId == sessionId
    }

    /// 回答完成/失败/停止通知（固定通用文案，绝不带正文/提问/标题）。
    /// - 闸控：登录态 + 账号代次匹配 + `notificationsEnabled`；
    /// - 去重：同账号 + 会话 + runId 只提醒一次；
    /// - 前台跳过：应用在前台且正在看该会话时不打扰（后台完成/切到其它会话才提醒）。
    func notifyRunFinished(_ notice: RunFinishNotice, from store: CopilotStore, accountID: String, epoch: UUID) {
        guard loginEpoch == epoch, monitorAccountID == accountID, user != nil,
              settings.notificationsEnabled, isOwnedStore(store) else { return }
        if isViewingSessionInForeground(notice.sessionId, in: store) { return }
        let key = AppNoticeCopy.answerDedupeKey(accountID: accountID, sessionId: notice.sessionId, runId: notice.runId)
        guard noticeDedup.insert(key) else { return }
        let kind = AppNoticeCopy.answerKind(notice.outcome)
        postNotification(
            title: AppNoticeCopy.answerTitle(notice.outcome),
            body: AppNoticeCopy.answerBody(notice.outcome),
            userInfo: [
                "sessionId": notice.sessionId,
                "accountID": accountID,
                "noticeID": key,
                "kind": kind,
            ]
        )
    }

    /// 审批/提问 SSE 到达通知（固定通用文案，不写工具名/参数/提问正文/案名/文件名）。
    /// 高优先级：不去重视图前台跳过，仅去重（SSE 重放同一 itemID 不重发）；
    /// 退出登录 / 处理完成后清理对应去重键，新 itemID 再次到达仍会提醒。
    func notifyPendingArrived(_ event: PendingEvent, accountID: String, epoch: UUID) {
        guard loginEpoch == epoch, monitorAccountID == accountID, user != nil,
              settings.notificationsEnabled else { return }
        if let approval = event.approval {
            let itemID = approval.approvalId.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !itemID.isEmpty else { return }
            emitPendingNotice(kind: .approval, itemID: itemID, sessionId: event.sessionId ?? approval.sessionId, accountID: accountID)
        } else if let question = event.question {
            let itemID = question.questionId.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !itemID.isEmpty else { return }
            emitPendingNotice(kind: .question, itemID: itemID, sessionId: event.sessionId ?? question.sessionId, accountID: accountID)
        }
    }

    private func emitPendingNotice(kind: PendingKind, itemID: String, sessionId: String?, accountID: String) {
        guard let sessionId, !sessionId.isEmpty else { return }
        let key = AppNoticeCopy.pendingDedupeKey(accountID: accountID, kind: kind, sessionId: sessionId, itemID: itemID)
        guard noticeDedup.insert(key) else { return }
        postNotification(
            title: AppNoticeCopy.pendingTitle(kind),
            body: AppNoticeCopy.pendingBody(kind),
            userInfo: [
                "sessionId": sessionId,
                "accountID": accountID,
                "noticeID": key,
                "kind": kind.rawValue,
                "itemID": itemID,
            ]
        )
    }

    /// 待办处理完成后移除对应去重键（若后续同 ID 又被服务端重新激活可再提醒）。
    func clearPendingNoticeDedupe(kind: PendingKind, itemID: String, sessionID: String?, accountID: String) {
        guard let sessionID, !sessionID.isEmpty else { return }
        let key = AppNoticeCopy.pendingDedupeKey(accountID: accountID, kind: kind, sessionId: sessionID, itemID: itemID)
        noticeDedup.remove(key)
    }

    // MARK: - NOW-3：运行中防睡眠

    /// 活跃 run 数变化（主窗 + 独立办案窗口）：汇总 > 0 时持有 `idleSystemSleepDisabled` 断言，
    /// 全部结束/退登/删会话/账号交接时立即释放；状态机幂等，不重复 begin/end。
    func updateActiveRuns(store: CopilotStore, count: Int, accountID: String, epoch: UUID) {
        guard loginEpoch == epoch, monitorAccountID == accountID else { return }
        let key = ObjectIdentifier(store)
        if count > 0 {
            activeRunsByStore[key] = count
        } else {
            activeRunsByStore.removeValue(forKey: key)
        }
        powerAssertion.update(activeRuns: activeRunsByStore.values.reduce(0, +))
    }

    /// 只在用户打开通知开关时请求系统授权；关闭开关不弹窗。
    func notificationsSettingChanged(_ enabled: Bool) {
        guard enabled else { return }
        Task { [notificationSink] in await notificationSink.requestAuthorization() }
    }

    /// MAC-R1-006：`notificationsEnabled` 默认 true，但旧版登录后只注册 APNs、从未请求本地通知授权，
    /// 默认状态下任务完成通知静默丢弃。登录 attach 时若开关开启且系统仍为 `.notDetermined` 请求一次；
    /// 已允许/已拒绝/非 App 宿主（测试进程）不弹窗、不重复请求（幂等）。
    func requestInitialNotificationAuthorizationIfNeeded() {
        guard settings.notificationsEnabled, !attemptedInitialNotificationAuthorization else { return }
        attemptedInitialNotificationAuthorization = true
        let sink = notificationSink
        Task { [weak self] in
            guard await sink.authorizationState() == .notDetermined else { return }
            guard let self, self.user != nil, self.settings.notificationsEnabled else { return }
            await sink.requestAuthorization()
        }
    }

    // MARK: - Settings open request (⌘, / 菜单栏工作台)

    /// MAC-R1-002：`⌘,` 在无主窗口时 `openWindow(id: "main")` 与通知同一 runloop，新窗口未建好会丢通知。
    /// 改写入持久请求标记；主窗口 `AppRootView` 出现（`onAppear`）或收到变更（`onChange`）时消费一次。
    func requestOpenSettings() {
        pendingOpenSettings = UUID()
    }

    /// 消费待打开的设置请求；一次请求只消费一次（首个出现的窗口拿到后立即清零）。
    @discardableResult
    func consumeOpenSettingsRequest() -> Bool {
        guard pendingOpenSettings != nil else { return false }
        pendingOpenSettings = nil
        return true
    }

    // MARK: - Application-level TaskMonitor & routing

    func updatePresence(token: UUID, windowVisible: Bool, appActive: Bool, botVisible: Bool) {
        let presence = TaskPresence(token: token, windowVisible: windowVisible, appActive: appActive, botVisible: botVisible)
        monitorPresence[token] = presence
        taskMonitor?.updatePresence(presence)
    }

    func removePresence(token: UUID) {
        monitorPresence.removeValue(forKey: token)
        taskMonitor?.removePresence(token: token)
    }

    func updateBotSelection(sessionId: String?, streaming: Bool) {
        taskMonitor?.updateBotSelection(sessionID: sessionId, streaming: streaming)
    }

    /// 通知点击/受限深链：必须经过登录态、账号匹配和会话所有权核验，只导航，不审批不执行。
    func handleNotificationTap(userInfo: [String: String]) {
        guard let sessionId = userInfo["sessionId"]?.trimmingCharacters(in: .whitespacesAndNewlines),
              !sessionId.isEmpty, !sessionId.contains("/") else { return }
        guard let accountID = userInfo["accountID"], !accountID.isEmpty else { return }
        guard user != nil, let store else {
            pendingRoute = (accountID: accountID, sessionId: sessionId)
            return
        }
        guard accountID == monitorAccountID else { return }
        let epoch = loginEpoch
        Task { [weak self] in
            guard let self, self.loginEpoch == epoch, self.store === store, self.user != nil else { return }
            if !store.sessions.contains(where: { $0.sessionId == sessionId }) {
                await store.loadSessions()
                guard self.loginEpoch == epoch, self.store === store else { return }
            }
            let known = store.sessions.contains { $0.sessionId == sessionId }
                || self.taskMonitor?.tasks.contains { $0.sessionId == sessionId && $0.verification == .verifiedTask } == true
            guard known else { return }
            self.requestedTab = (UUID(), true)
            await store.selectSession(sessionId)
        }
    }

    /// Bot ↔ Web Tab 安全跳转：仅接受站内相对路径（以 `/` 开头且非 `//`）。
    func openInWeb(path: String) {
        let trimmed = path.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.hasPrefix("/"), !trimmed.hasPrefix("//"), !trimmed.contains("\\") else { return }
        requestedWebPath = (UUID(), trimmed)
        requestedTab = (UUID(), false)
    }

    /// `fachuan://` 与 LaunchServices `file://` 外部唤起入口：只做导航或带入附件，不直接审批、删除或写回。
    /// 未登录 / 尚未就绪时先入队，`attach` 成功后补消费；`fachuan://menubar/*` 由 `handleMenuBarDeepLink` 先行分流，其余交 `FachuanDeepLink`。
    func handleOpenURL(_ url: URL) {
        enqueueOpenURLs([url])
    }

    func enqueueOpenURLs(_ urls: [URL]) {
        let files = urls.filter(\.isFileURL)
        let links = urls.filter { !$0.isFileURL }
        for link in links {
            if handleMenuBarDeepLink(link) { continue }
            guard let destination = FachuanDeepLink.parse(link) else { continue }
            enqueueOpenEvent(.destination(destination))
        }
        guard !files.isEmpty else { return }
        Task.detached(priority: .userInitiated) {
            let intake = AttachmentIntake.load(from: files)
            await MainActor.run { [weak self] in
                self?.acceptAttachmentIntake(intake)
            }
        }
    }

    private var isReadyForOpenEvents: Bool {
        user != nil && store != nil && monitorAccountID != nil
    }

    private func enqueueOpenEvent(_ event: PendingOpenEvent) {
        guard isReadyForOpenEvents else {
            pendingOpenEvents.append(event)
            return
        }
        consume(event)
    }

    private func acceptAttachmentIntake(_ intake: AttachmentIntake.Result) {
        if !intake.rejected.isEmpty {
            attachmentRejectionNotice = intake.rejected.joined(separator: "；")
        }
        guard !intake.loaded.isEmpty else { return }
        enqueueOpenEvent(.attachments(intake.loaded))
    }

    private func consume(_ event: PendingOpenEvent) {
        switch event {
        case .attachments(let attachments):
            ingestEcosystemAttachments(attachments)
        case .destination(let destination):
            consume(destination)
        }
    }

    private func consume(_ destination: FachuanDeepLink.Destination) {
        switch destination {
        case .taskCenter:
            requestedTab = (UUID(), true)
            requestedOpenTaskCenter = UUID()
        case .session(let sessionId):
            guard let accountID = monitorAccountID else { return }
            handleNotificationTap(userInfo: ["sessionId": sessionId, "accountID": accountID])
        case .caseDetail(let id):
            openInWeb(path: "/cases/\(id)")
        case .contractDetail(let id):
            // 前端合同/项目详情规范路由是 `/projects/:id`（`frontend/src/app/paths.ts`）。
            openInWeb(path: "/projects/\(id)")
        case .web(let path):
            openInWeb(path: path)
        case .wechatIntake:
            requestedTab = (UUID(), true)
            requestedOpenTaskCenter = UUID()
        case .newChat:
            requestedTab = (UUID(), true)
            store?.startDraft(scope: .chat)
        case .newChatPrefill(let prefill):
            // 外部深链只带入纯文本草稿，绝不自动发送；先开新本地稿，旧稿留在本地稿列表不覆盖。
            requestedTab = (UUID(), true)
            guard let store else { return }
            store.startDraft(scope: .chat)
            if !prefill.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                store.setDraftText(prefill, for: store.draftOwner)
            }
        case .shareIntake(let batchID):
            guard let batch = AppGroupHandoff.consumeBatch(batchID: batchID) else { return }
            routeSharedBatch(batch)
        }
    }

    func drainPendingOpenEvents() {
        syncWidgetSnapshot()  // MAC-13：登录 attach 后写小组件快照（并同步 Dock 角标）
        consumePendingMenuBarDeepLink()  // MAC-13/14：补消费冷启动挂起的 fachuan://menubar/* 深链
        guard isReadyForOpenEvents, !pendingOpenEvents.isEmpty else { return }
        let events = pendingOpenEvents
        pendingOpenEvents.removeAll()
        for event in events { consume(event) }
    }

    func clearPendingOpenEvents() {
        pendingOpenEvents.removeAll()
    }

    /// 供全局热键悬浮窗 / Siri 快捷指令 / macOS Services / Share Extension 统一带入提问。
    func ingestEcosystemPrompt(_ text: String, autoSend: Bool) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let store else { return }
        let owner = store.draftOwner
        let existing = store.draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
        let merged = existing.isEmpty ? trimmed : existing + "\n" + trimmed
        store.setDraftText(merged, for: owner)
        if autoSend, store.isScopeConfirmed, !store.isStreaming, !store.isSubmitting, !store.isCreatingSession {
            store.submit(store.intent())
        }
        requestedTab = (UUID(), true)
        #if os(macOS)
        NSApp?.activate()
        #endif
    }

    /// 供 Share Extension / macOS Services / Dock 拖入带入受检附件；未登录时入队，登录后补消费。
    func ingestEcosystemAttachments(_ attachments: [OutgoingAttachment]) {
        guard !attachments.isEmpty else { return }
        guard let store else {
            enqueueOpenEvent(.attachments(attachments))
            return
        }
        store.addAttachments(attachments, for: store.draftOwner)
        requestedTab = (UUID(), true)
        #if os(macOS)
        NSApp?.activate()
        #endif
    }

    // MARK: - Quick Entry 2.0（速问面板：最近会话 / 随速问附件 / 草稿带入）

    /// 速问「最近 5 个会话」：仅已登录且未处于隐私遮罩时返回；排除本机归档与服务端归档，
    /// 按 `updatedAt` 倒序（与侧栏/命令面板同一排序口径）。
    func quickAskRecentSessions(limit: Int = QuickAskRecentSessions.defaultLimit) -> [QuickAskRecentSession] {
        guard user != nil, !isPrivacyShielded, let store else { return [] }
        let rawKey = store.draft.key.account.identifier.trimmingCharacters(in: .whitespacesAndNewlines)
        let archived = SessionLocalStore(accountKey: rawKey.isEmpty ? "anonymous" : rawKey).load().archivedIDs
        return QuickAskRecentSessions.pick(store.sessions, archivedIDs: archived, limit: limit)
    }

    /// 点击速问「最近会话」：只做导航——切到已在列表核验过的既有会话并唤起主窗，
    /// 绝不自动发送，也不把速问输入内容写入目标会话草稿（避免误发到旧会话）。
    func openQuickAskRecentSession(_ sessionId: String) async {
        let id = sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !id.isEmpty, !id.contains("/"), user != nil, !isPrivacyShielded, let store else { return }
        if !store.sessions.contains(where: { $0.sessionId == id }) {
            await store.loadSessions()
            guard self.store === store, self.user != nil, !self.isPrivacyShielded,
                  store.sessions.contains(where: { $0.sessionId == id }) else { return }
        }
        requestedTab = (UUID(), true)
        #if os(macOS)
        OpenEventBridge.shared.showMainWindow()
        #endif
        await store.selectSession(id)
    }

    /// Quick Entry 2.0：速问把文本与随速问带入的附件一起写入当前草稿（或直接发送）。
    /// 附件在视图侧已过 `AttachmentIntake` 白名单/体量预检，此处再截断到 `maxCount`；
    /// 文本仍复用 `ingestEcosystemPrompt`，既有「直接发送 / 带入草稿」语义不变。
    func ingestEcosystemDraft(text: String, attachments: [OutgoingAttachment], autoSend: Bool) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty || !attachments.isEmpty, let store else { return }
        let bounded = Array(attachments.prefix(AttachmentIntake.maxCount))
        if !bounded.isEmpty {
            store.addAttachments(bounded, for: store.draftOwner)
        }
        if !trimmed.isEmpty {
            ingestEcosystemPrompt(trimmed, autoSend: false)
        } else {
            requestedTab = (UUID(), true)
            #if os(macOS)
            NSApp?.activate()
            #endif
        }
        guard autoSend, !trimmed.isEmpty, store.isScopeConfirmed, !store.isStreaming,
              !store.isSubmitting, !store.isCreatingSession else { return }
        // 自动发送与 `canDirectSend` 同口径：超限附件不提交（草稿保留，用户可删减后重发）。
        guard store.draft.attachments.count <= AttachmentIntake.maxCount else { return }
        store.submit(store.intent())
    }

    // MARK: - Privacy, cache, Spotlight, Handoff, appearance & updates

    func clearOfflineCache() async {
        if let account = currentAccount {
            await cacheStore.clear(for: account)
        }
        await store?.clearOfflineCache()
    }

    /// 系统锁屏/解锁的唯一内存态处理：通知回调与壳层单测共用，测试不再广播系统通知。
    func applyMacScreenLockState(_ locked: Bool) {
        #if os(macOS)
        isScreenLocked = locked
        syncWidgetSnapshot()
        #endif
        guard locked else { return }
        menuBarStore?.clearSensitiveContentForPrivacyShield()
        biometricLock.noteBackgrounded(enabled: settings.biometricLockEnabled, immediateLock: true)
        evictSensitiveMemoryKeys()
    }

    /// 屏锁 / 切后台 / 生物识别锁生效时驱逐内存里的对称密钥（缓存 + 草稿）。
    /// 磁盘密文与 Keychain 项保留，解锁后读写按需重取；仅在确实会要求重新解锁（生物识别锁或
    /// 切后台遮罩）时生效，避免普通切窗多一次 Keychain 读取。
    func evictSensitiveMemoryKeys() {
        handlePrivacyShieldActivated()
        guard settings.biometricLockEnabled || settings.lockOnInactive else { return }
        if let account = currentAccount {
            Task { [cacheStore] in await cacheStore.evictKey(for: account) }
        }
        (activeDraftStorage as? ProtectedDraftStorage)?.evictMemoryKeys()
    }

    /// 账号注销 / 清除本机数据：销毁当前账号的缓存与草稿密文及 Keychain 密钥。
    /// 注意：普通退登保留加密草稿（既有契约：同账号重登恢复草稿），此方法供显式清本机数据路径调用。
    func destroyLocalEncryptedData() async throws {
        guard let account = currentAccount else { return }
        await cacheStore.destroyKey(for: account)
        if let drafts = activeDraftStorage as? ProtectedDraftStorage {
            try drafts.wipe(for: account)
        }
    }

    func spotlightSettingChanged(_ enabled: Bool) {
        guard let accountID = monitorAccountID, let rows = store?.sessions else {
            spotlightIndexer.clearAll()
            return
        }
        spotlightIndexer.sync(sessions: rows, accountID: accountID, enabled: enabled)
    }

    /// 隐私遮罩（系统锁屏 / 切后台遮挡 / 生物识别锁）出现与撤下时同步 Spotlight 域。
    /// 遮罩期间只清当前账号域并拦截后续写回；遮罩真正撤下后才重建。
    func setSpotlightPrivacyShielded(_ shielded: Bool, accountID: String) {
        guard accountID == monitorAccountID else { return }
        if shielded {
            spotlightIndexer.maskForLock(accountID: accountID)
        } else {
            spotlightIndexer.resume(
                sessions: store?.sessions ?? [],
                accountID: accountID,
                enabled: settings.spotlightIndexingEnabled
            )
        }
    }

    func handleSpotlightActivity(_ activity: NSUserActivity) {
        guard activity.activityType == CSSearchableItemActionType,
              let raw = activity.userInfo?[CSSearchableItemActivityIdentifier] as? String,
              let parsed = SpotlightIndexer.parseIdentifier(raw) else { return }
        handleNotificationTap(userInfo: ["accountID": parsed.accountID, "sessionId": parsed.sessionID])
    }

    func handleHandoffActivity(_ activity: NSUserActivity) {
        guard let route = HandoffCoordinator.extractSessionRoute(from: activity) else { return }
        handleNotificationTap(userInfo: ["accountID": route.accountID, "sessionId": route.sessionID])
    }

    /// 更新检查返回三态结果（不再压成 String），设置页据此区分「已是最新 / 有新版」与「失败 + 重试」。
    func checkForUpdates(currentVersion: String) async -> AppUpdateCheckResult {
        // AUDIT P1-7：Web 地址非法时不使用占位 URL（Release 下即生产默认地址），fail-closed。
        guard webURLIssue == nil else { return .unavailable(reason: "Web 地址配置无效，请先在设置中修正") }
        let feedURL = webURL.appending(path: "releases/apple-appcast.json")
        let checker = AppUpdateChecker(feedURL: feedURL, session: session)
        return await checker.check(currentVersion: currentVersion)
    }

    /// iOS 启动（登录后）自动检查更新（AUDIT P3-1）：24h 节流 + 并发去重 + 失败静默。
    ///
    /// - 仅在 `settings.autoCheckUpdates == true` 且从未检查或距上次已满 24h 时发起；
    /// - 同一 AppModel 已有检查在途时直接跳过（并发/重复触发不发第二个请求）；
    /// - 无论成功 / 失败（含 `webURLIssue` fail-closed）都写回 `settings.lastUpdateCheckAt`，
    ///   避免每次启动重复尝试；取消（如退登/视图销毁）不计入检查，保留下次重试机会；
    /// - 不弹错误、不写任何 UI 状态。
    ///
    /// macOS 由 Sparkle 自行周期检查，不调用此函数（入口在 `FachuanApp` 的 iOS 分支）。
    /// - Parameters:
    ///   - now: 当前时间（默认 `Date()`；测试可注入以验证 24h 边界）。
    ///   - currentVersion: 当前短版本号（默认 `AppVersionInfo.current.shortVersion`）。
    /// - Returns: 实际发起检查时的三态结果；未到时间 / 开关关闭 / 并发在途 / 任务取消时返回 nil。
    @discardableResult
    func autoCheckForUpdatesIfDue(
        now: Date = Date(),
        currentVersion: String = AppVersionInfo.current.shortVersion
    ) async -> AppUpdateCheckResult? {
        let key = ObjectIdentifier(self)
        guard !AutoUpdateCheckGate.inFlight.contains(key) else { return nil }
        guard AppAutoUpdatePolicy.shouldCheck(
            now: now,
            lastCheckAt: settings.lastUpdateCheckAt,
            autoCheckUpdates: settings.autoCheckUpdates
        ) else { return nil }
        AutoUpdateCheckGate.inFlight.insert(key)
        defer { AutoUpdateCheckGate.inFlight.remove(key) }

        let result = await checkForUpdates(currentVersion: currentVersion)
        // 任务被取消（退登 / 视图销毁）不算一次真实尝试，不写时间戳以便下次启动仍可检查。
        guard !Task.isCancelled else { return nil }
        settings.lastUpdateCheckAt = now
        return result
    }

    func applyAppearance() {
        #if os(macOS)
        // 高对比度开关开启时保留 .accessibilityHighContrast* 变体，不写死 .aqua / .darkAqua。
        let highContrast = NSWorkspace.shared.accessibilityDisplayShouldIncreaseContrast
        let name = FachuanSystemAppearance.name(for: settings.appearance, increaseContrast: highContrast)
        NSApp.appearance = name.flatMap { NSAppearance(named: $0) }
        #endif
    }
}

// MARK: - Quick Entry 2.0 纯逻辑（速问面板：最近会话 / 听写 / 草稿附件）

/// 速问「最近会话」行：只携带界面展示所需的会话 ID 与标题。
struct QuickAskRecentSession: Identifiable, Equatable, Sendable {
    let id: String
    let title: String
}

enum QuickAskRecentSessions {
    static let defaultLimit = 5

    /// 取最近 N 个可打开会话：按 `updatedAt` 倒序（复用 `SessionFilter.sortedByUpdatedAtDesc` 口径），
    /// 过滤空 sessionId、本机归档（`archivedIDs`）与服务端归档（`status == "archived"`），
    /// 同 ID 去重保留首次出现；标题为空时回退「新会话」（对齐侧栏/命令面板 `displayTitle`）。
    static func pick(
        _ sessions: [AgentSession],
        archivedIDs: Set<String> = [],
        limit: Int = defaultLimit
    ) -> [QuickAskRecentSession] {
        guard limit > 0 else { return [] }
        var seen = Set<String>()
        let active = sessions.filter { session in
            let id = session.sessionId.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !id.isEmpty, !archivedIDs.contains(id), session.status != "archived" else { return false }
            return seen.insert(id).inserted
        }
        return SessionFilter.sortedByUpdatedAtDesc(active)
            .prefix(limit)
            .map { session in
                let trimmed = session.title.trimmingCharacters(in: .whitespacesAndNewlines)
                return QuickAskRecentSession(
                    id: session.sessionId,
                    title: trimmed.isEmpty ? "新会话" : trimmed
                )
            }
    }
}

enum QuickAskDictation {
    /// 录音中始终允许停止；未录音时要求已登录且未被隐私锁遮罩。
    static func canToggle(isPrivacyBlocked: Bool, isLoggedIn: Bool, isRecording: Bool) -> Bool {
        if isRecording { return true }
        return isLoggedIn && !isPrivacyBlocked
    }

    static func accessibilityLabel(isRecording: Bool) -> String {
        isRecording ? "停止语音听写" : "语音听写"
    }

    static func helpText(isRecording: Bool) -> String {
        isRecording ? "点击停止语音听写" : "语音听写输入"
    }
}

enum QuickAskDraftPolicy {
    /// 有文本或有附件任一项即可「带入草稿」。
    static func hasContent(text: String, attachments: [OutgoingAttachment]) -> Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !attachments.isEmpty
    }

    /// 「直接发送」可用态：有非空正文（附件不能单独成信，对齐 `OutgoingBuilder.validate` 的「请输入消息」）
    /// + 归属已确认 + 非流式/提交/建会话中 + 运行态不阻断发送。
    static func canAutoSend(
        text: String,
        attachments: [OutgoingAttachment],
        isScopeConfirmed: Bool,
        isStreaming: Bool,
        isSubmitting: Bool,
        isCreatingSession: Bool,
        runStatusBlocksSend: Bool
    ) -> Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && attachments.count <= AttachmentIntake.maxCount
            && isScopeConfirmed
            && !isStreaming
            && !isSubmitting
            && !isCreatingSession
            && !runStatusBlocksSend
    }
}

enum QuickAskAttachmentDraft {
    /// 把新附件并入速问本地待发列表：按 id 去重；超过 `maxCount` 的多余项忽略并返回原因（不静默丢弃）。
    static func merge(
        existing: [OutgoingAttachment],
        incoming: [OutgoingAttachment],
        maxCount: Int = AttachmentIntake.maxCount
    ) -> (attachments: [OutgoingAttachment], rejected: [String]) {
        var merged = existing
        var rejected: [String] = []
        for file in incoming {
            if merged.contains(where: { $0.id == file.id }) { continue }
            if merged.count >= maxCount {
                rejected.append("一次最多添加 \(maxCount) 个附件，多余文件已忽略。")
                break
            }
            merged.append(file)
        }
        return (merged, rejected)
    }
}
