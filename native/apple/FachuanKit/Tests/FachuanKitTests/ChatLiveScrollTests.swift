#if os(macOS)
import AppKit
import SwiftUI
import XCTest
@testable import FachuanKitUI

@MainActor
final class ChatLiveScrollTests: XCTestCase {
    private let center = NotificationCenter.default

    private func probe(in view: NSView) -> ChatLiveScrollView? {
        if let hit = view as? ChatLiveScrollView { return hit }
        for child in view.subviews {
            if let hit = probe(in: child) { return hit }
        }
        return nil
    }

    func testSwiftUIProbeOnlyTracksItsOwnMessageArea() throws {
        var changes: [Bool] = []
        let host = NSHostingView(rootView: ScrollView {
            VStack { Color.clear.frame(height: 2000) }
                .background(alignment: .topLeading) {
                    ChatLiveScrollProbe { changes.append($0) }
                        .frame(width: 1, height: 1)
                        .allowsHitTesting(false)
                        .accessibilityHidden(true)
                }
        })
        host.frame = CGRect(x: 0, y: 0, width: 600, height: 400)
        host.layoutSubtreeIfNeeded()
        let view = try XCTUnwrap(probe(in: host))
        let owner = try XCTUnwrap(view.enclosingScrollView)
        XCTAssertNil(view.hitTest(.zero))

        let other = NSScrollView()
        center.post(name: NSScrollView.didLiveScrollNotification, object: other)
        XCTAssertTrue(changes.isEmpty, "其他窗口或并排面板的滚动不能暂停正文")
        center.post(name: NSScrollView.willStartLiveScrollNotification, object: owner)
        let timer = try XCTUnwrap(view.settleTimer)
        for _ in 0..<120 {
            center.post(name: NSScrollView.didLiveScrollNotification, object: owner)
            XCTAssertTrue(timer === view.settleTimer)
        }
        let deadline = timer.fireDate
        center.post(name: NSScrollView.didEndLiveScrollNotification, object: other)
        XCTAssertEqual(timer.fireDate, deadline)
        XCTAssertEqual(changes, [true])

        center.post(name: NSScrollView.didEndLiveScrollNotification, object: owner)
        center.post(name: NSScrollView.didLiveScrollNotification, object: owner)
        XCTAssertEqual(changes, [true], "惯性接续时不能抖动")
        timer.fire()
        XCTAssertNil(view.settleTimer)
        XCTAssertEqual(changes, [true, false])
    }

    func testLegacyWheelAndDetachFinishExactlyOnce() throws {
        let owner = NSScrollView()
        let view = ChatLiveScrollView()
        owner.documentView = view
        var changes: [Bool] = []
        view.onChange = { changes.append($0) }
        view.isHidden = true
        center.post(name: NSScrollView.didLiveScrollNotification, object: owner)
        XCTAssertNil(view.settleTimer)
        view.isHidden = false
        center.post(name: NSScrollView.didLiveScrollNotification, object: owner)
        let timer = try XCTUnwrap(view.settleTimer)
        timer.fire()
        XCTAssertEqual(changes, [true, false], "离散滚轮没有开始/结束通知也要恢复")

        center.post(name: NSScrollView.didLiveScrollNotification, object: owner)
        let pending = try XCTUnwrap(view.settleTimer)
        view.onChange = nil
        XCTAssertFalse(pending.isValid)
        center.post(name: NSScrollView.didLiveScrollNotification, object: owner)
        XCTAssertEqual(changes, [true, false, true], "NSView 拆卸时不能在布局事务内同步发布正文")
    }

    func testHidingChatEndsGestureAndWheelOnlyOnce() {
        let state = ChatScrollBottomState()
        var changes: [Bool] = []
        state.onInteractionChange = { changes.append($0) }
        state.setWheelInteracting(true)
        state.setUserInteracting(true)
        state.endInteraction()
        state.endInteraction()
        XCTAssertFalse(state.isUserInteracting)
        XCTAssertEqual(changes, [true, false])
    }
}
#endif
