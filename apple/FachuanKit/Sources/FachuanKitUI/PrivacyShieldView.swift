import SwiftUI
import FachuanKit

/// 遮罩视图的纯展示值：全部是固定通用文案，不接收姓名、案名、文件名或正文。
public struct PrivacyShieldPresentation: Equatable, Sendable {
    public let title: String
    public let message: String
    public let actionTitle: String?

    public init(title: String, message: String, actionTitle: String?) {
        self.title = title
        self.message = message
        self.actionTitle = actionTitle
    }
}

/// 值驱动的隐私遮罩：只根据 `PrivacyShieldState` 决定是否遮挡与解锁提示，
/// 不读取、不渲染任何敏感业务文字或缩略图。
public struct PrivacyShieldView: View {
    public let state: PrivacyShieldState
    public let onUnlock: (() -> Void)?

    public init(state: PrivacyShieldState, onUnlock: (() -> Void)? = nil) {
        self.state = state
        self.onUnlock = onUnlock
    }

    /// 未遮罩返回 nil；遮罩中只返回固定文案，文案仅由状态枚举推导。
    nonisolated public static func presentation(for state: PrivacyShieldState) -> PrivacyShieldPresentation? {
        guard state.isShielded else { return nil }
        switch state.unlockPrompt ?? .unlockRequired {
        case .unlockRequired:
            return PrivacyShieldPresentation(
                title: "法穿已锁住",
                message: "回到法穿并解锁后即可继续查看。",
                actionTitle: "解锁"
            )
        case .retryAuthentication:
            return PrivacyShieldPresentation(
                title: "法穿已锁住",
                message: "未能完成解锁，内容已继续遮住。请重试或重新登录。",
                actionTitle: "重试解锁"
            )
        case .manualSignIn:
            return PrivacyShieldPresentation(
                title: "法穿已锁住",
                message: "当前设备无法使用解锁传感器，请重新登录后查看。",
                actionTitle: "重新登录"
            )
        case .accountChanged:
            return PrivacyShieldPresentation(
                title: "账号已变更",
                message: "为保护内容，请重新解锁后再查看新账号。",
                actionTitle: "解锁"
            )
        }
    }

    public var body: some View {
        if let presentation = Self.presentation(for: state) {
            ZStack {
                Rectangle()
                    .fill(FachuanColor.background)
                    .ignoresSafeArea()
                VStack(spacing: FachuanSpacing.md) {
                    Image(systemName: "lock.fill")
                        .font(.system(size: 24, weight: .semibold))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                    Text(presentation.title)
                        .font(FachuanType.title)
                        .foregroundStyle(FachuanColor.foreground)
                    Text(presentation.message)
                        .font(FachuanType.body)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .multilineTextAlignment(.center)
                        .frame(maxWidth: 320)
                    if let actionTitle = presentation.actionTitle, let onUnlock {
                        Button(actionTitle, action: onUnlock)
                            .buttonStyle(.borderedProminent)
                    }
                }
                .padding(FachuanSpacing.xl)
            }
            .accessibilityElement(children: .combine)
            .accessibilityIdentifier("privacy.shield")
        }
    }
}
