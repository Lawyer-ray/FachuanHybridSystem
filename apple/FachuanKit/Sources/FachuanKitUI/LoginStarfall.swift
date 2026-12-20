import SwiftUI

extension ForestPainter {
    /// 树后的风云和湖面。水纹被湖岸裁掉，镜面高光与天体共用一条轴线。
    func weather(in context: GraphicsContext, world: ForestWorld) {
        let time = world.time
        let light = map.light
        if ink.stars > 0.01 {
            var sky = context
            var silhouette = Path()
            silhouette.addLines(map.ridges[0])
            silhouette.addLine(to: CGPoint(x: w, y: 0))
            silhouette.addLine(to: .zero)
            sky.clip(to: silhouette)
            for star in map.stars {
                if hypot(star.point.x - light.point.x, star.point.y - light.point.y) < 0.074 * min(w, h) { continue }
                let a = (0.61 + 0.33 * sin(time * 1.6 + star.phase)) * ink.stars
                if star.radius < 2 {
                    sky.oval(star.point.x, star.point.y, star.radius, star.radius, .white.opacity(a))
                } else {
                    sky.twinkle(at: star.point, radius: star.radius, intensity: a)
                }
            }
            let streak = (time + 9).truncatingRemainder(dividingBy: 14)
            if streak < 1 {
                let tip = CGPoint(x: w * (0.86 - 0.4 * streak), y: h * (0.012 + 0.18 * streak))
                let tail = CGPoint(x: tip.x + 0.16 * w, y: tip.y - 0.072 * h)
                let a = ink.stars * sin(.pi * streak)
                var ray = Path()
                ray.addLines([tail, tip])
                sky.stroke(ray, with: .linearGradient(Gradient(colors: [.clear, .white.opacity(a)]),
                                                      startPoint: tail, endPoint: tip), lineWidth: 1.4)
                sky.twinkle(at: tip, radius: u * 0.04, intensity: a)
            }
        }
        for i in 0..<5 {
            let t = Double(i)
            let x = (t * 0.37 + time * (0.004 + 0.0007 * t)).truncatingRemainder(dividingBy: 1) * 1.7 - 0.35
            let y = 0.105 + 0.036 * t
            var cloud = context
            cloud.translateBy(x: x * w, y: y * h)
            cloud.scaleBy(x: w * (0.14 + 0.04 * sin(t)), y: u * 0.32)
            var shape = Path()
            shape.move(to: CGPoint(x: -1, y: 0))
            shape.addCurve(to: CGPoint(x: -0.3, y: -0.31), control1: CGPoint(x: -0.8, y: -0.05), control2: CGPoint(x: -0.5, y: -0.45))
            shape.addCurve(to: CGPoint(x: 0.4, y: -0.33), control1: CGPoint(x: -0.07, y: -1.2), control2: CGPoint(x: 0.26, y: -0.9))
            shape.addQuadCurve(to: CGPoint(x: 1, y: 0), control: CGPoint(x: 0.71, y: -0.39))
            cloud.fill(shape, with: .linearGradient(Gradient(colors: [ink.cloud.color.opacity(0.55), ink.cloud.color.opacity(0.09)]),
                                                   startPoint: CGPoint(x: 0, y: -0.8), endPoint: .zero))
        }
        let fly = (time / 49 + 0.33).truncatingRemainder(dividingBy: 1)
        for i in -2...2 {
            let n = Double(i)
            let x = w * (1.4 * fly - 0.2 - abs(n) * 0.041)
            let y = h * (0.27 + n * 0.014) + u * 0.04 * sin(time * 0.65 + n)
            let wing = u * (0.072 - abs(n) * 0.012)
            let lift = (0.18 + 0.47 * sin(time * 4.8 + n * 1.4)) * wing
            var bird = Path()
            bird.move(to: CGPoint(x: x - wing, y: y - lift))
            bird.addQuadCurve(to: CGPoint(x: x, y: y), control: CGPoint(x: x - wing / 3, y: y - 2))
            bird.addQuadCurve(to: CGPoint(x: x + wing, y: y - lift), control: CGPoint(x: x + wing / 3, y: y - 2))
            context.stroke(bird, with: .color(ink.treeLines[1].color.opacity(0.7)), lineWidth: max(1, u * 0.011))
        }
        var water = context
        water.clip(to: Path(map.lake))
        for i in 0..<46 {
            let n = Double(i)
            let t = (time * 0.07 + n * 0.381).truncatingRemainder(dividingBy: 1)
            let shimmer = sin(time * 2.7 + n * 2)
            let x = light.point.x + u * (0.16 + t * 0.7) * sin(n * 7) + shimmer * 3
            let y = map.lake.minY + t * map.lake.height
            let a = (0.49 + 0.42 * shimmer) * light.alpha * sin(t * .pi)
            water.oval(x, y, u * (0.09 + 0.07 * shimmer), 0.96, ink.light.color.opacity(a))
        }
        for ripple in world.ripples {
            let age = time - ripple.born
            for i in 0...2 {
                let t = age - Double(i) * 0.19
                guard (0...1).contains(t) else { continue }
                let r = (1 - pow(1 - t, 2)) * u * 0.81
                let rect = CGRect(x: ripple.point.x - r, y: ripple.point.y - r * 0.18, width: 2 * r, height: r * 0.36)
                water.stroke(Path(ellipseIn: rect), with: .color(.white.opacity(1 - t)), lineWidth: 1.6)
            }
            if age < 0.74 { burst(in: context, from: ripple.point, age: age / 0.74) }
        }
    }

    func play(in context: GraphicsContext, world: ForestWorld, covered: Bool) {
        let time = world.time
        for bud in world.sprouts {
            let t = min(1, (time - bud.born) * 1.9)
            var c = context
            c.translateBy(x: bud.point.x, y: bud.point.y)
            c.oval(0, 0, 0.14 * u, 0.034 * u, ink.trunk.color)
            c.scaleBy(x: u * t, y: u * t)
            c.rotate(by: .degrees(4 * sin(time * 2.4)))
            c.oval(0, -0.16, 0.013, 0.16, RGB(0x9CD283).color)
            for side in [-1.0, 1.0] {
                var leaf = c
                leaf.translateBy(x: 0.07 * side, y: -0.3 + side * 0.025)
                leaf.rotate(by: .degrees(-35 * side))
                leaf.oval(0, 0, 0.104, 0.053, RGB(side < 0 ? 0x65C392 : 0xD4EA92).color)
            }
            if t < 1 { burst(in: context, from: bud.point, age: t) }
        }
        if let nut = world.acorn {
            let p = nut.position(at: time, unit: u)
            let flight = min(1, (time - nut.born) / ForestWorld.Acorn.flight)
            context.glow(at: p, radius: 0.39 * u, color: .yellow.opacity(0.39))
            context.acorn(at: p, size: u * 0.227, tilt: 0.38 + 2 * .pi * flight)
            context.twinkle(at: CGPoint(x: p.x + u * 0.09, y: p.y - u * 0.13), radius: 0.045 * u, intensity: 0.77)
        }
        if let shake = world.shake {
            let crown = map.trees[shake.index].crown
            let t = (time - shake.born) / 1.2
            for i in 0..<9 {
                let n = Double(i)
                var leaf = context
                leaf.translateBy(x: crown.x + u * (1.25 * sin(n * 2.4) + t * cos(n + time * 4)),
                                 y: crown.y + u * (0.4 + sin(n) + t * 2.3))
                leaf.rotate(by: .radians(n + 5 * t))
                leaf.oval(0, 0, u * 0.059, u * 0.025, ink.light.color.opacity(1 - t))
            }
        }
        ForestSquirrel(world: world, map: map, covered: covered).draw(in: context)
        for i in 1...27 {
            let n = Double(i)
            let age = (n * 0.72 + time * (0.051 + 0.016 * sin(n))).truncatingRemainder(dividingBy: 1)
            let x = (n * 0.618).truncatingRemainder(dividingBy: 1) * w + sin(time + n) * 14
            let y = (1 - age * 0.41) * h
            let radius = (i.isMultiple(of: 4) ? 2.1 : 1.3) * min(u / 80, 1)
            let a = sin(age * .pi) * (0.7 + 0.3 * cos(n + time * 2))
            let color = RGB(0xFFEC98).color
            context.glow(at: CGPoint(x: x, y: y), radius: radius * 5, color: color.opacity(0.56 * a))
            context.oval(x, y, radius, radius, color.opacity(a))
        }
        if let cursor = world.cursor, !covered, world.mood != .cuddling {
            context.twinkle(at: cursor, radius: 4 + sin(time * 3), intensity: 0.88)
        }
    }

    private func burst(in context: GraphicsContext, from point: CGPoint, age: Double) {
        for i in -3...3 {
            let n = Double(i)
            let x = point.x + u * n * 0.16 * age
            let y = point.y - u * sin(age * .pi) * (0.32 + 0.13 * cos(4 * n))
            context.twinkle(at: CGPoint(x: x, y: y), radius: (0.056 - 0.03 * age) * u, intensity: 1 - age)
        }
    }
}

extension GraphicsContext {
    func acorn(at point: CGPoint, size: CGFloat, tilt: Double) {
        var c = self
        c.translateBy(x: point.x, y: point.y)
        c.rotate(by: .radians(tilt))
        c.scaleBy(x: size, y: size)
        c.oval(0, 0.06, 0.33, 0.4, RGB(0x853425).color)
        c.oval(-0.03, 0.04, 0.29, 0.36, RGB(0xFFA835).color)
        c.oval(-0.15, 0.07, 0.06, 0.14, RGB(0xFFED93).color)
        c.oval(0, -0.39, 0.052, 0.18, RGB(0x60344A).color)
        c.oval(0, -0.2, 0.4, 0.19, RGB(0x703250).color)
        c.oval(-0.03, -0.26, 0.31, 0.13, RGB(0xB96B48).color)
    }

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
