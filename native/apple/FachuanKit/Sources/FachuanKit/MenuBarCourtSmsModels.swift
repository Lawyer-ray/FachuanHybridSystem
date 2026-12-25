import Foundation

// 菜单栏工作台 · 法院短信与材料提交线缆模型。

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
