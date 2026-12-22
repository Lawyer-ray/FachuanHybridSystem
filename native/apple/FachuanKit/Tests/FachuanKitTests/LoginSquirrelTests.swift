import XCTest
@testable import FachuanKitUI

@MainActor
final class LoginSquirrelTests: XCTestCase {
    func testSidebarBadgeNeverSpreadsTailOnHoverOrTap() {
        // 18pt 角标一展尾就要按 fit 缩到 0.79 倍，悬停会看成整只变小。
        XCTAssertEqual(SquirrelPet.tailSpread(size: 18, curious: true, jump: 0), 0)
        XCTAssertEqual(SquirrelPet.tailSpread(size: 18, curious: false, jump: 0.8), 0)
    }

    func testLargePetStillSpreadsTailForPointerAndTap() {
        XCTAssertEqual(SquirrelPet.tailSpread(size: 80, curious: true, jump: 0), 1)
        XCTAssertEqual(SquirrelPet.tailSpread(size: 80, curious: false, jump: 0.6), 0.6)
        XCTAssertEqual(SquirrelPet.tailSpread(size: 80, curious: false, jump: 0), 0)
    }
}
