import SwiftUI

/// 松鼠身边的一颗小星星划进松林，落到湖面时散开成涟漪。
struct LoginStarfall {
    let layout: LandscapeLayout
    let time: Double
    private let gold = Color(red: 1, green: 0.78, blue: 0.35)

    func orbit(in context: GraphicsContext, around center: CGPoint, foreground: Bool) {
        let side = layout.side
        var ring = context
        ring.translateBy(x: center.x, y: center.y + 0.1 * side)
        ring.rotate(by: .degrees(-12 + 3 * sin(time * 0.56)))
        let rx = side * 0.84
        let ry = side * 0.18
        if !foreground {
            let sweep = Path(ellipseIn: CGRect(x: -rx, y: -ry, width: 2 * rx, height: 2 * ry))
            ring.stroke(sweep, with: .color(gold.opacity(0.32)), lineWidth: 0.9)
        }
        for i in 0..<2 {
            let a = 0.64 * time + Double(i) * .pi
            guard (sin(a) >= 0) == foreground else { continue }
            let star = CGPoint(x: rx * cos(a), y: ry * sin(a))
            ring.twinkle(at: star, radius: side * (i == 0 ? 0.063 : 0.032), intensity: 1)
        }
    }

    func embers(in context: GraphicsContext) {
        let size = layout.size
        for i in 1...28 {
            let n = Double(i)
            let age = (n * 0.72 + time * (0.051 + 0.016 * sin(n))).truncatingRemainder(dividingBy: 1)
            let drift = sin(time * 0.75 + n) * 12
            let x = (n * 0.618).truncatingRemainder(dividingBy: 1) * size.width + drift
            let y = (1 - age * 0.36) * size.height
            let radius = i.isMultiple(of: 4) ? 2.2 : 1.2
            let intensity = sin(age * .pi) * (0.7 + 0.3 * cos(n + time * 2))
            let p = CGPoint(x: x, y: y)
            context.glow(at: p, radius: radius * 5, color: gold.opacity(0.42 * intensity))
            let dot = CGRect(x: x - radius, y: y - radius, width: 2 * radius, height: 2 * radius)
            context.fill(Path(ellipseIn: dot), with: .color(gold.opacity(intensity)))
        }
    }

    func launch(in context: GraphicsContext, from tap: CGPoint, elapsed: Double) {
        let side = layout.side
        let center = layout.center
        let near = hypot(tap.x - center.x, tap.y - center.y) < 0.8 * side
        let source = near ? CGPoint(x: center.x + side * 0.33, y: center.y - side * 0.36) : tap
        let pond = layout.point(0.54, 0.82)
        let onLake = abs(tap.x - pond.x) < layout.backdrop.width * 0.14
            && abs(tap.y - pond.y) < layout.backdrop.height * 0.064
        if onLake {
            splash(in: context, at: tap, elapsed: elapsed)
            return
        }
        let duration = 1.18
        let target = layout.point(0.54 + 0.06 * sin(tap.x / 56), 0.815)
        if elapsed < duration + 0.23 {
            let direction: CGFloat = source.x < center.x ? -1 : 1
            let sway = min(side * 0.86, min(source.x, layout.size.width - source.x) * 0.8)
            let height = min(side * 0.64, max(0, source.y - 12))
            for i in 0..<18 {
                let t = (elapsed - Double(i) * 0.013) / duration
                guard (0...1).contains(t) else { continue }
                let arc = sin(.pi * t)
                let x = source.x + (target.x - source.x) * t + direction * sway * arc
                let y = source.y + (target.y - source.y) * t * t - height * arc
                let fade = 1 - Double(i) / 18
                let p = CGPoint(x: x, y: y)
                if i == 0 {
                    context.twinkle(at: p, radius: side * 0.08, intensity: 1)
                } else {
                    context.glow(at: p, radius: 8 * fade, color: gold.opacity(fade))
                }
            }
        }
        if elapsed >= duration { splash(in: context, at: target, elapsed: elapsed - duration) }
    }

    private func splash(in context: GraphicsContext, at point: CGPoint, elapsed: Double) {
        guard elapsed < 1.4 else { return }
        for i in 0...2 {
            let t = elapsed - Double(i) * 0.2
            guard (0...1).contains(t) else { continue }
            let r = (1 - pow(1 - t, 2)) * layout.side * 0.39
            let rect = CGRect(x: point.x - r, y: point.y - r * 0.16, width: 2 * r, height: r * 0.32)
            context.stroke(Path(ellipseIn: rect), with: .color(.white.opacity(1 - t)), lineWidth: 1.6)
        }
        guard elapsed < 0.85 else { return }
        let t = elapsed / 0.85
        for i in -3...3 {
            let n = Double(i)
            let x = point.x + layout.side * n * 0.12 * t
            let y = point.y - layout.side * sin(t * .pi) * (0.24 + 0.1 * cos(4 * n))
            context.twinkle(at: CGPoint(x: x, y: y), radius: 6 - 3 * t, intensity: 1 - t)
        }
    }
}

extension GraphicsContext {
    func glow(at point: CGPoint, radius: CGFloat, color: Color) {
        let bounds = CGRect(x: point.x - radius, y: point.y - radius, width: 2 * radius, height: 2 * radius)
        fill(Path(ellipseIn: bounds), with: .radialGradient(Gradient(colors: [color, color.opacity(0)]),
                                                           center: point, startRadius: 0, endRadius: radius))
    }

    func twinkle(at point: CGPoint, radius: CGFloat, intensity: Double) {
        var star = self
        star.translateBy(x: point.x, y: point.y)
        star.opacity = intensity
        let light = Color(red: 1, green: 0.91, blue: 0.63)
        if radius > 2 { star.glow(at: .zero, radius: radius * 2.2, color: light.opacity(0.52)) }
        var outline = Path()
        outline.move(to: CGPoint(x: 0, y: -radius * 1.26))
        for dx: CGFloat in [1, -1] {
            let corner = CGPoint(x: dx * radius * 0.15, y: -dx * radius * 0.15)
            outline.addQuadCurve(to: CGPoint(x: dx * radius, y: 0), control: corner)
            outline.addQuadCurve(to: CGPoint(x: 0, y: dx * radius * 1.26), control: CGPoint(x: corner.x, y: -corner.y))
        }
        star.fill(outline, with: .color(light))
    }
}
