// MAC-21：侧栏松鼠主动态势气泡的环境桥（壳层注入 SquirrelNudgeContext，侧栏底栏消费）。
import SwiftUI
import FachuanKit

/// 侧栏松鼠宿主的快照上下文：隐私锁时 `nudge` 为 nil，气泡不显示。
@MainActor
public struct SquirrelNudgeContext {
    public var nudge: ProactiveNudge?
    public var breaker: NudgeCircuitBreaker
    public var isPrivacyShielded: Bool
    public var showsMuteHint: Bool
    public var muteHintText: String?
    public var onAccept: () -> Void
    public var onIgnore: () -> Void
    public var onDismiss: () -> Void

    public init(
        nudge: ProactiveNudge? = nil,
        breaker: NudgeCircuitBreaker = NudgeCircuitBreaker(),
        isPrivacyShielded: Bool = false,
        showsMuteHint: Bool = false,
        muteHintText: String? = nil,
        onAccept: @escaping () -> Void = {},
        onIgnore: @escaping () -> Void = {},
        onDismiss: @escaping () -> Void = {}
    ) {
        self.nudge = nudge
        self.breaker = breaker
        self.isPrivacyShielded = isPrivacyShielded
        self.showsMuteHint = showsMuteHint
        self.muteHintText = muteHintText
        self.onAccept = onAccept
        self.onIgnore = onIgnore
        self.onDismiss = onDismiss
    }
}

private struct SquirrelNudgeContextKey: EnvironmentKey {
    static let defaultValue: SquirrelNudgeContext? = nil
}

public extension EnvironmentValues {
    var squirrelNudgeContext: SquirrelNudgeContext? {
        get { self[SquirrelNudgeContextKey.self] }
        set { self[SquirrelNudgeContextKey.self] = newValue }
    }
}
