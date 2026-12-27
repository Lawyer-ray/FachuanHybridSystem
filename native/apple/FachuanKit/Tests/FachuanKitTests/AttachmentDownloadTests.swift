import Foundation
import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// AUDIT P2-5：历史消息附件可点下载/预览。
///
/// 钉住四层契约：
/// 1. `Transcript` 解析 `[已上传附件：name (attachment_id=…)]` 时同时保留 `attachment_id`
///    （`CopilotMessage.attachmentRefs`），同时保留旧 `attachmentNames` 兼容；
/// 2. `LiveCopilotAPI.downloadAttachment` 走 `GET /agent/sessions/{sid}/attachments/{aid}/download`
///    （Bearer、401 单飞刷新重放、`Content-Disposition` 文件名、路径标识白名单、404 抛错）；
/// 3. UI 接线：`MessageUserBubbleView` 读环境 `attachmentDownloadHandler`，`BotChatView` 只在
///    有回调 + 当前会话 ID 时注入；`CopilotScreen` 把 `store` 的凭据经 `LiveCopilotAPI` 传下去；
/// 4. 失败文案与危险格式不内联（`DownloadedFolderFile.isDangerousInline`）。
final class AttachmentDownloadTests: XCTestCase {
    override func tearDown() {
        NetMockURLProtocol.reset()
        super.tearDown()
    }

    private func makeAPI(store: NetMockTokenStore = NetMockTokenStore(access: "token-1")) -> LiveCopilotAPI {
        LiveCopilotAPI(
            baseURL: URL(string: "https://example.test/api/v1")!,
            tokenStore: store,
            session: NetMockURLProtocol.makeSession()
        )
    }

    // MARK: - 1. Transcript 解析保留 attachment_id

    func testUserBubbleParsesAttachmentIdIntoSentAttachmentRef() throws {
        let message = Transcript.userBubble(
            id: "u-1",
            content: "请分析\n\n[已上传附件：示例合同.pdf (attachment_id=att-1)]"
        )
        XCTAssertEqual(message.content, "请分析")
        XCTAssertEqual(message.attachmentNames, ["示例合同.pdf"])
        XCTAssertEqual(message.attachmentRefs, [SentAttachmentRef(attachmentId: "att-1", name: "示例合同.pdf")])
    }

    func testUserBubbleParsesMultipleAttachmentsInOrder() throws {
        let content = "请分析\n\n[已上传附件：材料.pdf (attachment_id=att-1)]\n[已上传附件：补充.docx (attachment_id=att-2)]"
        let message = Transcript.userBubble(id: "u-2", content: content)
        XCTAssertEqual(message.content, "请分析")
        XCTAssertEqual(message.attachmentNames, ["材料.pdf", "补充.docx"])
        XCTAssertEqual(message.attachmentRefs, [
            SentAttachmentRef(attachmentId: "att-1", name: "材料.pdf"),
            SentAttachmentRef(attachmentId: "att-2", name: "补充.docx"),
        ])
    }

    func testUserBubbleKeepsSentRefsAndAttachmentsSeparate() throws {
        let content = """
        [已引用文件：示例合同.docx (contract_id=8, subpath="1-一审/示例合同.docx")]
        [已引用目录：凭证 (case_id=99, subpath="凭证")]
        请核对
        [已上传附件：对账单.pdf (attachment_id=att-9)]
        """
        let message = Transcript.userBubble(id: "u-3", content: content)
        XCTAssertEqual(message.content, "请核对")
        XCTAssertEqual(message.refs.map(\.subpath), ["1-一审/示例合同.docx", "凭证"])
        XCTAssertEqual(message.attachmentRefs, [SentAttachmentRef(attachmentId: "att-9", name: "对账单.pdf")])
        XCTAssertEqual(message.attachmentNames, ["对账单.pdf"])
    }

    func testUserBubbleKeepsLegacyAttachmentLineWithoutIdUntouched() throws {
        // 旧历史/手工粘贴的行没有 attachment_id：不猜、不造 ref，保持原文与旧行为一致。
        let content = "请分析\n[已上传附件：旧材料.pdf]"
        let message = Transcript.userBubble(id: "u-4", content: content)
        XCTAssertTrue(message.attachmentRefs.isEmpty)
        XCTAssertTrue(message.attachmentNames.isEmpty)
        XCTAssertEqual(message.content, content)
    }

    func testHistoryToMessagesPropagatesAttachmentRefs() throws {
        let rows = [
            AgentHistoryMessage(
                messageId: 7,
                role: "user",
                content: "请分析\n\n[已上传附件：示例合同.pdf (attachment_id=att-1)]"
            ),
            AgentHistoryMessage(messageId: 8, role: "assistant", content: "好的"),
        ]
        let messages = Transcript.historyToMessages(rows)
        XCTAssertEqual(messages.count, 2)
        XCTAssertEqual(messages[0].attachmentRefs, [SentAttachmentRef(attachmentId: "att-1", name: "示例合同.pdf")])
        XCTAssertEqual(messages[0].attachmentNames, ["示例合同.pdf"])
        XCTAssertTrue(messages[1].attachmentRefs.isEmpty)
    }

    func testCopilotMessageDefaultAttachmentRefsIsEmptyAndEquatable() throws {
        let plain = CopilotMessage(role: .user, content: "无附件")
        XCTAssertTrue(plain.attachmentRefs.isEmpty)
        var withRef = plain
        withRef.attachmentRefs = [SentAttachmentRef(attachmentId: "att-1", name: "示例合同.pdf")]
        XCTAssertNotEqual(plain, withRef)
        XCTAssertEqual(withRef.attachmentNames, [], "只写 attachmentRefs 不自动改写旧 attachmentNames")
    }

    // MARK: - 2. LiveCopilotAPI.downloadAttachment

    func testDownloadAttachmentRequestsSessionScopedPathWithBearer() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return NetMockURLProtocol.Stub(
                statusCode: 200,
                headers: [
                    "Content-Type": "application/pdf",
                    "Content-Disposition": "attachment; filename=\"示例合同.pdf\"",
                ],
                chunks: [Data("%PDF-1.4".utf8)]
            )
        }

        let file = try await makeAPI().downloadAttachment(sessionId: "sid-1", attachmentId: "att-1")
        XCTAssertEqual(file.data, Data("%PDF-1.4".utf8))
        XCTAssertEqual(file.filename, "示例合同.pdf")
        XCTAssertEqual(file.mimeType, "application/pdf")
        XCTAssertFalse(file.isDangerousInline)

        let request = try XCTUnwrap(recorder.requests.first)
        XCTAssertEqual(request.method, "GET")
        XCTAssertEqual(request.url?.path, "/api/v1/agent/sessions/sid-1/attachments/att-1/download")
        XCTAssertEqual(request.headers["Authorization"], "Bearer token-1")
    }

    func testDownloadAttachmentParsesRFC5987ChineseFilename() async throws {
        NetMockURLProtocol.install { _ in
            NetMockURLProtocol.Stub(
                statusCode: 200,
                headers: [
                    "Content-Type": "application/octet-stream",
                    "Content-Disposition": "attachment; filename=\"fallback.pdf\"; filename*=UTF-8''%E7%A4%BA%E4%BE%8B%E5%90%88%E5%90%8C.pdf",
                ],
                chunks: [Data([0x01, 0x02])]
            )
        }
        let file = try await makeAPI().downloadAttachment(sessionId: "sid-1", attachmentId: "att-1")
        XCTAssertEqual(file.filename, "示例合同.pdf")
        XCTAssertEqual(file.data, Data([0x01, 0x02]))
    }

    func testDownloadAttachmentFallsBackToAttachmentIdWhenNoDisposition() async throws {
        NetMockURLProtocol.install { _ in
            NetMockURLProtocol.Stub(
                statusCode: 200,
                headers: ["Content-Type": "application/octet-stream"],
                chunks: [Data([0x03])]
            )
        }
        let file = try await makeAPI().downloadAttachment(sessionId: "sid-1", attachmentId: "att-42")
        XCTAssertEqual(file.filename, "attachment-att-42")
    }

    func testDownloadAttachment404ThrowsHTTPError() async throws {
        NetMockURLProtocol.install { _ in
            .json(#"{"detail":"文件不存在或已失效"}"#, status: 404)
        }
        do {
            _ = try await makeAPI().downloadAttachment(sessionId: "sid-1", attachmentId: "att-missing")
            XCTFail("expected http 404")
        } catch let error as FachuanAPIError {
            guard case .http(let status, _) = error else {
                return XCTFail("unexpected error: \(error)")
            }
            XCTAssertEqual(status, 404)
            XCTAssertEqual(
                AttachmentDownloadFailureText.message(for: error),
                "文件不存在或已失效"
            )
        }
    }

    func testDownloadAttachment401RefreshesThenReplaysOnce() async throws {
        let store = NetMockTokenStore(
            access: "expired",
            refreshResult: .success(TokenPair(access: "fresh", refresh: "fresh-refresh"))
        )
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            if request.value(forHTTPHeaderField: "Authorization") == "Bearer fresh" {
                return NetMockURLProtocol.Stub(
                    statusCode: 200,
                    headers: [
                        "Content-Type": "application/pdf",
                        "Content-Disposition": "attachment; filename=\"示例合同.pdf\"",
                    ],
                    chunks: [Data("%PDF".utf8)]
                )
            }
            return .json(#"{"detail":"expired"}"#, status: 401)
        }

        let file = try await makeAPI(store: store).downloadAttachment(sessionId: "sid-1", attachmentId: "att-1")
        XCTAssertEqual(file.data, Data("%PDF".utf8))
        let refreshCount = await store.refreshCount
        XCTAssertEqual(refreshCount, 1)
        XCTAssertEqual(recorder.requests.count, 2)
        XCTAssertEqual(recorder.requests.first?.headers["Authorization"], "Bearer expired")
        XCTAssertEqual(recorder.requests.last?.headers["Authorization"], "Bearer fresh")
        XCTAssertEqual(recorder.requests.last?.url?.path, "/api/v1/agent/sessions/sid-1/attachments/att-1/download")
    }

    func testDownloadAttachmentRejectsUnsafeIdentifiersWithoutIssuingRequest() async throws {
        let recorder = NetRequestRecorder()
        NetMockURLProtocol.install { request in
            recorder.record(request)
            return NetMockURLProtocol.Stub(statusCode: 200, headers: [:], chunks: [Data()])
        }
        let api = makeAPI()
        for (sessionId, attachmentId) in [
            ("", "att-1"),
            ("sid-1", ""),
            ("../other", "att-1"),
            ("sid-1", "att/../../x"),
            ("sid-1", "att?x=1"),
            ("sid-1", "att%2F1"),
            ("sid-1", "att 1"),
            (String(repeating: "a", count: 129), "att-1"),
        ] {
            do {
                _ = try await api.downloadAttachment(sessionId: sessionId, attachmentId: attachmentId)
                XCTFail("应拒绝不安全的标识：\(sessionId) / \(attachmentId)")
            } catch let error as FachuanAPIError {
                guard case .network = error else {
                    return XCTFail("unexpected error: \(error)")
                }
            }
        }
        XCTAssertTrue(recorder.requests.isEmpty, "非法标识必须在发请求前拒绝")
    }

    func testDownloadAttachmentMarksDangerousFormatsNonInlinable() async throws {
        NetMockURLProtocol.install { _ in
            NetMockURLProtocol.Stub(
                statusCode: 200,
                headers: [
                    "Content-Type": "text/html",
                    "Content-Disposition": "attachment; filename=\"页面.html\"",
                ],
                chunks: [Data("<script>alert(1)</script>".utf8)]
            )
        }
        let file = try await makeAPI().downloadAttachment(sessionId: "sid-1", attachmentId: "att-html")
        XCTAssertTrue(file.isDangerousInline)
        XCTAssertEqual(file.mimeType, "application/octet-stream")
    }

    func testLiveCopilotAPIConformsToOptionalSessionAttachmentDownloading() {
        let api: any CopilotAPI = makeAPI()
        XCTAssertNotNil(api as? any SessionAttachmentDownloading)
    }

    // MARK: - 3. 失败文案

    func testDownloadFailureTextPrefersServerMessageThenFallsBackByStatus() {
        XCTAssertEqual(
            AttachmentDownloadFailureText.message(for: FachuanAPIError.http(status: 400, body: #"{"message":"附件已删除"}"#)),
            "附件已删除"
        )
        XCTAssertEqual(
            AttachmentDownloadFailureText.message(for: FachuanAPIError.http(status: 404, body: "not json")),
            "文件不存在或已失效"
        )
        XCTAssertEqual(
            AttachmentDownloadFailureText.message(for: FachuanAPIError.http(status: 500, body: "")),
            "请求失败（HTTP 500）"
        )
        XCTAssertEqual(
            AttachmentDownloadFailureText.message(for: FachuanAPIError.unauthorized),
            "登录已过期，请重新登录"
        )
        XCTAssertEqual(
            AttachmentDownloadFailureText.message(for: CancellationError()),
            "已取消"
        )
    }

    // MARK: - 4. 环境注入与 BotChatView 可点条件

    @MainActor
    private func makeInput() -> BotComposerInput {
        let dummyDraft = ComposerDraft(key: DraftKey(account: .temporary, destination: .local(UUID()), scope: .chat))
        return BotComposerInput(
            owner: nil, isCurrent: { true }, draft: dummyDraft,
            text: .constant(""), background: .constant(false),
            scopeConfirmed: true, memoryOnly: false, submitting: false, creating: false,
            localDrafts: [], recoverable: [],
            submit: { _ in }, preview: { nil }, confirm: { _ in }, recover: { _ in },
            selectLocal: { _ in }, quickPrompt: { _ in },
            addAttachments: { _ in }, removeAttachment: { _ in },
            pickMention: { _ in false }, removeMention: { _ in }, removeQuote: {}
        )
    }

    @MainActor
    private func makeBotChatView(
        sessionId: String?,
        onDownloadAttachment: ((String, String) async throws -> DownloadedFolderFile)?
    ) -> BotChatView {
        let session = BotSessionSlice(
            sessions: [],
            currentSessionId: sessionId,
            onSelectSession: { _ in },
            onDeleteSession: { _ in }
        )
        let conversation = BotConversationSlice(
            messages: [],
            isStreaming: false,
            onStop: {},
            onApprove: { _, _, _ in },
            onAnswer: { _, _, _ in },
            onDownloadAttachment: onDownloadAttachment
        )
        return BotChatView(config: BotChatConfiguration(session: session, conversation: conversation, input: makeInput()))
    }

    @MainActor
    func testEnvironmentAttachmentDownloadHandlerDefaultsToNil() {
        XCTAssertNil(EnvironmentValues().attachmentDownloadHandler)
    }

    @MainActor
    func testBotChatViewInjectsDownloadHandlerOnlyWithSessionIdAndLoader() {
        let loader: (String, String) async throws -> DownloadedFolderFile = { _, _ in
            DownloadedFolderFile(data: Data([1]), filename: "示例合同.pdf", mimeType: "application/pdf")
        }
        let ready = makeBotChatView(sessionId: "sid-1", onDownloadAttachment: loader)
        XCTAssertNotNil(ready.attachmentDownloadHandlerValue, "有会话 ID 与下载回调时可点")

        let noSession = makeBotChatView(sessionId: nil, onDownloadAttachment: loader)
        XCTAssertNil(noSession.attachmentDownloadHandlerValue, "无当前会话时禁止点击，不把附件 ID 发到别的会话")

        let noLoader = makeBotChatView(sessionId: "sid-1", onDownloadAttachment: nil)
        XCTAssertNil(noLoader.attachmentDownloadHandlerValue, "未注入下载回调时保持静态只读 chip")
    }

    @MainActor
    func testBotChatViewHandlerPassesCurrentSessionIdAndAttachmentId() async {
        let recorder = DownloadCallRecorder()
        let loader: (String, String) async throws -> DownloadedFolderFile = { sessionId, attachmentId in
            await recorder.record(sessionId: sessionId, attachmentId: attachmentId)
            return DownloadedFolderFile(data: Data([9, 8]), filename: "示例合同.pdf", mimeType: "application/pdf")
        }
        let view = makeBotChatView(sessionId: "sid-1", onDownloadAttachment: loader)
        let handler = try? XCTUnwrap(view.attachmentDownloadHandlerValue)
        handler?.handle(SentAttachmentRef(attachmentId: "att-1", name: "示例合同.pdf"))
        // 等待异步下载任务跑完（记录本身是异步的）。
        for _ in 0..<50 {
            let calls = await recorder.calls
            if !calls.isEmpty { break }
            try? await Task.sleep(for: .milliseconds(10))
        }
        let calls = await recorder.calls
        XCTAssertEqual(calls.map(\.sessionId), ["sid-1"])
        XCTAssertEqual(calls.map(\.attachmentId), ["att-1"])
    }

    // MARK: - 5. 源码守卫：接线形状

    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    func testBubbleChipUsesEnvironmentHandlerWithAccessibleLabel() throws {
        let bubble = try source("FachuanKit/Sources/FachuanKitUI/MessageUserBubbleView.swift")
        XCTAssertTrue(bubble.contains("@Environment(\\.attachmentDownloadHandler)"))
        XCTAssertTrue(bubble.contains("attachmentDownloadHandler.handle(ref)"))
        XCTAssertTrue(bubble.contains("accessibilityLabel(\"下载并预览 \\(ref.name)\")"))
        XCTAssertTrue(bubble.contains("if message.attachmentRefs.isEmpty"))
    }

    func testBotChatViewInjectsEnvironmentAndPreviewsNativeFile() throws {
        let sheets = try source("FachuanKit/Sources/FachuanKitUI/BotChatView+Sheets.swift")
        XCTAssertTrue(sheets.contains(".environment(\\.attachmentDownloadHandler, attachmentDownloadHandlerValue)"))
        XCTAssertTrue(sheets.contains(".sheet(item: $previewAttachment)"))
        XCTAssertTrue(sheets.contains("resetAttachmentDownloadState()"), "切会话/切草稿必须清附件下载态")
        let export = try source("FachuanKit/Sources/FachuanKitUI/BotChatView+ExportAndAttachments.swift")
        XCTAssertTrue(export.contains("guard onDownloadAttachment != nil, let sessionId = currentSessionId"))
        XCTAssertTrue(export.contains("currentSessionId == epochSession"), "下载回包必须核对当前会话，迟到结果丢弃")
        XCTAssertTrue(export.contains("NativeFilePreviewView(file: item.file)"))
        XCTAssertFalse(export.contains("FachuanLog.record"), "附件下载路径不得把文件名/内容写日志")
    }

    func testCopilotScreenWiresDownloadThroughLiveCopilotAPIWithCurrentCredentials() throws {
        let screen = try source("Apps/Shared/CopilotScreen.swift")
        XCTAssertTrue(screen.contains("onDownloadAttachment: { sessionId, attachmentId in"))
        XCTAssertTrue(screen.contains("guard let apiURL = model.apiURL, let credentials = model.credentials else"))
        XCTAssertTrue(screen.contains("api.downloadAttachment(sessionId: sessionId, attachmentId: attachmentId)"))
        XCTAssertFalse(screen.contains("downloadAttachment(sessionId: store.currentSessionId"), "不得用 store 当前会话覆盖传入会话")
    }
}

private actor DownloadCallRecorder {
    struct Call: Sendable, Equatable {
        let sessionId: String
        let attachmentId: String
    }

    private(set) var calls: [Call] = []

    func record(sessionId: String, attachmentId: String) {
        calls.append(Call(sessionId: sessionId, attachmentId: attachmentId))
    }
}
