import XCTest
@testable import FachuanKit

/// 侧边栏会话树分组（通用 / 项目（合同）→ 子项目（案件）/ 后台任务）。
final class StateSessionTreeTests: XCTestCase {
    private func session(_ id: String, origin: String?, caseId: Int? = nil, contractId: Int? = nil,
                         scopeName: String = "", title: String = "", updatedAt: String = "2026-12-19T10:00:00+08:00") -> AgentSession {
        AgentSession(
            sessionId: id, title: title, origin: origin,
            caseId: caseId, contractId: contractId, scopeName: scopeName,
            updatedAt: updatedAt
        )
    }

    func testChatAndTaskGroupedSeparately() {
        let rows = [
            session("c1", origin: "chat", updatedAt: "2026-12-19T12:00:00+08:00"),
            session("c2", origin: "chat", updatedAt: "2026-12-19T11:00:00+08:00"),
            session("t1", origin: "task", updatedAt: "2026-12-19T10:00:00+08:00"),
        ]
        let tree = SessionTreeBuilder.build(sessions: rows)
        XCTAssertEqual(tree.map(\.kind), [.chat, .task])
        XCTAssertEqual(tree[0].sessions.map(\.sessionId), ["c1", "c2"])
        XCTAssertEqual(tree[1].sessions.map(\.sessionId), ["t1"])
    }

    func testCaseSessionNestedUnderItsContract() {
        let rows = [
            session("k1", origin: "case", caseId: 10, contractId: 5, scopeName: "张三诉李四案"),
            session("m1", origin: "contract", contractId: 5, scopeName: "某委托合同"),
            session("k2", origin: "case", caseId: 11, contractId: nil, scopeName: "独立案件"),
        ]
        let options = [
            ScopeOption(id: "contract:5", kind: "contract", name: "某委托合同", contractId: 5),
            ScopeOption(id: "case:10", kind: "case", name: "张三诉李四案", contractId: 5),
            ScopeOption(id: "case:11", kind: "case", name: "独立案件"),
        ]
        let tree = SessionTreeBuilder.build(sessions: rows, scopeOptions: options)

        let contract = tree.first { $0.kind == .contract && $0.refId == 5 }
        XCTAssertEqual(contract?.label, "某委托合同")
        XCTAssertEqual(contract?.sessions.map(\.sessionId), ["m1"])
        XCTAssertEqual(contract?.children.map(\.kind), [.caseGroup])
        XCTAssertEqual(contract?.children.first?.label, "张三诉李四案")
        XCTAssertEqual(contract?.children.first?.sessions.map(\.sessionId), ["k1"])
        XCTAssertEqual(contract?.flattenedSessionCount(), 2)

        // 合同归属未知的案件 → 顶层孤儿子项目组
        let orphan = tree.first { $0.kind == .caseGroup && $0.refId == 11 }
        XCTAssertEqual(orphan?.label, "独立案件")
        XCTAssertEqual(orphan?.sessions.map(\.sessionId), ["k2"])
    }

    func testLabelsFallbackWhenScopeNameMissing() {
        let rows = [
            session("a", origin: "contract", contractId: 7),
            session("b", origin: "case", caseId: 8, contractId: 7),
        ]
        let tree = SessionTreeBuilder.build(sessions: rows)
        let contract = tree.first { $0.kind == .contract }
        XCTAssertEqual(contract?.label, "合同 #7")
        XCTAssertEqual(contract?.children.first?.label, "案件 #8")
    }
}
