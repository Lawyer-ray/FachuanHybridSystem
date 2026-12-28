// MAC-31：端侧假名化「保护中」状态徽标（值驱动 + 隐私锁同源门禁）。
import SwiftUI
import FachuanKit

/// 「端侧假名化保护中」状态徽标：只在用户显式开启端侧假名化且未被隐私锁遮蔽时展示。
/// 纯值 `isActive` 可单测/复用（设置页、聊天顶栏共用）；隐私锁激活时整块隐藏。
@MainActor
public struct PseudonymStatusBadge: View {
    private let isActive: Bool
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    public init(isActive: Bool) {
        self.isActive = isActive
    }

    private var isBlocked: Bool {
        environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
    }

    public var body: some View {
        if isActive && !isBlocked {
            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: "lock.shield")
                    .font(FachuanType.micro)
                    .accessibilityHidden(true)
                Text("端侧假名化保护中")
                    .fachuanFont(.micro, weight: .medium)
            }
            .foregroundStyle(FachuanColor.statusGreenFg)
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 2)
            .background(FachuanColor.statusGreenBg, in: Capsule())
            .overlay(Capsule().strokeBorder(FachuanColor.border, lineWidth: 0.75))
            .accessibilityElement(children: .combine)
            .accessibilityLabel("端侧假名化保护中")
            .accessibilityIdentifier("bot.pseudonym.badge")
            .help("出站正文已在本机替换敏感实体，云端只看到占位代号")
            .padding(.horizontal, FachuanSpacing.lg)
            .padding(.top, FachuanSpacing.xs)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

/// 绑定 `PseudonymFeatureFlag` UserDefaults 开关的徽标宿主：`BotChatView+Banners` 只需挂 1 行。
@MainActor
public struct PseudonymStatusBadgeHost: View {
    @AppStorage(PseudonymFeatureFlag.userDefaultsKey) private var pseudonymEnabled = false

    public init() {}

    public var body: some View {
        PseudonymStatusBadge(isActive: pseudonymEnabled)
    }
}
