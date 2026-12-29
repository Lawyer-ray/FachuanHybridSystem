import XCTest
import FachuanKit
@testable import FachuanKitUI

/// 查找弹窗紧凑版式：几何策略 + 文案纯函数。
final class SessionFindLayoutTests: XCTestCase {
    func testMacWidthStaysInCompactSearchPanelRange() {
        XCTAssertGreaterThanOrEqual(SessionFindLayout.macMinWidth, 480)
        XCTAssertLessThanOrEqual(SessionFindLayout.macMaxWidth, 560)
        XCTAssertGreaterThanOrEqual(SessionFindLayout.macWidth, SessionFindLayout.macMinWidth)
        XCTAssertLessThanOrEqual(SessionFindLayout.macWidth, SessionFindLayout.macMaxWidth)
    }

    func testEmptyStateHeightStaysSmall() {
        // 空态只占一小块（~120–160 的整窗高度里提示区 64 + 搜索行/范围行/底栏），不再有 220+ 的空壳。
        XCTAssertLessThanOrEqual(SessionFindLayout.emptyStateHeight, 80)
        XCTAssertGreaterThan(SessionFindLayout.emptyStateHeight, 0)
    }

    func testResultsHeightGrowsWithHitCountAndCapsAtMaximum() {
        XCTAssertEqual(SessionFindLayout.resultsHeight(hitCount: 0), 0)
        XCTAssertEqual(SessionFindLayout.resultsHeight(hitCount: 1), SessionFindLayout.rowHeight)
        XCTAssertEqual(SessionFindLayout.resultsHeight(hitCount: 3), SessionFindLayout.rowHeight * 3 + SessionFindLayout.rowSpacing * 2)
        XCTAssertEqual(SessionFindLayout.resultsHeight(hitCount: 20), SessionFindLayout.resultsMaxHeight)
        XCTAssertLessThanOrEqual(SessionFindLayout.resultsMaxHeight, 360)
        XCTAssertGreaterThan(SessionFindLayout.resultsMaxHeight, 0)
    }

    func testScopeAndHitCountCopy() {
        XCTAssertEqual(SessionFindLayout.scopeText(loadedCount: 4), "已加载 4 条 · 仅当前会话")
        XCTAssertEqual(SessionFindLayout.scopeText(loadedCount: 0), "已加载 0 条 · 仅当前会话")
        XCTAssertEqual(SessionFindLayout.scopeText(loadedCount: -3), "已加载 0 条 · 仅当前会话")
        XCTAssertEqual(SessionFindLayout.hitCountText(3), "找到 3 处")
        XCTAssertEqual(SessionFindLayout.hitCountText(-1), "找到 0 处")
    }

    func testEmptyHintDependsOnKeywordPresence() {
        XCTAssertEqual(SessionFindLayout.emptyHint(hasKeyword: false), "输入关键词开始查找")
        XCTAssertEqual(SessionFindLayout.emptyHint(hasKeyword: true), "当前已加载内容中没有找到匹配")
    }

    @MainActor
    func testFindNavigationReusesHitsAndMissesWhileTailStreams() {
        let cache = SessionFindCache()
        var messages = [
            CopilotMessage(id: "1", role: .user, content: "查找 Contract"),
            CopilotMessage(id: "2", role: .assistant, content: "未命中"),
            CopilotMessage(id: "3", role: .assistant, content: "合", streaming: true),
        ]
        let first = cache.hits(in: messages, keyword: "contract")
        XCTAssertEqual(first, [SessionFindHit(id: "1", snippet: "查找 Contract", isUser: true)])
        XCTAssertEqual(cache.lastScanCount, 3)
        XCTAssertEqual(cache.hits(in: messages, keyword: "contract"), first)
        XCTAssertEqual(cache.lastScanCount, 0)

        messages[2].content += "同\nCONTRACT"
        let next = cache.hits(in: messages, keyword: "contract")
        XCTAssertEqual(next.map(\.id), ["1", "3"])
        XCTAssertEqual(next.last?.snippet, "合同 CONTRACT")
        XCTAssertEqual(cache.lastScanCount, 1)
        messages[0].content = "查找 Evidence"
        XCTAssertEqual(cache.hits(in: messages, keyword: "contract").map(\.id), ["3"])
        XCTAssertEqual(cache.lastScanCount, 1, "等长编辑也要重新搜索")
        XCTAssertEqual(cache.hits(in: messages, keyword: "证据"), [])
        XCTAssertEqual(cache.lastScanCount, 3)
        XCTAssertTrue(cache.hits(in: messages, keyword: "").isEmpty)
        XCTAssertEqual(cache.lastScanCount, 0)
        XCTAssertEqual(cache.hits(in: messages, keyword: "证据"), [])
        XCTAssertEqual(cache.lastScanCount, 3, "清空时释放旧查询的结果")
    }

    @MainActor
    func testFindCacheUsesCurrentIdentityOrderAndExactSourceText() {
        let cache = SessionFindCache()
        let a = CopilotMessage(id: "a", role: .user, content: "合同 café")
        let b = CopilotMessage(id: "b", role: .assistant, content: a.content)
        let c = CopilotMessage(id: "c", role: .tool, content: "其他")
        _ = cache.hits(in: [a, b, c], keyword: "合同")
        let reordered = cache.hits(in: [b, a], keyword: "合同")
        XCTAssertEqual(reordered.map(\.id), ["b", "a"])
        XCTAssertEqual(reordered.map(\.isUser), [false, true])
        XCTAssertEqual(cache.lastScanCount, 0)

        var edited = b
        edited.content = "合同 cafe\u{301}"
        let current = cache.hits(in: [edited, a, c], keyword: "合同")
        XCTAssertEqual(current.map(\.id), ["b", "a"])
        XCTAssertEqual(current.first.map { Array($0.snippet.utf8) }, Array(edited.content.utf8))
        XCTAssertEqual(cache.lastScanCount, 2, "规范化形式改变和重新追加的行均要扫描")
    }
}
