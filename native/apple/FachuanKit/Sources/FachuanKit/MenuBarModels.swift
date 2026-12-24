import Foundation

// macOS 菜单栏工作台的数据模型与纯领域规则（Phase 1）。
// 契约来源：backend/openapi.json、frontend/src/features/{home,material-prep,inbox,invoice-intake,payment-intake}。
// 所有网络模型用 `FachuanJSON.decoder()` 解码（snake_case 自动映射）。

// MARK: - 顶栏 / 筛选

public enum MenuBarTab: String, CaseIterable, Codable, Identifiable, Sendable {
    case courtSms
    case inbox
    case finance

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .courtSms: return "法院短信"
        case .inbox: return "收件箱"
        case .finance: return "收款发票"
        }
    }
}

public enum MenuBarInboxSourceFilter: String, CaseIterable, Codable, Identifiable, Sendable {
    case all
    case court
    case imap

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .all: return "全部"
        case .court: return "一张网"
        case .imap: return "邮箱"
        }
    }

    /// 列表/计数共用的 `source_type` 查询值：全部必须显式列出两类，避免把材料包捞进来。
    public var sourceTypeParam: String {
        switch self {
        case .all: return "court,imap"
        case .court: return "court"
        case .imap: return "imap"
        }
    }
}

public enum MenuBarFinanceFilter: String, CaseIterable, Codable, Identifiable, Sendable {
    case all
    case payment
    case invoice

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .all: return "全部"
        case .payment: return "收款"
        case .invoice: return "发票"
        }
    }
}

/// 菜单栏主按钮点缀色风味（偏好设置可选，默认海拉鲁蓝）。
public enum MenuBarFlavor: String, CaseIterable, Codable, Identifiable, Sendable {
    case hyrule
    case jade
    case ruins

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .hyrule: return "海拉鲁蓝"
        case .jade: return "左纳乌翡翠"
        case .ruins: return "遗迹古金"
        }
    }
}

/// 菜单栏工作台的全部持久化偏好（由 App 壳 `SettingsStore` 读写，UI 只通过绑定改）。
public struct MenuBarPreferences: Equatable, Sendable {
    public var flavor: MenuBarFlavor
    public var lastTailDigits: String
    public var idleTheatreEnabled: Bool
    public var idleTimeoutSeconds: Int
    /// 用户自选本地循环视频的 Security-Scoped Bookmark；nil = 未选择。
    public var theatreVideoBookmark: Data?

    public init(
        flavor: MenuBarFlavor = .hyrule,
        lastTailDigits: String = "",
        idleTheatreEnabled: Bool = true,
        idleTimeoutSeconds: Int = 15,
        theatreVideoBookmark: Data? = nil
    ) {
        self.flavor = flavor
        self.lastTailDigits = lastTailDigits
        self.idleTheatreEnabled = idleTheatreEnabled
        self.idleTimeoutSeconds = idleTimeoutSeconds
        self.theatreVideoBookmark = theatreVideoBookmark
    }

    public static let `default` = MenuBarPreferences()
}

public enum CourtSmsEntrySource: String, Codable, Equatable, Sendable {
    case sms
    case material
}

public enum CourtSmsFlowPhase: String, Equatable, Sendable {
    case idle
    case submitting
    case processing
    case done
    case timeout
}

public enum CourtSmsCollectPhase: String, Equatable, Sendable {
    case idle
    case starting
    case running
    case done
    case failed
}

// MARK: - 法院短信

public struct CourtSmsItem: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var content: String
    public var receivedAt: String
    public var smsType: String?
    public var status: String
    public var caseName: String?
    public var sourceChannel: String?
    public var sender: String?
    public var errorMessage: String?
    public var hasDocuments: Bool
    public var feishuSent: Bool
    public var createdAt: String

    public init(
        id: Int,
        content: String,
        receivedAt: String,
        smsType: String? = nil,
        status: String,
        caseName: String? = nil,
        sourceChannel: String? = nil,
        sender: String? = nil,
        errorMessage: String? = nil,
        hasDocuments: Bool = false,
        feishuSent: Bool = false,
        createdAt: String = ""
    ) {
        self.id = id
        self.content = content
        self.receivedAt = receivedAt
        self.smsType = smsType
        self.status = status
        self.caseName = caseName
        self.sourceChannel = sourceChannel
        self.sender = sender
        self.errorMessage = errorMessage
        self.hasDocuments = hasDocuments
        self.feishuSent = feishuSent
        self.createdAt = createdAt
    }

    public var isPendingManual: Bool { status == "pending_manual" }
    public var isCompleted: Bool { status == "completed" }
    public var statusLabel: String { CourtSmsPipeline.statusLabel(status) }
}

public struct CourtSmsPage: Codable, Equatable, Sendable {
    public var items: [CourtSmsItem]
    public var count: Int

    public init(items: [CourtSmsItem] = [], count: Int = 0) {
        self.items = items
        self.count = count
    }
}

public struct CourtSmsCollectCapability: Codable, Equatable, Sendable {
    public var mode: String
    public var plugins: Bool
    public var usesBrowser: Bool

    public init(mode: String, plugins: Bool = false, usesBrowser: Bool = false) {
        self.mode = mode
        self.plugins = plugins
        self.usesBrowser = usesBrowser
    }

    public var requiresDigits: Bool { mode == "browser" }
}

public struct CourtSmsCollectStart: Codable, Equatable, Sendable {
    public var jobId: String
    public var mode: String

    public init(jobId: String, mode: String = "") {
        self.jobId = jobId
        self.mode = mode
    }
}

public struct CourtSmsCollectImported: Codable, Equatable, Identifiable, Sendable {
    public var smsId: Int
    public var caseNumber: String
    public var court: String
    public var subject: String

    public var id: Int { smsId }

    public init(smsId: Int, caseNumber: String = "", court: String = "", subject: String = "") {
        self.smsId = smsId
        self.caseNumber = caseNumber
        self.court = court
        self.subject = subject
    }

    private enum CodingKeys: String, CodingKey {
        case smsId, caseNumber, court, subject
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        smsId = try c.decode(Int.self, forKey: .smsId)
        caseNumber = try c.decodeIfPresent(String.self, forKey: .caseNumber) ?? ""
        court = try c.decodeIfPresent(String.self, forKey: .court) ?? ""
        subject = try c.decodeIfPresent(String.self, forKey: .subject) ?? ""
    }
}

public struct CourtSmsCollectJobStatus: Codable, Equatable, Sendable {
    public var status: String
    public var mode: String
    public var message: String
    public var imported: [CourtSmsCollectImported]
    public var skipped: [String]
    public var failed: [String]
    public var updatedAt: String

    public init(
        status: String,
        mode: String = "",
        message: String = "",
        imported: [CourtSmsCollectImported] = [],
        skipped: [String] = [],
        failed: [String] = [],
        updatedAt: String = ""
    ) {
        self.status = status
        self.mode = mode
        self.message = message
        self.imported = imported
        self.skipped = skipped
        self.failed = failed
        self.updatedAt = updatedAt
    }

    private enum CodingKeys: String, CodingKey {
        case status, mode, message, imported, skipped, failed, updatedAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = try c.decode(String.self, forKey: .status)
        mode = try c.decodeIfPresent(String.self, forKey: .mode) ?? ""
        message = try c.decodeIfPresent(String.self, forKey: .message) ?? ""
        imported = try c.decodeIfPresent([CourtSmsCollectImported].self, forKey: .imported) ?? []
        skipped = try c.decodeIfPresent([String].self, forKey: .skipped) ?? []
        failed = try c.decodeIfPresent([String].self, forKey: .failed) ?? []
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt) ?? ""
    }
}

public struct SkippedFile: Codable, Equatable, Identifiable, Sendable {
    public var name: String
    public var reason: String

    public var id: String { "\(name)|\(reason)" }

    public init(name: String, reason: String) {
        self.name = name
        self.reason = reason
    }
}

public struct CourtSmsMaterialIntake: Codable, Equatable, Sendable {
    public var saved: [String]
    public var skipped: [SkippedFile]

    public init(saved: [String] = [], skipped: [SkippedFile] = []) {
        self.saved = saved
        self.skipped = skipped
    }

    private enum CodingKeys: String, CodingKey {
        case saved, skipped
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        saved = try c.decodeIfPresent([String].self, forKey: .saved) ?? []
        skipped = try c.decodeIfPresent([SkippedFile].self, forKey: .skipped) ?? []
    }
}

public struct CourtSmsSubmitData: Codable, Equatable, Sendable {
    public var id: Int
    public var status: String
    public var createdAt: String?
    public var materials: CourtSmsMaterialIntake?

    public init(id: Int, status: String = "", createdAt: String? = nil, materials: CourtSmsMaterialIntake? = nil) {
        self.id = id
        self.status = status
        self.createdAt = createdAt
        self.materials = materials
    }

    private enum CodingKeys: String, CodingKey {
        case id, status, createdAt, materials
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? ""
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt)
        materials = try c.decodeIfPresent(CourtSmsMaterialIntake.self, forKey: .materials)
    }
}

public struct CourtSmsSubmitResponse: Codable, Equatable, Sendable {
    public var success: Bool
    public var data: CourtSmsSubmitData?
    /// 后端业务失败时的说明字段（schema 未声明，交联补充；与 Web `CourtSMSSubmitOut & {message?}` 同口径）。
    public var message: String?

    public init(success: Bool, data: CourtSmsSubmitData? = nil, message: String? = nil) {
        self.success = success
        self.data = data
        self.message = message
    }

    private enum CodingKeys: String, CodingKey {
        case success, data, message
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        success = try c.decodeIfPresent(Bool.self, forKey: .success) ?? true
        data = try c.decodeIfPresent(CourtSmsSubmitData.self, forKey: .data)
        message = try c.decodeIfPresent(String.self, forKey: .message)
    }
}

public struct CourtSmsDocument: Codable, Equatable, Identifiable, Sendable {
    public var documentId: Int?
    public var name: String
    public var source: String
    public var downloadUrl: String?

    public var id: String { "\(documentId.map(String.init) ?? "nil")|\(name)" }

    public init(documentId: Int? = nil, name: String, source: String = "", downloadUrl: String? = nil) {
        self.documentId = documentId
        self.name = name
        self.source = source
        self.downloadUrl = downloadUrl
    }

    private enum CodingKeys: String, CodingKey {
        case documentId = "id"
        case name, source, downloadUrl
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        documentId = try c.decodeIfPresent(Int.self, forKey: .documentId)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        source = try c.decodeIfPresent(String.self, forKey: .source) ?? ""
        downloadUrl = try c.decodeIfPresent(String.self, forKey: .downloadUrl)
    }
}

public struct CourtSmsCaseRef: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var name: String

    public init(id: Int, name: String = "") {
        self.id = id
        self.name = name
    }
}

public struct CourtSmsDetail: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var content: String
    public var receivedAt: String
    public var sourceChannel: String?
    public var sender: String?
    public var deviceMark: String?
    public var smsType: String?
    public var downloadLinks: [String]
    public var caseNumbers: [String]
    public var partyNames: [String]
    public var status: String
    public var errorMessage: String?
    public var retryCount: Int
    public var downloadTaskStatus: String?
    public var downloadTaskError: String?
    public var caseRef: CourtSmsCaseRef?
    public var documents: [CourtSmsDocument]
    public var feishuSentAt: String?
    public var feishuError: String?
    public var notificationResults: [String: JSONValue]?
    public var createdAt: String
    public var updatedAt: String

    public init(
        id: Int,
        content: String,
        receivedAt: String,
        sourceChannel: String? = nil,
        sender: String? = nil,
        deviceMark: String? = nil,
        smsType: String? = nil,
        downloadLinks: [String] = [],
        caseNumbers: [String] = [],
        partyNames: [String] = [],
        status: String,
        errorMessage: String? = nil,
        retryCount: Int = 0,
        downloadTaskStatus: String? = nil,
        downloadTaskError: String? = nil,
        caseRef: CourtSmsCaseRef? = nil,
        documents: [CourtSmsDocument] = [],
        feishuSentAt: String? = nil,
        feishuError: String? = nil,
        notificationResults: [String: JSONValue]? = nil,
        createdAt: String = "",
        updatedAt: String = ""
    ) {
        self.id = id
        self.content = content
        self.receivedAt = receivedAt
        self.sourceChannel = sourceChannel
        self.sender = sender
        self.deviceMark = deviceMark
        self.smsType = smsType
        self.downloadLinks = downloadLinks
        self.caseNumbers = caseNumbers
        self.partyNames = partyNames
        self.status = status
        self.errorMessage = errorMessage
        self.retryCount = retryCount
        self.downloadTaskStatus = downloadTaskStatus
        self.downloadTaskError = downloadTaskError
        self.caseRef = caseRef
        self.documents = documents
        self.feishuSentAt = feishuSentAt
        self.feishuError = feishuError
        self.notificationResults = notificationResults
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }

    private enum CodingKeys: String, CodingKey {
        case id, content, receivedAt, sourceChannel, sender, deviceMark, smsType
        case downloadLinks, caseNumbers, partyNames, status, errorMessage, retryCount
        case downloadTaskStatus, downloadTaskError
        case caseRef = "case"
        case documents, feishuSentAt, feishuError, notificationResults, createdAt, updatedAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        content = try c.decodeIfPresent(String.self, forKey: .content) ?? ""
        receivedAt = try c.decodeIfPresent(String.self, forKey: .receivedAt) ?? ""
        sourceChannel = try c.decodeIfPresent(String.self, forKey: .sourceChannel)
        sender = try c.decodeIfPresent(String.self, forKey: .sender)
        deviceMark = try c.decodeIfPresent(String.self, forKey: .deviceMark)
        smsType = try c.decodeIfPresent(String.self, forKey: .smsType)
        downloadLinks = try c.decodeIfPresent([String].self, forKey: .downloadLinks) ?? []
        caseNumbers = try c.decodeIfPresent([String].self, forKey: .caseNumbers) ?? []
        partyNames = try c.decodeIfPresent([String].self, forKey: .partyNames) ?? []
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? ""
        errorMessage = try c.decodeIfPresent(String.self, forKey: .errorMessage)
        retryCount = try c.decodeIfPresent(Int.self, forKey: .retryCount) ?? 0
        downloadTaskStatus = try c.decodeIfPresent(String.self, forKey: .downloadTaskStatus)
        downloadTaskError = try c.decodeIfPresent(String.self, forKey: .downloadTaskError)
        caseRef = try c.decodeIfPresent(CourtSmsCaseRef.self, forKey: .caseRef)
        documents = try c.decodeIfPresent([CourtSmsDocument].self, forKey: .documents) ?? []
        feishuSentAt = try c.decodeIfPresent(String.self, forKey: .feishuSentAt)
        feishuError = try c.decodeIfPresent(String.self, forKey: .feishuError)
        notificationResults = try c.decodeIfPresent([String: JSONValue].self, forKey: .notificationResults)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt) ?? ""
    }
}

public struct CourtSmsAssignCaseResult: Codable, Equatable, Sendable {
    public var success: Bool
    public var data: JSONValue?

    public init(success: Bool, data: JSONValue? = nil) {
        self.success = success
        self.data = data
    }

    private enum CodingKeys: String, CodingKey {
        case success, data
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        success = try c.decodeIfPresent(Bool.self, forKey: .success) ?? true
        data = try c.decodeIfPresent(JSONValue.self, forKey: .data)
    }
}

public struct CourtSmsCaseOption: Codable, Equatable, Identifiable, Sendable {
    public var caseId: Int
    public var name: String
    public var status: String?
    public var contractId: Int?

    public var id: Int { caseId }

    public init(caseId: Int, name: String, status: String? = nil, contractId: Int? = nil) {
        self.caseId = caseId
        self.name = name
        self.status = status
        self.contractId = contractId
    }

    private enum CodingKeys: String, CodingKey {
        case caseId = "id"
        case name, status, contractId
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        caseId = try c.decode(Int.self, forKey: .caseId)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        status = try c.decodeIfPresent(String.self, forKey: .status)
        contractId = try c.decodeIfPresent(Int.self, forKey: .contractId)
    }
}

// MARK: - 法院短信阶段 / 状态机纯映射

public enum CourtSmsTerminal: String, Equatable, Sendable {
    case completed
    case failed
    case manual
}

public struct CourtSmsStageInfo: Equatable, Sendable {
    public let stage: Int
    public let terminal: CourtSmsTerminal?
    public let failedAt: Int?
}

public struct CourtSmsStageDisplay: Equatable, Sendable {
    public let current: Int
    public let failedAt: Int?
}

public enum CourtSmsPipeline {
    public static let smsStages = ["解析短信", "下载文书", "匹配案件", "重命名归档", "发送通知"]
    public static let materialStages = ["解析材料", "匹配案件", "重命名归档", "发送通知"]

    public static let statusLabels: [String: String] = [
        "pending": "待处理",
        "parsing": "解析中",
        "downloading": "下载中",
        "download_failed": "下载失败",
        "matching": "匹配中",
        "pending_manual": "待人工处理",
        "renaming": "重命名中",
        "notifying": "通知中",
        "completed": "已完成",
        "failed": "处理失败",
    ]

    public static let smsTypeLabels: [String: String] = [
        "document_delivery": "文书送达",
        "info_notification": "信息通知",
        "filing_notification": "立案通知",
    ]

    public static func stages(for source: CourtSmsEntrySource) -> [String] {
        source == .material ? materialStages : smsStages
    }

    public static func statusLabel(_ status: String) -> String {
        statusLabels[status] ?? status
    }

    public static func stageInfo(for status: String) -> CourtSmsStageInfo {
        switch status {
        case "pending", "parsing":
            return CourtSmsStageInfo(stage: 0, terminal: nil, failedAt: nil)
        case "downloading":
            return CourtSmsStageInfo(stage: 1, terminal: nil, failedAt: nil)
        case "download_failed":
            return CourtSmsStageInfo(stage: 1, terminal: nil, failedAt: 1)
        case "matching":
            return CourtSmsStageInfo(stage: 2, terminal: nil, failedAt: nil)
        case "pending_manual":
            return CourtSmsStageInfo(stage: 2, terminal: .manual, failedAt: nil)
        case "renaming":
            return CourtSmsStageInfo(stage: 3, terminal: nil, failedAt: nil)
        case "notifying":
            return CourtSmsStageInfo(stage: 4, terminal: nil, failedAt: nil)
        case "completed":
            return CourtSmsStageInfo(stage: smsStages.count, terminal: .completed, failedAt: nil)
        case "failed":
            return CourtSmsStageInfo(stage: 2, terminal: .failed, failedAt: nil)
        default:
            return CourtSmsStageInfo(stage: 0, terminal: nil, failedAt: nil)
        }
    }

    public static func stageIndexFromRaw(_ rawStage: Int, source: CourtSmsEntrySource) -> Int {
        if source == .sms { return max(0, rawStage) }
        return rawStage <= 1 ? 0 : rawStage - 1
    }

    public static func stageIndexFor(status: String, source: CourtSmsEntrySource) -> Int {
        let info = stageInfo(for: status)
        if source == .sms || info.stage == 0 { return info.stage }
        return max(0, info.stage - 1)
    }

    public static func failedStage(for status: String, source: CourtSmsEntrySource) -> Int? {
        let info = stageInfo(for: status)
        guard let failedAt = info.failedAt else { return nil }
        return stageIndexFromRaw(failedAt, source: source)
    }

    public static func stageForDisplay(
        status: String,
        source: CourtSmsEntrySource,
        maxStage: Int
    ) -> CourtSmsStageDisplay {
        let total = stages(for: source).count
        let info = stageInfo(for: status)
        if info.terminal == .completed {
            return CourtSmsStageDisplay(current: total, failedAt: nil)
        }
        if let failed = failedStage(for: status, source: source) {
            return CourtSmsStageDisplay(current: failed, failedAt: failed)
        }
        let observed = stageIndexFor(status: status, source: source)
        let remembered = stageIndexFromRaw(maxStage, source: source)
        let progressed = min(total, max(observed, remembered))
        if info.terminal == .failed {
            let stoppedAt = remembered > 0 ? min(total - 1, remembered) : progressed
            return CourtSmsStageDisplay(current: stoppedAt, failedAt: stoppedAt)
        }
        return CourtSmsStageDisplay(current: progressed, failedAt: nil)
    }

    /// 代收 job 状态（queued / verifying / downloading / done / failed）→ 五步进度条下标。
    public static func collectStageIndex(for status: String) -> Int {
        switch status {
        case "queued": return 0
        case "verifying": return 1
        case "downloading": return 1
        case "done": return smsStages.count
        case "failed": return 0
        default: return 0
        }
    }

    public static func collectStageText(for status: String) -> String {
        switch status {
        case "queued": return "已排队，正在等后台开始…"
        case "verifying": return "正在核验手机号后四位…"
        case "downloading": return "正在下载送达文书…"
        default: return ""
        }
    }
}

// MARK: - 剪贴板法院短信识别 / 代收输入（纯函数）

public enum CourtSmsClipboardDetector {
    /// 只判断剪贴板文本是否「像法院送达短信」：命中 **送达 / zxfw / 案号 / 12368 / 一张网**
    /// 等法院强特征；不联网、不落日志，真正填入仍需用户在提示条上确认。
    public static func looksLikeCourtSms(_ text: String) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard trimmed.count >= 6 else { return false }
        let lower = trimmed.lowercased()
        if lower.contains("zxfw") { return true }
        if trimmed.contains("一张网") { return true }
        if trimmed.contains("12368") { return true }

        let courtSignals = ["人民法院", "法院"]
        let deliverySignals = ["送达", "文书", "传票", "判决", "裁定", "开庭", "举证", "应诉", "查收", "领取", "立案"]
        if courtSignals.contains(where: { trimmed.contains($0) })
            && deliverySignals.contains(where: { trimmed.contains($0) }) {
            return true
        }
        // 普通快递/外卖也会说「送达 + 查收/链接」；只有同时出现法院语境词
        // 或法院文书固定名称才判为法院短信，避免乱弹「填入」提示。
        let courtContext = ["法院", "人民法院", "法官", "案号", "案", "立案", "诉讼", "审判", "开庭", "司法"]
        if trimmed.contains("送达"), courtContext.contains(where: { trimmed.contains($0) }) {
            return true
        }
        return ["开庭传票", "举证通知书", "应诉通知书", "受理案件通知书", "民事判决书", "民事裁定书", "民事调解书"]
            .contains(where: { trimmed.contains($0) })
    }

    /// 后四位只收 4 位（字母/数字：证件号码后四位也走同一输入框）。
    public static func normalizeTailDigits(_ raw: String) -> String {
        let scalars = raw.unicodeScalars.filter { scalar in
            let v = scalar.value
            return (v >= 48 && v <= 57) || (v >= 65 && v <= 90) || (v >= 97 && v <= 122)
        }
        return String(String.UnicodeScalarView(scalars.prefix(4)))
    }

    public static func digitsRequired(_ capability: CourtSmsCollectCapability?) -> Bool {
        capability?.mode == "browser"
    }

    public static func canCollect(text: String, digits: String) -> Bool {
        !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && normalizeTailDigits(digits).count == 4
    }

    public static func capabilityHint(_ capability: CourtSmsCollectCapability?) -> String {
        guard let capability else { return "正在检查这台机器怎么取文书…" }
        if capability.mode == "api" { return "本机有插件：直连法院接口核验后四位，点一下就收" }
        return "这台机器没有私有插件，必须填手机号后四位（会用浏览器打开送达页核验）"
    }

    public static func collectStageText(_ status: String) -> String {
        CourtSmsPipeline.collectStageText(for: status)
    }
}

// MARK: - 收件箱

public struct InboxAttachment: Codable, Equatable, Identifiable, Sendable {
    public var filename: String
    public var originalFilename: String?
    public var customFilename: String?
    public var size: Int
    public var contentType: String
    public var partIndex: Int
    public var pageCount: Int?
    public var expandedFrom: String?
    public var sha256: String?
    public var convertSkipped: [String: String]?

    public var id: Int { partIndex }

    public var displayName: String {
        for candidate in [customFilename, originalFilename, filename] {
            let trimmed = candidate?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if !trimmed.isEmpty { return trimmed }
        }
        return "附件 \(partIndex)"
    }

    public init(
        filename: String,
        originalFilename: String? = nil,
        customFilename: String? = nil,
        size: Int = 0,
        contentType: String = "application/octet-stream",
        partIndex: Int = 0,
        pageCount: Int? = nil,
        expandedFrom: String? = nil,
        sha256: String? = nil,
        convertSkipped: [String: String]? = nil
    ) {
        self.filename = filename
        self.originalFilename = originalFilename
        self.customFilename = customFilename
        self.size = size
        self.contentType = contentType
        self.partIndex = partIndex
        self.pageCount = pageCount
        self.expandedFrom = expandedFrom
        self.sha256 = sha256
        self.convertSkipped = convertSkipped
    }
}

public struct InboxMessageRow: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var sourceName: String
    public var sourceType: String
    public var subject: String
    public var sender: String
    public var recipient: String
    public var receivedAt: String
    public var hasAttachments: Bool
    public var attachmentCount: Int
    public var attachments: [InboxAttachment]
    public var isRead: Bool
    public var convertedMessageId: Int?

    public init(
        id: Int,
        sourceName: String = "",
        sourceType: String = "",
        subject: String = "",
        sender: String = "",
        recipient: String = "",
        receivedAt: String = "",
        hasAttachments: Bool = false,
        attachmentCount: Int = 0,
        attachments: [InboxAttachment] = [],
        isRead: Bool = false,
        convertedMessageId: Int? = nil
    ) {
        self.id = id
        self.sourceName = sourceName
        self.sourceType = sourceType
        self.subject = subject
        self.sender = sender
        self.recipient = recipient
        self.receivedAt = receivedAt
        self.hasAttachments = hasAttachments
        self.attachmentCount = attachmentCount
        self.attachments = attachments
        self.isRead = isRead
        self.convertedMessageId = convertedMessageId
    }

    private enum CodingKeys: String, CodingKey {
        case id, sourceName, sourceType, subject, sender, recipient, receivedAt
        case hasAttachments, attachmentCount, attachments, isRead, convertedMessageId
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        sourceName = try c.decodeIfPresent(String.self, forKey: .sourceName) ?? ""
        sourceType = try c.decodeIfPresent(String.self, forKey: .sourceType) ?? ""
        subject = try c.decodeIfPresent(String.self, forKey: .subject) ?? ""
        sender = try c.decodeIfPresent(String.self, forKey: .sender) ?? ""
        recipient = try c.decodeIfPresent(String.self, forKey: .recipient) ?? ""
        receivedAt = try c.decodeIfPresent(String.self, forKey: .receivedAt) ?? ""
        hasAttachments = try c.decodeIfPresent(Bool.self, forKey: .hasAttachments) ?? false
        attachmentCount = try c.decodeIfPresent(Int.self, forKey: .attachmentCount) ?? 0
        attachments = try c.decodeIfPresent([InboxAttachment].self, forKey: .attachments) ?? []
        isRead = try c.decodeIfPresent(Bool.self, forKey: .isRead) ?? false
        convertedMessageId = try c.decodeIfPresent(Int.self, forKey: .convertedMessageId)
    }

    public var isUnread: Bool { !isRead }
    public var sourceLabel: String { InboxDisplay.sourceLabel(sourceType) }
}

public struct InboxMessageDetail: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var sourceName: String
    public var sourceType: String
    public var subject: String
    public var sender: String
    public var recipient: String
    public var receivedAt: String
    public var hasAttachments: Bool
    public var attachmentCount: Int
    public var attachments: [InboxAttachment]
    public var isRead: Bool
    public var readAt: String?
    public var convertedMessageId: Int?
    public var bodyText: String
    public var bodyHtml: String
    public var draftState: [String: JSONValue]?

    public init(
        id: Int,
        sourceName: String = "",
        sourceType: String = "",
        subject: String = "",
        sender: String = "",
        recipient: String = "",
        receivedAt: String = "",
        hasAttachments: Bool = false,
        attachmentCount: Int = 0,
        attachments: [InboxAttachment] = [],
        isRead: Bool = false,
        readAt: String? = nil,
        convertedMessageId: Int? = nil,
        bodyText: String = "",
        bodyHtml: String = "",
        draftState: [String: JSONValue]? = nil
    ) {
        self.id = id
        self.sourceName = sourceName
        self.sourceType = sourceType
        self.subject = subject
        self.sender = sender
        self.recipient = recipient
        self.receivedAt = receivedAt
        self.hasAttachments = hasAttachments
        self.attachmentCount = attachmentCount
        self.attachments = attachments
        self.isRead = isRead
        self.readAt = readAt
        self.convertedMessageId = convertedMessageId
        self.bodyText = bodyText
        self.bodyHtml = bodyHtml
        self.draftState = draftState
    }

    private enum CodingKeys: String, CodingKey {
        case id, sourceName, sourceType, subject, sender, recipient, receivedAt
        case hasAttachments, attachmentCount, attachments, isRead, readAt, convertedMessageId
        case bodyText, bodyHtml, draftState
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        sourceName = try c.decodeIfPresent(String.self, forKey: .sourceName) ?? ""
        sourceType = try c.decodeIfPresent(String.self, forKey: .sourceType) ?? ""
        subject = try c.decodeIfPresent(String.self, forKey: .subject) ?? ""
        sender = try c.decodeIfPresent(String.self, forKey: .sender) ?? ""
        recipient = try c.decodeIfPresent(String.self, forKey: .recipient) ?? ""
        receivedAt = try c.decodeIfPresent(String.self, forKey: .receivedAt) ?? ""
        hasAttachments = try c.decodeIfPresent(Bool.self, forKey: .hasAttachments) ?? false
        attachmentCount = try c.decodeIfPresent(Int.self, forKey: .attachmentCount) ?? 0
        attachments = try c.decodeIfPresent([InboxAttachment].self, forKey: .attachments) ?? []
        isRead = try c.decodeIfPresent(Bool.self, forKey: .isRead) ?? false
        readAt = try c.decodeIfPresent(String.self, forKey: .readAt)
        convertedMessageId = try c.decodeIfPresent(Int.self, forKey: .convertedMessageId)
        bodyText = try c.decodeIfPresent(String.self, forKey: .bodyText) ?? ""
        bodyHtml = try c.decodeIfPresent(String.self, forKey: .bodyHtml) ?? ""
        draftState = try c.decodeIfPresent([String: JSONValue].self, forKey: .draftState)
    }

    public var sourceLabel: String { InboxDisplay.sourceLabel(sourceType) }
}

public struct InboxCounts: Codable, Equatable, Sendable {
    public var total: Int
    public var unread: Int

    public init(total: Int = 0, unread: Int = 0) {
        self.total = max(0, total)
        self.unread = max(0, min(max(0, unread), max(0, total)))
    }

    private enum CodingKeys: String, CodingKey {
        case total, unread
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let total = try c.decodeIfPresent(Int.self, forKey: .total) ?? 0
        let unread = try c.decodeIfPresent(Int.self, forKey: .unread) ?? 0
        self.init(total: total, unread: unread)
    }
}

public struct ReadStateResult: Codable, Equatable, Sendable {
    public var ok: Bool
    public var messageId: Int
    public var isRead: Bool
    public var readAt: String?

    public init(ok: Bool = true, messageId: Int, isRead: Bool, readAt: String? = nil) {
        self.ok = ok
        self.messageId = messageId
        self.isRead = isRead
        self.readAt = readAt
    }

    private enum CodingKeys: String, CodingKey {
        case ok, messageId, isRead, readAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = try c.decodeIfPresent(Bool.self, forKey: .ok) ?? true
        messageId = try c.decodeIfPresent(Int.self, forKey: .messageId) ?? 0
        isRead = try c.decodeIfPresent(Bool.self, forKey: .isRead) ?? false
        readAt = try c.decodeIfPresent(String.self, forKey: .readAt)
    }
}

public struct ConvertResult: Codable, Equatable, Sendable {
    public var ok: Bool
    public var messageId: Int
    public var packId: Int

    public init(ok: Bool = true, messageId: Int, packId: Int) {
        self.ok = ok
        self.messageId = messageId
        self.packId = packId
    }
}

public struct SubmitToSmsResult: Codable, Equatable, Sendable {
    public var success: Bool
    public var smsId: Int
    public var created: Bool
    public var attachmentCount: Int
    public var skipped: [SkippedFile]

    public init(
        success: Bool = true,
        smsId: Int,
        created: Bool = true,
        attachmentCount: Int = 0,
        skipped: [SkippedFile] = []
    ) {
        self.success = success
        self.smsId = smsId
        self.created = created
        self.attachmentCount = attachmentCount
        self.skipped = skipped
    }

    private enum CodingKeys: String, CodingKey {
        case success, smsId, created, attachmentCount, skipped
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        success = try c.decodeIfPresent(Bool.self, forKey: .success) ?? true
        smsId = try c.decodeIfPresent(Int.self, forKey: .smsId) ?? 0
        created = try c.decodeIfPresent(Bool.self, forKey: .created) ?? false
        attachmentCount = try c.decodeIfPresent(Int.self, forKey: .attachmentCount) ?? 0
        skipped = try c.decodeIfPresent([SkippedFile].self, forKey: .skipped) ?? []
    }
}

public struct ArchiveMessageResult: Codable, Equatable, Sendable {
    public var success: Bool
    public var folderName: String
    public var folderPath: String
    public var files: [String]
    public var summary: String
    public var created: Bool

    public init(
        success: Bool = true,
        folderName: String = "",
        folderPath: String = "",
        files: [String] = [],
        summary: String = "",
        created: Bool = false
    ) {
        self.success = success
        self.folderName = folderName
        self.folderPath = folderPath
        self.files = files
        self.summary = summary
        self.created = created
    }

    private enum CodingKeys: String, CodingKey {
        case success, folderName, folderPath, files, summary, created
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        success = try c.decodeIfPresent(Bool.self, forKey: .success) ?? true
        folderName = try c.decodeIfPresent(String.self, forKey: .folderName) ?? ""
        folderPath = try c.decodeIfPresent(String.self, forKey: .folderPath) ?? ""
        files = try c.decodeIfPresent([String].self, forKey: .files) ?? []
        summary = try c.decodeIfPresent(String.self, forKey: .summary) ?? ""
        created = try c.decodeIfPresent(Bool.self, forKey: .created) ?? false
    }
}

public struct FileToCaseResult: Codable, Equatable, Sendable {
    public var success: Bool
    public var queued: Bool

    public init(success: Bool = true, queued: Bool = true) {
        self.success = success
        self.queued = queued
    }

    private enum CodingKeys: String, CodingKey {
        case success, queued
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        success = try c.decodeIfPresent(Bool.self, forKey: .success) ?? true
        queued = try c.decodeIfPresent(Bool.self, forKey: .queued) ?? true
    }
}

public struct InboxSyncResult: Codable, Equatable, Sendable {
    public var success: Bool
    public var message: String

    public init(success: Bool = true, message: String = "") {
        self.success = success
        self.message = message
    }

    private enum CodingKeys: String, CodingKey {
        case success, message
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        success = try c.decodeIfPresent(Bool.self, forKey: .success) ?? true
        message = try c.decodeIfPresent(String.self, forKey: .message) ?? ""
    }
}

public struct ContractMatchCandidate: Codable, Equatable, Identifiable, Sendable {
    public var contractId: Int
    public var contractName: String
    public var score: Double
    public var reasons: [String]
    public var outstandingAmount: String?
    public var feeMode: String
    public var caveat: String

    public var id: Int { contractId }

    public init(
        contractId: Int,
        contractName: String = "",
        score: Double = 0,
        reasons: [String] = [],
        outstandingAmount: String? = nil,
        feeMode: String = "",
        caveat: String = ""
    ) {
        self.contractId = contractId
        self.contractName = contractName
        self.score = score
        self.reasons = reasons
        self.outstandingAmount = outstandingAmount
        self.feeMode = feeMode
        self.caveat = caveat
    }

    private enum CodingKeys: String, CodingKey {
        case contractId, contractName, score, reasons, outstandingAmount, feeMode, caveat
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        contractId = try c.decode(Int.self, forKey: .contractId)
        contractName = try c.decodeIfPresent(String.self, forKey: .contractName) ?? ""
        score = try c.decodeIfPresent(Double.self, forKey: .score) ?? 0
        reasons = try c.decodeIfPresent([String].self, forKey: .reasons) ?? []
        outstandingAmount = try c.decodeIfPresent(String.self, forKey: .outstandingAmount)
        feeMode = try c.decodeIfPresent(String.self, forKey: .feeMode) ?? ""
        caveat = try c.decodeIfPresent(String.self, forKey: .caveat) ?? ""
    }
}

public struct InboxContractMatch: Codable, Equatable, Sendable {
    public var status: String
    public var candidates: [ContractMatchCandidate]
    public var extractedAmounts: [String]
    public var extractedCaseNumbers: [String]

    public init(
        status: String = "none",
        candidates: [ContractMatchCandidate] = [],
        extractedAmounts: [String] = [],
        extractedCaseNumbers: [String] = []
    ) {
        self.status = status
        self.candidates = candidates
        self.extractedAmounts = extractedAmounts
        self.extractedCaseNumbers = extractedCaseNumbers
    }

    private enum CodingKeys: String, CodingKey {
        case status, candidates, extractedAmounts, extractedCaseNumbers
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? "none"
        candidates = try c.decodeIfPresent([ContractMatchCandidate].self, forKey: .candidates) ?? []
        extractedAmounts = try c.decodeIfPresent([String].self, forKey: .extractedAmounts) ?? []
        extractedCaseNumbers = try c.decodeIfPresent([String].self, forKey: .extractedCaseNumbers) ?? []
    }

    public var hasCandidates: Bool { !candidates.isEmpty && status != "none" }
}

public struct ReturnedFilingSegment: Codable, Equatable, Identifiable, Sendable {
    public var order: Int
    public var pageStart: Int
    public var pageEnd: Int
    public var label: String

    public var id: Int { order }

    public init(order: Int, pageStart: Int = 0, pageEnd: Int = 0, label: String = "") {
        self.order = order
        self.pageStart = pageStart
        self.pageEnd = pageEnd
        self.label = label
    }

    private enum CodingKeys: String, CodingKey {
        case order, pageStart, pageEnd, label
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        order = try c.decodeIfPresent(Int.self, forKey: .order) ?? 0
        pageStart = try c.decodeIfPresent(Int.self, forKey: .pageStart) ?? 0
        pageEnd = try c.decodeIfPresent(Int.self, forKey: .pageEnd) ?? 0
        label = try c.decodeIfPresent(String.self, forKey: .label) ?? ""
    }
}

public struct ReturnedFilingCandidate: Codable, Equatable, Identifiable, Sendable {
    public var targetKind: String
    public var caseId: Int
    public var contractId: Int?
    public var name: String
    public var reason: String
    public var score: Double

    public var id: String { "\(targetKind)|\(caseId)|\(contractId.map(String.init) ?? "nil")|\(name)" }

    public init(
        targetKind: String = "case",
        caseId: Int = 0,
        contractId: Int? = nil,
        name: String,
        reason: String = "",
        score: Double = 0
    ) {
        self.targetKind = targetKind
        self.caseId = caseId
        self.contractId = contractId
        self.name = name
        self.reason = reason
        self.score = score
    }

    private enum CodingKeys: String, CodingKey {
        case targetKind, caseId, contractId, name, reason, score
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        targetKind = try c.decodeIfPresent(String.self, forKey: .targetKind) ?? "case"
        caseId = try c.decodeIfPresent(Int.self, forKey: .caseId) ?? 0
        contractId = try c.decodeIfPresent(Int.self, forKey: .contractId)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        reason = try c.decodeIfPresent(String.self, forKey: .reason) ?? ""
        score = try c.decodeIfPresent(Double.self, forKey: .score) ?? 0
    }
}

public struct ReturnedFiling: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var inboxMessageId: Int
    public var status: String
    public var statusLabel: String
    public var targetKind: String
    public var caseId: Int?
    public var contractId: Int?
    public var caseName: String
    public var matchedBy: String
    public var reviewReason: String
    public var versionFindings: [JSONValue]
    public var folderPath: String
    public var files: [String]
    public var segments: [ReturnedFilingSegment]
    public var candidates: [ReturnedFilingCandidate]
    public var error: String
    public var createdAt: String

    public init(
        id: Int,
        inboxMessageId: Int,
        status: String,
        statusLabel: String = "",
        targetKind: String = "",
        caseId: Int? = nil,
        contractId: Int? = nil,
        caseName: String = "",
        matchedBy: String = "",
        reviewReason: String = "",
        versionFindings: [JSONValue] = [],
        folderPath: String = "",
        files: [String] = [],
        segments: [ReturnedFilingSegment] = [],
        candidates: [ReturnedFilingCandidate] = [],
        error: String = "",
        createdAt: String = ""
    ) {
        self.id = id
        self.inboxMessageId = inboxMessageId
        self.status = status
        self.statusLabel = statusLabel
        self.targetKind = targetKind
        self.caseId = caseId
        self.contractId = contractId
        self.caseName = caseName
        self.matchedBy = matchedBy
        self.reviewReason = reviewReason
        self.versionFindings = versionFindings
        self.folderPath = folderPath
        self.files = files
        self.segments = segments
        self.candidates = candidates
        self.error = error
        self.createdAt = createdAt
    }

    private enum CodingKeys: String, CodingKey {
        case id, inboxMessageId, status, statusLabel, targetKind, caseId, contractId
        case caseName, matchedBy, reviewReason, versionFindings, folderPath, files
        case segments, candidates, error, createdAt
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        inboxMessageId = try c.decodeIfPresent(Int.self, forKey: .inboxMessageId) ?? 0
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? ""
        statusLabel = try c.decodeIfPresent(String.self, forKey: .statusLabel) ?? ""
        targetKind = try c.decodeIfPresent(String.self, forKey: .targetKind) ?? ""
        caseId = try c.decodeIfPresent(Int.self, forKey: .caseId)
        contractId = try c.decodeIfPresent(Int.self, forKey: .contractId)
        caseName = try c.decodeIfPresent(String.self, forKey: .caseName) ?? ""
        matchedBy = try c.decodeIfPresent(String.self, forKey: .matchedBy) ?? ""
        reviewReason = try c.decodeIfPresent(String.self, forKey: .reviewReason) ?? ""
        versionFindings = try c.decodeIfPresent([JSONValue].self, forKey: .versionFindings) ?? []
        folderPath = try c.decodeIfPresent(String.self, forKey: .folderPath) ?? ""
        files = try c.decodeIfPresent([String].self, forKey: .files) ?? []
        segments = try c.decodeIfPresent([ReturnedFilingSegment].self, forKey: .segments) ?? []
        candidates = try c.decodeIfPresent([ReturnedFilingCandidate].self, forKey: .candidates) ?? []
        error = try c.decodeIfPresent(String.self, forKey: .error) ?? ""
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
    }
}

public struct ReturnedFilingList: Codable, Equatable, Sendable {
    public var items: [ReturnedFiling]

    public init(items: [ReturnedFiling] = []) {
        self.items = items
    }

    private enum CodingKeys: String, CodingKey {
        case items
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        items = try c.decodeIfPresent([ReturnedFiling].self, forKey: .items) ?? []
    }
}

public enum InboxDisplay {
    public static let sourceLabels: [String: String] = [
        "court": "一张网",
        "imap": "邮箱",
        "court_sms": "法院短信",
        "manual_upload": "材料包",
        "client_upload": "客户上传",
    ]

    public static func sourceLabel(_ raw: String) -> String {
        sourceLabels[raw] ?? raw
    }

    public static func canConvert(_ row: InboxMessageRow) -> Bool {
        row.hasAttachments && row.sourceType != "manual_upload" && row.sourceType != "client_upload" && row.convertedMessageId == nil
    }

    public static func canArchive(_ row: InboxMessageRow) -> Bool {
        row.sourceType == "imap" && row.hasAttachments
    }
}

// MARK: - 收款 / 发票待认领

public struct SelectableContract: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var name: String
    public var feeMode: String
    public var fixedAmount: String?
    public var paidTotal: String?
    public var outstandingAmount: String?
    public var expiresNote: String

    public init(
        id: Int,
        name: String,
        feeMode: String = "",
        fixedAmount: String? = nil,
        paidTotal: String? = nil,
        outstandingAmount: String? = nil,
        expiresNote: String = ""
    ) {
        self.id = id
        self.name = name
        self.feeMode = feeMode
        self.fixedAmount = fixedAmount
        self.paidTotal = paidTotal
        self.outstandingAmount = outstandingAmount
        self.expiresNote = expiresNote
    }

    private enum CodingKeys: String, CodingKey {
        case id, name, feeMode, fixedAmount, paidTotal, outstandingAmount, expiresNote
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        feeMode = try c.decodeIfPresent(String.self, forKey: .feeMode) ?? ""
        fixedAmount = try c.decodeIfPresent(String.self, forKey: .fixedAmount)
        paidTotal = try c.decodeIfPresent(String.self, forKey: .paidTotal)
        outstandingAmount = try c.decodeIfPresent(String.self, forKey: .outstandingAmount)
        expiresNote = try c.decodeIfPresent(String.self, forKey: .expiresNote) ?? ""
    }
}

public struct IntakeCandidate: Codable, Equatable, Identifiable, Sendable {
    public var contractId: Int
    public var contractName: String
    public var kind: String
    public var score: Double
    public var reasons: [String]
    public var outstandingAmount: String?
    public var feeMode: String
    public var caveat: String

    public var id: String { "\(contractId)|\(kind)" }

    public init(
        contractId: Int,
        contractName: String = "",
        kind: String = "",
        score: Double = 0,
        reasons: [String] = [],
        outstandingAmount: String? = nil,
        feeMode: String = "",
        caveat: String = ""
    ) {
        self.contractId = contractId
        self.contractName = contractName
        self.kind = kind
        self.score = score
        self.reasons = reasons
        self.outstandingAmount = outstandingAmount
        self.feeMode = feeMode
        self.caveat = caveat
    }

    private enum CodingKeys: String, CodingKey {
        case contractId, contractName, kind, score, reasons, outstandingAmount, feeMode, caveat
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        contractId = try c.decode(Int.self, forKey: .contractId)
        contractName = try c.decodeIfPresent(String.self, forKey: .contractName) ?? ""
        kind = try c.decodeIfPresent(String.self, forKey: .kind) ?? ""
        score = try c.decodeIfPresent(Double.self, forKey: .score) ?? 0
        reasons = try c.decodeIfPresent([String].self, forKey: .reasons) ?? []
        outstandingAmount = try c.decodeIfPresent(String.self, forKey: .outstandingAmount)
        feeMode = try c.decodeIfPresent(String.self, forKey: .feeMode) ?? ""
        caveat = try c.decodeIfPresent(String.self, forKey: .caveat) ?? ""
    }
}

public struct ExcludedHint: Codable, Equatable, Identifiable, Sendable {
    public var contractId: Int
    public var contractName: String
    public var excludedBy: String
    public var note: String

    public var id: String { "\(contractId)|\(excludedBy)" }

    public init(contractId: Int, contractName: String = "", excludedBy: String = "", note: String = "") {
        self.contractId = contractId
        self.contractName = contractName
        self.excludedBy = excludedBy
        self.note = note
    }

    private enum CodingKeys: String, CodingKey {
        case contractId, contractName, excludedBy, note
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        contractId = try c.decode(Int.self, forKey: .contractId)
        contractName = try c.decodeIfPresent(String.self, forKey: .contractName) ?? ""
        excludedBy = try c.decodeIfPresent(String.self, forKey: .excludedBy) ?? ""
        note = try c.decodeIfPresent(String.self, forKey: .note) ?? ""
    }
}

public struct PaymentIntakeItem: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var amount: String
    public var receivedAt: String
    public var payerName: String
    public var onBehalfOf: String
    public var displayPayer: String
    public var status: String
    public var statusLabel: String
    public var bankRemark: String
    public var suggestedContractId: Int?
    public var suggestedContractName: String?
    public var confirmedContractId: Int?
    public var confirmedContractName: String?
    public var paymentId: Int?
    public var decisionNote: String
    public var candidates: [IntakeCandidate]
    public var excludedHints: [ExcludedHint]
    public var inboxMessageId: Int
    public var subject: String
    public var sender: String

    public init(
        id: Int,
        amount: String = "",
        receivedAt: String = "",
        payerName: String = "",
        onBehalfOf: String = "",
        displayPayer: String = "",
        status: String = "pending",
        statusLabel: String = "",
        bankRemark: String = "",
        suggestedContractId: Int? = nil,
        suggestedContractName: String? = nil,
        confirmedContractId: Int? = nil,
        confirmedContractName: String? = nil,
        paymentId: Int? = nil,
        decisionNote: String = "",
        candidates: [IntakeCandidate] = [],
        excludedHints: [ExcludedHint] = [],
        inboxMessageId: Int = 0,
        subject: String = "",
        sender: String = ""
    ) {
        self.id = id
        self.amount = amount
        self.receivedAt = receivedAt
        self.payerName = payerName
        self.onBehalfOf = onBehalfOf
        self.displayPayer = displayPayer
        self.status = status
        self.statusLabel = statusLabel
        self.bankRemark = bankRemark
        self.suggestedContractId = suggestedContractId
        self.suggestedContractName = suggestedContractName
        self.confirmedContractId = confirmedContractId
        self.confirmedContractName = confirmedContractName
        self.paymentId = paymentId
        self.decisionNote = decisionNote
        self.candidates = candidates
        self.excludedHints = excludedHints
        self.inboxMessageId = inboxMessageId
        self.subject = subject
        self.sender = sender
    }

    private enum CodingKeys: String, CodingKey {
        case id, amount, receivedAt, payerName, onBehalfOf, displayPayer, status, statusLabel
        case bankRemark, suggestedContractId, suggestedContractName, confirmedContractId
        case confirmedContractName, paymentId, decisionNote, candidates, excludedHints
        case inboxMessageId, subject, sender
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        amount = try c.decodeIfPresent(String.self, forKey: .amount) ?? ""
        receivedAt = try c.decodeIfPresent(String.self, forKey: .receivedAt) ?? ""
        payerName = try c.decodeIfPresent(String.self, forKey: .payerName) ?? ""
        onBehalfOf = try c.decodeIfPresent(String.self, forKey: .onBehalfOf) ?? ""
        displayPayer = try c.decodeIfPresent(String.self, forKey: .displayPayer) ?? ""
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? "pending"
        statusLabel = try c.decodeIfPresent(String.self, forKey: .statusLabel) ?? ""
        bankRemark = try c.decodeIfPresent(String.self, forKey: .bankRemark) ?? ""
        suggestedContractId = try c.decodeIfPresent(Int.self, forKey: .suggestedContractId)
        suggestedContractName = try c.decodeIfPresent(String.self, forKey: .suggestedContractName)
        confirmedContractId = try c.decodeIfPresent(Int.self, forKey: .confirmedContractId)
        confirmedContractName = try c.decodeIfPresent(String.self, forKey: .confirmedContractName)
        paymentId = try c.decodeIfPresent(Int.self, forKey: .paymentId)
        decisionNote = try c.decodeIfPresent(String.self, forKey: .decisionNote) ?? ""
        candidates = try c.decodeIfPresent([IntakeCandidate].self, forKey: .candidates) ?? []
        excludedHints = try c.decodeIfPresent([ExcludedHint].self, forKey: .excludedHints) ?? []
        inboxMessageId = try c.decodeIfPresent(Int.self, forKey: .inboxMessageId) ?? 0
        subject = try c.decodeIfPresent(String.self, forKey: .subject) ?? ""
        sender = try c.decodeIfPresent(String.self, forKey: .sender) ?? ""
    }

    public var isPending: Bool { status == "pending" }
}

public struct PaymentOption: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var amount: String
    public var receivedAt: String
    public var note: String

    public init(id: Int, amount: String = "", receivedAt: String = "", note: String = "") {
        self.id = id
        self.amount = amount
        self.receivedAt = receivedAt
        self.note = note
    }

    private enum CodingKeys: String, CodingKey {
        case id, amount, receivedAt, note
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        amount = try c.decodeIfPresent(String.self, forKey: .amount) ?? ""
        receivedAt = try c.decodeIfPresent(String.self, forKey: .receivedAt) ?? ""
        note = try c.decodeIfPresent(String.self, forKey: .note) ?? ""
    }
}

public struct OffsetInvoice: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var invoiceNumber: String
    public var totalAmount: String?
    public var contractId: Int?
    public var contractName: String
    public var folderSubpath: String

    public init(
        id: Int,
        invoiceNumber: String = "",
        totalAmount: String? = nil,
        contractId: Int? = nil,
        contractName: String = "",
        folderSubpath: String = ""
    ) {
        self.id = id
        self.invoiceNumber = invoiceNumber
        self.totalAmount = totalAmount
        self.contractId = contractId
        self.contractName = contractName
        self.folderSubpath = folderSubpath
    }

    private enum CodingKeys: String, CodingKey {
        case id, invoiceNumber, totalAmount, contractId, contractName, folderSubpath
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        invoiceNumber = try c.decodeIfPresent(String.self, forKey: .invoiceNumber) ?? ""
        totalAmount = try c.decodeIfPresent(String.self, forKey: .totalAmount)
        contractId = try c.decodeIfPresent(Int.self, forKey: .contractId)
        contractName = try c.decodeIfPresent(String.self, forKey: .contractName) ?? ""
        folderSubpath = try c.decodeIfPresent(String.self, forKey: .folderSubpath) ?? ""
    }
}

public struct GroupItem: Codable, Equatable, Sendable {
    public var intakeId: Int?
    public var invoiceId: Int?
    public var invoiceNumber: String
    public var totalAmount: String?

    public init(
        intakeId: Int? = nil,
        invoiceId: Int? = nil,
        invoiceNumber: String = "",
        totalAmount: String? = nil
    ) {
        self.intakeId = intakeId
        self.invoiceId = invoiceId
        self.invoiceNumber = invoiceNumber
        self.totalAmount = totalAmount
    }

    private enum CodingKeys: String, CodingKey {
        case intakeId, invoiceId, invoiceNumber, totalAmount
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        intakeId = try c.decodeIfPresent(Int.self, forKey: .intakeId)
        invoiceId = try c.decodeIfPresent(Int.self, forKey: .invoiceId)
        invoiceNumber = try c.decodeIfPresent(String.self, forKey: .invoiceNumber) ?? ""
        totalAmount = try c.decodeIfPresent(String.self, forKey: .totalAmount)
    }
}

public struct RedGroup: Codable, Equatable, Sendable {
    public var groupKey: String
    public var original: GroupItem?
    public var red: GroupItem
    public var reissue: GroupItem?

    public init(groupKey: String, original: GroupItem? = nil, red: GroupItem, reissue: GroupItem? = nil) {
        self.groupKey = groupKey
        self.original = original
        self.red = red
        self.reissue = reissue
    }

    private enum CodingKeys: String, CodingKey {
        case groupKey, original, red, reissue
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        groupKey = try c.decodeIfPresent(String.self, forKey: .groupKey) ?? ""
        original = try c.decodeIfPresent(GroupItem.self, forKey: .original)
        red = try c.decode(GroupItem.self, forKey: .red)
        reissue = try c.decodeIfPresent(GroupItem.self, forKey: .reissue)
    }
}

public struct InvoiceIntakeItem: Codable, Equatable, Identifiable, Sendable {
    public var id: Int
    public var invoiceNumber: String
    public var invoiceDate: String?
    public var totalAmount: String?
    public var buyerName: String
    public var projectCode: String
    public var remark: String
    public var status: String
    public var statusLabel: String
    public var suggestedContractId: Int?
    public var suggestedContractName: String?
    public var suggestedPaymentId: Int?
    public var paymentPickConfidence: String?
    public var paymentPickNote: String
    public var paymentOptions: [PaymentOption]
    public var confirmedContractId: Int?
    public var confirmedContractName: String?
    public var confirmedPaymentId: Int?
    public var invoiceId: Int?
    public var invoiceDisplayFilename: String
    public var invoiceFolderSubpath: String
    public var decisionNote: String
    public var candidates: [IntakeCandidate]
    public var excludedHints: [ExcludedHint]
    public var inboxMessageId: Int
    public var subject: String
    public var sender: String
    public var originalFilename: String
    public var isRed: Bool
    public var redAgainstNumber: String
    public var redConfirmationNo: String
    public var offsetInvoice: OffsetInvoice?
    public var supersedesIntakeId: Int?
    public var supersededByIntakeId: Int?
    public var reatchGroup: RedGroup?

    public init(
        id: Int,
        invoiceNumber: String = "",
        invoiceDate: String? = nil,
        totalAmount: String? = nil,
        buyerName: String = "",
        projectCode: String = "",
        remark: String = "",
        status: String = "pending",
        statusLabel: String = "",
        suggestedContractId: Int? = nil,
        suggestedContractName: String? = nil,
        suggestedPaymentId: Int? = nil,
        paymentPickConfidence: String? = nil,
        paymentPickNote: String = "",
        paymentOptions: [PaymentOption] = [],
        confirmedContractId: Int? = nil,
        confirmedContractName: String? = nil,
        confirmedPaymentId: Int? = nil,
        invoiceId: Int? = nil,
        invoiceDisplayFilename: String = "",
        invoiceFolderSubpath: String = "",
        decisionNote: String = "",
        candidates: [IntakeCandidate] = [],
        excludedHints: [ExcludedHint] = [],
        inboxMessageId: Int = 0,
        subject: String = "",
        sender: String = "",
        originalFilename: String = "",
        isRed: Bool = false,
        redAgainstNumber: String = "",
        redConfirmationNo: String = "",
        offsetInvoice: OffsetInvoice? = nil,
        supersedesIntakeId: Int? = nil,
        supersededByIntakeId: Int? = nil,
        reatchGroup: RedGroup? = nil
    ) {
        self.id = id
        self.invoiceNumber = invoiceNumber
        self.invoiceDate = invoiceDate
        self.totalAmount = totalAmount
        self.buyerName = buyerName
        self.projectCode = projectCode
        self.remark = remark
        self.status = status
        self.statusLabel = statusLabel
        self.suggestedContractId = suggestedContractId
        self.suggestedContractName = suggestedContractName
        self.suggestedPaymentId = suggestedPaymentId
        self.paymentPickConfidence = paymentPickConfidence
        self.paymentPickNote = paymentPickNote
        self.paymentOptions = paymentOptions
        self.confirmedContractId = confirmedContractId
        self.confirmedContractName = confirmedContractName
        self.confirmedPaymentId = confirmedPaymentId
        self.invoiceId = invoiceId
        self.invoiceDisplayFilename = invoiceDisplayFilename
        self.invoiceFolderSubpath = invoiceFolderSubpath
        self.decisionNote = decisionNote
        self.candidates = candidates
        self.excludedHints = excludedHints
        self.inboxMessageId = inboxMessageId
        self.subject = subject
        self.sender = sender
        self.originalFilename = originalFilename
        self.isRed = isRed
        self.redAgainstNumber = redAgainstNumber
        self.redConfirmationNo = redConfirmationNo
        self.offsetInvoice = offsetInvoice
        self.supersedesIntakeId = supersedesIntakeId
        self.supersededByIntakeId = supersededByIntakeId
        self.reatchGroup = reatchGroup
    }

    private enum CodingKeys: String, CodingKey {
        case id, invoiceNumber, invoiceDate, totalAmount, buyerName, projectCode, remark
        case status, statusLabel, suggestedContractId, suggestedContractName, suggestedPaymentId
        case paymentPickConfidence, paymentPickNote, paymentOptions, confirmedContractId
        case confirmedContractName, confirmedPaymentId, invoiceId, invoiceDisplayFilename
        case invoiceFolderSubpath, decisionNote, candidates, excludedHints, inboxMessageId
        case subject, sender, originalFilename, isRed, redAgainstNumber, redConfirmationNo
        case offsetInvoice, supersedesIntakeId, supersededByIntakeId, reatchGroup
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(Int.self, forKey: .id)
        invoiceNumber = try c.decodeIfPresent(String.self, forKey: .invoiceNumber) ?? ""
        invoiceDate = try c.decodeIfPresent(String.self, forKey: .invoiceDate)
        totalAmount = try c.decodeIfPresent(String.self, forKey: .totalAmount)
        buyerName = try c.decodeIfPresent(String.self, forKey: .buyerName) ?? ""
        projectCode = try c.decodeIfPresent(String.self, forKey: .projectCode) ?? ""
        remark = try c.decodeIfPresent(String.self, forKey: .remark) ?? ""
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? "pending"
        statusLabel = try c.decodeIfPresent(String.self, forKey: .statusLabel) ?? ""
        suggestedContractId = try c.decodeIfPresent(Int.self, forKey: .suggestedContractId)
        suggestedContractName = try c.decodeIfPresent(String.self, forKey: .suggestedContractName)
        suggestedPaymentId = try c.decodeIfPresent(Int.self, forKey: .suggestedPaymentId)
        paymentPickConfidence = try c.decodeIfPresent(String.self, forKey: .paymentPickConfidence)
        paymentPickNote = try c.decodeIfPresent(String.self, forKey: .paymentPickNote) ?? ""
        paymentOptions = try c.decodeIfPresent([PaymentOption].self, forKey: .paymentOptions) ?? []
        confirmedContractId = try c.decodeIfPresent(Int.self, forKey: .confirmedContractId)
        confirmedContractName = try c.decodeIfPresent(String.self, forKey: .confirmedContractName)
        confirmedPaymentId = try c.decodeIfPresent(Int.self, forKey: .confirmedPaymentId)
        invoiceId = try c.decodeIfPresent(Int.self, forKey: .invoiceId)
        invoiceDisplayFilename = try c.decodeIfPresent(String.self, forKey: .invoiceDisplayFilename) ?? ""
        invoiceFolderSubpath = try c.decodeIfPresent(String.self, forKey: .invoiceFolderSubpath) ?? ""
        decisionNote = try c.decodeIfPresent(String.self, forKey: .decisionNote) ?? ""
        candidates = try c.decodeIfPresent([IntakeCandidate].self, forKey: .candidates) ?? []
        excludedHints = try c.decodeIfPresent([ExcludedHint].self, forKey: .excludedHints) ?? []
        inboxMessageId = try c.decodeIfPresent(Int.self, forKey: .inboxMessageId) ?? 0
        subject = try c.decodeIfPresent(String.self, forKey: .subject) ?? ""
        sender = try c.decodeIfPresent(String.self, forKey: .sender) ?? ""
        originalFilename = try c.decodeIfPresent(String.self, forKey: .originalFilename) ?? ""
        isRed = try c.decodeIfPresent(Bool.self, forKey: .isRed) ?? false
        redAgainstNumber = try c.decodeIfPresent(String.self, forKey: .redAgainstNumber) ?? ""
        redConfirmationNo = try c.decodeIfPresent(String.self, forKey: .redConfirmationNo) ?? ""
        offsetInvoice = try c.decodeIfPresent(OffsetInvoice.self, forKey: .offsetInvoice)
        supersedesIntakeId = try c.decodeIfPresent(Int.self, forKey: .supersedesIntakeId)
        supersededByIntakeId = try c.decodeIfPresent(Int.self, forKey: .supersededByIntakeId)
        reatchGroup = try c.decodeIfPresent(RedGroup.self, forKey: .reatchGroup)
    }

    public var isPending: Bool { status == "pending" }

    /// 是否红字发票（票面事实口径：有被冲蓝票号或金额为负；不只信后端 is_red）。
    public var isRedInvoice: Bool {
        if isRed || !redAgainstNumber.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return true }
        guard let totalAmount, let value = Double(totalAmount) else { return false }
        return value < 0
    }
}

public struct PendingSyncResult: Codable, Equatable, Sendable {
    public var days: Int
    public var paymentCreated: Int
    public var invoiceCreated: Int
    public var sourcesSubmitted: Int

    public init(days: Int = 1, paymentCreated: Int = 0, invoiceCreated: Int = 0, sourcesSubmitted: Int = 0) {
        self.days = days
        self.paymentCreated = paymentCreated
        self.invoiceCreated = invoiceCreated
        self.sourcesSubmitted = sourcesSubmitted
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        days = try c.decodeIfPresent(Int.self, forKey: .days) ?? 1
        paymentCreated = try c.decodeIfPresent(Int.self, forKey: .paymentCreated) ?? 0
        invoiceCreated = try c.decodeIfPresent(Int.self, forKey: .invoiceCreated) ?? 0
        sourcesSubmitted = try c.decodeIfPresent(Int.self, forKey: .sourcesSubmitted) ?? 0
    }

    private enum CodingKeys: String, CodingKey {
        case days, paymentCreated, invoiceCreated, sourcesSubmitted
    }
}

public struct IntakeActionResult: Codable, Equatable, Sendable {
    public var success: Bool
    public var message: String
    public var intakeId: Int
    public var status: String
    public var invoiceId: Int?
    public var invoiceDisplayFilename: String
    public var paymentId: Int?

    public init(
        success: Bool = true,
        message: String = "",
        intakeId: Int = 0,
        status: String = "",
        invoiceId: Int? = nil,
        invoiceDisplayFilename: String = "",
        paymentId: Int? = nil
    ) {
        self.success = success
        self.message = message
        self.intakeId = intakeId
        self.status = status
        self.invoiceId = invoiceId
        self.invoiceDisplayFilename = invoiceDisplayFilename
        self.paymentId = paymentId
    }

    private enum CodingKeys: String, CodingKey {
        case success, message, intakeId, status, invoiceId, invoiceDisplayFilename, paymentId
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        success = try c.decodeIfPresent(Bool.self, forKey: .success) ?? true
        message = try c.decodeIfPresent(String.self, forKey: .message) ?? ""
        intakeId = try c.decodeIfPresent(Int.self, forKey: .intakeId) ?? 0
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? ""
        invoiceId = try c.decodeIfPresent(Int.self, forKey: .invoiceId)
        invoiceDisplayFilename = try c.decodeIfPresent(String.self, forKey: .invoiceDisplayFilename) ?? ""
        paymentId = try c.decodeIfPresent(Int.self, forKey: .paymentId)
    }
}

public struct InvoiceCopyReceipt: Codable, Equatable, Sendable {
    public var success: Bool
    public var copied: Int
    public var reason: String?

    public init(success: Bool, copied: Int = 0, reason: String? = nil) {
        self.success = success
        self.copied = copied
        self.reason = reason
    }

    private enum CodingKeys: String, CodingKey {
        case success, copied, reason
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        success = try c.decodeIfPresent(Bool.self, forKey: .success) ?? false
        copied = try c.decodeIfPresent(Int.self, forKey: .copied) ?? 0
        reason = try c.decodeIfPresent(String.self, forKey: .reason)
    }
}

public struct MenuBarCountResponse: Codable, Equatable, Sendable {
    public var count: Int

    public init(count: Int = 0) {
        self.count = count
    }

    private enum CodingKeys: String, CodingKey {
        case count
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        count = try c.decodeIfPresent(Int.self, forKey: .count) ?? 0
    }
}
