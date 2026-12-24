import XCTest
@testable import FachuanKit

final class MenuBarBadgeStateTests: XCTestCase {
    func testIdleKeepsSymbolAndHasNoCount() {
        let state = MenuBarBadgeState(pending: 0, running: 0)
        XCTAssertEqual(state.kind, .idle)
        XCTAssertEqual(state.total, 0)
        XCTAssertNil(state.countText)
        XCTAssertEqual(state.symbolName, "bubble.left.and.bubble.right")
        XCTAssertEqual(state.summary, "法穿：没有待批或运行中的任务")
    }

    func testPendingOnlyUsesAttentionSymbol() {
        let state = MenuBarBadgeState(pending: 2, running: 0)
        XCTAssertEqual(state.kind, .pending)
        XCTAssertEqual(state.countText, "2")
        XCTAssertEqual(state.symbolName, "bubble.left.and.exclamationmark.bubble.right.fill")
        XCTAssertEqual(state.summary, "法穿：2 待批")
    }

    func testRunningOnlyUsesProgressSymbol() {
        let state = MenuBarBadgeState(pending: 0, running: 1)
        XCTAssertEqual(state.kind, .running)
        XCTAssertEqual(state.countText, "1")
        XCTAssertEqual(state.symbolName, "ellipsis.bubble.fill")
        XCTAssertEqual(state.summary, "法穿：1 运行中")
    }

    func testBothShowsTotalAndListsBreakdownInSummary() {
        let state = MenuBarBadgeState(pending: 2, running: 3)
        XCTAssertEqual(state.kind, .both)
        XCTAssertEqual(state.total, 5)
        XCTAssertEqual(state.countText, "5")
        XCTAssertEqual(state.symbolName, "bubble.left.and.exclamationmark.bubble.right.fill")
        XCTAssertEqual(state.summary, "法穿：2 待批，3 运行中")
    }

    func testCountTextCapsAt99AndNegativeInputsFloorToIdle() {
        XCTAssertEqual(MenuBarBadgeState(pending: 99, running: 0).countText, "99")
        XCTAssertEqual(MenuBarBadgeState(pending: 60, running: 39).countText, "99")
        XCTAssertEqual(MenuBarBadgeState(pending: 60, running: 40).countText, "99+")
        XCTAssertEqual(MenuBarBadgeState(pending: -3, running: -1), MenuBarBadgeState(pending: 0, running: 0))
        XCTAssertEqual(MenuBarBadgeState(pending: -3, running: -1).kind, .idle)
    }
}
