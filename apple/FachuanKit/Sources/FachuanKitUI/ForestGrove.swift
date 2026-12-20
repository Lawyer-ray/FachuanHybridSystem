import SwiftUI

/// 每棵近树单独排版，以树根为轴摇晃；枝叶纹理只在尺寸或光线变化时重绘。
struct ForestTree: View, Equatable {
    let map: ForestMap
    let index: Int

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.index == rhs.index && lhs.map.seed == rhs.map.seed && lhs.map.size == rhs.map.size && lhs.map.hour == rhs.map.hour
    }

    var body: some View {
        let tree = map.trees[index]
        Canvas { c, size in
            c.translateBy(x: size.width / 2, y: size.height)
            c.scaleBy(x: tree.inward, y: 1)
            var paint = Branches(tree: tree, ink: map.palette, distant: index < 2)
            paint.draw(in: c)
        }
        .frame(width: tree.radius * 2.7, height: tree.height * 1.1)
    }
}

/// 将针叶按背光、暗面和迎光面分成三笔，避免把每一簇枝梢都变成独立的图层。
private struct Branches {
    let tree: ForestMap.Tree
    let ink: ForestPalette
    let distant: Bool
    var random: ForestRandom
    var bark = Path(), needles = Path(), middle = Path(), rim = Path()
    var r: CGFloat { tree.radius }
    var h: CGFloat { tree.height }
    var pine: Bool { !tree.boughs.isEmpty }

    init(tree: ForestMap.Tree, ink: ForestPalette, distant: Bool) {
        self.tree = tree
        self.ink = ink
        self.distant = distant
        random = ForestRandom(seed: tree.seed &+ 13)
    }

    mutating func draw(in c: GraphicsContext) {
        trunk()
        if pine { pineBoughs() } else { firBoughs() }
        let fog = distant ? 0.107 : 0.0
        let shadow = ink.trunk.mix(ink.haze, fog)
        let green = ink.foliageDark.mix(ink.haze, fog)
        c.wash(bark, [green, shadow], from: -h, to: -0.32 * h)
        c.wash(needles, [green, shadow], from: -h, to: -h * 0.21)
        c.wash(middle, [green.mix(ink.foliageLight, 0.19), green], from: -h, to: -h * 0.17)
        c.wash(rim, [green.mix(ink.foliageLight, 0.5), shadow.mix(ink.foliageLight, 0.07)], from: -h, to: 0)
    }

    private func axis(_ t: CGFloat) -> CGPoint {
        let x = pine ? ForestMap.Tree.bend(t) * r : sin(5 * t) * r * 0.035
        return CGPoint(x: x, y: -h * t)
    }

    private mutating func trunk() {
        var trunk = Path()
        for side in [1.0, -1.0] {
            for i in 0...64 {
                let t = Double(side > 0 ? i : 64 - i) / 64
                let p = axis(t)
                let width = r * (pine ? 0.119 : 0.057) * (pow(1 - t, 0.78) + 0.9 * pow(1 - t, 22))
                let edge = CGPoint(x: p.x + width * side * random.next(0.94, 1.09), y: p.y)
                if trunk.isEmpty { trunk.move(to: edge) } else { trunk.addLine(to: edge) }
                if i > 0, side > 0, random.next(0, 1) < 0.8 {
                    let next = axis(t - 1.0 / 64)
                    middle.twig(from: edge, to: CGPoint(x: next.x + width * 0.92, y: next.y), width: width * 0.18)
                }
            }
        }
        trunk.closeSubpath()
        bark.addPath(trunk)
    }

    private mutating func firBoughs() {
        let count = distant ? 24 : 38
        for j in 0..<count {
            for side in [-1.0, 1.0] {
                let t = 0.15 + (Double(j) + random.next(0, 0.95)) * 0.84 / Double(count)
                let p = axis(t)
                let length = r * pow(1 - t, 0.73) * random.next(0.53, 1.16)
                let fall = min(length * random.next(0.17, 0.61) + h * 0.023, h * t * 0.61)
                let end = CGPoint(x: p.x + side * length, y: p.y + fall)
                bark.twig(from: p, to: end, width: 0.04 * length)
                var last = p
                let tips = distant ? 7 : 11
                for k in 1...tips {
                    let s = Double(k) / Double(tips)
                    let x = p.x + length * s * side
                    let y = p.y + fall * (1 - pow(1 - s, 2))
                    let spot = CGPoint(x: x, y: y)
                    let dx = length * random.next(0.045, 0.19) * side
                    let drop = (length + h * 0.018) * random.next(0.16, 0.51) * (1 - 0.72 * s)
                    let dy = min(drop, -y * 0.94)
                    let tip = CGPoint(x: x + dx, y: y + dy)
                    let width = length * (distant ? 0.14 : 0.087) + 0.36
                    needles.twig(from: last, to: tip, width: width)
                    let upper = CGPoint(x: x + dx * 0.93, y: y - 0.35 * dy)
                    needles.twig(from: last, to: upper, width: width * 1.12)
                    if (j + k) % 3 == 0 {
                        middle.twig(from: spot, to: CGPoint(x: tip.x, y: y + dy * 0.9), width: width * 0.66)
                    }
                    if side > 0 && k % 2 == 0 {
                        rim.twig(from: spot, to: upper, width: width * 0.24)
                    }
                    last = spot
                }
            }
        }
    }

    private mutating func pineBoughs() {
        for b in tree.boughs {
            var last = b.root
            for j in 1...7 {
                let t = Double(j) / 7
                var p = b.point(t)
                if j < 7 { p.y += r * random.next(-0.021, 0.021) }
                let width = r * (0.047 - 0.043 * t)
                bark.twig(from: last, to: p, width: width, taper: 0.87)
                if j >= 2 {
                    let side = j.isMultiple(of: 2) ? -1.0 : 1.0
                    let offshoot = CGPoint(x: p.x + b.span * random.next(0.01, 0.68) * side,
                                           y: p.y - b.span * random.next(0.26, 0.94))
                    bark.twig(from: last, to: offshoot, width: width * 0.58)
                    spray(at: offshoot, size: b.span * random.next(0.42, 0.82))
                }
                last = p
            }
            spray(at: b.tip, size: b.span)
        }
        // 伸出画框的枝条只留内侧几簇，枝间保留天空的负形。
        for j in 0..<8 {
            let p = axis(0.35 + Double(j) * 0.088)
            let top = CGPoint(x: -0.14 * r, y: p.y - r * random.next(0.08, 0.46))
            bark.twig(from: p, to: top, width: r * 0.039)
            spray(at: top, size: r * random.next(0.18, 0.33))
        }
    }

    private mutating func spray(at p: CGPoint, size: CGFloat) {
        for j in 0..<11 {
            let t = Double(j) / 5 - 1
            let x = p.x + size * t * 0.81
            let y = p.y + size * (0.25 * t * t - 0.17 * t + random.next(-0.4, -0.11))
            let shoot = CGPoint(x: x, y: y)
            bark.twig(from: p, to: shoot, width: size * 0.048)
            let spread = size * random.next(0.19, 0.39)
            for i in 0..<13 {
                let a = Double(i) * 0.31 - 1.79 + t * 0.33
                let length = spread * random.next(0.57, 1.2)
                let tip = CGPoint(x: x + sin(a) * length, y: y - cos(a) * length * 0.8)
                needles.twig(from: CGPoint(x: x, y: y + spread * 0.21), to: tip, width: spread * 0.54)
                if j.isMultiple(of: 3) || i.isMultiple(of: 4) {
                    middle.twig(from: shoot, to: tip, width: spread * 0.24)
                }
                if i > 4, i < 9, j.isMultiple(of: 2) {
                    rim.twig(from: CGPoint(x: x + 0.68 * (tip.x - x), y: y + 0.68 * (tip.y - y)), to: tip, width: spread * 0.09)
                }
            }
        }
    }
}

extension Path {
    /// 端点收尖的一笔，树枝、针叶、芦苇共用。
    mutating func twig(from a: CGPoint, to b: CGPoint, width: CGFloat, taper: CGFloat = 0) {
        let dx = b.x - a.x, dy = b.y - a.y
        let scale = width * 0.5 / max(0.001, hypot(dx, dy))
        let x = -dy * scale, y = dx * scale
        move(to: CGPoint(x: a.x + x, y: a.y + y))
        addLine(to: CGPoint(x: b.x + x * taper, y: b.y + y * taper))
        if taper > 0 { addLine(to: CGPoint(x: b.x - x * taper, y: b.y - y * taper)) }
        addLine(to: CGPoint(x: a.x - x, y: a.y - y))
        closeSubpath()
    }
}
