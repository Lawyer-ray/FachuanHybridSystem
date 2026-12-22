import Foundation

/// 每天一片森林。地形和枝干只在构图时生成；绘制、投果、命中共用同一套坐标。
struct ForestMap {
    struct Tree {
        struct Bough {
            let root: CGPoint
            let tip: CGPoint
            let span: CGFloat

            func point(_ t: CGFloat) -> CGPoint {
                CGPoint(x: root.x + (tip.x - root.x) * t,
                        y: root.y + (tip.y - root.y) * (t + 0.17 * sin(.pi * t)))
            }
        }

        let foot: CGPoint
        let height, radius, inward: CGFloat
        let seed: UInt64
        // 局部坐标以根为原点，正 x 朝湖心，负 y 朝上。冷杉没有横向伸出的主枝。
        let boughs: [Bough]

        init(foot: CGPoint, height: CGFloat, radius: CGFloat, inward: CGFloat, seed: UInt64, pine: Bool) {
            self.foot = foot
            self.height = height
            self.radius = radius
            self.inward = inward
            self.seed = seed
            guard pine else { boughs = []; return }
            var random = ForestRandom(seed: seed)
            // 主枝的疏密、长度不等，树冠间能透出湖面和远峰。
            let branches = [(0.58, 0.71, 0.76), (0.29, 0.41, 0.38), (0.41, 0.51, 0.60),
                            (0.53, 0.60, 0.35), (0.64, 0.81, 0.47), (0.72, 0.86, 0.94),
                            (0.82, 0.94, 0.50), (0.90, 1.00, 0.27)]
            boughs = branches.map { base, end, length in
                let x = Self.bend(base) * radius
                let tip = CGPoint(x: radius * length * random.next(0.86, 1.04), y: -height * (end + random.next(-0.028, 0.028)))
                return Bough(root: CGPoint(x: x, y: -height * base), tip: tip, span: radius * random.next(0.16, 0.26))
            }
        }

        static func bend(_ t: Double) -> Double { 0.13 * t - 0.069 * sin(8 * t) + 0.028 * sin(15 * t) }

        private func project(_ tip: CGPoint) -> CGPoint {
            CGPoint(x: foot.x + inward * tip.x, y: foot.y + tip.y)
        }

        var crown: CGPoint {
            project(boughs.first?.tip ?? CGPoint(x: 0, y: -height * 0.64))
        }

        /// 点侧枝就从那根枝梢落果；摇树干时从伸向湖心的主枝落果。
        func fruitSource(at p: CGPoint) -> CGPoint? {
            let x = (p.x - foot.x) * inward, y = p.y - foot.y
            let t = -y / height
            guard (0...1.08).contains(t) else { return nil }
            if boughs.isEmpty {
                let span = radius * (t < 0.1 ? 0.11 : max(0.08, 1 - t))
                return abs(x) < span ? crown : nil
            }
            var nearest: Bough?
            var distance = CGFloat.infinity
            for b in boughs where foot.y + b.tip.y >= 0 {
                let d = hypot(x - b.tip.x, 1.6 * (y - b.tip.y))
                let progress = (x - b.root.x) / (b.tip.x - b.root.x)
                let onStem = (0...1).contains(progress) && abs(y - b.point(progress).y) < b.span * 0.52
                if d < distance, d < b.span * 1.22 || onStem {
                    nearest = b
                    distance = d
                }
            }
            if let nearest { return project(nearest.tip) }
            return abs(x - radius * Self.bend(t)) < radius * (0.21 - 0.13 * t) ? crown : nil
        }
    }

    struct Perch {
        enum Kind { case stump, rock }
        let kind: Kind
        let x, width, height: CGFloat

        func contains(_ px: CGFloat) -> Bool { abs(x - px) <= width * 0.44 }
    }

    struct Star {
        let point: CGPoint
        let radius, phase: Double
    }

    let size: CGSize
    let seed: UInt64
    let palette: ForestPalette
    let hour: Double
    let unit: CGFloat
    let lake: CGRect
    let coast: Coast
    let ground: CGFloat
    let ridges: [[CGPoint]]
    let stars: [Star]
    let trees: [Tree]
    let perches: [Perch]

    init(size: CGSize, seed: UInt64, hour: Double) {
        let w = max(1, size.width), h = max(1, size.height)
        self.size = CGSize(width: w, height: h)
        self.seed = seed
        self.hour = hour
        palette = .at(hour: hour)
        let u = min(154, w * 0.196, h * 0.15)
        unit = u
        lake = CGRect(x: 0, y: h * 0.488, width: w, height: h * 0.221)
        coast = Coast(lake: lake, height: h, unit: u, seed: seed)
        ground = h * 0.848
        let ranges = Self.contours(width: w, height: h, seed: seed)
        ridges = ranges
        var random = ForestRandom(seed: seed &+ 1)
        stars = (0..<105).compactMap { i in
            let star = Star(point: CGPoint(x: random.next(0, w), y: random.next(0, h * 0.23)),
                            radius: i.isMultiple(of: 13) ? random.next(1, 1.6) : random.next(0.3, 0.86),
                            phase: random.next(0, 6.28))
            let column = Int(star.point.x / w * CGFloat(ranges[0].count - 1))
            let blocked = ranges.contains { $0[column].y <= star.point.y + star.radius }
            return blocked ? nil : star
        }
        // 一棵越出取景框的老松，另一岸只留几株细杉，不再左右镜像夹住天空。
        let mainSide = seed.isMultiple(of: 2) ? 0.0 : 1.0
        let farSide = 1 - mainSide
        func tree(_ side: Double, _ inset: Double, _ base: Double, _ height: Double, _ span: Double, pine: Bool = false) -> Tree {
            Tree(foot: CGPoint(x: w * abs(side - inset), y: h * base), height: h * height,
                 radius: min(w * span, h * span), inward: side == 0 ? 1 : -1, seed: random.bits(), pine: pine)
        }
        trees = [
            tree(mainSide, 0.126, 0.723, random.next(0.25, 0.34), 0.069),
            tree(farSide, 0.133, 0.702, random.next(0.26, 0.37), 0.07),
            tree(mainSide, 0.026, 0.794, 0.872, 0.301, pine: true),
            tree(farSide, 0.035, 0.761, random.next(0.55, 0.63), 0.155),
        ]
        perches = [
            Perch(kind: .stump, x: w * abs(mainSide - 0.22), width: u * 0.96, height: u * 0.37),
            Perch(kind: .rock, x: w * abs(farSide - 0.22), width: u * 1.04, height: u * 0.25),
        ]
    }

    /// 先定山口和山脊的走势，再逐级细分。窄高窗口收低山势，避免把远山拉成锯齿。
    private static func contours(width w: CGFloat, height h: CGFloat, seed: UInt64) -> [[CGPoint]] {
        let profiles = [
            [0.210, 0.237, 0.188, 0.257, 0.235, 0.286, 0.326, 0.314, 0.281, 0.231, 0.269, 0.198, 0.18],
            [0.263, 0.286, 0.257, 0.301, 0.343, 0.322, 0.358, 0.374, 0.337, 0.292, 0.249, 0.274, 0.256],
            [0.206, 0.266, 0.303, 0.337, 0.365, 0.403, 0.408, 0.402, 0.383, 0.365, 0.321, 0.29, 0.27],
            [0.341, 0.36, 0.389, 0.416, 0.438, 0.450, 0.426, 0.419, 0.411, 0.36, 0.31, 0.254, 0.215],
            [0.291, 0.324, 0.344, 0.391, 0.438, 0.452, 0.465, 0.473, 0.466, 0.45, 0.43, 0.394, 0.36],
        ]
        var random = ForestRandom(seed: seed)
        let relief = min(1.08, max(0.69, w / h * 0.68 + 0.44))
        return profiles.enumerated().map { layer, line in
            var values = line.map { $0 + random.next(-0.015, 0.015) * (1 - Double(layer) * 0.16) }
            var amplitude = [0.033, 0.023, 0.015, 0.011, 0.006][layer]
            for _ in 0..<5 {
                var next = [values[0]]
                for (a, b) in zip(values, values.dropFirst()) {
                    next.append((a + b) / 2 + random.next(-amplitude, amplitude))
                    next.append(b)
                }
                values = next
                amplitude *= 0.59
            }
            return values.enumerated().map { i, y in
                CGPoint(x: w * CGFloat(i) / CGFloat(values.count - 1), y: h * (0.488 - (0.488 - y) * relief))
            }
        }
    }

    func shore(_ x: CGFloat) -> CGFloat {
        Self.shore(x, in: lake)
    }

    static func shore(_ x: CGFloat, in lake: CGRect) -> CGFloat {
        let t = x / lake.width
        let edge = pow(abs(2 * t - 1), 1.8)
        let rise = 0.33 * edge + 0.052 * (1 + sin(14 * t + 0.8)) + 0.014 * (1 + sin(39 * t))
        return lake.maxY - lake.height * rise
    }

    func reachable(_ x: CGFloat) -> CGFloat {
        // 在边缘也能转身、展开飞叶尾尖；两处台面的中心仍可达。
        let margin = unit * 1.1
        return min(max(x, margin), size.width - margin)
    }

    func surface(at x: CGFloat) -> CGFloat {
        ground - (perches.first { $0.contains(x) }?.height ?? 0)
    }

    /// 月亮跨过午夜，位置连续；日月在交接时从天际淡入、淡出。
    var light: (point: CGPoint, alpha: Double, moon: Bool) {
        let moon = hour >= 18.75 || hour < 5.5
        let t = moon ? ((hour < 5.5 ? hour + 24 : hour) - 18.75) / 10.75 : (hour - 5.5) / 13.25
        let x = size.width * (0.409 + 0.19 * t)
        let y = size.height * (0.299 - 0.157 * sin(.pi * t))
        return (CGPoint(x: x, y: y), min(1, 12 * min(t, 1 - t)), moon)
    }
}

/// SplitMix64，景物与松鼠各自持有种子，增减一片草叶不会改变松鼠的路线。
struct ForestRandom {
    private var state: UInt64

    init(seed: UInt64) { state = seed }

    mutating func bits() -> UInt64 {
        state &+= 0x9E37_79B9_7F4A_7C15
        var z = state
        z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
        z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
        return z ^ (z >> 31)
    }

    mutating func next(_ lo: Double, _ hi: Double) -> Double {
        lo + (hi - lo) * Double(bits() >> 11) / 9_007_199_254_740_992
    }
}
