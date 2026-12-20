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
        let height = tree.height * 1.1
        Canvas { context, size in
            context.translateBy(x: size.width / 2, y: size.height)
            if tree.foot.x > map.size.width / 2 { context.scaleBy(x: -1, y: 1) }
            if tree.oak { oak(in: context, tree) } else { pine(in: context, tree) }
        }
        .frame(width: tree.radius * 2.7, height: height)
    }

    private func pine(in context: GraphicsContext, _ tree: ForestMap.Tree) {
        let ink = map.palette
        let r = tree.radius, h = tree.height
        context.fill(Path(CGRect(x: -r * 0.07, y: -h, width: 0.14 * r, height: h)), with: .color(ink.trunk.color))
        var random = ForestRandom(seed: tree.seed)
        for tier in 0..<7 {
            let t = Double(tier) / 7
            let y = -(0.105 + 0.79 * t) * h, width = r * (1 - t * 0.93)
            var bough = Path()
            bough.move(to: CGPoint(x: 0, y: max(-h, y - h * (0.38 - t * 0.18))))
            bough.addQuadCurve(to: CGPoint(x: width, y: y), control: CGPoint(x: width * 0.37, y: y - h * 0.074))
            for j in 0..<11 {
                let x = width * (1 - Double(j) / 5)
                bough.addLine(to: CGPoint(x: x, y: y - random.next(0, 0.067) * h))
                bough.addLine(to: CGPoint(x: x - width * 0.05, y: y + random.next(0, 0.024) * h))
            }
            let light = ink.foliageLight.mix(ink.foliageDark, 0.44 - 0.29 * t)
            context.wash(bough, [light, ink.foliageDark], from: y - h * 0.26, to: y)
        }
    }

    private func oak(in context: GraphicsContext, _ tree: ForestMap.Tree) {
        let ink = map.palette
        let r = tree.radius, h = tree.height
        let y = -h + r
        var random = ForestRandom(seed: tree.seed)
        func leaves(x: CGFloat, y: CGFloat, radius: CGFloat, light: Double) {
            var bunch = Path()
            for i in 0..<12 {
                let a = Double(i) * .pi / 6
                let b = radius * random.next(0.32, 0.49)
                let cx = x + radius * 0.59 * cos(a), cy = y + radius * 0.5 * sin(a)
                bunch.addEllipse(in: CGRect(x: cx - b, y: cy - b, width: b * 2, height: b * 2))
            }
            bunch.addEllipse(in: CGRect(x: x - radius * 0.59, y: y - radius * 0.5, width: radius * 1.18, height: radius))
            let tone = ink.foliageDark.mix(ink.foliageLight, light)
            context.wash(bunch, [tone, ink.foliageDark], from: y - radius, to: y + radius)
            for _ in 0..<39 {
                let dx = random.next(-0.78, 0.78)
                let dy = random.next(-0.7, 0.38) * sqrt(1 - dx * dx)
                var leaf = context
                leaf.translateBy(x: x + dx * radius, y: y + dy * radius)
                leaf.rotate(by: .radians(random.next(-1, 1)))
                leaf.oval(0, 0, radius * random.next(0.028, 0.061), radius * 0.017, ink.light.color.opacity(random.next(0.04, 0.2)))
            }
        }
        leaves(x: 0, y: y, radius: r, light: 0.5)
        var trunk = Path()
        trunk.move(to: CGPoint(x: -r * 0.38, y: 0))
        trunk.addQuadCurve(to: CGPoint(x: -r * 0.01, y: y), control: CGPoint(x: -r * 0.03, y: -h * 0.17))
        trunk.addQuadCurve(to: CGPoint(x: r * 0.39, y: 0), control: CGPoint(x: r * 0.04, y: -h * 0.12))
        trunk.closeSubpath()
        for side in [-1.0, 1.0] {
            trunk.move(to: CGPoint(x: 0, y: -h * 0.22))
            trunk.addQuadCurve(to: CGPoint(x: side * r * 0.71, y: y),
                               control: CGPoint(x: side * r * 0.12, y: -h * 0.45))
            trunk.addQuadCurve(to: CGPoint(x: 0, y: -h * 0.44),
                               control: CGPoint(x: side * r * 0.2, y: -h * 0.55))
        }
        context.fill(trunk, with: .linearGradient(Gradient(colors: [ink.trunk.color, ink.trunk.mix(ink.skyLow, 0.26).color]),
                                                 startPoint: .zero, endPoint: CGPoint(x: 0.22 * r, y: 0)))
        context.oval(0.02 * r, -h * 0.26, 0.07 * r, 0.1 * r, ink.ground[2].color.opacity(0.68))
        leaves(x: r * 0.59, y: y + r * 0.29, radius: r * 0.56, light: 0.86)
        leaves(x: r * 0.21, y: y - r * 0.34, radius: r * 0.75, light: 0.92)
        leaves(x: -r * 0.24, y: y + r * 0.28, radius: r * 0.59, light: 0.42)
        for (dx, dy) in [(0.36, 0.46), (0.74, 0.63), (0.89, 0.18)] {
            context.acorn(at: CGPoint(x: r * dx, y: y + r * dy), size: map.unit * 0.11, tilt: dx - 0.5)
        }
    }
}

extension ForestPainter {
    func meadow(in context: GraphicsContext) {
        var hill = Path()
        hill.move(to: CGPoint(x: 0, y: h * 0.631))
        hill.addCurve(to: CGPoint(x: w, y: h * 0.638), control1: CGPoint(x: w * 0.32, y: h * 0.698),
                      control2: CGPoint(x: w * 0.68, y: h * 0.688))
        hill.addLine(to: CGPoint(x: w, y: h))
        hill.addLine(to: CGPoint(x: 0, y: h))
        context.wash(hill, ink.ground, from: h * 0.66, to: h)
        context.glow(at: CGPoint(x: 0.5 * w, y: map.ground - u * 0.5), radius: 2.15 * u, color: ink.haze.color.opacity(0.15))
        let y = map.ground
        var path = Path()
        path.move(to: CGPoint(x: 0, y: y - u * 0.29))
        path.addCurve(to: CGPoint(x: w, y: y - u * 0.25), control1: CGPoint(x: w * 0.29, y: y - u * 0.074),
                      control2: CGPoint(x: w * 0.66, y: y - u * 0.46))
        path.addLine(to: CGPoint(x: w, y: y + u * 0.32))
        path.addCurve(to: CGPoint(x: 0, y: y + u * 0.25), control1: CGPoint(x: w * 0.7, y: y + u * 0.02),
                      control2: CGPoint(x: w * 0.26, y: y + u * 0.44))
        let sand = ink.ground[1].mix(ink.skyLow, 0.26)
        context.wash(path, [sand, sand.mix(ink.ground[1], 0.6)], from: y - u * 0.25, to: y + u * 0.25)
        var random = ForestRandom(seed: map.seed &+ 3)
        for _ in 0..<92 {
            let x = random.next(0, w), py = random.next(y - u * 0.17, y + u * 0.21)
            let color = random.bits().isMultiple(of: 2) ? ink.light : ink.ground[2]
            context.oval(x, py, u * random.next(0.009, 0.054), u * 0.007, color.color.opacity(random.next(0.04, 0.19)))
        }
        // 小径两侧的草簇和野花。留出脚下跑道，避免脚、果实与花朵挤在一起。
        for i in 0..<117 {
            let x = random.next(0, w)
            let py = i < 66 ? random.next(h * 0.699, y - u * 0.32) : random.next(y + u * 0.36, h * 1.015)
            let length = u * random.next(0.05, 0.19) * (i < 66 ? 1 : 1.58)
            let color = (i < 66 ? ink.foliageLight : ink.ground[2]).color.opacity(random.next(0.4, 0.85))
            var blades = Path()
            for k in -2...2 {
                let dx = 0.25 * length * Double(k)
                let tip = CGPoint(x: x + dx, y: py - length * random.next(0.51, 1))
                blades.move(to: CGPoint(x: x, y: py))
                blades.addQuadCurve(to: tip, control: CGPoint(x: x + dx * 0.21, y: py - length * 0.5))
                blades.addQuadCurve(to: CGPoint(x: x, y: py), control: CGPoint(x: x + dx * 0.82, y: py - length * 0.16))
            }
            context.fill(blades, with: .color(color))
            if i.isMultiple(of: 4) {
                let petal = (i % 3 == 0 ? RGB(0xFFA895) : ink.light).color.opacity(0.82)
                for j in 0..<5 {
                    let a = Double(j) * 1.257
                    context.oval(x + u * 0.022 * cos(a), py - length + u * 0.022 * sin(a), u * 0.016, u * 0.016, petal)
                }
            }
        }
        for perch in map.perches { draw(perch, in: context) }
    }

    private func draw(_ perch: ForestMap.Perch, in context: GraphicsContext) {
        let r = perch.width / 2, height = perch.height
        var c = context
        c.translateBy(x: perch.x, y: map.ground - height)
        c.oval(0, height, r * 1.15, u * 0.065, ink.ground[2].color.opacity(0.42))
        let cream = ink.light.mix(ink.haze, 0.28)
        switch perch.kind {
        case .stump:
            let bark = ink.trunk.mix(RGB(0x9F5247), 0.46)
            let shape = CGRect(x: -r, y: 0, width: 2 * r, height: height)
            c.wash(Path(roundedRect: shape, cornerRadius: r * 0.15), [bark, ink.trunk], from: 0, to: height)
            for i in -3...3 {
                c.oval(Double(i) * 0.245 * r, height * 0.56, r * 0.035, height * 0.34, ink.trunk.color.opacity(0.52))
            }
            let wood = cream.mix(bark, 0.45)
            c.oval(0, 0, r, r * 0.22, bark.color)
            c.oval(0, 0, r * 0.89, r * 0.17, wood.color)
            c.oval(0, 0, r * 0.61, r * 0.11, bark.color.opacity(0.52))
            c.oval(0, 0, r * 0.51, r * 0.083, wood.color)
        case .mushroom:
            c.oval(0, height * 0.62, r * 0.32, height * 0.42, cream.mix(ink.trunk, 0.16).color)
            c.oval(0, height * 0.52, r * 0.95, height * 0.1, cream.color)
            var cap = Path()
            cap.move(to: CGPoint(x: -r, y: height * 0.52))
            cap.addCurve(to: CGPoint(x: r, y: height * 0.52), control1: CGPoint(x: -r * 0.87, y: -height * 0.19),
                         control2: CGPoint(x: r * 0.87, y: -height * 0.19))
            c.wash(cap, [RGB(0xF98875), RGB(0xB73460).mix(ink.trunk, 0.39)], from: 0, to: height * 0.5)
            for (dx, dy, s) in [(-0.58, 0.35, 0.08), (-0.21, 0.18, 0.135), (0.25, 0.31, 0.09), (0.61, 0.32, 0.06)] {
                c.oval(dx * r, dy * height, s * r, s * r * 0.63, cream.color)
            }
        case .rock:
            var stone = Path()
            stone.addLines([CGPoint(x: -r, y: height), CGPoint(x: -0.87 * r, y: height * 0.4), CGPoint(x: -r * 0.41, y: 0),
                            CGPoint(x: r * 0.48, y: 0), CGPoint(x: r, y: height * 0.76), CGPoint(x: r * 0.9, y: height)])
            c.wash(stone, [ink.ridges[0], ink.treeLines[1]], from: 0, to: height)
            c.oval(0, 0, r * 0.5, r * 0.06, ink.foliageLight.color)
        }
    }
}
