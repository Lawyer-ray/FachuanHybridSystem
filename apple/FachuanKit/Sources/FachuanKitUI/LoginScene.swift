import SwiftUI

/// 登录插画独占指针和动画时钟，表单只告诉松鼠是否需要捂眼。
struct LoginScene: View {
    let coverEyes: Bool
    var compact = false

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var phase
    @Environment(\.isEnabled) private var enabled
    @State private var cursor: CGPoint?
    @State private var tap: Spark?
    @State private var trail: [Spark] = []
    @State private var start = Date.now

    private struct Spark {
        let point: CGPoint
        let date = Date.now
    }

    private var playing: Bool { enabled && phase == .active && !reduceMotion }

    var body: some View {
        GeometryReader { proxy in
            let layout = LandscapeLayout(size: proxy.size, compact: compact)
            TimelineView(.animation(minimumInterval: 1 / 30, paused: !playing)) { clock in
                let time = playing ? max(0, clock.date.timeIntervalSince(start)) : 0
                let elapsed = tap.map { clock.date.timeIntervalSince($0.date) } ?? .infinity
                artwork(layout, time: time, date: clock.date, elapsed: max(0, elapsed))
            }
            .frame(width: proxy.size.width, height: proxy.size.height)
            .clipped()
            .contentShape(Rectangle())
            .onContinuousHover { hover in
                if case let .active(point) = hover, playing, !coverEyes {
                    cursor = point
                    if !compact { leaveSpark(at: point) }
                } else {
                    cursor = nil
                }
            }
            .onTapGesture { point in
                if playing && !coverEyes { tap = Spark(point: point) }
            }
            .onChange(of: playing && !coverEyes) { _, interactive in
                if !interactive {
                    cursor = nil
                    trail.removeAll()
                    tap = nil
                }
            }
            .accessibilityElement(children: .ignore)
            .accessibilityLabel("法穿SI Copilot")
            .accessibilityHidden(compact)
        }
    }

    private func leaveSpark(at point: CGPoint) {
        if let last = trail.last, hypot(last.point.x - point.x, last.point.y - point.y) < 12 { return }
        if trail.count == 14 { trail.removeFirst() }
        trail.append(Spark(point: point))
    }

    private func artwork(_ layout: LandscapeLayout, time: Double, date: Date, elapsed: Double) -> some View {
        let look = layout.look(towards: cursor)
        let spring = playing ? Animation.smooth(duration: 0.28) : nil
        let jump = elapsed < 0.58 ? sin(.pi * elapsed / 0.58) : 0
        let unit = layout.side
        let effects = LoginStarfall(layout: layout, time: time)
        let bob = unit * (0.022 * sin(2.1 * time) - jump * (compact ? 0.08 : 0.16))
        let center = CGPoint(x: layout.center.x + unit * look.x * 0.045, y: layout.center.y + bob)

        return ZStack(alignment: .topLeading) {
            if !compact {
                LoginLandscape(layout: layout, time: time, look: look)
                    .animation(spring, value: look)
                Canvas { context, _ in
                    effects.embers(in: context)
                    effects.orbit(in: context, around: center, foreground: false)
                }
                .opacity(coverEyes ? 0.32 : 1)
                .animation(spring, value: coverEyes)
                Text("法穿SI Copilot")
                    .font(FachuanType.hero)
                    .foregroundStyle(.white)
                    .position(x: layout.center.x, y: layout.center.y + unit * 0.56 + 24)
            }
            LoginSquirrel(time: time, jump: jump, look: look,
                          curious: cursor != nil && jump == 0 ? 1 : 0, shy: coverEyes ? 1 : 0)
                .frame(width: unit, height: unit)
                .scaleEffect(x: 1 - 0.04 * jump, y: 1 + 0.05 * jump)
                .position(center)
                .animation(spring, value: cursor != nil)
                .animation(spring, value: look)
                .animation(spring, value: coverEyes)
            if !compact {
                Canvas { context, _ in
                    effects.orbit(in: context, around: center, foreground: true)
                    for spark in trail {
                        let age = date.timeIntervalSince(spark.date) / 0.46
                        guard (0..<1).contains(age) else { continue }
                        let seed = spark.point.x + spark.point.y
                        let p = CGPoint(x: spark.point.x + 9 * age * sin(seed), y: spark.point.y - age * 27)
                        context.twinkle(at: p, radius: (4 + 2 * sin(seed)) * (1 - age), intensity: 1 - age)
                    }
                    if let tap, elapsed < 2.6 {
                        effects.launch(in: context, from: tap.point, elapsed: elapsed)
                    }
                }
                .opacity(coverEyes ? 0.32 : 1)
                .animation(spring, value: coverEyes)
            }
        }
        .frame(width: layout.size.width, height: layout.size.height)
    }
}

/// 松林和山湖来自同一幅 5:6 插画。窄屏裁左右，宽屏保留地平线和水面。
struct LandscapeLayout {
    let size: CGSize
    let center: CGPoint
    let side: CGFloat
    let backdrop: CGRect

    init(size: CGSize, compact: Bool) {
        self.size = size
        center = CGPoint(x: size.width / 2, y: size.height * (compact ? 0.53 : 0.235))
        side = compact ? size.width * 0.8 : min(188, size.height * 0.18, size.width * 0.33)
        let width = max(size.width + 36, (size.height + 24) * 5 / 6)
        backdrop = CGRect(x: (size.width - width) / 2, y: -12, width: width, height: size.height + 24)
    }

    func point(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
        CGPoint(x: backdrop.minX + backdrop.width * x, y: backdrop.minY + backdrop.height * y)
    }

    func look(towards cursor: CGPoint?) -> CGPoint {
        guard let cursor else { return .zero }
        let reach = max(1, side * 1.15)
        return CGPoint(x: tanh((cursor.x - center.x) / reach), y: tanh((cursor.y - center.y) / reach))
    }
}
