// 常驻小动效改走 Core Animation 渲染服务器（StreamingDots 的 CA 实现）。
// 机制参考 yetone/alma（MIT）的 Ambient / BreathingDot：无限循环的透明度动画挂在 layer 上，
// 由系统渲染进程合成，不再用 SwiftUI TimelineView 每帧唤醒主线程；按本项目需求重写，未复制源码。
import SwiftUI
import QuartzCore

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

// MARK: - 纯值：几何与相位（单测可直接断言）

/// 流式三点几何：3 个直径 4pt 的小圆点，间距 3pt，总宽 18pt（与旧 HStack 布局一致）。
public enum AmbientDotGeometry {
    public static let dotCount: Int = 3
    public static let dotDiameter: CGFloat = 4
    public static let dotSpacing: CGFloat = 3

    /// 3 个点 + 2 个间距 = 18pt。
    public static var totalWidth: CGFloat {
        CGFloat(dotCount) * dotDiameter + CGFloat(dotCount - 1) * dotSpacing
    }

    /// 第 `index` 个点在宿主视图中的矩形（从左到右，纵向从 0 开始）。
    public static func dotFrame(index: Int) -> CGRect {
        CGRect(
            x: CGFloat(index) * (dotDiameter + dotSpacing),
            y: 0,
            width: dotDiameter,
            height: dotDiameter
        )
    }

    /// 第 `index` 个点的中心点（`CALayer.position` 用）。
    public static func dotCenter(index: Int) -> CGPoint {
        let frame = dotFrame(index: index)
        return CGPoint(x: frame.midX, y: frame.midY)
    }
}

/// 流式三点的相位 / 时长 / 透明度常量，与旧 `StreamingDots.opacity` 的数学保持同一真源。
public enum AmbientDotMotion {
    /// 一个完整周期：1 / 1.6 = 0.625s（与旧 `StreamingDots` 的 1.6Hz 对齐）。
    public static let period: TimeInterval = 0.625
    /// 旧 `StreamingDots.opacity` 的每秒相位推进（1.6Hz）。
    public static let phaseRate: Double = 1.6
    /// 相邻两点的相位差（-0.28 周期）。
    public static let phaseStep: Double = 0.28
    /// `CABasicAnimation` 的单程时长（半周期）：0.25 → 1.0，autoreverses 回 0.25。
    public static let autoreverseDuration: TimeInterval = period / 2
    /// 相邻两点的启动/相位延迟：0.28 * 0.625 = 0.175s。
    public static let phaseDelay: TimeInterval = phaseStep * period
    /// Reduce Motion 静态透明度（与旧实现一致）。
    public static let reduceMotionOpacity: Double = 0.55
    public static let minOpacity: Double = 0.25
    public static let maxOpacity: Double = 1.0
    /// 帧率预算：常驻小标记 10–30 fps（preferred 30），交给 Core Animation 合成器。
    public static let frameRateRange = CAFrameRateRange(minimum: 10, maximum: 30, preferred: 30)

    /// 相位（沿用旧 `StreamingDots.opacity` 公式）：`(time * 1.6 - index * 0.28) mod 1`。
    public static func phase(index: Int, time: TimeInterval) -> Double {
        (time * phaseRate - Double(index) * phaseStep).truncatingRemainder(dividingBy: 1)
    }

    /// 归一化到 `0..<1` 的相位（避免起始时刻为负）。
    public static func normalizedPhase(index: Int, time: TimeInterval) -> Double {
        let raw = phase(index: index, time: time)
        return raw < 0 ? raw + 1 : raw
    }

    /// 正常态透明度：0.25 … 1.0（与旧 `StreamingDots.opacity` 完全一致）。
    public static func opacity(index: Int, time: TimeInterval, reduceMotion: Bool) -> Double {
        if reduceMotion { return reduceMotionOpacity }
        return minOpacity + (maxOpacity - minOpacity) * max(0, sin(phase(index: index, time: time) * .pi))
    }

    /// 以墙钟时间计算 `CABasicAnimation.beginTime`：使 CA 周期与相位公式对齐，且重复挂载不跳相位。
    public static func beginTime(index: Int, wallTime: CFTimeInterval) -> CFTimeInterval {
        wallTime - normalizedPhase(index: index, time: wallTime) * period
    }
}

// MARK: - Core Animation 工厂（跨平台，操作 CALayer）

/// 把 3 个无限循环 `opacity` 动画挂到点层上；动画由渲染服务器合成，不唤醒主线程。
enum AmbientDotAnimationFactory {
    static let animationKeyPrefix = "fachuan.ambient.streaming-dot."

    static func animationKey(for index: Int) -> String {
        "\(animationKeyPrefix)\(index)"
    }

    /// 生成单点的 `opacity` 动画：0.25 → 1.0（autoreverses），半周期 0.3125s，无限循环。
    static func makeOpacityAnimation(index: Int, wallTime: CFTimeInterval) -> CABasicAnimation {
        let animation = CABasicAnimation(keyPath: "opacity")
        animation.fromValue = AmbientDotMotion.minOpacity
        animation.toValue = AmbientDotMotion.maxOpacity
        animation.duration = AmbientDotMotion.autoreverseDuration
        animation.autoreverses = true
        animation.repeatCount = .infinity
        animation.isRemovedOnCompletion = false
        animation.fillMode = .both
        animation.timingFunction = CAMediaTimingFunction(name: .easeInEaseOut)
        animation.beginTime = AmbientDotMotion.beginTime(index: index, wallTime: wallTime)
        animation.preferredFrameRateRange = AmbientDotMotion.frameRateRange
        return animation
    }

    /// 按当前状态同步 3 个点层：正常态挂无限循环动画；Reduce Motion 只留 0.55 静态透明度。
    static func apply(
        to layers: [CALayer],
        reduceMotion: Bool,
        wallTime: CFTimeInterval = CACurrentMediaTime()
    ) {
        for (index, layer) in layers.enumerated() {
            layer.removeAnimation(forKey: animationKey(for: index))
            guard !reduceMotion else {
                setStaticOpacity(AmbientDotMotion.reduceMotionOpacity, on: layer)
                continue
            }
            setStaticOpacity(AmbientDotMotion.minOpacity, on: layer)
            layer.add(makeOpacityAnimation(index: index, wallTime: wallTime), forKey: animationKey(for: index))
        }
    }

    /// 移除我们自己挂的动画（离窗 / 拆毁时调用，省电）。
    static func removeAnimations(from layers: [CALayer]) {
        for (index, layer) in layers.enumerated() {
            layer.removeAnimation(forKey: animationKey(for: index))
        }
    }

    /// 无隐式动画地设置静态透明度。
    static func setStaticOpacity(_ opacity: Double, on layers: [CALayer]) {
        for layer in layers {
            setStaticOpacity(opacity, on: layer)
        }
    }

    private static func setStaticOpacity(_ opacity: Double, on layer: CALayer) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        layer.opacity = Float(opacity)
        CATransaction.commit()
    }
}

// MARK: - 平台宿主视图（离窗停动画、Reduce Motion 静态、外观切换重解析 tint）

#if os(macOS)

/// macOS 宿主：`NSViewRepresentable` + 3 个 `CALayer` 圆点，动画由 Core Animation 渲染服务器合成。
final class AmbientDotsLayerView: NSView {
    private let dotLayers: [CALayer] = (0..<AmbientDotGeometry.dotCount).map { _ in
        let dot = CALayer()
        dot.cornerRadius = AmbientDotGeometry.dotDiameter / 2
        dot.masksToBounds = true
        return dot
    }
    private var tint: Color
    private var reduceMotion: Bool

    init(tint: Color, reduceMotion: Bool) {
        self.tint = tint
        self.reduceMotion = reduceMotion
        super.init(frame: NSRect(
            x: 0,
            y: 0,
            width: AmbientDotGeometry.totalWidth,
            height: AmbientDotGeometry.dotDiameter
        ))
        wantsLayer = true
        layer = CALayer()
        layer?.masksToBounds = false
        for dot in dotLayers {
            layer?.addSublayer(dot)
        }
        applyTint()
        applyMotionState()
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override var intrinsicContentSize: NSSize {
        NSSize(width: AmbientDotGeometry.totalWidth, height: AmbientDotGeometry.dotDiameter)
    }

    override func layout() {
        super.layout()
        layoutDotLayers()
    }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        applyMotionState()
    }

    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        applyTint()
    }

    /// SwiftUI 状态更新入口：只有 tint / reduceMotion 真变化时才动 layer。
    func update(tint: Color, reduceMotion: Bool) {
        let tintChanged = self.tint != tint
        let motionChanged = self.reduceMotion != reduceMotion
        guard tintChanged || motionChanged else { return }
        self.tint = tint
        self.reduceMotion = reduceMotion
        if tintChanged { applyTint() }
        if motionChanged { applyMotionState() }
    }

    func prepareForRemoval() {
        AmbientDotAnimationFactory.removeAnimations(from: dotLayers)
    }

    private func layoutDotLayers() {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for (index, dot) in dotLayers.enumerated() {
            dot.frame = AmbientDotGeometry.dotFrame(index: index)
        }
        CATransaction.commit()
    }

    private func applyTint() {
        let resolved: CGColor = {
            var color = NSColor(tint).cgColor
            effectiveAppearance.performAsCurrentDrawingAppearance {
                color = NSColor(tint).cgColor
            }
            return color
        }()
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for dot in dotLayers {
            dot.backgroundColor = resolved
        }
        CATransaction.commit()
    }

    private func applyMotionState() {
        guard !reduceMotion else {
            AmbientDotAnimationFactory.removeAnimations(from: dotLayers)
            AmbientDotAnimationFactory.setStaticOpacity(AmbientDotMotion.reduceMotionOpacity, on: dotLayers)
            return
        }
        guard window != nil else {
            AmbientDotAnimationFactory.removeAnimations(from: dotLayers)
            AmbientDotAnimationFactory.setStaticOpacity(AmbientDotMotion.minOpacity, on: dotLayers)
            return
        }
        AmbientDotAnimationFactory.apply(to: dotLayers, reduceMotion: false)
    }
}

struct AmbientDotsRepresentable: NSViewRepresentable {
    let tint: Color
    let reduceMotion: Bool

    func makeNSView(context: Context) -> AmbientDotsLayerView {
        AmbientDotsLayerView(tint: tint, reduceMotion: reduceMotion)
    }

    func updateNSView(_ nsView: AmbientDotsLayerView, context: Context) {
        nsView.update(tint: tint, reduceMotion: reduceMotion)
    }

    static func dismantleNSView(_ nsView: AmbientDotsLayerView, coordinator: ()) {
        nsView.prepareForRemoval()
    }
}

#elseif os(iOS)

/// iOS 宿主：`UIViewRepresentable` + 3 个 `CALayer` 圆点，动画由 Core Animation 渲染服务器合成。
final class AmbientDotsLayerView: UIView {
    private let dotLayers: [CALayer] = (0..<AmbientDotGeometry.dotCount).map { _ in
        let dot = CALayer()
        dot.cornerRadius = AmbientDotGeometry.dotDiameter / 2
        dot.masksToBounds = true
        return dot
    }
    private var tint: Color
    private var reduceMotion: Bool
    private var traitChangeRegistration: (any UITraitChangeRegistration)?

    init(tint: Color, reduceMotion: Bool) {
        self.tint = tint
        self.reduceMotion = reduceMotion
        super.init(frame: CGRect(
            x: 0,
            y: 0,
            width: AmbientDotGeometry.totalWidth,
            height: AmbientDotGeometry.dotDiameter
        ))
        backgroundColor = .clear
        isOpaque = false
        isUserInteractionEnabled = false
        for dot in dotLayers {
            layer.addSublayer(dot)
        }
        traitChangeRegistration = registerForTraitChanges(
            [UITraitUserInterfaceStyle.self, UITraitAccessibilityContrast.self]
        ) { (view: AmbientDotsLayerView, _) in
            view.applyTint()
        }
        applyTint()
        applyMotionState()
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override var intrinsicContentSize: CGSize {
        CGSize(width: AmbientDotGeometry.totalWidth, height: AmbientDotGeometry.dotDiameter)
    }

    override func layoutSubviews() {
        super.layoutSubviews()
        layoutDotLayers()
    }

    override func didMoveToWindow() {
        super.didMoveToWindow()
        applyMotionState()
    }

    /// SwiftUI 状态更新入口：只有 tint / reduceMotion 真变化时才动 layer。
    func update(tint: Color, reduceMotion: Bool) {
        let tintChanged = self.tint != tint
        let motionChanged = self.reduceMotion != reduceMotion
        guard tintChanged || motionChanged else { return }
        self.tint = tint
        self.reduceMotion = reduceMotion
        if tintChanged { applyTint() }
        if motionChanged { applyMotionState() }
    }

    func prepareForRemoval() {
        AmbientDotAnimationFactory.removeAnimations(from: dotLayers)
    }

    private func layoutDotLayers() {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for (index, dot) in dotLayers.enumerated() {
            dot.frame = AmbientDotGeometry.dotFrame(index: index)
        }
        CATransaction.commit()
    }

    private func applyTint() {
        let resolved = UIColor(tint).resolvedColor(with: traitCollection).cgColor
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        for dot in dotLayers {
            dot.backgroundColor = resolved
        }
        CATransaction.commit()
    }

    private func applyMotionState() {
        guard !reduceMotion else {
            AmbientDotAnimationFactory.removeAnimations(from: dotLayers)
            AmbientDotAnimationFactory.setStaticOpacity(AmbientDotMotion.reduceMotionOpacity, on: dotLayers)
            return
        }
        guard window != nil else {
            AmbientDotAnimationFactory.removeAnimations(from: dotLayers)
            AmbientDotAnimationFactory.setStaticOpacity(AmbientDotMotion.minOpacity, on: dotLayers)
            return
        }
        AmbientDotAnimationFactory.apply(to: dotLayers, reduceMotion: false)
    }
}

struct AmbientDotsRepresentable: UIViewRepresentable {
    let tint: Color
    let reduceMotion: Bool

    func makeUIView(context: Context) -> AmbientDotsLayerView {
        AmbientDotsLayerView(tint: tint, reduceMotion: reduceMotion)
    }

    func updateUIView(_ uiView: AmbientDotsLayerView, context: Context) {
        uiView.update(tint: tint, reduceMotion: reduceMotion)
    }

    static func dismantleUIView(_ uiView: AmbientDotsLayerView, coordinator: ()) {
        uiView.prepareForRemoval()
    }
}

#endif

// MARK: - SwiftUI 入口

/// 常驻流式三点：Core Animation 渲染服务器驱动；`reduceMotion` 为 true 时只画静态三个 0.55 圆点。
struct AmbientStreamingDots: View {
    let tint: Color
    let reduceMotion: Bool

    var body: some View {
        AmbientDotsRepresentable(tint: tint, reduceMotion: reduceMotion)
            .frame(width: AmbientDotGeometry.totalWidth, height: AmbientDotGeometry.dotDiameter)
    }
}
