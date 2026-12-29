import Foundation

// MARK: - 域补充契约（后台任务 / 用量 / 文件夹 / 全局搜索 / 微信来件 / Bot）

public struct BackgroundItem: Codable, Equatable, Sendable {
    public var kind: String
    public var id: String
    public var label: String
    public var status: String
    public var agent: String
    public var startedAt: String

    public init(
        kind: String,
        id: String,
        label: String = "",
        status: String = "",
        agent: String = "",
        startedAt: String = ""
    ) {
        self.kind = kind
        self.id = id
        self.label = label
        self.status = status
        self.agent = agent
        self.startedAt = startedAt
    }
}

public struct BackgroundOut: Codable, Equatable, Sendable {
    public var sessionId: String
    public var items: [BackgroundItem]
    public var running: Int

    public init(sessionId: String, items: [BackgroundItem] = [], running: Int = 0) {
        self.sessionId = sessionId
        self.items = items
        self.running = running
    }
}

public struct UsageSummary: Codable, Equatable, Sendable {
    public var runs: Int
    public var okRuns: Int
    public var errorRuns: Int
    public var cancelledRuns: Int
    public var inputTokens: Int
    public var outputTokens: Int
    public var totalTokens: Int
    public var cacheReadTokens: Int
    public var cacheWriteTokens: Int
    public var cacheHitRate: Double
    public var toolCalls: Int
    public var avgDurationMs: Double
    public var errorRate: Double
    public var monthTokens: Int
    public var budgetTokens: Int
    public var budgetWarn: Bool

    public init(
        runs: Int = 0,
        okRuns: Int = 0,
        errorRuns: Int = 0,
        cancelledRuns: Int = 0,
        inputTokens: Int = 0,
        outputTokens: Int = 0,
        totalTokens: Int = 0,
        cacheReadTokens: Int = 0,
        cacheWriteTokens: Int = 0,
        cacheHitRate: Double = 0,
        toolCalls: Int = 0,
        avgDurationMs: Double = 0,
        errorRate: Double = 0,
        monthTokens: Int = 0,
        budgetTokens: Int = 0,
        budgetWarn: Bool = false
    ) {
        self.runs = runs
        self.okRuns = okRuns
        self.errorRuns = errorRuns
        self.cancelledRuns = cancelledRuns
        self.inputTokens = inputTokens
        self.outputTokens = outputTokens
        self.totalTokens = totalTokens
        self.cacheReadTokens = cacheReadTokens
        self.cacheWriteTokens = cacheWriteTokens
        self.cacheHitRate = cacheHitRate
        self.toolCalls = toolCalls
        self.avgDurationMs = avgDurationMs
        self.errorRate = errorRate
        self.monthTokens = monthTokens
        self.budgetTokens = budgetTokens
        self.budgetWarn = budgetWarn
    }
}

public struct AgentTaskReceipt: Codable, Equatable, Sendable {
    public var sessionId: String
    public var taskId: String
    public var taskState: String
    public var title: String

    public init(sessionId: String, taskId: String, taskState: String, title: String = "") {
        self.sessionId = sessionId
        self.taskId = taskId
        self.taskState = taskState
        self.title = title
    }
}

public struct TaskCancelReceipt: Codable, Equatable, Sendable {
    public var success: Bool
    public var taskState: String
    public var message: String

    public init(success: Bool, taskState: String = "", message: String = "") {
        self.success = success
        self.taskState = taskState
        self.message = message
    }
}

public struct FolderEntry: Codable, Equatable, Sendable {
    public var name: String
    public var subpath: String

    public init(name: String, subpath: String) {
        self.name = name
        self.subpath = subpath
    }
}

public struct FolderFileEntry: Codable, Equatable, Sendable {
    public var name: String
    public var subpath: String
    public var size: Int
    public var modifiedAt: String

    public init(name: String, subpath: String, size: Int = 0, modifiedAt: String = "") {
        self.name = name
        self.subpath = subpath
        self.size = size
        self.modifiedAt = modifiedAt
    }
}

public struct FolderEntries: Codable, Equatable, Sendable {
    public var browsable: Bool
    public var message: String?
    public var pathDisplay: String
    public var subpath: String
    public var parentSubpath: String
    public var folders: [FolderEntry]
    public var files: [FolderFileEntry]

    public init(
        browsable: Bool,
        message: String? = nil,
        pathDisplay: String = "",
        subpath: String = "",
        parentSubpath: String = "",
        folders: [FolderEntry] = [],
        files: [FolderFileEntry] = []
    ) {
        self.browsable = browsable
        self.message = message
        self.pathDisplay = pathDisplay
        self.subpath = subpath
        self.parentSubpath = parentSubpath
        self.folders = folders
        self.files = files
    }
}

public struct SearchResultItem: Codable, Equatable, Sendable {
    public var id: Int
    public var title: String
    public var subtitle: String
    public var side: String
    public var caseType: String
    public var contractId: Int?
    public var contractName: String

    public init(
        id: Int,
        title: String,
        subtitle: String = "",
        side: String = "",
        caseType: String = "",
        contractId: Int? = nil,
        contractName: String = ""
    ) {
        self.id = id
        self.title = title
        self.subtitle = subtitle
        self.side = side
        self.caseType = caseType
        self.contractId = contractId
        self.contractName = contractName
    }
}

public struct GlobalSearchResult: Codable, Equatable, Sendable {
    public var clients: [SearchResultItem]
    public var cases: [SearchResultItem]
    public var contracts: [SearchResultItem]
    public var inbox: [SearchResultItem]
    public var courtSms: [SearchResultItem]
    public var contacts: [SearchResultItem]

    public init(
        clients: [SearchResultItem] = [],
        cases: [SearchResultItem] = [],
        contracts: [SearchResultItem] = [],
        inbox: [SearchResultItem] = [],
        courtSms: [SearchResultItem] = [],
        contacts: [SearchResultItem] = []
    ) {
        self.clients = clients
        self.cases = cases
        self.contracts = contracts
        self.inbox = inbox
        self.courtSms = courtSms
        self.contacts = contacts
    }
}

// MARK: - 原件下载（folder-file）与微信来件（wechat-intake）

public struct DownloadedFolderFile: Equatable, Sendable {
    public var loadID: UUID
    public var data: Data
    public var filename: String
    public var mimeType: String
    public var lastModified: String?
    public var isDangerousInline: Bool

    public init(
        loadID: UUID = UUID(),
        data: Data,
        filename: String,
        mimeType: String,
        lastModified: String? = nil,
        isDangerousInline: Bool = false
    ) {
        self.loadID = loadID
        self.data = data
        self.filename = filename
        self.mimeType = mimeType
        self.lastModified = lastModified
        self.isDangerousInline = isDangerousInline
    }
}

public struct WeChatIntakeRecord: Codable, Equatable, Sendable, Identifiable {
    public var id: Int
    public var messageKey: String
    public var username: String
    public var localId: Int
    public var fileTitle: String
    public var filePath: String
    public var fileExt: String
    public var messageTimestamp: Int
    public var status: String
    public var clientId: Int?
    public var clientName: String
    public var contractId: Int?
    public var contractName: String
    public var contractLogId: Int?
    public var reviewTaskId: String?
    public var folderSubpath: String
    public var errorMessage: String
    public var createdAt: String

    public init(
        id: Int,
        messageKey: String = "",
        username: String = "",
        localId: Int = 0,
        fileTitle: String = "",
        filePath: String = "",
        fileExt: String = "",
        messageTimestamp: Int = 0,
        status: String = "",
        clientId: Int? = nil,
        clientName: String = "",
        contractId: Int? = nil,
        contractName: String = "",
        contractLogId: Int? = nil,
        reviewTaskId: String? = nil,
        folderSubpath: String = "",
        errorMessage: String = "",
        createdAt: String = ""
    ) {
        self.id = id
        self.messageKey = messageKey
        self.username = username
        self.localId = localId
        self.fileTitle = fileTitle
        self.filePath = filePath
        self.fileExt = fileExt
        self.messageTimestamp = messageTimestamp
        self.status = status
        self.clientId = clientId
        self.clientName = clientName
        self.contractId = contractId
        self.contractName = contractName
        self.contractLogId = contractLogId
        self.reviewTaskId = reviewTaskId
        self.folderSubpath = folderSubpath
        self.errorMessage = errorMessage
        self.createdAt = createdAt
    }
}

public struct WeChatIntakeRecordsPage: Codable, Equatable, Sendable {
    public var total: Int
    public var items: [WeChatIntakeRecord]

    public init(total: Int = 0, items: [WeChatIntakeRecord] = []) {
        self.total = total
        self.items = items
    }
}

public struct AgentBotSummary: Codable, Equatable, Sendable, Identifiable {
    public var botId: String
    public var name: String
    public var agentKind: String
    public var model: String
    public var scopeOrigin: String
    public var scopeRefId: Int?
    public var scopeTitle: String
    public var approvalTier: String
    public var skills: [String]
    public var instructions: String
    public var isBuiltin: Bool
    public var ownerId: Int?
    public var createdAt: String
    public var updatedAt: String

    public var id: String { botId }

    public init(
        botId: String,
        name: String,
        agentKind: String = "pi",
        model: String = "",
        scopeOrigin: String = "",
        scopeRefId: Int? = nil,
        scopeTitle: String = "",
        approvalTier: String = "",
        skills: [String] = [],
        instructions: String = "",
        isBuiltin: Bool = false,
        ownerId: Int? = nil,
        createdAt: String = "",
        updatedAt: String = ""
    ) {
        self.botId = botId
        self.name = name
        self.agentKind = agentKind
        self.model = model
        self.scopeOrigin = scopeOrigin
        self.scopeRefId = scopeRefId
        self.scopeTitle = scopeTitle
        self.approvalTier = approvalTier
        self.skills = skills
        self.instructions = instructions
        self.isBuiltin = isBuiltin
        self.ownerId = ownerId
        self.createdAt = createdAt
        self.updatedAt = updatedAt
    }
}

public struct BotCreateRequest: Encodable, Equatable, Sendable {
    public var name: String
    public var agentKind: String
    public var model: String
    public var scopeOrigin: String
    public var scopeRefId: Int?
    public var approvalTier: String
    public var skills: [String]
    public var instructions: String

    public init(
        name: String,
        agentKind: String = "pi",
        model: String = "",
        scopeOrigin: String = "global",
        scopeRefId: Int? = nil,
        approvalTier: String = "ask_risky",
        skills: [String] = [],
        instructions: String = ""
    ) {
        self.name = name
        self.agentKind = agentKind
        self.model = model
        self.scopeOrigin = scopeOrigin
        self.scopeRefId = scopeRefId
        self.approvalTier = approvalTier
        self.skills = skills
        self.instructions = instructions
    }
}

public struct BotPatchRequest: Encodable, Equatable, Sendable {
    public var name: String?
    public var agentKind: String?
    public var model: String?
    public var scopeOrigin: String?
    public var scopeRefId: Int?
    public var approvalTier: String?
    public var skills: [String]?
    public var instructions: String?

    public init(
        name: String? = nil,
        agentKind: String? = nil,
        model: String? = nil,
        scopeOrigin: String? = nil,
        scopeRefId: Int? = nil,
        approvalTier: String? = nil,
        skills: [String]? = nil,
        instructions: String? = nil
    ) {
        self.name = name
        self.agentKind = agentKind
        self.model = model
        self.scopeOrigin = scopeOrigin
        self.scopeRefId = scopeRefId
        self.approvalTier = approvalTier
        self.skills = skills
        self.instructions = instructions
    }
}
