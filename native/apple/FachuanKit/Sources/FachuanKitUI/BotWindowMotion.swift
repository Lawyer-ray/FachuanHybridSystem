import SwiftUI

/// 仅供装饰性时钟使用。审批倒计时、后台进度和网络任务不受窗口可见性影响。
enum BotWindowMotion: Equatable, Sendable {
    case normal, lowPower, paused

    init(botVisible: Bool, windowVisible: Bool, lowPower: Bool) {
        guard botVisible && windowVisible else {
            self = .paused
            return
        }
        self = lowPower ? .lowPower : .normal
    }

    func animatesPet(interacting: Bool) -> Bool {
        self == .normal || (self == .lowPower && interacting)
    }
}

private struct BotWindowMotionKey: EnvironmentKey {
    static let defaultValue = BotWindowMotion.normal
}

extension EnvironmentValues {
    var botWindowMotion: BotWindowMotion {
        get { self[BotWindowMotionKey.self] }
        set { self[BotWindowMotionKey.self] = newValue }
    }
}

#if os(macOS)
/// 主窗、副窗分别观察自己的遮挡状态。Bot 切到 Web 或设置时仍挂载，不能靠 onDisappear 停表。
private struct BotWindowMotionModifier: ViewModifier {
    let botVisible: Bool
    @State private var windowVisible = false
    @State private var lowPower = ProcessInfo.processInfo.isLowPowerModeEnabled

    func body(content: Content) -> some View {
        content
            .environment(\.botWindowMotion, BotWindowMotion(
                botVisible: botVisible, windowVisible: windowVisible, lowPower: lowPower
            ))
            .background(MenuBarPanelVisibilityObserver { windowVisible = $0 })
            .onReceive(NotificationCenter.default.publisher(for: .NSProcessInfoPowerStateDidChange)
                .receive(on: RunLoop.main)) { _ in
                lowPower = ProcessInfo.processInfo.isLowPowerModeEnabled
            }
    }
}

public extension View {
    func fachuanBotWindowMotion(visible: Bool) -> some View {
        modifier(BotWindowMotionModifier(botVisible: visible))
    }
}
#endif
