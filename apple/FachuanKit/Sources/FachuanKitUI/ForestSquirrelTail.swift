import SwiftUI

/// 每个贝塞尔控制点依次给出：母版团坐、弯月前扑、飞叶展开。
/// 在卷尖处把长曲线细分成与分叉相同的段数，三层颜色共用同一条变形轨迹。
struct SquirrelTail {
    let reach: Double
    let spread: Double
    let profile: Double
    let swing: Double
    let chin: CGPoint

    // 转身时整个尾蓬绕到脑后，保留厚度；红弧在正面变成左右对称的托底。
    private var behind: CGAffineTransform {
        let t = 1 - profile
        return CGAffineTransform(translationX: 209 - 64 * t, y: 118 + 21 * t)
            .scaledBy(x: 1 - 0.55 * t, y: 1 - 0.55 * t).translatedBy(x: -209, y: -118)
    }

    private func p(_ x: Double, _ y: Double, _ runX: Double, _ runY: Double, _ leafX: Double, _ leafY: Double,
                   bend: (Double, Double) = (0, 0)) -> CGPoint {
        let seated = CGPoint(x: x, y: y).applying(ForestPose.seated)
        let a = seated.x + (runX - seated.x) * reach
        let b = seated.y + (runY - seated.y) * reach
        // 尾根先松开，尖端稍后才挑起。回卷沿原路反向走，金纹不会离开轮廓。
        let tip = min(1, max(0, (150 - b) / 126))
        let u = min(1, max(0, (spread - 0.16 * tip) / 0.84))
        let open = u * u * (3 - 2 * u)
        let dx = leafX + 7 * reach - a
        let dy = leafY - 5 - (18 - 9 * tip) * reach - b
        let wave = swing * tip * tip
        // 卷心沿弧形轨迹翻出，避免中途内纹与自己相交。
        let curl = 4 * open * (1 - open)
        let point = CGPoint(x: a + dx * open + wave + bend.0 * curl,
                            y: b + dy * open + wave * (open - 0.18) + bend.1 * curl)
        return profile == 1 ? point : point.applying(behind)
    }

    private func arc(_ x: Double, _ y: Double, _ frontX: Double, _ frontY: Double) -> CGPoint {
        CGPoint(x: frontX + (x - frontX) * profile, y: frontY + (y - frontY) * profile)
    }

    /// 前后两面沿同一段曲线收底。转到正面、尾尖藏到脑后时，接点才移到另一侧脸颊。
    private var joint: CGPoint {
        let edge = p(249, 110, 256.4, 97, 262.3, 160.3)
        let t = min(1, profile * 3)
        return CGPoint(x: (chin.x + 118.5) * (1 - t) + edge.x * t, y: chin.y * (1 - t) + edge.y * t)
    }

    private func underside(_ path: inout Path) {
        let seam = joint
        let r = reach
        let s = spread * spread * (3 - 2 * spread)
        let dx = 12.4 * r + (22.6 - 8 * r) * s
        let dy = 56 + 2 * r - (35 + 6 * r) * s
        let c1 = CGPoint(x: seam.x - dx * profile - 4 * (1 - profile), y: seam.y + 43 + (dy - 43) * profile)
        path.cubic(c1, arc(194 + 3 * r, 205 - 21 * r, 179, 205), arc(143 - 12 * r, 205 - 21 * r, 145, 205))
    }

    var plume: Path {
        var path = Path()
        path.move(to: CGPoint(x: 119, y: 148))
        path.addQuadCurve(to: p(130, 188, 149, 148, 149, 165), control: CGPoint(x: 134, y: 163 - 18 * reach))
        path.cubic(p(157, 165, 194, 136, 213, 157), p(219, 106, 225, 93, 194, 100), p(188, 81, 206, 72, 221, 72))
        path.cubic(p(174, 81, 191, 73, 235, 57), p(163, 74, 178, 63, 249, 54), p(158, 59, 178, 47, 262, 50.5))
        path.cubic(p(150, 35, 178, 27, 275, 47), p(166, 11, 195, 17, 286, 44, bend: (2, -3)), p(191, 11, 214, 20, 296, 29))
        path.cubic(p(210, 11, 230, 22, 303, 53, bend: (1, -6)), p(226, 24, 243, 33, 294, 71),
                   p(236, 44, 251, 49, 287, 81, bend: (3, -3)))
        path.cubic(p(239, 50, 253, 53, 295, 79, bend: (-1, 0)), p(241, 56, 254, 58, 300, 76, bend: (-1, 2)),
                   p(243, 63, 256, 63, 303, 71, bend: (-3, 6)))
        path.cubic(p(247, 77, 258, 74, 301.4, 103), p(249, 93, 258, 85, 288, 136), joint)
        underside(&path)
        path.closeSubpath()
        return path
    }

    private var flare: Path {
        var path = Path()
        let root = p(161, 162, 151, 148, 152, 170)
        path.move(to: root)
        path.cubic(p(187, 137, 197, 131, 208, 158), p(198, 108, 223, 98, 196, 104), p(188, 81, 206, 72, 229, 81))
        path.cubic(p(174, 81, 189, 73, 247, 69), p(163, 74, 178, 62, 271, 66, bend: (-3, -6)),
                   p(158, 59, 178, 47, 282, 55, bend: (0, -5)))
        path.cubic(p(151, 28, 187, 27, 272, 64, bend: (17, -2)), p(208, 14, 211, 29, 268, 82, bend: (7, 2)),
                   p(221, 78, 225, 54, 259, 103))
        path.cubic(p(234, 142, 244, 93, 247, 131), p(179, 189, 220, 145, 225, 166), p(109, 217, 154, 164, 135, 193))
        path.addQuadCurve(to: root, control: p(135, 185, 152, 157, 114, 173))
        return path
    }

    private var gold: Path {
        var path = Path()
        let root = p(161, 162, 187, 127, 174, 164)
        path.move(to: root)
        path.cubic(p(187, 137, 208, 106, 229, 145), p(198, 108, 218, 86, 202, 93), p(188, 81, 206, 72, 247, 76))
        path.cubic(p(174, 81, 189, 72, 253, 74, bend: (0, -4)), p(163, 74, 179, 64, 260, 72, bend: (2, -2)),
                   p(158, 59, 178, 47, 267, 68, bend: (5, -2)))
        path.cubic(p(169, 83, 185, 70, 276, 64, bend: (-4, -13)), p(212, 56, 218, 49, 286, 57, bend: (-17, -5)),
                   p(177, 36, 197, 34, 291, 45, bend: (3, -2)))
        path.cubic(p(197, 38, 213, 36, 285, 74, bend: (3, 0)), p(208, 61, 224, 51, 255, 86, bend: (3, 0)),
                   p(206, 89, 224, 70, 242, 114))
        path.cubic(p(205.6, 92, 224, 72, 242, 111), p(205, 95, 224, 75, 242, 107), p(205, 98, 223, 77, 242, 104))
        path.cubic(p(200, 121, 221, 93, 222, 133), p(186, 146, 210, 112, 225, 157), root)
        return path
    }

    var wrap: Path {
        let r = reach
        let s = spread * spread * (3 - 2 * spread)
        let seam = joint
        var path = Path()
        path.move(to: chin)
        path.cubic(arc(chin.x + 38 + 5 * r, 197 - 21 * r, 111, 179),
                   arc(seam.x - 17 - 21 * r - 37 * s, 156 - r + s * (20 - 16 * r), 179, 179), seam)
        underside(&path)
        path.cubic(arc(97 - 4 * r, 205 - 21 * r, 111, 205), arc(chin.x + 5 + 4 * r, 179 - 10 * r, 89, 178), chin)
        return path
    }

    func drawPlume(in context: GraphicsContext) {
        var c = context
        let outline = plume
        c.fill(outline, with: .linearGradient(Self.brush, startPoint: CGPoint(x: 223, y: 19), endPoint: CGPoint(x: 195, y: 183)))
        c.clip(to: outline)
        c.wash(flare, [RGB(0xFF8312), RGB(0xFF4209), RGB(0xD60B39)], from: 39, to: 160)
        c.wash(gold, [RGB(0xFFF9BD), RGB(0xFFE57B), RGB(0xFFAD12)], from: 34, to: 147)
    }

    func drawWrap(in context: GraphicsContext) {
        context.fill(wrap, with: .linearGradient(Self.amber, startPoint: CGPoint(x: 201, y: 109 - 11 * reach),
                                                 endPoint: CGPoint(x: 145, y: 205 - 21 * reach)))
    }

    private static let brush = Gradient(stops: [
        .init(color: RGB(0xFFDC40).color, location: 0), .init(color: RGB(0xFFA40B).color, location: 0.36),
        .init(color: RGB(0xFF5419).color, location: 0.78), .init(color: RGB(0xF52D30).color, location: 1),
    ])
    private static let amber = Gradient(colors: [RGB(0xFF940B).color, RGB(0xFF4213).color, RGB(0xE90D50).color])
}

extension Path {
    /// 控制点的顺序与品牌 SVG 的 C 命令一致。
    mutating func cubic(_ c1: CGPoint, _ c2: CGPoint, _ end: CGPoint) {
        addCurve(to: end, control1: c1, control2: c2)
    }
}
