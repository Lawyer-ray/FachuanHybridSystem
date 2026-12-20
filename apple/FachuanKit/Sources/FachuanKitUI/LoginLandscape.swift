import SwiftUI

/// 大图只做位移；把频繁变化的星光、飞鸟和水纹画在两个景深层之间。
struct LoginLandscape: View, Animatable {
    let layout: LandscapeLayout
    let time: Double
    var look: CGPoint

    nonisolated var animatableData: CGPoint.AnimatableData {
        get { look.animatableData }
        set { look.animatableData = newValue }
    }

    var body: some View {
        let rect = layout.backdrop
        let drift = sin(time * 0.32)
        ZStack {
            Image("PineLake", bundle: .module)
                .resizable()
                .frame(width: rect.width, height: rect.height)
                .position(x: rect.midX, y: rect.midY)
                .offset(x: -3 * look.x, y: -2 * look.y)
            Canvas { context, _ in
                context.translateBy(x: -3 * look.x, y: -2 * look.y)
                sky(in: context)
                sunlight(in: context)
                birds(in: context)
            }
            Image("PineForest", bundle: .module)
                .resizable()
                .frame(width: rect.width, height: rect.height / 2)
                .position(x: rect.midX, y: rect.midY + rect.height / 4)
                .offset(x: -13 * look.x + 3 * drift, y: -8 * look.y)
        }
        .frame(width: layout.size.width, height: layout.size.height)
    }

    private func sky(in context: GraphicsContext) {
        let w = layout.size.width
        let h = layout.size.height
        // 星云里缓慢漂移的冷光，随远景一起移动。
        let x = 0.41 + 0.27 * sin(time * 0.24)
        context.glow(at: layout.point(x, 0.295 - x * 0.36), radius: h * 0.23,
                     color: Color.cyan.opacity(0.09))
        for i in 1...42 {
            let seed = Double(i)
            let p = CGPoint(x: w * (seed * 0.618).fraction, y: h * (seed * 0.371).fraction * 0.46)
            let pulse = 0.5 + 0.5 * sin(time * 1.8 + seed * 3.7)
            let radius = (i.isMultiple(of: 6) ? 3.4 : 1.4) * (0.4 + pulse)
            context.twinkle(at: p, radius: radius, intensity: 0.3 + 0.65 * pulse)
        }
        let streak = (time + 8).truncatingRemainder(dividingBy: 11)
        if streak < 1.6 {
            let t = streak / 1.6
            let tip = CGPoint(x: w * (0.94 - 0.35 * t), y: h * (0.015 + 0.155 * t))
            let tail = CGPoint(x: tip.x + w * 0.15, y: tip.y - h * 0.066)
            let fade = sin(t * .pi)
            var path = Path()
            path.move(to: tail)
            path.addLine(to: tip)
            context.stroke(path, with: .linearGradient(Gradient(colors: [.clear, .white.opacity(fade)]),
                                                       startPoint: tail, endPoint: tip), lineWidth: 1.3)
            context.twinkle(at: tip, radius: 5, intensity: fade)
        }
    }

    private func sunlight(in context: GraphicsContext) {
        let sun = layout.point(0.587, 0.604)
        let r = layout.backdrop.height * 0.031
        let light = Color(red: 1, green: 0.97, blue: 0.8)
        context.glow(at: sun, radius: r * (3.7 + sin(time * 0.8) * 0.4), color: light.opacity(0.55))
        context.fill(Path(ellipseIn: CGRect(x: sun.x - r, y: sun.y - r, width: 2 * r, height: 2 * r)),
                     with: .color(light))
        // 从远岸向近处展开的碎金倒影。固定相位使每帧的波纹连续。
        for i in 1...60 {
            let seed = Double(i)
            let depth = (time * 0.065 + seed * 0.381).fraction
            let dx = (seed * 0.723).fraction - 0.5
            let shimmer = sin(time * 2.7 + 2 * seed)
            let p = layout.point(0.587 + dx * (0.055 + 0.09 * depth), 0.73 + 0.13 * depth)
            let width = r * (0.38 + depth) * (1.2 + shimmer)
            let rect = CGRect(x: p.x - width / 2 + 4 * shimmer, y: p.y, width: width, height: 1.6)
            let fade = sin(depth * .pi) * (0.42 + 0.37 * shimmer)
            context.fill(Path(ellipseIn: rect), with: .color(light.opacity(fade)))
        }
    }

    private func birds(in context: GraphicsContext) {
        let fly = (time / 48 + 0.34).fraction
        for i in -2...2 {
            let n = Double(i)
            let x = layout.size.width * (1.4 * fly - 0.2 - abs(n) * 0.035)
            let y = layout.size.height * (0.516 + n * 0.011) + 4 * sin(time * 0.65 + n)
            let wing = layout.side * (0.052 - abs(n) * 0.008)
            let lift = (0.16 + 0.38 * sin(time * 4.8 + n * 1.4)) * wing
            var bird = Path()
            bird.move(to: CGPoint(x: x - wing, y: y - lift))
            bird.addQuadCurve(to: CGPoint(x: x, y: y), control: CGPoint(x: x - wing / 3, y: y - 2))
            bird.addQuadCurve(to: CGPoint(x: x + wing, y: y - lift), control: CGPoint(x: x + wing / 3, y: y - 2))
            context.stroke(bird, with: .color(FachuanColor.loginAction.opacity(0.6)), lineWidth: 1.1)
        }
    }
}

extension Double {
    fileprivate var fraction: Double { self - rounded(.down) }
}
