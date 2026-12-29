import SwiftUI

/// 只给窄屏登录和侧栏的品牌位装时钟；每条聊天消息仍用静态 FachuanOrb。
struct SquirrelPet: View {
    let size: CGFloat
    var coverEyes = false
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var phase
    @Environment(\.isEnabled) private var enabled
    @Environment(\.botWindowMotion) private var windowMotion
    @State private var cursor: CGPoint?
    @State private var bounce: Date?
    @State private var asleep = false

    private struct RestKey: Equatable {
        let bounce: Date?
        let motion: BotWindowMotion
    }

    private var live: Bool { windowMotion != .paused && enabled && phase == .active && !reduceMotion && !coverEyes }

    /// 展尾会触发整只等比缩小（见 `LoginSquirrel` 的 fit），在 18pt 角标上
    /// 鼠标一悬停就看见松鼠变小。角标只睁眼、歪头和摆尾，不展尾不缩放。
    static func tailSpread(size: CGFloat, curious: Bool, jump: CGFloat) -> CGFloat {
        size < 40 ? 0 : max(curious ? 1 : 0, jump)
    }

    var body: some View {
        let small = size < 40
        // 低电量时只响应悬停和点击，不持续刷新闲置角标。
        let active = live && !asleep && windowMotion.animatesPet(interacting: cursor != nil || bounce != nil)
        TimelineView(.animation(minimumInterval: small && cursor == nil ? 1 / 14 : 1 / 30, paused: !active)) { clock in
            let t = active ? clock.date.timeIntervalSinceReferenceDate : 0
            let elapsed = bounce.map { max(0, clock.date.timeIntervalSince($0)) } ?? 1
            let hop = active && elapsed < 0.52 ? sin(.pi * elapsed / 0.52) : 0
            let look = cursor.map { CGPoint(x: $0.x / size * 2 - 1, y: $0.y / size * 2 - 1) } ?? .zero
            let peek = active && small && t.truncatingRemainder(dividingBy: 8) < 1.6
            let curious = active && cursor != nil
            let doze = asleep && live
            let side = small ? size : size * 0.8
            let spread = Self.tailSpread(size: size, curious: curious, jump: hop)
            LoginSquirrel(time: t, jump: hop, peek: peek, look: look, curious: curious ? 1 : 0,
                          spread: spread, shy: coverEyes ? 1 : 0, doze: doze ? 1 : 0)
                .frame(width: side, height: side)
                .scaleEffect(x: 1 - 0.08 * hop, y: 1 + 0.09 * hop - (doze ? 0.11 : 0), anchor: .bottom)
                .offset(y: -size * hop * (small ? 0.19 : 0.07))
                .animation(live ? .smooth(duration: 0.15) : nil, value: cursor)
                .animation(live ? .linear(duration: cursor == nil ? 0.55 : 0.38) : nil, value: cursor != nil)
                .animation(reduceMotion ? nil : .smooth(duration: 0.22), value: coverEyes)
                .animation(reduceMotion ? nil : .smooth(duration: 0.55), value: doze)
        }
        .frame(width: size, height: size)
        .contentShape(Rectangle())
        .onContinuousHover { event in
            if live, case let .active(p) = event {
                asleep = false
                cursor = p
            } else { cursor = nil }
        }
        .onTapGesture {
            guard live else { return }
            asleep = false
            bounce = .now
        }
        .onChange(of: live) { _, live in
            if !live { cursor = nil; bounce = nil; asleep = false }
        }
        .task(id: cursor == nil && live ? RestKey(bounce: bounce, motion: windowMotion) : nil) {
            guard cursor == nil, live else { return }
            if windowMotion == .lowPower {
                // 跳跃动画长 0.52 秒。结束即停表，没触发跳跃则连唤醒任务也省掉。
                guard bounce != nil else { return }
                try? await Task.sleep(for: .milliseconds(600))
                if !Task.isCancelled { bounce = nil }
            } else if small {
                try? await Task.sleep(for: .seconds(28))
                if !Task.isCancelled { asleep = true }
            }
        }
        .accessibilityHidden(true)
    }
}

/// 角标也沿用林中松鼠的曲线。展尾时只收小画布内的图案，不挤动右侧字标和点击区。
struct LoginSquirrel: View, Animatable {
    let time: Double
    let jump: CGFloat
    let peek: Bool
    var look: CGPoint
    var curious: CGFloat
    var spread: CGFloat
    var shy: CGFloat
    var doze: CGFloat

    nonisolated var animatableData: AnimatablePair<CGPoint.AnimatableData, AnimatablePair<CGFloat, AnimatablePair<CGFloat, AnimatablePair<CGFloat, CGFloat>>>> {
        get { .init(look.animatableData, .init(curious, .init(spread, .init(shy, doze)))) }
        set {
            look.animatableData = newValue.first
            curious = newValue.second.first
            spread = newValue.second.second.first
            shy = newValue.second.second.second.first
            doze = newValue.second.second.second.second
        }
    }

    var body: some View {
        let bleed: CGFloat = 6
        return Canvas { context, size in
            let scale = (size.width - 2 * bleed) / 256
            let open = spread * (1 - shy)
            let fit = 1 - 0.21 * open * open * (3 - 2 * open)
            context.translateBy(x: bleed - 5 * open * scale, y: bleed + 137 * (1 - fit) * scale)
            context.scaleBy(x: scale * fit, y: scale * fit)
            let tilt = 2 * sin(time * 1.7) + 7 * look.x + 4 * shy - 5 * jump + 8 * doze
            let nod = CGAffineTransform(translationX: 32, y: 168)
                .rotated(by: tilt * .pi / 180).scaledBy(x: 1, y: 1 + 0.02 * sin(time * 2.1) - 0.055 * look.y)
                .translatedBy(x: -32, y: -168)
            var body = context
            body.concatenate(ForestPose.seated.inverted())
            let wag = 6 * sin(time * 2.1) + 3 * sin(time * 3.2) + 3 * look.x + 5 * jump - 7 * doze
            let chin = CGPoint(x: 10.577, y: 159.093).applying(nod).applying(ForestPose.seated)
            let tail = SquirrelTail(reach: 0, spread: open, profile: 1, swing: wag, chin: chin)
            tail.drawPlume(in: body)
            var head = context
            head.concatenate(nod)
            let face = SquirrelFace(time: time, look: look, curious: peek ? 1 : curious, shy: shy, doze: doze)
            face.draw(in: head)
            tail.drawWrap(in: body)
            if scale > 0.16 { face.paws(in: head, lift: jump) }
        }
        .padding(-bleed)
    }
}

struct SquirrelFace {
    static let bounds = CGRect(x: 0, y: 0, width: 256, height: 256)
    let time: Double
    let look: CGPoint
    let curious: CGFloat
    let shy: CGFloat
    let doze: CGFloat

    func draw(in context: GraphicsContext) {
        context.draw(Image("SquirrelHead", bundle: .module), in: Self.bounds)
        let blink = max(0, 1 - abs(time.truncatingRemainder(dividingBy: 3.6) - 2.5) * 10)
        let open = curious * (1 - shy) * (1 - blink) * (1 - doze)
        let ink = RGB(0x471530).color
        let mask = tilted(context)
        mask.oval(84.5, 137.6, 2.1, 1.1, .white.opacity(0.52))
        for x: CGFloat in [50, 124] {
            let side: CGFloat = x < 87 ? -1 : 1
            var ear = mask
            ear.translateBy(x: 87 + side * 44, y: 63)
            ear.rotate(by: .degrees(side * (19 + 8 * open)))
            ear.oval(0, 0, 8, 14, RGB(0xFFCB55).color.opacity(0.34))
            var face = mask
            face.translateBy(x: x, y: 119)
            face.oval(side * 9, 30, 12, 5.2, .pink.opacity(0.19))
            face.translateBy(x: look.x * 5 * open, y: look.y * 4 * open)
            var smile = Path()
            let half = 9.5 * (1 - open)
            smile.move(to: CGPoint(x: -half, y: 3 - 6 * doze))
            smile.addQuadCurve(to: CGPoint(x: half, y: 3 - 6 * doze), control: CGPoint(x: 0, y: -9 + 16 * doze))
            face.stroke(smile, with: .color(ink), style: StrokeStyle(lineWidth: 8.2, lineCap: .round))
            if open > 0 {
                face.scaleBy(x: open, y: open)
                face.oval(0, 0, 10, 12, ink)
                face.oval(-2.6, -4, 3.4, 3.4, .white)
                face.oval(4, 4, 1.7, 1.7, .white.opacity(0.78))
            }
        }
    }

    func paws(in context: GraphicsContext, lift: CGFloat, tuck: Double = 0, holding: Bool = false) {
        for side: CGFloat in [-1, 1] {
            let size = max(0, 0.96 - tuck * (side < 0 ? 1.9 : 2.9))
            guard size > 0 else { continue }
            var paw = context
            let x = 87.5 - 2.5 * shy + side * (36.5 - (holding ? 15 : 0) + 12 * tuck)
            let y = 188 + side - shy * (68 + side * 5) - lift * 9 + 16 * tuck
            paw.translateBy(x: x, y: y)
            paw.rotate(by: .degrees(1 - side * (13 + 15 * shy)))
            paw.scaleBy(x: size + shy * 0.76, y: size + shy * 1.06)
            var pad = Path()
            pad.move(to: CGPoint(x: -13, y: 1))
            pad.cubic(CGPoint(x: -13, y: -6), CGPoint(x: -9, y: -10), CGPoint(x: 0, y: -10))
            pad.cubic(CGPoint(x: 9, y: -10), CGPoint(x: 13, y: -6), CGPoint(x: 13, y: 1))
            pad.cubic(CGPoint(x: 13, y: 14), CGPoint(x: -13, y: 14), CGPoint(x: -13, y: 1))
            paw.fill(pad.offsetBy(dx: 0, dy: 3), with: .color(RGB(0x933219).color.opacity(0.22)))
            paw.wash(pad, [RGB(0xFFF1A1), RGB(0xFFC540), RGB(0xFF8616)], from: -10, to: 10)
            for x: CGFloat in [-4, 4] { paw.oval(x, -5, 1, 3, RGB(0xF88106).color.opacity(0.68)) }
        }
    }

    private func tilted(_ context: GraphicsContext) -> GraphicsContext {
        var face = context
        face.translateBy(x: 87, y: 140)
        face.rotate(by: .degrees(-6))
        face.translateBy(x: -87, y: -140)
        return face
    }
}
