import Foundation
import SwiftUI

// 菜单栏休憩剧场 · 左纳乌符文环、浮空灵球与能量光箭/爆散绘制。

extension MenuBarTheatreScenicPainter {
    // MARK: Rune ring

    static func drawZonaiRuneRing(in context: GraphicsContext, linkFrame: CGRect, time: Double, isNight: Bool) {
        let radius = linkFrame.width * 0.25
        let center = CGPoint(
            x: linkFrame.maxX + linkFrame.width * 0.08,
            y: linkFrame.minY + linkFrame.height * 0.34
        )
        let rotation = time * 0.55
        let emerald = MenuBarTheme.emerald
        let gold = isNight ? Color(hex: 0xCDAE72) : Color(hex: 0xBA985C)

        let outerRect = CGRect(x: center.x - radius, y: center.y - radius, width: radius * 2, height: radius * 2)
        context.stroke(Path(ellipseIn: outerRect), with: .color(emerald.opacity(isNight ? 0.22 : 0.17)), lineWidth: 5)
        context.stroke(Path(ellipseIn: outerRect), with: .color(emerald.opacity(isNight ? 0.76 : 0.62)), lineWidth: 1.4)

        let innerRadius = radius * 0.68
        let innerRect = CGRect(x: center.x - innerRadius, y: center.y - innerRadius, width: innerRadius * 2, height: innerRadius * 2)
        context.stroke(Path(ellipseIn: innerRect), with: .color(gold.opacity(0.52)), lineWidth: 1)

        var dashes = Path()
        for index in 0..<12 {
            let start = rotation + Double(index) / 12.0 * 2.0 * .pi
            let end = start + 2.0 * .pi / 12.0 * 0.55
            dashes.addArc(
                center: center,
                radius: radius * 0.84,
                startAngle: .radians(start),
                endAngle: .radians(end),
                clockwise: false
            )
        }
        context.stroke(dashes, with: .color(gold.opacity(0.68)), lineWidth: 1.2)

        for index in 0..<8 {
            let angle = rotation + Double(index) * .pi / 4.0
            let dir = CGPoint(x: CGFloat(cos(angle)), y: CGFloat(sin(angle)))
            let inner = CGPoint(x: center.x + dir.x * radius * 0.86, y: center.y + dir.y * radius * 0.86)
            let outer = CGPoint(x: center.x + dir.x * radius * 1.04, y: center.y + dir.y * radius * 1.04)
            var tick = Path()
            tick.move(to: inner)
            tick.addLine(to: outer)
            context.stroke(tick, with: .color(emerald.opacity(0.68)), lineWidth: 1.2)
            if index % 2 == 0 {
                let diamondCenter = CGPoint(
                    x: center.x + dir.x * radius * 0.74,
                    y: center.y + dir.y * radius * 0.74
                )
                let size = radius * 0.07
                var diamond = Path()
                diamond.move(to: CGPoint(x: diamondCenter.x, y: diamondCenter.y - size))
                diamond.addLine(to: CGPoint(x: diamondCenter.x + size, y: diamondCenter.y))
                diamond.addLine(to: CGPoint(x: diamondCenter.x, y: diamondCenter.y + size))
                diamond.addLine(to: CGPoint(x: diamondCenter.x - size, y: diamondCenter.y))
                diamond.closeSubpath()
                context.fill(diamond, with: .color(gold.opacity(0.82)))
            }
        }

        for index in 0..<3 {
            let base = -rotation * 1.2 + Double(index) * 2.0 * .pi / 3.0
            let arcCenter = CGPoint(
                x: center.x + CGFloat(cos(base)) * radius * 0.34,
                y: center.y + CGFloat(sin(base)) * radius * 0.34
            )
            var swirl = Path()
            swirl.addArc(
                center: arcCenter,
                radius: radius * 0.16,
                startAngle: .radians(base),
                endAngle: .radians(base + 4.2),
                clockwise: false
            )
            context.stroke(swirl, with: .color(emerald.opacity(0.72)), lineWidth: 1.3)
        }

        let coreSize = radius * 0.12
        var core = Path()
        core.move(to: CGPoint(x: center.x, y: center.y - coreSize))
        core.addLine(to: CGPoint(x: center.x + coreSize, y: center.y))
        core.addLine(to: CGPoint(x: center.x, y: center.y + coreSize))
        core.addLine(to: CGPoint(x: center.x - coreSize, y: center.y))
        core.closeSubpath()
        context.stroke(core, with: .color(gold.opacity(0.78)), lineWidth: 1.2)
    }

    // MARK: Orbs / arrows

    private static func orbPosition(_ spec: OrbSpec, size: CGSize, time: Double) -> CGPoint {
        let x = spec.base.x * size.width + spec.ax * CGFloat(sin(time * spec.speed + spec.phase))
        let y = spec.base.y * size.height + spec.ay * CGFloat(cos(time * spec.speed * 0.83 + spec.phase * 1.6))
        return CGPoint(x: x, y: y)
    }

    static func drawOrbs(in context: GraphicsContext, scene: MenuBarTheatreScene) {
        for spec in orbSpecs {
            let point = orbPosition(spec, size: scene.size, time: scene.time)
            let pulse = 0.72 + 0.28 * CGFloat(0.5 + 0.5 * sin(scene.time * 1.7 + spec.phase * 2.3))
            let radius = spec.radius * pulse
            let halo = radius * 3.4
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - halo, y: point.y - halo, width: halo * 2, height: halo * 2)),
                with: .color(MenuBarTheme.emerald.opacity(0.10))
            )
            let glow = radius * 1.9
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - glow, y: point.y - glow, width: glow * 2, height: glow * 2)),
                with: .color(Color(hex: 0xFFE7A1).opacity(0.24))
            )
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - radius, y: point.y - radius, width: radius * 2, height: radius * 2)),
                with: .color(Color(hex: 0xFFF4C8).opacity(0.94))
            )
            let core = radius * 0.42
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - core, y: point.y - core, width: core * 2, height: core * 2)),
                with: .color(Color.white.opacity(0.96))
            )
        }
    }

    static func drawAutoArrow(in context: GraphicsContext, scene: MenuBarTheatreScene, linkFrame: CGRect) {
        guard scene.running, scene.showsOrbs, !orbSpecs.isEmpty else { return }
        let period = 4.6
        let flightDuration = 0.72
        let burstDuration = 0.65
        let cycle = Int(floor(scene.time / period))
        let age = scene.time - Double(cycle) * period
        let index = ((cycle % orbSpecs.count) + orbSpecs.count) % orbSpecs.count
        let target = orbPosition(orbSpecs[index], size: scene.size, time: scene.time)
        let launch = CGPoint(
            x: linkFrame.maxX - linkFrame.width * 0.20,
            y: linkFrame.minY + linkFrame.height * 0.40
        )
        let seed = cycle % 997
        if age < flightDuration {
            let progress = CGFloat(age / flightDuration)
            drawEnergyArrow(in: context, from: launch, to: target, progress: progress, seed: seed, color: MenuBarTheme.emerald)
        } else if age < flightDuration + burstDuration {
            let progress = CGFloat((age - flightDuration) / burstDuration)
            drawBurst(in: context, at: target, progress: progress, seed: seed, color: MenuBarTheme.emerald)
        }
    }

    static func drawClickArrows(in context: GraphicsContext, scene: MenuBarTheatreScene, linkFrame: CGRect) {
        let flightDuration = 0.62
        let burstDuration = 0.62
        let launch = CGPoint(
            x: linkFrame.maxX - linkFrame.width * 0.20,
            y: linkFrame.minY + linkFrame.height * 0.40
        )
        for (index, arrow) in scene.clickArrows.enumerated() {
            let age = scene.time - arrow.start
            guard age >= 0, age < flightDuration + burstDuration else { continue }
            let seed = (index + 31) % 997
            if age < flightDuration {
                let progress = CGFloat(age / flightDuration)
                drawEnergyArrow(in: context, from: launch, to: arrow.target, progress: progress, seed: seed, color: MenuBarTheme.emerald)
            } else {
                let progress = CGFloat((age - flightDuration) / burstDuration)
                drawBurst(in: context, at: arrow.target, progress: progress, seed: seed, color: MenuBarTheme.emerald)
            }
        }
    }

    private static func drawEnergyArrow(
        in context: GraphicsContext,
        from start: CGPoint,
        to target: CGPoint,
        progress: CGFloat,
        seed: Int,
        color: Color
    ) {
        let p = max(0, min(1, progress))
        func point(_ t: CGFloat) -> CGPoint {
            let baseX = start.x + (target.x - start.x) * t
            let baseY = start.y + (target.y - start.y) * t
            let arc = -CGFloat(sin(Double(t) * .pi)) * 18
            return CGPoint(x: baseX, y: baseY + arc)
        }
        let head = point(p)
        let direction = CGVector(dx: target.x - start.x, dy: target.y - start.y)
        let length = max(1, hypot(direction.dx, direction.dy))
        let unit = CGVector(dx: direction.dx / length, dy: direction.dy / length)

        if p > 0.01 {
            for index in 0..<7 {
                let t0 = max(0, p - CGFloat(index + 1) * 0.042)
                let t1 = max(0, p - CGFloat(index) * 0.042)
                guard t1 > t0 else { continue }
                let alpha = (1 - CGFloat(index) / 7) * 0.72
                var segment = Path()
                segment.move(to: point(t0))
                segment.addLine(to: point(t1))
                context.stroke(segment, with: .color(color.opacity(Double(alpha) * 0.35)), lineWidth: 8 * (1 - CGFloat(index) * 0.1))
                context.stroke(segment, with: .color(color.opacity(Double(alpha))), lineWidth: 3.4 * (1 - CGFloat(index) * 0.1))
            }
        }

        for index in 0..<5 {
            let t = max(0, p - CGFloat(index) * 0.07 - 0.02)
            let base = point(t)
            let offsetX = (noise(seed + index * 17) - 0.5) * 18
            let offsetY = (noise(seed + index * 29) - 0.5) * 14
            let radius = 1.6 + noise(seed + index * 13) * 2.2
            let alpha = max(0, 1 - p) * 0.7 * (1 - CGFloat(index) / 6)
            context.fill(
                Path(ellipseIn: CGRect(x: base.x + offsetX - radius, y: base.y + offsetY - radius, width: radius * 2, height: radius * 2)),
                with: .color(color.opacity(Double(alpha)))
            )
        }

        let glow = 13.0
        context.fill(
            Path(ellipseIn: CGRect(x: head.x - glow, y: head.y - glow, width: glow * 2, height: glow * 2)),
            with: .color(color.opacity(0.18))
        )
        let headRadius: CGFloat = 7
        let perp = CGVector(dx: -unit.dy, dy: unit.dx)
        var arrowhead = Path()
        arrowhead.move(to: CGPoint(x: head.x + unit.dx * headRadius * 1.25, y: head.y + unit.dy * headRadius * 1.25))
        arrowhead.addLine(to: CGPoint(x: head.x - unit.dx * headRadius + perp.dx * headRadius * 0.62, y: head.y - unit.dy * headRadius + perp.dy * headRadius * 0.62))
        arrowhead.addLine(to: CGPoint(x: head.x - unit.dx * headRadius * 0.45, y: head.y - unit.dy * headRadius * 0.45))
        arrowhead.addLine(to: CGPoint(x: head.x - unit.dx * headRadius - perp.dx * headRadius * 0.62, y: head.y - unit.dy * headRadius - perp.dy * headRadius * 0.62))
        arrowhead.closeSubpath()
        context.fill(arrowhead, with: .color(Color.white.opacity(0.96)))
        context.stroke(arrowhead, with: .color(color.opacity(0.9)), lineWidth: 1.2)

        let core = 3.2
        context.fill(
            Path(ellipseIn: CGRect(x: head.x - core, y: head.y - core, width: core * 2, height: core * 2)),
            with: .color(Color.white.opacity(0.95))
        )
    }

    private static func drawBurst(
        in context: GraphicsContext,
        at point: CGPoint,
        progress: CGFloat,
        seed: Int,
        color: Color
    ) {
        let p = max(0, min(1, progress))
        guard p > 0 else { return }
        let eased = CGFloat(1 - pow(1 - Double(p), 3))
        let fade = 1 - p
        let ringRadius = 5 + eased * 34
        let ringRect = CGRect(x: point.x - ringRadius, y: point.y - ringRadius, width: ringRadius * 2, height: ringRadius * 2)
        context.stroke(Path(ellipseIn: ringRect), with: .color(color.opacity(Double(fade) * 0.75)), lineWidth: 2.2)
        let innerRadius = ringRadius * 0.55
        let innerRect = CGRect(x: point.x - innerRadius, y: point.y - innerRadius, width: innerRadius * 2, height: innerRadius * 2)
        context.stroke(Path(ellipseIn: innerRect), with: .color(Color.white.opacity(Double(fade) * 0.5)), lineWidth: 1)

        for index in 0..<14 {
            let angle = Double(index) / 14.0 * 2.0 * .pi + Double(noise(seed + index)) * 0.7
            let distance = 5 + eased * (18 + 28 * noise(seed + index * 5 + 3))
            let particleX = point.x + CGFloat(cos(angle)) * distance
            let particleY = point.y + CGFloat(sin(angle)) * distance
            let radius = (1.1 + 2.2 * noise(seed + index * 7)) * fade
            let rect = CGRect(x: particleX - radius, y: particleY - radius, width: radius * 2, height: radius * 2)
            let particleColor = index % 3 == 0 ? Color.white : color
            context.fill(Path(ellipseIn: rect), with: .color(particleColor.opacity(Double(fade))))
        }

        let core = max(0, 8 * (1 - p))
        if core > 0.1 {
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - core, y: point.y - core, width: core * 2, height: core * 2)),
                with: .color(Color.white.opacity(Double(fade)))
            )
        }
    }
}
