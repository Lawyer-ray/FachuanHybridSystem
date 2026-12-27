import Foundation

// macOS 菜单栏工作台的三域后端协议与真实实现。
// 口径来源：backend/openapi.json；只消费现有稳定端点，不改后端 API。

public protocol MenuBarDomainAPI: Sendable {
    // MARK: 法院短信
    func fetchCourtSmsCapability() async throws -> CourtSmsCollectCapability
    func startCourtSmsCollect(content: String, digits: String) async throws -> CourtSmsCollectStart
    func fetchCourtSmsCollectStatus(jobId: String) async throws -> CourtSmsCollectJobStatus
    func submitCourtSms(content: String, digits: String?) async throws -> CourtSmsSubmitResponse
    func uploadCourtSmsMaterials(files: [OutgoingAttachment], note: String?) async throws -> CourtSmsSubmitResponse
    func fetchCourtSmsList(page: Int, pageSize: Int) async throws -> CourtSmsPage
    func fetchCourtSmsPendingManualCount() async throws -> Int
    func fetchCourtSmsDetail(smsId: Int) async throws -> CourtSmsDetail
    func assignCourtSmsCase(smsId: Int, caseId: Int) async throws -> CourtSmsAssignCaseResult
    func retryCourtSms(smsId: Int) async throws -> CourtSmsSubmitResponse
    func fetchCourtSmsDocument(smsId: Int, refIndex: Int) async throws -> DownloadedFolderFile
    func fetchCourtSmsCaseOptions() async throws -> [CourtSmsCaseOption]

    // MARK: 收件箱
    func fetchInboxMessages(
        sourceType: String,
        unreadOnly: Bool,
        search: String?,
        limit: Int,
        cursor: String?
    ) async throws -> [InboxMessageRow]
    func fetchInboxCounts(sourceType: String) async throws -> InboxCounts
    func fetchInboxMessageDetail(messageId: Int) async throws -> InboxMessageDetail
    func setInboxReadState(messageId: Int, read: Bool) async throws -> ReadStateResult
    func fetchInboxContractMatch(messageId: Int) async throws -> InboxContractMatch
    func convertInboxMessage(messageId: Int) async throws -> ConvertResult
    func submitInboxMessageToSms(messageId: Int) async throws -> SubmitToSmsResult
    func archiveInboxMessage(messageId: Int) async throws -> ArchiveMessageResult
    func fileInboxMessageToCase(messageId: Int) async throws -> FileToCaseResult
    func syncInboxSources(days: Int) async throws -> InboxSyncResult
    func fetchInboxAttachment(messageId: Int, partIndex: Int) async throws -> DownloadedFolderFile
    func fetchReturnedFilings(messageIds: [Int]) async throws -> [ReturnedFiling]
    func confirmReturnedFiling(filingId: Int, caseId: Int?, contractId: Int?) async throws -> ReturnedFiling

    // MARK: 收款 / 发票待认领
    func fetchPaymentIntakes(limit: Int) async throws -> [PaymentIntakeItem]
    func fetchInvoiceIntakes(limit: Int) async throws -> [InvoiceIntakeItem]
    func fetchPaymentIntakeCount() async throws -> Int
    func fetchInvoiceIntakeCount() async throws -> Int
    func syncPendingFinance(days: Int) async throws -> PendingSyncResult
    func confirmPaymentIntake(intakeId: Int, contractId: Int?, note: String?) async throws -> IntakeActionResult
    func ignorePaymentIntake(intakeId: Int, reason: String?) async throws -> IntakeActionResult
    func confirmInvoiceIntake(intakeId: Int, contractId: Int?, paymentId: Int?, note: String?) async throws -> IntakeActionResult
    func rejectInvoiceIntake(intakeId: Int, reason: String?) async throws -> IntakeActionResult
    func confirmRedOnly(intakeId: Int, note: String?) async throws -> IntakeActionResult
    func confirmRedReenact(intakeId: Int, newIntakeId: Int?, note: String?, amountOverride: Bool) async throws -> IntakeActionResult
    func fetchSelectableContracts(search: String, limit: Int) async throws -> [SelectableContract]
    func fetchInvoiceSelectableContracts(search: String, limit: Int) async throws -> [SelectableContract]
    /// 已确认发票的展示名 + 确认项目 + 合同文件夹落点（`GET /contracts/finance/invoice-intake/{id}`）。
    func fetchInvoiceIntakeDetail(intakeId: Int) async throws -> InvoiceIntakeItem
    /// 下载合同绑定文件夹内的发票原件（`GET /contracts/{id}/folder-file?subpath=`，带 Bearer）。
    func fetchContractFolderFile(contractId: Int, subpath: String) async throws -> DownloadedFolderFile
    /// 旧后端落板端点（服务器侧 NSPasteboard）；保留仅供兼容旧契约，原生不再依赖它复制发票。
    func copyInvoiceToClipboard(invoiceId: Int) async throws -> InvoiceCopyReceipt
}

// 测试替身可以只实现自己关心的端点；未实现端点统一抛出可读错误。
public extension MenuBarDomainAPI {
    func fetchCourtSmsCapability() async throws -> CourtSmsCollectCapability { throw FachuanAPIError.network("未实现 fetchCourtSmsCapability") }
    func startCourtSmsCollect(content: String, digits: String) async throws -> CourtSmsCollectStart { throw FachuanAPIError.network("未实现 startCourtSmsCollect") }
    func fetchCourtSmsCollectStatus(jobId: String) async throws -> CourtSmsCollectJobStatus { throw FachuanAPIError.network("未实现 fetchCourtSmsCollectStatus") }
    func submitCourtSms(content: String, digits: String?) async throws -> CourtSmsSubmitResponse { throw FachuanAPIError.network("未实现 submitCourtSms") }
    func uploadCourtSmsMaterials(files: [OutgoingAttachment], note: String?) async throws -> CourtSmsSubmitResponse { throw FachuanAPIError.network("未实现 uploadCourtSmsMaterials") }
    func fetchCourtSmsList(page: Int, pageSize: Int) async throws -> CourtSmsPage { throw FachuanAPIError.network("未实现 fetchCourtSmsList") }
    func fetchCourtSmsPendingManualCount() async throws -> Int { throw FachuanAPIError.network("未实现 fetchCourtSmsPendingManualCount") }
    func fetchCourtSmsDetail(smsId: Int) async throws -> CourtSmsDetail { throw FachuanAPIError.network("未实现 fetchCourtSmsDetail") }
    func assignCourtSmsCase(smsId: Int, caseId: Int) async throws -> CourtSmsAssignCaseResult { throw FachuanAPIError.network("未实现 assignCourtSmsCase") }
    func retryCourtSms(smsId: Int) async throws -> CourtSmsSubmitResponse { throw FachuanAPIError.network("未实现 retryCourtSms") }
    func fetchCourtSmsDocument(smsId: Int, refIndex: Int) async throws -> DownloadedFolderFile { throw FachuanAPIError.network("未实现 fetchCourtSmsDocument") }
    func fetchCourtSmsCaseOptions() async throws -> [CourtSmsCaseOption] { throw FachuanAPIError.network("未实现 fetchCourtSmsCaseOptions") }

    func fetchInboxMessages(sourceType: String, unreadOnly: Bool, search: String?, limit: Int, cursor: String?) async throws -> [InboxMessageRow] { throw FachuanAPIError.network("未实现 fetchInboxMessages") }
    func fetchInboxCounts(sourceType: String) async throws -> InboxCounts { throw FachuanAPIError.network("未实现 fetchInboxCounts") }
    func fetchInboxMessageDetail(messageId: Int) async throws -> InboxMessageDetail { throw FachuanAPIError.network("未实现 fetchInboxMessageDetail") }
    func setInboxReadState(messageId: Int, read: Bool) async throws -> ReadStateResult { throw FachuanAPIError.network("未实现 setInboxReadState") }
    func fetchInboxContractMatch(messageId: Int) async throws -> InboxContractMatch { throw FachuanAPIError.network("未实现 fetchInboxContractMatch") }
    func convertInboxMessage(messageId: Int) async throws -> ConvertResult { throw FachuanAPIError.network("未实现 convertInboxMessage") }
    func submitInboxMessageToSms(messageId: Int) async throws -> SubmitToSmsResult { throw FachuanAPIError.network("未实现 submitInboxMessageToSms") }
    func archiveInboxMessage(messageId: Int) async throws -> ArchiveMessageResult { throw FachuanAPIError.network("未实现 archiveInboxMessage") }
    func fileInboxMessageToCase(messageId: Int) async throws -> FileToCaseResult { throw FachuanAPIError.network("未实现 fileInboxMessageToCase") }
    func syncInboxSources(days: Int) async throws -> InboxSyncResult { throw FachuanAPIError.network("未实现 syncInboxSources") }
    func fetchInboxAttachment(messageId: Int, partIndex: Int) async throws -> DownloadedFolderFile { throw FachuanAPIError.network("未实现 fetchInboxAttachment") }
    func fetchReturnedFilings(messageIds: [Int]) async throws -> [ReturnedFiling] { [] }
    func confirmReturnedFiling(filingId: Int, caseId: Int?, contractId: Int?) async throws -> ReturnedFiling { throw FachuanAPIError.network("未实现 confirmReturnedFiling") }

    func fetchPaymentIntakes(limit: Int) async throws -> [PaymentIntakeItem] { throw FachuanAPIError.network("未实现 fetchPaymentIntakes") }
    func fetchInvoiceIntakes(limit: Int) async throws -> [InvoiceIntakeItem] { throw FachuanAPIError.network("未实现 fetchInvoiceIntakes") }
    func fetchPaymentIntakeCount() async throws -> Int { throw FachuanAPIError.network("未实现 fetchPaymentIntakeCount") }
    func fetchInvoiceIntakeCount() async throws -> Int { throw FachuanAPIError.network("未实现 fetchInvoiceIntakeCount") }
    func syncPendingFinance(days: Int) async throws -> PendingSyncResult { throw FachuanAPIError.network("未实现 syncPendingFinance") }
    func confirmPaymentIntake(intakeId: Int, contractId: Int?, note: String?) async throws -> IntakeActionResult { throw FachuanAPIError.network("未实现 confirmPaymentIntake") }
    func ignorePaymentIntake(intakeId: Int, reason: String?) async throws -> IntakeActionResult { throw FachuanAPIError.network("未实现 ignorePaymentIntake") }
    func confirmInvoiceIntake(intakeId: Int, contractId: Int?, paymentId: Int?, note: String?) async throws -> IntakeActionResult { throw FachuanAPIError.network("未实现 confirmInvoiceIntake") }
    func rejectInvoiceIntake(intakeId: Int, reason: String?) async throws -> IntakeActionResult { throw FachuanAPIError.network("未实现 rejectInvoiceIntake") }
    func confirmRedOnly(intakeId: Int, note: String?) async throws -> IntakeActionResult { throw FachuanAPIError.network("未实现 confirmRedOnly") }
    func confirmRedReenact(intakeId: Int, newIntakeId: Int?, note: String?, amountOverride: Bool) async throws -> IntakeActionResult { throw FachuanAPIError.network("未实现 confirmRedReenact") }
    func fetchSelectableContracts(search: String, limit: Int) async throws -> [SelectableContract] { throw FachuanAPIError.network("未实现 fetchSelectableContracts") }
    func fetchInvoiceSelectableContracts(search: String, limit: Int) async throws -> [SelectableContract] { throw FachuanAPIError.network("未实现 fetchInvoiceSelectableContracts") }
    func fetchInvoiceIntakeDetail(intakeId: Int) async throws -> InvoiceIntakeItem { throw FachuanAPIError.network("未实现 fetchInvoiceIntakeDetail") }
    func fetchContractFolderFile(contractId: Int, subpath: String) async throws -> DownloadedFolderFile { throw FachuanAPIError.network("未实现 fetchContractFolderFile") }
    func copyInvoiceToClipboard(invoiceId: Int) async throws -> InvoiceCopyReceipt { throw FachuanAPIError.network("未实现 copyInvoiceToClipboard") }
}

// MARK: - Live implementation

public struct LiveMenuBarDomainAPI: MenuBarDomainAPI {
    private let client: APIClient

    public init(client: APIClient) {
        self.client = client
    }

    public init(
        baseURL: URL,
        tokenStore: any RequestCredentials,
        session: URLSession = .shared,
        monitor: NetworkMonitor? = nil
    ) {
        self.client = APIClient(baseURL: baseURL, tokenStore: tokenStore, session: session, monitor: monitor)
    }

    // MARK: 法院短信

    public func fetchCourtSmsCapability() async throws -> CourtSmsCollectCapability {
        try await client.get("automation/court-sms/collect/capability")
    }

    public func startCourtSmsCollect(content: String, digits: String) async throws -> CourtSmsCollectStart {
        try await client.post(
            "automation/court-sms/collect",
            body: CourtSmsCollectRequest(content: content, digits: digits)
        )
    }

    public func fetchCourtSmsCollectStatus(jobId: String) async throws -> CourtSmsCollectJobStatus {
        try await client.get("automation/court-sms/collect/\(jobId)")
    }

    public func submitCourtSms(content: String, digits: String?) async throws -> CourtSmsSubmitResponse {
        let normalized = digits.map(CourtSmsClipboardDetector.normalizeTailDigits)
        return try await client.post(
            "automation/court-sms",
            body: CourtSmsSubmitRequest(content: content, digits: normalized?.isEmpty == true ? nil : normalized)
        )
    }

    public func uploadCourtSmsMaterials(files: [OutgoingAttachment], note: String?) async throws -> CourtSmsSubmitResponse {
        guard !files.isEmpty else {
            throw FachuanAPIError.network("请先选择案件材料")
        }
        let maxBytes = 50 * 1024 * 1024
        let boundary = "FachuanKit-MenuBar-\(UUID().uuidString)"
        var body = Data()
        for file in files {
            guard file.data.count <= maxBytes else {
                throw FachuanAPIError.network("\(file.filename)：超过 50MB 上限")
            }
            let safeName = Self.sanitizedMultipartFilename(file.filename)
            let safeMime = Self.sanitizedHeaderValue(file.mime.isEmpty ? "application/octet-stream" : file.mime)
            body.append(Data("--\(boundary)\r\n".utf8))
            body.append(Data("Content-Disposition: form-data; name=\"files\"; filename=\"\(safeName)\"\r\n".utf8))
            body.append(Data("Content-Type: \(safeMime)\r\n\r\n".utf8))
            body.append(file.data)
            body.append(Data("\r\n".utf8))
        }
        let trimmedNote = (note ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedNote.isEmpty {
            body.append(Data("--\(boundary)\r\n".utf8))
            body.append(Data("Content-Disposition: form-data; name=\"content\"\r\n\r\n".utf8))
            body.append(Data(trimmedNote.utf8))
            body.append(Data("\r\n".utf8))
        }
        body.append(Data("--\(boundary)--\r\n".utf8))
        var request = client.makeRequest(
            method: "POST",
            path: "automation/court-sms/upload",
            body: body,
            contentType: "multipart/form-data; boundary=\(boundary)"
        )
        request.timeoutInterval = 120
        return try await client.execute(request)
    }

    public func fetchCourtSmsList(page: Int, pageSize: Int) async throws -> CourtSmsPage {
        try await client.get(
            "automation/court-sms",
            query: ["page": String(max(1, page)), "page_size": String(max(1, min(pageSize, 100)))]
        )
    }

    public func fetchCourtSmsPendingManualCount() async throws -> Int {
        let page: CourtSmsPage = try await client.get(
            "automation/court-sms",
            query: ["status": "pending_manual", "page": "1", "page_size": "1"]
        )
        return max(0, page.count)
    }

    public func fetchCourtSmsDetail(smsId: Int) async throws -> CourtSmsDetail {
        try await client.get("automation/court-sms/\(smsId)")
    }

    public func assignCourtSmsCase(smsId: Int, caseId: Int) async throws -> CourtSmsAssignCaseResult {
        try await client.post("automation/court-sms/\(smsId)/assign-case", body: AssignCaseRequest(caseId: caseId))
    }

    public func retryCourtSms(smsId: Int) async throws -> CourtSmsSubmitResponse {
        try await client.post("automation/court-sms/\(smsId)/retry")
    }

    public func fetchCourtSmsDocument(smsId: Int, refIndex: Int) async throws -> DownloadedFolderFile {
        let (data, http) = try await client.getRaw(
            "automation/court-sms/\(smsId)/documents/\(refIndex)/download"
        )
        return Self.downloadedFile(
            data: data,
            http: http,
            fallbackFilename: "court-sms-\(smsId)-\(refIndex)"
        )
    }

    public func fetchCourtSmsCaseOptions() async throws -> [CourtSmsCaseOption] {
        try await client.get("cases/cases", query: ["slim": "true", "limit": "200"])
    }

    // MARK: 收件箱

    public func fetchInboxMessages(
        sourceType: String,
        unreadOnly: Bool,
        search: String?,
        limit: Int,
        cursor: String?
    ) async throws -> [InboxMessageRow] {
        var query: [String: String] = [
            "source_type": sourceType,
            "limit": String(max(1, min(limit, 100))),
            "slim": "true",
        ]
        if unreadOnly { query["unread_only"] = "true" }
        let trimmed = search?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !trimmed.isEmpty { query["search"] = trimmed }
        if let cursor, !cursor.isEmpty { query["cursor"] = cursor }
        return try await client.get("inbox/messages", query: query)
    }

    public func fetchInboxCounts(sourceType: String) async throws -> InboxCounts {
        try await client.get("inbox/messages/counts", query: ["source_type": sourceType])
    }

    public func fetchInboxMessageDetail(messageId: Int) async throws -> InboxMessageDetail {
        try await client.get("inbox/messages/\(messageId)")
    }

    public func setInboxReadState(messageId: Int, read: Bool) async throws -> ReadStateResult {
        try await client.post("inbox/messages/\(messageId)/read", body: ReadStateRequest(read: read))
    }

    public func fetchInboxContractMatch(messageId: Int) async throws -> InboxContractMatch {
        try await client.get("inbox/messages/\(messageId)/contract-match")
    }

    public func convertInboxMessage(messageId: Int) async throws -> ConvertResult {
        try await client.post("inbox/messages/\(messageId)/convert")
    }

    public func submitInboxMessageToSms(messageId: Int) async throws -> SubmitToSmsResult {
        try await client.post("inbox/messages/\(messageId)/submit-to-sms")
    }

    public func archiveInboxMessage(messageId: Int) async throws -> ArchiveMessageResult {
        var request = client.makeRequest(method: "POST", path: "inbox/messages/\(messageId)/archive")
        // 归档接口同步跑 OCR + 模型，正常就可能 30–110s；默认 60s 会提前掐断。
        request.timeoutInterval = 180
        return try await client.execute(request)
    }

    public func fileInboxMessageToCase(messageId: Int) async throws -> FileToCaseResult {
        try await client.post("inbox/messages/\(messageId)/file-to-case")
    }

    public func syncInboxSources(days: Int) async throws -> InboxSyncResult {
        let request = client.makeRequest(
            method: "POST",
            path: "inbox/sources/sync-all",
            query: ["days": String(max(1, min(days, 365)))]
        )
        let envelope: InboxSyncEnvelope = try await client.execute(request)
        return InboxSyncResult(success: envelope.success ?? true, message: envelope.message ?? "")
    }

    public func fetchInboxAttachment(messageId: Int, partIndex: Int) async throws -> DownloadedFolderFile {
        let (data, http) = try await client.getRaw(
            "inbox/messages/\(messageId)/attachments/\(partIndex)/download"
        )
        return Self.downloadedFile(
            data: data,
            http: http,
            fallbackFilename: "attachment-\(partIndex)"
        )
    }

    public func fetchReturnedFilings(messageIds: [Int]) async throws -> [ReturnedFiling] {
        guard !messageIds.isEmpty else { return [] }
        let unique = Array(Set(messageIds.filter { $0 > 0 })).sorted()
        guard !unique.isEmpty else { return [] }
        let limit = min(max(unique.count, 1), 500)
        let response: ReturnedFilingList = try await client.get(
            "inbox/returned-filings",
            query: [
                "message_ids": unique.map(String.init).joined(separator: ","),
                "limit": String(limit),
            ]
        )
        return response.items
    }

    public func confirmReturnedFiling(filingId: Int, caseId: Int?, contractId: Int?) async throws -> ReturnedFiling {
        var body: ReturnedFilingConfirmRequest
        if let contractId, contractId > 0 {
            body = ReturnedFilingConfirmRequest(caseId: nil, contractId: contractId)
        } else if let caseId, caseId > 0 {
            body = ReturnedFilingConfirmRequest(caseId: caseId, contractId: nil)
        } else {
            throw FachuanAPIError.network("请选择目标案件或项目")
        }
        var request = client.makeRequest(
            method: "POST",
            path: "inbox/returned-filings/\(filingId)/confirm",
            body: try FachuanJSON.encoder().encode(body)
        )
        request.timeoutInterval = 120
        return try await client.execute(request)
    }

    // MARK: 收款 / 发票

    public func fetchPaymentIntakes(limit: Int) async throws -> [PaymentIntakeItem] {
        try await client.get("contracts/finance/intake/pending", query: ["limit": String(max(1, min(limit, 100)))])
    }

    public func fetchInvoiceIntakes(limit: Int) async throws -> [InvoiceIntakeItem] {
        try await client.get("contracts/finance/invoice-intake/pending", query: ["limit": String(max(1, min(limit, 50)))])
    }

    public func fetchPaymentIntakeCount() async throws -> Int {
        let response: MenuBarCountResponse = try await client.get("contracts/finance/intake/pending/count")
        return max(0, response.count)
    }

    public func fetchInvoiceIntakeCount() async throws -> Int {
        let response: MenuBarCountResponse = try await client.get("contracts/finance/invoice-intake/pending/count")
        return max(0, response.count)
    }

    public func syncPendingFinance(days: Int) async throws -> PendingSyncResult {
        let request = client.makeRequest(
            method: "POST",
            path: "contracts/finance/intake/sync-pending",
            query: ["days": String(max(1, min(days, 30)))]
        )
        var urlRequest = request
        urlRequest.timeoutInterval = 120
        return try await client.execute(urlRequest)
    }

    public func confirmPaymentIntake(intakeId: Int, contractId: Int?, note: String?) async throws -> IntakeActionResult {
        try await client.post(
            "contracts/finance/intake/\(intakeId)/confirm",
            body: PaymentConfirmRequest(contractId: contractId, note: note ?? "")
        )
    }

    public func ignorePaymentIntake(intakeId: Int, reason: String?) async throws -> IntakeActionResult {
        try await client.post(
            "contracts/finance/intake/\(intakeId)/ignore",
            body: ReasonRequest(reason: reason ?? "")
        )
    }

    public func confirmInvoiceIntake(
        intakeId: Int,
        contractId: Int?,
        paymentId: Int?,
        note: String?
    ) async throws -> IntakeActionResult {
        try await client.post(
            "contracts/finance/invoice-intake/\(intakeId)/confirm",
            body: InvoiceConfirmRequest(contractId: contractId, paymentId: paymentId, note: note ?? "")
        )
    }

    public func rejectInvoiceIntake(intakeId: Int, reason: String?) async throws -> IntakeActionResult {
        try await client.post(
            "contracts/finance/invoice-intake/\(intakeId)/reject",
            body: ReasonRequest(reason: reason ?? "")
        )
    }

    public func confirmRedOnly(intakeId: Int, note: String?) async throws -> IntakeActionResult {
        try await client.post(
            "contracts/finance/invoice-intake/\(intakeId)/confirm-red-only",
            body: NoteRequest(note: note ?? "")
        )
    }

    public func confirmRedReenact(
        intakeId: Int,
        newIntakeId: Int?,
        note: String?,
        amountOverride: Bool
    ) async throws -> IntakeActionResult {
        try await client.post(
            "contracts/finance/invoice-intake/\(intakeId)/confirm-red-reenact",
            body: RedReenactRequest(newIntakeId: newIntakeId, note: note ?? "", amountOverride: amountOverride)
        )
    }

    public func fetchSelectableContracts(search: String, limit: Int) async throws -> [SelectableContract] {
        try await client.get(
            "contracts/finance/intake/selectable-contracts",
            query: ["search": search, "limit": String(max(1, min(limit, 200)))]
        )
    }

    public func fetchInvoiceSelectableContracts(search: String, limit: Int) async throws -> [SelectableContract] {
        try await client.get(
            "contracts/finance/invoice-intake/selectable-contracts",
            query: ["search": search, "limit": String(max(1, min(limit, 100)))]
        )
    }

    public func fetchInvoiceIntakeDetail(intakeId: Int) async throws -> InvoiceIntakeItem {
        try await client.get("contracts/finance/invoice-intake/\(intakeId)")
    }

    public func fetchContractFolderFile(contractId: Int, subpath: String) async throws -> DownloadedFolderFile {
        guard contractId > 0, let trusted = DocumentKey.trustedSubpath(subpath), trusted == subpath else {
            throw FachuanAPIError.network("文件路径不可信，已阻止打开")
        }
        let (data, http) = try await client.getRaw(
            "contracts/\(contractId)/folder-file",
            query: ["subpath": trusted]
        )
        let fallback = trusted.split(separator: "/").last.map(String.init) ?? "invoice"
        return Self.downloadedFile(data: data, http: http, fallbackFilename: fallback)
    }

    public func copyInvoiceToClipboard(invoiceId: Int) async throws -> InvoiceCopyReceipt {
        try await client.post("contracts/finance/invoices/\(invoiceId)/copy-to-clipboard")
    }

    // MARK: Helpers

    static func sanitizedMultipartFilename(_ raw: String) -> String {
        let stripped = raw
            .replacingOccurrences(of: "\"", with: "_")
            .replacingOccurrences(of: "\r", with: "")
            .replacingOccurrences(of: "\n", with: "")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "\\", with: "_")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        return stripped.isEmpty ? "file" : stripped
    }

    static func sanitizedHeaderValue(_ raw: String) -> String {
        raw.replacingOccurrences(of: "\r", with: "").replacingOccurrences(of: "\n", with: "")
    }

    static func downloadedFile(data: Data, http: HTTPURLResponse, fallbackFilename: String) -> DownloadedFolderFile {
        let rawMime = http.value(forHTTPHeaderField: "Content-Type")?
            .split(separator: ";").first
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() } ?? "application/octet-stream"
        let filename = Self.filename(fromContentDisposition: http.value(forHTTPHeaderField: "Content-Disposition"))
            ?? fallbackFilename
        let ext = (filename as NSString).pathExtension.lowercased()
        let dangerousExts: Set<String> = ["html", "htm", "svg", "xhtml", "xml", "js", "mjs", "xsl", "xslt"]
        let isDangerous = dangerousExts.contains(ext) || rawMime.hasPrefix("text/html") || rawMime.contains("svg")
        return DownloadedFolderFile(
            data: data,
            filename: filename,
            mimeType: isDangerous ? "application/octet-stream" : rawMime,
            lastModified: http.value(forHTTPHeaderField: "Last-Modified"),
            isDangerousInline: isDangerous
        )
    }

    /// 解析 `Content-Disposition`：优先 RFC 5987 `filename*=UTF-8''...`，再回退 `filename="..."`。
    static func filename(fromContentDisposition header: String?) -> String? {
        guard let header, !header.isEmpty else { return nil }
        let parts = header.split(separator: ";").map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
        for part in parts where part.lowercased().hasPrefix("filename*=") {
            let raw = String(part.dropFirst("filename*=".count))
            let value = raw.contains("''") ? String(raw.split(separator: "'", maxSplits: 2, omittingEmptySubsequences: false).last ?? "") : raw
            if let decoded = value.removingPercentEncoding, !decoded.isEmpty { return decoded }
        }
        for part in parts where part.lowercased().hasPrefix("filename=") {
            var raw = String(part.dropFirst("filename=".count)).trimmingCharacters(in: .whitespacesAndNewlines)
            if raw.hasPrefix("\""), raw.hasSuffix("\""), raw.count >= 2 {
                raw = String(raw.dropFirst().dropLast())
            }
            let decoded = raw.removingPercentEncoding ?? raw
            if !decoded.isEmpty { return decoded }
        }
        return nil
    }
}

// MARK: - Request DTOs

private struct InboxSyncEnvelope: Decodable {
    let success: Bool?
    let message: String?
}

private struct CourtSmsCollectRequest: Encodable {
    let content: String
    let digits: String
}

private struct CourtSmsSubmitRequest: Encodable {
    let content: String
    let digits: String?
}

private struct AssignCaseRequest: Encodable {
    let caseId: Int
}

private struct ReadStateRequest: Encodable {
    let read: Bool
}

private struct ReturnedFilingConfirmRequest: Encodable {
    let caseId: Int?
    let contractId: Int?
}

private struct PaymentConfirmRequest: Encodable {
    let contractId: Int?
    let note: String
}

private struct InvoiceConfirmRequest: Encodable {
    let contractId: Int?
    let paymentId: Int?
    let note: String
}

private struct ReasonRequest: Encodable {
    let reason: String
}

private struct NoteRequest: Encodable {
    let note: String
}

private struct RedReenactRequest: Encodable {
    let newIntakeId: Int?
    let note: String
    let amountOverride: Bool
}
