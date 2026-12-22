import XCTest
@testable import FachuanKitUI

final class ForestWorldTests: XCTestCase {
    private let map = ForestMap(size: CGSize(width: 800, height: 960), seed: 2026354, hour: 12)

    private func advance(_ world: inout ForestWorld, frames: Int) {
        for _ in 0..<frames { world.advance(by: 1.0 / 60, in: map) }
    }

    func testNormalPounceKeepsCurledTail() {
        var world = ForestWorld(map: map)
        let resting = world.head(in: map)
        advance(&world, frames: 74)
        XCTAssertEqual(world.mood, .running)
        XCTAssertGreaterThan(world.pounce, 0.95)
        XCTAssertEqual(world.tailSpread, 0)
        XCTAssertLessThan(world.head(in: map).x - world.feet.x, resting.x - map.size.width / 2)
        XCTAssertLessThan(ForestPose(world, unit: map.unit).tail.plume.boundingRect.maxX, 275)
    }

    func testPettingOpensFromRestAndReversesWithoutRestarting() {
        var world = ForestWorld(map: map)
        let curled = ForestPose(world, unit: map.unit).tail.plume.boundingRect.maxX
        for _ in 0..<2 {
            world.point(at: world.head(in: map))
            for _ in 0..<60 {
                let previous = world.tailSpread
                advance(&world, frames: 1)
                XCTAssertTrue((0...0.041).contains(world.tailSpread - previous))
                let tail = ForestPose(world, unit: map.unit).tail
                // 下巴与尾根之间应始终有颜色，不露出背景。
                let underChin = CGPoint(x: 145, y: 171)
                XCTAssertTrue(tail.plume.contains(underChin) || tail.wrap.contains(underChin))
            }
            XCTAssertEqual(world.mood, .cuddling)
            XCTAssertEqual(world.pounce, 0)
            XCTAssertEqual(world.tailSpread, 1)
            XCTAssertGreaterThan(ForestPose(world, unit: map.unit).tail.plume.boundingRect.maxX, curled + 50)
            world.point(at: nil)
            advance(&world, frames: 16)
            XCTAssertTrue((0.4...0.8).contains(world.tailSpread))
        }
        advance(&world, frames: 25)
        XCTAssertEqual(world.tailSpread, 0)
        XCTAssertEqual(world.mood, .idle)
    }

    func testExtendedTipIsTappableAndAirborneTapDoesNotStackImpulse() {
        var world = ForestWorld(map: map)
        world.point(at: world.head(in: map))
        advance(&world, frames: 35)
        let pose = ForestPose(world, unit: map.unit)
        let tail = CGPoint(x: 270, y: 90).applying(pose.scene)
        world.tap(tail, in: map)
        XCTAssertNil(world.acorn)
        XCTAssertLessThan(world.vertical, 0)
        world.point(at: nil)
        advance(&world, frames: 10)
        let velocity = world.vertical
        world.tap(world.head(in: map), in: map)
        XCTAssertEqual(velocity, world.vertical)
        advance(&world, frames: 34)
        XCTAssertEqual(world.vertical, 0)
        XCTAssertEqual(world.feet.y, map.ground)
    }

    func testTurnAndBothEdgesKeepSingleFullWidthSilhouetteInsideScene() {
        for size in [CGSize(width: 452, height: 600), CGSize(width: 936, height: 1080), CGSize(width: 860, height: 640)] {
            let m = ForestMap(size: size, seed: map.seed, hour: 18)
            var world = ForestWorld(map: m)
            for x in [size.width, 0, size.width] {
                world.point(at: CGPoint(x: x, y: 0))
                var passedFront = false
                for _ in 0..<160 {
                    world.advance(by: 1.0 / 60, in: m)
                    if abs(world.turn) < 0.09 { passedFront = true }
                    let pose = ForestPose(world, unit: m.unit)
                    let tail = pose.tail.plume.boundingRect.applying(pose.scene)
                    XCTAssertGreaterThan(tail.width, m.unit * 0.33)
                    XCTAssertGreaterThanOrEqual(tail.minX, 0)
                    XCTAssertLessThanOrEqual(tail.maxX, size.width)
                    XCTAssertTrue(pose.contains(world.head(in: m)))
                }
                XCTAssertTrue(passedFront)
                XCTAssertEqual(world.feet.x, m.reachable(x), accuracy: 0.001)
                XCTAssertEqual(world.feet.y, m.surface(at: world.feet.x))
            }
        }
    }

    func testPerchLandingAndNextGroundAcornSprouts() {
        for perch in map.perches {
            var world = ForestWorld(map: map)
            world.tap(CGPoint(x: perch.x, y: map.size.height), in: map)
            advance(&world, frames: 29)
            XCTAssertEqual(world.tailSpread, 1)
            XCTAssertNotNil(world.acorn)
            advance(&world, frames: 48)
            XCTAssertEqual(world.feet.x, perch.x, accuracy: 0.001)
            XCTAssertEqual(world.feet.y, map.ground - perch.height)
            XCTAssertEqual(world.mood, .eating)
            world.tap(CGPoint(x: map.size.width * 0.5, y: map.size.height), in: map)
            advance(&world, frames: 75)
            XCTAssertEqual(world.mood, .digging)
            advance(&world, frames: 73)
            XCTAssertEqual(world.sprouts.count, 1)
            XCTAssertEqual(world.sprouts.first?.point.y, map.ground)
        }
    }

    func testSettleCancelsFlightFruitAndPointerAndResizeUsesNewGround() {
        var world = ForestWorld(map: map)
        let water = CGPoint(x: map.lake.midX, y: map.lake.midY)
        world.tap(water, in: map)
        world.tap(map.trees[2].crown, in: map)
        world.point(at: water)
        advance(&world, frames: 18)
        XCTAssertNotNil(world.shake)
        XCTAssertNotNil(world.acorn)
        XCTAssertFalse(world.ripples.isEmpty)
        XCTAssertGreaterThan(world.tailSpread, 0)
        world.settle(in: map)
        XCTAssertNil(world.cursor)
        XCTAssertNil(world.acorn)
        XCTAssertNil(world.shake)
        XCTAssertTrue(world.ripples.isEmpty)
        XCTAssertEqual(world.gaze, .zero)
        XCTAssertEqual(world.tailSpread, 0)
        XCTAssertEqual(world.pounce, 0)
        XCTAssertEqual(world.mood, .idle)
        XCTAssertFalse(world.isActive)
        world.tap(world.head(in: map), in: map)
        advance(&world, frames: 5)
        XCTAssertLessThan(world.vertical, 0)
        let small = ForestMap(size: CGSize(width: 412, height: 600), seed: map.seed, hour: 18)
        world.resize(from: map.size, to: small)
        XCTAssertEqual(world.feet.y, small.surface(at: world.feet.x))
        XCTAssertEqual(world.vertical, 0)
        XCTAssertEqual(world.tailSpread, 0)
    }

    func testSleepCanBeInterruptedByPetting() {
        var world = ForestWorld(map: map)
        for _ in 0..<1800 where world.mood != .sleeping { advance(&world, frames: 1) }
        XCTAssertEqual(world.mood, .sleeping)
        world.point(at: world.head(in: map))
        advance(&world, frames: 5)
        XCTAssertEqual(world.mood, .cuddling)
        XCTAssertGreaterThan(world.tailSpread, 0)
    }

    func testPineDropsFruitFromTappedBranchOnEitherShore() throws {
        for seed in [map.seed, map.seed + 1] {
            let m = ForestMap(size: map.size, seed: seed, hour: 18)
            let pine = try XCTUnwrap(m.trees.first { !$0.boughs.isEmpty })
            var world = ForestWorld(map: m)
            let bough = try XCTUnwrap(pine.boughs.first { $0.tip.y > -pine.height * 0.5 })
            let tip = CGPoint(x: pine.foot.x + pine.inward * bough.tip.x, y: pine.foot.y + bough.tip.y)
            XCTAssertNotEqual(tip, pine.crown)
            world.tap(tip, in: m)
            XCTAssertEqual(world.shake?.source, tip)
            XCTAssertEqual(world.acorn?.source, tip)
            let end = try XCTUnwrap(world.acorn?.destination)
            XCTAssertGreaterThan((end.x - tip.x) * pine.inward, 0)
            for _ in 0..<75 { world.advance(by: 1.0 / 60, in: m) }
            XCTAssertEqual(world.mood, .eating)
            XCTAssertEqual(world.feet.x, end.x, accuracy: 0.001)
            XCTAssertEqual(world.feet.y, m.surface(at: end.x))
        }
    }

    func testOnlyExposedWaterRespondsToTaps() {
        for seed in [map.seed, map.seed + 1] {
            let m = ForestMap(size: map.size, seed: seed, hour: 9)
            let bank = m.coast.banks[0]
            let x = bank.foot.x + bank.span * 0.54
            let cape = CGPoint(x: x, y: bank.foot.y - 1)
            let lake = CGPoint(x: x, y: bank.foot.y + 1)
            let beach = CGPoint(x: x, y: m.shore(x) + 3)
            XCTAssertTrue(bank.outline.contains(cape))
            XCTAssertTrue(m.coast.land.contains(beach))
            for point in [cape, beach] {
                XCTAssertTrue(m.lake.contains(point))
                var world = ForestWorld(map: m)
                world.tap(point, in: m)
                XCTAssertTrue(world.ripples.isEmpty)
                XCTAssertNotNil(world.acorn)
            }
            var world = ForestWorld(map: m)
            world.tap(lake, in: m)
            XCTAssertEqual(world.ripples.first?.point, lake)
            XCTAssertNil(world.acorn)
        }
    }

    func testDayAndNightChangeLightNotTerrain() {
        let night = ForestMap(size: map.size, seed: map.seed, hour: 23)
        XCTAssertEqual(map.ridges, night.ridges)
        XCTAssertEqual(map.coast.water, night.coast.water)
        XCTAssertEqual(map.trees.map(\.foot), night.trees.map(\.foot))
        XCTAssertEqual(map.trees.map(\.crown), night.trees.map(\.crown))
        XCTAssertFalse(map.light.moon)
        XCTAssertTrue(night.light.moon)
        XCTAssertNotEqual(map.palette.skyTop, night.palette.skyTop)
        XCTAssertEqual(ForestPalette.at(hour: 0).skyTop, ForestPalette.at(hour: 24).skyTop)
    }
}
