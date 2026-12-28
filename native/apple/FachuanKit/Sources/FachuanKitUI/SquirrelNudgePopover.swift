// MAC-21 克制型「法穿松鼠主动态势」单行极简气泡（双端 SwiftUI）。
// 复用侧栏松鼠角标位置：无可见 Nudge 时 Host 不渲染任何内容（安静卷尾打盹）。
// 隐私锁同源阻断：Host 收起气泡，Popover 自身也隐藏正文只留中性占位（不展示案名）。
import Foundation
import SwiftUI
import FachuanKit

/// 单行极简态势气泡：`标题 [动作] [忽略] [×]`；触发静音时底部追加一行轻提示。
@MainActor
public struct SquirrelNudgePopover: View {
    public let nudge: ProactiveNudge
    public let isPrivacyShielded: Bool
    public let showsMuteHint: Bool
    public let muteHintText: String?
    private let onAccept: @MainActor () -> Void
    private let onIgnore: @MainActor () -> Void
    private let onDismiss: @MainActor () -> Void

    public init(
        nudge: ProactiveNudge,
        isPrivacyShielded: Bool = false,
        onAccept: @escaping @MainActor () -> Void,
        onIgnore: @escaping @MainActor () -> Void,
        onDismiss: @escaping @MainActor () -> Void = {},
        showsMuteHint: Bool = false,
        muteHintText: String? = nil
    ) {
        self.nudge = nudge
        self.isPrivacyShielded = isPrivacyShielded
        self.showsMuteHint = showsMuteHint
        self.muteHintText = muteHintText
        self.onAccept = onAccept
        self.onIgnore = onIgnore
        self.onDismiss = onDismiss
    }

    /// 纯值门禁：隐私锁时绝不展示任何 Nudge 正文/案名。
    nonisolated public static func showsContent(isPrivacyShielded: Bool) -> Bool {
        !isPrivacyShielded
    }

    public var body: some View {
        if Self.showsContent(isPrivacyShielded: isPrivacyShielded) {
            content
        } else {
            shieldedPlaceholder
        }
    }

    private var content: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(spacing: FachuanSpacing.sm) {
                Circle()
                    .fill(FachuanColor.statusYellow)
                    .frame(width: 6, height: 6)
                    .accessibilityHidden(true)
                Text(headline)
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .layoutPriority(1)
                Spacer(minLength: FachuanSpacing.xs)
                Button {
                    onAccept()
                } label: {
                    Text(actionTitle)
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.primary)
                        .lineLimit(1)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, 3)
                        .background(
                            FachuanColor.muted,
                            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                        )
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .fachuanInteractivePointer()
                .help(actionTitle)
                .accessibilityLabel(actionTitle)

                Button {
                    onIgnore()
                } label: {
                    Text("忽略")
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.xs)
                        .padding(.vertical, 3)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .fachuanInteractivePointer()
                .help("忽略此提醒，不再弹出")
                .accessibilityLabel("忽略此提醒")

                Button {
                    onDismiss()
                } label: {
                    Image(systemName: "xmark")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: FachuanSpacing.lg, height: FachuanSpacing.lg)
                        .contentShape(Rectangle())
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .fachuanInteractivePointer()
                .help("先收起，稍后再看")
                .accessibilityLabel("关闭提醒")
            }

            if showsMuteHint {
                Text(resolvedMuteHintText)
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                    .accessibilityIdentifier("squirrel.nudge.muteHint")
            }
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .frame(maxWidth: 380, alignment: .leading)
        .background(
            FachuanColor.card,
            in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                .strokeBorder(FachuanColor.border, lineWidth: 1)
        )
        .help(nudge.body.isEmpty ? headline : nudge.body)
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("squirrel.nudge.popover")
    }

    /// 隐私锁态中性占位：不读取 title / body / caseId，只给通用文案。
    private var shieldedPlaceholder: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Image(systemName: "lock.fill")
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            Text("隐私锁已开启，提醒已隐藏")
                .fachuanFont(.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .frame(maxWidth: 380, alignment: .leading)
        .background(
            FachuanColor.card,
            in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                .strokeBorder(FachuanColor.border, lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
        .accessibilityLabel("隐私锁已开启，提醒已隐藏")
        .accessibilityIdentifier("squirrel.nudge.shielded")
    }

    private var headline: String {
        let trimmedTitle = nudge.title.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmedTitle.isEmpty { return trimmedTitle }
        let trimmedBody = nudge.body.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmedBody.isEmpty ? "新提醒" : trimmedBody
    }

    private var actionTitle: String {
        let trimmed = nudge.actionLabel.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "查看" : trimmed
    }

    /// 静音轻提示文案：调用方可传入 NudgeIgnoreOutcome.muteHintText，缺省映射熔断器统一文案。
    private var resolvedMuteHintText: String {
        if let muteHintText {
            let trimmed = muteHintText.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { return trimmed }
        }
        return NudgeCircuitBreaker.muteHintText
    }
}

/// 侧栏松鼠位宿主：只有存在「可见 Nudge」时才渲染气泡；
/// 无态势、隐私锁、已墓碑 key、已静音类别一律返回空视图（与无态势安静卷尾打盹一致）。
@MainActor
public struct SquirrelNudgeHost: View {
    public let nudge: ProactiveNudge?
    public let isPrivacyShielded: Bool
    public let breaker: NudgeCircuitBreaker
    public let showsMuteHint: Bool
    public let muteHintText: String?
    private let onAccept: @MainActor () -> Void
    private let onIgnore: @MainActor () -> Void
    private let onDismiss: @MainActor () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    public init(
        nudge: ProactiveNudge?,
        isPrivacyShielded: Bool = false,
        breaker: NudgeCircuitBreaker = NudgeCircuitBreaker(),
        showsMuteHint: Bool = false,
        muteHintText: String? = nil,
        onAccept: @escaping @MainActor () -> Void = {},
        onIgnore: @escaping @MainActor () -> Void = {},
        onDismiss: @escaping @MainActor () -> Void = {}
    ) {
        self.nudge = nudge
        self.isPrivacyShielded = isPrivacyShielded
        self.breaker = breaker
        self.showsMuteHint = showsMuteHint
        self.muteHintText = muteHintText
        self.onAccept = onAccept
        self.onIgnore = onIgnore
        self.onDismiss = onDismiss
    }

    /// 纯值可见性：隐私锁、墓碑、静音类别三道门在同一处判定。
    /// `keepsVisibleForMuteHint`：刚触发自动静音那一次保留气泡一帧，以便展示底部轻提示；隐私锁仍优先收起。
    nonisolated public static func visibleNudge(
        _ nudge: ProactiveNudge?,
        isPrivacyShielded: Bool,
        breaker: NudgeCircuitBreaker = NudgeCircuitBreaker(),
        keepsVisibleForMuteHint: Bool = false
    ) -> ProactiveNudge? {
        guard !isPrivacyShielded, let nudge else { return nil }
        if keepsVisibleForMuteHint { return nudge }
        guard breaker.shouldPresent(nudge) else { return nil }
        return nudge
    }

    public var body: some View {
        let visible = Self.visibleNudge(
            nudge,
            isPrivacyShielded: isPrivacyShielded,
            breaker: breaker,
            keepsVisibleForMuteHint: showsMuteHint
        )
        Group {
            if let visible {
                SquirrelNudgePopover(
                    nudge: visible,
                    isPrivacyShielded: false,
                    onAccept: onAccept,
                    onIgnore: onIgnore,
                    onDismiss: onDismiss,
                    showsMuteHint: showsMuteHint,
                    muteHintText: muteHintText
                )
                .transition(.opacity)
            }
        }
        .animation(FachuanMotion.animation(.easeOut(duration: 0.16), reduceMotion: reduceMotion), value: visible?.nudgeDedupeKey)
    }
}
