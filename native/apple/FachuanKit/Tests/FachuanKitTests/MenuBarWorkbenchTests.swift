import Foundation
import XCTest
@testable import FachuanKit

// MARK: - Mock API

actor MockMenuBarDomainAPI: MenuBarDomainAPI {
    enum Call: Equatable, Sendable {
        case fetchCapability
        case startCollect(content: String, digits: String)
        case fetchCollectStatus(jobId: String)
        case submitCourtSms(content: String, digits: String?)
        case uploadCourtSmsMaterials(files: [String], note: String?)
        case fetchCourtSmsList(page: Int, pageSize: Int)
        case fetchCourtSmsPendingManualCount
        case fetchCourtSmsDetail(smsId: Int)
        case assignCourtSmsCase(smsId: Int, caseId: Int)
        case retryCourtSms(smsId: Int)
        case fetchCourtSmsDocument(smsId: Int, refIndex: Int)
        case fetchCourtSmsCaseOptions

        case fetchInboxMessages(sourceType: String, unreadOnly: Bool, search: String?, limit: Int, cursor: String?)
        case fetchInboxCounts(sourceType: String)
        case fetchInboxDetail(messageId: Int)
        case setInboxRead(messageId: Int, read: Bool)
        case fetchInboxContractMatch(messageId: Int)
        case convertInboxMessage(messageId: Int)
        case submitInboxMessageToSms(messageId: Int)
        case archiveInboxMessage(messageId: Int)
        case fileInboxMessageToCase(messageId: Int)
        case syncInboxSources(days: Int)
        case fetchInboxAttachment(messageId: Int, partIndex: Int)
        case fetchReturnedFilings(messageIds: [Int])
        case confirmReturnedFiling(filingId: Int, caseId: Int?, contractId: Int?)

        case fetchPaymentIntakes(limit: Int)
        case fetchInvoiceIntakes(limit: Int)
        case fetchPaymentIntakeCount
        case fetchInvoiceIntakeCount
        case syncPendingFinance(days: Int)
        case confirmPaymentIntake(intakeId: Int, contractId: Int?, note: String?)
        case ignorePaymentIntake(intakeId: Int, reason: String?)
        case confirmInvoiceIntake(intakeId: Int, contractId: Int?, paymentId: Int?, note: String?)
        case rejectInvoiceIntake(intakeId: Int, reason: String?)
        case confirmRedOnly(intakeId: Int, note: String?)
        case confirmRedReenact(intakeId: Int, newIntakeId: Int?, note: String?, amountOverride: Bool)
        case fetchSelectableContracts(search: String, limit: Int)
        case fetchInvoiceSelectableContracts(search: String, limit: Int)
        case fetchInvoiceIntakeDetail(intakeId: Int)
        case fetchContractFolderFile(contractId: Int, subpath: String)
        case copyInvoiceToClipboard(invoiceId: Int)
    }

    private(set) var calls: [Call] = []

    var capability: CourtSmsCollectCapability = CourtSmsCollectCapability(mode: "api", plugins: true, usesBrowser: false)
    var capabilityError: FachuanAPIError?
    var collectStart: CourtSmsCollectStart = CourtSmsCollectStart(jobId: "job-1", mode: "api")
    var collectStartError: FachuanAPIError?
    var collectStatuses: [CourtSmsCollectJobStatus] = []
    var collectStatusError: FachuanAPIError?
    var submitResponse: CourtSmsSubmitResponse = CourtSmsSubmitResponse(
        success: true,
        data: CourtSmsSubmitData(id: 100, status: "pending")
    )
    var submitError: FachuanAPIError?
    var uploadResponse: CourtSmsSubmitResponse = CourtSmsSubmitResponse(
        success: true,
        data: CourtSmsSubmitData(
            id: 200,
            status: "pending",
            materials: CourtSmsMaterialIntake(saved: ["a.pdf"], skipped: [SkippedFile(name: "b.exe", reason: "不支持")])
        )
    )
    var uploadError: FachuanAPIError?
    var courtSmsPage = CourtSmsPage(items: [], count: 0)
    var courtSmsPageError: FachuanAPIError?
    var pendingManualCount = 0
    var pendingManualCountError: FachuanAPIError?
    var details: [Int: CourtSmsDetail] = [:]
    var detailSequences: [Int: [CourtSmsDetail]] = [:]
    var detailError: FachuanAPIError?
    var assignResult = CourtSmsAssignCaseResult(success: true)
    var assignError: FachuanAPIError?
    var retryResponse = CourtSmsSubmitResponse(success: true, data: CourtSmsSubmitData(id: 1, status: "pending"))
    var retryError: FachuanAPIError?
    var courtDocument = DownloadedFolderFile(
        data: Data("pdf".utf8),
        filename: "文书.pdf",
        mimeType: "application/pdf"
    )
    var courtDocumentError: FachuanAPIError?
    var caseOptions: [CourtSmsCaseOption] = []

    var inboxMessages: [InboxMessageRow] = []
    var inboxMessagesByCursor: [String: [InboxMessageRow]] = [:]
    var inboxMessagesError: FachuanAPIError?
    var inboxCounts = InboxCounts(total: 0, unread: 0)
    var inboxCountsError: FachuanAPIError?
    var inboxDetails: [Int: InboxMessageDetail] = [:]
    var inboxDetailError: FachuanAPIError?
    var readStateResult: ReadStateResult?
    var readStateError: FachuanAPIError?
    var contractMatch = InboxContractMatch()
    var contractMatchError: FachuanAPIError?
    var convertResult = ConvertResult(ok: true, messageId: 0, packId: 77)
    var convertError: FachuanAPIError?
    var submitToSmsResult = SubmitToSmsResult(success: true, smsId: 55, created: true, attachmentCount: 2)
    var submitToSmsError: FachuanAPIError?
    var archiveResult = ArchiveMessageResult(
        success: true, folderName: "日期-事由", folderPath: "/tmp/日期-事由", files: ["a.pdf"], summary: "ok", created: true
    )
    var archiveError: FachuanAPIError?
    var fileToCaseResult = FileToCaseResult(success: true, queued: true)
    var fileToCaseError: FachuanAPIError?
    var syncInboxResult = InboxSyncResult(success: true, message: "已提交 2 个同步任务")
    var syncInboxError: FachuanAPIError?
    var inboxAttachment = DownloadedFolderFile(data: Data([1]), filename: "附件.pdf", mimeType: "application/pdf")
    var inboxAttachmentError: FachuanAPIError?
    var returnedFilings: [ReturnedFiling] = []
    var returnedFilingsError: FachuanAPIError?
    var confirmedFiling: ReturnedFiling?
    var confirmFilingError: FachuanAPIError?

    var paymentIntakes: [PaymentIntakeItem] = []
    var paymentIntakesError: FachuanAPIError?
    var invoiceIntakes: [InvoiceIntakeItem] = []
    var invoiceIntakesError: FachuanAPIError?
    var paymentIntakeCount = 0
    var paymentIntakeCountError: FachuanAPIError?
    var invoiceIntakeCount = 0
    var invoiceIntakeCountError: FachuanAPIError?
    var syncPendingResult = PendingSyncResult(days: 1, paymentCreated: 2, invoiceCreated: 3, sourcesSubmitted: 4)
    var syncPendingError: FachuanAPIError?
    var confirmPaymentResult = IntakeActionResult(
        success: true, message: "已确认并写入收款记录", intakeId: 0, status: "confirmed", paymentId: 9
    )
    var confirmPaymentError: FachuanAPIError?
    var ignorePaymentResult = IntakeActionResult(success: true, message: "已标记为不需记账", intakeId: 0, status: "ignored")
    var ignorePaymentError: FachuanAPIError?
    var confirmInvoiceResult = IntakeActionResult(
        success: true, message: "发票已绑定到项目", intakeId: 0, status: "confirmed", invoiceId: 88,
        invoiceDisplayFilename: "发票（示例项目）_20261224开具.pdf"
    )
    var confirmInvoiceError: FachuanAPIError?
    var rejectInvoiceResult = IntakeActionResult(success: true, message: "已标记为无关发票", intakeId: 0, status: "rejected")
    var rejectInvoiceError: FachuanAPIError?
    var redOnlyResult = IntakeActionResult(success: true, message: "已冲红（未重开）", intakeId: 0, status: "confirmed", invoiceId: 89)
    var redOnlyError: FachuanAPIError?
    var redReenactResult = IntakeActionResult(success: true, message: "已冲红并确认重开", intakeId: 0, status: "confirmed", invoiceId: 90)
    var redReenactError: FachuanAPIError?
    var selectableContracts: [SelectableContract] = []
    var selectableContractsError: FachuanAPIError?
    var copyReceipt = InvoiceCopyReceipt(success: true, copied: 1, reason: nil)
    var copyError: FachuanAPIError?
    var invoiceIntakeDetails: [Int: InvoiceIntakeItem] = [:]
    var invoiceIntakeDetailError: FachuanAPIError?
    var contractFolderFile = DownloadedFolderFile(
        data: Data("%PDF".utf8),
        filename: "发票（示例项目）_20261224开具.pdf",
        mimeType: "application/pdf"
    )
    var contractFolderFileError: FachuanAPIError?

    private var detailIndex: [Int: Int] = [:]

    // MARK: Setters

    func setInboxMessages(_ rows: [InboxMessageRow]) { inboxMessages = rows }
    func setInboxDetail(_ detail: InboxMessageDetail) { inboxDetails[detail.id] = detail }
    func setDetail(_ detail: CourtSmsDetail) { details[detail.id] = detail }
    func setDetailSequence(_ smsId: Int, _ rows: [CourtSmsDetail]) { detailSequences[smsId] = rows }
    func setCollectedStatuses(_ rows: [CourtSmsCollectJobStatus]) { collectStatuses = rows }
    func setReturnedFilings(_ rows: [ReturnedFiling]) { returnedFilings = rows }

    // MARK: Court SMS

    func fetchCourtSmsCapability() async throws -> CourtSmsCollectCapability {
        calls.append(.fetchCapability)
        if let capabilityError { throw capabilityError }
        return capability
    }

    func startCourtSmsCollect(content: String, digits: String) async throws -> CourtSmsCollectStart {
        calls.append(.startCollect(content: content, digits: digits))
        if let collectStartError { throw collectStartError }
        return collectStart
    }

    func fetchCourtSmsCollectStatus(jobId: String) async throws -> CourtSmsCollectJobStatus {
        calls.append(.fetchCollectStatus(jobId: jobId))
        if let collectStatusError { throw collectStatusError }
        if collectStatuses.count > 1 {
            return collectStatuses.removeFirst()
        }
        return collectStatuses.first ?? CourtSmsCollectJobStatus(status: "queued")
    }

    func submitCourtSms(content: String, digits: String?) async throws -> CourtSmsSubmitResponse {
        calls.append(.submitCourtSms(content: content, digits: digits))
        if let submitError { throw submitError }
        return submitResponse
    }

    func uploadCourtSmsMaterials(files: [OutgoingAttachment], note: String?) async throws -> CourtSmsSubmitResponse {
        calls.append(.uploadCourtSmsMaterials(files: files.map(\.filename), note: note))
        if let uploadError { throw uploadError }
        return uploadResponse
    }

    func fetchCourtSmsList(page: Int, pageSize: Int) async throws -> CourtSmsPage {
        calls.append(.fetchCourtSmsList(page: page, pageSize: pageSize))
        if let courtSmsPageError { throw courtSmsPageError }
        return courtSmsPage
    }

    func fetchCourtSmsPendingManualCount() async throws -> Int {
        calls.append(.fetchCourtSmsPendingManualCount)
        if let pendingManualCountError { throw pendingManualCountError }
        return pendingManualCount
    }

    func fetchCourtSmsDetail(smsId: Int) async throws -> CourtSmsDetail {
        calls.append(.fetchCourtSmsDetail(smsId: smsId))
        if let detailError { throw detailError }
        if let sequence = detailSequences[smsId], !sequence.isEmpty {
            let index = detailIndex[smsId] ?? 0
            detailIndex[smsId] = index + 1
            return sequence[min(index, sequence.count - 1)]
        }
        if let detail = details[smsId] { return detail }
        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func assignCourtSmsCase(smsId: Int, caseId: Int) async throws -> CourtSmsAssignCaseResult {
        calls.append(.assignCourtSmsCase(smsId: smsId, caseId: caseId))
        if let assignError { throw assignError }
        return assignResult
    }

    func retryCourtSms(smsId: Int) async throws -> CourtSmsSubmitResponse {
        calls.append(.retryCourtSms(smsId: smsId))
        if let retryError { throw retryError }
        return retryResponse
    }

    func fetchCourtSmsDocument(smsId: Int, refIndex: Int) async throws -> DownloadedFolderFile {
        calls.append(.fetchCourtSmsDocument(smsId: smsId, refIndex: refIndex))
        if let courtDocumentError { throw courtDocumentError }
        return courtDocument
    }

    func fetchCourtSmsCaseOptions() async throws -> [CourtSmsCaseOption] {
        calls.append(.fetchCourtSmsCaseOptions)
        return caseOptions
    }

    // MARK: Inbox

    func fetchInboxMessages(
        sourceType: String,
        unreadOnly: Bool,
        search: String?,
        limit: Int,
        cursor: String?
    ) async throws -> [InboxMessageRow] {
        calls.append(.fetchInboxMessages(
            sourceType: sourceType, unreadOnly: unreadOnly, search: search, limit: limit, cursor: cursor
        ))
        if let inboxMessagesError { throw inboxMessagesError }
        if let cursor, let page = inboxMessagesByCursor[cursor] { return page }
        return inboxMessages
    }

    func fetchInboxCounts(sourceType: String) async throws -> InboxCounts {
        calls.append(.fetchInboxCounts(sourceType: sourceType))
        if let inboxCountsError { throw inboxCountsError }
        return inboxCounts
    }

    func fetchInboxMessageDetail(messageId: Int) async throws -> InboxMessageDetail {
        calls.append(.fetchInboxDetail(messageId: messageId))
        if let inboxDetailError { throw inboxDetailError }
        if let detail = inboxDetails[messageId] { return detail }
        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func setInboxReadState(messageId: Int, read: Bool) async throws -> ReadStateResult {
        calls.append(.setInboxRead(messageId: messageId, read: read))
        if let readStateError { throw readStateError }
        if let readStateResult { return readStateResult }
        return ReadStateResult(ok: true, messageId: messageId, isRead: read, readAt: read ? "2026-12-24T00:00:00Z" : nil)
    }

    func fetchInboxContractMatch(messageId: Int) async throws -> InboxContractMatch {
        calls.append(.fetchInboxContractMatch(messageId: messageId))
        if let contractMatchError { throw contractMatchError }
        return contractMatch
    }

    func convertInboxMessage(messageId: Int) async throws -> ConvertResult {
        calls.append(.convertInboxMessage(messageId: messageId))
        if let convertError { throw convertError }
        return ConvertResult(ok: convertResult.ok, messageId: messageId == 0 ? convertResult.messageId : messageId, packId: convertResult.packId)
    }

    func submitInboxMessageToSms(messageId: Int) async throws -> SubmitToSmsResult {
        calls.append(.submitInboxMessageToSms(messageId: messageId))
        if let submitToSmsError { throw submitToSmsError }
        return submitToSmsResult
    }

    func archiveInboxMessage(messageId: Int) async throws -> ArchiveMessageResult {
        calls.append(.archiveInboxMessage(messageId: messageId))
        if let archiveError { throw archiveError }
        return archiveResult
    }

    func fileInboxMessageToCase(messageId: Int) async throws -> FileToCaseResult {
        calls.append(.fileInboxMessageToCase(messageId: messageId))
        if let fileToCaseError { throw fileToCaseError }
        return fileToCaseResult
    }

    func syncInboxSources(days: Int) async throws -> InboxSyncResult {
        calls.append(.syncInboxSources(days: days))
        if let syncInboxError { throw syncInboxError }
        return syncInboxResult
    }

    func fetchInboxAttachment(messageId: Int, partIndex: Int) async throws -> DownloadedFolderFile {
        calls.append(.fetchInboxAttachment(messageId: messageId, partIndex: partIndex))
        if let inboxAttachmentError { throw inboxAttachmentError }
        return inboxAttachment
    }

    func fetchReturnedFilings(messageIds: [Int]) async throws -> [ReturnedFiling] {
        calls.append(.fetchReturnedFilings(messageIds: messageIds))
        if let returnedFilingsError { throw returnedFilingsError }
        return returnedFilings.filter { messageIds.contains($0.inboxMessageId) }
    }

    func confirmReturnedFiling(filingId: Int, caseId: Int?, contractId: Int?) async throws -> ReturnedFiling {
        calls.append(.confirmReturnedFiling(filingId: filingId, caseId: caseId, contractId: contractId))
        if let confirmFilingError { throw confirmFilingError }
        if let confirmedFiling { return confirmedFiling }
        return ReturnedFiling(id: filingId, inboxMessageId: 0, status: "filed", statusLabel: "已归位")
    }

    // MARK: Finance

    func fetchPaymentIntakes(limit: Int) async throws -> [PaymentIntakeItem] {
        calls.append(.fetchPaymentIntakes(limit: limit))
        if let paymentIntakesError { throw paymentIntakesError }
        return paymentIntakes
    }

    func fetchInvoiceIntakes(limit: Int) async throws -> [InvoiceIntakeItem] {
        calls.append(.fetchInvoiceIntakes(limit: limit))
        if let invoiceIntakesError { throw invoiceIntakesError }
        return invoiceIntakes
    }

    func fetchPaymentIntakeCount() async throws -> Int {
        calls.append(.fetchPaymentIntakeCount)
        if let paymentIntakeCountError { throw paymentIntakeCountError }
        return paymentIntakeCount
    }

    func fetchInvoiceIntakeCount() async throws -> Int {
        calls.append(.fetchInvoiceIntakeCount)
        if let invoiceIntakeCountError { throw invoiceIntakeCountError }
        return invoiceIntakeCount
    }

    func syncPendingFinance(days: Int) async throws -> PendingSyncResult {
        calls.append(.syncPendingFinance(days: days))
        if let syncPendingError { throw syncPendingError }
        return syncPendingResult
    }

    func confirmPaymentIntake(intakeId: Int, contractId: Int?, note: String?) async throws -> IntakeActionResult {
        calls.append(.confirmPaymentIntake(intakeId: intakeId, contractId: contractId, note: note))
        if let confirmPaymentError { throw confirmPaymentError }
        return IntakeActionResult(
            success: confirmPaymentResult.success,
            message: confirmPaymentResult.message,
            intakeId: confirmPaymentResult.intakeId == 0 ? intakeId : confirmPaymentResult.intakeId,
            status: confirmPaymentResult.status,
            invoiceId: confirmPaymentResult.invoiceId,
            invoiceDisplayFilename: confirmPaymentResult.invoiceDisplayFilename,
            paymentId: confirmPaymentResult.paymentId
        )
    }

    func ignorePaymentIntake(intakeId: Int, reason: String?) async throws -> IntakeActionResult {
        calls.append(.ignorePaymentIntake(intakeId: intakeId, reason: reason))
        if let ignorePaymentError { throw ignorePaymentError }
        return IntakeActionResult(
            success: ignorePaymentResult.success,
            message: ignorePaymentResult.message,
            intakeId: intakeId,
            status: ignorePaymentResult.status
        )
    }

    func confirmInvoiceIntake(
        intakeId: Int,
        contractId: Int?,
        paymentId: Int?,
        note: String?
    ) async throws -> IntakeActionResult {
        calls.append(.confirmInvoiceIntake(intakeId: intakeId, contractId: contractId, paymentId: paymentId, note: note))
        if let confirmInvoiceError { throw confirmInvoiceError }
        return IntakeActionResult(
            success: confirmInvoiceResult.success,
            message: confirmInvoiceResult.message,
            intakeId: intakeId,
            status: confirmInvoiceResult.status,
            invoiceId: confirmInvoiceResult.invoiceId,
            invoiceDisplayFilename: confirmInvoiceResult.invoiceDisplayFilename,
            paymentId: confirmInvoiceResult.paymentId
        )
    }

    func rejectInvoiceIntake(intakeId: Int, reason: String?) async throws -> IntakeActionResult {
        calls.append(.rejectInvoiceIntake(intakeId: intakeId, reason: reason))
        if let rejectInvoiceError { throw rejectInvoiceError }
        return IntakeActionResult(success: rejectInvoiceResult.success, message: rejectInvoiceResult.message, intakeId: intakeId, status: rejectInvoiceResult.status)
    }

    func confirmRedOnly(intakeId: Int, note: String?) async throws -> IntakeActionResult {
        calls.append(.confirmRedOnly(intakeId: intakeId, note: note))
        if let redOnlyError { throw redOnlyError }
        return IntakeActionResult(
            success: redOnlyResult.success, message: redOnlyResult.message, intakeId: intakeId,
            status: redOnlyResult.status, invoiceId: redOnlyResult.invoiceId,
            invoiceDisplayFilename: redOnlyResult.invoiceDisplayFilename
        )
    }

    func confirmRedReenact(
        intakeId: Int,
        newIntakeId: Int?,
        note: String?,
        amountOverride: Bool
    ) async throws -> IntakeActionResult {
        calls.append(.confirmRedReenact(intakeId: intakeId, newIntakeId: newIntakeId, note: note, amountOverride: amountOverride))
        if let redReenactError { throw redReenactError }
        return IntakeActionResult(
            success: redReenactResult.success, message: redReenactResult.message, intakeId: intakeId,
            status: redReenactResult.status, invoiceId: redReenactResult.invoiceId,
            invoiceDisplayFilename: redReenactResult.invoiceDisplayFilename
        )
    }

    func fetchSelectableContracts(search: String, limit: Int) async throws -> [SelectableContract] {
        calls.append(.fetchSelectableContracts(search: search, limit: limit))
        if let selectableContractsError { throw selectableContractsError }
        return selectableContracts
    }

    func fetchInvoiceSelectableContracts(search: String, limit: Int) async throws -> [SelectableContract] {
        calls.append(.fetchInvoiceSelectableContracts(search: search, limit: limit))
        if let selectableContractsError { throw selectableContractsError }
        return selectableContracts
    }

    func fetchInvoiceIntakeDetail(intakeId: Int) async throws -> InvoiceIntakeItem {
        calls.append(.fetchInvoiceIntakeDetail(intakeId: intakeId))
        if let invoiceIntakeDetailError { throw invoiceIntakeDetailError }
        if let detail = invoiceIntakeDetails[intakeId] { return detail }

        throw FachuanAPIError.http(status: 404, body: "{}")
    }

    func fetchContractFolderFile(contractId: Int, subpath: String) async throws -> DownloadedFolderFile {
        calls.append(.fetchContractFolderFile(contractId: contractId, subpath: subpath))
        if let contractFolderFileError { throw contractFolderFileError }
        return contractFolderFile
    }

    func copyInvoiceToClipboard(invoiceId: Int) async throws -> InvoiceCopyReceipt {
        calls.append(.copyInvoiceToClipboard(invoiceId: invoiceId))
        if let copyError { throw copyError }
        return copyReceipt
    }
}

// MARK: - Unit tests

@MainActor
final class MenuBarWorkbenchStoreTests: XCTestCase {
    private let account = AccountNamespace(apiURL: URL(string: "https://h1.test/api/v1")!, userID: 1)

    private func config(
        collectInterval: Duration = .milliseconds(1),
        detailInterval: Duration = .milliseconds(1),
        maxCollect: Int = 10,
        maxDetail: Int = 10,
        maxDetailErrors: Int = 3,
        queueHint: Int = 3,
        periodicInterval: Duration = .seconds(45)
    ) -> MenuBarWorkbenchConfig {
        MenuBarWorkbenchConfig(
            courtSmsPageSize: 20,
            inboxPageSize: 40,
            inboxSyncDays: 3,
            financeLimit: 20,
            collectPollInterval: collectInterval,
            detailPollInterval: detailInterval,
            maxCollectPolls: maxCollect,
            maxDetailPolls: maxDetail,
            maxDetailErrors: maxDetailErrors,
            queueHintAfterPolls: queueHint,
            periodicRefreshInterval: periodicInterval
        )
    }

    private func waitUntil(_ label: String, timeout: TimeInterval = 3, _ condition: @MainActor () async -> Bool) async throws {
        let end = Date().addingTimeInterval(timeout)
        while true {
            if await condition() { return }
            if Date() >= end { XCTFail("等待超时：\(label)"); return }
            try await Task.sleep(for: .milliseconds(2))
        }
    }

    /// 等 Mock API 的调用记录连续 `quietPeriod` 秒不再增长（用于等 pause 时已在飞的一次 tick 落账）。
    private func waitUntilCallCountSettles(
        _ api: MockMenuBarDomainAPI,
        label: String,
        quietPeriod: TimeInterval = 0.08,
        timeout: TimeInterval = 2
    ) async throws {
        let end = Date().addingTimeInterval(timeout)
        var lastCount = await api.calls.count
        var stableSince = Date()
        while Date() < end {
            try await Task.sleep(for: .milliseconds(5))
            let count = await api.calls.count
            if count != lastCount {
                lastCount = count
                stableSince = Date()
                continue
            }
            if Date().timeIntervalSince(stableSince) >= quietPeriod { return }
        }
        XCTFail("等待超时：\(label)")
    }

    private func smsRow(_ id: Int, status: String = "completed", caseName: String? = nil) -> CourtSmsItem {
        CourtSmsItem(
            id: id, content: "样例案号-\(id)送达", receivedAt: "2026-12-24T10:00:00Z",
            smsType: "document_delivery", status: status, caseName: caseName, hasDocuments: true
        )
    }

    private func detail(_ id: Int, status: String, caseName: String? = nil, error: String? = nil) -> CourtSmsDetail {
        CourtSmsDetail(
            id: id,
            content: "样例案号-\(id)送达",
            receivedAt: "2026-12-24T10:00:00Z",
            status: status,
            errorMessage: error,
            caseRef: caseName.map { CourtSmsCaseRef(id: 9, name: $0) },
            documents: [CourtSmsDocument(documentId: 1, name: "判决书.pdf", source: "court")],
            createdAt: "2026-12-24T10:00:00Z",
            updatedAt: "2026-12-24T10:00:00Z"
        )
    }

    private func inboxRow(_ id: Int, source: String = "imap", read: Bool = false) -> InboxMessageRow {
        InboxMessageRow(
            id: id, sourceName: source == "court" ? "一张网" : "邮箱", sourceType: source,
            subject: "主题\(id)", sender: "发件人\(id)", receivedAt: "2026-12-24T10:00:00Z",
            hasAttachments: true, attachmentCount: 1,
            attachments: [InboxAttachment(filename: "a.pdf", size: 100, contentType: "application/pdf", partIndex: 0)],
            isRead: read
        )
    }

    private func inboxDetail(_ id: Int, source: String = "imap", read: Bool = false) -> InboxMessageDetail {
        InboxMessageDetail(
            id: id, sourceName: source == "court" ? "一张网" : "邮箱", sourceType: source,
            subject: "主题\(id)", sender: "发件人\(id)", receivedAt: "2026-12-24T10:00:00Z",
            hasAttachments: true, attachmentCount: 1,
            attachments: [InboxAttachment(filename: "a.pdf", size: 100, contentType: "application/pdf", partIndex: 0)],
            isRead: read, bodyText: "正文\(id)", bodyHtml: "<p>正文\(id)</p>"
        )
    }

    private func paymentItem(_ id: Int, status: String = "pending") -> PaymentIntakeItem {
        PaymentIntakeItem(
            id: id, amount: "80000.00", receivedAt: "2026-12-24T10:00:00Z",
            payerName: "示例公司", onBehalfOf: "", displayPayer: "示例公司",
            status: status, statusLabel: "待确认", bankRemark: "二期代理费",
            suggestedContractId: 1, suggestedContractName: "示例项目",
            candidates: [IntakeCandidate(contractId: 1, contractName: "示例项目", kind: "exact", score: 0.9)],
            inboxMessageId: 11, subject: "到账通知", sender: "财务"
        )
    }

    private func invoiceItem(_ id: Int, status: String = "pending", isRed: Bool = false) -> InvoiceIntakeItem {
        InvoiceIntakeItem(
            id: id, invoiceNumber: "样例发票号-\(id)", totalAmount: isRed ? "-30000.00" : "50000.00",
            buyerName: "示例购买方", projectCode: "P1", remark: "备注",
            status: status, statusLabel: "待确认",
            suggestedContractId: 2, suggestedContractName: "示例项目二",
            candidates: [IntakeCandidate(contractId: 2, contractName: "示例项目二", kind: "project_code", score: 1.0)],
            inboxMessageId: 12, subject: "发票邮件", sender: "财务",
            originalFilename: "原始.pdf", isRed: isRed,
            redAgainstNumber: isRed ? "样例原票号-1" : "",
            reatchGroup: nil
        )
    }

    // MARK: Models / pure rules

    func testModelsDecodeBackendSnakeCasePayloads() throws {
        let decoder = FachuanJSON.decoder()

        let smsPage = try decoder.decode(CourtSmsPage.self, from: Data(#"""
        {"items":[{"id":1,"content":"送达","received_at":"2026-12-24T10:00:00Z","sms_type":"document_delivery",
        "status":"pending_manual","case_name":null,"source_channel":"court_sms","sender":null,
        "error_message":"未匹配案件","has_documents":true,"feishu_sent":false,"created_at":"2026-12-24T10:00:00Z"}],"count":1}
        """#.utf8))
        XCTAssertEqual(smsPage.items.first?.id, 1)
        XCTAssertEqual(smsPage.items.first?.isPendingManual, true)
        XCTAssertEqual(smsPage.count, 1)

        let collect = try decoder.decode(CourtSmsCollectJobStatus.self, from: Data(#"""
        {"status":"done","mode":"browser","message":"收到 1 条","imported":[{"sms_id":9,"case_number":"样例案号-1","court":"示例法院"}],
        "skipped":["已经收过"],"failed":[],"updated_at":"2026-12-24T10:00:00Z"}
        """#.utf8))
        XCTAssertEqual(collect.imported.first?.smsId, 9)
        XCTAssertEqual(collect.imported.first?.caseNumber, "样例案号-1")
        XCTAssertEqual(collect.skipped, ["已经收过"])

        let row = try decoder.decode(InboxMessageRow.self, from: Data(#"""
        {"id":7,"source_name":"邮箱","source_type":"imap","subject":"主题","sender":"a@example.com",
        "recipient":"b@example.com","received_at":"2026-12-24T10:00:00Z","has_attachments":true,
        "attachment_count":1,"attachments":[{"filename":"a.pdf","original_filename":"原名.pdf","size":12,
        "content_type":"application/pdf","part_index":0,"convert_skipped":null}],"is_read":false,"converted_message_id":null}
        """#.utf8))
        XCTAssertEqual(row.id, 7)
        XCTAssertEqual(row.attachments.first?.displayName, "原名.pdf")
        XCTAssertFalse(row.isRead)

        let detail = try decoder.decode(InboxMessageDetail.self, from: Data(#"""
        {"id":7,"source_name":"邮箱","source_type":"imap","subject":"主题","sender":"a@example.com",
        "recipient":"b@example.com","received_at":"2026-12-24T10:00:00Z","has_attachments":false,
        "attachment_count":0,"attachments":[],"is_read":true,"read_at":"2026-12-24T10:00:00Z",
        "body_text":"正文","body_html":"<p>正文</p>","draft_state":{}}
        """#.utf8))
        XCTAssertEqual(detail.bodyText, "正文")
        XCTAssertTrue(detail.isRead)

        let payment = try decoder.decode(PaymentIntakeItem.self, from: Data(#"""
        {"id":3,"amount":"80000.00","received_at":"2026-12-24T10:00:00Z","payer_name":"付款人",
        "on_behalf_of":"","display_payer":"付款人","status":"pending","status_label":"待确认",
        "bank_remark":"二期代理费","suggested_contract_id":1,"suggested_contract_name":"项目甲",
        "candidates":[{"contract_id":1,"contract_name":"项目甲","kind":"exact","score":0.9,
        "reasons":["付款方一致"],"outstanding_amount":"20000","fee_mode":"FIXED","caveat":""}],
        "excluded_hints":[],"inbox_message_id":11,"subject":"到账","sender":"财务"}
        """#.utf8))
        XCTAssertEqual(payment.candidates.first?.contractName, "项目甲")
        XCTAssertEqual(payment.suggestedContractId, 1)

        let invoice = try decoder.decode(InvoiceIntakeItem.self, from: Data(#"""
        {"id":4,"invoice_number":"样例发票号-1","invoice_date":"2026-12-23","total_amount":"-30000.00",
        "buyer_name":"购买方","project_code":"P1","remark":"备注","status":"pending","status_label":"待确认",
        "suggested_contract_id":2,"suggested_contract_name":"项目乙","suggested_payment_id":null,
        "payment_pick_confidence":"red_offset","payment_pick_note":"冲销原票","payment_options":[],
        "confirmed_contract_id":null,"confirmed_contract_name":null,"confirmed_payment_id":null,
        "invoice_id":null,"invoice_display_filename":"","invoice_folder_subpath":"","decision_note":"",
        "candidates":[],"excluded_hints":[],"inbox_message_id":12,"subject":"发票","sender":"财务",
        "original_filename":"原始.pdf","is_red":true,"red_against_number":"样例原票号-1",
        "red_confirmation_no":"","offset_invoice":null,"supersedes_intake_id":null,
        "superseded_by_intake_id":null,"reatch_group":{"group_key":"g1","original":null,
        "red":{"intake_id":4,"invoice_id":null,"invoice_number":"样例发票号-1","total_amount":"-30000.00"},"reissue":null}}
        """#.utf8))
        XCTAssertTrue(invoice.isRedInvoice)
        XCTAssertEqual(invoice.reatchGroup?.red.intakeId, 4)
        XCTAssertEqual(invoice.redAgainstNumber, "样例原票号-1")

        let filing = try decoder.decode(ReturnedFilingList.self, from: Data(#"""
        {"items":[{"id":8,"inbox_message_id":7,"status":"needs_confirm","status_label":"待确认",
        "target_kind":"case","case_id":null,"contract_id":null,"case_name":"","matched_by":"",
        "review_reason":"ambiguous_target","version_findings":[],"folder_path":"","files":[],
        "segments":[],"candidates":[{"target_kind":"case","case_id":5,"contract_id":null,
        "name":"候选案件","reason":"案号命中","score":0.92}],"error":"","created_at":"2026-12-24T10:00:00Z"}]}
        """#.utf8))
        XCTAssertEqual(filing.items.first?.candidates.first?.caseId, 5)
    }

    func testCourtSmsPipelineMapsStatusesAndMaterialStages() {
        XCTAssertEqual(CourtSmsPipeline.stages(for: .sms).count, 5)
        XCTAssertEqual(CourtSmsPipeline.stages(for: .material), ["解析材料", "匹配案件", "重命名归档", "发送通知"])
        XCTAssertEqual(CourtSmsPipeline.stageIndexFor(status: "downloading", source: .sms), 1)
        XCTAssertEqual(CourtSmsPipeline.stageIndexFor(status: "matching", source: .material), 1)
        XCTAssertEqual(CourtSmsPipeline.failedStage(for: "download_failed", source: .sms), 1)
        XCTAssertEqual(CourtSmsPipeline.stageForDisplay(status: "completed", source: .sms, maxStage: 2).current, 5)
        XCTAssertEqual(CourtSmsPipeline.stageForDisplay(status: "pending_manual", source: .sms, maxStage: 2).failedAt, nil)
        let failed = CourtSmsPipeline.stageForDisplay(status: "failed", source: .material, maxStage: 4)
        XCTAssertEqual(failed.current, 3)
        XCTAssertEqual(failed.failedAt, 3)
        XCTAssertEqual(CourtSmsPipeline.collectStageIndex(for: "queued"), 0)
        XCTAssertEqual(CourtSmsPipeline.collectStageIndex(for: "verifying"), 1)
        XCTAssertEqual(CourtSmsPipeline.collectStageIndex(for: "done"), 5)
        XCTAssertEqual(CourtSmsPipeline.collectStageText(for: "verifying"), "正在核验手机号后四位…")
        XCTAssertEqual(CourtSmsPipeline.statusLabel("pending_manual"), "待人工处理")
    }

    func testClipboardDetectorRecognizesCourtSmsAndNormalizesDigits() {
        XCTAssertTrue(CourtSmsClipboardDetector.looksLikeCourtSms(
            "【全国法院一张网送达】林律师：请查收样例案号-0295案件民事判决书，链接 https://zxfw.court.example/s/demo"
        ))
        XCTAssertTrue(CourtSmsClipboardDetector.looksLikeCourtSms("示例市星河区人民法院向您送达开庭传票，请及时查收。"))
        XCTAssertTrue(CourtSmsClipboardDetector.looksLikeCourtSms("12368 发来通知"))
        XCTAssertFalse(CourtSmsClipboardDetector.looksLikeCourtSms("明天下午三点开会，记得带电脑。"))
        XCTAssertFalse(CourtSmsClipboardDetector.looksLikeCourtSms("快递已送达，请到门口领取。"))
        XCTAssertFalse(CourtSmsClipboardDetector.looksLikeCourtSms("订单已送达，点击链接查收。"))
        XCTAssertFalse(CourtSmsClipboardDetector.looksLikeCourtSms("文件已送达，请查收。"))
        XCTAssertFalse(CourtSmsClipboardDetector.looksLikeCourtSms("短"))
        XCTAssertEqual(CourtSmsClipboardDetector.normalizeTailDigits(" 0 6 a 1 5 "), "06a1")
        XCTAssertEqual(CourtSmsClipboardDetector.normalizeTailDigits("ab12cd34"), "ab12")
        XCTAssertTrue(CourtSmsClipboardDetector.digitsRequired(CourtSmsCollectCapability(mode: "browser")))
        XCTAssertFalse(CourtSmsClipboardDetector.digitsRequired(CourtSmsCollectCapability(mode: "api")))
        XCTAssertFalse(CourtSmsClipboardDetector.digitsRequired(nil))
        XCTAssertTrue(CourtSmsClipboardDetector.canCollect(text: "送达短信", digits: "8392"))
        XCTAssertFalse(CourtSmsClipboardDetector.canCollect(text: "  ", digits: "8392"))
        XCTAssertFalse(CourtSmsClipboardDetector.canCollect(text: "送达短信", digits: "839"))
        XCTAssertEqual(CourtSmsClipboardDetector.capabilityHint(nil), "正在检查这台机器怎么取文书…")
        XCTAssertTrue(CourtSmsClipboardDetector.capabilityHint(CourtSmsCollectCapability(mode: "api")).contains("直连法院接口"))
    }

    // MARK: Store · counts / tabs

    func testInitialLoadPopulatesCountsAndCurrentTab() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInboxMessages([inboxRow(1), inboxRow(2, source: "court")])
        await api.setCourtSmsPage(CourtSmsPage(items: [smsRow(101, status: "pending_manual")], count: 1))
        await api.setCounts(courtManual: 1, inbox: InboxCounts(total: 2, unread: 1), payment: 2, invoice: 3)
        await api.setDetail(detail(101, status: "completed", caseName: "示例案"))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())

        await store.loadInitial()

        XCTAssertEqual(store.courtSmsManualCount, 1)
        XCTAssertEqual(store.inboxCounts.unread, 1)
        XCTAssertEqual(store.paymentPendingCount, 2)
        XCTAssertEqual(store.invoicePendingCount, 3)
        XCTAssertEqual(store.counts, MenuBarWorkbenchCounts(courtSmsManual: 1, inboxUnread: 1, financePending: 5))
        XCTAssertEqual(store.counts.total, 7)
        XCTAssertEqual(store.courtSmsItems.map(\.id), [101])
        XCTAssertEqual(store.courtSmsCapability?.mode, "api")
    }

    // MARK: Store · court SMS collect / flow

    func testCollectPollsToDoneRefreshesListAndOpensImportedDetail() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setCollectedStatuses([
            CourtSmsCollectJobStatus(status: "queued", mode: "browser"),
            CourtSmsCollectJobStatus(status: "verifying", mode: "browser", message: "核验中"),
            CourtSmsCollectJobStatus(
                status: "done", mode: "browser", message: "收到 1 条法院送达",
                imported: [CourtSmsCollectImported(smsId: 101, caseNumber: "样例案号-1", court: "示例法院", subject: "判决书")]
            ),
        ])
        await api.setCourtSmsPage(CourtSmsPage(items: [smsRow(101, status: "completed", caseName: "示例案")], count: 1))
        await api.setDetail(detail(101, status: "completed", caseName: "示例案"))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(maxDetail: 1))

        let started = await store.startCourtSmsCollect(content: "【一张网】送达短信", digits: "8392")
        XCTAssertTrue(started)
        XCTAssertEqual(store.courtSmsCollect.phase, .running)
        try await waitUntil("代收完成并打开详情") {
            store.courtSmsCollect.phase == .done && store.courtSmsFlow.outcome == .completed
        }
        XCTAssertEqual(store.courtSmsCollect.imported.first?.smsId, 101)
        XCTAssertEqual(store.courtSmsDetail?.id, 101)
        XCTAssertEqual(store.courtSmsItems.first?.status, "completed")
        XCTAssertEqual(store.courtSmsStages.count, 5)
        XCTAssertEqual(store.courtSmsStageDisplay.current, 5)
        let calls = await api.calls
        XCTAssertTrue(calls.contains(.startCollect(content: "【一张网】送达短信", digits: "8392")))
        XCTAssertTrue(calls.contains(.fetchCollectStatus(jobId: "job-1")))
    }

    func testCollectFailureAndTimeoutUpdateState() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setCollectedStatuses([
            CourtSmsCollectJobStatus(status: "failed", mode: "browser", message: "身份核验失败")
        ])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(maxCollect: 2))
        _ = await store.startCourtSmsCollect(content: "短信", digits: "1234")
        try await waitUntil("代收失败") { store.courtSmsCollect.phase == .failed }
        XCTAssertEqual(store.courtSmsCollect.message, "身份核验失败")
        XCTAssertEqual(store.lastError, "身份核验失败")

        let timeoutAPI = MockMenuBarDomainAPI()
        await timeoutAPI.setCollectedStatuses([CourtSmsCollectJobStatus(status: "queued", mode: "api")])
        let timeoutStore = MenuBarWorkbenchStore(api: timeoutAPI, account: account, config: config(maxCollect: 2, queueHint: 1))
        _ = await timeoutStore.startCourtSmsCollect(content: "短信", digits: "1234")
        try await waitUntil("代收超时") { timeoutStore.courtSmsCollect.phase == .failed }
        XCTAssertTrue((timeoutStore.courtSmsCollect.message).contains("等太久"))
    }

    func testSubmitCourtSmsRoutesByDigitsAndCapability() async throws {
        let api = MockMenuBarDomainAPI()
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(maxDetail: 1))
        await store.loadCourtSmsCapability()
        XCTAssertEqual(store.courtSmsCapability?.mode, "api")

        // 4 位 -> 代收
        await api.setCollectedStatuses([CourtSmsCollectJobStatus(status: "done", mode: "api")])
        _ = await store.submitCourtSms(content: "【一张网】送达短信", digits: "12 34")
        try await waitUntil("进入代收") { store.courtSmsCollect.phase == .done }
        var calls = await api.calls
        XCTAssertTrue(calls.contains(.startCollect(content: "【一张网】送达短信", digits: "1234")))
        XCTAssertFalse(calls.contains(where: { if case .submitCourtSms = $0 { return true }; return false }))

        // api 模式且无后四位 -> 老路提交
        await api.setCollectedStatuses([])
        await api.setDetail(detail(100, status: "completed", caseName: "示例案"))
        _ = await store.submitCourtSms(content: "集约送达短信", digits: "")
        try await waitUntil("老路提交并完成") { store.courtSmsFlow.outcome == .completed }
        calls = await api.calls
        XCTAssertTrue(calls.contains(.submitCourtSms(content: "集约送达短信", digits: nil)))

        // browser 模式缺后四位 -> 拦住，不发任何请求
        await api.setCapability(CourtSmsCollectCapability(mode: "browser", plugins: false, usesBrowser: true))
        await store.loadCourtSmsCapability()
        let before = (await api.calls).count
        let blocked = await store.submitCourtSms(content: "【一张网】送达短信", digits: "12")
        XCTAssertFalse(blocked)
        XCTAssertEqual(store.lastError, "必填：手机号后四位")
        let after = await api.calls
        XCTAssertEqual(after.count, before)
    }

    func testLegacySubmitPollsDetailThroughManualAssignAndRetryToCompleted() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setDetailSequence(100, [
            detail(100, status: "pending"),
            detail(100, status: "matching"),
            detail(100, status: "pending_manual"),
        ])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(maxDetail: 4))
        let submitted = await store.submitCourtSmsLegacy(content: "短信", digits: "8392")
        XCTAssertTrue(submitted)
        try await waitUntil("待配案终态") { store.courtSmsFlow.outcome == .manual }
        XCTAssertEqual(store.courtSmsStageDisplay.current, 2)

        // 人工分配 -> 重新进入 processing，随后 completed
        await api.setDetailSequence(100, [detail(100, status: "renaming"), detail(100, status: "completed", caseName: "示例案")])
        let assigned = await store.assignCourtSmsCase(smsId: 100, caseId: 9)
        XCTAssertTrue(assigned)
        try await waitUntil("分配后完成") { store.courtSmsFlow.outcome == .completed }
        XCTAssertEqual(store.courtSmsDetail?.caseRef?.name, "示例案")

        // 重试 -> 重置阶段并继续轮询
        await api.setDetailSequence(100, [detail(100, status: "matching"), detail(100, status: "failed", error: "匹配失败")])
        let retried = await store.retryCourtSms(smsId: 100)
        XCTAssertTrue(retried)
        try await waitUntil("重试后失败") { store.courtSmsFlow.outcome == .failed }
        XCTAssertEqual(store.lastError, "匹配失败")
    }

    func testMaterialUploadUsesUploadEndpointAndKeepsIntake() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setDetailSequence(200, [detail(200, status: "completed", caseName: "示例案")])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(maxDetail: 1))
        let files = [OutgoingAttachment(filename: "a.pdf", mime: "application/pdf", data: Data([1, 2]))]
        let ok = await store.submitCourtSmsMaterials(files: files, note: "客户微信转来的判决书")
        XCTAssertTrue(ok)
        try await waitUntil("材料通道完成") { store.courtSmsFlow.outcome == .completed }
        XCTAssertEqual(store.courtSmsFlow.source, .material)
        XCTAssertEqual(store.courtSmsFlow.materialIntake?.saved, ["a.pdf"])
        XCTAssertEqual(store.courtSmsStages, CourtSmsPipeline.materialStages)
        let calls = await api.calls
        XCTAssertTrue(calls.contains(.uploadCourtSmsMaterials(files: ["a.pdf"], note: "客户微信转来的判决书")))
    }

    func testCourtSmsActionErrorsAndDocumentDownload() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setAssignError(FachuanAPIError.http(status: 403, body: #"{"message":"无权限操作该短信"}"#))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        let assigned = await store.assignCourtSmsCase(smsId: 1, caseId: 2)
        XCTAssertFalse(assigned)
        XCTAssertEqual(store.lastError, "无权限操作该短信")

        let file = await store.downloadCourtSmsDocument(smsId: 1, refIndex: 0)
        XCTAssertEqual(file?.filename, "文书.pdf")
        await api.setCourtDocumentError(FachuanAPIError.http(status: 404, body: "{}"))
        let missing = await store.downloadCourtSmsDocument(smsId: 1, refIndex: 1)
        XCTAssertNil(missing)
        XCTAssertEqual(store.lastError, "请求失败（HTTP 404）")
    }

    // MARK: Store · inbox

    func testInboxFiltersDetailAutoReadAndCounts() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInboxMessages([inboxRow(1), inboxRow(2, source: "court", read: true)])
        await api.setCounts(courtManual: 0, inbox: InboxCounts(total: 2, unread: 1), payment: 0, invoice: 0)
        await api.setInboxDetail(inboxDetail(1, read: false))
        await api.setContractMatch(InboxContractMatch(
            status: "confident",
            candidates: [ContractMatchCandidate(contractId: 3, contractName: "示例项目", reasons: ["案号命中"])],
            extractedAmounts: ["50000"],
            extractedCaseNumbers: ["样例案号-1"]
        ))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())

        await store.selectTab(.inbox)
        XCTAssertEqual(store.inboxMessages.map(\.id), [1, 2])
        XCTAssertEqual(store.inboxCounts.unread, 1)
        var calls = await api.calls
        XCTAssertTrue(calls.contains(.fetchInboxCounts(sourceType: "court,court_notice,imap")))
        XCTAssertTrue(calls.contains(.fetchInboxMessages(
            sourceType: "court,court_notice,imap", unreadOnly: false, search: nil, limit: 40, cursor: nil
        )))

        // 点行：拉详情 + 自动标已读 + 拉合同匹配线索
        await store.selectInboxMessage(1)
        XCTAssertEqual(store.inboxDetail?.id, 1)
        XCTAssertEqual(store.inboxContractMatch?.candidates.first?.contractId, 3)
        XCTAssertEqual(store.inboxMessages.first?.isRead, true)
        XCTAssertEqual(store.inboxCounts.unread, 0)
        calls = await api.calls
        XCTAssertTrue(calls.contains(.setInboxRead(messageId: 1, read: true)))

        // 筛选：一张网 + 未读 + 搜索
        await store.setInboxSourceFilter(.court)
        await store.setInboxUnreadOnly(true)
        await store.setInboxSearch("判决")
        calls = await api.calls
        XCTAssertTrue(calls.contains(.fetchInboxMessages(
            sourceType: "court,court_notice", unreadOnly: true, search: "判决", limit: 40, cursor: nil
        )))
    }

    func testEmptyInboxSkipsReturnedFilingsAndUnexpectedReadStateIsReconciled() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInboxMessages([])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        await store.loadInbox()
        var calls = await api.calls
        XCTAssertFalse(calls.contains(where: { if case .fetchReturnedFilings = $0 { return true }; return false }))
        XCTAssertNil(store.inboxNextCursor)

        // 服务端返回 is_read=false 推翻乐观更新时，列表/详情/计数按服务端值收敛。
        await api.setInboxMessages([inboxRow(1, read: false)])
        await api.setInboxDetail(inboxDetail(1, read: false))
        await api.setCounts(courtManual: 0, inbox: InboxCounts(total: 1, unread: 1), payment: 0, invoice: 0)
        await api.setReadStateResult(ReadStateResult(ok: true, messageId: 1, isRead: false, readAt: nil))
        await store.loadInbox()
        await store.loadInboxCounts()
        await store.selectInboxMessage(1)
        XCTAssertEqual(store.inboxMessages.first?.isRead, false)
        XCTAssertEqual(store.inboxDetail?.isRead, false)
        XCTAssertEqual(store.inboxCounts.unread, 1)
        calls = await api.calls
        XCTAssertGreaterThanOrEqual(calls.filter { $0 == .setInboxRead(messageId: 1, read: true) }.count, 1)
    }

    func testInboxReadFailureRollsBackOptimisticState() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInboxMessages([inboxRow(1, read: false)])
        await api.setCounts(courtManual: 0, inbox: InboxCounts(total: 1, unread: 1), payment: 0, invoice: 0)
        await api.setInboxDetail(inboxDetail(1, read: false))
        await api.setReadStateError(FachuanAPIError.http(status: 500, body: "boom"))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        await store.loadInbox()
        await store.loadInboxCounts()
        await store.selectInboxMessage(1)
        XCTAssertEqual(store.inboxMessages.first?.isRead, false)
        XCTAssertEqual(store.inboxDetail?.isRead, false)
        XCTAssertEqual(store.inboxCounts.unread, 1)
    }

    func testInboxCursorPaginationAndActions() async throws {
        let api = MockMenuBarDomainAPI()
        let firstPage = (1...40).map { inboxRow($0) }
        let secondPage = [inboxRow(41)]
        await api.setInboxMessages(firstPage)
        await api.setInboxMessagesByCursor(["2026-12-24T10:00:00Z|40": secondPage])
        await api.setInboxDetail(inboxDetail(1))
        await api.setReturnedFilings([ReturnedFiling(
            id: 8, inboxMessageId: 1, status: "needs_confirm", statusLabel: "待确认",
            candidates: [ReturnedFilingCandidate(targetKind: "case", caseId: 5, name: "候选案件", reason: "案号命中")]
        )])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())

        await store.loadInbox()
        XCTAssertEqual(store.inboxMessages.count, 40)
        XCTAssertEqual(store.inboxNextCursor, "2026-12-24T10:00:00Z|40")
        XCTAssertEqual(store.returnedFiling(forMessageId: 1)?.status, "needs_confirm")
        await store.loadMoreInbox()
        XCTAssertEqual(store.inboxMessages.count, 41)
        XCTAssertNil(store.inboxNextCursor)

        let packId = await store.convertInboxMessage(messageId: 1)
        XCTAssertEqual(packId, 77)
        XCTAssertEqual(store.inboxMessages.first?.convertedMessageId, 77)

        let sms = await store.submitInboxMessageToSms(messageId: 1)
        XCTAssertEqual(sms?.smsId, 55)
        let archived = await store.archiveInboxMessage(messageId: 1)
        XCTAssertTrue(archived)
        XCTAssertEqual(store.lastArchiveResult?.folderPath, "/tmp/日期-事由")
        let filed = await store.fileInboxMessageToCase(messageId: 1)
        XCTAssertTrue(filed)
        let confirmed = await store.confirmReturnedFiling(filingId: 8, caseId: 5)
        XCTAssertTrue(confirmed)
        let sync = await store.syncInboxSources()
        XCTAssertTrue(sync)
        await api.setConfirmedFiling(ReturnedFiling(
            id: 8, inboxMessageId: 1, status: "filed", statusLabel: "已归位", caseName: "示例案"
        ))
        _ = await store.confirmReturnedFiling(filingId: 8, caseId: 5)
        XCTAssertEqual(store.returnedFiling(forMessageId: 1)?.status, "filed")

        let calls = await api.calls
        XCTAssertTrue(calls.contains(.fetchInboxMessages(
            sourceType: "court,court_notice,imap", unreadOnly: false, search: nil, limit: 40, cursor: "2026-12-24T10:00:00Z|40"
        )))
        XCTAssertTrue(calls.contains(.syncInboxSources(days: 3)))
    }

    // MARK: Store · finance

    func testFinanceLoadConfirmIgnoreAndSync() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setPaymentIntakes([paymentItem(1), paymentItem(2)])
        await api.setInvoiceIntakes([invoiceItem(3), invoiceItem(4, isRed: true)])
        await api.setCounts(courtManual: 0, inbox: InboxCounts(), payment: 2, invoice: 2)
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())

        await store.selectTab(.finance)
        XCTAssertEqual(store.paymentIntakes.count, 2)
        XCTAssertEqual(store.invoiceIntakes.count, 2)
        XCTAssertEqual(store.financePendingCount, 4)
        XCTAssertEqual(store.visiblePaymentIntakes.count, 2)
        XCTAssertEqual(store.visibleInvoiceIntakes.count, 2)
        store.setFinanceFilter(.invoice)
        XCTAssertTrue(store.visiblePaymentIntakes.isEmpty)
        XCTAssertEqual(store.visibleInvoiceIntakes.count, 2)
        store.selectFinanceItem(.invoice(4))
        XCTAssertEqual(store.selectedInvoiceIntake?.id, 4)

        // 确认收款：乐观移除并更新计数（刷新计数时 mock 仍返回 2，再以 mock 值为准）
        let confirmed = await store.confirmPaymentIntake(intakeId: 1, contractId: 9, note: "核对无误")
        XCTAssertTrue(confirmed)
        XCTAssertFalse(store.paymentIntakes.contains(where: { $0.id == 1 }))
        // 忽略收款
        let ignored = await store.ignorePaymentIntake(intakeId: 2, reason: "往来款")
        XCTAssertTrue(ignored)
        XCTAssertTrue(store.paymentIntakes.isEmpty)
        XCTAssertNil(store.selectedPaymentIntake)

        // 确认发票：移除并记录 ConfirmedInvoice
        let invoiceConfirmed = await store.confirmInvoiceIntake(intakeId: 3, contractId: 2, paymentId: 7, note: "")
        XCTAssertTrue(invoiceConfirmed)
        XCTAssertFalse(store.invoiceIntakes.contains(where: { $0.id == 3 }))
        XCTAssertEqual(store.recentlyConfirmedInvoices.first?.invoiceId, 88)
        XCTAssertEqual(store.recentlyConfirmedInvoices.first?.displayFilename, "发票（示例项目）_20261224开具.pdf")
        XCTAssertEqual(store.selectedInvoiceIntake?.id, 4, "确认别的发票不应清掉当前选中的红票")

        // 仅冲红当前选中的红票
        store.selectFinanceItem(.invoice(4))
        let redOnly = await store.confirmRedOnly(intakeId: 4, note: "仅冲红")
        XCTAssertTrue(redOnly)
        XCTAssertTrue(store.invoiceIntakes.isEmpty)

        // 同步待认领
        let synced = await store.syncPendingFinance(days: 1)
        XCTAssertTrue(synced)
        XCTAssertTrue((store.lastInfo ?? "").contains("收款 +2"))
    }

    func testRedReenactRemovesRedAndReissueAndCopiesInvoice() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInvoiceIntakes([invoiceItem(4, isRed: true), invoiceItem(5)])
        await api.setCounts(courtManual: 0, inbox: InboxCounts(), payment: 0, invoice: 2)
        var copiedFileNames: [String] = []
        var copiedTexts: [String] = []
        let clipboard = MenuBarClipboardBridge(
            writeFile: { file in copiedFileNames.append(file.filename); return true },
            writeText: { text in copiedTexts.append(text); return true }
        )
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(), clipboard: clipboard)
        await store.loadFinance()
        let ok = await store.confirmRedReenact(intakeId: 4, newIntakeId: 5, note: "", amountOverride: false)
        XCTAssertTrue(ok)
        XCTAssertTrue(store.invoiceIntakes.isEmpty)
        XCTAssertEqual(store.recentlyConfirmedInvoices.first?.invoiceId, 90)

        // 本机下载 + 本机剪贴板：不再调后端 copy-to-clipboard（服务器侧 NSPasteboard）。
        await api.setInvoiceIntakeDetail(
            invoiceItem(4, status: "confirmed"),
            invoiceId: 90,
            displayFilename: "发票（示例红票）_20261224红字开具.pdf",
            folderSubpath: "3-发票/已冲红/发票（示例红票）_20261224红字开具.pdf",
            confirmedContractId: 2
        )
        let outcome = await store.copyConfirmedInvoice(
            invoiceId: 90,
            displayFilename: "发票（示例红票）_20261224红字开具.pdf",
            intakeId: 4
        )
        XCTAssertEqual(outcome, .copiedFile)
        XCTAssertEqual(copiedFileNames, ["发票（示例项目）_20261224开具.pdf"])
        XCTAssertTrue(copiedTexts.isEmpty)
        XCTAssertTrue((store.lastInfo ?? "").contains("已复制发票"))
        XCTAssertNil(store.lastError)
        let calls = await api.calls
        XCTAssertTrue(calls.contains(.confirmRedReenact(intakeId: 4, newIntakeId: 5, note: "", amountOverride: false)))
        XCTAssertTrue(calls.contains(.fetchInvoiceIntakeDetail(intakeId: 4)))
        XCTAssertTrue(calls.contains(.fetchContractFolderFile(contractId: 2, subpath: "3-发票/已冲红/发票（示例红票）_20261224红字开具.pdf")))
        XCTAssertFalse(calls.contains(.copyInvoiceToClipboard(invoiceId: 90)), "不得再走服务器剪贴板端点")
    }

    // MARK: Store · 发票本机剪贴板（AUDIT P1-5）

    func testCopyInvoiceFallsBackToFilenameWhenFolderDownloadFails() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setContractFolderFileError(FachuanAPIError.http(status: 404, body: #"{"message":"该合同未绑定文件夹"}"#))
        await api.setInvoiceIntakeDetail(
            invoiceItem(4, status: "confirmed"),
            invoiceId: 88,
            displayFilename: "发票（示例项目）_20261224开具.pdf",
            folderSubpath: "3-发票/发票（示例项目）_20261224开具.pdf",
            confirmedContractId: 2
        )
        var copiedTexts: [String] = []
        var copiedFiles = 0
        let clipboard = MenuBarClipboardBridge(
            writeFile: { _ in copiedFiles += 1; return true },
            writeText: { text in copiedTexts.append(text); return true }
        )
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(), clipboard: clipboard)
        let outcome = await store.copyConfirmedInvoice(
            invoiceId: 88,
            displayFilename: "发票（示例项目）_20261224开具.pdf",
            intakeId: 4
        )
        XCTAssertEqual(outcome, .copiedFilename("发票（示例项目）_20261224开具.pdf"))
        XCTAssertEqual(copiedFiles, 0)
        XCTAssertEqual(copiedTexts, ["发票（示例项目）_20261224开具.pdf"])
        XCTAssertTrue((store.lastInfo ?? "").contains("已复制文件名"))
        XCTAssertNil(store.lastError, "兜底成功不应留红错")
        let calls = await api.calls
        XCTAssertFalse(calls.contains(.copyInvoiceToClipboard(invoiceId: 88)), "失败时也不得回退服务器剪贴板")
    }

    func testCopyInvoiceFallsBackToFilenameWhenNotMirroredToContractFolder() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInvoiceIntakeDetail(
            invoiceItem(4, status: "confirmed"),
            invoiceId: 88,
            displayFilename: "发票（示例项目）_20261224开具.pdf",
            folderSubpath: "",
            confirmedContractId: 2
        )
        var copiedTexts: [String] = []
        let clipboard = MenuBarClipboardBridge(
            writeFile: { _ in true },
            writeText: { text in copiedTexts.append(text); return true }
        )
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(), clipboard: clipboard)
        let outcome = await store.copyConfirmedInvoice(
            invoiceId: 88,
            displayFilename: "发票（示例项目）_20261224开具.pdf",
            intakeId: 4
        )
        XCTAssertEqual(outcome, .copiedFilename("发票（示例项目）_20261224开具.pdf"))
        XCTAssertEqual(copiedTexts.count, 1)
        XCTAssertTrue((store.lastInfo ?? "").contains("未镜像到合同文件夹"))
        let calls = await api.calls
        XCTAssertFalse(calls.contains(.fetchContractFolderFile(contractId: 2, subpath: "")), "无落点不应发下载")
    }

    func testCopyInvoiceFallsBackWhenDetailLookupFailsAndRecordsRetry() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInvoiceIntakeDetailError(FachuanAPIError.network("网络不可用"))
        var copiedTexts: [String] = []
        var clipboardAvailable = true
        let clipboard = MenuBarClipboardBridge(
            writeFile: { _ in clipboardAvailable },
            writeText: { text in copiedTexts.append(text); return clipboardAvailable }
        )
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(), clipboard: clipboard)
        await store.loadFinance()
        let outcome = await store.copyConfirmedInvoice(invoiceId: 88, displayFilename: "打印.pdf", intakeId: 4)
        XCTAssertEqual(outcome, .copiedFilename("打印.pdf"))
        XCTAssertEqual(copiedTexts, ["打印.pdf"])
        XCTAssertTrue((store.lastInfo ?? "").contains("已复制文件名：打印.pdf"))

        // 剪贴板也不可用：保留错误条 + 重试槽（动作级失败）。
        clipboardAvailable = false
        let failed = await store.copyConfirmedInvoice(invoiceId: 88, displayFilename: "打印.pdf", intakeId: 4)
        guard case .failed = failed else { return XCTFail("剪贴板不可用应返回 .failed") }
        XCTAssertNotNil(store.lastError)
        XCTAssertEqual(store.lastFailureRetry, .copyInvoice(invoiceId: 88, displayFilename: "打印.pdf", intakeId: 4))
    }

    func testCopyInvoiceLegacyEntryNeverCallsServerClipboard() async throws {
        let api = MockMenuBarDomainAPI()
        var confirmed = invoiceItem(4, status: "confirmed")
        confirmed.invoiceId = 88
        confirmed.invoiceDisplayFilename = "发票（示例项目）_20261224开具.pdf"
        await api.setInvoiceIntakes([confirmed])
        await api.setCounts(courtManual: 0, inbox: InboxCounts(), payment: 0, invoice: 0)
        await api.setInvoiceIntakeDetail(
            confirmed,
            invoiceId: 88,
            displayFilename: "发票（示例项目）_20261224开具.pdf",
            folderSubpath: "3-发票/发票（示例项目）_20261224开具.pdf",
            confirmedContractId: 2
        )
        var copiedTexts: [String] = []
        let clipboard = MenuBarClipboardBridge(
            writeFile: { _ in false },
            writeText: { text in copiedTexts.append(text); return true }
        )
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(), clipboard: clipboard)
        await store.loadFinance()
        let receipt = await store.copyInvoiceToClipboard(invoiceId: 88)
        XCTAssertEqual(receipt?.success, false)
        XCTAssertEqual(receipt?.copied, 0)
        XCTAssertEqual(copiedTexts, ["发票（示例项目）_20261224开具.pdf"])
        let calls = await api.calls
        XCTAssertFalse(calls.contains(.copyInvoiceToClipboard(invoiceId: 88)))
    }

    // MARK: Store · 周期静默刷新与重试（AUDIT P2-7）

    func testPeriodicRefreshStopPolicyIsPure() {
        XCTAssertEqual(MenuBarRefreshPolicy.defaultInterval, .seconds(45))
        XCTAssertEqual(MenuBarRefreshPolicy.clampedSeconds(1), 15)
        XCTAssertEqual(MenuBarRefreshPolicy.clampedSeconds(999), 300)
        XCTAssertEqual(MenuBarRefreshPolicy.interval(seconds: 60), .seconds(60))
        XCTAssertTrue(MenuBarRefreshPolicy.shouldTick(
            isPanelVisible: true, isPrivacyShielded: false, isLoggedIn: true, isBusy: false
        ))
        XCTAssertFalse(MenuBarRefreshPolicy.shouldTick(
            isPanelVisible: false, isPrivacyShielded: false, isLoggedIn: true, isBusy: false
        ))
        XCTAssertFalse(MenuBarRefreshPolicy.shouldTick(
            isPanelVisible: true, isPrivacyShielded: true, isLoggedIn: true, isBusy: false
        ))
        XCTAssertFalse(MenuBarRefreshPolicy.shouldTick(
            isPanelVisible: true, isPrivacyShielded: false, isLoggedIn: false, isBusy: false
        ))
        XCTAssertFalse(MenuBarRefreshPolicy.shouldTick(
            isPanelVisible: true, isPrivacyShielded: false, isLoggedIn: true, isBusy: true
        ))
    }

    func testSilentRefreshUpdatesCountsAndCurrentTabWithoutLoadingFlag() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInboxMessages([inboxRow(1)])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        await store.selectTab(.inbox)
        XCTAssertEqual(store.inboxMessages.map(\.id), [1])

        // 静默刷新失败不清空已有列表、不起 isLoading；恢复后成功清掉加载类错误。
        await api.setInboxMessagesError(FachuanAPIError.network("网络不可用"))
        await store.silentRefresh()
        XCTAssertEqual(store.inboxMessages.map(\.id), [1], "静默刷新失败不得清空上次成功数据")
        XCTAssertFalse(store.isLoadingInbox)
        XCTAssertNotNil(store.lastError)
        await api.setInboxMessages([inboxRow(1), inboxRow(2)])
        await api.setInboxMessagesError(nil)
        await store.silentRefresh()
        XCTAssertEqual(store.inboxMessages.map(\.id), [1, 2])
        XCTAssertFalse(store.isLoadingInbox, "静默刷新不动加载态转圈")
        XCTAssertNil(store.lastError)
    }

    func testPeriodicRefreshTicksWhileVisibleAndStopsOnPauseForHidden() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInboxMessages([inboxRow(1)])
        let store = MenuBarWorkbenchStore(
            api: api,
            account: account,
            config: config(periodicInterval: .milliseconds(10))
        )
        await store.selectTab(.inbox)
        // 等首次装配请求完成，再清空计数只看周期刷新。
        try await waitUntil("首次加载完成") { store.inboxMessages.map(\.id) == [1] }
        await api.clearCalls()

        store.startPeriodicRefresh()
        try await waitUntil("周期刷新开始") { await api.calls.count >= 2 }

        store.pauseForHidden()
        // 一次 tick 会打好几个接口（并发计数 + 当前页签静默重拉）；waitUntil 可能在 tick 中途返回，
        // pause 时这次已发出的请求仍在飞（取消任务不会让 Mock 已入队的调用消失）。
        // 先等调用记录彻底停稳，再以停稳后的计数为基线断言隐藏期间没有任何新增调用。
        try await waitUntilCallCountSettles(api, label: "隐藏后在飞 tick 落账")
        let callsAtPause = await api.calls.count
        try await Task.sleep(for: .milliseconds(80))
        let callsWhileHidden = await api.calls.count
        XCTAssertEqual(callsWhileHidden, callsAtPause, "面板隐藏后周期刷新必须停掉")

        store.resumeAfterVisible()
        try await waitUntil("恢复后继续周期刷新") { await api.calls.count > callsAtPause }
        store.stopPeriodicRefresh()
    }

    func testPeriodicRefreshInjectedTickNeverStartsNextTickAfterPause() async throws {
        let api = MockMenuBarDomainAPI()
        let store = MenuBarWorkbenchStore(
            api: api,
            account: account,
            config: config(periodicInterval: .milliseconds(10))
        )
        var started = 0
        var releaseFirstTick = false
        // 门控模拟「慢 tick 在飞」：tick 自己不让出直到门控放开（不靠真实时长，避免慢 runner 上暂停前已起第二拍）。
        store.startPeriodicRefresh(tick: {
            started += 1
            while !releaseFirstTick { await Task.yield() }
        })
        try await waitUntil("首个 tick 启动") { started >= 1 }
        store.pauseForHidden()
        releaseFirstTick = true
        try await Task.sleep(for: .milliseconds(60))
        XCTAssertEqual(started, 1, "面板隐藏后在飞 tick 结束也不得再启动新 tick")
        store.stopPeriodicRefresh()
    }

    func testPeriodicRefreshIsSkippedWhilePanelHiddenOrBusy() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInboxMessages([inboxRow(1)])
        await api.setInboxMessagesError(FachuanAPIError.network("网络不可用"))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        await store.selectTab(.inbox)
        store.pauseForHidden()
        let callsAtPause = await api.calls.count
        let ran = await store.silentRefresh()
        XCTAssertFalse(ran, "面板隐藏时静默刷新不应执行")
        let callsAfter = await api.calls.count
        XCTAssertEqual(callsAfter, callsAtPause, "隐藏时不得打接口")
    }

    func testRetryLastFailureReplaysFailedConfirmPayment() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setConfirmPaymentError(FachuanAPIError.http(status: 422, body: #"{"message":"请选择要绑定的项目"}"#))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        let failed = await store.confirmPaymentIntake(intakeId: 7, contractId: 1, note: "核对无误")
        XCTAssertFalse(failed)
        XCTAssertEqual(store.lastFailureRetry, .confirmPayment(intakeId: 7, contractId: 1, note: "核对无误"))

        await api.setConfirmPaymentError(nil)
        let ok = await store.retryLastFailure()
        XCTAssertTrue(ok)
        XCTAssertNil(store.lastError)
        XCTAssertNil(store.lastFailureRetry)
        let calls = await api.calls.filter { call in
            if case .confirmPaymentIntake = call { return true }
            return false
        }
        XCTAssertEqual(calls.count, 2, "重试应按同一参数重放上次失败的确认动作")
    }

    func testRetryLastFailureFallsBackToReloadCurrentTab() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInboxMessagesError(FachuanAPIError.network("网络不可用"))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        await store.selectTab(.inbox)
        XCTAssertNotNil(store.lastError)
        XCTAssertNil(store.lastFailureRetry)

        await api.setInboxMessagesError(nil)
        await api.setInboxMessages([inboxRow(1)])
        let ok = await store.retryLastFailure()
        XCTAssertTrue(ok)
        XCTAssertEqual(store.inboxMessages.map(\.id), [1])
        XCTAssertNil(store.lastError)
    }

    func testLoadFailureDoesNotDropExistingFinanceData() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setPaymentIntakes([paymentItem(1)])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        await store.loadFinance()
        XCTAssertEqual(store.paymentIntakes.map(\.id), [1])

        await api.setPaymentIntakesError(FachuanAPIError.network("网络不可用"))
        await store.loadFinance(silent: true)
        XCTAssertEqual(store.paymentIntakes.map(\.id), [1], "刷新失败保留上次成功列表")
        XCTAssertNotNil(store.lastError)
    }

    func testFinanceSelectableContractsAndErrorMapping() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setSelectableContracts([SelectableContract(id: 1, name: "示例项目", feeMode: "FIXED", outstandingAmount: "1000")])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        await store.loadPaymentSelectableContracts(search: "示例")
        XCTAssertEqual(store.paymentSelectableContracts.first?.name, "示例项目")
        await store.loadInvoiceSelectableContracts(search: "示例")
        XCTAssertEqual(store.invoiceSelectableContracts.first?.name, "示例项目")

        await api.setConfirmPaymentError(FachuanAPIError.http(status: 422, body: #"{"message":"请选择要绑定的项目"}"#))
        let failed = await store.confirmPaymentIntake(intakeId: 1)
        XCTAssertFalse(failed)
        XCTAssertEqual(store.lastError, "请选择要绑定的项目")

        await api.setConfirmPaymentError(FachuanAPIError.http(status: 403, body: "{}"))
        _ = await store.confirmPaymentIntake(intakeId: 1)
        XCTAssertEqual(store.lastError, "无权限操作（需要管理员权限）")
    }

    func testFinancePartialFailureMapsServerMessageWithoutDroppingOtherSides() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setPaymentIntakes([paymentItem(1)])
        await api.setInvoiceIntakesError(FachuanAPIError.http(status: 503, body: #"{"message":"发票待认领暂不可用"}"#))
        await api.setCounts(courtManual: 0, inbox: InboxCounts(), payment: 1, invoice: 0)
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        await store.loadFinance()
        XCTAssertEqual(store.paymentIntakes.map(\.id), [1])
        XCTAssertTrue(store.invoiceIntakes.isEmpty)
        XCTAssertEqual(store.lastError, "发票待认领暂不可用")

        // 错误恢复后清掉旧错误
        await api.setInvoiceIntakesError(nil)
        await api.setInvoiceIntakes([invoiceItem(3)])
        await store.loadFinance()
        XCTAssertEqual(store.invoiceIntakes.map(\.id), [3])
        XCTAssertNil(store.lastError)
    }

    // MARK: Store · invalidate / privacy

    func testInvalidateCancelsPollingClearsCachesAndDropsLateResponses() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setCollectedStatuses([
            CourtSmsCollectJobStatus(status: "queued", mode: "api"),
            CourtSmsCollectJobStatus(status: "done", mode: "api")
        ])
        await api.setInboxMessages([inboxRow(1)])
        await api.setPaymentIntakes([paymentItem(1)])
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config(collectInterval: .milliseconds(20), maxCollect: 5))

        _ = await store.startCourtSmsCollect(content: "短信", digits: "1234")
        await store.loadInbox()
        await store.loadFinance()
        XCTAssertEqual(store.courtSmsCollect.phase, .running)
        XCTAssertFalse(store.inboxMessages.isEmpty)
        XCTAssertFalse(store.paymentIntakes.isEmpty)

        store.invalidate()
        XCTAssertEqual(store.courtSmsCollect.phase, .idle)
        XCTAssertTrue(store.inboxMessages.isEmpty)
        XCTAssertTrue(store.paymentIntakes.isEmpty)
        XCTAssertTrue(store.invoiceIntakes.isEmpty)
        XCTAssertNil(store.courtSmsDetail)
        XCTAssertNil(store.inboxDetail)
        XCTAssertEqual(store.counts, MenuBarWorkbenchCounts(courtSmsManual: 0, inboxUnread: 0, financePending: 0))

        // 哪怕旧轮询继续运行，也不得改写已清空的状态。
        try await Task.sleep(for: .milliseconds(80))
        XCTAssertEqual(store.courtSmsCollect.phase, .idle)
        XCTAssertTrue(store.inboxMessages.isEmpty)
    }

    func testPrivacyShieldClearsSensitiveContentButKeepsCounts() async throws {
        let api = MockMenuBarDomainAPI()
        await api.setInboxMessages([inboxRow(1)])
        await api.setCounts(courtManual: 2, inbox: InboxCounts(total: 4, unread: 3), payment: 1, invoice: 2)
        await api.setInboxDetail(inboxDetail(1, read: true))
        await api.setDetail(detail(101, status: "pending_manual"))
        let store = MenuBarWorkbenchStore(api: api, account: account, config: config())
        await store.loadInitial()
        await store.selectInboxMessage(1)
        store.openCourtSmsDetail(101)
        try await waitUntil("详情载入") { store.courtSmsDetail?.id == 101 }

        store.clearSensitiveContentForPrivacyShield()
        XCTAssertEqual(store.counts, MenuBarWorkbenchCounts(courtSmsManual: 2, inboxUnread: 3, financePending: 3))
        XCTAssertTrue(store.inboxMessages.isEmpty)
        XCTAssertNil(store.inboxDetail)
        XCTAssertNil(store.courtSmsDetail)
        XCTAssertFalse(store.isCourtSmsFlowActive)
        XCTAssertTrue(store.courtSmsItems.isEmpty)
    }

    // MARK: Store · error helper

    func testErrorMessageExtractsServerMessageAndHidesBody() {
        XCTAssertEqual(
            MenuBarErrorMessage.message(for: FachuanAPIError.http(
                status: 400, body: #"{"message":"字段有误","errors":{"digits":"必填"}}"#
            )),
            "字段有误"
        )
        XCTAssertEqual(
            MenuBarErrorMessage.message(for: FachuanAPIError.http(
                status: 422, body: #"{"detail":"参数错误"}"#
            )),
            "参数错误"
        )
        XCTAssertEqual(
            MenuBarErrorMessage.message(for: FachuanAPIError.http(status: 500, body: "traceback")),
            "请求失败（HTTP 500）"
        )
        XCTAssertEqual(MenuBarErrorMessage.message(for: CancellationError()), "已取消")
    }
}

// MARK: - Convenience setters for actor mock

extension MockMenuBarDomainAPI {
    func setCourtSmsPage(_ page: CourtSmsPage) { courtSmsPage = page }
    func setCounts(courtManual: Int, inbox: InboxCounts, payment: Int, invoice: Int) {
        pendingManualCount = courtManual
        inboxCounts = inbox
        paymentIntakeCount = payment
        invoiceIntakeCount = invoice
    }
    func setCapability(_ capability: CourtSmsCollectCapability) { self.capability = capability }
    func setInboxMessagesByCursor(_ map: [String: [InboxMessageRow]]) { inboxMessagesByCursor = map }
    func setContractMatch(_ match: InboxContractMatch) { contractMatch = match }
    func setReadStateError(_ error: FachuanAPIError?) { readStateError = error }
    func setReadStateResult(_ result: ReadStateResult?) { readStateResult = result }
    func setConfirmedFiling(_ filing: ReturnedFiling?) { confirmedFiling = filing }
    func setPaymentIntakes(_ rows: [PaymentIntakeItem]) { paymentIntakes = rows }
    func setInvoiceIntakes(_ rows: [InvoiceIntakeItem]) { invoiceIntakes = rows }
    func setSelectableContracts(_ rows: [SelectableContract]) { selectableContracts = rows }
    func setInvoiceIntakesError(_ error: FachuanAPIError?) { invoiceIntakesError = error }
    func setConfirmPaymentError(_ error: FachuanAPIError?) { confirmPaymentError = error }
    func setCourtDocumentError(_ error: FachuanAPIError?) { courtDocumentError = error }
    func setAssignError(_ error: FachuanAPIError?) { assignError = error }
    func setInboxMessagesError(_ error: FachuanAPIError?) { inboxMessagesError = error }
    func setPaymentIntakesError(_ error: FachuanAPIError?) { paymentIntakesError = error }
    func setContractFolderFileError(_ error: FachuanAPIError?) { contractFolderFileError = error }
    func setInvoiceIntakeDetailError(_ error: FachuanAPIError?) { invoiceIntakeDetailError = error }
    func clearCalls() { calls.removeAll() }
    func setInvoiceIntakeDetail(
        _ item: InvoiceIntakeItem,
        invoiceId: Int?,
        displayFilename: String,
        folderSubpath: String,
        confirmedContractId: Int?
    ) {
        var copy = item
        copy.invoiceId = invoiceId
        copy.invoiceDisplayFilename = displayFilename
        copy.invoiceFolderSubpath = folderSubpath
        copy.confirmedContractId = confirmedContractId
        invoiceIntakeDetails[item.id] = copy
    }
}
