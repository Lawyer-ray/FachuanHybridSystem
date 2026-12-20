import SwiftUI

/// 底画只随窗口、日期和本地钟点更新；逐帧变化的水光、薄雾和松鼠在另一个 Canvas。
struct LoginLandscape: View, Equatable {
    let map: ForestMap

    nonisolated static func == (lhs: Self, rhs: Self) -> Bool {
        lhs.map.seed == rhs.map.seed && lhs.map.size == rhs.map.size && lhs.map.hour == rhs.map.hour
    }

    var body: some View {
        Canvas(opaque: true) { context, size in
            let painter = ForestPainter(map: map)
            painter.sky(in: context)
            painter.ranges(in: context)
            painter.water(in: context)
            painter.meadow(in: context)
            context.grain(in: CGRect(origin: .zero, size: size))
        }
    }
}

struct ForestPainter {
    let map: ForestMap
    var w: CGFloat { map.size.width }
    var h: CGFloat { map.size.height }
    var u: CGFloat { map.unit }
    var ink: ForestPalette { map.palette }

    fileprivate func sky(in c: GraphicsContext) {
        let rect = CGRect(x: 0, y: 0, width: w, height: map.lake.minY + 1)
        let light = map.light
        let p = light.point
        c.wash(Path(rect), [ink.skyTop, ink.skyMid, ink.skyLow], from: 0, to: h * 0.34)
        c.glow(at: CGPoint(x: p.x, y: h * 0.32), radius: w * 0.55, color: ink.haze.color.opacity(0.19))
        let r = min(w, h) * (light.moon ? 0.025 : 0.03)
        var disc = c
        disc.opacity = light.alpha
        let glow = ink.light.color
        disc.glow(at: p, radius: r * 11.5, color: glow.opacity(light.moon ? 0.07 : 0.32))
        disc.glow(at: p, radius: r * 4.5, color: glow.opacity(0.32))
        disc.glow(at: p, radius: r * 1.55, color: glow.opacity(0.72))
        disc.oval(p.x, p.y, r, r, glow.opacity(0.96))
        if light.moon {
            disc.mist(p.x, p.y, width: r * 1.99, height: r * 1.85, angle: -0.45, color: ink.skyMid.color.opacity(0.19))
            if ink.stars > 0.1 { galaxy(in: c) }
        }
        var random = ForestRandom(seed: map.seed &+ 4)
        for i in 0..<19 {
            let high = i < 8
            let x = random.next(-0.1, 1.1) * w
            let y = h * (high ? random.next(0, 0.22) : random.next(0.22, 0.32))
            let height = h * (high ? random.next(0.045, 0.135) : random.next(0.008, 0.031))
            let tint = i.isMultiple(of: 5) ? ink.skyTop : ink.cloud
            c.mist(x, y, width: w * random.next(0.37, 1.22), height: height, angle: high ? -0.09 : 0.014,
                   color: tint.color.opacity(random.next(0.09, 0.36) * (1 - 0.6 * ink.night)))
        }
    }

    /// 细碎、静止的星尘和飘带留在底画；只有稀疏的亮星在天气层闪烁。
    private func galaxy(in c: GraphicsContext) {
        var sky = c
        sky.opacity = pow(ink.stars, 1.7)
        sky.translateBy(x: 0.5 * w, y: 0.076 * h)
        sky.rotate(by: .radians(atan(-0.205 * h / w)))
        var random = ForestRandom(seed: map.seed &+ 23)
        let extent = hypot(w, 0.205 * h)
        for i in 0..<16 {
            let x = extent * random.next(-0.52, 0.52)
            let y = h * random.next(-0.022, 0.022)
            let tone = [ink.cloud, RGB(0xB092DF), ink.skyTop, RGB(0x65B8F2)][i % 4]
            sky.mist(x, y, width: extent * random.next(0.23, 0.78), height: h * random.next(0.02, 0.11),
                     angle: random.next(-0.08, 0.08), color: tone.color.opacity(0.21))
        }
        var dust = Path()
        for _ in 0..<850 {
            let x = random.next(-0.5, 0.5) * extent
            let y = (random.next(-1, 1) + random.next(-1, 1)) * 0.027 * h
            let r = random.next(0.16, 0.64)
            dust.addEllipse(in: CGRect(x: x, y: y, width: r * 2, height: r * 2))
        }
        sky.fill(dust, with: .color(ink.light.color.opacity(0.33)))
    }

    fileprivate func ranges(in c: GraphicsContext) {
        let horizon = map.lake.minY
        let tones = ink.ridges + ink.treeLines
        var random = ForestRandom(seed: map.seed &+ 7)
        c.wash(Path(map.lake), [ink.lakeTop, ink.lakeBottom], from: horizon, to: map.lake.maxY)
        for (i, crest) in map.ridges.enumerated() {
            var mountain = Path()
            mountain.addLines(crest)
            mountain.addLine(to: CGPoint(x: w, y: horizon + 0.5))
            mountain.addLine(to: CGPoint(x: 0, y: horizon + 0.5))
            mountain.closeSubpath()
            let tone = tones[i]
            let base = tone.mix(ink.haze, i == 4 ? 0.092 : 0.73 - Double(i) * 0.07)
            let start = h * (0.205 + 0.043 * Double(i))
            let end = min(horizon, start + 0.156 * h)
            if i >= 2 {
                var wood = Path()
                for pt in crest {
                    let height = u * random.next(0.009, 0.022) * Double(i - 1)
                    wood.fir(at: CGPoint(x: pt.x, y: pt.y + 1), height: height + 1, random: &random)
                }
                c.wash(wood, [tone, base], from: start, to: end)
            }
            c.wash(mountain, [tone, base], from: start, to: end)
            if i < 3 { slopes(in: c, ridge: crest, mask: mountain, tone: tone, random: &random) }
            // 山脚的雾在下一层山后面，而不是一层盖住整个景深的白纱。
            if i < 4 {
                let altitude = 0.338 + 0.039 * Double(i)
                for _ in 0..<5 {
                    c.mist(random.next(0, w), h * (altitude + random.next(-0.03, 0.016)),
                           width: w * random.next(0.48, 0.99), height: h * random.next(0.023, 0.09),
                           angle: random.next(-0.064, 0.034), color: ink.haze.color.opacity(random.next(0.23, 0.69)))
                }
            }
            var reflection = c
            reflection.clip(to: Path(map.lake))
            reflection.translateBy(x: 0, y: 1.76 * horizon)
            reflection.scaleBy(x: 1, y: -0.76)
            reflection.opacity = 0.42
            reflection.wash(mountain, [tone, base], from: start, to: end)
        }
    }

    /// 顺脊线明暗变化刻出碎岩，坡纹在雾里消失。把同一侧的笔触合并，避免逐笔创建渐变。
    private func slopes(in c: GraphicsContext, ridge: [CGPoint], mask: Path, tone: RGB, random: inout ForestRandom) {
        var shade = Path(), sun = Path()
        let source = map.light.point.x
        for i in stride(from: 2, to: ridge.count - 3, by: 2) {
            let p = ridge[i], q = ridge[i + 2]
            let slope = q.y - ridge[i - 2].y
            let lit = (source - p.x) * slope > 0
            let sign: CGFloat = slope > 0 ? 1 : -1
            let drop = h * random.next(0.027, 0.116)
            let drift = min(h, w) * random.next(0.023, 0.084) * sign
            var points = [p, q]
            for j in 1...5 {
                let v = Double(j) / 5
                let dx = drift * v + drop * random.next(-0.082, 0.082)
                points.append(CGPoint(x: q.x + dx, y: q.y + drop * v))
            }
            for j in (2...5).reversed() {
                points.append(CGPoint(x: points[j].x - w * random.next(0.002, 0.013), y: points[j].y))
            }
            if lit { sun.addLines(points); sun.closeSubpath() }
            else { shade.addLines(points); shade.closeSubpath() }
        }
        var layer = c
        layer.clip(to: mask)
        let start = CGPoint(x: 0, y: mask.boundingRect.minY)
        let end = CGPoint(x: 0, y: map.lake.minY)
        let face = ink.light.color.opacity(0.23 - 0.09 * ink.night)
        for (path, color) in [(sun, face), (shade, tone.mix(ink.trunk, 0.75).color.opacity(0.16))] {
            layer.fill(path, with: .linearGradient(Gradient(colors: [color, .clear]), startPoint: start, endPoint: end))
        }
    }
}

extension GraphicsContext {
    func wash(_ path: Path, _ colors: [RGB], from y1: CGFloat, to y2: CGFloat, opacity: Double = 1) {
        fill(path, with: .linearGradient(Gradient(colors: colors.map { $0.color.opacity(opacity) }),
                                        startPoint: CGPoint(x: 0, y: y1), endPoint: CGPoint(x: 0, y: y2)))
    }

    func oval(_ x: CGFloat, _ y: CGFloat, _ rx: CGFloat, _ ry: CGFloat, _ color: Color) {
        let rect = CGRect(x: x - rx, y: y - ry, width: rx * 2, height: ry * 2)
        fill(Path(ellipseIn: rect), with: .color(color))
    }
}
