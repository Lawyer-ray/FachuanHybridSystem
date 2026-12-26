import SwiftUI
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// 审计 R1：P1-4 路由（`/contracts/:id` → `/projects/:id`）、P2-1 错误详情 `retry_after_seconds`、
/// P3-3 查找索引步进、P1-9 FilePromise 直写（源码守卫）。
final class MacR1RoutesErrorFindTests: XCTestCase {
    // MARK: - P1-4 路由

    func testContractWebPathUsesProjectsRoute() {
        XCTAssertEqual(FachuanRoutes.contractWebPath(42), "/projects/42")
        XCTAssertEqual(FachuanRoutes.caseWebPath(7), "/cases/7")
    }

    func testScopeWebPathMapsContractToProjectsAndCaseToCases() {
        XCTAssertEqual(
            FachuanRoutes.scopeWebPath(for: SessionScope(kind: .contract, refId: 42, title: "采购合同")),
            "/projects/42"
        )
        XCTAssertEqual(
            FachuanRoutes.scopeWebPath(for: SessionScope(kind: .caseGroup, refId: 9, title: "一审")),
            "/cases/9"
        )
        XCTAssertNil(FachuanRoutes.scopeWebPath(for: .chat))
        XCTAssertNil(FachuanRoutes.scopeWebPath(for: SessionScope(kind: .contract, refId: nil)))
        XCTAssertNil(FachuanRoutes.scopeWebPath(for: SessionScope(kind: .contract, refId: 0)))
        XCTAssertNil(FachuanRoutes.scopeWebPath(for: nil))
    }

    @MainActor
    func testBotChatViewScopeWebPathReadsContractScopeAsProjects() {
        let conversation = BotConversationSlice(
            messages: [],
            isStreaming: false,
            onStop: {},
            onApprove: { _, _, _ in },
            onAnswer: { _, _, _ in }
        )
        let draft = ComposerDraft(key: DraftKey(account: .temporary, destination: .local(UUID()), scope: .chat))
        let input = BotComposerInput(
            owner: nil,
            isCurrent: { true },
            draft: draft,
            text: .constant(""),
            background: .constant(false),
            scopeConfirmed: true,
            memoryOnly: false,
            submitting: false,
            creating: false,
            localDrafts: [],
            recoverable: [],
            submit: { _ in },
            preview: { nil },
            confirm: { _ in },
            recover: { _ in },
            selectLocal: { _ in },
            quickPrompt: { _ in },
            addAttachments: { _ in },
            removeAttachment: { _ in },
            pickMention: { _ in false },
            removeMention: { _ in },
            removeQuote: {}
        )
        let contractScope = SessionScope(kind: .contract, refId: 42, title: "采购合同")
        let session = BotSessionSlice(
            sessions: [],
            currentSessionId: "s-1",
            selectedScope: contractScope,
            currentScope: contractScope,
            onSelectSession: { _ in },
            onDeleteSession: { _ in }
        )
        let view = BotChatView(config: BotChatConfiguration(session: session, conversation: conversation, input: input))
        XCTAssertEqual(view.scopeWebPath, "/projects/42")
    }

    func testUiActionTargetPathRoutesCopilotOpenContractToProjects() {
        XCTAssertEqual(
            CopilotStore.uiActionTargetPath(action: "ui_copilot_open", arguments: .object([
                "origin": .string("contract"), "refId": .int(44), "title": .string("采购合同"),
            ])),
            "/projects/44"
        )
        XCTAssertEqual(
            CopilotStore.uiActionTargetPath(action: "ui_copilot_open", arguments: .object([
                "origin": .string("case"), "refId": .int(812), "title": .string("示例案"),
            ])),
            "/cases/812"
        )
        XCTAssertNil(CopilotStore.uiActionTargetPath(action: "ui_copilot_open", arguments: .object([
            "origin": .string("contract"), "refId": .int(44),
        ])))
    }

    // MARK: - P2-1 错误详情

    func testErrorDetailTextPrefersRetryAfterSecondsWireKey() {
        XCTAssertEqual(
            FachuanErrorCopy.errorDetailText(detail: ["retry_after_seconds": .int(30)], code: "rate_limited"),
            "请等待 30 秒后重试"
        )
    }

    func testErrorDetailTextAcceptsLegacyAndCamelRetryKeys() {
        XCTAssertEqual(
            FachuanErrorCopy.errorDetailText(detail: ["retry_after": .int(15)], code: "rate_limited"),
            "请等待 15 秒后重试"
        )
        XCTAssertEqual(
            FachuanErrorCopy.errorDetailText(detail: ["retryAfterSeconds": .int(4)], code: "rate_limited"),
            "请等待 4 秒后重试"
        )
        XCTAssertEqual(
            FachuanErrorCopy.errorDetailText(detail: ["retry_after_seconds": .string("20")], code: "rate_limited"),
            "请等待 20 秒后重试"
        )
    }

    func testErrorDetailTextFallsBackToCodeWithoutNumericRetry() {
        XCTAssertEqual(
            FachuanErrorCopy.errorDetailText(detail: ["reason": .string("upstream_error")], code: "backend_unavailable"),
            "backend_unavailable"
        )
        XCTAssertEqual(
            FachuanErrorCopy.errorDetailText(detail: ["retry_after_seconds": .string("soon")], code: "rate_limited"),
            "rate_limited"
        )
        XCTAssertEqual(
            FachuanErrorCopy.errorDetailText(detail: ["retry_after_seconds": .int(0)], code: "rate_limited"),
            "rate_limited"
        )
    }

    func testErrorDetailTextReturnsNilForEmptyDetail() {
        XCTAssertNil(FachuanErrorCopy.errorDetailText(detail: nil, code: "rate_limited"))
        XCTAssertNil(FachuanErrorCopy.errorDetailText(detail: [:], code: "rate_limited"))
        XCTAssertNil(FachuanErrorCopy.errorDetailText(detail: ["reason": .string("x")], code: ""))
        XCTAssertNil(FachuanErrorCopy.errorDetailText(detail: ["reason": .string("x")], code: nil))
    }

    // MARK: - P3-3 查找索引步进

    func testSessionFindNavigationClampsAtBothEnds() {
        XCTAssertEqual(SessionFindNavigation.stepped(index: 0, delta: -1, count: 3), 0)
        XCTAssertEqual(SessionFindNavigation.stepped(index: 2, delta: 1, count: 3), 2)
        XCTAssertEqual(SessionFindNavigation.stepped(index: 1, delta: 1, count: 3), 2)
        XCTAssertEqual(SessionFindNavigation.stepped(index: 1, delta: -1, count: 3), 0)
        XCTAssertEqual(SessionFindNavigation.stepped(index: 5, delta: 1, count: 3), 2)
        XCTAssertEqual(SessionFindNavigation.stepped(index: 0, delta: 1, count: 0), 0)
        XCTAssertEqual(SessionFindNavigation.stepped(index: 0, delta: -1, count: 0), 0)
    }

    // MARK: - 源码守卫（键盘快捷键 / 非原子写）

    private var appleRoot: URL {
        URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent() // FachuanKitTests
            .deletingLastPathComponent() // Tests
            .deletingLastPathComponent() // FachuanKit
            .deletingLastPathComponent() // apple
    }

    func testSessionFindSheetBindsCommandGAndShiftCommandG() throws {
        let source = try String(
            contentsOf: appleRoot.appendingPathComponent("FachuanKit/Sources/FachuanKitUI/SessionFindSheet.swift"),
            encoding: .utf8
        )
        XCTAssertTrue(source.contains(".keyboardShortcut(\"g\", modifiers: .command)"))
        XCTAssertTrue(source.contains(".keyboardShortcut(\"g\", modifiers: [.command, .shift])"))
    }

    func testFilePromiseWritesDirectlyWithoutAtomicOption() throws {
        let source = try String(
            contentsOf: appleRoot.appendingPathComponent("FachuanKit/Sources/FachuanKitUI/FilePromiseDragSource.swift"),
            encoding: .utf8
        )
        XCTAssertFalse(source.contains("options: [.atomic]"), "AUDIT P1-9：FilePromise 落点不得用 .atomic 写临时文件")
        XCTAssertTrue(source.contains("try snapshot.data.write(to: url)"))
    }
}
