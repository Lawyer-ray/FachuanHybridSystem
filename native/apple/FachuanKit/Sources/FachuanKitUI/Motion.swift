import SwiftUI

/// 全仓唯一的动效门控入口：系统「减弱动态效果」开启时一律走无动画分支，不创建动画事务。
public enum FachuanMotion {
    /// Bot / Web 顶层标签与设置页互切的交叉淡入淡出。
    /// 纯透明度、无位移：对齐 Web `app-stage-enter` 的 0.16s 档，高频切换保持克制；
    /// `WebContentView` 延迟 `isHidden` 也复用自己的时长，保证淡出结束前不硬切。
    public static var tabSwitch: Animation { .easeInOut(duration: tabSwitchDuration) }
    public static let tabSwitchDuration: Double = 0.16

    /// 给 `.animation(_:value:)` 用；Reduce Motion 时返回 `nil`。
    public static func animation(_ animation: Animation, reduceMotion: Bool) -> Animation? {
        reduceMotion ? nil : animation
    }

    /// 给 `withAnimation { … }` 用；Reduce Motion 时直接执行 body（等价于无动画）。
    @MainActor
    @discardableResult
    public static func run<Result>(
        reduceMotion: Bool,
        animation: Animation = .default,
        _ body: () throws -> Result
    ) rethrows -> Result {
        if reduceMotion { return try body() }
        return try withAnimation(animation, body)
    }
}
