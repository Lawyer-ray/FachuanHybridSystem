// W26-12 本案期限预警条（只读）：只吃 `CaseDeadline` 值，不发请求、不做本地期限推算、不展示虚构统计。
// 分桶 + 倒计时胶囊 + 红色纪律（红只属于已逾期与 3 日内法定期限；开庭蓝；其余琥珀）。
import Foundation
import SwiftUI
import FachuanKit

public struct CaseDeadlineStrip: View {
    public let deadlines: [CaseDeadline]
    public let isLoading: Bool
    public let hasLoaded: Bool
    public let errorMessage: String?
    public let onRetry: (() -> Void)?
    public let onOpenWeb: (() -> Void)?
    /// MAC-13：「同步到系统日历」一键快捷钮回调；nil 时隐藏按钮。
    public let onSyncToCalendar: (() -> Void)?

    public init(
        deadlines: [CaseDeadline],
        isLoading: Bool = false,
        hasLoaded: Bool = true,
        errorMessage: String? = nil,
        onRetry: (() -> Void)? = nil,
        onOpenWeb: (() -> Void)? = nil,
        onSyncToCalendar: (() -> Void)? = nil
    ) {
        self.deadlines = deadlines
        self.isLoading = isLoading
        self.hasLoaded = hasLoaded
        self.errorMessage = errorMessage
        self.onRetry = onRetry
        self.onOpenWeb = onOpenWeb
        self.onSyncToCalendar = onSyncToCalendar
    }

    public var body: some View {
        Group {
            if !hasLoaded && !isLoading && errorMessage == nil {
                EmptyView()
            } else {
                content
            }
        }
    }

    private var content: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            header
            if deadlines.isEmpty {
                emptyState
            } else {
                ForEach(Array(deadlines.prefix(3))) { item in
                    deadlineRow(item)
                }
                if deadlines.count > 3 {
                    Text("另有 \(deadlines.count - 3) 条，去 Web 查看")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
            sourceNote
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, 6)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.background, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border.opacity(0.7), lineWidth: 1)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("bot.deadline.strip")
        .accessibilityLabel(accessibilitySummary)
    }

    private var header: some View {
        HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
            Image(systemName: "calendar.badge.clock")
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text("本案期限")
                .fachuanFont(.small, weight: .medium)
                .foregroundStyle(FachuanColor.foreground)
            Text(summaryText)
                .fachuanFont(.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            Spacer(minLength: FachuanSpacing.sm)
            if let onSyncToCalendar {
                Button("同步到日历", action: onSyncToCalendar)
                    .fachuanFont(.meta)
                    .buttonStyle(.plain)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                    .accessibilityIdentifier("bot.deadline.syncToCalendar")
                    .accessibilityLabel("同步本案期限到系统日历")
                    .help("把本案法定期限同步到系统日历与提醒事项（提前 7 天 / 3 天 / 当天提醒）")
            }
            if let onOpenWeb {
                Button("去 Web 核对", action: onOpenWeb)
                    .fachuanFont(.meta)
                    .buttonStyle(.plain)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                    .accessibilityIdentifier("bot.deadline.openWeb")
                    .help("在 Web 案件页核对完整期限（含日志级与合同级）")
            }
        }
    }

    @ViewBuilder
    private var emptyState: some View {
        if isLoading {
            Text("正在加载期限…")
                .fachuanFont(.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityIdentifier("bot.deadline.loading")
        } else if let errorMessage, !errorMessage.isEmpty {
            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
                Image(systemName: "exclamationmark.triangle")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.statusYellowFg)
                Text("期限加载失败：\(errorMessage)")
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(2)
                Spacer(minLength: 0)
                if let onRetry {
                    Button("重试", action: onRetry)
                        .fachuanFont(.meta)
                        .buttonStyle(.plain)
                        .foregroundStyle(FachuanColor.statusBlueFg)
                        .accessibilityIdentifier("bot.deadline.retry")
                }
            }
        } else {
            Text("暂无案件直挂期限")
                .fachuanFont(.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityIdentifier("bot.deadline.empty")
        }
    }

    private func deadlineRow(_ item: CaseDeadline) -> some View {
        let tone = colors(for: item.tone)
        return HStack(spacing: FachuanSpacing.xs) {
            Text(item.typeLabel)
                .fachuanFont(.micro)
                .foregroundStyle(tone.fg)
                .lineLimit(1)
                .padding(.horizontal, 5)
                .padding(.vertical, 1)
                .background(tone.bg, in: Capsule())
            Text(item.content)
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.foreground)
                .lineLimit(1)
                .truncationMode(.tail)
                .layoutPriority(1)
            Spacer(minLength: FachuanSpacing.xs)
            Text(Self.monthDayLabel(item.dueAt))
                .fachuanFont(.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .monospacedDigit()
            Text(item.countdownText)
                .fachuanFont(.micro, weight: .medium)
                .monospacedDigit()
                .foregroundStyle(tone.fg)
                .lineLimit(1)
                .padding(.horizontal, 5)
                .padding(.vertical, 1)
                .background(tone.bg, in: Capsule())
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("bot.deadline.row.\(item.id)")
        .accessibilityLabel("\(item.typeLabel)，\(item.content)，\(item.countdownText)")
    }

    private var sourceNote: some View {
        Text("仅含案件直挂提醒；日志级 / 合同期限请去 Web 核对")
            .fachuanFont(.micro)
            .foregroundStyle(FachuanColor.mutedForeground)
            .lineLimit(1)
    }

    private var summaryText: String {
        if isLoading && deadlines.isEmpty { return "加载中…" }
        if let errorMessage, !errorMessage.isEmpty, deadlines.isEmpty { return "加载失败" }
        if deadlines.isEmpty { return "暂无" }
        let overdue = deadlines.filter { $0.bucket == .overdue }.count
        let within3 = deadlines.filter { $0.bucket == .within3 }.count
        let within7 = deadlines.filter { $0.bucket == .within7 }.count
        var parts: [String] = []
        if overdue > 0 { parts.append("逾期 \(overdue)") }
        if within3 > 0 { parts.append("3 日内 \(within3)") }
        if within7 > 0 { parts.append("7 日内 \(within7)") }
        if parts.isEmpty { parts.append("共 \(deadlines.count) 条") }
        return parts.joined(separator: " · ")
    }

    private var accessibilitySummary: String {
        let heading = "本案期限预警，\(summaryText)"
        guard !deadlines.isEmpty else { return heading }
        let rows = deadlines.prefix(3).map { "\($0.typeLabel) \($0.content) \($0.countdownText)" }
        return ([heading] + rows).joined(separator: "；")
    }

    private func colors(for tone: CaseDeadlineTone) -> (bg: Color, fg: Color) {
        switch tone {
        case .red: return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        case .blue: return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case .amber: return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case .neutral: return (FachuanColor.muted, FachuanColor.mutedForeground)
        }
    }

    /// 按上海日历日显示 `MM-dd`（不随设备时区漂移）。
    private static func monthDayLabel(_ date: Date) -> String {
        let parts = CaseDeadlineBuilder.shanghaiCalendar().dateComponents([.month, .day], from: date)
        return String(format: "%02d-%02d", parts.month ?? 0, parts.day ?? 0)
    }
}
