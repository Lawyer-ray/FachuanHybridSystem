import Foundation

/// 前扑稿以 (145, 205) 为落脚点，团坐时把图标的 (128, 245) 对到同一点。
/// 身体与脸的变换同时用于绘制、抚摸和点按，跳起和落地压缩时也一样。
struct ForestPose {
    static let seated = CGAffineTransform(translationX: 145, y: 205)
        .scaledBy(x: 0.76, y: 0.76).translatedBy(x: -128, y: -245)

    let scene: CGAffineTransform
    let face: CGAffineTransform
    let tail: SquirrelTail
    let reach: Double
    let extensionPhase: Double
    let footLift: Double
    let look: CGPoint

    var head: CGPoint { CGPoint(x: 87, y: 128).applying(face).applying(scene) }

    init(_ world: ForestWorld, unit: CGFloat, covered: Bool = false) {
        let t = covered ? 0 : world.time
        let profile = covered ? 1 : abs(world.turn)
        let r = covered ? 0 : world.pounce * profile
        let airborne = world.vertical != 0
        let snoozing = !covered && world.mood == .sleeping
        let landing = (t - world.landed) / 0.17
        let squash = !covered && (0..<1).contains(landing) ? 0.13 * sin(landing * .pi) : 0
        let scale = unit / 164
        reach = r
        let flight = max(-1, min(1, world.vertical / (5.5 * unit)))
        extensionPhase = airborne ? 1 - 0.88 * flight * flight : cos(world.stride)
        footLift = airborne ? 0.36 * max(0, -flight) : max(0, -sin(world.stride))
        look = covered ? .zero : CGPoint(x: -world.facing * world.gaze.x, y: world.gaze.y)
        // 只在正面姿势镜翻坐标系，绝不把宽度乘上会过零的转向进度。
        scene = CGAffineTransform(translationX: world.feet.x, y: world.feet.y)
            .scaledBy(x: -world.facing * scale * (1 + squash * 0.25),
                      y: scale * (1 - squash - (snoozing ? 0.12 : 0)))
            .translatedBy(x: -145, y: -205)

        let sniff = world.mood == .digging ? 10 + 4 * cos(t * 18) : 0
        let nibble = world.mood == .eating ? 2.7 * sin(t * 21) : 0
        let bob = 1.6 * sin(t * 2.9) - 3 * r * sin(world.stride)
        let dx = (31.16 + 18.84 * r) * profile
        let dy = covered ? 0 : bob + sniff + nibble + 3 * look.y + (snoozing ? 8 : 0)
        let tilt = world.mood == .cuddling ? 6 * sin((t - world.since) * 6.8) : 2 * sin(t * 2.7)
        let angle = 6 + profile * (-6 - 8 * r + tilt + (4 - 3 * r) * look.x - sniff * 0.7)
        face = CGAffineTransform(translationX: 145 - dx, y: 116.08 - 11.08 * r + dy)
            .rotated(by: angle * .pi / 180).scaledBy(x: 0.76 + 0.02 * r, y: 0.76 + 0.02 * r)
            .translatedBy(x: -87, y: -128)

        let flick = pow(max(0, cos(t * 2.46)), 6) * sin(t * 16)
        let swing = 4 * sin(t * 3.6) + 6 * flick + 5 * r * sin(world.stride - 0.75)
        tail = SquirrelTail(reach: r, spread: covered ? 0 : world.tailSpread, profile: profile,
                            swing: covered ? 0 : swing + 4 * look.x,
                            chin: CGPoint(x: 10.577, y: 159.093).applying(face))
    }

    func contains(_ point: CGPoint) -> Bool {
        let local = point.applying(scene.inverted())
        let mask = local.applying(face.inverted())
        return hypot(mask.x - 87, mask.y - 128) < 82 || tail.wrap.contains(local)
            || tail.plume.contains(local)
    }
}
