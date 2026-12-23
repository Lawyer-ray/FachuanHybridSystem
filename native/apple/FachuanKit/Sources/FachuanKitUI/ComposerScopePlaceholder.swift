// 归属确认期 Composer 骨架面板：与 `ComposerView` 空稿同布局的静态占位。
// 交互范式参照 VoiceInk `DashboardHomeSkeleton`（同布局 ghost 块 + Reduce Motion 降级 +
// `accessibilityHidden`），只用本仓 `FachuanColor` / `FachuanRadius` / `FachuanSpacing` /
// `FachuanType` 令牌，不抄第三方代码（VoiceInk 为 GPL-3.0）。
import SwiftUI

/// `scopeConfirmed == false` 时替代 `ComposerView`：不创建 `ComposerNativeEditor`，
/// 避免「灰掉的输入框」被误读成坏掉的控件；原因句放进面板内，VoiceOver 可读。
struct ComposerScopePlaceholder: View {
    /// `true` = 正在确认归属（历史加载中）；`false` = 确认失败 / 归属变化后的受阻态。
    let isPending: Bool

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    /// 首 150ms 不脉冲：本地缓存命中或快速切会话时避免闪一下。
    @State private var pulsing = false

    private struct PulseKey: Hashable {
        let pending: Bool
        let reduceMotion: Bool
    }

    private var statusText: String {
        isPending ? "正在确认归属…" : "未确认归属，草稿已保留"
    }

    private var statusSymbol: String {
        isPending ? "lock" : "lock.slash"
    }

    private var ghostOpacity: Double {
        guard isPending, !reduceMotion else { return 0.85 }
        return pulsing ? 0.5 : 0.85
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            ghostInputRow
            statusRow
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            FachuanColor.card,
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .shadow(color: Color.black.opacity(0.04), radius: 4, x: 0, y: 2)
        .frame(maxWidth: 780)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.md)
        .task(id: PulseKey(pending: isPending, reduceMotion: reduceMotion)) {
            pulsing = false
            guard isPending, !reduceMotion else { return }
            try? await Task.sleep(for: .milliseconds(150))
            guard !Task.isCancelled, isPending, !reduceMotion else { return }
            FachuanMotion.run(
                reduceMotion: reduceMotion,
                animation: .easeInOut(duration: 0.8).repeatForever(autoreverses: true)
            ) {
                pulsing = true
            }
        }
    }

    // MARK: - 同布局骨架（高度对齐 `ComposerView` 空稿：输入行 22 + 竖直内边距 4×2；底栏 28）

    private var ghostInputRow: some View {
        RoundedRectangle(cornerRadius: 6, style: .continuous)
            .fill(FachuanColor.muted)
            .frame(width: 220, height: 12)
            .frame(height: 22, alignment: .leading)
            .padding(.horizontal, 2)
            .padding(.vertical, 4)
            .opacity(ghostOpacity)
            .accessibilityHidden(true)
    }

    private var statusRow: some View {
        HStack(spacing: FachuanSpacing.xs) {
            ghostPill(width: 28, height: 28)
            ghostPill(width: 28, height: 28)
            ghostPill(width: 64, height: 24)
            Spacer(minLength: 0)
            Label(statusText, systemImage: statusSymbol)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
                .layoutPriority(1)
                .accessibilityLabel(statusText)
                .accessibilityIdentifier("bot.composer.scopeStatus")
        }
        .frame(height: 28)
    }

    private func ghostPill(width: CGFloat, height: CGFloat) -> some View {
        RoundedRectangle(cornerRadius: min(height / 2, FachuanRadius.ctl), style: .continuous)
            .fill(FachuanColor.muted)
            .frame(width: width, height: height)
            .opacity(ghostOpacity)
            .accessibilityHidden(true)
    }
}

#Preview("Composer scope placeholder") {
    VStack(spacing: 0) {
        ComposerScopePlaceholder(isPending: true)
        ComposerScopePlaceholder(isPending: false)
    }
    .background(FachuanColor.background)
}
