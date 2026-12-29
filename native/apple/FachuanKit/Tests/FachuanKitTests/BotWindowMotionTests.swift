import XCTest
@testable import FachuanKitUI

final class BotWindowMotionTests: XCTestCase {
    func testHiddenTabOrOccludedWindowStopsEvenInteractiveMotion() {
        for lowPower in [false, true] {
            for (bot, window) in [(false, true), (true, false), (false, false)] {
                let motion = BotWindowMotion(botVisible: bot, windowVisible: window, lowPower: lowPower)
                XCTAssertEqual(motion, .paused)
                XCTAssertFalse(motion.animatesPet(interacting: true))
                XCTAssertFalse(motion.animatesPet(interacting: false))
            }
        }
    }

    func testLowPowerPreservesInteractionsAndSuspendsIdleMotion() {
        let motion = BotWindowMotion(botVisible: true, windowVisible: true, lowPower: true)
        XCTAssertEqual(motion, .lowPower)
        XCTAssertTrue(motion.animatesPet(interacting: true))
        XCTAssertFalse(motion.animatesPet(interacting: false))
    }

    func testVisibleBotKeepsForegroundAnimation() {
        let motion = BotWindowMotion(botVisible: true, windowVisible: true, lowPower: false)
        XCTAssertEqual(motion, .normal)
        XCTAssertTrue(motion.animatesPet(interacting: true))
        XCTAssertTrue(motion.animatesPet(interacting: false))
    }
}
