// 侧栏底部极简单行底栏（对齐 Codex / Antigravity：左侧头像+姓名打开用量与退出浮层，右侧紧凑设置按钮）。
import SwiftUI
import FachuanKit

/// 侧栏底栏的版式纯函数：高度 / 头像 / 内边距随界面字号放大，160% 时隐藏副标题并放大头像，
/// 避免「姓名 + 个人」两行（19pt + 16pt）与 24pt 头像挤进 42.5pt 行里贴边裁切。
enum SessionSidebarFooterMetrics {
    static let controlBaseHeight: CGFloat = 34
    static let avatarBaseSize: CGFloat = 24
    static let verticalPaddingBase: CGFloat = 3
    /// 160% 两行可读文字需要 42pt 高度，侧栏底栏会显得拥挤：超过该倍率只显示姓名一行，副标「个人」隐藏。
    static let subtitleHiddenThreshold: CGFloat = 1.35
    /// 系统固定 point 字号的行高约为字号的 1.25 倍（与 AppKit 实测 12pt→15pt、19pt→23pt 同口径）。
    static let lineHeightRatio: CGFloat = 1.25

    static func avatarSize(textScale: CGFloat) -> CGFloat {
        FachuanGeometryScale.scaled(avatarBaseSize, textScale: textScale)
    }

    static func verticalPadding(textScale: CGFloat) -> CGFloat {
        FachuanGeometryScale.scaled(verticalPaddingBase, textScale: textScale)
    }

    static func showsSubtitle(textScale: CGFloat) -> Bool {
        FachuanTextScale.clamped(textScale) <= subtitleHiddenThreshold + 0.0001
    }

    /// 账户行文本列（姓名，可能再加一行副标）的行高估计。
    static func accountTextHeight(textScale: CGFloat) -> CGFloat {
        let name = FachuanType.scaledSize(.small, textScale: textScale) * lineHeightRatio
        guard showsSubtitle(textScale: textScale) else { return name }
        let subtitle = FachuanType.scaledSize(.micro, textScale: textScale) * lineHeightRatio
        return name + subtitle
    }

    /// 账户行 / 设置按钮高度：≥ `scaled(34)`（100% 保持 34pt），且能装下实际内容
    /// （缩放后的头像或姓名/副标两行）与上下内边距；160% 单行 + 缩放头像仍为 42.5pt 不裁切。
    static func footerHeight(textScale: CGFloat) -> CGFloat {
        let base = FachuanGeometryScale.scaled(controlBaseHeight, textScale: textScale)
        let content = max(avatarSize(textScale: textScale), accountTextHeight(textScale: textScale))
        return max(base, content + verticalPadding(textScale: textScale) * 2)
    }
}

struct SessionSidebarFooter: View {
    let userName: String?
    let usageSummary: UsageSummary?
    let onOpenSettings: (() -> Void)?
    let onLogout: (() -> Void)?

    @State private var hoveredSettings = false
    @State private var hoveredAccount = false
    @State private var hoveredLogout = false
    @State private var showAccountPopover = false
    @Environment(\.fachuanTextScale) private var textScale
    @Environment(\.squirrelNudgeContext) private var nudgeContext

    /// 账户行 / 设置按钮高度：100% 34pt，随界面字号小步放大（不再 32 固定）；
    /// 由纯函数保证始终装得下缩放后的头像与（可能隐藏副标后的）姓名行。
    private var footerControlHeight: CGFloat {
        SessionSidebarFooterMetrics.footerHeight(textScale: textScale)
    }

    private var accountAvatarSize: CGFloat {
        SessionSidebarFooterMetrics.avatarSize(textScale: textScale)
    }

    private var accountVerticalPadding: CGFloat {
        SessionSidebarFooterMetrics.verticalPadding(textScale: textScale)
    }

    private var hasAnyContent: Bool {
        userName != nil || usageSummary != nil || onOpenSettings != nil || onLogout != nil
    }

    private var showsAccountRow: Bool {
        userName != nil || usageSummary != nil || onLogout != nil
    }

    private var displayName: String {
        let trimmed = (userName ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "当前账号" : trimmed
    }

    var body: some View {
        if hasAnyContent {
            VStack(spacing: 0) {
                if let nudgeContext, let nudge = nudgeContext.nudge {
                    SquirrelNudgePopover(
                        nudge: nudge,
                        isPrivacyShielded: nudgeContext.isPrivacyShielded,
                        onAccept: { nudgeContext.onAccept() },
                        onIgnore: { nudgeContext.onIgnore() },
                        onDismiss: { nudgeContext.onDismiss() },
                        showsMuteHint: nudgeContext.showsMuteHint,
                        muteHintText: nudgeContext.muteHintText
                    )
                    .padding(.horizontal, 8)
                    .padding(.bottom, 6)
                }
                Rectangle()
                    .fill(FachuanColor.border.opacity(0.45))
                    .frame(height: 0.5)

                HStack(spacing: 4) {
                    if showsAccountRow {
                        accountButton
                    } else {
                        Spacer(minLength: 0)
                    }

                    if let onOpenSettings {
                        settingsButton(action: onOpenSettings)
                    }
                }
                .padding(.horizontal, 8)
                .padding(.vertical, FachuanGeometryScale.scaled(6, textScale: textScale))
            }
        }
    }

    private var accountButton: some View {
        Button {
            showAccountPopover.toggle()
        } label: {
            HStack(spacing: 8) {
                FachuanAvatar(name: userName, size: accountAvatarSize)
                VStack(alignment: .leading, spacing: 0) {
                    Text(displayName)
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    // 160% 下两行字会挤成 42pt、贴底裁切观感：放大倍率超过阈值只留姓名单行。
                    if SessionSidebarFooterMetrics.showsSubtitle(textScale: textScale) {
                        Text("个人")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 4)
                if let usageSummary, usageSummary.budgetWarn {
                    Circle()
                        .fill(FachuanColor.statusYellowFg)
                        .frame(width: 6, height: 6)
                }
            }
            .padding(.horizontal, 8)
            .padding(.vertical, accountVerticalPadding)
            // minHeight（非固定 height）：字号放大后内容更高时撑开而不是被裁切。
            .frame(minHeight: footerControlHeight)
            .frame(maxWidth: .infinity, alignment: .leading)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: hoveredAccount,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hoveredAccount = $0 }
        .help("查看账号用量与登录状态")
        .accessibilityLabel("\(displayName)，查看用量与账号操作")
        .popover(isPresented: $showAccountPopover, arrowEdge: .top) {
            accountPopoverContent
        }
    }

    private func settingsButton(action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: "gearshape")
                .font(.system(size: 13.5, weight: .regular))
                .foregroundStyle(hoveredSettings ? FachuanColor.foreground : FachuanColor.mutedForeground)
                .frame(width: footerControlHeight, height: footerControlHeight)
                .contentShape(Rectangle())
                .accessibilityHidden(true)
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: hoveredSettings,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hoveredSettings = $0 }
        .accessibilityLabel("设置")
        .help("偏好设置（⌘,）")
    }

    private var accountPopoverContent: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let usageSummary {
                BotUsageCard(usage: usageSummary, days: 30)
                    .padding(FachuanSpacing.xs)
            } else {
                HStack(spacing: 8) {
                    FachuanAvatar(name: userName, size: 24)
                    Text(displayName)
                        .fachuanFont(.small, weight: .semibold)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                }
                .padding(.horizontal, FachuanSpacing.md)
                .padding(.vertical, 10)
                .frame(width: 220, alignment: .leading)
            }

            if let onLogout {
                Divider().overlay(FachuanColor.border.opacity(0.6))
                Button(role: .destructive) {
                    showAccountPopover = false
                    onLogout()
                } label: {
                    HStack(spacing: 8) {
                        Image(systemName: "rectangle.portrait.and.arrow.right")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(FachuanColor.destructive)
                            .accessibilityHidden(true)
                        Text("退出登录")
                            .fachuanFont(.small, weight: .medium)
                            .foregroundStyle(FachuanColor.destructive)
                        Spacer(minLength: 0)
                    }
                    .padding(.horizontal, FachuanSpacing.md)
                    .frame(height: 34)
                    .contentShape(Rectangle())
                }
                .buttonStyle(FachuanRowButtonStyle(
                    isHovered: hoveredLogout,
                    cornerRadius: FachuanRadius.ctl
                ))
                .onHover { hoveredLogout = $0 }
                .padding(4)
                .help("退出当前账号")
                .accessibilityLabel("退出登录")
            }
        }
        .background(FachuanColor.card)
    }
}
