import Foundation

// 菜单栏工作台 · 收件箱合同候选匹配与回传件归位模型。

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
