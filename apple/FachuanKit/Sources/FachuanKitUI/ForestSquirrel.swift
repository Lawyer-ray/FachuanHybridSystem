import SwiftUI

struct ForestSquirrel {
    let world: ForestWorld
    let map: ForestMap
    let covered: Bool

    private var t: Double { world.time }
    private var age: Double { t - world.since }
    private var asleep: Bool { world.mood == .sleeping && !covered }
    private var eating: Bool { world.mood == .eating && !covered }
    private var digging: Bool { world.mood == .digging && !covered }
    private var happy: Bool { world.mood == .cuddling || t - world.heart < 0.85 }

    func draw(in context: GraphicsContext) {
        let u = map.unit
        let pose = ForestPose(world, unit: u, covered: covered)
        let x = world.feet.x, y = world.feet.y
        let floor = map.surface(at: x)
        let lift = min(1, max(0, (floor - y) / u))
        context.oval(x, floor, u * (0.44 - 0.17 * lift), 0.061 * u, .black.opacity(0.18 - 0.10 * lift))
        context.oval(x, floor, u * 0.26, 0.029 * u, .black.opacity(0.18 * (1 - lift)))
        context.glow(at: CGPoint(x: x, y: y - u * 0.53), radius: 0.86 * u, color: .orange.opacity(0.10))
        var c = context
        c.concatenate(pose.scene)
        pose.tail.drawPlume(in: c)
        if pose.reach > 0 { back(in: c, pose: pose) }

        var head = c
        head.concatenate(pose.face)
        let peek = pow(max(0, sin(t * 3.35 - 0.7)), 4)
        let alert = world.tracking || world.acorn != nil
        let open = happy || eating || asleep || digging ? 0 : (alert ? 1 : peek * (1 - pose.reach))
        let face = SquirrelFace(time: t, look: pose.look, curious: open, shy: covered ? 1 : 0, doze: asleep ? 1 : 0)
        face.draw(in: head)
        pose.tail.drawWrap(in: c)
        if pose.reach > 0 { foreleg(in: c, pose: pose) }
        if eating { head.acorn(at: CGPoint(x: 87, y: 178), size: 45 - 16 * age, tilt: -0.28) }
        let pawLift = digging ? -1.4 - 1.4 * sin(t * 22) : eating ? 0.84 : 0
        face.paws(in: head, lift: pawLift, tuck: pose.reach, holding: eating)
        if !covered { expression(in: context, pose: pose) }
    }

    /// 后腰、蹬出的后爪和远侧前爪在弯月之后。收腿时沿原轮廓折回，不交叉淡化两只松鼠。
    private func back(in c: GraphicsContext, pose: ForestPose) {
        let r = pose.reach
        let fold = (1 - pose.extensionPhase) * 0.5
        func p(_ x: Double, _ y: Double) -> CGPoint {
            CGPoint(x: 136 + (x - 136) * r, y: 153 + (y - 153) * r)
        }
        // 落地时脚尖绕踝关节向前转，不把脚和脚尖沿两条直线分别拉回。
        let ankle = CGAffineTransform(translationX: 249 - 84 * fold, y: 167 + 30 * sin(fold * .pi / 2))
            .rotated(by: 0.96 * .pi * fold).translatedBy(x: -249, y: -167)
        func heel(_ x: Double, _ y: Double) -> CGPoint {
            let point = CGPoint(x: x, y: y).applying(ankle)
            return p(point.x, point.y)
        }
        var haunch = Path()
        haunch.move(to: p(91, 139))
        haunch.cubic(p(143, 141), p(169, 106 - 10 * fold), p(200 - 11 * fold, 141))
        haunch.cubic(p(217 - 11 * fold, 161 + 13 * fold), heel(237, 161), heel(250, 160))
        haunch.cubic(heel(262, 159), heel(265, 169), heel(252, 173))
        haunch.cubic(heel(229 + 5 * fold, 181 - 3 * fold), p(202 - 31 * fold, 168 + 5 * fold), p(186 - 25 * fold, 169))
        haunch.addLine(to: p(131, 173))
        haunch.closeSubpath()
        c.wash(haunch, [RGB(0xFFB11A), RGB(0xFF7110), RGB(0xF0321D)], from: 124, to: 174 + 12 * fold)
        var far = Path()
        let swing = 45 * fold
        let up = 10 * pose.footLift
        far.move(to: p(95, 147))
        far.cubic(p(111, 158), p(104 + swing, 178 - up), p(62 + swing, 189 - up))
        far.cubic(p(48 + swing, 193 - up), p(45 + swing, 185 - up), p(51 + swing, 179 - up))
        far.addQuadCurve(to: p(68, 142), control: p(62 + swing, 170 - up))
        c.fill(far, with: .linearGradient(Self.foot, startPoint: p(48 + swing, 190), endPoint: p(110, 148)))
        var paw = Path()
        paw.move(to: heel(242, 160))
        paw.cubic(heel(238, 166), heel(242, 172), heel(247, 174))
        paw.cubic(heel(263, 173), heel(266, 158), heel(250, 160))
        let toes = paw.boundingRect
        c.wash(paw, Self.toes, from: toes.minY, to: toes.maxY)
    }

    /// 近侧前爪从红弧上探出，着地时向后划、离地时收回。脚尖和爪纹跟同一个腕点走。
    private func foreleg(in c: GraphicsContext, pose: ForestPose) {
        let r = pose.reach
        let stride = 24 * (1 - pose.extensionPhase)
        let up = 18 * pose.footLift
        func p(_ x: Double, _ y: Double) -> CGPoint {
            CGPoint(x: 142 + (x - 142) * r, y: 163 + (y - 163) * r)
        }
        func wrist(_ x: Double, _ y: Double) -> CGPoint { p(x + stride, y - up) }
        var arm = Path()
        arm.move(to: p(108, 168))
        arm.cubic(p(106, 181), wrist(92, 189), wrist(82, 193))
        arm.cubic(wrist(71, 197), wrist(72, 207), wrist(86, 205))
        arm.cubic(wrist(120, 201), p(143, 180), p(138, 168))
        arm.cubic(p(134, 157), p(111, 156), p(108, 168))
        c.fill(arm, with: .linearGradient(Self.foot, startPoint: wrist(79, 200), endPoint: p(137, 165)))
        var paw = Path()
        paw.move(to: wrist(94, 187))
        paw.cubic(wrist(84, 196), wrist(91, 201), wrist(98, 202))
        paw.cubic(wrist(85, 208), wrist(71, 206), wrist(75, 199))
        paw.addQuadCurve(to: wrist(94, 187), control: wrist(76, 195))
        c.wash(paw, Self.toes, from: wrist(0, 188).y, to: wrist(0, 206).y)
        for x in [79.0, 83.5] {
            let mark = wrist(x, 199 - (x - 79) * 0.5)
            c.oval(mark.x, mark.y, 0.83 * r, 2.1 * r, RGB(0xEB7111).color.opacity(0.58))
        }
    }

    private static let foot = Gradient(colors: [RGB(0xFFB328).color, RGB(0xFF8F19).color, RGB(0xFF5814).color])
    private static let toes = [RGB(0xFFF1A1), RGB(0xFFC540), RGB(0xFF8616)]

    private func expression(in context: GraphicsContext, pose: ForestPose) {
        var c = context
        c.translateBy(x: pose.head.x, y: pose.head.y)
        c.scaleBy(x: map.unit / 108, y: map.unit / 108)
        if asleep {
            for i in 0..<2 {
                let a = (age * 0.5 + 0.5 * Double(i)).truncatingRemainder(dividingBy: 1)
                let x = world.facing * a * 24, y = -51 - a * 33, r = 4 + a * 3
                var z = Path()
                z.addLines([CGPoint(x: x - r, y: y - r), CGPoint(x: x + r, y: y - r),
                            CGPoint(x: x - r, y: y + r), CGPoint(x: x + r, y: y + r)])
                c.stroke(z, with: .color(.white.opacity(sin(a * .pi))), style: StrokeStyle(lineWidth: 2, lineCap: .round))
            }
        }
        let a = (t - world.heart) / 1.1
        if (0..<1).contains(a) {
            c.translateBy(x: 7 * sin(a * 6), y: -61 - a * 31)
            c.opacity = min(1, (1 - a) * 3)
            var heart = Path()
            heart.move(to: CGPoint(x: 0, y: 8))
            heart.addCurve(to: CGPoint(x: 0, y: -5), control1: CGPoint(x: -21, y: -6), control2: CGPoint(x: -6, y: -15))
            heart.addCurve(to: CGPoint(x: 0, y: 8), control1: CGPoint(x: 6, y: -15), control2: CGPoint(x: 21, y: -6))
            c.fill(heart, with: .color(RGB(0xFF6687).color))
            c.oval(-4, -6, 2.1, 1.3, .white.opacity(0.71))
        }
    }
}
