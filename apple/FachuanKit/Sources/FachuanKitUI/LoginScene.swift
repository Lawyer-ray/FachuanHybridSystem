import SwiftUI

/// 插画不持有登录表单。日历只负责分钟级换光，逐帧活动局限在 ForestPlayground 中。
struct LoginScene: View {
    let coverEyes: Bool
    var compact = false

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var phase
    @Environment(\.isEnabled) private var enabled

    var body: some View {
        if compact {
            SquirrelPet(size: 80, coverEyes: coverEyes)
        } else {
            GeometryReader { proxy in
                TimelineView(.everyMinute) { clock in
                    let map = ForestMap(size: proxy.size, seed: ForestClock.seed(for: clock.date),
                                        hour: ForestClock.hour(for: clock.date))
                    ForestPlayground(map: map, playing: enabled && phase == .active && !reduceMotion && !coverEyes,
                                     coverEyes: coverEyes)
                }
            }
            .accessibilityHidden(true)
        }
    }
}

private struct ForestPlayground: View {
    let map: ForestMap
    let playing: Bool
    let coverEyes: Bool
    @State private var world: ForestWorld

    init(map: ForestMap, playing: Bool, coverEyes: Bool) {
        self.map = map
        self.playing = playing
        self.coverEyes = coverEyes
        _world = State(initialValue: ForestWorld(map: map))
    }

    private struct ClockKey: Equatable {
        let playing: Bool
        let size: CGSize
        let seed: UInt64
        let hour: Double
    }

    var body: some View {
        ForestFrame(map: map, world: world, covered: coverEyes)
            .contentShape(Rectangle())
            .onContinuousHover { event in
                guard playing else { return }
                if case let .active(p) = event { world.point(at: p) } else { world.point(at: nil) }
            }
            .onTapGesture { p in
                if playing { world.tap(p, in: map) }
            }
            .onChange(of: map.size) { old, _ in world.resize(from: old, to: map) }
            .onChange(of: map.seed) { _, _ in world = ForestWorld(map: map) }
            .task(id: ClockKey(playing: playing, size: map.size, seed: map.seed, hour: map.hour)) {
                guard playing else { world.settle(in: map); return }
                // Canvas 只画不可变快照，不从 renderer 写回状态。切 Tab、退后台或视图消失会取消任务。
                let clock = ContinuousClock()
                var previous = clock.now
                while !Task.isCancelled {
                    do { try await clock.sleep(for: .milliseconds(world.isActive ? 16 : 40)) } catch { return }
                    let now = clock.now
                    let dt = previous.duration(to: now).components
                    world.advance(by: Double(dt.seconds) + Double(dt.attoseconds) / 1e18, in: map)
                    previous = now
                }
            }
    }
}

struct ForestFrame: View {
    let map: ForestMap
    let world: ForestWorld
    let covered: Bool

    var body: some View {
        let painter = ForestPainter(map: map)
        ZStack(alignment: .topLeading) {
            LoginLandscape(map: map).equatable()
            Canvas { context, _ in painter.weather(in: context, world: world) }
            ForEach(map.trees.indices, id: \.self) { i in
                let tree = map.trees[i]
                ForestTree(map: map, index: i)
                    .equatable()
                    .rotationEffect(.degrees(sway(i)), anchor: .bottom)
                    .position(x: tree.foot.x, y: tree.foot.y - tree.height * 0.55)
            }
            Canvas { context, _ in painter.play(in: context, world: world, covered: covered) }
        }
        .frame(width: map.size.width, height: map.size.height)
        .clipped()
    }

    private func sway(_ i: Int) -> Double {
        // 近松只轻颤，远处的细杉随风多倾斜一些。按树高限制树梢实际位移。
        let t = world.time, scale = map.unit / map.trees[i].height
        let breeze = scale * (0.71 * sin(0.93 * t + Double(i)) + 0.29 * sin(1.57 * t))
        guard let shake = world.shake, i == shake.index else { return breeze }
        let age = t - shake.born
        return breeze + 9 * scale * sin(24 * age) * exp(-4 * age)
    }
}
