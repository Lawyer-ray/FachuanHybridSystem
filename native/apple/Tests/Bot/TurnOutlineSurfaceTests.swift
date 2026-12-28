import SwiftUI
import XCTest
import FachuanKit
@testable import FachuanKitUI

/// 原生 UI 表面护栏：轮次大纲入口 / 列表、速度尾注的数据选择与源码契约。
/// 纯渲染行为（popover 弹出、滚动定位）需真机点按复核；这里锁可机检的接线与数据口径。
@MainActor
final class TurnOutlineSurfaceTests: XCTestCase {
    // MARK: - 数据源：TurnOutline 与宿主接线

    func testOutlineSurfaceUsesPromptIDAsJumpAnchorWithWebVisibilityGate() throws {
        let source = try source("FachuanKit/Sources/FachuanKitUI/BotChatView+MessageStream.swift")
        XCTAssertTrue(source.contains("TurnOutline.build(from: messages)"))
        XCTAssertTrue(source.contains("TurnOutlineOverlayHost("), "入口由滚动跟踪器驱动（上翻 >60pt 且 ≥4 轮才显示，对齐 Web）")
        XCTAssertTrue(source.contains("fallbackPromptId: messages.last(where: { $0.role == .user })?.id"))
        XCTAssertTrue(source.contains("pendingJumpMessageID = promptId"), "点击只走现有跳转路径，不动 store")
        XCTAssertTrue(source.contains("TurnOutlineScrollGeometryObserver(tracker: outlineTracker)"))
        XCTAssertTrue(source.contains("TurnOutlinePromptAnchor(promptId: group.id, tracker: outlineTracker)"))
        let footer = try self.source("FachuanKit/Sources/FachuanKitUI/ComposerToolbarControls.swift")
        XCTAssertTrue(footer.contains("TurnStatsFooterView("), "TurnStats 归位到 Composer footer 右侧")
        XCTAssertFalse(source.contains("if outlineTurns.count >= 2"), "不再固定 ≥2 轮显示")
    }

    func testOutlineHostSourceUsesWebThresholdsAndActiveSelection() throws {
        let source = try source("FachuanKit/Sources/FachuanKitUI/TurnOutlineView.swift")
        XCTAssertTrue(source.contains("TurnOutlineVisibility.shouldShow("))
        XCTAssertTrue(source.contains("TurnOutlineActiveSelection.resolve("))
        XCTAssertTrue(source.contains("TurnOutlineOverlayButton(\n                    turns: turns,\n                    activePromptId: published.activePromptId"))
        XCTAssertTrue(source.contains("tracker.onStateChange = nil"), "onDisappear 清回调")
    }

    func testMultiAnswerViewMountsLaneUsageChipWithDefaultNilLedger() throws {
        let multi = try source("FachuanKit/Sources/FachuanKitUI/MultiAnswerView.swift")
        XCTAssertTrue(multi.contains("ledger: TurnStatsLedger? = nil"), "旧 init 兼容默认 nil")
        XCTAssertTrue(multi.contains("LaneUsageChipView("))
        XCTAssertTrue(multi.contains("ledger.laneStats(forBubbleID: bubbleID, lane: column.agentKind)"))
        let stream = try source("FachuanKit/Sources/FachuanKitUI/BotChatView+MessageStream.swift")
        XCTAssertTrue(stream.contains("ledger: .shared"), "生产把共享账本传进多答栏头")
    }

    func testOutlineListRendersTurnNumberPreviewAndClockFromPureModel() throws {
        let source = try source("FachuanKit/Sources/FachuanKitUI/TurnOutlineView.swift")
        XCTAssertTrue(source.contains("TurnOutline.clockText(for: turn.at)"))
        XCTAssertTrue(source.contains("第 \\(turn.turn) 轮"))
        XCTAssertTrue(source.contains("（无内容）"), "空预览占位与 Web TurnRail 一致")
        XCTAssertTrue(source.contains("ReviewSynthesisAgentLabel.label(for: $0)"), "agents tooltip 走统一 agentLabel")
        XCTAssertTrue(source.contains("static let scrollAfter = 12"), "长会话才内部滚动（对齐 Web SCROLL_AFTER）")
    }

    // MARK: - 速度尾注：流式/收尾两态与缺数据隐藏

    func testStatsFooterUsesQuarterSecondTimelineOnlyWhileStreaming() throws {
        let source = try source("FachuanKit/Sources/FachuanKitUI/TurnOutlineView.swift")
        XCTAssertTrue(source.contains("TimelineView(.periodic(from: .now, by: 0.25))"))
        XCTAssertTrue(source.contains("TurnStatsFormatting.streamingText(for: stats, now: context.date)"))
        XCTAssertTrue(source.contains("TurnStatsFormatting.completedText(for: stats)"))
    }

    func testFooterSelectsStreamingAndCompletedStatsByBubble() {
        let ledger = TurnStatsLedger()
        let start = Date(timeIntervalSince1970: 1_000)
        let turnID = UUID()
        // Bot 测试目标只能看到 FachuanKit 的 public API（DraftKey 构造是 internal）：
        // 走气泡 id 映射即可验证两态选择；草稿键兜底分支由 FachuanKitTests 的 ledger 用例覆盖。
        ledger.register(turnID: turnID, userID: "u1", bubbleIDs: ["b1"], draftKey: nil)
        ledger.recordDelta(turnID: turnID, chunks: ["你好"], at: start)

        let streamingMessages = [
            CopilotMessage(id: "u1", role: .user, content: "问"),
            CopilotMessage(id: "b1", role: .assistant, content: "你好", streaming: true),
        ]
        XCTAssertNotNil(ledger.stats(forBubbleID: "b1")?.firstDeltaAt)
        XCTAssertNotNil(TurnStatsFooterView.statsForDisplay(
            isStreaming: true, messages: streamingMessages, draftKey: nil, ledger: ledger
        ))
        XCTAssertNil(TurnStatsFooterView.statsForDisplay(
            isStreaming: true, messages: [CopilotMessage(id: "u1", role: .user, content: "问")],
            draftKey: nil, ledger: ledger
        ), "没有轮次账时不展示零值")

        // 收尾前：没有 doneAt → 结束后态不展示。
        XCTAssertNil(TurnStatsFooterView.statsForDisplay(
            isStreaming: false, messages: streamingMessages, draftKey: nil, ledger: ledger
        ))
        ledger.recordDone(turnID: turnID, at: start.addingTimeInterval(2))
        let done = TurnStatsFooterView.statsForDisplay(
            isStreaming: false,
            messages: [
                CopilotMessage(id: "u1", role: .user, content: "问"),
                CopilotMessage(id: "b1", role: .assistant, content: "你好"),
            ],
            draftKey: nil,
            ledger: ledger
        )
        XCTAssertEqual(done?.doneAt, start.addingTimeInterval(2))
        XCTAssertNotNil(done.flatMap { TurnStatsFormatting.completedText(for: $0) })
    }

    // MARK: - Helpers

    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // Bot
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // native/apple

    private func source(_ relativePath: String) throws -> String {
        let url = Self.appleRoot.appendingPathComponent(relativePath)
        return try String(contentsOf: url, encoding: .utf8)
    }
}
