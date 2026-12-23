import XCTest
@testable import FachuanKitUI

/// 侧栏行状态机（W27-07）：rest / hover / selected / pressed / keyboardFocus 的求解优先级与焦点描边。
/// 纯值测试，不依赖 SwiftUI 运行时。
final class RowStateStyleTests: XCTestCase {
    func testResolverCoversAllFiveStates() {
        XCTAssertEqual(
            FachuanRowState.allCases,
            [.rest, .hover, .selected, .pressed, .keyboardFocus]
        )
        XCTAssertEqual(FachuanRowStateResolver.resolve(FachuanRowStateInput()), .rest)
        XCTAssertEqual(FachuanRowStateResolver.resolve(FachuanRowStateInput(isHovered: true)), .hover)
        XCTAssertEqual(FachuanRowStateResolver.resolve(FachuanRowStateInput(isSelected: true)), .selected)
        XCTAssertEqual(FachuanRowStateResolver.resolve(FachuanRowStateInput(isPressed: true)), .pressed)
        XCTAssertEqual(
            FachuanRowStateResolver.resolve(FachuanRowStateInput(isKeyboardFocused: true)),
            .keyboardFocus
        )
    }

    func testPressedOverridesSelectedAndHover() {
        let selectedPressed = FachuanRowStateInput(isSelected: true, isHovered: true, isPressed: true)
        XCTAssertEqual(FachuanRowStateResolver.resolve(selectedPressed), .pressed)
        let hoverPressed = FachuanRowStateInput(isHovered: true, isPressed: true)
        XCTAssertEqual(FachuanRowStateResolver.resolve(hoverPressed), .pressed)
    }

    func testSelectedOverridesHoverAndKeyboardFocus() {
        let selectedHovered = FachuanRowStateInput(isSelected: true, isHovered: true)
        XCTAssertEqual(FachuanRowStateResolver.resolve(selectedHovered), .selected)
        // 选中行同时拿到键盘焦点：底色保持选中档，但焦点描边正交开启（见下一条测试）。
        let selectedFocused = FachuanRowStateInput(isSelected: true, isKeyboardFocused: true)
        XCTAssertEqual(FachuanRowStateResolver.resolve(selectedFocused), .selected)
        XCTAssertTrue(FachuanRowStateResolver.appearance(for: selectedFocused).showsFocusRing)
    }

    func testKeyboardFocusOverridesHoverAndShowsRing() {
        let focusedHovered = FachuanRowStateInput(isHovered: true, isKeyboardFocused: true)
        let appearance = FachuanRowStateResolver.appearance(for: focusedHovered)
        XCTAssertEqual(appearance.state, .keyboardFocus)
        XCTAssertTrue(appearance.showsFocusRing)
        XCTAssertEqual(FachuanRowState.keyboardFocus.focusRingWidth, 2)
        XCTAssertEqual(FachuanRowState.keyboardFocusRingWidth, 2)
    }

    func testFocusRingOnlyForKeyboardFocusedInput() {
        XCTAssertFalse(FachuanRowStateResolver.appearance(for: FachuanRowStateInput()).showsFocusRing)
        XCTAssertFalse(
            FachuanRowStateResolver.appearance(
                for: FachuanRowStateInput(isSelected: true, isHovered: true)
            ).showsFocusRing
        )
        XCTAssertTrue(
            FachuanRowStateResolver.appearance(
                for: FachuanRowStateInput(isPressed: true, isKeyboardFocused: true)
            ).showsFocusRing
        )
        XCTAssertEqual(FachuanRowState.rest.focusRingWidth, 0)
        XCTAssertEqual(FachuanRowState.hover.focusRingWidth, 0)
        XCTAssertEqual(FachuanRowState.selected.focusRingWidth, 0)
        XCTAssertEqual(FachuanRowState.pressed.focusRingWidth, 0)
    }
}
