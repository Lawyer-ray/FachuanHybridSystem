import SwiftUI

extension ForestMap {
    /// 湖岸每次构图只算一次。水光、涟漪和点按共用减去岬角、近岸的同一条路径。
    struct Coast {
        let land: Path
        let banks: [Bank]
        let water: Path

        init(lake: CGRect, height: CGFloat, unit: CGFloat, seed: UInt64) {
            var beach = Path()
            for i in 0...128 {
                let x = lake.width * CGFloat(i) / 128
                let p = CGPoint(x: x, y: ForestMap.shore(x, in: lake))
                if i == 0 { beach.move(to: p) } else { beach.addLine(to: p) }
            }
            beach.addLine(to: CGPoint(x: lake.width, y: height))
            beach.addLine(to: CGPoint(x: 0, y: height))
            beach.closeSubpath()
            land = beach
            var random = ForestRandom(seed: seed &+ 9)
            let steps = [(0.57, 0.046), (0.35, 0.155), (0.29, 0.29), (0.21, 0.43)]
            banks = steps.enumerated().map { i, step in
                let left = i.isMultiple(of: 2) == seed.isMultiple(of: 2)
                let foot = CGPoint(x: left ? 0 : lake.width, y: lake.minY + lake.height * step.1)
                return Bank(foot: foot, span: lake.width * step.0 * (left ? 1 : -1), height: height,
                            unit: unit, layer: i, random: &random)
            }
            var capes = Path()
            for bank in banks { capes.addPath(bank.outline) }
            water = Path(lake).subtracting(land).subtracting(capes)
        }
    }

    struct Bank {
        let foot: CGPoint
        let span: CGFloat
        let outline: Path

        init(foot: CGPoint, span: CGFloat, height: CGFloat, unit: CGFloat, layer: Int, random: inout ForestRandom) {
            self.foot = foot
            self.span = span
            let scale = 0.38 + 0.25 * Double(layer)
            var path = Path()
            path.move(to: foot)
            // 岛尖的树冠渐细。整条林线是一笔剪影，倒影也沿用这道轮廓。
            let count = 200 - 31 * layer
            for j in 0..<count {
                let t = Double(j) / Double(count)
                let depth = pow(1 - t, 1.45)
                let slope = 0.114 + 0.017 * sin(12 * t + Double(layer)) + 0.007 * cos(23 * t)
                let base = foot.y - height * scale * (slope * depth + random.next(0, 0.004))
                let tree = unit * scale * (0.086 + 0.16 * depth) * random.next(0.21, 1.32) * min(1, 12 * (1 - t))
                let x = foot.x + span * t
                path.addLine(to: CGPoint(x: x, y: base - 0.22 * tree))
                path.addLine(to: CGPoint(x: x + span / Double(count) * random.next(0.15, 0.85), y: base - tree))
            }
            path.addLine(to: CGPoint(x: foot.x + span, y: foot.y))
            path.closeSubpath()
            outline = path
        }
    }
}

extension ForestPainter {
    func water(in c: GraphicsContext) {
        let lake = map.lake
        let light = map.light
        var water = c
        water.clip(to: Path(lake))
        water.wash(Path(lake), [ink.lakeTop, ink.lakeBottom], from: lake.minY, to: lake.maxY, opacity: 0.37)
        // 先把远山的影子融进水中，再从远到近落下林岸和各自的倒影。
        var beam = water
        beam.translateBy(x: light.point.x, y: lake.minY)
        beam.scaleBy(x: 0.34, y: 1)
        beam.glow(at: .zero, radius: lake.height * 1.6, color: ink.light.color.opacity(0.72 * light.alpha))
        beam.scaleBy(x: 0.31, y: 1)
        beam.glow(at: .zero, radius: lake.height * 0.79, color: ink.light.color.opacity(0.67 * light.alpha))
        var random = ForestRandom(seed: map.seed &+ 11)
        for (i, bank) in map.coast.banks.enumerated() { headland(bank, layer: i, in: c) }
        water.clip(to: map.coast.water)
        let tones = [ink.light, ink.treeLines[1], ink.lakeTop]
        // 近处的水纹更宽，远处更密。笔触成束出现，留下平静的水面。
        for i in 0..<185 {
            let x = random.next(0, w), t = random.next(0, 1)
            let y = lake.minY + t * lake.height
            let width = w * random.next(0.01, 0.082) * (0.12 + t)
            for _ in 0..<4 {
                let dx = width * random.next(-1, 1), dy = u * random.next(-0.035, 0.035)
                water.oval(x + dx, y + dy, width * random.next(0.15, 1), random.next(0.22, 0.74),
                           tones[i % 3].color.opacity(random.next(0.045, 0.24)))
            }
        }
        for _ in 0..<168 {
            let t = random.next(0.013, 0.99)
            let width = u * (0.095 + t * 0.51)
            let x = light.point.x + width * (random.next(-0.57, 0.57) + random.next(-0.57, 0.57))
            let y = lake.minY + lake.height * t
            let intensity = light.alpha * random.next(0.14, 0.95) * (1 - t * 0.81)
            water.oval(x, y, width * random.next(0.045, 0.47), 0.24 + t * 0.88, ink.light.color.opacity(intensity))
        }
    }

    private func headland(_ bank: ForestMap.Bank, layer: Int, in c: GraphicsContext) {
        let y = bank.foot.y, top = bank.outline.boundingRect.minY
        let tone = ink.treeLines[0].mix(ink.foliageDark, 0.13 + 0.25 * Double(layer))
        let fog = tone.mix(ink.haze, 0.32 - 0.09 * Double(layer))
        c.wash(bank.outline, [tone, fog], from: top, to: y)
        var reflection = c
        reflection.translateBy(x: 0, y: y * 1.76)
        reflection.scaleBy(x: 1, y: -0.76)
        reflection.wash(bank.outline, [ink.lakeBottom, tone], from: top, to: y, opacity: 0.48)
        let length = abs(bank.span)
        c.oval(bank.foot.x + bank.span * 0.47, y, length * 0.54, 0.61, tone.color.opacity(0.73))
        c.oval(bank.foot.x + bank.span * 0.86, y + 1.5, length * 0.21, 0.54, ink.light.color.opacity(0.49))
    }
}

extension Path {
    /// 一笔画完远处的针叶树；林线按整片填色，不逐棵合成。
    mutating func fir(at p: CGPoint, height: CGFloat, random: inout ForestRandom) {
        let tip = CGPoint(x: p.x + random.next(-0.05, 0.05) * height, y: p.y - height)
        let width = height * random.next(0.095, 0.23)
        move(to: tip)
        for side in [-1.0, 1.0] {
            for j in 1...4 {
                let t = Double(side < 0 ? j : 5 - j) / 4
                let x = tip.x + (p.x - tip.x) * t
                let y = tip.y + height * t
                let dx = side * width * t * random.next(0.62, 1.2)
                if side > 0 { addLine(to: CGPoint(x: x + dx * 0.49, y: y - height * 0.08)) }
                addLine(to: CGPoint(x: x + dx, y: y))
                if side < 0 { addLine(to: CGPoint(x: x + dx * 0.49, y: y - height * 0.08)) }
            }
            if side < 0 { addLine(to: CGPoint(x: p.x, y: p.y + 1)) }
        }
        closeSubpath()
    }
}
