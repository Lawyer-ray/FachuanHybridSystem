import Foundation

// 菜单栏工作台 · 发票待认领、红票冲销组与剪贴板回执模型。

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
