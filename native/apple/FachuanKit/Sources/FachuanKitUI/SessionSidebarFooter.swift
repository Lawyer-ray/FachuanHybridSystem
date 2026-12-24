// 侧栏底部固定区域：模型与偏好设置行 + 账号与用量弹出面板行。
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
                Rectangle()
                    .fill(FachuanColor.border.opacity(0.45))
                    .frame(height: 0.5)

                VStack(spacing: 2) {
                    if let onOpenSettings {
                        settingsRow(action: onOpenSettings)
                    }
                    if showsAccountRow {
                        accountRow
                    }
                }
                .padding(.horizontal, 8)
                .padding(.vertical, 6)
            }
        }
    }

    private func settingsRow(action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Image(systemName: "gearshape")
                    .font(.system(size: 13, weight: .regular))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 20)
                    .accessibilityHidden(true)
                Text("模型与偏好设置")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                #if os(macOS)
                Text("⌘,")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                #endif
            }
            .padding(.horizontal, 8)
            .frame(height: 32)
            .contentShape(Rectangle())
        }
        .buttonStyle(FachuanRowButtonStyle(
            isHovered: hoveredSettings,
            cornerRadius: FachuanRadius.card
        ))
        .onHover { hoveredSettings = $0 }
        .accessibilityLabel("设置")
        .help("模型与偏好设置")
    }

    private var accountRow: some View {
        Button {
            showAccountPopover.toggle()
        } label: {
            HStack(spacing: 8) {
                FachuanAvatar(name: userName, size: 24)
                Text(displayName)
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 4)
                if let usageSummary {
                    usageIndicator(usageSummary)
                }
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
            .padding(.horizontal, 8)
            .frame(height: 36)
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

    @ViewBuilder
    private func usageIndicator(_ usage: UsageSummary) -> some View {
        if usage.budgetWarn {
            HStack(spacing: 4) {
                Circle()
                    .fill(FachuanColor.statusYellowFg)
                    .frame(width: 6, height: 6)
                Text(BotUsageCard.formatTokens(usage.totalTokens))
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .monospacedDigit()
            }
        } else if usage.totalTokens > 0 {
            Text(BotUsageCard.formatTokens(usage.totalTokens))
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .monospacedDigit()
        }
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
