import XCTest
@testable import FachuanKit

final class ChatLayoutTests: XCTestCase {
    func testWideWindowKeepsSidebarAndReadingWidth() {
        let decision = ChatLayout.decide(width: 1340, sidebarPreferred: true, inspectorOpen: false)
        XCTAssertEqual(decision.mode, .wide)
        XCTAssertTrue(decision.sidebarVisible)
        XCTAssertFalse(decision.canShowInspector)
        XCTAssertFalse(decision.inspectorAsOverlay)
        XCTAssertEqual(decision.readingWidth, 780)
    }

    func testMediumWindowCollapsesSidebarAndStillReads() {
        let decision = ChatLayout.decide(width: 785, sidebarPreferred: true, inspectorOpen: false)
        XCTAssertEqual(decision.mode, .medium)
        XCTAssertFalse(decision.sidebarVisible)
        XCTAssertGreaterThanOrEqual(decision.chatWidth, 600)
        XCTAssertEqual(decision.readingWidth, 753)
    }

    func testCompactWindowSingleColumn() {
        let decision = ChatLayout.decide(width: 390, sidebarPreferred: true, inspectorOpen: true)
        XCTAssertEqual(decision.mode, .compact)
        XCTAssertFalse(decision.sidebarVisible)
        XCTAssertFalse(decision.canShowInspector)
        XCTAssertTrue(decision.inspectorAsOverlay, "窄屏检查器改走覆盖/sheet，不挤聊天")
        XCTAssertLessThan(decision.readingWidth, 390)
    }

    func testInspectorNeedsEnoughRoomForSidebarChatAndInspector() {
        let wideOpen = ChatLayout.decide(width: 1440, sidebarPreferred: true, inspectorOpen: true)
        XCTAssertTrue(wideOpen.canShowInspector)
        XCTAssertFalse(wideOpen.inspectorAsOverlay)
        XCTAssertGreaterThanOrEqual(wideOpen.chatWidth, 520)

        // 900 pt（最小 Mac 窗口）仍保留侧栏与聊天（272 + 520）；检查器放不下时改覆盖。
        let minMac = ChatLayout.decide(width: 900, sidebarPreferred: true, inspectorOpen: true)
        XCTAssertEqual(minMac.mode, .wide)
        XCTAssertFalse(minMac.canShowInspector)
        XCTAssertTrue(minMac.inspectorAsOverlay, "900pt 下检查器覆盖，不把聊天压到 520 以下")
        // 785 pt（中等 iPad 分屏）收侧栏，检查器仍覆盖不压窄聊天。
        let tight = ChatLayout.decide(width: 785, sidebarPreferred: true, inspectorOpen: true)
        XCTAssertFalse(tight.canShowInspector)
        XCTAssertTrue(tight.inspectorAsOverlay, "放不下三栏时检查器覆盖，不压窄聊天")
    }

    func testUnknownWidthFallsBackToWideWithoutFlicker() {
        let decision = ChatLayout.decide(width: 0, sidebarPreferred: true, inspectorOpen: false)
        XCTAssertEqual(decision.mode, .wide)
        XCTAssertTrue(decision.sidebarVisible)
    }

    // MARK: - W23-03 单一 policy 边界

    func testPolicyDerivesDockedInspectorThresholdFromSameNumbers() {
        let policy = ChatLayoutPolicy.default
        XCTAssertEqual(policy.sidebarMinimumWidth, 272)
        XCTAssertEqual(policy.chatMinimumWidth, 520)
        XCTAssertEqual(policy.inspectorMinimumWidth, 340)
        XCTAssertEqual(policy.dockedInspectorMinimumWidth, 1134, "272 + 1 + 520 + 1 + 340")
        XCTAssertEqual(policy.collapsedSidebarInspectorMinimumWidth, 861)

        for width in [CGFloat(1112), 1132, 1133] {
            let decision = ChatLayout.decide(width: width, sidebarPreferred: true, inspectorOpen: true)
            XCTAssertFalse(decision.canShowInspector, "\(width) pt 放不下三栏")
            XCTAssertTrue(decision.inspectorAsOverlay)
        }
        for width in [CGFloat(1134), 1164, 1165] {
            let decision = ChatLayout.decide(width: width, sidebarPreferred: true, inspectorOpen: true)
            XCTAssertTrue(decision.canShowInspector, "\(width) pt 放得下三栏")
            XCTAssertFalse(decision.inspectorAsOverlay)
            XCTAssertGreaterThanOrEqual(decision.chatWidth, policy.chatMinimumWidth)
        }
    }

    func testCollapsedSidebarLetsInspectorDockEarlier() {
        let docked = ChatLayout.decide(width: 900, sidebarPreferred: false, inspectorOpen: true)
        XCTAssertEqual(docked.mode, .wide)
        XCTAssertFalse(docked.sidebarVisible)
        XCTAssertTrue(docked.canShowInspector, "侧栏折叠后 900 pt 可停靠 520 + 1 + 340")
        XCTAssertGreaterThanOrEqual(docked.chatWidth, 520)
    }

    func testSidebarMaximumWidthClampsWithAvailableWidth() {
        let wide = ChatLayout.decide(width: 1440, sidebarPreferred: true, inspectorOpen: true)
        XCTAssertEqual(wide.sidebarMaximumWidth, ChatLayoutPolicy.default.sidebarMaximumWidth)
        // 880 pt（wide 下限、侧栏展开、检查器关）：只能给侧栏 880 - 520 - 1 = 359 pt。
        let tight = ChatLayout.decide(width: 880, sidebarPreferred: true, inspectorOpen: false)
        XCTAssertEqual(tight.sidebarMaximumWidth, 359)
        XCTAssertGreaterThanOrEqual(tight.sidebarMaximumWidth, ChatLayoutPolicy.default.sidebarMinimumWidth)
    }
}
