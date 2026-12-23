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

    public init(
        scope: SessionScope,
        pendingCount: Int = 0,
        runningCount: Int = 0,
        recentIntakeCount: Int = 0,
        onOpenInWeb: (() -> Void)? = nil,
        onOpenContext: (() -> Void)? = nil
    ) {
        self.scope = scope
        self.pendingCount = pendingCount
        self.runningCount = runningCount
        self.recentIntakeCount = recentIntakeCount
        self.onOpenInWeb = onOpenInWeb
        self.onOpenContext = onOpenContext
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.xs) {
                SquirrelPet(size: 16)
                Text(scope.kind == .caseGroup ? "本案态势" : "本委托态势")
                    .font(FachuanType.meta.weight(.semibold))
                    .foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
                if let onOpenContext {
                    Button("团队笔记", action: onOpenContext)
                        .font(FachuanType.micro)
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
                    .font(FachuanType.micro)
                    .buttonStyle(.borderless)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                }
            }
            HStack(spacing: FachuanSpacing.md) {
                statPill(label: "待处理", value: pendingCount, tint: pendingCount > 0 ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
                statPill(label: "运行中", value: runningCount, tint: runningCount > 0 ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground)
                if recentIntakeCount > 0 {
                    statPill(label: "微信来件", value: recentIntakeCount, tint: FachuanColor.statusGreenFg)
                }
            }
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .frame(maxWidth: 420, alignment: .leading)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.panel))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.panel).stroke(FachuanColor.border, lineWidth: 1))
    }

    private func statPill(label: String, value: Int, tint: Color) -> some View {
        HStack(spacing: 4) {
            Text(label)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text("\(value)")
                .font(FachuanType.meta.weight(.semibold))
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
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack {
                Text("近 \(days) 天用量")
                    .font(FachuanType.meta.weight(.semibold))
                    .foregroundStyle(FachuanColor.foreground)
                Spacer(minLength: 0)
                if usage.budgetWarn {
                    Text("接近预算")
                        .font(FachuanType.micro)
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
                ProgressView(value: ratio)
                    .tint(usage.budgetWarn ? FachuanColor.statusYellow : FachuanColor.primary)
                Text("本月 \(Self.formatTokens(usage.monthTokens)) / \(Self.formatTokens(usage.budgetTokens))")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
            }
        }
        .padding(FachuanSpacing.sm)
        .frame(width: 240, alignment: .leading)
    }

    private func metric(_ label: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 1) {
            Text(label)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text(value)
                .font(FachuanType.small.weight(.semibold))
                .foregroundStyle(FachuanColor.foreground)
                .monospacedDigit()
        }
    }

    private static func formatTokens(_ count: Int) -> String {
        if count >= 1_000_000 { return String(format: "%.1fM", Double(count) / 1_000_000) }
        if count >= 1_000 { return String(format: "%.1fk", Double(count) / 1_000) }
        return "\(count)"
    }
}
