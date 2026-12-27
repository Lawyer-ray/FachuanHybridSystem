import Foundation
import XCTest
import FachuanKit

/// 审计 R1 P2-6 回归：点选专业 Bot 的收件人计划（`CopilotScreen.botSelectionPlan` 纯函数）。
///
/// 语义对齐 Web `hooks/use-recipient.ts` 的 `pick`：
/// - 带业务范围的 Bot（contract / case）→ 切到该范围的新本地稿（保留既有行为）；
/// - 全局 Bot：已停在旧会话上 → 开新本地稿（`bot_id` 只在建会话生效，不能给已建会话换人）；
///   已经在新对话 → 不重开稿，只写收件人槽；
/// - 写回 store 的 `botId` 是 trim 后的值，空串归一 nil（空 bot_id 不是「选了一个 Bot」）。
final class CopilotScreenBotSelectionTests: XCTestCase {
    private func bot(
        id: String,
        scopeOrigin: String = "global",
        scopeRefId: Int? = nil,
        scopeTitle: String = ""
    ) -> AgentBotSummary {
        AgentBotSummary(
            botId: id, name: "合同审查专家", agentKind: "pi", model: "kimi",
            scopeOrigin: scopeOrigin, scopeRefId: scopeRefId, scopeTitle: scopeTitle
        )
    }

    func testGlobalBotOnExistingSessionStartsNewDraftKeepingCurrentScope() {
        let currentScope = SessionScope(kind: .contract, refId: 18, title: "设备采购")
        let plan = CopilotScreen.botSelectionPlan(
            bot: bot(id: "b-global"),
            currentSessionId: "S-1",
            selectedScope: currentScope
        )
        XCTAssertEqual(plan.botId, "b-global")
        XCTAssertEqual(plan.startDraftScope, currentScope, "全局 Bot 在旧会话上点选：按当前归属开新稿")
    }

    func testGlobalBotOnFreshDraftOnlySetsRecipientWithoutRestartingDraft() {
        let plan = CopilotScreen.botSelectionPlan(
            bot: bot(id: "b-global"),
            currentSessionId: nil,
            selectedScope: .chat
        )
        XCTAssertEqual(plan.botId, "b-global")
        XCTAssertNil(plan.startDraftScope, "已经在新对话：不重开草稿（不丢正在打的稿）")
    }

    func testContractScopedBotStartsDraftInThatContract() {
        let plan = CopilotScreen.botSelectionPlan(
            bot: bot(id: "b-contract", scopeOrigin: "contract", scopeRefId: 18, scopeTitle: "设备采购"),
            currentSessionId: nil,
            selectedScope: .chat
        )
        XCTAssertEqual(plan.botId, "b-contract")
        XCTAssertEqual(plan.startDraftScope, SessionScope(kind: .contract, refId: 18, title: "设备采购"))
    }

    func testCaseScopedBotStartsDraftInThatCase() {
        let plan = CopilotScreen.botSelectionPlan(
            bot: bot(id: "b-case", scopeOrigin: "case", scopeRefId: 7, scopeTitle: "张三诉李四"),
            currentSessionId: "S-2",
            selectedScope: .chat
        )
        XCTAssertEqual(plan.botId, "b-case")
        XCTAssertEqual(plan.startDraftScope, SessionScope(kind: .caseGroup, refId: 7, title: "张三诉李四"))
    }

    func testScopeWithoutRefIdFallsBackToGlobalRules() {
        // Bot 声称 contract 但 scope_ref_id 缺失（脏数据）：不造 refId 0 的草稿，按全局 Bot 处理
        let onFresh = CopilotScreen.botSelectionPlan(
            bot: bot(id: "b-bad", scopeOrigin: "contract", scopeRefId: nil),
            currentSessionId: nil,
            selectedScope: .chat
        )
        XCTAssertNil(onFresh.startDraftScope)
        XCTAssertEqual(onFresh.botId, "b-bad")

        let onSession = CopilotScreen.botSelectionPlan(
            bot: bot(id: "b-bad", scopeOrigin: "case", scopeRefId: nil),
            currentSessionId: "S-1",
            selectedScope: .chat
        )
        XCTAssertEqual(onSession.startDraftScope, .chat)
    }

    func testBlankBotIdNormalizesToNil() {
        let plan = CopilotScreen.botSelectionPlan(
            bot: bot(id: "   "),
            currentSessionId: nil,
            selectedScope: .chat
        )
        XCTAssertNil(plan.botId, "空白 bot_id 不能写入收件人槽（否则建会话发出 bot_id='' 或 404）")
    }

    func testAtMostOneDraftRestartPerSelection() {
        // 带范围 Bot + 停在旧会话：只开一份新稿（切到 Bot 的范围，不叠两层 startDraft）
        let plan = CopilotScreen.botSelectionPlan(
            bot: bot(id: "b-contract", scopeOrigin: "contract", scopeRefId: 18, scopeTitle: "设备采购"),
            currentSessionId: "S-old",
            selectedScope: SessionScope(kind: .caseGroup, refId: 7, title: "旧案件")
        )
        XCTAssertEqual(plan.startDraftScope, SessionScope(kind: .contract, refId: 18, title: "设备采购"))
    }
}
