import SwiftUI

extension ForestPainter {
    func meadow(in c: GraphicsContext) {
        var random = ForestRandom(seed: map.seed &+ 3)
        let land = map.coast.land
        c.wash(land, ink.ground, from: h * 0.67, to: h)
        var ground = c
        ground.clip(to: land)
        let p = map.light.point
        let sand = ink.ground[0].mix(ink.light, 0.55 - 0.34 * ink.night)
        // 林间落光顺着湖面光轴延伸，不在角色脚下另画一条水平跑道。
        ground.glow(at: CGPoint(x: p.x, y: map.ground), radius: 2.62 * u, color: sand.color.opacity(0.63))
        ground.mist(p.x, map.ground - u * 0.08, width: w * 0.86, height: 1.45 * u, angle: -0.21,
                    color: sand.color.opacity(0.53 - 0.24 * ink.night))
        for i in 0..<28 {
            let x = random.next(0, w), y = random.next(h * 0.66, h)
            let color = i.isMultiple(of: 4) ? sand : ink.trunk
            ground.mist(x, y, width: w * random.next(0.31, 0.93), height: u * random.next(0.15, 0.69),
                        angle: -0.085, color: color.color.opacity(random.next(0.16, 0.6)))
        }
        for tree in map.trees {
            let x = tree.foot.x, y = tree.foot.y
            ground.glow(at: tree.foot, radius: tree.radius * 1.8, color: ink.trunk.color.opacity(0.68))
            ground.mist(x, y, width: tree.radius * 1.93, height: u * 0.36, angle: -0.08,
                        color: ink.trunk.color.opacity(0.94))
            let spread = tree.radius * (tree.boughs.isEmpty ? 0.42 : 0.61)
            var roots = Path()
            for j in 0...6 {
                let sign: CGFloat = j < 3 ? -1 : 1
                let start = CGPoint(x: x + sign * 0.056 * spread, y: y - spread * random.next(0.04, 0.29))
                let end = CGPoint(x: x + sign * random.next(0.31, 1.21) * spread, y: y + spread * random.next(0.005, 0.12))
                let joint = CGPoint(x: x + (end.x - x) * 0.43, y: y + spread * random.next(-0.04, 0.04))
                roots.twig(from: start, to: joint, width: spread * 0.23, taper: 0.39)
                roots.twig(from: joint, to: end, width: spread * 0.11)
            }
            ground.fill(roots, with: .color(ink.trunk.color.opacity(0.87)))
        }
        // 近岸细砾疏密成组，明暗受树荫和湖心逆光控制。
        for _ in 0..<90 {
            let x = random.next(0, w), y = random.next(map.shore(x), h * 0.98)
            let tone = random.bits().isMultiple(of: 3) ? sand : ink.trunk
            for _ in 0..<6 {
                let size = random.next(0.003, 0.014) * u
                ground.oval(x + u * random.next(-0.36, 0.36), y + u * random.next(-0.08, 0.08),
                            size * 2.8, size * 0.55, tone.color.opacity(random.next(0.09, 0.34)))
            }
        }
        for side in [0.0, 1.0] {
            for _ in 0..<5 {
                let x = abs(side - random.next(0.08, 0.35)) * w
                let p = CGPoint(x: x, y: map.shore(x) + u * random.next(0.05, 0.26))
                scree(in: c, at: p, size: u * random.next(0.06, 0.19), random: &random)
            }
        }
        grasses(in: c, near: false, random: &random)
        for perch in map.perches {
            let p = CGPoint(x: perch.x, y: map.ground - perch.height)
            c.mist(p.x, map.ground, width: 2.63 * perch.width, height: 0.47 * u, angle: -0.03,
                   color: ink.trunk.color.opacity(0.92))
            c.oval(p.x, map.ground, perch.width * 0.71, u * 0.067, ink.trunk.color.opacity(0.54))
            if perch.kind == .stump {
                stump(in: c, at: p, width: perch.width, height: perch.height, random: &random)
            } else {
                stone(in: c, at: p, width: perch.width, height: perch.height, color: ink.trunk, random: &random)
            }
            let side: CGFloat = p.x < w / 2 ? -1 : 1
            for sign in [-side, side] {
                let at = CGPoint(x: p.x + sign * perch.width * 0.53, y: map.ground + 0.035 * u)
                scree(in: c, at: at, size: u * (sign == side ? 0.23 : 0.11), random: &random)
            }
        }
        grasses(in: c, near: true, random: &random)
    }

    /// 碎砾沿大石外沿渐小、没入土里，避免把小号落脚台一字排开。
    private func scree(in c: GraphicsContext, at p: CGPoint, size: CGFloat, random: inout ForestRandom) {
        var dark = Path(), light = Path(), glints = Path()
        for i in 0..<12 {
            let r = size * pow(0.81, Double(i))
            let x = p.x + random.next(-1, 1) * (size - r) * 2
            let y = p.y + random.next(-0.24, 0.24) * size
            let peak = CGPoint(x: x + r * random.next(-0.38, 0.38), y: y - r * random.next(0.31, 0.86))
            let left = CGPoint(x: x - 0.89 * r, y: y)
            let face = CGPoint(x: x + 0.54 * r, y: y - r * 0.29)
            dark.addLines([left, peak, face, CGPoint(x: x + 0.76 * r, y: y), CGPoint(x: x - 0.12 * r, y: y + r * 0.066)])
            dark.closeSubpath()
            light.addLines([left, peak, face, CGPoint(x: peak.x - r * 0.18, y: peak.y + r * 0.27)])
            light.closeSubpath()
            glints.twig(from: peak, to: face, width: r * 0.07)
        }
        c.fill(dark, with: .color(ink.trunk.color.opacity(0.91)))
        c.fill(light, with: .color(ink.ground[0].color.opacity(0.56)))
        c.fill(glints, with: .color(ink.light.color.opacity(0.39)))
    }

    /// 扁石的上沿与碰撞面相同，下面压进泥土和碎石里。
    private func stone(in c: GraphicsContext, at p: CGPoint, width: CGFloat, height: CGFloat, color: RGB,
                       random: inout ForestRandom) {
        var rock = c
        rock.translateBy(x: p.x, y: p.y)
        rock.scaleBy(x: width, y: height)
        let k = random.next(-0.14, 0.12)
        var slab = Path()
        slab.addLines([CGPoint(x: -0.67, y: 0.97), CGPoint(x: -0.56, y: 0.64), CGPoint(x: -0.53, y: 0.29),
                       CGPoint(x: -0.42, y: 0.01), CGPoint(x: -0.11, y: -0.02), CGPoint(x: 0.24, y: 0.02),
                       CGPoint(x: 0.39, y: 0), CGPoint(x: 0.46, y: 0.13), CGPoint(x: 0.53, y: 0.54 + k),
                       CGPoint(x: 0.61, y: 0.72), CGPoint(x: 0.62, y: 0.98), CGPoint(x: 0.04, y: 1.03)])
        slab.closeSubpath()
        let top = color.mix(ink.skyMid, 0.42)
        rock.wash(slab, [top, color], from: 0, to: 0.88)
        rock.clip(to: slab)
        var plane = Path()
        plane.addLines([CGPoint(x: -0.57, y: 0.33), CGPoint(x: -0.35, y: 0.15), CGPoint(x: k, y: 0.22),
                        CGPoint(x: 0.27, y: 0.13), CGPoint(x: 0.53, y: 0.23), CGPoint(x: 0.5, y: -0.18), CGPoint(x: -0.63, y: -0.18)])
        rock.wash(plane, [top.mix(ink.light, 0.43), top], from: -0.02, to: 0.26)
        var facet = Path()
        facet.addLines([CGPoint(x: -0.35, y: 0.15), CGPoint(x: -0.27, y: 0.59), CGPoint(x: -0.41, y: 0.91),
                        CGPoint(x: -0.73, y: 1), CGPoint(x: -0.59, y: 0.36)])
        facet.closeSubpath()
        rock.fill(facet, with: .color(ink.haze.color.opacity(0.11)))
        rock.mist(0.4, 0.55, width: 0.81, height: 0.67, color: ink.ground[0].color.opacity(0.48))
        for j in 0..<10 {
            let x = random.next(-0.55, 0.55), y = random.next(0.15, 0.95)
            var fissure = Path()
            fissure.twig(from: CGPoint(x: x, y: y), to: CGPoint(x: x + random.next(0.035, 0.46), y: y - 0.14),
                         width: random.next(0.022, 0.115))
            rock.fill(fissure, with: .color((j % 3 == 0 ? ink.ground[0] : color).color.opacity(0.38)))
        }
    }

    private func stump(in c: GraphicsContext, at p: CGPoint, width: CGFloat, height: CGFloat, random: inout ForestRandom) {
        let wood = ink.trunk.mix(ink.skyLow, 0.23)
        var trunk = c
        trunk.translateBy(x: p.x, y: p.y)
        trunk.scaleBy(x: width, y: height)
        var bark = Path()
        bark.move(to: CGPoint(x: -0.83, y: 1.03))
        bark.cubic(CGPoint(x: -0.54, y: 0.82), CGPoint(x: -0.48, y: 0.73), CGPoint(x: -0.46, y: 0))
        bark.addLine(to: CGPoint(x: 0.46, y: 0))
        bark.cubic(CGPoint(x: 0.45, y: 0.75), CGPoint(x: 0.53, y: 0.94), CGPoint(x: 0.79, y: 1.06))
        bark.closeSubpath()
        trunk.wash(bark, [wood, ink.trunk], from: 0, to: 0.81)
        for i in 0..<35 {
            let x = random.next(-0.44, 0.44)
            var grain = Path()
            grain.twig(from: CGPoint(x: x, y: random.next(0.02, 0.44)),
                       to: CGPoint(x: x * 1.27, y: random.next(0.57, 1.02)), width: random.next(0.012, 0.069))
            trunk.fill(grain, with: .color((i % 3 == 0 ? wood : ink.trunk).color.opacity(random.next(0.33, 0.94))))
        }
        trunk.oval(0, 0.04, 0.468, 0.147, ink.trunk.color)
        trunk.oval(0, 0, 0.452, 0.11, wood.mix(ink.light, 0.29 - 0.14 * ink.night).color)
        for _ in 0..<13 {
            trunk.oval(random.next(-0.3, 0.3), random.next(-0.08, 0.08), random.next(0.028, 0.15), 0.01,
                       ink.trunk.color.opacity(0.39))
        }
    }

    private func grasses(in c: GraphicsContext, near: Bool, random: inout ForestRandom) {
        var shadow = Path(), sun = Path()
        let dark = near ? ink.ground[2] : ink.foliageDark
        for i in 0..<(near ? 108 : 124) {
            // 大团草只生在画框四角和石隙；中间留出一片有光的空地。
            let side: CGFloat = i.isMultiple(of: 2) ? 0 : 1
            let x = w * abs(side - 0.5 * pow(random.next(0, 1), 1.6))
            let edge = pow(abs(x / w * 2 - 1), 2)
            let y = near ? h * random.next(0.98, 1.06) - u * 0.52 * edge : map.shore(x) + u * random.next(0.034, 0.48)
            let length = u * random.next(0.09, 0.43) * (0.22 + edge) * (near ? 1.74 : 0.88)
            c.mist(x, y, width: length * 3.2, height: length * 0.65, color: dark.color.opacity(0.84))
            for j in 0..<11 {
                let bend = length * random.next(-0.63, 0.84)
                let foot = CGPoint(x: x + 0.37 * bend, y: y + u * random.next(-0.015, 0.015))
                let tip = CGPoint(x: foot.x + bend, y: y - length * random.next(0.39, 1.26))
                let width = length * random.next(0.017, 0.071)
                let mid = CGPoint(x: foot.x + 0.17 * bend, y: tip.y + (foot.y - tip.y) * 0.23)
                shadow.move(to: foot)
                shadow.addQuadCurve(to: tip, control: mid)
                shadow.addQuadCurve(to: CGPoint(x: foot.x + width, y: foot.y), control: CGPoint(x: mid.x + width, y: mid.y))
                shadow.closeSubpath()
                if j.isMultiple(of: 4) {
                    let start = CGPoint(x: (foot.x + 2 * mid.x + tip.x) / 4, y: (foot.y + 2 * mid.y + tip.y) / 4)
                    let control = CGPoint(x: (mid.x + tip.x) / 2, y: (mid.y + tip.y) / 2)
                    sun.move(to: start)
                    sun.addQuadCurve(to: tip, control: control)
                    sun.addQuadCurve(to: CGPoint(x: start.x + width * 0.36, y: start.y), control: control)
                    sun.closeSubpath()
                }
            }
        }
        c.wash(shadow, [dark, ink.trunk], from: h * 0.68, to: h, opacity: near ? 0.93 : 0.73)
        c.fill(sun, with: .color(ink.foliageLight.color.opacity(near ? 0.36 : 0.83)))
    }
}
