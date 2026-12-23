import XCTest
@testable import FachuanKitUI

@MainActor
final class StreamingDotsTests: XCTestCase {
    func testReduceMotionLocksConstantOpacity() {
        let samples: [TimeInterval] = [0, 0.13, 0.37, 1.23, 2.5, 10]
        for index in 0..<3 {
            for time in samples {
                XCTAssertEqual(
                    StreamingDots.opacity(index: index, time: time, reduceMotion: true),
                    0.55,
                    accuracy: 1e-9
                )
            }
        }
    }

    func testNormalMotionStaysInUnitRangeAndVaries() {
        var distinct: Set<Int> = []
        for index in 0..<3 {
            for step in 0...20 {
                let value = StreamingDots.opacity(index: index, time: Double(step) * 0.05, reduceMotion: false)
                XCTAssertGreaterThanOrEqual(value, 0.25 - 1e-9)
                XCTAssertLessThanOrEqual(value, 1.0 + 1e-9)
                distinct.insert(Int((value * 1000).rounded()))
            }
        }
        XCTAssertGreaterThan(distinct.count, 1, "正常态应随时间变化")
    }

    func testNormalMotionIsPeriodic() {
        // phase = (t * 1.6 - index * 0.28) mod 1，周期为 1 / 1.6 = 0.625s。
        // 取实际运行量级的时间（正的截断余数），避开 t≈0 时负相位被 max(0, …) 夹到 0.25 的起始段。
        for index in 0..<3 {
            for time in [1000.0, 1000.17, 1000.63] {
                XCTAssertEqual(
                    StreamingDots.opacity(index: index, time: time + 0.625, reduceMotion: false),
                    StreamingDots.opacity(index: index, time: time, reduceMotion: false),
                    accuracy: 1e-6
                )
            }
        }
    }
}
