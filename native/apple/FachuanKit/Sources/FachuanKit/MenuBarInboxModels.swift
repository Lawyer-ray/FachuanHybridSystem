import Foundation

// 菜单栏工作台 · 收件箱消息、动作回执与展示规则。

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
    /// MAC-20：一张网 znxx 立案退回补正等结构化紧急标签（服务端 urgency_tag；缺省 nil）。
    public var urgencyTag: String?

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
        urgencyTag: String? = nil,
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
        self.urgencyTag = urgencyTag
        self.convertedMessageId = convertedMessageId
    }

    private enum CodingKeys: String, CodingKey {
        case id, sourceName, sourceType, subject, sender, recipient, receivedAt
        case hasAttachments, attachmentCount, attachments, isRead, convertedMessageId
        case urgencyTag = "urgency_tag"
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

public enum InboxDisplay {
    public static let sourceLabels: [String: String] = [
        "court": "一张网",
        "court_notice": "一张网",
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
