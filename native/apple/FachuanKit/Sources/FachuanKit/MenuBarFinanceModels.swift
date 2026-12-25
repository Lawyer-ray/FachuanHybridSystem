import Foundation

// 菜单栏工作台 · 收款待认领与公共候选/动作回执模型。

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
