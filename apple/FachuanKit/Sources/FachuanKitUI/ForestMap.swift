import Foundation

/// 每天一片森林。取景、命中与落脚点用同一套坐标；不在绘制循环中抽随机数。
struct ForestMap {
    struct Tree {
        let foot: CGPoint
        let height: CGFloat
        let radius: CGFloat
        let oak: Bool
        let seed: UInt64

        var crown: CGPoint { CGPoint(x: foot.x, y: foot.y - height + radius) }

        func contains(_ p: CGPoint) -> Bool {
            let y = foot.y - p.y
            guard y >= 0, y <= height else { return false }
            if abs(p.x - foot.x) < radius * 0.16 { return true }
            if oak { return hypot(p.x - crown.x, p.y - crown.y) < radius }
            return y > height * 0.12 && abs(p.x - foot.x) < radius * (1 - y / height) * 1.15
        }
    }

    struct Perch {
        enum Kind { case stump, mushroom, rock }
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
        lake = CGRect(x: 0, y: h * 0.51, width: w, height: h * 0.17)
        ground = h * 0.848
        var random = ForestRandom(seed: seed)
        var contours: [[CGPoint]] = []
        for layer in 0..<3 {
            let amplitude = [0.22, 0.14, 0.083][layer]
            let p = random.next(0, 6.28), q = random.next(0, 6.28)
            // 两岸高、中间低，给日月与倒影留出一道山谷。
            let points = (0...120).map { i in
                let t = Double(i) / 120
                let profile = 0.32 + 0.52 * abs(2 * t - 1) + 0.16 * sin(13 * t + p)
                    + 0.06 * cos(34 * t + q) + 0.025 * sin(87 * t + q) + random.next(-0.021, 0.021)
                return CGPoint(x: w * t, y: h * (0.503 - amplitude * profile))
            }
            contours.append(points)
        }
        ridges = contours
        stars = (0..<92).map { i in
            Star(point: CGPoint(x: random.next(0, w), y: random.next(0, h * 0.4)),
                 radius: i % 11 == 0 ? random.next(2, 3.7) : random.next(0.4, 1.2), phase: random.next(0, 6.28))
        }
        // 大树作两侧画框，中间是可点的湖，而不是一堵挡住远景的树墙。
        var grove: [Tree] = []
        for side in [0.0, 1.0] {
            let height = h * random.next(0.30, 0.44)
            let x = abs(side - random.next(0.145, 0.215)) * w
            grove.append(Tree(foot: CGPoint(x: x, y: h * 0.713), height: height,
                              radius: min(w * 0.10, height * 0.215), oak: false, seed: random.bits()))
        }
        for side in [0.0, 1.0] {
            let x = abs(side - random.next(0.015, 0.064)) * w
            grove.append(Tree(foot: CGPoint(x: x, y: h * 0.769), height: h * random.next(0.56, 0.72),
                              radius: min(w * 0.24, h * 0.214), oak: true, seed: random.bits()))
        }
        trees = grove
        let second: Perch.Kind = seed.isMultiple(of: 3) ? .rock : .mushroom
        let left = seed.isMultiple(of: 2) ? 0.22 : 0.78
        perches = [
            Perch(kind: .stump, x: w * left, width: u * 0.96, height: u * 0.42),
            Perch(kind: second, x: w * (1 - left), width: u * 1.03, height: u * (second == .rock ? 0.31 : 0.54)),
        ]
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
        let x = size.width * (0.322 + 0.356 * t)
        let y = size.height * (0.384 - 0.232 * sin(.pi * t))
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
