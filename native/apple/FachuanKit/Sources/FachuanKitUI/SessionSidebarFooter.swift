// 侧栏底部极简单行底栏（对齐 Codex / Antigravity：左侧头像+姓名打开用量与退出浮层，右侧紧凑设置按钮）。
import SwiftUI
import FachuanKit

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

    /// 账户行 / 设置按钮高度：100% 34pt，随界面字号小步放大（不再 32 固定）。
    private var footerControlHeight: CGFloat {
        FachuanGeometryScale.scaled(34, textScale: textScale)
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
                FachuanAvatar(name: userName, size: 24)
                VStack(alignment: .leading, spacing: 0) {
                    Text(displayName)
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    Text("个人")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
                Spacer(minLength: 4)
                if let usageSummary, usageSummary.budgetWarn {
                    Circle()
                        .fill(FachuanColor.statusYellowFg)
                        .frame(width: 6, height: 6)
                }
            }
            .padding(.horizontal, 8)
            .frame(height: footerControlHeight)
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
