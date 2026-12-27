import XCTest
@testable import FachuanKit

/// `LiveMenuBarDomainAPI` 契约测试：钉住后端路径、查询参数、snake_case 请求体与下载文件名解析。
final class MenuBarDomainAPITests: XCTestCase {
    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func makeAPI(
        store: NetMockTokenStore = NetMockTokenStore(access: "token-1")
    ) -> (LiveMenuBarDomainAPI, NetRequestRecorder) {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            switch (request.httpMethod ?? "", request.url?.path ?? "") {
            case ("GET", "/api/v1/automation/court-sms/collect/capability"):
                return .json(#"{"mode":"browser","plugins":false,"uses_browser":true}"#)
            case ("POST", "/api/v1/automation/court-sms/collect"):
                return .json(#"{"job_id":"job-9","mode":"api"}"#)
            case ("GET", "/api/v1/automation/court-sms/collect/job-9"):
                return .json(#"{"status":"done","mode":"api","message":"收到 1 条","imported":[{"sms_id":7,"case_number":"样例案号-1","court":"示例法院","subject":"判决书"}],"skipped":[],"failed":[],"updated_at":"2026-12-24T10:00:00Z"}"#)
            case ("POST", "/api/v1/automation/court-sms"):
                return .json(#"{"success":true,"data":{"id":12,"status":"pending","created_at":"2026-12-24T10:00:00Z","materials":null}}"#)
            case ("POST", "/api/v1/automation/court-sms/upload"):
                return .json(#"{"success":true,"data":{"id":13,"status":"pending","materials":{"saved":["a.pdf"],"skipped":[{"name":"b.exe","reason":"不支持"}]}}}"#)
            case ("GET", "/api/v1/automation/court-sms"):
                return .json(#"{"items":[{"id":7,"content":"短信","received_at":"2026-12-24T10:00:00Z","sms_type":"document_delivery","status":"pending_manual","case_name":null,"source_channel":"court_sms","sender":null,"error_message":null,"has_documents":true,"feishu_sent":false,"created_at":"2026-12-24T10:00:00Z"}],"count":1}"#)
            case ("GET", "/api/v1/automation/court-sms/7"):
                return .json(#"{"id":7,"content":"短信","received_at":"2026-12-24T10:00:00Z","download_links":[],"case_numbers":["样例案号-1"],"party_names":[],"status":"pending_manual","retry_count":0,"case":null,"documents":[{"id":1,"name":"判决书.pdf","source":"court","download_url":null}],"created_at":"2026-12-24T10:00:00Z","updated_at":"2026-12-24T10:00:00Z"}"#)
            case ("POST", "/api/v1/automation/court-sms/7/assign-case"):
                return .json(#"{"success":true,"data":{"id":7,"status":"matching","case":{"id":5,"name":"示例案"}}}"#)
            case ("POST", "/api/v1/automation/court-sms/7/retry"):
                return .json(#"{"success":true,"data":{"id":7,"status":"pending","created_at":null,"materials":null}}"#)
            case ("GET", "/api/v1/automation/court-sms/7/documents/0/download"):
                return NetMockURLProtocol.Stub(
                    statusCode: 200,
                    headers: [
                        "Content-Type": "application/pdf",
                        "Content-Disposition": "attachment; filename=\"a.pdf\"; filename*=UTF-8''%E5%88%A4%E5%86%B3%E4%B9%A6.pdf",
                    ],
                    chunks: [Data("%PDF".utf8)]
                )
            case ("GET", "/api/v1/cases/cases"):
                return .json(#"[{"id":5,"name":"示例案","status":"active","contract_id":2}]"#)

            case ("GET", "/api/v1/inbox/messages"):
                return .json(#"[{"id":21,"source_name":"邮箱","source_type":"imap","subject":"主题","sender":"a@example.com","recipient":"b@example.com","received_at":"2026-12-24T10:00:00Z","has_attachments":true,"attachment_count":1,"attachments":[{"filename":"a.pdf","original_filename":"原名.pdf","size":12,"content_type":"application/pdf","part_index":0}],"is_read":false,"converted_message_id":null}]"#)
            case ("GET", "/api/v1/inbox/messages/counts"):
                return .json(#"{"total":12,"unread":4}"#)
            case ("GET", "/api/v1/inbox/messages/21"):
                return .json(#"{"id":21,"source_name":"邮箱","source_type":"imap","subject":"主题","sender":"a@example.com","recipient":"b@example.com","received_at":"2026-12-24T10:00:00Z","has_attachments":true,"attachment_count":1,"attachments":[{"filename":"a.pdf","size":12,"content_type":"application/pdf","part_index":0}],"is_read":true,"read_at":"2026-12-24T10:00:00Z","body_text":"正文","body_html":"<p>正文</p>"}"#)
            case ("POST", "/api/v1/inbox/messages/21/read"):
                return .json(#"{"ok":true,"message_id":21,"is_read":true,"read_at":"2026-12-24T10:00:00Z"}"#)
            case ("GET", "/api/v1/inbox/messages/21/contract-match"):
                return .json(#"{"status":"confident","candidates":[{"contract_id":2,"contract_name":"示例项目","score":0.9,"reasons":["购买方一致"],"outstanding_amount":"1000","fee_mode":"FIXED","caveat":""}],"extracted_amounts":["50000"],"extracted_case_numbers":["样例案号-1"]}"#)
            case ("POST", "/api/v1/inbox/messages/21/convert"):
                return .json(#"{"ok":true,"message_id":21,"pack_id":77}"#)
            case ("POST", "/api/v1/inbox/messages/21/submit-to-sms"):
                return .json(#"{"success":true,"sms_id":55,"created":false,"attachment_count":2,"skipped":[{"name":"x.exe","reason":"不支持"}]}"#)
            case ("POST", "/api/v1/inbox/messages/21/archive"):
                return .json(#"{"success":true,"folder_name":"日期-事由","folder_path":"/tmp/日期-事由","files":["a.pdf"],"summary":"ok","created":true}"#)
            case ("POST", "/api/v1/inbox/messages/21/file-to-case"):
                return .json(#"{"success":true,"queued":true}"#)
            case ("POST", "/api/v1/inbox/sources/sync-all"):
                return .json(#"{"success":true,"message":"已提交 2 个同步任务"}"#)
            case ("GET", "/api/v1/inbox/messages/21/attachments/0/download"):
                return NetMockURLProtocol.Stub(
                    statusCode: 200,
                    headers: ["Content-Type": "application/pdf"],
                    chunks: [Data("%PDF".utf8)]
                )
            case ("GET", "/api/v1/inbox/returned-filings"):
                return .json(#"{"items":[{"id":8,"inbox_message_id":21,"status":"needs_confirm","status_label":"待确认","target_kind":"case","case_id":null,"contract_id":null,"case_name":"","matched_by":"","review_reason":"ambiguous_target","version_findings":[],"folder_path":"","files":[],"segments":[],"candidates":[{"target_kind":"case","case_id":5,"contract_id":null,"name":"示例案","reason":"案号命中","score":0.9}],"error":"","created_at":"2026-12-24T10:00:00Z"}]}"#)
            case ("POST", "/api/v1/inbox/returned-filings/8/confirm"):
                return .json(#"{"id":8,"inbox_message_id":21,"status":"filed","status_label":"已归位","target_kind":"case","case_id":5,"case_name":"示例案","matched_by":"manual","folder_path":"/tmp/示例案","files":["判决书.pdf"],"segments":[],"candidates":[],"created_at":"2026-12-24T10:00:00Z"}"#)

            case ("GET", "/api/v1/contracts/finance/intake/pending"):
                return .json(#"[{"id":3,"amount":"80000.00","received_at":"2026-12-24T10:00:00Z","payer_name":"付款人","on_behalf_of":"","display_payer":"付款人","status":"pending","status_label":"待确认","bank_remark":"二期代理费","suggested_contract_id":1,"suggested_contract_name":"示例项目","candidates":[],"excluded_hints":[],"inbox_message_id":11,"subject":"到账","sender":"财务"}]"#)
            case ("GET", "/api/v1/contracts/finance/invoice-intake/pending"):
                return .json(#"[{"id":4,"invoice_number":"样例发票号-1","total_amount":"50000.00","buyer_name":"购买方","project_code":"P1","remark":"备注","status":"pending","status_label":"待确认","suggested_contract_id":2,"suggested_contract_name":"示例项目二","payment_pick_note":"精确匹配","payment_options":[],"candidates":[],"excluded_hints":[],"inbox_message_id":12,"subject":"发票","sender":"财务","original_filename":"原始.pdf","is_red":false,"red_against_number":""}]"#)
            case ("GET", "/api/v1/contracts/finance/intake/pending/count"):
                return .json(#"{"count":2}"#)
            case ("GET", "/api/v1/contracts/finance/invoice-intake/pending/count"):
                return .json(#"{"count":3}"#)
            case ("POST", "/api/v1/contracts/finance/intake/sync-pending"):
                return .json(#"{"days":1,"payment_created":2,"invoice_created":3,"sources_submitted":4}"#)
            case ("POST", "/api/v1/contracts/finance/intake/3/confirm"):
                return .json(#"{"success":true,"message":"已确认并写入收款记录","intake_id":3,"status":"confirmed","payment_id":9}"#)
            case ("POST", "/api/v1/contracts/finance/intake/3/ignore"):
                return .json(#"{"success":true,"message":"已标记为不需记账","intake_id":3,"status":"ignored"}"#)
            case ("POST", "/api/v1/contracts/finance/invoice-intake/4/confirm"):
                return .json(#"{"success":true,"message":"发票已绑定到项目","intake_id":4,"status":"confirmed","invoice_id":88,"invoice_display_filename":"发票（示例项目）_20261224开具.pdf"}"#)
            case ("POST", "/api/v1/contracts/finance/invoice-intake/4/reject"):
                return .json(#"{"success":true,"message":"已标记为无关发票","intake_id":4,"status":"rejected"}"#)
            case ("POST", "/api/v1/contracts/finance/invoice-intake/4/confirm-red-only"):
                return .json(#"{"success":true,"message":"已冲红（未重开）","intake_id":4,"status":"confirmed","invoice_id":89}"#)
            case ("POST", "/api/v1/contracts/finance/invoice-intake/4/confirm-red-reenact"):
                return .json(#"{"success":true,"message":"已冲红并确认重开","intake_id":4,"status":"confirmed","invoice_id":90}"#)
            case ("GET", "/api/v1/contracts/finance/intake/selectable-contracts"):
                return .json(#"[{"id":1,"name":"示例项目","fee_mode":"FIXED","fixed_amount":"100000","paid_total":"20000","outstanding_amount":"80000","expires_note":""}]"#)
            case ("GET", "/api/v1/contracts/finance/invoice-intake/selectable-contracts"):
                return .json(#"[{"id":2,"name":"示例项目二","fee_mode":"CUSTOM","expires_note":""}]"#)
            case ("POST", "/api/v1/contracts/finance/invoices/88/copy-to-clipboard"):
                return .json(#"{"success":true,"copied":1,"reason":null}"#)
            case ("GET", "/api/v1/contracts/finance/invoice-intake/4"):
                return .json(#"{"id":4,"invoice_number":"样例发票号-1","total_amount":"50000.00","buyer_name":"购买方","project_code":"P1","remark":"备注","status":"confirmed","status_label":"已确认","suggested_contract_id":2,"suggested_contract_name":"示例项目二","confirmed_contract_id":2,"confirmed_contract_name":"示例项目二","invoice_id":88,"invoice_display_filename":"发票（示例项目）_20261224开具.pdf","invoice_folder_subpath":"3-发票/发票（示例项目）_20261224开具.pdf","candidates":[],"excluded_hints":[],"inbox_message_id":12,"subject":"发票","sender":"财务","original_filename":"原始.pdf","is_red":false,"red_against_number":""}"#)
            case ("GET", "/api/v1/contracts/2/folder-file"):
                return NetMockURLProtocol.Stub(
                    statusCode: 200,
                    headers: [
                        "Content-Type": "application/pdf",
                        "Content-Disposition": "attachment; filename*=UTF-8''%E5%8F%91%E7%A5%A8%EF%BC%88%E7%A4%BA%E4%BE%8B%E9%A1%B9%E7%9B%AE%EF%BC%89_20261224%E5%BC%80%E5%85%B7.pdf",
                    ],
                    chunks: [Data("%PDF".utf8)]
                )
            default:
                return .json("{}", status: 404)
            }
        }
        let api = LiveMenuBarDomainAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: store,
            session: NetMockURLProtocol.makeSession()
        )
        return (api, recorder)
    }

    private func queryItems(_ request: NetRecordedRequest) -> [String: String] {
        guard let url = request.url,
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else { return [:] }
        var out: [String: String] = [:]
        for item in components.queryItems ?? [] { out[item.name] = item.value ?? "" }
        return out
    }

    private func jsonBody(_ request: NetRecordedRequest) throws -> [String: Any] {
        try XCTUnwrap(JSONSerialization.jsonObject(with: XCTUnwrap(request.body)) as? [String: Any])
    }

    // MARK: Court SMS

    func testCourtSmsRequestsAndDecoding() async throws {
        let (api, recorder) = makeAPI()

        let capability = try await api.fetchCourtSmsCapability()
        XCTAssertEqual(capability.mode, "browser")
        XCTAssertTrue(capability.requiresDigits)

        let started = try await api.startCourtSmsCollect(content: "送达短信", digits: "8392")
        XCTAssertEqual(started.jobId, "job-9")
        let status = try await api.fetchCourtSmsCollectStatus(jobId: "job-9")
        XCTAssertEqual(status.status, "done")
        XCTAssertEqual(status.imported.first?.smsId, 7)

        let submitted = try await api.submitCourtSms(content: "集约送达", digits: "83 92")
        XCTAssertEqual(submitted.data?.id, 12)
        let submittedBody = try jsonBody(recorder.requests[3])
        XCTAssertEqual(submittedBody["content"] as? String, "集约送达")
        XCTAssertEqual(submittedBody["digits"] as? String, "8392")

        let page = try await api.fetchCourtSmsList(page: 2, pageSize: 20)
        XCTAssertEqual(page.count, 1)
        XCTAssertEqual(page.items.first?.status, "pending_manual")
        let listRequest = recorder.requests[4]
        XCTAssertEqual(queryItems(listRequest), ["page": "2", "page_size": "20"])

        let count = try await api.fetchCourtSmsPendingManualCount()
        XCTAssertEqual(count, 1)
        XCTAssertEqual(queryItems(recorder.requests[5]), ["status": "pending_manual", "page": "1", "page_size": "1"])

        let detail = try await api.fetchCourtSmsDetail(smsId: 7)
        XCTAssertEqual(detail.documents.first?.name, "判决书.pdf")
        let assigned = try await api.assignCourtSmsCase(smsId: 7, caseId: 5)
        XCTAssertTrue(assigned.success)
        let assignBody = try jsonBody(recorder.requests[7])
        XCTAssertEqual(assignBody["case_id"] as? Int, 5)
        let retried = try await api.retryCourtSms(smsId: 7)
        XCTAssertEqual(retried.data?.id, 7)

        let cases = try await api.fetchCourtSmsCaseOptions()
        XCTAssertEqual(cases.first?.caseId, 5)
        XCTAssertEqual(queryItems(recorder.requests[9]), ["slim": "true", "limit": "200"])

        let file = try await api.fetchCourtSmsDocument(smsId: 7, refIndex: 0)
        XCTAssertEqual(file.filename, "判决书.pdf")
        XCTAssertEqual(file.mimeType, "application/pdf")
        XCTAssertEqual(file.data, Data("%PDF".utf8))
        XCTAssertEqual(recorder.requests.last?.headers["Authorization"], "Bearer token-1")
    }

    func testCourtSmsUploadMultipartIncludesFilesAndNote() async throws {
        let (api, recorder) = makeAPI()
        let files = [
            OutgoingAttachment(filename: "a.pdf", mime: "application/pdf", data: Data("%PDF".utf8)),
            OutgoingAttachment(filename: "b.png", mime: "image/png", data: Data([1, 2])),
        ]
        let response = try await api.uploadCourtSmsMaterials(files: files, note: "客户微信转来的判决书")
        XCTAssertEqual(response.data?.id, 13)
        XCTAssertEqual(response.data?.materials?.saved, ["a.pdf"])
        XCTAssertEqual(response.data?.materials?.skipped.first?.name, "b.exe")

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "POST")
        XCTAssertEqual(request.url?.path, "/api/v1/automation/court-sms/upload")
        let contentType = try XCTUnwrap(request.headers["Content-Type"])
        XCTAssertTrue(contentType.hasPrefix("multipart/form-data; boundary="))
        let bodyText = String(decoding: try XCTUnwrap(request.body), as: UTF8.self)
        XCTAssertTrue(bodyText.contains("name=\"files\"; filename=\"a.pdf\""))
        XCTAssertTrue(bodyText.contains("Content-Type: image/png"))
        XCTAssertTrue(bodyText.contains("name=\"content\"\r\n\r\n客户微信转来的判决书"))
    }

    func testCourtSmsSubmitOmitsEmptyDigits() async throws {
        let (api, recorder) = makeAPI()
        _ = try await api.submitCourtSms(content: "集约送达", digits: "")
        let body = try jsonBody(try XCTUnwrap(recorder.requests.first))
        XCTAssertNil(body["digits"])

        _ = try await api.submitCourtSms(content: "集约送达", digits: nil)
        let second = try jsonBody(recorder.requests[1])
        XCTAssertNil(second["digits"])
    }

    // MARK: Inbox

    func testInboxListCountsDetailReadAndActions() async throws {
        let (api, recorder) = makeAPI()

        let rows = try await api.fetchInboxMessages(
            sourceType: "court,imap", unreadOnly: true, search: "判决", limit: 40, cursor: nil
        )
        XCTAssertEqual(rows.first?.id, 21)
        XCTAssertEqual(rows.first?.attachments.first?.displayName, "原名.pdf")
        XCTAssertEqual(queryItems(recorder.requests[0]), [
            "source_type": "court,imap", "unread_only": "true", "search": "判决", "limit": "40", "slim": "true"
        ])

        let counts = try await api.fetchInboxCounts(sourceType: "court,imap")
        XCTAssertEqual(counts, InboxCounts(total: 12, unread: 4))
        XCTAssertEqual(queryItems(recorder.requests[1]), ["source_type": "court,imap"])

        let detail = try await api.fetchInboxMessageDetail(messageId: 21)
        XCTAssertEqual(detail.bodyText, "正文")

        let read = try await api.setInboxReadState(messageId: 21, read: true)
        XCTAssertTrue(read.isRead)
        let readBody = try jsonBody(recorder.requests[3])
        XCTAssertEqual(readBody["read"] as? Bool, true)

        let match = try await api.fetchInboxContractMatch(messageId: 21)
        XCTAssertEqual(match.candidates.first?.contractId, 2)
        XCTAssertEqual(match.extractedAmounts, ["50000"])

        let converted = try await api.convertInboxMessage(messageId: 21)
        XCTAssertEqual(converted.packId, 77)

        let sms = try await api.submitInboxMessageToSms(messageId: 21)
        XCTAssertEqual(sms.smsId, 55)
        XCTAssertFalse(sms.created)
        XCTAssertEqual(sms.skipped.first?.name, "x.exe")

        let archived = try await api.archiveInboxMessage(messageId: 21)
        XCTAssertEqual(archived.folderPath, "/tmp/日期-事由")
        XCTAssertTrue(archived.created)

        let filed = try await api.fileInboxMessageToCase(messageId: 21)
        XCTAssertTrue(filed.queued)

        let synced = try await api.syncInboxSources(days: 3)
        XCTAssertTrue(synced.success)
        XCTAssertEqual(synced.message, "已提交 2 个同步任务")
        XCTAssertEqual(queryItems(recorder.requests[9]), ["days": "3"])

        let attachment = try await api.fetchInboxAttachment(messageId: 21, partIndex: 0)
        XCTAssertEqual(attachment.filename, "attachment-0")
        XCTAssertEqual(attachment.data, Data("%PDF".utf8))

        let filings = try await api.fetchReturnedFilings(messageIds: [21, 21, 0])
        XCTAssertEqual(filings.count, 1)
        XCTAssertEqual(queryItems(recorder.requests[11]), ["message_ids": "21", "limit": "1"])

        let confirmed = try await api.confirmReturnedFiling(filingId: 8, caseId: 5, contractId: nil)
        XCTAssertEqual(confirmed.status, "filed")
        let confirmBody = try jsonBody(recorder.requests[12])
        XCTAssertEqual(confirmBody["case_id"] as? Int, 5)
        XCTAssertNil(confirmBody["contract_id"])
    }

    func testReturnedFilingConfirmationRejectsEmptyTargetAndNeverSendsBoth() async throws {
        let (api, recorder) = makeAPI()
        do {
            _ = try await api.confirmReturnedFiling(filingId: 8, caseId: nil, contractId: nil)
            XCTFail("expected error")
        } catch {
            XCTAssertTrue(error is FachuanAPIError)
        }
        XCTAssertTrue(recorder.requests.isEmpty)

        _ = try await api.confirmReturnedFiling(filingId: 8, caseId: 5, contractId: 9)
        let body = try jsonBody(try XCTUnwrap(recorder.requests.first))
        XCTAssertEqual(body["contract_id"] as? Int, 9)
        XCTAssertNil(body["case_id"])
    }

    // MARK: Finance

    func testFinanceRequestsAndBodyShapes() async throws {
        let (api, recorder) = makeAPI()

        let payments = try await api.fetchPaymentIntakes(limit: 20)
        XCTAssertEqual(payments.first?.id, 3)
        XCTAssertEqual(queryItems(recorder.requests[0]), ["limit": "20"])

        let invoices = try await api.fetchInvoiceIntakes(limit: 20)
        XCTAssertEqual(invoices.first?.id, 4)
        XCTAssertEqual(queryItems(recorder.requests[1]), ["limit": "20"])

        let paymentCount = try await api.fetchPaymentIntakeCount()
        let invoiceCount = try await api.fetchInvoiceIntakeCount()
        XCTAssertEqual(paymentCount, 2)
        XCTAssertEqual(invoiceCount, 3)

        let sync = try await api.syncPendingFinance(days: 1)
        XCTAssertEqual(sync, PendingSyncResult(days: 1, paymentCreated: 2, invoiceCreated: 3, sourcesSubmitted: 4))
        XCTAssertEqual(queryItems(recorder.requests[4]), ["days": "1"])

        let confirmPayment = try await api.confirmPaymentIntake(intakeId: 3, contractId: 9, note: "核对无误")
        XCTAssertEqual(confirmPayment.paymentId, 9)
        let confirmPaymentBody = try jsonBody(recorder.requests[5])
        XCTAssertEqual(confirmPaymentBody["contract_id"] as? Int, 9)
        XCTAssertEqual(confirmPaymentBody["note"] as? String, "核对无误")

        _ = try await api.ignorePaymentIntake(intakeId: 3, reason: "往来款")
        let ignoreBody = try jsonBody(recorder.requests[6])
        XCTAssertEqual(ignoreBody["reason"] as? String, "往来款")

        let confirmInvoice = try await api.confirmInvoiceIntake(intakeId: 4, contractId: 2, paymentId: 7, note: "")
        XCTAssertEqual(confirmInvoice.invoiceDisplayFilename, "发票（示例项目）_20261224开具.pdf")
        let confirmInvoiceBody = try jsonBody(recorder.requests[7])
        XCTAssertEqual(confirmInvoiceBody["contract_id"] as? Int, 2)
        XCTAssertEqual(confirmInvoiceBody["payment_id"] as? Int, 7)

        _ = try await api.rejectInvoiceIntake(intakeId: 4, reason: "")
        _ = try await api.confirmRedOnly(intakeId: 4, note: "仅冲红")
        let redOnlyBody = try jsonBody(recorder.requests[9])
        XCTAssertEqual(redOnlyBody["note"] as? String, "仅冲红")

        _ = try await api.confirmRedReenact(intakeId: 4, newIntakeId: 5, note: "", amountOverride: true)
        let reenactBody = try jsonBody(recorder.requests[10])
        XCTAssertEqual(reenactBody["new_intake_id"] as? Int, 5)
        XCTAssertEqual(reenactBody["amount_override"] as? Bool, true)

        let paymentSelectable = try await api.fetchSelectableContracts(search: "示例", limit: 50)
        XCTAssertEqual(paymentSelectable.first?.outstandingAmount, "80000")
        XCTAssertEqual(queryItems(recorder.requests[11]), ["search": "示例", "limit": "50"])

        let invoiceSelectable = try await api.fetchInvoiceSelectableContracts(search: "示例", limit: 50)
        XCTAssertEqual(invoiceSelectable.first?.id, 2)

        let copy = try await api.copyInvoiceToClipboard(invoiceId: 88)
        XCTAssertEqual(copy.copied, 1)
        XCTAssertEqual(recorder.requests.last?.url?.path, "/api/v1/contracts/finance/invoices/88/copy-to-clipboard")
    }

    func testInvoiceCopyLocalDownloadChainUsesBearerAndFolderFile() async throws {
        let (api, recorder) = makeAPI()
        let detail = try await api.fetchInvoiceIntakeDetail(intakeId: 4)
        XCTAssertEqual(detail.confirmedContractId, 2)
        XCTAssertEqual(detail.invoiceFolderSubpath, "3-发票/发票（示例项目）_20261224开具.pdf")
        XCTAssertEqual(detail.invoiceDisplayFilename, "发票（示例项目）_20261224开具.pdf")

        let file = try await api.fetchContractFolderFile(
            contractId: 2,
            subpath: "3-发票/发票（示例项目）_20261224开具.pdf"
        )
        XCTAssertEqual(file.mimeType, "application/pdf")
        XCTAssertEqual(file.filename, "发票（示例项目）_20261224开具.pdf")
        XCTAssertEqual(file.data, Data("%PDF".utf8))

        let folderRequest = try XCTUnwrap(recorder.requests.last)
        XCTAssertEqual(folderRequest.method, "GET")
        XCTAssertEqual(folderRequest.url?.path, "/api/v1/contracts/2/folder-file")
        XCTAssertEqual(queryItems(folderRequest)["subpath"], "3-发票/发票（示例项目）_20261224开具.pdf")
        XCTAssertEqual(folderRequest.headers["Authorization"], "Bearer token-1", "下载必须走 Bearer，不把 JWT 放 query")
        XCTAssertNil(queryItems(folderRequest)["token"])
    }

    func testContractFolderFileRejectsUntrustedSubpathWithoutNetwork() async throws {
        let (api, recorder) = makeAPI()
        do {
            _ = try await api.fetchContractFolderFile(contractId: 2, subpath: "../secret.pdf")
            XCTFail("越界 subpath 必须拒绝")
        } catch {
            XCTAssertTrue(error is FachuanAPIError)
        }
        do {
            _ = try await api.fetchContractFolderFile(contractId: 0, subpath: "3-发票/a.pdf")
            XCTFail("非法 contractId 必须拒绝")
        } catch {
            XCTAssertTrue(error is FachuanAPIError)
        }
        XCTAssertTrue(recorder.requests.isEmpty, "不可信路径不得发网络请求")
    }

    func testEveryRequestCarriesBearerToken() async throws {
        let (api, recorder) = makeAPI()
        _ = try await api.fetchCourtSmsCapability()
        _ = try await api.fetchInboxCounts(sourceType: "court,imap")
        _ = try await api.fetchPaymentIntakeCount()
        XCTAssertEqual(recorder.requests.count, 3)
        for request in recorder.requests {
            XCTAssertEqual(request.headers["Authorization"], "Bearer token-1")
        }
    }

    // MARK: Helpers

    func testContentDispositionFilenamePrefersRFC5987AndFallsBack() {
        XCTAssertEqual(
            LiveMenuBarDomainAPI.filename(fromContentDisposition: "attachment; filename=\"a.pdf\"; filename*=UTF-8''%E5%88%A4%E5%86%B3%E4%B9%A6.pdf"),
            "判决书.pdf"
        )
        XCTAssertEqual(
            LiveMenuBarDomainAPI.filename(fromContentDisposition: "attachment; filename=\"fallback.pdf\""),
            "fallback.pdf"
        )
        XCTAssertNil(LiveMenuBarDomainAPI.filename(fromContentDisposition: nil))
        XCTAssertEqual(LiveMenuBarDomainAPI.sanitizedMultipartFilename("a\nb\"c.pdf"), "ab_c.pdf")
    }
}
