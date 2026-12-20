import XCTest
@testable import FachuanKit

final class StateTranscriptReconcilerTests: XCTestCase {
    private func history(_ id: Int, _ content: String, role: String = "assistant",
                         metadata: [String: JSONValue]? = nil) -> AgentHistoryMessage {
        AgentHistoryMessage(messageId: id, role: role, content: content, metadata: metadata)
    }

    func testR09LatestPageAndOverlappingOlderPagesPreserveBothEndsAndAnchors() {
        let latest = (201...400).map { history($0, "答 \($0)") }
        let shown = TranscriptReconciler.merge([], rows: latest)
        let local = CopilotMessage(id: "local", role: .assistant, content: "未同步", truncated: true)
        let page = [history(199, "更早"), history(200, "旧"), history(200, "旧"), history(201, "过期")]
        let expanded = TranscriptReconciler.merge(shown + [local], rows: page, page: .older)
        XCTAssertEqual(expanded.count, 203)
        XCTAssertEqual(expanded[2], shown.first)
        XCTAssertEqual(TranscriptReconciler.merge(expanded, rows: []), expanded)
        let reloaded = TranscriptReconciler.merge(expanded, rows: latest)
        XCTAssertEqual(reloaded.map(\.id), expanded.map(\.id))
        XCTAssertEqual(reloaded.compactMap(\.serverId), Array(199...400))
        XCTAssertEqual(reloaded.last, local)
    }

    func testR09ShortEmptyWrongLaneOrTruncatedSnapshotsDoNotDowngradeVisibleAnswer() {
        let answer = CopilotMessage(id: "anchor", serverId: 9, role: .assistant, content: "完整回答", agentKind: "left", finishReason: "ok")
        for row in [history(9, ""), history(9, "完"), history(9, "串栏", role: "user"),
                    history(9, "本应更早的一段", metadata: ["truncated": .bool(true)]),
                    AgentHistoryMessage(messageId: 9, role: "assistant", content: "不应落到左栏", agentKind: "right")] {
            XCTAssertEqual(TranscriptReconciler.merge([answer], rows: [row]), [answer])
        }
    }

    func testR09OnlyMatchedAnswerLinksItsLocalCopyAndRepeatedQuestionsRemainAccessible() {
        let turn = UUID()
        var question = CopilotMessage(id: "first", role: .user, content: "重复提问")
        question.localTurn = turn
        var answer = CopilotMessage(id: "anchor", serverId: 7, role: .assistant, content: "半截", truncated: true)
        answer.localTurn = turn
        var another = CopilotMessage(id: "second", role: .user, content: "重复提问")
        another.localTurn = UUID()
        let rows = [history(6, "重复提问", role: "user"), history(7, "完整答复", metadata: ["finish_reason": .string("ok")])]
        let merged = TranscriptReconciler.merge([question, answer, another], rows: rows)
        XCTAssertEqual(merged.filter { $0.isLocalCopy }.map(\.id), ["first"])
        XCTAssertEqual(merged.filter { $0.role == .user }.count, 3)
        XCTAssertEqual(merged.last, another)
        XCTAssertEqual(merged.first { $0.id == "anchor" }?.content, "完整答复")
        XCTAssertEqual(TranscriptReconciler.merge(merged, rows: rows).map(\.id), merged.map(\.id))
    }

    func testR10OnlyProvenSupersededIDsAreExcludedEvenWhenOlderPageArrivesLast() {
        let rows = [history(1, "问题", role: "user"), history(2, "旧答"), history(3, "另一栏"),
                    history(4, "已替代", metadata: ["superseded": .bool(true)]), history(5, "新答")]
        let shown = [CopilotMessage(id: "anchor", serverId: 5, role: .assistant, content: "新答")]
        for page: TranscriptReconciler.Page in [.latest, .older] {
            let merged = TranscriptReconciler.merge(shown, rows: rows, page: page, superseded: [2])
            XCTAssertEqual(merged.compactMap(\.serverId), [1, 3, 5])
            XCTAssertEqual(merged.last?.id, "anchor")
        }
    }
}
