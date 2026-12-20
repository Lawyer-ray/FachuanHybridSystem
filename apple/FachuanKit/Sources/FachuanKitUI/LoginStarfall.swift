import SwiftUI

extension ForestPainter {
    /// 山间的雾缓慢横移，湖光就地明灭，只有松鼠和用户唤起的涟漪会有大幅运动。
    func weather(in context: GraphicsContext, world: ForestWorld) {
        let time = world.time
        if ink.stars > 0.01 { starlight(in: context, time: time) }
        if !map.light.moon { birds(in: context, time: time) }
        for i in 0..<4 {
            let n = Double(i)
            let x = w * (0.18 + n * 0.23 + 0.16 * sin(time * (0.047 + n * 0.007) + n * 2))
            let y = h * (0.39 + 0.032 * n + 0.004 * cos(time * 0.19 + n))
            context.mist(x, y, width: w * (0.71 + 0.12 * cos(n)), height: h * (0.062 - 0.008 * n),
                         angle: 0.025 * sin(n), color: ink.haze.color.opacity(0.36 - 0.17 * ink.night))
        }
        var water = context
        water.clip(to: map.coast.water)
        let light = map.light
        for i in 0..<54 {
            let n = Double(i)
            let t = (n * 0.618).truncatingRemainder(dividingBy: 1)
            let shimmer = sin(time * (1.65 + 0.58 * sin(n)) + n * 2)
            let x = light.point.x + u * (0.12 + t * 0.53) * sin(n * 7) + shimmer * 2.1
            let y = map.lake.minY + t * map.lake.height + 1.1 * sin(time + n)
            let a = (0.41 + 0.38 * shimmer) * light.alpha * (1 - t * 0.71)
            water.oval(x, y, u * (0.085 + 0.063 * shimmer), 0.46 + t * 0.41, ink.light.color.opacity(a))
        }
        if !world.ripples.isEmpty { ripples(in: water, world: world) }
    }

    private func starlight(in context: GraphicsContext, time: Double) {
        let light = map.light
        for star in map.stars {
            if hypot(star.point.x - light.point.x, star.point.y - light.point.y) < 0.045 * min(w, h) { continue }
            let a = (0.49 + 0.28 * sin(time * 1.27 + star.phase)) * ink.stars
            context.oval(star.point.x, star.point.y, star.radius, star.radius, .white.opacity(a))
            if star.radius > 1 { context.glow(at: star.point, radius: 6, color: .white.opacity(0.31 * a)) }
        }
        let streak = (time + 14).truncatingRemainder(dividingBy: 23)
        if streak < 1 {
            let tip = CGPoint(x: w * (0.84 - 0.38 * streak), y: h * (0.012 + 0.16 * streak))
            let tail = CGPoint(x: tip.x + 0.16 * w, y: tip.y - 0.067 * h)
            let a = ink.stars * sin(.pi * streak)
            var ray = Path()
            ray.addLines([tail, tip])
            context.stroke(ray, with: .linearGradient(Gradient(colors: [.clear, .white.opacity(a)]),
                                                      startPoint: tail, endPoint: tip), lineWidth: 0.95)
            context.glow(at: tip, radius: 4.5, color: .white.opacity(a))
        }
    }

    private func birds(in context: GraphicsContext, time: Double) {
        let fly = (time / 54 + 0.4).truncatingRemainder(dividingBy: 1)
        for i in 0..<3 {
            let n = Double(i)
            let x = w * (1.32 * fly - 0.1 + n * 0.038)
            let y = h * (0.218 - 0.027 * sin(n * 1.42)) + u * 0.034 * sin(time * 0.68 + n)
            let wing = u * (0.043 + n * 0.009)
            let lift = (0.12 + 0.52 * sin(time * 4.8 + n * 1.4)) * wing
            var bird = Path()
            let point = CGPoint(x: x, y: y)
            for dx in [-wing, wing] {
                let tip = CGPoint(x: x + dx, y: y - lift)
                bird.move(to: point)
                bird.addQuadCurve(to: tip, control: CGPoint(x: x + dx * 0.37, y: y - 0.32 * wing))
                bird.addQuadCurve(to: point, control: CGPoint(x: x + dx * 0.31, y: y - 0.05 * wing))
            }
            context.fill(bird, with: .color(ink.trunk.color.opacity(0.76)))
        }
    }

    private func ripples(in water: GraphicsContext, world: ForestWorld) {
        for ripple in world.ripples {
            let age = world.time - ripple.born
            for i in 0...2 {
                let t = age - Double(i) * 0.19
                guard (0...1).contains(t) else { continue }
                let r = (1 - pow(1 - t, 2)) * u * 0.81
                let rect = CGRect(x: ripple.point.x - r, y: ripple.point.y - r * 0.18, width: 2 * r, height: r * 0.36)
                water.stroke(Path(ellipseIn: rect), with: .color(ink.light.color.opacity(1 - t)), lineWidth: 1.2)
            }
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
            let crown = shake.source
            let t = (time - shake.born) / 1.2
            for i in 0..<9 {
                let n = Double(i)
                var leaf = context
                leaf.translateBy(x: crown.x + u * (0.52 * sin(n * 2.4) + t * cos(n + time * 4)),
                                 y: crown.y + u * (0.2 + 0.3 * sin(n) + t * 2.3))
                leaf.rotate(by: .radians(n + 5 * t))
                leaf.oval(0, 0, u * 0.041, u * 0.009, ink.foliageLight.color.opacity(1 - t))
            }
        }
        for i in 1...15 {
            let n = Double(i)
            let age = (n * 0.72 + time * (0.035 + 0.016 * sin(n))).truncatingRemainder(dividingBy: 1)
            let x = (n * 0.618).truncatingRemainder(dividingBy: 1) * w + sin(time + n) * 14
            let y = (1 - age * 0.35) * h
            let radius = (0.74 + 0.81 * ink.night) * min(u / 88, 1)
            let a = sin(age * .pi) * (0.62 + 0.38 * cos(n + time * 2))
            let color = RGB(0xFFE6A7).color
            context.glow(at: CGPoint(x: x, y: y), radius: radius * 5, color: color.opacity(0.48 * a * ink.night))
            context.oval(x, y, radius, radius, color.opacity(a))
        }
        ForestSquirrel(world: world, map: map, covered: covered).draw(in: context)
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
