// 悬浮横向内联审批门禁条：停靠在输入框上方，复用 ApprovalCardModel 全部 fail-closed 安全不变量。
import Foundation
import SwiftUI
import FachuanKit

public struct InlineApprovalBar: View {
    public let approval: PendingApproval
    public let entry: PendingEntry?
    public let isActionable: Bool?
    public let ownershipNote: String?
    public let peerHandled: Bool
    public let submitState: ApprovalSubmitState
    public let queuedCount: Int
    public let onOpenDetail: () -> Void
    public let onDecide: (Bool, String) -> Void

    /// 收到时刻：`createdAt` 解析不出来时作为超时窗口起点（与 ApprovalSheet 同源）。
    @State private var receivedAt = Date()

    public init(
        approval: PendingApproval,
        entry: PendingEntry? = nil,
        isActionable: Bool? = nil,
        ownershipNote: String? = nil,
        peerHandled: Bool = false,
        submitState: ApprovalSubmitState = .idle,
        queuedCount: Int = 1,
        onOpenDetail: @escaping () -> Void,
        onDecide: @escaping (Bool, String) -> Void
    ) {
        self.approval = approval
        self.entry = entry
        self.isActionable = isActionable
        self.ownershipNote = ownershipNote
        self.peerHandled = peerHandled
        self.submitState = submitState
        self.queuedCount = max(1, queuedCount)
        self.onOpenDetail = onOpenDetail
        self.onDecide = onDecide
    }

    private var model: ApprovalCardModel {
        ApprovalCardModel(
            approval: approval,
            entry: entry,
            isActionable: isActionable,
            ownershipNote: ownershipNote,
            peerHandled: peerHandled
        )
    }

    private var riskKind: String {
        (approval.riskLevel ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    private var isElevatedRisk: Bool {
        riskKind == "critical" || riskKind == "high"
            || model.impact == .delete || model.impact == .external
            || model.waiterDead
    }

    private var isMediumRisk: Bool {
        riskKind == "medium"
    }

    private var accentRimColor: Color {
        if isElevatedRisk { return FachuanColor.statusRed.opacity(0.55) }
        if isMediumRisk { return FachuanColor.statusYellow.opacity(0.6) }
        return FachuanColor.statusPurple.opacity(0.45)
    }

    private var iconStyle: (symbol: String, bg: Color, fg: Color) {
        if isElevatedRisk {
            return ("exclamationmark.shield", FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        }
        if isMediumRisk {
            return ("exclamationmark.shield", FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        }
        return ("wrench.and.screwdriver", FachuanColor.statusPurpleBg, FachuanColor.statusPurpleFg)
    }

    private var secondaryWarningText: (text: String, color: Color)? {
        if model.waiterDead {
            return ("等待进程已失效，该审批可能已超时", FachuanColor.statusRedFg)
        }
        if let note = model.actionabilityNote {
            return (note, FachuanColor.statusYellowFg)
        }
        if let blocked = model.approveBlockedReason {
            return ("\(blocked)点击同意将打开详情核对参数。", FachuanColor.statusYellowFg)
        }
        if model.needsSecondConfirmation {
            return ("高风险操作，点击同意将打开详情进行二次确认", FachuanColor.statusYellowFg)
        }
        return nil
    }

    public var body: some View {
        let model = self.model
        let icon = iconStyle

        TimelineView(.periodic(from: .now, by: 1)) { context in
            let remaining = model.remainingSeconds(at: context.date, receivedAt: receivedAt)
            let timedOut = model.isTimedOut(at: context.date, receivedAt: receivedAt)
            let locked = submitState.blocksActions || timedOut

            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                HStack(alignment: .center, spacing: FachuanSpacing.sm) {
                    // 左侧 28x28 图标徽章
                    Image(systemName: icon.symbol)
                        .font(FachuanType.small.weight(.medium))
                        .foregroundStyle(icon.fg)
                        .frame(width: 28, height: 28)
                        .background(
                            icon.bg,
                            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                        )
                        .accessibilityHidden(true)

                    // 中间简洁摘要 + 倒计时 + 队列数
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text(model.actionText)
                                .fachuanFont(.small, weight: .semibold)
                                .foregroundStyle(FachuanColor.foreground)
                                .lineLimit(1)

                            Text("· \(model.objectText ?? "待核对对象")")
                                .fachuanFont(.small)
                                .foregroundStyle(model.objectText == nil ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
                                .lineLimit(1)
                                .truncationMode(.middle)

                            countdownPill(remaining: remaining)

                            if queuedCount > 1 {
                                Text("+\(queuedCount - 1)")
                                    .font(FachuanType.micro.weight(.medium))
                                    .foregroundStyle(FachuanColor.accentPillFg)
                                    .monospacedDigit()
                                    .padding(.horizontal, 6)
                                    .padding(.vertical, 1)
                                    .background(FachuanColor.accentPillBg, in: Capsule())
                                    .accessibilityLabel("另有 \(queuedCount - 1) 项待审批")
                            }
                        }

                        if let warning = secondaryWarningText {
                            Text(warning.text)
                                .font(FachuanType.micro)
                                .foregroundStyle(warning.color)
                                .lineLimit(1)
                        }
                    }
                    .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)

                    // 右侧动作区：详情 / 拒绝 / 同意
                    HStack(spacing: FachuanSpacing.xs) {
                        Button("详情", action: onOpenDetail)
                            .font(FachuanType.meta.weight(.medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .padding(.horizontal, 9)
                            .padding(.vertical, 5)
                            .contentShape(Rectangle())
                            .buttonStyle(.plain)
                            .help("查看完整参数、风险评估与拒绝理由")
                            .accessibilityLabel("查看审批详情")
                            .accessibilityIdentifier("bot.approval.inline.detail")

                        Button {
                            onDecide(false, "")
                        } label: {
                            Text("拒绝")
                                .font(FachuanType.meta.weight(.medium))
                                .foregroundStyle(
                                    (!model.canReject || locked)
                                        ? FachuanColor.mutedForeground
                                        : FachuanColor.foreground
                                )
                                .padding(.horizontal, 10)
                                .padding(.vertical, 5)
                                .background(
                                    FachuanColor.card,
                                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                )
                                .overlay(
                                    RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                        .strokeBorder(FachuanColor.border, lineWidth: 1)
                                )
                        }
                        .buttonStyle(.plain)
                        .disabled(!model.canReject || locked)
                        .accessibilityLabel("拒绝\(model.actionText)")
                        .accessibilityIdentifier("bot.approval.inline.reject")

                        Button {
                            if model.needsSecondConfirmation || !model.canApprove {
                                onOpenDetail()
                            } else {
                                onDecide(true, "")
                            }
                        } label: {
                            Text("同意")
                                .font(FachuanType.meta.weight(.semibold))
                                .foregroundStyle(FachuanColor.primaryForeground)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 5)
                                .background(
                                    FachuanColor.primary,
                                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                )
                                .opacity((!model.actionable || locked) ? 0.45 : 1)
                        }
                        .buttonStyle(.plain)
                        .disabled(!model.actionable || locked)
                        .help(
                            model.needsSecondConfirmation || !model.canApprove
                                ? "将在详情弹窗中核对完整参数并确认"
                                : "允许执行该工具操作"
                        )
                        .accessibilityLabel(
                            model.needsSecondConfirmation || !model.canApprove
                                ? "打开详情核对并同意\(model.actionText)"
                                : "同意\(model.actionText)"
                        )
                        .accessibilityIdentifier("bot.approval.inline.approve")
                    }
                }

                if let message = submitState.message {
                    let colors = submitToneColor(submitState.tone)
                    Text(message)
                        .font(FachuanType.micro)
                        .foregroundStyle(colors.fg)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, 4)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(colors.bg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                        .accessibilityIdentifier("approval.submitState")
                }
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, 10)
            .fachuanFloatingCard(cornerRadius: FachuanRadius.panel, accentBorder: accentRimColor)
        }
        .onChange(of: approval.approvalId) { _, _ in
            receivedAt = Date()
        }
    }

    private func countdownPill(remaining: Int) -> some View {
        HStack(spacing: 3) {
            Image(systemName: "clock")
                .font(FachuanType.micro)
                .accessibilityHidden(true)
            if remaining > 0 {
                Text(FachuanTime.countdown(remaining))
                    .monospacedDigit()
            } else {
                Text("已超时")
            }
        }
        .font(FachuanType.micro)
        .foregroundStyle(remaining > 0 ? FachuanColor.mutedForeground : FachuanColor.statusRedFg)
        .padding(.horizontal, 6)
        .padding(.vertical, 1)
        .background(
            remaining > 0 ? FachuanColor.muted : FachuanColor.statusRedBg,
            in: Capsule()
        )
        .accessibilityLabel(remaining > 0 ? "剩余 \(FachuanTime.countdown(remaining))" : "已超时，按拒绝处理")
    }

    private func submitToneColor(_ tone: TaskCenterStatusTone) -> (bg: Color, fg: Color) {
        switch tone {
        case .pending: return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case .running: return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case .success: return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        case .failure: return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        case .muted: return (FachuanColor.muted, FachuanColor.mutedForeground)
        }
    }
}
