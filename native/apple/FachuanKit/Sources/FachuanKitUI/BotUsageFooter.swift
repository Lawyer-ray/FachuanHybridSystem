// 轻量态势卡（pet-features-v1.md A-01，零虚构统计）与真实用量卡（/agent/usage）。
import Foundation
import SwiftUI
import FachuanKit

public struct CaseSituationCard: View {
    public let scope: SessionScope
    public let pendingCount: Int
    public let runningCount: Int
    public let recentIntakeCount: Int
    public let onOpenInWeb: (() -> Void)?
    public let onOpenContext: (() -> Void)?
    public let expandsToContainer: Bool

    public init(
        scope: SessionScope,
        pendingCount: Int = 0,
        runningCount: Int = 0,
        recentIntakeCount: Int = 0,
        onOpenInWeb: (() -> Void)? = nil,
        onOpenContext: (() -> Void)? = nil,
        expandsToContainer: Bool = false
    ) {
        self.scope = scope
        self.pendingCount = pendingCount
        self.runningCount = runningCount
        self.recentIntakeCount = recentIntakeCount
        self.onOpenInWeb = onOpenInWeb
        self.onOpenContext = onOpenContext
        self.expandsToContainer = expandsToContainer
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.xs) {
                SquirrelPet(size: 16)
                Text(scope.kind == .caseGroup ? "本案态势" : "本委托态势")
                    .fachuanFont(.meta, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
                if let onOpenContext {
                    Button("团队笔记", action: onOpenContext)
                        .fachuanFont(.micro, weight: .medium)
                        .buttonStyle(.borderless)
                        .foregroundStyle(FachuanColor.primary)
                }
                if let onOpenInWeb {
                    Button {
                        onOpenInWeb()
                    } label: {
                        HStack(spacing: 2) {
                            Text("在 Web 打开")
                            Image(systemName: "arrow.up.right")
                                .font(.system(size: 8))
                                .accessibilityHidden(true)
                        }
                    }
                    .fachuanFont(.micro, weight: .medium)
                    .buttonStyle(.borderless)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                }
            }
            HStack(spacing: FachuanSpacing.md) {
                statPill(
                    label: "待处理",
                    value: pendingCount,
                    tint: pendingCount > 0 ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground
                )
                statPill(
                    label: "运行中",
                    value: runningCount,
                    tint: runningCount > 0 ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground
                )
                if recentIntakeCount > 0 {
                    statPill(label: "微信来件", value: recentIntakeCount, tint: FachuanColor.statusGreenFg)
                }
            }
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .frame(maxWidth: expandsToContainer ? .infinity : 420, alignment: .leading)
        .fachuanFloatingCard(cornerRadius: FachuanRadius.panel)
    }

    private func statPill(label: String, value: Int, tint: Color) -> some View {
        HStack(spacing: 4) {
            Text(label)
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text("\(value)")
                .fachuanFont(.meta, weight: .semibold)
                .foregroundStyle(tint)
                .monospacedDigit()
        }
    }
}

public struct BotUsageCard: View {
    public let usage: UsageSummary
    public let days: Int

    public init(usage: UsageSummary, days: Int = 30) {
        self.usage = usage
        self.days = days
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: 6) {
                Text("近 \(days) 天用量")
                    .fachuanFont(.meta, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
                if usage.budgetWarn {
                    Text("接近预算")
                        .fachuanFont(.micro, weight: .medium)
                        .foregroundStyle(FachuanColor.statusYellowFg)
                        .padding(.horizontal, 6)
                        .padding(.vertical, 1)
                        .background(FachuanColor.statusYellowBg, in: Capsule())
                }
            }
            HStack(spacing: FachuanSpacing.md) {
                metric("运行", "\(usage.runs) 次")
                metric("Token", Self.formatTokens(usage.totalTokens))
                metric("缓存命中", String(format: "%.0f%%", usage.cacheHitRate * 100))
            }
            if usage.budgetTokens > 0 {
                let ratio = min(1.0, Double(usage.monthTokens) / Double(usage.budgetTokens))
                VStack(alignment: .leading, spacing: 3) {
                    ProgressView(value: ratio)
                        .tint(usage.budgetWarn ? FachuanColor.statusYellow : FachuanColor.primary)
                    Text("本月 \(Self.formatTokens(usage.monthTokens)) / \(Self.formatTokens(usage.budgetTokens))")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
            }
        }
        .padding(FachuanSpacing.md)
        .frame(width: 244, alignment: .leading)
    }

    private func metric(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label)
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text(value)
                .fachuanFont(.small, weight: .semibold)
                .foregroundStyle(FachuanColor.foreground)
                .monospacedDigit()
        }
    }

    static func formatTokens(_ count: Int) -> String {
        if count >= 1_000_000 { return String(format: "%.1fM", Double(count) / 1_000_000) }
        if count >= 1_000 { return String(format: "%.1fk", Double(count) / 1_000) }
        return "\(count)"
    }
}
