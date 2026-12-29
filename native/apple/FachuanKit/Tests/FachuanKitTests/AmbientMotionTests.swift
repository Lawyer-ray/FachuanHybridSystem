import XCTest
import QuartzCore
@testable import FachuanKitUI

/// AmbientMotion（Core Animation 驱动的 StreamingDots）纯值测试：
/// 相位/时长与旧 `StreamingDots.opacity` 共真源、Reduce Motion 静态常量、几何、CA 动画属性。
@MainActor
final class AmbientMotionTests: XCTestCase {
    // MARK: 1. 几何常量：3 个点、直径 4、间距 3

    func testAmbientDotGeometryConstants() {
        XCTAssertEqual(AmbientDotGeometry.dotCount, 3)
        XCTAssertEqual(AmbientDotGeometry.dotDiameter, 4)
        XCTAssertEqual(AmbientDotGeometry.dotSpacing, 3)
        XCTAssertEqual(AmbientDotGeometry.totalWidth, 18, accuracy: 1e-9)

        for index in 0..<AmbientDotGeometry.dotCount {
            let frame = AmbientDotGeometry.dotFrame(index: index)
            XCTAssertEqual(frame.width, 4, accuracy: 1e-9)
            XCTAssertEqual(frame.height, 4, accuracy: 1e-9)
            XCTAssertEqual(frame.minX, CGFloat(index) * 7, accuracy: 1e-9)
            XCTAssertEqual(frame.minY, 0, accuracy: 1e-9)
            // 相邻两点间隙恰为 3pt
            if index > 0 {
                let previous = AmbientDotGeometry.dotFrame(index: index - 1)
                XCTAssertEqual(frame.minX - previous.maxX, 3, accuracy: 1e-9)
            }
            let center = AmbientDotGeometry.dotCenter(index: index)
            XCTAssertEqual(center.x, frame.midX, accuracy: 1e-9)
            XCTAssertEqual(center.y, frame.midY, accuracy: 1e-9)
        }
    }

    // MARK: 2. 相位/时长常量与旧 StreamingDots.opacity 数学对齐

    func testAmbientDotMotionTimingMatchesLegacyContract() {
        // 旧实现：1.6Hz（周期 0.625s），相邻点相位差 0.28，半周期 0.3125s，相位延迟 0.175s。
        XCTAssertEqual(AmbientDotMotion.period, 0.625, accuracy: 1e-12)
        XCTAssertEqual(AmbientDotMotion.phaseRate, 1.6, accuracy: 1e-12)
        XCTAssertEqual(AmbientDotMotion.phaseStep, 0.28, accuracy: 1e-12)
        XCTAssertEqual(AmbientDotMotion.autoreverseDuration, 0.3125, accuracy: 1e-12)
        XCTAssertEqual(AmbientDotMotion.phaseDelay, 0.175, accuracy: 1e-12)
        XCTAssertEqual(AmbientDotMotion.period * AmbientDotMotion.phaseRate, 1.0, accuracy: 1e-12)
        XCTAssertEqual(AmbientDotMotion.phaseDelay, AmbientDotMotion.period * AmbientDotMotion.phaseStep, accuracy: 1e-12)
    }

    func testAmbientDotMotionPhaseAndOpacityMatchStreamingDots() {
        // 与旧公式逐点比对：0.25 + 0.75 * max(0, sin(((t*1.6 - i*0.28) mod 1) * pi))
        let samples: [TimeInterval] = [0, 0.05, 0.13, 0.37, 1.23, 2.5, 10, 1000.17]
        for index in 0..<3 {
            for time in samples {
                let legacyPhase = (time * 1.6 - Double(index) * 0.28).truncatingRemainder(dividingBy: 1)
                let legacy = 0.25 + 0.75 * max(0, sin(legacyPhase * .pi))
                XCTAssertEqual(
                    AmbientDotMotion.opacity(index: index, time: time, reduceMotion: false),
                    legacy,
                    accuracy: 1e-12
                )
                XCTAssertEqual(
                    StreamingDots.opacity(index: index, time: time, reduceMotion: false),
                    legacy,
                    accuracy: 1e-12
                )
            }
        }
    }

    func testNormalizedPhaseStaysInUnitRangeAndMatchesBeginTime() {
        for index in 0..<3 {
            for time in [0.0, 0.07, 0.3, 0.625, 1000.0, 1000.17] as [TimeInterval] {
                let normalized = AmbientDotMotion.normalizedPhase(index: index, time: time)
                XCTAssertGreaterThanOrEqual(normalized, 0)
                XCTAssertLessThan(normalized, 1)

                // beginTime 把墙钟相位归零：wall - normalized * period 正好是周期边界。
                let begin = AmbientDotMotion.beginTime(index: index, wallTime: time)
                XCTAssertEqual(
                    AmbientDotMotion.normalizedPhase(index: index, time: begin),
                    0.0,
                    accuracy: 1e-6,
                    "beginTime 应落在周期起点（index=\(index) time=\(time)）"
                )
                XCTAssertLessThanOrEqual(begin, time)
                XCTAssertGreaterThan(begin, time - AmbientDotMotion.period)
            }
        }
    }

    // MARK: 3. Reduce Motion 静态分支常量

    func testReduceMotionLocksStaticOpacityAndConstants() {
        XCTAssertEqual(AmbientDotMotion.reduceMotionOpacity, 0.55, accuracy: 1e-12)
        XCTAssertEqual(AmbientDotMotion.minOpacity, 0.25, accuracy: 1e-12)
        XCTAssertEqual(AmbientDotMotion.maxOpacity, 1.0, accuracy: 1e-12)
        for index in 0..<3 {
            for time in [0.0, 0.13, 2.5, 10.0] as [TimeInterval] {
                XCTAssertEqual(
                    AmbientDotMotion.opacity(index: index, time: time, reduceMotion: true),
                    0.55,
                    accuracy: 1e-12
                )
            }
        }
    }

    // MARK: 4. CA 动画属性与 apply 状态

    func testOpacityAnimationPropertiesMatchAmbientBudget() {
        let wallTime: CFTimeInterval = 1000.4
        let animation = AmbientDotAnimationFactory.makeOpacityAnimation(index: 1, wallTime: wallTime)
        XCTAssertEqual(animation.keyPath, "opacity")
        XCTAssertEqual((animation.fromValue as? Double) ?? -1, 0.25, accuracy: 1e-12)
        XCTAssertEqual((animation.toValue as? Double) ?? -1, 1.0, accuracy: 1e-12)
        XCTAssertEqual(animation.duration, 0.3125, accuracy: 1e-12)
        XCTAssertTrue(animation.autoreverses)
        XCTAssertEqual(animation.repeatCount, .infinity)
        XCTAssertFalse(animation.isRemovedOnCompletion)
        XCTAssertEqual(animation.fillMode, .both)
        XCTAssertEqual(animation.preferredFrameRateRange.minimum, 10)
        XCTAssertEqual(animation.preferredFrameRateRange.maximum, 30)
        XCTAssertEqual(animation.preferredFrameRateRange.preferred ?? 0, 30, accuracy: 1e-6)
        // 相位偏移：三个点的 beginTime 各差 0.175s（mod period）
        let previous = AmbientDotAnimationFactory.makeOpacityAnimation(index: 0, wallTime: wallTime)
        var delta = animation.beginTime - previous.beginTime
        delta = delta.truncatingRemainder(dividingBy: AmbientDotMotion.period)
        if delta < 0 { delta += AmbientDotMotion.period }
        XCTAssertEqual(delta, AmbientDotMotion.phaseDelay, accuracy: 1e-6)
    }

    func testApplyAndRemoveAnimationsOnLayers() {
        let layers = (0..<AmbientDotGeometry.dotCount).map { _ in CALayer() }
        XCTAssertEqual(AmbientDotAnimationFactory.animationKey(for: 0), "fachuan.ambient.streaming-dot.0")

        // Reduce Motion：不挂动画，静态 0.55。
        AmbientDotAnimationFactory.apply(to: layers, reduceMotion: true)
        for (index, layer) in layers.enumerated() {
            XCTAssertNil(layer.animation(forKey: AmbientDotAnimationFactory.animationKey(for: index)))
            XCTAssertEqual(layer.opacity, 0.55, accuracy: 1e-6)
        }

        // 正常态：每个点挂上 opacity 无限循环动画。
        AmbientDotAnimationFactory.apply(to: layers, reduceMotion: false)
        for (index, layer) in layers.enumerated() {
            let animation = layer.animation(forKey: AmbientDotAnimationFactory.animationKey(for: index))
            XCTAssertTrue(animation is CABasicAnimation)
            XCTAssertEqual(animation?.repeatCount, .infinity)
        }

        // 移除后不残留。
        AmbientDotAnimationFactory.removeAnimations(from: layers)
        for (index, layer) in layers.enumerated() {
            XCTAssertNil(layer.animation(forKey: AmbientDotAnimationFactory.animationKey(for: index)))
        }
    }
}
