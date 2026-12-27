import Foundation
import Observation

// macOS 菜单栏工作台状态机（Phase 1）：三页签数据、轮询、计数汇总与账号交接清场。
// 只依赖 `MenuBarDomainAPI`，不直接持有 AppModel / CopilotStore；单测用 Mock API。

@MainActor
@Observable
public final class MenuBarWorkbenchStore {
    let api: any MenuBarDomainAPI
    public let config: MenuBarWorkbenchConfig
    public let account: AccountNamespace
    /// 本机剪贴板桥（AUDIT P1-5）：生产默认 `MenuBarClipboardBridge.system`，单测注入替身。
    @ObservationIgnored let clipboard: MenuBarClipboardBridge

    // 全局 / 反馈
    public internal(set) var selectedTab: MenuBarTab = .courtSms
    /// 任何直接写 `lastError` 都先清掉旧的重试槽（避免异常路径留下陈旧动作被「重试」误重放）；
    /// 需要专属重试时一律走 `recordFailure(_:retry:)`，它在赋值之后写入新槽。
    public internal(set) var lastError: String? {
        didSet { if lastError != oldValue { lastFailureRetry = nil } }
    }
    public internal(set) var lastInfo: String?
    public internal(set) var isRefreshingCounts = false

    // 顶栏计数
    public internal(set) var courtSmsManualCount = 0
    public internal(set) var inboxCounts = InboxCounts()
    public internal(set) var paymentPendingCount = 0
    public internal(set) var invoicePendingCount = 0

    // 法院短信
    public internal(set) var courtSmsCapability: CourtSmsCollectCapability?
    public internal(set) var courtSmsCollect = CourtSmsCollectState()
    public internal(set) var courtSmsItems: [CourtSmsItem] = []
    public internal(set) var courtSmsTotal = 0
    public internal(set) var courtSmsFlow = CourtSmsFlowState()
    public internal(set) var courtSmsDetail: CourtSmsDetail?
    public internal(set) var courtSmsMaxStage = 0
    public internal(set) var isLoadingCourtSms = false
    public internal(set) var isLoadingCourtSmsCapability = false
    public internal(set) var courtSmsCaseOptions: [CourtSmsCaseOption] = []
    public internal(set) var isLoadingCourtSmsCaseOptions = false

    // 收件箱
    public internal(set) var inboxMessages: [InboxMessageRow] = []
    public internal(set) var inboxDetail: InboxMessageDetail?
    public internal(set) var inboxSelectedMessageId: Int?
    public internal(set) var inboxContractMatch: InboxContractMatch?
    public internal(set) var inboxReturnedFilings: [Int: ReturnedFiling] = [:]
    public internal(set) var inboxNextCursor: String?
    public internal(set) var inboxSourceFilter: MenuBarInboxSourceFilter = .all
    public internal(set) var inboxUnreadOnly = false
    public internal(set) var inboxSearch = ""
    public internal(set) var isLoadingInbox = false
    public internal(set) var isLoadingMoreInbox = false
    public internal(set) var isLoadingInboxDetail = false
    public internal(set) var isSyncingInbox = false
    public internal(set) var inboxActionKeys: Set<String> = []
    public internal(set) var lastArchiveResult: ArchiveMessageResult?
    public internal(set) var lastSubmitToSmsResult: SubmitToSmsResult?

    // 收款 / 发票
    public internal(set) var paymentIntakes: [PaymentIntakeItem] = []
    public internal(set) var invoiceIntakes: [InvoiceIntakeItem] = []
    public internal(set) var financeFilter: MenuBarFinanceFilter = .all
    public internal(set) var financeSelection: MenuBarFinanceSelection?
    public internal(set) var isLoadingFinance = false
    public internal(set) var isSyncingFinance = false
    public internal(set) var financeBusyKeys: Set<String> = []
    public internal(set) var recentlyConfirmedInvoices: [ConfirmedInvoice] = []
    public internal(set) var paymentSelectableContracts: [SelectableContract] = []
    public internal(set) var invoiceSelectableContracts: [SelectableContract] = []
    public internal(set) var paymentContractSearch = ""
    public internal(set) var invoiceContractSearch = ""

    /// 登录代次 / 失效令牌：`invalidate` 后旧请求与旧轮询的迟到回执一律丢弃。
    @ObservationIgnored var generation: UInt64 = 0
    /// 面板是否处于前台可见：`false` 时 `pauseForHidden` 停掉后台轮询，重新展开由 UI 恢复。
    @ObservationIgnored var isPanelVisible = true
    @ObservationIgnored var collectEpoch: UInt64 = 0
    @ObservationIgnored var detailEpoch: UInt64 = 0
    @ObservationIgnored var collectTask: Task<Void, Never>?
    @ObservationIgnored var detailTask: Task<Void, Never>?
    /// 周期静默刷新任务（AUDIT P2-7）：仅在面板可见时活着，生命周期与 `pauseForHidden` / `resumeAfterVisible` 绑定。
    @ObservationIgnored var periodicRefreshTask: Task<Void, Never>?
    @ObservationIgnored var periodicRefreshEpoch: UInt64 = 0
    /// 最近一次失败与可在「重试」按钮上重放的动（不参与 SwiftUI 观察）。
    @ObservationIgnored public internal(set) var lastFailureRetry: MenuBarRetryAction?
    @ObservationIgnored var inboxListRequest = UUID()
    @ObservationIgnored var inboxDetailRequest = UUID()
    @ObservationIgnored var inboxSyncRequest = UUID()
    @ObservationIgnored var financeRequest = UUID()
    @ObservationIgnored var financeSyncRequest = UUID()
    @ObservationIgnored var paymentContractRequest = UUID()
    @ObservationIgnored var invoiceContractRequest = UUID()
    @ObservationIgnored var courtSmsCountEstablished = false

    public init(
        api: any MenuBarDomainAPI,
        account: AccountNamespace = .temporary,
        config: MenuBarWorkbenchConfig = .default,
        clipboard: MenuBarClipboardBridge = .system
    ) {
        self.api = api
        self.account = account
        self.config = config
        self.clipboard = clipboard
    }

    // MARK: Derived state

    public var counts: MenuBarWorkbenchCounts {
        MenuBarWorkbenchCounts(
            courtSmsManual: courtSmsManualCount,
            inboxUnread: inboxCounts.unread,
            financePending: paymentPendingCount + invoicePendingCount
        )
    }

    public var isCourtSmsCollecting: Bool {
        courtSmsCollect.phase == .starting || courtSmsCollect.phase == .running
    }

    public var isCourtSmsFlowActive: Bool {
        courtSmsFlow.phase != .idle
    }

    public var courtSmsStageDisplay: CourtSmsStageDisplay {
        CourtSmsPipeline.stageForDisplay(
            status: courtSmsDetail?.status ?? "",
            source: courtSmsFlow.source,
            maxStage: courtSmsMaxStage
        )
    }

    public var courtSmsStages: [String] {
        CourtSmsPipeline.stages(for: courtSmsFlow.source)
    }

    public var visiblePaymentIntakes: [PaymentIntakeItem] {
        financeFilter == .invoice ? [] : paymentIntakes
    }

    public var visibleInvoiceIntakes: [InvoiceIntakeItem] {
        financeFilter == .payment ? [] : invoiceIntakes
    }

    public var financePendingCount: Int { paymentPendingCount + invoicePendingCount }

    public var selectedPaymentIntake: PaymentIntakeItem? {
        guard case .payment(let id) = financeSelection else { return nil }
        return paymentIntakes.first { $0.id == id }
    }

    public var selectedInvoiceIntake: InvoiceIntakeItem? {
        guard case .invoice(let id) = financeSelection else { return nil }
        return invoiceIntakes.first { $0.id == id }
    }

    public func returnedFiling(forMessageId messageId: Int) -> ReturnedFiling? {
        inboxReturnedFilings.values
            .filter { $0.inboxMessageId == messageId }
            .sorted { lhs, rhs in
                if lhs.status != rhs.status {
                    // 已归位优先于待确认，再优先于失败（与后端去重口径一致）
                    let rank: [String: Int] = ["filed": 0, "needs_confirm": 1, "failed": 2]
                    return (rank[lhs.status] ?? 3) < (rank[rhs.status] ?? 3)
                }
                return lhs.id > rhs.id
            }
            .first
    }

    public func isInboxBusy(_ key: String) -> Bool {
        inboxActionKeys.contains(key)
    }

    public func isFinanceBusy(_ key: String) -> Bool {
        financeBusyKeys.contains(key)
    }

    public func clearFeedback() {
        lastError = nil
        lastInfo = nil
        lastFailureRetry = nil
    }

    /// 反馈条「重试」（AUDIT P2-7）：重放最近一次失败动作；无专属动作时重拉当前页签。
    /// 每次重试前清旧错误；若重放后的请求还失败，动作内部会重新写入 `lastFailureRetry`。
    @discardableResult
    public func retryLastFailure() async -> Bool {
        let action = lastFailureRetry ?? .reloadCurrentTab
        lastError = nil
        switch action {
        case .reloadCurrentTab:
            lastFailureRetry = nil
            await refreshCounts()
            await loadCurrentTab()
            return lastError == nil
        case .syncCurrentTab:
            lastFailureRetry = nil
            await syncCurrentTab()
            return lastError == nil
        case .confirmPayment(let intakeId, let contractId, let note):
            let ok = await confirmPaymentIntake(intakeId: intakeId, contractId: contractId, note: note)
            if ok { lastFailureRetry = nil }
            return ok
        case .ignorePayment(let intakeId, let reason):
            let ok = await ignorePaymentIntake(intakeId: intakeId, reason: reason)
            if ok { lastFailureRetry = nil }
            return ok
        case .confirmInvoice(let intakeId, let contractId, let paymentId, let note):
            let ok = await confirmInvoiceIntake(intakeId: intakeId, contractId: contractId, paymentId: paymentId, note: note)
            if ok { lastFailureRetry = nil }
            return ok
        case .rejectInvoice(let intakeId, let reason):
            let ok = await rejectInvoiceIntake(intakeId: intakeId, reason: reason)
            if ok { lastFailureRetry = nil }
            return ok
        case .confirmRedOnly(let intakeId, let note):
            let ok = await confirmRedOnly(intakeId: intakeId, note: note)
            if ok { lastFailureRetry = nil }
            return ok
        case .confirmRedReenact(let intakeId, let newIntakeId, let note, let amountOverride):
            let ok = await confirmRedReenact(intakeId: intakeId, newIntakeId: newIntakeId, note: note, amountOverride: amountOverride)
            if ok { lastFailureRetry = nil }
            return ok
        case .copyInvoice(let invoiceId, let displayFilename, let intakeId):
            let outcome = await copyConfirmedInvoice(invoiceId: invoiceId, displayFilename: displayFilename, intakeId: intakeId)
            if case .failed = outcome { return false }
            lastFailureRetry = nil
            return true
        }
    }

    /// 只清错误与重试槽，保留 `lastInfo`（toast 由根视图定时清）。
    public func clearError() {
        lastError = nil
        lastFailureRetry = nil
    }

    func recordFailure(_ message: String, retry: MenuBarRetryAction? = nil) {
        lastError = message
        lastFailureRetry = retry
    }

    /// 列表/计数加载失败：普通加载直接记录；静默刷新不覆盖用户动作级失败的重试槽。
    func recordLoadFailure(_ message: String, silent: Bool) {
        if silent {
            lastError = message
            return
        }
        recordFailure(message)
    }

    /// 普通加载成功时清空错误与专属重试槽；静默刷新成功时只清「加载类」错误，
    /// 避免把用户刚触发的动作失败（如确认/复制失败，等用户重试）悄悄抹掉。
    func clearLoadFailure(silent: Bool) {
        if silent {
            guard lastFailureRetry == nil || lastFailureRetry == .reloadCurrentTab else { return }
            lastError = nil
            lastFailureRetry = nil
        } else {
            lastError = nil
            lastFailureRetry = nil
        }
    }

    /// 轻量成功/提示（不占布局的底部胶囊 toast）：只改 `lastInfo`，由根视图定时清掉。
    public func postInfo(_ message: String) {
        lastInfo = message.isEmpty ? nil : message
    }

    public func clearInfo() {
        lastInfo = nil
    }

    // MARK: Lifecycle / 账号交接

    /// 退出登录 / 切换账号：取消所有轮询、丢弃迟到回执并清空三页签敏感缓存。
    public func invalidate() {
        generation &+= 1
        collectEpoch &+= 1
        detailEpoch &+= 1
        collectTask?.cancel()
        collectTask = nil
        detailTask?.cancel()
        detailTask = nil
        periodicRefreshEpoch &+= 1
        periodicRefreshTask?.cancel()
        periodicRefreshTask = nil
        lastFailureRetry = nil

        cancelPendingRequests()

        courtSmsManualCount = 0
        courtSmsCountEstablished = false
        inboxCounts = InboxCounts()
        paymentPendingCount = 0
        invoicePendingCount = 0
        selectedTab = .courtSms
        lastError = nil
        lastInfo = nil
        isRefreshingCounts = false
        courtSmsCapability = nil
        courtSmsCollect = CourtSmsCollectState()
        courtSmsItems = []
        courtSmsTotal = 0
        courtSmsFlow = CourtSmsFlowState()
        courtSmsDetail = nil
        courtSmsMaxStage = 0
        isLoadingCourtSms = false
        isLoadingCourtSmsCapability = false
        courtSmsCaseOptions = []
        isLoadingCourtSmsCaseOptions = false

        inboxMessages = []
        inboxDetail = nil
        inboxSelectedMessageId = nil
        inboxContractMatch = nil
        inboxReturnedFilings = [:]
        inboxNextCursor = nil
        inboxSourceFilter = .all
        inboxUnreadOnly = false
        inboxSearch = ""
        isLoadingInbox = false
        isLoadingMoreInbox = false
        isLoadingInboxDetail = false
        isSyncingInbox = false
        inboxActionKeys = []
        lastArchiveResult = nil
        lastSubmitToSmsResult = nil

        paymentIntakes = []
        invoiceIntakes = []
        financeFilter = .all
        financeSelection = nil
        isLoadingFinance = false
        isSyncingFinance = false
        financeBusyKeys = []
        recentlyConfirmedInvoices = []
        paymentSelectableContracts = []
        invoiceSelectableContracts = []
        paymentContractSearch = ""
        invoiceContractSearch = ""
    }

    func cancelPendingRequests() {
        inboxListRequest = UUID()
        inboxDetailRequest = UUID()
        inboxSyncRequest = UUID()
        financeRequest = UUID()
        financeSyncRequest = UUID()
        paymentContractRequest = UUID()
        invoiceContractRequest = UUID()
    }

    // MARK: Tabs / initial load

    /// 菜单栏展开时的首次装配：先拉三页签角标（驱动顶栏/菜单栏计数），再拉当前页签明细。
    public func loadInitial() async {
        await refreshCounts()
        await loadCurrentTab()
    }

    public func selectTab(_ tab: MenuBarTab) async {
        selectedTab = tab
        await loadCurrentTab()
    }

    /// 是否有进行中的代收 / 详情轮询 / 列表加载 / 动作请求（有则周期静默刷新跳过，避免互相覆盖）。
    var hasInFlightWork: Bool {
        isCourtSmsCollecting || courtSmsFlow.phase == .processing
            || isLoadingCourtSms || isLoadingInbox || isLoadingInboxDetail || isLoadingFinance
            || isSyncingInbox || isSyncingFinance
            || !inboxActionKeys.isEmpty || !financeBusyKeys.isEmpty
    }

    /// 周期静默刷新（AUDIT P2-7）：先拉三页签计数，再静默重拉当前页签（不动 isLoading 转圈、不清已有列表）。
    /// 失败只更新 `lastError`，保留上次成功数据与动作级重试槽；隐藏/隐私遮罩/正在轮询时跳过。
    @discardableResult
    public func silentRefresh() async -> Bool {
        guard !Task.isCancelled else { return false }
        guard MenuBarRefreshPolicy.shouldTick(
            isPanelVisible: isPanelVisible,
            isPrivacyShielded: false,
            isLoggedIn: true,
            isBusy: hasInFlightWork
        ) else { return false }
        await refreshCounts()
        guard isPanelVisible, !Task.isCancelled else { return false }
        switch selectedTab {
        case .courtSms:
            if !isCourtSmsCollecting && courtSmsFlow.phase != .processing && !isLoadingCourtSms {
                await loadCourtSms(silent: true)
            }
        case .inbox:
            if !isLoadingInbox && !isLoadingInboxDetail && !isSyncingInbox && inboxActionKeys.isEmpty && inboxDetail == nil {
                await loadInbox(silent: true)
            }
        case .finance:
            if !isLoadingFinance && !isSyncingFinance && financeBusyKeys.isEmpty && financeSelection == nil {
                await loadFinance(silent: true)
            }
        }
        return lastError == nil
    }

    /// 启动周期刷新循环：只在面板可见时跑；由 `startSession` 调，`pauseForHidden` 取消，`resumeAfterVisible` 续跑。
    public func startPeriodicRefresh(
        interval: Duration? = nil,
        tick: (@MainActor () async -> Void)? = nil
    ) {
        stopPeriodicRefresh()
        guard isPanelVisible else { return }
        periodicRefreshEpoch &+= 1
        let epoch = periodicRefreshEpoch
        let sleepDuration = interval ?? config.periodicRefreshInterval
        let action = tick ?? { [weak self] in await self?.silentRefresh() }
        periodicRefreshTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    try await Task.sleep(for: sleepDuration)
                } catch {
                    return
                }
                guard let self, !Task.isCancelled, self.periodicRefreshEpoch == epoch else { return }
                guard self.isPanelVisible else { return }
                await action()
                // pause/stop 可能落在 action 悬挂期间：回来后再确认一次，禁止旧 epoch 再进下一轮。
                guard !Task.isCancelled, self.periodicRefreshEpoch == epoch, self.isPanelVisible else { return }
            }
        }
    }

    public func stopPeriodicRefresh() {
        periodicRefreshEpoch &+= 1
        periodicRefreshTask?.cancel()
        periodicRefreshTask = nil
    }

    public func loadCurrentTab() async {
        switch selectedTab {
        case .courtSms:
            async let capability: Void = loadCourtSmsCapability()
            async let list: Void = loadCourtSms()
            _ = await (capability, list)
            await refreshCourtSmsCount()
        case .inbox:
            await loadInbox()
            await loadInboxCounts()
        case .finance:
            await loadFinance()
        }
    }

    /// 顶栏 ↻：按当前页签触发对应同步动作。
    public func syncCurrentTab() async {
        switch selectedTab {
        case .courtSms:
            await loadCourtSmsCapability()
            await loadCourtSms()
            await refreshCourtSmsCount()
        case .inbox:
            await syncInboxSources()
        case .finance:
            await syncPendingFinance()
        }
    }

    // MARK: Counts

    public func refreshCounts() async {
        let gen = generation
        isRefreshingCounts = true
        defer { if gen == generation { isRefreshingCounts = false } }

        async let courtRequest = try? api.fetchCourtSmsPendingManualCount()
        async let inboxRequest = try? api.fetchInboxCounts(sourceType: MenuBarInboxSourceFilter.all.sourceTypeParam)
        async let paymentRequest = try? api.fetchPaymentIntakeCount()
        async let invoiceRequest = try? api.fetchInvoiceIntakeCount()
        let (court, inbox, payment, invoice) = await (courtRequest, inboxRequest, paymentRequest, invoiceRequest)
        guard gen == generation, !Task.isCancelled else { return }
        if let court {
            courtSmsManualCount = max(0, court)
            courtSmsCountEstablished = true
        }
        if let inbox { inboxCounts = inbox }
        if let payment { paymentPendingCount = max(0, payment) }
        if let invoice { invoicePendingCount = max(0, invoice) }
    }

    // MARK: 面板可见性（关窗暂停后台轮询）

    /// 菜单栏面板隐藏/关闭：只停后台轮询任务，保留已加载数据与阶段；重新展开走 `resumeAfterVisible()`。
    public func pauseForHidden() {
        isPanelVisible = false
        // 只推进确实在跑的轮询代次：提交/启动请求仍在飞行途中时保留其代次，
        // 让回包能落到 `.running`/`.processing` 且不被取消分支误判为「用户主动取消/已失效」。
        if collectTask != nil {
            collectEpoch &+= 1
            collectTask?.cancel()
            collectTask = nil
        }
        if detailTask != nil {
            detailEpoch &+= 1
            detailTask?.cancel()
            detailTask = nil
        }
        // 面板隐藏：周期刷新循环一并停掉（重新展开由 `resumeAfterVisible` 重启）。
        stopPeriodicRefresh()
    }

    /// 面板重新展开：若此前因隐藏暂停，恢复法院短信轮询；隐藏期间 `loadInitial()` 的等待补在这里。
    /// - 代收中（phase == .running 且 jobId 非空）：按原 jobId 续跑 `pollCollect`；
    /// - 处理中（courtSmsFlow.phase == .processing 且 smsId 非空）：按原 smsId 续跑 `pollDetail`；
    /// - 未在代收/处理：仅把 `isPanelVisible` 置回 true，由 UI 的 `loadInitial` 刷新列表与详情。
    public func resumeAfterVisible() {
        isPanelVisible = true
        // 面板重新展开：周期静默刷新无条件续跑（即使没有在代收/处理中的任务）。
        if periodicRefreshTask == nil {
            startPeriodicRefresh()
        }
        guard isCourtSmsCollecting || courtSmsFlow.phase == .processing else { return }
        let gen = generation
        if courtSmsCollect.phase == .running,
           let jobId = courtSmsCollect.jobId, !jobId.isEmpty,
           collectTask == nil {
            collectEpoch &+= 1
            let epoch = collectEpoch
            startCollectPolling(jobId: jobId, epoch: epoch, generation: gen)
        }
        if courtSmsFlow.phase == .processing,
           let smsId = courtSmsFlow.smsId,
           detailTask == nil {
            detailEpoch &+= 1
            let epoch = detailEpoch
            startDetailPolling(smsId: smsId, epoch: epoch, generation: gen)
        }
    }

    // MARK: 屏锁 / 隐私遮罩

    /// 系统锁屏时清空正文/列表敏感内容（保留计数与轻量状态机）；解锁后 UI 重新 `loadCurrentTab` 即可。
    public func clearSensitiveContentForPrivacyShield(preservingCounts: Bool = true) {
        if !preservingCounts {
            courtSmsManualCount = 0
            courtSmsCountEstablished = false
            inboxCounts = InboxCounts()
            paymentPendingCount = 0
            invoicePendingCount = 0
        }
        // 递增 generation，让清场前已在途的列表/详情回包同样作废；解锁后 UI 重新加载会用新代次。
        generation &+= 1
        cancelDetailPolling()
        collectEpoch &+= 1
        collectTask?.cancel()
        collectTask = nil
        stopPeriodicRefresh()
        lastFailureRetry = nil
        isLoadingCourtSms = false
        isLoadingCourtSmsCapability = false
        isLoadingCourtSmsCaseOptions = false
        isLoadingInbox = false
        isLoadingMoreInbox = false
        isLoadingInboxDetail = false
        isSyncingInbox = false
        isLoadingFinance = false
        isSyncingFinance = false
        isRefreshingCounts = false
        courtSmsCollect = CourtSmsCollectState()
        courtSmsDetail = nil
        courtSmsItems = []
        courtSmsFlow = CourtSmsFlowState()
        courtSmsCaseOptions = []
        inboxMessages = []
        inboxDetail = nil
        inboxSelectedMessageId = nil
        inboxContractMatch = nil
        inboxReturnedFilings = [:]
        inboxNextCursor = nil
        paymentIntakes = []
        invoiceIntakes = []
        financeSelection = nil
        recentlyConfirmedInvoices = []
        paymentSelectableContracts = []
        invoiceSelectableContracts = []
        lastArchiveResult = nil
        lastSubmitToSmsResult = nil
        lastError = nil
        lastInfo = nil
        inboxActionKeys = []
        financeBusyKeys = []
        cancelPendingRequests()
    }
}
