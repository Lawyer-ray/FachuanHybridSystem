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
    var showsDisclaimerFooter: Bool = true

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
        VStack(alignment: .leading, spacing: 0) {
            VStack(alignment: .leading, spacing: 0) {
                ghostInputRow
                statusRow
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .fachuanFloatingCard(cornerRadius: FachuanRadius.panel)

            // 与 ComposerDisclaimerFooter 等高占位，切到 ComposerView 时零高度跳动
            if showsDisclaimerFooter {
                ComposerDisclaimerFooter(bgMode: false, outputTokens: 0, inputTokens: 0)
            }
        }
        .frame(maxWidth: 780)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, showsDisclaimerFooter ? FachuanSpacing.lg : 0)
        .padding(.top, showsDisclaimerFooter ? FachuanSpacing.sm : 0)
        .padding(.bottom, showsDisclaimerFooter ? FachuanSpacing.sm : 0)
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

    // MARK: - 同布局骨架（高度对齐新版 `ComposerView` 空稿：输入区 36 + 顶 10 / 底 6；底栏 30 + 顶 2 / 底 8）

    private var ghostInputRow: some View {
        RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
            .fill(FachuanColor.muted)
            .frame(width: 240, height: 13)
            .padding(.top, 2)
            .frame(height: 36, alignment: .topLeading)
            .padding(.horizontal, 14)
            .padding(.top, 10)
            .padding(.bottom, 6)
            .opacity(ghostOpacity)
            .accessibilityHidden(true)
    }

    private var statusRow: some View {
        HStack(spacing: 4) {
            ghostPill(width: 28, height: 28)
            ghostPill(width: 28, height: 28)
            ghostPill(width: 28, height: 28)
            Spacer(minLength: 0)
            Label(statusText, systemImage: statusSymbol)
                .fachuanFont(.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
                .layoutPriority(1)
                .accessibilityLabel(statusText)
                .accessibilityIdentifier("bot.composer.scopeStatus")
            Circle()
                .fill(FachuanColor.muted)
                .frame(width: 30, height: 30)
                .padding(.leading, 4)
                .opacity(ghostOpacity)
                .accessibilityHidden(true)
        }
        .frame(minHeight: 30)
        .padding(.horizontal, 10)
        .padding(.top, 2)
        .padding(.bottom, 8)
    }

    private func ghostPill(width: CGFloat, height: CGFloat) -> some View {
        RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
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
