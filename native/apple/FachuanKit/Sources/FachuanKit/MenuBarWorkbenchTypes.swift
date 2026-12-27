import Foundation

// 菜单栏工作台状态机配置、子状态与错误文案口径。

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
    /// 面板可见时周期静默刷新（计数 + 当前页签）的间隔；默认 45s，见 `MenuBarRefreshPolicy`。
    public var periodicRefreshInterval: Duration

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
        queueHintAfterPolls: Int = 30,
        periodicRefreshInterval: Duration = MenuBarRefreshPolicy.defaultInterval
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
        self.periodicRefreshInterval = periodicRefreshInterval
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

/// 失败反馈条「重试」要重放的动作（AUDIT P2-7）：`lastError != nil` 时由 store 记录，
/// 根视图点「重试」调 `retryLastFailure()` 按同一参数重放；无专属动作时默认重拉当前页签。
public enum MenuBarRetryAction: Equatable, Sendable {
    case reloadCurrentTab
    case syncCurrentTab
    case confirmPayment(intakeId: Int, contractId: Int?, note: String?)
    case ignorePayment(intakeId: Int, reason: String?)
    case confirmInvoice(intakeId: Int, contractId: Int?, paymentId: Int?, note: String?)
    case rejectInvoice(intakeId: Int, reason: String?)
    case confirmRedOnly(intakeId: Int, note: String?)
    case confirmRedReenact(intakeId: Int, newIntakeId: Int?, note: String?, amountOverride: Bool)
    case copyInvoice(invoiceId: Int, displayFilename: String, intakeId: Int?)
}

/// 菜单栏「复制发票」的本机剪贴板结果（AUDIT P1-5）：
/// 文件本体写本机剪贴板成功 / 降级写文件名成功 / 彻底失败。
public enum MenuBarInvoiceCopyOutcome: Equatable, Sendable {
    case copiedFile
    case copiedFilename(String)
    case failed(String)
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
