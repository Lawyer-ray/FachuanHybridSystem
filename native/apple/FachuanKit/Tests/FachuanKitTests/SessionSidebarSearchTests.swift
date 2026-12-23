import XCTest
@testable import FachuanKit

/// 侧栏搜索 250ms 防抖（W22-02 #5）：输入期间保留旧结果，空态不把拼音半成品闪成「无匹配会话」。
final class SessionSidebarSearchTests: XCTestCase {
    func testPendingWindowKeepsOldResultsAndDoesNotFlashNoMatch() {
        // 刚敲下拼音、防抖尚未落定：tree 仍按旧 debouncedQuery 过滤（旧结果保留），
        // 此刻若列表为空也必须显示「搜索中…」而不是「无匹配会话」。
        XCTAssertTrue(SessionSidebarSearch.isPending(query: "zhong", debouncedQuery: ""))
        XCTAssertFalse(SessionSidebarSearch.isSearching(query: ""))
        XCTAssertEqual(
            SessionSidebarSearch.emptyStateTitle(query: "zhong", debouncedQuery: "", quickFilter: .recent),
            "搜索中…"
        )

        // 防抖落定后才进入搜索态：空结果 = 「无匹配会话」。
        XCTAssertFalse(SessionSidebarSearch.isPending(query: "zhong", debouncedQuery: "zhong"))
        XCTAssertTrue(SessionSidebarSearch.isSearching(query: "zhong"))
        XCTAssertEqual(
            SessionSidebarSearch.emptyStateTitle(query: "zhong", debouncedQuery: "zhong", quickFilter: .recent),
            "无匹配会话"
        )

        // 清空后回落到筛选空态；纯空白不算搜索中。
        XCTAssertEqual(
            SessionSidebarSearch.emptyStateTitle(query: "", debouncedQuery: "", quickFilter: .pinned),
            "暂无置顶会话"
        )
        XCTAssertFalse(SessionSidebarSearch.isSearching(query: " \n\t "))
        XCTAssertEqual(SessionSidebarSearch.debounceMilliseconds, 250)
    }

    func testSettledQueryWaitsFullWindowAndDropsCancelledStaleQuery() async {
        let start = ContinuousClock.now
        let settled = await SessionSidebarSearch.settledQuery("劳动")
        let elapsed = ContinuousClock.now - start
        XCTAssertEqual(settled, "劳动")
        XCTAssertGreaterThanOrEqual(elapsed, .milliseconds(200), "必须等满 250ms 防抖窗口才应用查询")

        // 连续输入：旧任务被取消 → 返回 nil，调用方不得把过期 query 写进 debouncedQuery。
        let stale = Task { await SessionSidebarSearch.settledQuery("zhong", milliseconds: 500) }
        stale.cancel()
        let cancelled = await stale.value
        XCTAssertNil(cancelled)
    }
}
