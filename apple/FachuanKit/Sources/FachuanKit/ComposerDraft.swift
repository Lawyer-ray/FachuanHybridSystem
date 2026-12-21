import CryptoKit
import Foundation

/// 只使用服务端身份和实际 API 部署；不把 token、用户名、案名用作存储标识。
public struct AccountNamespace: Codable, Hashable, Sendable {
    public let identifier: String
    public let isPersistent: Bool

    public init(apiURL: URL, userID: Int?, tenantID: String? = nil) {
        guard let userID, userID > 0, let origin = OriginPolicy.key(of: apiURL),
              apiURL.user == nil, apiURL.password == nil, apiURL.query == nil, apiURL.fragment == nil,
              apiURL.port != 0 else {
            self = .temporary
            return
        }
        // 与网络层拼接出的实际部署路径一致，不能把不同前缀或有意义的重复斜杠合并。
        let path = FachuanEndpoint.url(baseURL: apiURL, path: "").path(percentEncoded: true)
        let identity = "\(origin)\(path)\n\(userID)\n\(tenantID ?? "")"
        identifier = SHA256.hash(data: Data(identity.utf8)).map { String(format: "%02x", $0) }.joined()
        isPersistent = true
    }

    private init() {
        identifier = UUID().uuidString
        isPersistent = false
    }

    public static var temporary: Self { Self() }
}

/// 名称和 task 来源不参与比较；同号案件/合同、同案不同会话、未建会话的新稿均互不相通。
public struct DraftKey: Codable, Hashable, Sendable {
    public enum Destination: Codable, Hashable, Sendable {
        case session(String)
        case local(UUID)
    }

    public let account: AccountNamespace
    public let destination: Destination
    public let kind: SessionScope.Kind? // nil = 正在确认归属，不等价于 .chat
    public let refID: Int?

    init(account: AccountNamespace, destination: Destination, scope: SessionScope?) {
        self.account = account
        self.destination = destination
        kind = scope?.kind
        refID = scope?.refId
    }

    public var sessionID: String? {
        if case .session(let id) = destination { return id }
        return nil
    }

    func matches(_ scope: SessionScope) -> Bool { kind == scope.kind && refID == scope.refId }
}

public struct SelectionEpoch: Codable, Hashable, Sendable {
    public let key: DraftKey
    let login: UUID
    /// 本地稿绑定真实会话仍是同一次选择，保留编辑器焦点；切换或重登则换代。
    public let generation: UUID
}

/// 选择文件、粘贴和候选查询还需区分同一会话中提交前后的两份输入。
public struct DraftOwner: Codable, Hashable, Sendable {
    public let selection: SelectionEpoch
    let editorID: UUID
}

/// 原件只在内存中随草稿或未确认快照持有。编码仅含元数据；重启后占位，不能跳过上传。
public struct DraftAttachment: Codable, Equatable, Identifiable, Sendable {
    public let id: String
    public let filename: String
    public let mime: String
    public let size: Int
    public private(set) var data: Data?
    public var needsReselection: Bool { data == nil }

    private enum CodingKeys: CodingKey { case id, filename, mime, size }

    public init(_ file: OutgoingAttachment) {
        id = file.id
        filename = file.filename
        mime = file.mime
        size = file.data.count
        data = file.data
    }

    public static let allowedExtensions: Set<String> = ["pdf", "docx", "doc", "png", "jpg", "jpeg", "tif", "tiff", "txt"]
    public static let maxBytes = 20 * 1024 * 1024
}

public enum SendMode: String, Codable, Sendable {
    case message, background, steer, followUp
}

public struct ComposerDraft: Codable, Equatable, Sendable {
    public internal(set) var key: DraftKey
    public internal(set) var revision: UInt64
    var editorID: UUID
    public internal(set) var text = ""
    public internal(set) var attachments: [DraftAttachment] = []
    public internal(set) var mentions: [MentionCandidate] = []
    public internal(set) var quote: SelectionQuote?
    public internal(set) var sendMode: SendMode = .message

    public init() {
        self.init(key: DraftKey(account: .temporary, destination: .local(UUID()), scope: .chat))
    }

    init(key: DraftKey, revision: UInt64 = 0) {
        self.key = key
        self.revision = revision
        editorID = UUID()
    }

    public var hasMaterials: Bool { !attachments.isEmpty || !mentions.isEmpty || quote != nil }
    public var isEmpty: Bool { text.isEmpty && !hasMaterials }
}

extension AgentSession {
    /// 案件可以同时带父合同 ID。任务是来源，不是业务归属；缺失或冲突的锚点不降成通用聊天。
    public var businessScope: SessionScope? {
        guard !sessionId.isEmpty else { return nil }
        if let caseId {
            guard caseId > 0, origin == "case" || origin == "task" else { return nil }
            return SessionScope(kind: .caseGroup, refId: caseId, title: scopeName ?? "")
        }
        if let contractId {
            guard contractId > 0, origin == "contract" || origin == "task" else { return nil }
            return SessionScope(kind: .contract, refId: contractId, title: scopeName ?? "")
        }
        // SessionOut 明确给出 origin；缺失不是通用会话的授权证据。
        return origin == "chat" || origin == "task" ? .chat : nil
    }
}
