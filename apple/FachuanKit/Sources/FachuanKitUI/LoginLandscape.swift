import SwiftUI

/// 天空、远山和地表只随窗口、日期和本地钟点更新，不在松鼠的逐帧循环里重新生成。
struct LoginLandscape: View, Equatable {
    let map: ForestMap

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.map.seed == rhs.map.seed && lhs.map.size == rhs.map.size && lhs.map.hour == rhs.map.hour
    }

    var body: some View {
        Canvas(opaque: true) { context, _ in
            let painter = ForestPainter(map: map)
            painter.sky(in: context)
            painter.ranges(in: context)
            painter.water(in: context)
            painter.meadow(in: context)
        }
    }
}

struct ForestPainter {
    let map: ForestMap
    var w: CGFloat { map.size.width }
    var h: CGFloat { map.size.height }
    var u: CGFloat { map.unit }
    var ink: ForestPalette { map.palette }

    fileprivate func sky(in context: GraphicsContext) {
        let rect = CGRect(x: 0, y: 0, width: w, height: map.lake.minY + 1)
        context.wash(Path(rect), [ink.skyTop, ink.skyMid, ink.skyLow], from: 0, to: rect.maxY)
        let light = map.light
        let r = min(w, h) * (light.moon ? 0.055 : 0.062)
        context.glow(at: CGPoint(x: light.point.x, y: h * 0.42), radius: w * 0.68, color: ink.haze.color.opacity(0.43))
        var sun = context
        sun.opacity = light.alpha
        sun.glow(at: light.point, radius: r * 4.9, color: ink.light.color.opacity(0.33))
        sun.glow(at: light.point, radius: r * 1.9, color: ink.light.color.opacity(0.48))
        sun.translateBy(x: light.point.x, y: light.point.y)
        var disc = Path(ellipseIn: CGRect(x: -r, y: -r, width: 2 * r, height: 2 * r))
        if light.moon {
            let mask = Path(ellipseIn: CGRect(x: -r * 0.42, y: -r * 1.36, width: 1.78 * r, height: 1.78 * r))
            disc = disc.subtracting(mask)
        }
        sun.fill(disc, with: .color(ink.light.color))
        // 一缕低云接住日光。各层在山脊后截断，不会穿过山尖。
        var random = ForestRandom(seed: map.seed &+ 4)
        for _ in 0..<14 {
            let x = random.next(0, w), y = random.next(h * 0.24, h * 0.43)
            let width = random.next(0.08, 0.33) * w
            let line = CGRect(x: x - width / 2, y: y, width: width, height: random.next(0.002, 0.009) * h)
            context.fill(Path(ellipseIn: line), with: .color(ink.cloud.color.opacity(random.next(0.09, 0.26))))
        }
    }

    fileprivate func ranges(in context: GraphicsContext) {
        let horizon = map.lake.minY
        var random = ForestRandom(seed: map.seed &+ 7)
        for (i, points) in map.ridges.enumerated() {
            var silhouette = Path()
            silhouette.addLines(points)
            silhouette.addLine(to: CGPoint(x: w, y: horizon + 1))
            silhouette.addLine(to: CGPoint(x: 0, y: horizon + 1))
            silhouette.closeSubpath()
            let tone = ink.ridges[i]
            context.wash(silhouette, [tone, tone.mix(ink.haze, 0.5)], from: h * (0.31 + Double(i) * 0.057), to: horizon)
            // 山峰背光面。稀疏折线随山势延伸，不复制一排同形三角形。
            if i == 0 {
                var slopes = context
                slopes.clip(to: silhouette)
                for j in stride(from: 3, to: points.count, by: 7) {
                    let a = points[j]
                    let sign: CGFloat = a.x < map.light.point.x ? -1 : 1
                    var facet = Path()
                    facet.addLines([a, CGPoint(x: a.x + sign * 0.052 * w, y: a.y + 0.053 * h),
                                    CGPoint(x: a.x + sign * 0.034 * w, y: a.y + 0.05 * h),
                                    CGPoint(x: a.x + sign * 0.148 * w, y: horizon),
                                    CGPoint(x: a.x + sign * 0.19 * w, y: a.y)])
                    slopes.fill(facet, with: .color(ink.ridges[1].color.opacity(0.16)))
                }
            }
        }
        // 两岸逐层朝湖心收窄，远松合成一条路径后一次填充。
        for i in 0..<2 {
            var trees = Path()
            for j in 0...176 {
                let t = Double(j) / 176
                let edge = pow(abs(t * 2 - 1), 1.65)
                let depth = h * (i == 0 ? 0.075 : 0.04) * edge
                let y = horizon - depth - h * (i == 0 ? 0.013 : 0.003) * (1 + sin(19 * t))
                let height = random.next(0.004, 0.018) * h * (0.58 + edge)
                let x = w * t
                trees.move(to: CGPoint(x: x - w * 0.008, y: horizon + 1))
                trees.addLine(to: CGPoint(x: x - w * 0.004, y: y))
                trees.addLine(to: CGPoint(x: x, y: y - height))
                trees.addLine(to: CGPoint(x: x + w * 0.004, y: y))
                trees.addLine(to: CGPoint(x: x + w * 0.008, y: horizon + 1))
            }
            context.fill(trees, with: .color(ink.treeLines[i].color))
        }
    }

    fileprivate func water(in context: GraphicsContext) {
        let lake = map.lake
        context.wash(Path(lake), [ink.lakeTop, ink.lakeBottom], from: lake.minY, to: lake.maxY)
        var water = context
        water.clip(to: Path(lake))
        let center = CGPoint(x: map.light.point.x, y: lake.minY)
        water.glow(at: center, radius: w * 0.27, color: ink.light.color.opacity(0.57 * map.light.alpha))
        var random = ForestRandom(seed: map.seed &+ 9)
        for _ in 0..<124 {
            let x = random.next(0, w), t = random.next(0, 1)
            let length = w * random.next(0.008, 0.088) * (0.3 + t)
            let color = (random.bits().isMultiple(of: 2) ? ink.light : ink.treeLines[0]).color
            water.oval(x, lake.minY + t * lake.height, length, 0.4 + t * 0.6, color.opacity(random.next(0.05, 0.26)))
        }
        for side in [0.0, 1.0] {
            var shore = context
            shore.translateBy(x: side * w, y: 0)
            if side == 1 { shore.scaleBy(x: -1, y: 1) }
            for tier in 0..<2 {
                let length = (tier == 0 ? 0.33 : 0.244) * w * random.next(0.92, 1.08)
                let base = lake.minY + lake.height * ((tier == 0 ? 0.19 : 0.64) + side * 0.085)
                let color = ink.treeLines[tier]
                var bank = Path()
                bank.move(to: CGPoint(x: 0, y: base))
                for j in 0...66 {
                    let t = Double(j) / 66, x = t * length
                    let top = base - h * (1 - t) * random.next(0.08, 0.16)
                    bank.addLine(to: CGPoint(x: x, y: top))
                    bank.addLine(to: CGPoint(x: x + length * 0.012, y: top + (base - top) * 0.36))
                }
                shore.fill(bank, with: .color(color.color))
                shore.oval(length * 0.45, base, length * 0.59, 1.8, color.color)
                shore.oval(length * 0.32, base + 5, length * 0.6, 1.5, color.color.opacity(0.28))
            }
        }
    }
}

extension GraphicsContext {
    func wash(_ path: Path, _ colors: [RGB], from y1: CGFloat, to y2: CGFloat) {
        fill(path, with: .linearGradient(Gradient(colors: colors.map(\.color)),
                                        startPoint: CGPoint(x: 0, y: y1), endPoint: CGPoint(x: 0, y: y2)))
    }

    func oval(_ x: CGFloat, _ y: CGFloat, _ rx: CGFloat, _ ry: CGFloat, _ color: Color) {
        let rect = CGRect(x: x - rx, y: y - ry, width: rx * 2, height: ry * 2)
        fill(Path(ellipseIn: rect), with: .color(color))
    }
}
