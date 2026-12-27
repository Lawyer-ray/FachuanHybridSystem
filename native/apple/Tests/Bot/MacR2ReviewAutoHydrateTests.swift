import Foundation
import XCTest
import FachuanKit

/// 2026-12-27 macOS R2 回归：R2-003 每会话三连 404（`/review`、`/synthesis/jobs`、`/synthesis`）。
///
/// 后端这三条 GET 对「该轮尚无结果」按契约返回 404（Web `useReviewActions` 明确写 404 是正常态），
/// 但 Web 只在**多栏**评审面板（`MultiAnswers` 内的 `ReviewPanel`）挂载时才回读；单栏对话
/// （`AnswerGroupView` 的 `!multiLane` 分支）根本不渲染评审面板、从不发这三条请求。
/// 原生旧 `syncReviewScope` 每次范围变化无条件回读，单栏会话每选/发一轮就产生 3 个必然 404。
/// 修复：只在「完整历史窗口 + 多栏（scope.agents.count > 1）」时自动回读；其余只加载 `/review/options`。
@MainActor
final class MacR2ReviewAutoHydrateTests: XCTestCase {
    private func scope(agents: [String]) -> ReviewScope {
        ReviewScope(
            sessionId: "s1",
            turn: ReviewTurn(1)!,
            userMessageId: 11,
            agents: agents
        )
    }

    // MARK: - 回读门槛纯函数

    func testSingleLaneScopeNeverAutoHydratesReviewOrSynthesis() {
        XCTAssertFalse(
            CopilotScreen.reviewAutoHydrateShouldFetch(scope: scope(agents: ["pi"]), windowComplete: true),
            "单栏对话没有评审/综合面板（对齐 Web AnswerGroupView !multiLane 分支），不得发三连回读"
        )
        XCTAssertFalse(
            CopilotScreen.reviewAutoHydrateShouldFetch(scope: scope(agents: ["pydantic-ai"]), windowComplete: true)
        )
    }

    func testIncompleteHistoryWindowNeverAutoHydratesEvenForMultiLane() {
        XCTAssertFalse(
            CopilotScreen.reviewAutoHydrateShouldFetch(scope: scope(agents: ["pi", "dsh"]), windowComplete: false),
            "分页未到顶时无权威轮次，scope 本就应阻断，不发请求"
        )
    }

    func testMultiLaneCompleteWindowAutoHydrates() {
        XCTAssertTrue(
            CopilotScreen.reviewAutoHydrateShouldFetch(scope: scope(agents: ["pi", "dsh"]), windowComplete: true),
            "多栏完整窗口沿用既有已落库评审/综合回读"
        )
        XCTAssertTrue(
            CopilotScreen.reviewAutoHydrateShouldFetch(
                scope: scope(agents: ["pi", "dsh", "claude-agent"]),
                windowComplete: true
            )
        )
    }

    func testNilScopeNeverAutoHydrates() {
        XCTAssertFalse(CopilotScreen.reviewAutoHydrateShouldFetch(scope: nil, windowComplete: true))
        XCTAssertFalse(CopilotScreen.reviewAutoHydrateShouldFetch(scope: nil, windowComplete: false))
    }

    // MARK: - 源码守卫：syncReviewScope 必须经过该门槛，且窗口完整性走 store 显式状态

    private static let appleRoot = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // Bot
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // native/apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    func testSyncReviewScopeGuardsAutoHydrateAndLoadsOnlyOptionsOtherwise() throws {
        let source = try source("Apps/Shared/CopilotScreen+CaseAndReview.swift")
        XCTAssertTrue(
            source.contains("guard Self.reviewAutoHydrateShouldFetch(scope: resolution.scope, windowComplete: resolvedKey.windowComplete) else {"),
            "syncReviewScope 必须在三连回读前经过 reviewAutoHydrateShouldFetch 门槛"
        )
        XCTAssertTrue(source.contains("await rm.loadOptions()"), "选项加载（200）仍保留，供面板打开后使用")

        // guard 之后才允许出现 loadReview/restore 的自动回读。
        let (_, afterGate) = try XCTUnwrap(
            source.range(of: "reviewAutoHydrateShouldFetch(scope: resolution.scope, windowComplete: resolvedKey.windowComplete)")
                .map { (source[..<$0.lowerBound], source[$0.upperBound...]) }
        )
        XCTAssertTrue(afterGate.contains("await rm.loadReview()"))
        XCTAssertTrue(afterGate.contains("await sm.restore()"))
    }

    func testReviewWindowCompletenessUsesStoreExplicitPagingState() throws {
        let source = try source("Apps/Shared/CopilotScreen+CaseAndReview.swift")
        XCTAssertTrue(
            source.contains("let windowComplete = store.isHistoryWindowComplete"),
            "评审窗口完整性必须走 store 显式分页状态（不再写死 resolvedMessages.count < 200）"
        )
        XCTAssertFalse(
            source.contains("store.noMoreHistory || resolvedMessages.count < 200"),
            "旧的条数判据在合并过滤后条数 < 200 时会把满页会话误判完整"
        )
    }
}
