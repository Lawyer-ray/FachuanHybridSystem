import Foundation
import Observation

// macOS 菜单栏工作台状态机（Phase 1）：三页签数据、轮询、计数汇总与账号交接清场。
// 只依赖 `MenuBarDomainAPI`，不直接持有 AppModel / CopilotStore；单测用 Mock API。

// MARK: - 配置 / 反馈

public struct MenuBarWorkbenchConfig: Equatable, Sendable {
    public var courtSmsPageSize: Int
    public var inboxPageSize: Int
    public var inboxSyncDays: Int
    public var financeLimit: Int
    public var collectPollInterval: Duration
    public var detailPollInterval: Duration
    public var maxCollectPolls: Int
    public var maxDetailPolls: Int
    public var maxDetailErrors: Int
    public var queueHintAfterPolls: Int

    public init(
        courtSmsPageSize: Int = 20,
        inboxPageSize: Int = 40,
        inboxSyncDays: Int = 3,
        financeLimit: Int = 20,
        collectPollInterval: Duration = .milliseconds(1500),
        detailPollInterval: Duration = .seconds(2),
        maxCollectPolls: Int = 240,
        maxDetailPolls: Int = 300,
        maxDetailErrors: Int = 10,
        queueHintAfterPolls: Int = 30
    ) {
        self.courtSmsPageSize = courtSmsPageSize
        self.inboxPageSize = inboxPageSize
        self.inboxSyncDays = inboxSyncDays
        self.financeLimit = financeLimit
        self.collectPollInterval = collectPollInterval
        self.detailPollInterval = detailPollInterval
        self.maxCollectPolls = maxCollectPolls
        self.maxDetailPolls = maxDetailPolls
        self.maxDetailErrors = maxDetailErrors
        self.queueHintAfterPolls = queueHintAfterPolls
    }

    public static let `default` = MenuBarWorkbenchConfig()
}

public struct CourtSmsCollectState: Equatable, Sendable {
    public var phase: CourtSmsCollectPhase
    public var jobId: String?
    public var status: String
    public var mode: String
    public var message: String
    public var imported: [CourtSmsCollectImported]
    public var skipped: [String]
    public var failed: [String]

    public init(
        phase: CourtSmsCollectPhase = .idle,
        jobId: String? = nil,
        status: String = "",
        mode: String = "",
        message: String = "",
        imported: [CourtSmsCollectImported] = [],
        skipped: [String] = [],
        failed: [String] = []
    ) {
        self.phase = phase
        self.jobId = jobId
        self.status = status
        self.mode = mode
        self.message = message
        self.imported = imported
        self.skipped = skipped
        self.failed = failed
    }

    public var progressIndex: Int { CourtSmsPipeline.collectStageIndex(for: status) }
}

public struct CourtSmsFlowState: Equatable, Sendable {
    public var phase: CourtSmsFlowPhase
    public var outcome: CourtSmsTerminal?
    public var smsId: Int?
    public var source: CourtSmsEntrySource
    public var stage: Int
    public var submitError: String?
    public var actionBusy: Bool
    public var materialIntake: CourtSmsMaterialIntake?

    public init(
        phase: CourtSmsFlowPhase = .idle,
        outcome: CourtSmsTerminal? = nil,
        smsId: Int? = nil,
        source: CourtSmsEntrySource = .sms,
        stage: Int = 0,
        submitError: String? = nil,
        actionBusy: Bool = false,
        materialIntake: CourtSmsMaterialIntake? = nil
    ) {
        self.phase = phase
        self.outcome = outcome
        self.smsId = smsId
        self.source = source
        self.stage = stage
        self.submitError = submitError
        self.actionBusy = actionBusy
        self.materialIntake = materialIntake
    }
}

public struct ConfirmedInvoice: Equatable, Identifiable, Sendable {
    public let intakeId: Int
    public let invoiceId: Int
    public let buyerName: String
    public let totalAmount: String?
    public let displayFilename: String

    public var id: Int { intakeId }

    public init(
        intakeId: Int,
        invoiceId: Int,
        buyerName: String = "",
        totalAmount: String? = nil,
        displayFilename: String = ""
    ) {
        self.intakeId = intakeId
        self.invoiceId = invoiceId
        self.buyerName = buyerName
        self.totalAmount = totalAmount
        self.displayFilename = displayFilename
    }
}

public struct MenuBarWorkbenchCounts: Equatable, Sendable {
    public let courtSmsManual: Int
    public let inboxUnread: Int
    public let financePending: Int

    public init(courtSmsManual: Int = 0, inboxUnread: Int = 0, financePending: Int = 0) {
        self.courtSmsManual = max(0, courtSmsManual)
        self.inboxUnread = max(0, inboxUnread)
        self.financePending = max(0, financePending)
    }

    public var total: Int { courtSmsManual + inboxUnread + financePending }
}

public enum MenuBarFinanceSelection: Equatable, Hashable, Sendable {
    case payment(Int)
    case invoice(Int)
}

public enum MenuBarErrorMessage {
    /// 与 Web `errMessage` 同口径：后端 4xx 的 `message` / `detail` 原文优先；不把整个响应体暴露给界面。
    public static func message(for error: Error) -> String {
        if error is CancellationError { return "已取消" }
        if let apiError = error as? FachuanAPIError {
            switch apiError {
            case .http(let status, let body):
                if let detail = serverMessage(from: body), !detail.isEmpty {
                    return detail
                }
                if status == 403 { return "无权限操作（需要管理员权限）" }
                if status == 429 { return "操作过于频繁，请稍后重试" }
                return apiError.errorDescription ?? "请求失败"
            default:
                return apiError.errorDescription ?? "请求失败"
            }
        }
        return error.localizedDescription
    }

    static func serverMessage(from body: String) -> String? {
        guard let data = body.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return nil }
        if let message = object["message"] as? String, !message.isEmpty { return message }
        if let detail = object["detail"] as? String, !detail.isEmpty { return detail }
        if let errors = object["errors"] as? [String: Any] {
            for key in errors.keys.sorted() {
                if let text = errors[key] as? String, !text.isEmpty { return text }
            }
        }
        return nil
    }
}

// MARK: - Store

@MainActor
@Observable
public final class MenuBarWorkbenchStore {
    private let api: any MenuBarDomainAPI
    public let config: MenuBarWorkbenchConfig
    public let account: AccountNamespace

    // 全局 / 反馈
    public private(set) var selectedTab: MenuBarTab = .courtSms
    public private(set) var lastError: String?
    public private(set) var lastInfo: String?
    public private(set) var isRefreshingCounts = false

    // 顶栏计数
    public private(set) var courtSmsManualCount = 0
    public private(set) var inboxCounts = InboxCounts()
    public private(set) var paymentPendingCount = 0
    public private(set) var invoicePendingCount = 0

    // 法院短信
    public private(set) var courtSmsCapability: CourtSmsCollectCapability?
    public private(set) var courtSmsCollect = CourtSmsCollectState()
    public private(set) var courtSmsItems: [CourtSmsItem] = []
    public private(set) var courtSmsTotal = 0
    public private(set) var courtSmsFlow = CourtSmsFlowState()
    public private(set) var courtSmsDetail: CourtSmsDetail?
    public private(set) var courtSmsMaxStage = 0
    public private(set) var isLoadingCourtSms = false
    public private(set) var isLoadingCourtSmsCapability = false
    public private(set) var courtSmsCaseOptions: [CourtSmsCaseOption] = []
    public private(set) var isLoadingCourtSmsCaseOptions = false

    // 收件箱
    public private(set) var inboxMessages: [InboxMessageRow] = []
    public private(set) var inboxDetail: InboxMessageDetail?
    public private(set) var inboxSelectedMessageId: Int?
    public private(set) var inboxContractMatch: InboxContractMatch?
    public private(set) var inboxReturnedFilings: [Int: ReturnedFiling] = [:]
    public private(set) var inboxNextCursor: String?
    public private(set) var inboxSourceFilter: MenuBarInboxSourceFilter = .all
    public private(set) var inboxUnreadOnly = false
    public private(set) var inboxSearch = ""
    public private(set) var isLoadingInbox = false
    public private(set) var isLoadingMoreInbox = false
    public private(set) var isLoadingInboxDetail = false
    public private(set) var isSyncingInbox = false
    public private(set) var inboxActionKeys: Set<String> = []
    public private(set) var lastArchiveResult: ArchiveMessageResult?
    public private(set) var lastSubmitToSmsResult: SubmitToSmsResult?

    // 收款 / 发票
    public private(set) var paymentIntakes: [PaymentIntakeItem] = []
    public private(set) var invoiceIntakes: [InvoiceIntakeItem] = []
    public private(set) var financeFilter: MenuBarFinanceFilter = .all
    public private(set) var financeSelection: MenuBarFinanceSelection?
    public private(set) var isLoadingFinance = false
    public private(set) var isSyncingFinance = false
    public private(set) var financeBusyKeys: Set<String> = []
    public private(set) var recentlyConfirmedInvoices: [ConfirmedInvoice] = []
    public private(set) var paymentSelectableContracts: [SelectableContract] = []
    public private(set) var invoiceSelectableContracts: [SelectableContract] = []
    public private(set) var paymentContractSearch = ""
    public private(set) var invoiceContractSearch = ""

    /// 登录代次 / 失效令牌：`invalidate` 后旧请求与旧轮询的迟到回执一律丢弃。
    @ObservationIgnored private var generation: UInt64 = 0
    @ObservationIgnored private var collectEpoch: UInt64 = 0
    @ObservationIgnored private var detailEpoch: UInt64 = 0
    @ObservationIgnored private var collectTask: Task<Void, Never>?
    @ObservationIgnored private var detailTask: Task<Void, Never>?
    @ObservationIgnored private var inboxListRequest = UUID()
    @ObservationIgnored private var inboxDetailRequest = UUID()
    @ObservationIgnored private var inboxSyncRequest = UUID()
    @ObservationIgnored private var financeRequest = UUID()
    @ObservationIgnored private var financeSyncRequest = UUID()
    @ObservationIgnored private var paymentContractRequest = UUID()
    @ObservationIgnored private var invoiceContractRequest = UUID()
    @ObservationIgnored private var courtSmsCountEstablished = false

    public init(
        api: any MenuBarDomainAPI,
        account: AccountNamespace = .temporary,
        config: MenuBarWorkbenchConfig = .default
    ) {
        self.api = api
        self.account = account
        self.config = config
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

    private func cancelPendingRequests() {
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
        guard gen == generation else { return }
        if let court {
            courtSmsManualCount = max(0, court)
            courtSmsCountEstablished = true
        }
        if let inbox { inboxCounts = inbox }
        if let payment { paymentPendingCount = max(0, payment) }
        if let invoice { invoicePendingCount = max(0, invoice) }
    }

    private func refreshCourtSmsCount() async {
        let gen = generation
        guard let count = try? await api.fetchCourtSmsPendingManualCount(), gen == generation else { return }
        courtSmsManualCount = max(0, count)
        courtSmsCountEstablished = true
    }

    private func refreshFinanceCounts() async {
        let gen = generation
        async let paymentRequest = try? api.fetchPaymentIntakeCount()
        async let invoiceRequest = try? api.fetchInvoiceIntakeCount()
        let (payment, invoice) = await (paymentRequest, invoiceRequest)
        guard gen == generation else { return }
        if let payment { paymentPendingCount = max(0, payment) }
        if let invoice { invoicePendingCount = max(0, invoice) }
    }

    // MARK: 法院短信 · 能力 / 列表

    public func loadCourtSmsCapability() async {
        let gen = generation
        isLoadingCourtSmsCapability = true
        defer { if gen == generation { isLoadingCourtSmsCapability = false } }
        do {
            let capability = try await api.fetchCourtSmsCapability()
            guard gen == generation else { return }
            courtSmsCapability = capability
        } catch {
            guard gen == generation, !Task.isCancelled else { return }
            // 探测失败不挡收短信：按未知处理，真正提交时后端还会再判一次。
            courtSmsCapability = nil
        }
    }

    public func loadCourtSms(page: Int = 1) async {
        let gen = generation
        isLoadingCourtSms = true
        defer { if gen == generation { isLoadingCourtSms = false } }
        do {
            let response = try await api.fetchCourtSmsList(page: page, pageSize: config.courtSmsPageSize)
            guard gen == generation else { return }
            courtSmsItems = response.items
            courtSmsTotal = max(0, response.count)
            if !courtSmsCountEstablished {
                // 首次只拿到列表、计数接口失败时用当前页兜底；一旦计数接口成功就只信它。
                courtSmsManualCount = response.items.filter(\.isPendingManual).count
            }
            lastError = nil
        } catch {
            guard gen == generation, !Task.isCancelled else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    public func loadCourtSmsCaseOptions() async {
        let gen = generation
        isLoadingCourtSmsCaseOptions = true
        defer { if gen == generation { isLoadingCourtSmsCaseOptions = false } }
        do {
            let rows = try await api.fetchCourtSmsCaseOptions()
            guard gen == generation else { return }
            courtSmsCaseOptions = rows
        } catch {
            guard gen == generation, !Task.isCancelled else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    // MARK: 法院短信 · 短信 + 后四位代收

    /// 前端同口径入口：能代收（正文非空 + 后四位正好 4 位）走代收；否则回退老路提交。
    /// 无插件机型（`capability.mode == "browser"`）缺后四位时直接拦住，不回退老路。
    @discardableResult
    public func submitCourtSms(content: String, digits: String?) async -> Bool {
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            lastError = "先粘贴一条法院短信"
            return false
        }
        let normalized = CourtSmsClipboardDetector.normalizeTailDigits(digits ?? "")
        if CourtSmsClipboardDetector.digitsRequired(courtSmsCapability), normalized.count != 4 {
            lastError = "必填：手机号后四位"
            return false
        }
        if CourtSmsClipboardDetector.canCollect(text: trimmed, digits: normalized) {
            return await startCourtSmsCollect(content: trimmed, digits: normalized)
        }
        // 与 Web 同口径：回退老路时不带后四位（只有非 4 位才走到这里，带上会被 schema 422 拒）。
        return await submitCourtSmsLegacy(content: trimmed, digits: nil)
    }

    @discardableResult
    public func startCourtSmsCollect(content: String, digits: String) async -> Bool {
        let gen = generation
        let normalizedContent = content.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalizedDigits = CourtSmsClipboardDetector.normalizeTailDigits(digits)
        guard !normalizedContent.isEmpty else {
            lastError = "先粘贴一条法院短信"
            return false
        }
        guard normalizedDigits.count == 4 else {
            lastError = "手机号后四位应是 4 位"
            return false
        }

        collectEpoch &+= 1
        let epoch = collectEpoch
        collectTask?.cancel()
        collectTask = nil
        courtSmsCollect = CourtSmsCollectState(phase: .starting, status: "")
        lastError = nil

        do {
            let start = try await api.startCourtSmsCollect(content: normalizedContent, digits: normalizedDigits)
            guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return false }
            guard !start.jobId.isEmpty else {
                courtSmsCollect.phase = .failed
                lastError = "收短信任务没排上，请稍后重试"
                return false
            }
            courtSmsCollect = CourtSmsCollectState(
                phase: .running,
                jobId: start.jobId,
                status: "queued",
                mode: start.mode
            )
            startCollectPolling(jobId: start.jobId, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, epoch == collectEpoch else { return false }
            let message = MenuBarErrorMessage.message(for: error)
            courtSmsCollect.phase = .failed
            courtSmsCollect.jobId = nil
            courtSmsCollect.status = ""
            courtSmsCollect.message = message
            lastError = message
            return false
        }
    }

    private func startCollectPolling(jobId: String, epoch: UInt64, generation gen: UInt64) {
        collectTask?.cancel()
        collectTask = Task { [weak self] in
            await self?.pollCollect(jobId: jobId, epoch: epoch, generation: gen)
        }
    }

    private func pollCollect(jobId: String, epoch: UInt64, generation gen: UInt64) async {
        for i in 0..<config.maxCollectPolls {
            if Task.isCancelled { return }
            try? await Task.sleep(for: config.collectPollInterval)
            guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return }

            do {
                let status = try await api.fetchCourtSmsCollectStatus(jobId: jobId)
                guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return }
                courtSmsCollect.status = status.status
                courtSmsCollect.mode = status.mode
                courtSmsCollect.imported = status.imported
                courtSmsCollect.skipped = status.skipped
                courtSmsCollect.failed = status.failed

                if status.status == "done" {
                    courtSmsCollect.phase = .done
                    courtSmsCollect.message = status.message
                    if let first = status.imported.first {
                        lastInfo = status.message.isEmpty
                            ? "收到 \(status.imported.count) 条法院送达"
                            : status.message
                        await refreshCourtSmsAfterTerminal()
                        guard gen == generation, epoch == collectEpoch else { return }
                        openCourtSmsDetail(first.smsId)
                    } else {
                        lastInfo = status.message.isEmpty ? "没有新的送达" : status.message
                        await refreshCourtSmsAfterTerminal()
                    }
                    return
                }
                if status.status == "failed" {
                    courtSmsCollect.phase = .failed
                    courtSmsCollect.message = status.message
                    lastError = status.message.isEmpty ? "收短信失败" : status.message
                    return
                }
                if status.status == "queued", i >= config.queueHintAfterPolls {
                    courtSmsCollect.message = "后台任务队列没在运行（qcluster），先 make q 再试"
                } else {
                    courtSmsCollect.message = status.message
                }
            } catch {
                guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return }
                // 404（任务过期）或网络抖动：继续轮询到上限，由超时兜底收尾。
                courtSmsCollect.message = MenuBarErrorMessage.message(for: error)
            }
        }
        guard gen == generation, epoch == collectEpoch, !Task.isCancelled else { return }
        courtSmsCollect.phase = .failed
        courtSmsCollect.message = "等太久了还没结果，稍后到「历史」里看看"
        lastError = courtSmsCollect.message
    }

    // MARK: 法院短信 · 老路提交 / 材料上传 / 详情轮询

    @discardableResult
    public func submitCourtSmsLegacy(content: String, digits: String? = nil) async -> Bool {
        let gen = generation
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            lastError = "先粘贴一条法院短信"
            return false
        }
        cancelDetailPolling()
        let epoch = detailEpoch
        courtSmsDetail = nil
        courtSmsMaxStage = 0
        courtSmsFlow = CourtSmsFlowState(phase: .submitting, source: .sms)
        lastError = nil

        do {
            let response = try await api.submitCourtSms(content: trimmed, digits: digits)
            guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return false }
            guard response.success, let data = response.data else {
                let message = response.message?.isEmpty == false ? response.message! : "短信提交失败，请稍后重试"
                failCourtSmsSubmit(message)
                return false
            }
            courtSmsFlow = CourtSmsFlowState(
                phase: .processing,
                outcome: nil,
                smsId: data.id,
                source: .sms,
                stage: 0
            )
            startDetailPolling(smsId: data.id, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, epoch == detailEpoch else { return false }
            failCourtSmsSubmit(MenuBarErrorMessage.message(for: error))
            return false
        }
    }

    @discardableResult
    public func submitCourtSmsMaterials(files: [OutgoingAttachment], note: String? = nil) async -> Bool {
        let gen = generation
        guard !files.isEmpty else {
            lastError = "先拖入或选择案件材料"
            return false
        }
        cancelDetailPolling()
        let epoch = detailEpoch
        courtSmsDetail = nil
        courtSmsMaxStage = 0
        courtSmsFlow = CourtSmsFlowState(phase: .submitting, source: .material)
        lastError = nil

        do {
            let response = try await api.uploadCourtSmsMaterials(files: files, note: note)
            guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return false }
            guard response.success, let data = response.data else {
                let message = response.message?.isEmpty == false ? response.message! : "材料提交失败，请稍后重试"
                failCourtSmsSubmit(message)
                return false
            }
            courtSmsFlow = CourtSmsFlowState(
                phase: .processing,
                outcome: nil,
                smsId: data.id,
                source: .material,
                stage: 0,
                materialIntake: data.materials
            )
            startDetailPolling(smsId: data.id, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, epoch == detailEpoch else { return false }
            failCourtSmsSubmit(MenuBarErrorMessage.message(for: error))
            return false
        }
    }

    private func failCourtSmsSubmit(_ message: String) {
        courtSmsFlow.phase = .done
        courtSmsFlow.outcome = .failed
        courtSmsFlow.submitError = message
        lastError = message
    }

    /// 从历史列表点开一条记录：拉详情并轮询到终态。
    public func openCourtSmsDetail(_ smsId: Int) {
        let gen = generation
        cancelDetailPolling()
        let epoch = detailEpoch
        courtSmsDetail = nil
        courtSmsMaxStage = 0
        courtSmsFlow = CourtSmsFlowState(
            phase: .processing,
            outcome: nil,
            smsId: smsId,
            source: .sms,
            stage: 0
        )
        startDetailPolling(smsId: smsId, epoch: epoch, generation: gen)
    }

    private func cancelDetailPolling() {
        detailEpoch &+= 1
        detailTask?.cancel()
        detailTask = nil
    }

    private func startDetailPolling(smsId: Int, epoch: UInt64, generation gen: UInt64) {
        detailTask?.cancel()
        detailTask = Task { [weak self] in
            await self?.pollDetail(smsId: smsId, epoch: epoch, generation: gen)
        }
    }

    private func pollDetail(smsId: Int, epoch: UInt64, generation gen: UInt64) async {
        var queryErrors = 0
        for _ in 0..<config.maxDetailPolls {
            if Task.isCancelled { return }
            guard gen == generation, epoch == detailEpoch else { return }
            do {
                let detail = try await api.fetchCourtSmsDetail(smsId: smsId)
                guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return }
                queryErrors = 0
                applyCourtSmsDetail(detail)
                let info = CourtSmsPipeline.stageInfo(for: detail.status)
                if let terminal = info.terminal {
                    courtSmsFlow.phase = .done
                    courtSmsFlow.outcome = terminal
                    courtSmsFlow.stage = courtSmsMaxStage
                    if terminal == .failed, let error = detail.errorMessage, !error.isEmpty {
                        lastError = error
                    }
                    await refreshCourtSmsAfterTerminal()
                    return
                }
            } catch {
                guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return }
                queryErrors += 1
                if queryErrors >= config.maxDetailErrors {
                    courtSmsFlow.phase = .timeout
                    return
                }
            }
            try? await Task.sleep(for: config.detailPollInterval)
        }
        guard gen == generation, epoch == detailEpoch, !Task.isCancelled else { return }
        courtSmsFlow.phase = .timeout
    }

    private func applyCourtSmsDetail(_ detail: CourtSmsDetail) {
        courtSmsDetail = detail
        let info = CourtSmsPipeline.stageInfo(for: detail.status)
        courtSmsMaxStage = max(courtSmsMaxStage, info.stage)
        courtSmsFlow.stage = courtSmsMaxStage
        if let index = courtSmsItems.firstIndex(where: { $0.id == detail.id }) {
            courtSmsItems[index].status = detail.status
            courtSmsItems[index].caseName = detail.caseRef?.name
            courtSmsItems[index].errorMessage = detail.errorMessage
        }
    }

    /// 人工分配案件：成功后回到 processing 继续轮询到终态。
    @discardableResult
    public func assignCourtSmsCase(smsId: Int, caseId: Int) async -> Bool {
        let gen = generation
        guard caseId > 0 else {
            lastError = "请先选择案件"
            return false
        }
        guard !courtSmsFlow.actionBusy else { return false }
        courtSmsFlow.actionBusy = true
        defer { if gen == generation { courtSmsFlow.actionBusy = false } }
        do {
            let result = try await api.assignCourtSmsCase(smsId: smsId, caseId: caseId)
            guard gen == generation, !Task.isCancelled else { return false }
            guard result.success else {
                lastError = "指定案件失败"
                return false
            }
            lastError = nil
            let epoch = detailEpoch
            courtSmsFlow.phase = .processing
            courtSmsFlow.outcome = nil
            courtSmsFlow.smsId = smsId
            courtSmsFlow.stage = 0
            startDetailPolling(smsId: smsId, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, !Task.isCancelled else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func retryCourtSms(smsId: Int) async -> Bool {
        let gen = generation
        guard !courtSmsFlow.actionBusy else { return false }
        courtSmsFlow.actionBusy = true
        defer { if gen == generation { courtSmsFlow.actionBusy = false } }
        do {
            _ = try await api.retryCourtSms(smsId: smsId)
            guard gen == generation, !Task.isCancelled else { return false }
            lastError = nil
            cancelDetailPolling()
            let epoch = detailEpoch
            courtSmsMaxStage = 0
            courtSmsDetail = nil
            courtSmsFlow = CourtSmsFlowState(
                phase: .processing,
                outcome: nil,
                smsId: smsId,
                source: .sms,
                stage: 0
            )
            startDetailPolling(smsId: smsId, epoch: epoch, generation: gen)
            return true
        } catch {
            guard gen == generation, !Task.isCancelled else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    private func refreshCourtSmsAfterTerminal() async {
        let gen = generation
        async let listRequest = try? api.fetchCourtSmsList(page: 1, pageSize: config.courtSmsPageSize)
        async let countRequest = try? api.fetchCourtSmsPendingManualCount()
        let (list, count) = await (listRequest, countRequest)
        guard gen == generation else { return }
        if let list {
            courtSmsItems = list.items
            courtSmsTotal = max(0, list.count)
        }
        if let count {
            courtSmsManualCount = max(0, count)
            courtSmsCountEstablished = true
        }
    }

    /// 下载单件文书二进制（Phase 2 UI 写入受管临时目录 → 预览或写入系统剪贴板）。
    public func downloadCourtSmsDocument(smsId: Int, refIndex: Int) async -> DownloadedFolderFile? {
        let gen = generation
        do {
            let file = try await api.fetchCourtSmsDocument(smsId: smsId, refIndex: refIndex)
            guard gen == generation else { return nil }
            return file
        } catch {
            guard gen == generation, !Task.isCancelled else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
        }
    }

    // MARK: 收件箱 · 列表 / 计数 / 详情

    public func setInboxSourceFilter(_ filter: MenuBarInboxSourceFilter) async {
        guard inboxSourceFilter != filter else { return }
        inboxSourceFilter = filter
        clearInboxSelection()
        await loadInbox()
    }

    public func setInboxUnreadOnly(_ unreadOnly: Bool) async {
        guard inboxUnreadOnly != unreadOnly else { return }
        inboxUnreadOnly = unreadOnly
        clearInboxSelection()
        await loadInbox()
    }

    public func setInboxSearch(_ query: String) async {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard inboxSearch != trimmed else { return }
        inboxSearch = trimmed
        clearInboxSelection()
        await loadInbox()
    }

    private func clearInboxSelection() {
        inboxDetailRequest = UUID()
        inboxSelectedMessageId = nil
        inboxDetail = nil
        inboxContractMatch = nil
        isLoadingInboxDetail = false
    }

    public func loadInbox() async {
        let gen = generation
        let request = UUID()
        inboxListRequest = request
        let filter = inboxSourceFilter
        let unreadOnly = inboxUnreadOnly
        let search = inboxSearch
        isLoadingInbox = true
        defer { if gen == generation, inboxListRequest == request { isLoadingInbox = false } }

        do {
            let rows = try await api.fetchInboxMessages(
                sourceType: filter.sourceTypeParam,
                unreadOnly: unreadOnly,
                search: search.isEmpty ? nil : search,
                limit: config.inboxPageSize,
                cursor: nil
            )
            guard gen == generation, inboxListRequest == request, !Task.isCancelled else { return }
            inboxMessages = rows
            inboxNextCursor = rows.count >= config.inboxPageSize ? Self.cursor(after: rows.last) : nil
            if let selected = inboxSelectedMessageId, !rows.contains(where: { $0.id == selected }) {
                clearInboxSelection()
            }
            lastError = nil
            inboxReturnedFilings = [:]
            await loadReturnedFilings(for: rows.map(\.id), request: request, generation: gen)
        } catch {
            guard gen == generation, inboxListRequest == request, !Task.isCancelled else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    public func loadMoreInbox() async {
        let gen = generation
        guard !isLoadingMoreInbox, let cursor = inboxNextCursor, !cursor.isEmpty else { return }
        let request = inboxListRequest
        let filter = inboxSourceFilter
        let unreadOnly = inboxUnreadOnly
        let search = inboxSearch
        isLoadingMoreInbox = true
        defer { if gen == generation { isLoadingMoreInbox = false } }
        do {
            let rows = try await api.fetchInboxMessages(
                sourceType: filter.sourceTypeParam,
                unreadOnly: unreadOnly,
                search: search.isEmpty ? nil : search,
                limit: config.inboxPageSize,
                cursor: cursor
            )
            guard gen == generation, inboxListRequest == request, !Task.isCancelled else { return }
            let existing = Set(inboxMessages.map(\.id))
            inboxMessages.append(contentsOf: rows.filter { !existing.contains($0.id) })
            inboxNextCursor = rows.count >= config.inboxPageSize ? Self.cursor(after: rows.last) : nil
            await loadReturnedFilings(for: rows.map(\.id), request: request, generation: gen)
        } catch {
            guard gen == generation, !Task.isCancelled else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    static func cursor(after row: InboxMessageRow?) -> String? {
        guard let row, !row.receivedAt.isEmpty else { return nil }
        return "\(row.receivedAt)|\(row.id)"
    }

    public func loadInboxCounts() async {
        let gen = generation
        guard let counts = try? await api.fetchInboxCounts(sourceType: MenuBarInboxSourceFilter.all.sourceTypeParam),
              gen == generation else { return }
        inboxCounts = counts
    }

    private func loadReturnedFilings(for messageIds: [Int], request: UUID, generation gen: UInt64) async {
        guard !messageIds.isEmpty else { return }
        guard let rows = try? await api.fetchReturnedFilings(messageIds: messageIds),
              gen == generation, inboxListRequest == request, !Task.isCancelled else { return }
        var map = inboxReturnedFilings
        for row in rows where messageIds.contains(row.inboxMessageId) {
            if let existing = map[row.inboxMessageId] {
                let rank: [String: Int] = ["filed": 0, "needs_confirm": 1, "failed": 2]
                let incomingRank = rank[row.status] ?? 3
                let existingRank = rank[existing.status] ?? 3
                if incomingRank < existingRank || (incomingRank == existingRank && row.id > existing.id) {
                    map[row.inboxMessageId] = row
                }
            } else {
                map[row.inboxMessageId] = row
            }
        }
        inboxReturnedFilings = map
    }

    public func selectInboxMessage(_ messageId: Int) async {
        let gen = generation
        let request = UUID()
        inboxDetailRequest = request
        inboxSelectedMessageId = messageId
        inboxDetail = nil
        inboxContractMatch = nil
        isLoadingInboxDetail = true
        defer { if gen == generation, inboxDetailRequest == request { isLoadingInboxDetail = false } }

        do {
            let detail = try await api.fetchInboxMessageDetail(messageId: messageId)
            guard gen == generation, inboxDetailRequest == request, inboxSelectedMessageId == messageId, !Task.isCancelled else { return }
            inboxDetail = detail
            updateRow(messageId: messageId) { row in
                row.isRead = detail.isRead
                row.hasAttachments = detail.hasAttachments
                row.attachmentCount = detail.attachmentCount
                row.attachments = detail.attachments
                row.convertedMessageId = detail.convertedMessageId
            }
            if !detail.isRead {
                await markInboxRead(messageId: messageId, read: true, request: request, generation: gen)
            }
            guard gen == generation, inboxDetailRequest == request, inboxSelectedMessageId == messageId, !Task.isCancelled else { return }
            if detail.sourceType == "imap" {
                await loadInboxContractMatch(messageId: messageId, request: request, generation: gen)
            }
        } catch {
            guard gen == generation, inboxDetailRequest == request, !Task.isCancelled else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    private func loadInboxContractMatch(messageId: Int, request: UUID, generation gen: UInt64) async {
        do {
            let match = try await api.fetchInboxContractMatch(messageId: messageId)
            guard gen == generation, inboxDetailRequest == request, inboxSelectedMessageId == messageId else { return }
            inboxContractMatch = match
        } catch {
            guard gen == generation, inboxDetailRequest == request, inboxSelectedMessageId == messageId else { return }
            inboxContractMatch = nil
        }
    }

    /// 显式标已读 / 未读（也供点行自动标已读复用）。
    @discardableResult
    public func toggleInboxRead(messageId: Int, read: Bool) async -> Bool {
        await markInboxRead(messageId: messageId, read: read, request: nil, generation: generation)
    }

    @discardableResult
    private func markInboxRead(messageId: Int, read: Bool, request: UUID?, generation gen: UInt64) async -> Bool {
        let row = inboxMessages.first { $0.id == messageId }
        let detail = inboxDetail?.id == messageId ? inboxDetail : nil
        let wasRead = row?.isRead ?? detail?.isRead ?? false
        guard wasRead != read else { return true }
        let previousCounts = inboxCounts
        let previousRowRead = row?.isRead
        let previousDetailRead = detail?.isRead
        let previousDetailReadAt = detail?.readAt

        // 先乐观更新列表与计数，失败再回滚。
        updateRow(messageId: messageId) { $0.isRead = read }
        if inboxDetail?.id == messageId { inboxDetail?.isRead = read }
        adjustUnreadCount(delta: read ? -1 : 1)

        do {
            let result = try await api.setInboxReadState(messageId: messageId, read: read)
            guard gen == generation, !Task.isCancelled else { return false }
            guard request == nil || inboxDetailRequest == request else { return false }
            let effectiveRead = result.isRead
            updateRow(messageId: messageId) { $0.isRead = effectiveRead }
            if inboxDetail?.id == messageId {
                inboxDetail?.isRead = effectiveRead
                inboxDetail?.readAt = result.readAt
            }
            if effectiveRead != read {
                // 服务端推翻乐观值：恢复保守计数并根据实际差值修正。
                inboxCounts = previousCounts
                if effectiveRead != wasRead { adjustUnreadCount(delta: effectiveRead ? -1 : 1) }
            }
            if inboxUnreadOnly, effectiveRead {
                inboxMessages.removeAll { $0.id == messageId }
            }
            return true
        } catch {
            guard gen == generation else { return false }
            updateRow(messageId: messageId) { if let previousRowRead { $0.isRead = previousRowRead } }
            if inboxDetail?.id == messageId {
                if let previousDetailRead { inboxDetail?.isRead = previousDetailRead }
                inboxDetail?.readAt = previousDetailReadAt
            }
            inboxCounts = previousCounts
            if request == nil { lastError = MenuBarErrorMessage.message(for: error) }
            return false
        }
    }

    private func adjustUnreadCount(delta: Int) {
        let total = max(inboxCounts.total, 0)
        let unread = min(total, max(0, inboxCounts.unread + delta))
        inboxCounts = InboxCounts(total: total, unread: unread)
    }

    private func updateRow(messageId: Int, _ mutate: (inout InboxMessageRow) -> Void) {
        guard let index = inboxMessages.firstIndex(where: { $0.id == messageId }) else { return }
        mutate(&inboxMessages[index])
    }

    // MARK: 收件箱 · 动作

    @discardableResult
    public func convertInboxMessage(messageId: Int) async -> Int? {
        let gen = generation
        let key = "convert:\(messageId)"
        guard inboxActionKeys.insert(key).inserted else { return nil }
        defer { inboxActionKeys.remove(key) }
        do {
            let result = try await api.convertInboxMessage(messageId: messageId)
            guard gen == generation else { return nil }
            updateRow(messageId: messageId) { $0.convertedMessageId = result.packId }
            lastInfo = "已转为材料包（#\(result.packId)）"
            lastError = nil
            return result.packId
        } catch {
            guard gen == generation else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
        }
    }

    @discardableResult
    public func submitInboxMessageToSms(messageId: Int) async -> SubmitToSmsResult? {
        let gen = generation
        let key = "sms:\(messageId)"
        guard inboxActionKeys.insert(key).inserted else { return nil }
        defer { inboxActionKeys.remove(key) }
        do {
            let result = try await api.submitInboxMessageToSms(messageId: messageId)
            guard gen == generation else { return nil }
            lastSubmitToSmsResult = result
            lastInfo = result.created
                ? "已提交短信流程（\(result.attachmentCount) 份附件）"
                : "已存在对应法院短信记录（#\(result.smsId)）"
            lastError = nil
            await refreshCourtSmsAfterTerminal()
            return result
        } catch {
            guard gen == generation else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
        }
    }

    @discardableResult
    public func archiveInboxMessage(messageId: Int) async -> Bool {
        let gen = generation
        let key = "archive:\(messageId)"
        guard inboxActionKeys.insert(key).inserted else { return false }
        defer { inboxActionKeys.remove(key) }
        do {
            let result = try await api.archiveInboxMessage(messageId: messageId)
            guard gen == generation else { return false }
            lastArchiveResult = result
            lastInfo = result.folderPath.isEmpty ? "已归档到本地文件夹" : "已归档到 \(result.folderPath)"
            lastError = nil
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func fileInboxMessageToCase(messageId: Int) async -> Bool {
        let gen = generation
        let key = "fileToCase:\(messageId)"
        guard inboxActionKeys.insert(key).inserted else { return false }
        defer { inboxActionKeys.remove(key) }
        do {
            _ = try await api.fileInboxMessageToCase(messageId: messageId)
            guard gen == generation else { return false }
            lastInfo = "已开始拆分并存入卷宗…"
            lastError = nil
            let request = inboxListRequest
            await loadReturnedFilings(for: inboxMessages.map(\.id), request: request, generation: gen)
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func confirmReturnedFiling(filingId: Int, caseId: Int? = nil, contractId: Int? = nil) async -> Bool {
        let gen = generation
        let key = "confirmFiling:\(filingId)"
        guard inboxActionKeys.insert(key).inserted else { return false }
        defer { inboxActionKeys.remove(key) }
        guard (caseId ?? 0) > 0 || (contractId ?? 0) > 0 else {
            lastError = "请选择目标案件或项目"
            return false
        }
        do {
            let filing = try await api.confirmReturnedFiling(filingId: filingId, caseId: caseId, contractId: contractId)
            guard gen == generation else { return false }
            inboxReturnedFilings[filing.inboxMessageId] = filing
            lastInfo = filing.status == "filed"
                ? "已存入\(filing.caseName.isEmpty ? "" : "《\(filing.caseName)》")卷宗"
                : filing.statusLabel
            lastError = nil
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    public func fetchInboxAttachment(messageId: Int, partIndex: Int) async -> DownloadedFolderFile? {
        let gen = generation
        do {
            let file = try await api.fetchInboxAttachment(messageId: messageId, partIndex: partIndex)
            guard gen == generation else { return nil }
            return file
        } catch {
            guard gen == generation, !Task.isCancelled else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
        }
    }

    @discardableResult
    public func syncInboxSources() async -> Bool {
        let gen = generation
        let request = UUID()
        inboxSyncRequest = request
        isSyncingInbox = true
        defer { if gen == generation, inboxSyncRequest == request { isSyncingInbox = false } }
        do {
            let result = try await api.syncInboxSources(days: config.inboxSyncDays)
            guard gen == generation, inboxSyncRequest == request else { return false }
            lastInfo = result.message.isEmpty ? "已提交收件源同步" : result.message
            lastError = nil
            await loadInbox()
            await loadInboxCounts()
            return true
        } catch {
            guard gen == generation, inboxSyncRequest == request else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    // MARK: 收款 / 发票· 列表 / 计数

    public func setFinanceFilter(_ filter: MenuBarFinanceFilter) {
        financeFilter = filter
    }

    public func selectFinanceItem(_ selection: MenuBarFinanceSelection?) {
        financeSelection = selection
    }

    public func loadFinance() async {
        let gen = generation
        let request = UUID()
        financeRequest = request
        isLoadingFinance = true
        defer { if gen == generation, financeRequest == request { isLoadingFinance = false } }

        async let paymentRequest = Self.capture { try await api.fetchPaymentIntakes(limit: config.financeLimit) }
        async let invoiceRequest = Self.capture { try await api.fetchInvoiceIntakes(limit: config.financeLimit) }
        async let paymentCountRequest = Self.capture { try await api.fetchPaymentIntakeCount() }
        async let invoiceCountRequest = Self.capture { try await api.fetchInvoiceIntakeCount() }
        let (payment, invoice, paymentCount, invoiceCount) = await (
            paymentRequest, invoiceRequest, paymentCountRequest, invoiceCountRequest
        )
        guard gen == generation, financeRequest == request, !Task.isCancelled else { return }

        var failureMessages: [String] = []
        if let value = payment.value { paymentIntakes = value }
        else if let error = payment.error, !(error is CancellationError) { failureMessages.append(MenuBarErrorMessage.message(for: error)) }
        if let value = invoice.value { invoiceIntakes = value }
        else if let error = invoice.error, !(error is CancellationError) { failureMessages.append(MenuBarErrorMessage.message(for: error)) }
        if let value = paymentCount.value { paymentPendingCount = max(0, value) }
        else if let error = paymentCount.error, !(error is CancellationError) { failureMessages.append(MenuBarErrorMessage.message(for: error)) }
        if let value = invoiceCount.value { invoicePendingCount = max(0, value) }
        else if let error = invoiceCount.error, !(error is CancellationError) { failureMessages.append(MenuBarErrorMessage.message(for: error)) }
        validateFinanceSelection()
        if let first = failureMessages.first {
            lastError = first
        } else {
            lastError = nil
        }
    }

    private static func capture<T: Sendable>(_ operation: @Sendable () async throws -> T) async -> (value: T?, error: Error?) {
        do {
            return (try await operation(), nil)
        } catch {
            return (nil, error)
        }
    }

    private func validateFinanceSelection() {
        switch financeSelection {
        case .payment(let id):
            if !paymentIntakes.contains(where: { $0.id == id }) { financeSelection = nil }
        case .invoice(let id):
            if !invoiceIntakes.contains(where: { $0.id == id }) { financeSelection = nil }
        case .none:
            break
        }
    }

    // MARK: 收款 / 发票 · 动作

    @discardableResult
    public func confirmPaymentIntake(intakeId: Int, contractId: Int? = nil, note: String? = nil) async -> Bool {
        let gen = generation
        let key = "paymentConfirm:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        do {
            let result = try await api.confirmPaymentIntake(intakeId: intakeId, contractId: contractId, note: note)
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "确认收款失败" : result.message
                return false
            }
            paymentIntakes.removeAll { $0.id == intakeId }
            paymentPendingCount = max(0, paymentPendingCount - 1)
            if financeSelection == .payment(intakeId) { financeSelection = nil }
            lastInfo = result.message.isEmpty ? "已确认并写入收款记录" : result.message
            lastError = nil
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func ignorePaymentIntake(intakeId: Int, reason: String? = nil) async -> Bool {
        let gen = generation
        let key = "paymentIgnore:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        do {
            let result = try await api.ignorePaymentIntake(intakeId: intakeId, reason: reason)
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "忽略收款失败" : result.message
                return false
            }
            paymentIntakes.removeAll { $0.id == intakeId }
            paymentPendingCount = max(0, paymentPendingCount - 1)
            if financeSelection == .payment(intakeId) { financeSelection = nil }
            lastInfo = result.message.isEmpty ? "已忽略该条收款" : result.message
            lastError = nil
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func confirmInvoiceIntake(
        intakeId: Int,
        contractId: Int? = nil,
        paymentId: Int? = nil,
        note: String? = nil
    ) async -> Bool {
        let gen = generation
        let key = "invoiceConfirm:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        let item = invoiceIntakes.first { $0.id == intakeId }
        do {
            let result = try await api.confirmInvoiceIntake(
                intakeId: intakeId, contractId: contractId, paymentId: paymentId, note: note
            )
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "确认发票失败" : result.message
                return false
            }
            finishInvoiceDecision(item: item, result: result, removedIds: [intakeId])
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func rejectInvoiceIntake(intakeId: Int, reason: String? = nil) async -> Bool {
        let gen = generation
        let key = "invoiceReject:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        do {
            let result = try await api.rejectInvoiceIntake(intakeId: intakeId, reason: reason)
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "驳回发票失败" : result.message
                return false
            }
            invoiceIntakes.removeAll { $0.id == intakeId }
            invoicePendingCount = max(0, invoicePendingCount - 1)
            if financeSelection == .invoice(intakeId) { financeSelection = nil }
            lastInfo = result.message.isEmpty ? "已标记为无关发票" : result.message
            lastError = nil
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func confirmRedOnly(intakeId: Int, note: String? = nil) async -> Bool {
        let gen = generation
        let key = "redOnly:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        let item = invoiceIntakes.first { $0.id == intakeId }
        do {
            let result = try await api.confirmRedOnly(intakeId: intakeId, note: note)
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "仅冲红失败" : result.message
                return false
            }
            finishInvoiceDecision(item: item, result: result, removedIds: [intakeId])
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    @discardableResult
    public func confirmRedReenact(
        intakeId: Int,
        newIntakeId: Int? = nil,
        note: String? = nil,
        amountOverride: Bool = false
    ) async -> Bool {
        let gen = generation
        let key = "redReenact:\(intakeId)"
        guard financeBusyKeys.insert(key).inserted else { return false }
        defer { financeBusyKeys.remove(key) }
        let item = invoiceIntakes.first { $0.id == intakeId }
        do {
            let result = try await api.confirmRedReenact(
                intakeId: intakeId, newIntakeId: newIntakeId, note: note, amountOverride: amountOverride
            )
            guard gen == generation else { return false }
            guard result.success else {
                lastError = result.message.isEmpty ? "冲红重开失败" : result.message
                return false
            }
            var removed = [intakeId]
            if let newIntakeId, newIntakeId != intakeId { removed.append(newIntakeId) }
            finishInvoiceDecision(item: item, result: result, removedIds: removed)
            await refreshFinanceCounts()
            return true
        } catch {
            guard gen == generation else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    private func finishInvoiceDecision(item: InvoiceIntakeItem?, result: IntakeActionResult, removedIds: [Int]) {
        let removedSet = Set(removedIds)
        invoiceIntakes.removeAll { removedSet.contains($0.id) }
        invoicePendingCount = max(0, invoicePendingCount - removedIds.count)
        if case .invoice(let selected) = financeSelection, removedSet.contains(selected) {
            financeSelection = nil
        }
        let invoiceId = result.invoiceId ?? item?.invoiceId ?? 0
        let displayName = result.invoiceDisplayFilename.isEmpty
            ? (item?.invoiceDisplayFilename ?? "")
            : result.invoiceDisplayFilename
        if invoiceId > 0 || !displayName.isEmpty {
            let row = ConfirmedInvoice(
                intakeId: result.intakeId == 0 ? (item?.id ?? 0) : result.intakeId,
                invoiceId: invoiceId,
                buyerName: item?.buyerName ?? "",
                totalAmount: item?.totalAmount,
                displayFilename: displayName
            )
            recentlyConfirmedInvoices.removeAll { $0.intakeId == row.intakeId }
            recentlyConfirmedInvoices.insert(row, at: 0)
        }
        lastInfo = result.message.isEmpty ? "已处理该张发票" : result.message
        lastError = nil
    }

    @discardableResult
    public func syncPendingFinance(days: Int = 1) async -> Bool {
        let gen = generation
        let request = UUID()
        financeSyncRequest = request
        isSyncingFinance = true
        defer { if gen == generation, financeSyncRequest == request { isSyncingFinance = false } }
        do {
            let result = try await api.syncPendingFinance(days: days)
            guard gen == generation, financeSyncRequest == request else { return false }
            lastInfo = "已同步最近 \(result.days) 天：收款 +\(result.paymentCreated)，发票 +\(result.invoiceCreated)"
            lastError = nil
            await loadFinance()
            return true
        } catch {
            guard gen == generation, financeSyncRequest == request else { return false }
            lastError = MenuBarErrorMessage.message(for: error)
            return false
        }
    }

    // MARK: 收款 / 发票 · 选项目 / 复制发票

    public func loadPaymentSelectableContracts(search: String) async {
        let gen = generation
        let request = UUID()
        paymentContractRequest = request
        paymentContractSearch = search
        do {
            let rows = try await api.fetchSelectableContracts(search: search, limit: 50)
            guard gen == generation, paymentContractRequest == request else { return }
            paymentSelectableContracts = rows
        } catch {
            guard gen == generation, paymentContractRequest == request else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    public func loadInvoiceSelectableContracts(search: String) async {
        let gen = generation
        let request = UUID()
        invoiceContractRequest = request
        invoiceContractSearch = search
        do {
            let rows = try await api.fetchInvoiceSelectableContracts(search: search, limit: 50)
            guard gen == generation, invoiceContractRequest == request else { return }
            invoiceSelectableContracts = rows
        } catch {
            guard gen == generation, invoiceContractRequest == request else { return }
            lastError = MenuBarErrorMessage.message(for: error)
        }
    }

    /// 确认后的重命名发票复制到系统剪贴板（Phase 2 可按 `invoiceId` 直接调用；不支持时降级复制文件名）。
    @discardableResult
    public func copyInvoiceToClipboard(invoiceId: Int) async -> InvoiceCopyReceipt? {
        let gen = generation
        do {
            let receipt = try await api.copyInvoiceToClipboard(invoiceId: invoiceId)
            guard gen == generation else { return nil }
            if receipt.success && receipt.copied > 0 {
                lastInfo = "已复制发票"
                lastError = nil
            } else {
                let reason = receipt.reason == "unsupported" ? "当前环境不支持复制文件本体" : (receipt.reason ?? "复制文件本体失败")
                lastError = reason
            }
            return receipt
        } catch {
            guard gen == generation else { return nil }
            lastError = MenuBarErrorMessage.message(for: error)
            return nil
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
