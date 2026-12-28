import XCTest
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
}
