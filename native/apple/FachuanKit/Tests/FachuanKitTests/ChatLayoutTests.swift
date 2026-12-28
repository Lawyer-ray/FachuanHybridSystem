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
        // 名义三列几何和（不含系统分栏 chrome）。
        XCTAssertEqual(policy.dockedInspectorMinimumWidth, 1134, "272 + 1 + 520 + 1 + 340")
        XCTAssertEqual(policy.collapsedSidebarInspectorMinimumWidth, 861)
        XCTAssertEqual(policy.layoutChromeAllowance, 40)
        // 真实的停靠阈值 = 侧栏当前宽 + 分隔 + 聊天最小宽 + 分隔 + 检查器当前宽 + chrome。
        // 默认偏好 304 / 390 → 304 + 1 + 520 + 1 + 390 + 40 = 1256。
        XCTAssertEqual(
            policy.dockedInspectorMinimumAvailableWidth(
                sidebarWidth: policy.sidebarIdealWidth,
                inspectorWidth: policy.inspectorIdealWidth,
                sidebarVisible: true
            ),
            1256
        )
        // 侧栏保持展开的可用宽下限 = 272 + 1 + 520 + 40 = 833。
        XCTAssertEqual(policy.wideSidebarMinimumAvailableWidth, 833)

        for width in [CGFloat(1174), 1200, 1255] {
            let decision = ChatLayout.decide(width: width, sidebarPreferred: true, inspectorOpen: true)
            XCTAssertFalse(decision.canShowInspector, "\(width) pt 放不下三栏（含分栏 chrome）")
            XCTAssertTrue(decision.inspectorAsOverlay)
        }
        for width in [CGFloat(1256), 1300, 1340] {
            let decision = ChatLayout.decide(width: width, sidebarPreferred: true, inspectorOpen: true)
            XCTAssertTrue(decision.canShowInspector, "\(width) pt 放得下三栏")
            XCTAssertFalse(decision.inspectorAsOverlay)
            XCTAssertGreaterThanOrEqual(decision.chatWidth, policy.chatMinimumWidth)
            XCTAssertLessThanOrEqual(decision.inspectorWidth, decision.inspectorMaximumWidth)
        }
    }

    func testCollapsedSidebarLetsInspectorDockEarlier() {
        // 侧栏折叠：停靠阈值 = 1 + 520 + 1 + 390 + 40 = 951（900 放不下，960 放得下）。
        let tooNarrow = ChatLayout.decide(width: 900, sidebarPreferred: false, inspectorOpen: true)
        XCTAssertEqual(tooNarrow.mode, .wide)
        XCTAssertFalse(tooNarrow.sidebarVisible)
        XCTAssertFalse(tooNarrow.canShowInspector)
        XCTAssertTrue(tooNarrow.inspectorAsOverlay)

        let docked = ChatLayout.decide(width: 960, sidebarPreferred: false, inspectorOpen: true)
        XCTAssertEqual(docked.mode, .wide)
        XCTAssertFalse(docked.sidebarVisible)
        XCTAssertTrue(docked.canShowInspector, "侧栏折叠后 960 pt 可停靠 520 + 1 + 390 + chrome")
        XCTAssertGreaterThanOrEqual(docked.chatWidth, 520)
    }

    func testSidebarMaximumWidthClampsWithAvailableWidth() {
        let wide = ChatLayout.decide(width: 1440, sidebarPreferred: true, inspectorOpen: true)
        XCTAssertEqual(wide.sidebarMaximumWidth, ChatLayoutPolicy.default.sidebarMaximumWidth)
        XCTAssertEqual(wide.sidebarWidth, ChatLayoutPolicy.default.sidebarIdealWidth)
        // 880 pt（wide 下限、侧栏展开、检查器关）：
        // 880 - 40(chrome) - 1(divider) - 520(chatMin) = 319 pt。
        let tight = ChatLayout.decide(width: 880, sidebarPreferred: true, inspectorOpen: false)
        XCTAssertEqual(tight.sidebarMaximumWidth, 319)
        XCTAssertEqual(tight.sidebarWidth, 304, "偏好 304 仍在夹紧后上限内")
        // 偏好拖到 368 时也必须夹到 319，不能把详情挤到 520 以下。
        let dragged = ChatLayout.decide(width: 880, sidebarPreferred: true, inspectorOpen: false,
                                        sidebarPreferredWidth: 368)
        XCTAssertEqual(dragged.sidebarWidth, 319)
        XCTAssertGreaterThanOrEqual(dragged.chatWidth, 520)
    }

    // MARK: - 缩窗回归：任何宽度下不得出现「内禀最小宽 > 可用宽」的负偏移裁切

    /// 不变量：
    /// 1) 任何宽度下，若侧栏可见，则 `sidebarWidth + divider + chatWidth (+ divider + inspectorWidth) + chrome == 可用宽`；
    /// 2) `chatWidth >= chatMinimumWidth`（非零宽时）；
    /// 3) `canShowInspector == true` 时三列宽度之和 + 2*divider + chrome ≤ 可用宽；
    /// 4) 可用宽 < `wideSidebarMinimumAvailableWidth`（833）时，wide 模式也必须收侧栏。
    func testResizeInvariantsAcrossWidthsAndPanelStates() {
        let policy = ChatLayoutPolicy.default
        let widths: [CGFloat] = [1440, 1340, 1256, 1255, 1134, 960, 900, 880, 879, 700, 699, 640, 520, 390]
        for width in widths {
            for sidebarPreferred in [true, false] {
                for inspectorOpen in [true, false] {
                    let d = ChatLayout.decide(width: width, sidebarPreferred: sidebarPreferred,
                                              inspectorOpen: inspectorOpen, policy: policy)
                    let label = "w=\(width) sidebarPreferred=\(sidebarPreferred) inspectorOpen=\(inspectorOpen)"

                    // 侧栏可见性：非 wide 一律不可见；wide 下若连最小侧栏组合都放不下，也必须整栏收起。
                    if d.mode != .wide {
                        XCTAssertFalse(d.sidebarVisible, label)
                    }
                    if width >= policy.wideMinimumWidth && sidebarPreferred {
                        XCTAssertEqual(d.sidebarVisible, width >= policy.wideSidebarMinimumAvailableWidth, label)
                    }
                    if d.sidebarVisible {
                        XCTAssertGreaterThanOrEqual(d.sidebarWidth, policy.sidebarMinimumWidth, label)
                        XCTAssertLessThanOrEqual(d.sidebarWidth, policy.sidebarMaximumWidth, label)
                        XCTAssertLessThanOrEqual(d.sidebarWidth, d.sidebarMaximumWidth, label)
                    }

                    // 检查器停靠只能发生在放得下三列（含 chrome）时；否则一律 overlay。
                    if d.canShowInspector {
                        let needed = policy.layoutChromeAllowance
                            + (d.sidebarVisible ? d.sidebarWidth + policy.dividerWidth : 0)
                            + policy.chatMinimumWidth + policy.dividerWidth + d.inspectorWidth
                        XCTAssertLessThanOrEqual(needed, width, "\(label)：三列内禀最小宽不得超过可用宽度")
                        XCTAssertGreaterThanOrEqual(d.inspectorWidth, policy.inspectorMinimumWidth, label)
                        XCTAssertLessThanOrEqual(d.inspectorWidth, d.inspectorMaximumWidth, label)
                    }

                    if width > 0 && d.mode == .wide {
                        XCTAssertGreaterThanOrEqual(d.chatWidth, policy.chatMinimumWidth, "\(label)：聊天不得被压到 520 以下")
                    }

                    if width > 0 {
                        // 非 wide 模式走单栏 NavigationStack，不扣分栏 chrome；wide 模式按实际占用扣。
                        let expectedChat: CGFloat
                        if d.mode == .wide {
                            expectedChat = max(0, width - policy.layoutChromeAllowance
                                - (d.sidebarVisible ? d.sidebarWidth + policy.dividerWidth : 0)
                                - (d.canShowInspector ? d.inspectorWidth + policy.dividerWidth : 0))
                        } else {
                            expectedChat = width
                        }
                        XCTAssertEqual(d.chatWidth, expectedChat, accuracy: 0.001, label)
                    }
                }
            }
        }
    }

    /// 缩窗分段：900/880 → wide；879/700 → medium；699/640/520 → compact。
    /// wide 下侧栏 ideal 被夹到「剩给聊天 ≥ 520」；中/窄模式整栏收起（NavigationStack + sheet）。
    func testNarrowWideWindowCollapsesSidebarInsteadOfClipping() {
        let policy = ChatLayoutPolicy.default

        // 900 / 880：wide，侧栏可见，聊天 ≥ 520。
        for width in [CGFloat(900), 880] {
            let d = ChatLayout.decide(width: width, sidebarPreferred: true, inspectorOpen: false)
            XCTAssertEqual(d.mode, .wide, "w=\(width)")
            XCTAssertTrue(d.sidebarVisible, "w=\(width)")
            XCTAssertGreaterThanOrEqual(d.chatWidth, policy.chatMinimumWidth, "w=\(width)")
            XCTAssertLessThanOrEqual(d.sidebarWidth, d.sidebarMaximumWidth, "w=\(width)")
        }
        // 879：低于 wideMinimumWidth → medium，侧栏整栏收起，不再出现「负偏移半截侧栏」。
        let w879 = ChatLayout.decide(width: 879, sidebarPreferred: true, inspectorOpen: false)
        XCTAssertEqual(w879.mode, .medium)
        XCTAssertFalse(w879.sidebarVisible)
        XCTAssertGreaterThanOrEqual(w879.chatWidth, policy.chatMinimumWidth)
        // 700/699：medium/compact 边界；640/520 单栏。
        XCTAssertEqual(ChatLayout.decide(width: 700, sidebarPreferred: true, inspectorOpen: false).mode, .medium)
        let w699 = ChatLayout.decide(width: 699, sidebarPreferred: true, inspectorOpen: false)
        XCTAssertEqual(w699.mode, .compact)
        XCTAssertFalse(w699.sidebarVisible)
        XCTAssertEqual(ChatLayout.decide(width: 640, sidebarPreferred: true, inspectorOpen: false).mode, .compact)
        let w520 = ChatLayout.decide(width: 520, sidebarPreferred: true, inspectorOpen: false)
        XCTAssertEqual(w520.mode, .compact)
        XCTAssertEqual(w520.chatWidth, 520)

        // 防御性规则：若某个自定义 policy 让 wide 门槛低于「最小侧栏组合 + chrome」，wide 下也必须收侧栏。
        var permissive = policy
        permissive.wideMinimumWidth = 700
        permissive.mediumMinimumWidth = 600
        let tooNarrowForSidebar = ChatLayout.decide(width: 700, sidebarPreferred: true,
                                                    inspectorOpen: false, policy: permissive)
        XCTAssertEqual(tooNarrowForSidebar.mode, .wide)
        XCTAssertFalse(tooNarrowForSidebar.sidebarVisible)
        XCTAssertGreaterThanOrEqual(tooNarrowForSidebar.chatWidth, permissive.chatMinimumWidth)
        let enoughForSidebar = ChatLayout.decide(width: 833, sidebarPreferred: true,
                                                 inspectorOpen: false, policy: permissive)
        XCTAssertEqual(enoughForSidebar.mode, .wide)
        XCTAssertTrue(enoughForSidebar.sidebarVisible)
        XCTAssertGreaterThanOrEqual(enoughForSidebar.chatWidth, permissive.chatMinimumWidth)
    }

    /// 首帧宽度 0 默认宽布局：不夹紧、不闪缩，侧栏与检查器按偏好展开。
    func testUnknownWidthUsesUnclampedPreferences() {
        let d = ChatLayout.decide(width: 0, sidebarPreferred: true, inspectorOpen: true,
                                  sidebarPreferredWidth: 368, inspectorPreferredWidth: 460)
        XCTAssertEqual(d.mode, .wide)
        XCTAssertTrue(d.sidebarVisible)
        XCTAssertTrue(d.canShowInspector)
        XCTAssertEqual(d.sidebarWidth, 368)
        XCTAssertEqual(d.inspectorWidth, 460)
    }

    /// 偏好像素（拖到 368 / 460）在窄窗必须被夹紧，不能把分栏内禀最小宽撑破可用宽。
    func testPreferredWidthsAreClampedWhenWindowNarrows() {
        let policy = ChatLayoutPolicy.default
        let narrow = ChatLayout.decide(width: 1000, sidebarPreferred: true, inspectorOpen: false,
                                       sidebarPreferredWidth: 368, policy: policy)
        XCTAssertTrue(narrow.sidebarVisible)
        XCTAssertEqual(narrow.sidebarWidth, 368)
        XCTAssertGreaterThanOrEqual(narrow.chatWidth, policy.chatMinimumWidth)

        let narrowWithInspector = ChatLayout.decide(width: 1256, sidebarPreferred: true, inspectorOpen: true,
                                                    sidebarPreferredWidth: 368, inspectorPreferredWidth: 460,
                                                    policy: policy)
        // 368 + 1 + 520 + 1 + 460 + 40 = 1390 > 1256 → 不可停靠，overlay。
        XCTAssertFalse(narrowWithInspector.canShowInspector)
        XCTAssertTrue(narrowWithInspector.inspectorAsOverlay)
        XCTAssertGreaterThanOrEqual(narrowWithInspector.chatWidth, policy.chatMinimumWidth)

        let dockedWide = ChatLayout.decide(width: 1390, sidebarPreferred: true, inspectorOpen: true,
                                           sidebarPreferredWidth: 368, inspectorPreferredWidth: 460,
                                           policy: policy)
        XCTAssertTrue(dockedWide.canShowInspector)
        XCTAssertEqual(dockedWide.sidebarWidth, 368)
        XCTAssertEqual(dockedWide.inspectorWidth, 460)
        XCTAssertEqual(dockedWide.chatWidth, 520, accuracy: 0.001)
    }
}
