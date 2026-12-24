import SwiftUI

/// 全仓唯一的动效门控入口：系统「减弱动态效果」开启时一律走无动画分支，不创建动画事务。
public enum FachuanMotion {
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
