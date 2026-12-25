import Foundation
import SwiftUI

// 菜单栏休憩剧场 · 昼夜天空环境层（日光柱、流云、银杏叶、萤火虫、流星）与确定性噪声。

struct MenuBarTheatreScene {
    let size: CGSize
    let time: Double
    let running: Bool
    let isNight: Bool
    let isActive: Bool
    let showsOrbs: Bool
    let clickArrows: [MenuBarTheatreClickArrow]
}

enum MenuBarTheatreScenicPainter {
    struct OrbSpec {
        let base: CGPoint
        let ax: CGFloat
        let ay: CGFloat
        let speed: Double
        let phase: Double
        let radius: CGFloat
    }

    static let orbSpecs: [OrbSpec] = [
        OrbSpec(base: CGPoint(x: 0.38, y: 0.30), ax: 22, ay: 14, speed: 0.42, phase: 0.2, radius: 6.5),
        OrbSpec(base: CGPoint(x: 0.54, y: 0.23), ax: 18, ay: 16, speed: 0.36, phase: 1.7, radius: 5.5),
        OrbSpec(base: CGPoint(x: 0.68, y: 0.34), ax: 24, ay: 12, speed: 0.48, phase: 2.8, radius: 7.0),
        OrbSpec(base: CGPoint(x: 0.47, y: 0.45), ax: 16, ay: 14, speed: 0.33, phase: 4.1, radius: 5.0),
        OrbSpec(base: CGPoint(x: 0.79, y: 0.22), ax: 14, ay: 10, speed: 0.40, phase: 5.2, radius: 5.8),
    ]

    static func draw(in context: GraphicsContext, scene: MenuBarTheatreScene) {
        if scene.isNight {
            drawNightAmbient(in: context, scene: scene)
        } else {
            drawDayAmbient(in: context, scene: scene)
        }
        let linkFrame = MenuBarTheatreLayout.linkFrame(isActive: scene.isActive)
        drawZonaiRuneRing(in: context, linkFrame: linkFrame, time: scene.time, isNight: scene.isNight)
        if scene.showsOrbs {
            drawOrbs(in: context, scene: scene)
            drawAutoArrow(in: context, scene: scene, linkFrame: linkFrame)
        }
        drawClickArrows(in: context, scene: scene, linkFrame: linkFrame)
    }

    // MARK: Day

    private static func drawDayAmbient(in context: GraphicsContext, scene: MenuBarTheatreScene) {
        drawSunShafts(in: context, size: scene.size, time: scene.time)
        drawClouds(in: context, size: scene.size, time: scene.time)
        drawGinkgoLeaves(in: context, size: scene.size, time: scene.time)
    }

    private static func drawSunShafts(in context: GraphicsContext, size: CGSize, time: Double) {
        let width = size.width
        let height = size.height
        let slant = width * 0.42
        let specs: [(top: CGFloat, topWidth: CGFloat, opacity: Double)] = [
            (width * 0.04, width * 0.15, 0.13),
            (width * 0.25, width * 0.18, 0.10),
            (width * 0.52, width * 0.15, 0.12),
            (width * 0.73, width * 0.12, 0.08),
        ]
        for (index, spec) in specs.enumerated() {
            let shimmer = 0.72 + 0.28 * (0.5 + 0.5 * sin(time * 0.38 + Double(index) * 1.7))
            let alpha = spec.opacity * shimmer
            let topLeft = CGPoint(x: spec.top, y: -height * 0.08)
            let topRight = CGPoint(x: spec.top + spec.topWidth, y: -height * 0.08)
            let bottomRight = CGPoint(x: spec.top + spec.topWidth + slant, y: height * 1.08)
            let bottomLeft = CGPoint(x: spec.top + slant, y: height * 1.08)
            var shaft = Path()
            shaft.move(to: topLeft)
            shaft.addLine(to: topRight)
            shaft.addLine(to: bottomRight)
            shaft.addLine(to: bottomLeft)
            shaft.closeSubpath()
            context.fill(
                shaft,
                with: .linearGradient(
                    Gradient(colors: [
                        Color(hex: 0xFFF3C9).opacity(alpha),
                        Color(hex: 0xFFE7A6).opacity(alpha * 0.38),
                        .clear,
                    ]),
                    startPoint: CGPoint(x: (topLeft.x + topRight.x) / 2, y: 0),
                    endPoint: CGPoint(x: (bottomLeft.x + bottomRight.x) / 2, y: height)
                )
            )
        }
    }

    private static func drawClouds(in context: GraphicsContext, size: CGSize, time: Double) {
        let width = size.width
        let height = size.height
        let travel = width + 280
        for index in 0..<4 {
            let n = Double(index)
            let speed = CGFloat(4.5 + n * 1.8)
            let rawX = CGFloat(n * 0.27) * travel + CGFloat(time) * speed
            let x = rawX.truncatingRemainder(dividingBy: travel) - 140
            let y = height * CGFloat(0.10 + 0.082 * n) + 5 * CGFloat(sin(time * 0.22 + n))
            let scale = CGFloat(0.72 + 0.18 * sin(n * 1.9))
            let alpha = 0.15 + 0.06 * (0.5 + 0.5 * sin(time * 0.17 + n))
            var cloud = Path()
            cloud.addEllipse(in: CGRect(x: x, y: y, width: 128 * scale, height: 36 * scale))
            cloud.addEllipse(in: CGRect(x: x + 42 * scale, y: y - 24 * scale, width: 98 * scale, height: 56 * scale))
            cloud.addEllipse(in: CGRect(x: x + 102 * scale, y: y - 8 * scale, width: 108 * scale, height: 42 * scale))
            context.fill(cloud, with: .color(Color.white.opacity(alpha)))
        }
    }

    private static func drawGinkgoLeaves(in context: GraphicsContext, size: CGSize, time: Double) {
        let width = size.width
        let height = size.height
        let gold = Color(hex: 0xE9B84C)
        let lightGold = Color(hex: 0xF6D472)
        let stemColor = Color(hex: 0xA97828)
        for index in 0..<14 {
            let n = Double(index)
            let fallSpeed = 14.0 + 15.0 * Double(noise(index + 11))
            let fallSpan = height + 80
            let baseX = noise(index + 3) * (width + 60) - 30
            let fall = (noise(index + 7) * Double(fallSpan) + time * fallSpeed).truncatingRemainder(dividingBy: Double(fallSpan))
            let sway = 24.0 * sin(time * (0.75 + 0.5 * Double(noise(index + 21))) + n * 1.7)
            let x = baseX + CGFloat(sway)
            let y = CGFloat(fall) - 40
            let rotation = time * (0.45 + 0.65 * Double(noise(index + 41))) + n
            let leafSize = CGFloat(7.0 + 5.0 * noise(index + 51))
            let alpha = 0.52 + 0.32 * Double(noise(index + 61))
            var leaf = context
            leaf.translateBy(x: x, y: y)
            leaf.rotate(by: .radians(rotation))
            leaf.fill(ginkgoLeafPath(size: leafSize), with: .color((index % 3 == 0 ? lightGold : gold).opacity(alpha)))
            var stem = Path()
            stem.move(to: .zero)
            stem.addLine(to: CGPoint(x: 0, y: leafSize * 0.75))
            leaf.stroke(stem, with: .color(stemColor.opacity(alpha * 0.7)), lineWidth: 1)
        }
    }

    private static func ginkgoLeafPath(size: CGFloat) -> Path {
        var path = Path()
        path.move(to: .zero)
        path.addLine(to: CGPoint(x: -size * 0.58, y: -size * 0.55))
        path.addQuadCurve(
            to: CGPoint(x: -size * 0.30, y: -size * 0.98),
            control: CGPoint(x: -size * 0.58, y: -size * 0.90)
        )
        path.addQuadCurve(
            to: .zero,
            control: CGPoint(x: -size * 0.12, y: -size * 0.62)
        )
        path.addQuadCurve(
            to: CGPoint(x: size * 0.30, y: -size * 0.98),
            control: CGPoint(x: size * 0.12, y: -size * 0.62)
        )
        path.addQuadCurve(
            to: CGPoint(x: size * 0.58, y: -size * 0.55),
            control: CGPoint(x: size * 0.58, y: -size * 0.90)
        )
        path.closeSubpath()
        return path
    }

    // MARK: Night

    private static func drawNightAmbient(in context: GraphicsContext, scene: MenuBarTheatreScene) {
        drawFireflies(in: context, size: scene.size, time: scene.time)
        drawShootingStar(in: context, size: scene.size, time: scene.time, running: scene.running)
    }

    private static func drawFireflies(in context: GraphicsContext, size: CGSize, time: Double) {
        let width = size.width
        let height = size.height
        for index in 0..<20 {
            let n = Double(index)
            let baseX = CGFloat(noise(index + 101)) * width
            let baseY = height * CGFloat(0.24 + 0.64 * noise(index + 131))
            let x = baseX + CGFloat(30.0 * sin(time * (0.35 + 0.35 * Double(noise(index + 151))) + n * 2.1))
            let y = baseY + CGFloat(20.0 * cos(time * (0.27 + 0.30 * Double(noise(index + 171))) + n * 1.3))
            let pulse = 0.35 + 0.65 * (0.5 + 0.5 * sin(time * (1.2 + 1.4 * Double(noise(index + 191))) + n * 3.1))
            let radius = CGFloat(1.4 + 1.8 * noise(index + 211))
            let outer = radius * 3.6
            context.fill(
                Path(ellipseIn: CGRect(x: x - outer, y: y - outer, width: outer * 2, height: outer * 2)),
                with: .color(MenuBarTheme.emerald.opacity(0.10 * pulse))
            )
            let glow = radius * 1.9
            context.fill(
                Path(ellipseIn: CGRect(x: x - glow, y: y - glow, width: glow * 2, height: glow * 2)),
                with: .color(MenuBarTheme.emerald.opacity(0.26 * pulse))
            )
            context.fill(
                Path(ellipseIn: CGRect(x: x - radius, y: y - radius, width: radius * 2, height: radius * 2)),
                with: .color(MenuBarTheme.emerald.opacity(0.86 * pulse))
            )
            let core = radius * 0.38
            context.fill(
                Path(ellipseIn: CGRect(x: x - core, y: y - core, width: core * 2, height: core * 2)),
                with: .color(Color.white.opacity(0.78 * pulse))
            )
        }
    }

    private static func drawShootingStar(in context: GraphicsContext, size: CGSize, time: Double, running: Bool) {
        guard running else { return }
        let period = 8.5
        let cycle = Int(floor(time / period))
        guard cycle % 2 == 0 else { return }
        let age = time - Double(cycle) * period
        let duration = 0.75
        guard age >= 0, age <= duration else { return }
        let progress = CGFloat(age / duration)
        let width = size.width
        let height = size.height
        let seed = cycle % 997
        let start = CGPoint(
            x: width * (0.16 + 0.24 * noise(seed + 17)),
            y: height * (0.07 + 0.08 * noise(seed + 29))
        )
        let end = CGPoint(x: start.x + width * 0.42, y: start.y + height * 0.24)
        let head = CGPoint(
            x: start.x + (end.x - start.x) * progress,
            y: start.y + (end.y - start.y) * progress
        )
        let tail = CGPoint(
            x: head.x - (end.x - start.x) * 0.34,
            y: head.y - (end.y - start.y) * 0.34
        )
        let alpha = CGFloat(sin(.pi * Double(progress)))
        var streak = Path()
        streak.move(to: tail)
        streak.addLine(to: head)
        context.stroke(
            streak,
            with: .linearGradient(
                Gradient(colors: [.clear, MenuBarTheme.emerald.opacity(Double(alpha))]),
                startPoint: tail,
                endPoint: head
            ),
            lineWidth: 2.4
        )
        let glow = 9.0
        context.fill(
            Path(ellipseIn: CGRect(x: head.x - glow, y: head.y - glow, width: glow * 2, height: glow * 2)),
            with: .color(MenuBarTheme.emerald.opacity(Double(alpha) * 0.18))
        )
        let core = 2.2
        context.fill(
            Path(ellipseIn: CGRect(x: head.x - core, y: head.y - core, width: core * 2, height: core * 2)),
            with: .color(Color.white.opacity(Double(alpha) * 0.92))
        )
    }

    // MARK: Deterministic noise

    static func noise(_ value: Int) -> CGFloat {
        let x = sin(Double(value) * 12.9898 + 4.1414) * 43758.5453
        return CGFloat(x - floor(x))
    }
}
