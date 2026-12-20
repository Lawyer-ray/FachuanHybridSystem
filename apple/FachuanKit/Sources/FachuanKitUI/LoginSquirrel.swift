import SwiftUI

/// 三张透明图沿用 fachuan.svg 的 256 × 256 坐标系，转动时分别固定卷尾接缝和下巴。
struct LoginSquirrel: View, Animatable {
    let time: Double
    let jump: CGFloat
    var look: CGPoint
    var curious: CGFloat
    var shy: CGFloat

    // 鼠标、表情和举爪分别缓动；时间与跳跃由场景时钟驱动，不参与插值。
    nonisolated var animatableData: AnimatablePair<CGPoint.AnimatableData, AnimatablePair<CGFloat, CGFloat>> {
        get { .init(look.animatableData, .init(curious, shy)) }
        set {
            look.animatableData = newValue.first
            curious = newValue.second.first
            shy = newValue.second.second
        }
    }

    var body: some View {
        // 摇尾、歪头的极值会越过母版边缘。只扩画布，不挤占下方字标的空间。
        let bleed: CGFloat = 12
        return Canvas { context, size in
            let scale = (size.width - 2 * bleed) / 256
            context.translateBy(x: bleed, y: bleed)
            context.scaleBy(x: scale, y: scale)
            let bounds = CGRect(x: 0, y: 0, width: 256, height: 256)
            var plume = context
            let wag = 4 * sin(time * 2.1) + 2 * sin(time * 3.2) + 5 * look.x + 9 * jump
            plume.translateBy(x: 249, y: 110)
            plume.rotate(by: .degrees(wag))
            plume.translateBy(x: -249, y: -110)
            plume.draw(Image("SquirrelPlume", bundle: .module), in: bounds)

            var head = context
            head.translateBy(x: 32, y: 168)
            head.rotate(by: .degrees(2 * sin(time * 1.7) + 7 * look.x + 4 * shy - 5 * jump))
            head.scaleBy(x: 1, y: 1 + 0.02 * sin(time * 2.1) - 0.055 * look.y)
            head.translateBy(x: -32, y: -168)
            head.draw(Image("SquirrelHead", bundle: .module), in: bounds)
            // 母版里脸部已经歪了 6°，让五官和捂眼时的小爪子跟着同一轴转。
            head.translateBy(x: 87, y: 140)
            head.rotate(by: .degrees(-6))
            head.translateBy(x: -87, y: -140)
            for x: CGFloat in [50, 124] { eye(in: head, x: x) }
            context.draw(Image("SquirrelWrap", bundle: .module), in: bounds)
            for side: CGFloat in [-1, 1] { paw(in: head, side: side) }
        }
        .padding(-bleed)
    }

    private func eye(in context: GraphicsContext, x: CGFloat) {
        var face = context
        let blink = max(0, 1 - abs(time.truncatingRemainder(dividingBy: 3.6) - 2.5) * 11)
        let open = curious * (1 - shy) * (1 - blink)
        let ink = Color(red: 0.28, green: 0.08, blue: 0.19)
        face.translateBy(x: x, y: 119)
        let cheek = CGRect(x: (x < 87 ? -22 : -4), y: 24, width: 26, height: 12)
        face.fill(Path(ellipseIn: cheek), with: .color(.pink.opacity(0.26 + 0.22 * jump)))
        face.translateBy(x: look.x * 6, y: look.y * 5)
        // 笑眼在抬头时收成两颗带高光的圆眼睛。
        var smile = Path()
        let halfWidth = 9.5 * (1 - open)
        smile.move(to: CGPoint(x: -halfWidth, y: 3))
        smile.addQuadCurve(to: CGPoint(x: halfWidth, y: 3), control: CGPoint(x: 0, y: -9))
        face.stroke(smile, with: .color(ink), style: StrokeStyle(lineWidth: 8.2, lineCap: .round))
        if open > 0 {
            face.scaleBy(x: open, y: open)
            face.fill(Path(ellipseIn: CGRect(x: -9, y: -11, width: 18, height: 22)), with: .color(ink))
            face.fill(Path(ellipseIn: CGRect(x: -5, y: -7, width: 6, height: 6)), with: .color(.white))
        }
    }

    private func paw(in context: GraphicsContext, side: CGFloat) {
        var paw = context
        paw.translateBy(x: 87 + side * (41 - 4 * shy), y: 187 - 65 * shy - jump * 9)
        paw.rotate(by: .degrees(-side * (10 + 18 * shy)))
        paw.scaleBy(x: 1 + shy * 0.46, y: 1 + shy * 0.7)
        let pad = Path(ellipseIn: CGRect(x: -15, y: -13, width: 30, height: 26))
        let honey = Color(red: 1, green: 0.61, blue: 0.14)
        paw.fill(pad.offsetBy(dx: 0, dy: 2), with: .color(.brown.opacity(0.22)))
        paw.fill(pad, with: .linearGradient(
            Gradient(colors: [Color(red: 1, green: 0.94, blue: 0.63), honey]),
            startPoint: CGPoint(x: 0, y: -12), endPoint: CGPoint(x: 0, y: 13)
        ))
        for x: CGFloat in [-5, 5] {
            let toe = Path(roundedRect: CGRect(x: x - 1, y: -10, width: 2, height: 6), cornerRadius: 1)
            paw.fill(toe, with: .color(.orange.opacity(0.5)))
        }
    }
}
