import Foundation
import XCTest
@testable import FachuanKit

/// 轮次大纲：逐条移植 Web `frontend/src/features/copilot/domain/outline.test.ts` 的用例，
/// 另加原生边界（空转录 / 只有 assistant / streaming 中的回答 / clockText / id 稳定）。
final class TurnOutlineTests: XCTestCase {
    private func message(id: String, role: CopilotMessage.Role, content: String = "", agentKind: String? = nil, failed: Bool = false, streaming: Bool = false, createdAt: Date? = nil) -> CopilotMessage {
        CopilotMessage(
            id: id,
            role: role,
            content: content,
            createdAt: createdAt,
            streaming: streaming,
            failed: failed,
            agentKind: agentKind
        )
    }

    // MARK: - 轮次归属（对齐 outline.test.ts · buildTurnOutline：轮次归属）

    func testMultipleAnswersShareOneTurn() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "问题一", createdAt: Date(timeIntervalSince1970: 1)),
            message(id: "a1", role: .assistant, content: "回答一", agentKind: "pi"),
            message(id: "t1", role: .tool, content: "工具结果", agentKind: "dsh"),
            message(id: "a2", role: .assistant, content: "回答二", agentKind: "dsh"),
        ])
        XCTAssertEqual(outline, [
            TurnOutlineItem(
                turn: 1,
                promptId: "u1",
                answerId: "a1",
                preview: "问题一",
                agents: ["pi", "dsh"],
                at: Date(timeIntervalSince1970: 1)
            ),
        ])
    }

    func testEachUserStartsATurnAndAnswerIDPointsToFirstAnswer() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "问题一"),
            message(id: "a1", role: .assistant, content: "回答一", agentKind: "pi"),
            message(id: "t1", role: .tool, content: "工具"),
            message(id: "u2", role: .user, content: "问题二"),
            message(id: "a2", role: .assistant, content: "回答二", agentKind: "dsh"),
        ])
        XCTAssertEqual(outline.map(\.turn), [1, 2])
        XCTAssertEqual(outline.map(\.promptId), ["u1", "u2"])
        XCTAssertEqual(outline.map { $0.answerId ?? "" }, ["a1", "a2"])
    }

    func testFailedEmptyAnswerIsNotAnchorAndToolOnlyTurnHasNoAnswerID() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "问题"),
            message(id: "a1", role: .assistant, content: "", agentKind: "dsh", failed: true),
            message(id: "a2", role: .assistant, content: "真回答", agentKind: "pi"),
            message(id: "u2", role: .user, content: "再问"),
            message(id: "t1", role: .tool, content: "只有工具"),
        ])
        XCTAssertEqual(outline[0].answerId, "a2")
        XCTAssertEqual(outline[0].agents, ["dsh", "pi"])
        XCTAssertNil(outline[1].answerId)
    }

    func testLeadingAssistantAndToolWithoutUserAreIgnored() {
        let outline = TurnOutline.build(from: [
            message(id: "a0", role: .assistant, content: "上一页的尾巴"),
            message(id: "t0", role: .tool, content: "上一页的工具"),
            message(id: "u1", role: .user, content: "本页第一条提问"),
            message(id: "a1", role: .assistant, content: "回答"),
        ])
        XCTAssertEqual(outline.count, 1)
        XCTAssertEqual(outline[0].promptId, "u1")
        XCTAssertEqual(outline[0].turn, 1)
        XCTAssertEqual(outline[0].agents, ["pi"], "缺 agentKind 的旧消息按 pi 归")
    }

    // MARK: - preview 截断（对齐 outline.test.ts · buildTurnOutline：preview 截断）

    func testPreviewCollapsesWhitespaceAndTrims() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "第一行\n  第二行\t第三行  "),
        ])
        XCTAssertEqual(outline[0].preview, "第一行 第二行 第三行")
    }

    func testPreviewTruncatesAfter40CodePointsWithEllipsis() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: String(repeating: "问", count: 50)),
        ])
        XCTAssertEqual(outline[0].preview, String(repeating: "问", count: 40) + "…")
        XCTAssertEqual(outline[0].preview.unicodeScalars.count, 41)
    }

    func testPreviewAtExactly40HasNoEllipsis() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: String(repeating: "问", count: 40)),
        ])
        XCTAssertEqual(outline[0].preview, String(repeating: "问", count: 40))
    }

    // MARK: - 综合结论不算一栏（对齐 outline.test.ts · 综合结论）

    func testSynthesisIsNeitherAgentNorAnswerAnchor() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "问题一"),
            message(id: "a1", role: .assistant, content: "回答一", agentKind: "pi"),
            message(id: "a2", role: .assistant, content: "回答二", agentKind: "dsh"),
            message(id: "u2", role: .user, content: "问题二"),
            // 第 1 轮的综合结论在第 2 轮提问之后才生成：按落库顺序排在这里
            message(id: "s1", role: .assistant, content: "综合稿", agentKind: "synthesis"),
            message(id: "a3", role: .assistant, content: "回答三", agentKind: "pi"),
        ])
        XCTAssertEqual(outline.map { $0.answerId ?? "" }, ["a1", "a3"])
        XCTAssertEqual(outline.map(\.agents), [["pi", "dsh"], ["pi"]])
    }

    // MARK: - 原生补充边界

    func testEmptyMessagesProduceEmptyOutline() {
        XCTAssertEqual(TurnOutline.build(from: []), [])
    }

    func testAssistantOnlyWindowProducesEmptyOutline() {
        let outline = TurnOutline.build(from: [
            message(id: "a1", role: .assistant, content: "孤立回答"),
            message(id: "t1", role: .tool, content: "孤立工具"),
        ])
        XCTAssertEqual(outline, [])
    }

    func testStreamingAnswerIsIncludedAsAnswerAnchor() {
        // Web 的 buildTurnOutline 只排除 failed 空回答，不排除 streaming；原生同口径。
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "问"),
            message(id: "a1", role: .assistant, content: "", agentKind: "pi", streaming: true),
        ])
        XCTAssertEqual(outline[0].answerId, "a1")
        XCTAssertEqual(outline[0].agents, ["pi"])
    }

    func testFailedNonEmptyAnswerStillCountsAsAnchor() {
        // failed 但正文非空：Web 的 `failed && !content.trim()` 为 false → 仍当锚点。
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "问"),
            message(id: "a1", role: .assistant, content: "半截正文", failed: true),
        ])
        XCTAssertEqual(outline[0].answerId, "a1")
    }

    func testFailedWhitespaceOnlyAnswerDoesNotCountAsAnchor() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "问"),
            message(id: "a1", role: .assistant, content: "  \n\t ", failed: true),
        ])
        XCTAssertNil(outline[0].answerId)
        // 但该失败栏仍然算本轮参与过的 agent（Web 同口径：agent 字段在 answerId 判断之后无条件记录）
        XCTAssertEqual(outline[0].agents, ["pi"])
    }

    func testEmptyAgentKindFallsBackToPi() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "问"),
            message(id: "a1", role: .assistant, content: "答", agentKind: ""),
        ])
        XCTAssertEqual(outline[0].agents, ["pi"])
    }

    func testAgentsDeduplicateKeepingFirstAppearanceOrder() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "问"),
            message(id: "a1", role: .assistant, content: "1", agentKind: "dsh"),
            message(id: "a2", role: .assistant, content: "2", agentKind: "pi"),
            message(id: "a3", role: .assistant, content: "3", agentKind: "dsh"),
            message(id: "a4", role: .assistant, content: "4", agentKind: "pi"),
        ])
        XCTAssertEqual(outline[0].agents, ["dsh", "pi"])
    }

    func testUserWithoutCreatedAtHasNilAtAndItemIDIsPromptID() {
        let outline = TurnOutline.build(from: [
            message(id: "u1", role: .user, content: "无时间戳"),
        ])
        XCTAssertNil(outline[0].at)
        XCTAssertEqual(outline[0].id, "u1")
    }

    func testTurnNumbersAreOneBasedAndContiguous() {
        var messages: [CopilotMessage] = []
        for i in 1...5 {
            messages.append(message(id: "u\(i)", role: .user, content: "问\(i)"))
            messages.append(message(id: "a\(i)", role: .assistant, content: "答\(i)"))
        }
        let outline = TurnOutline.build(from: messages)
        XCTAssertEqual(outline.map(\.turn), [1, 2, 3, 4, 5])
        XCTAssertEqual(outline.map(\.promptId), ["u1", "u2", "u3", "u4", "u5"])
    }

    // MARK: - 展示辅助：clockText（对齐 Web formatClock）

    func testClockTextFormatsHHmmInGivenTimeZone() {
        let calendar = Calendar(identifier: .gregorian)
        var components = DateComponents()
        components.year = 2026
        components.month = 3
        components.day = 15
        components.hour = 9
        components.minute = 5
        components.second = 42
        var utc = calendar
        utc.timeZone = TimeZone(identifier: "UTC")!
        let date = utc.date(from: components)!
        XCTAssertEqual(TurnOutline.clockText(for: date, timeZone: TimeZone(identifier: "UTC")!), "09:05")
        XCTAssertEqual(TurnOutline.clockText(for: date, timeZone: TimeZone(identifier: "Asia/Shanghai")!), "17:05")
        XCTAssertNil(TurnOutline.clockText(for: nil))
    }
}
