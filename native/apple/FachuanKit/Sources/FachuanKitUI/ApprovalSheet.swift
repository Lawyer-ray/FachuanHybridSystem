// 工具审批弹窗：工具名 / 风险徽标 / 范围·对象·动作·影响·撤回 / 参数预览 / 拒绝理由 / 二次确认。
import Foundation
import SwiftUI
import FachuanKit

/// 把任意 JSONValue 转成可读文本（对象键排序）。
func fachuanReadableJSON(_ value: JSONValue) -> String {
    switch value {
    case .null:
        return "null"
    case .bool(let flag):
        return flag ? "true" : "false"
    case .int(let number):
        return String(number)
    case .double(let number):
        return String(number)
    case .string(let text):
        return text
    case .array(let items):
        return "[" + items.map(fachuanReadableJSON).joined(separator: ", ") + "]"
    case .object(let dictionary):
        let pairs = dictionary.keys.sorted().map { key in
            "\(key): \(fachuanReadableJSON(dictionary[key] ?? .null))"
        }
        return "{" + pairs.joined(separator: ", ") + "}"
    }
}

/// UI 模块共用的时间解析与倒计时格式化（审批/提问倒计时、后台任务已跑时长）。
public enum FachuanTime {
    /// 后端时间串 → Date：ISO 8601（含/不含小数秒）与无时区的 `yyyy-MM-dd'T'HH:mm:ss`。
    public static func parse(_ raw: String?) -> Date? {
        let trimmed = (raw ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let iso = ISO8601DateFormatter()
        iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = iso.date(from: trimmed) { return date }
        iso.formatOptions = [.withInternetDateTime]
        if let date = iso.date(from: trimmed) { return date }
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        for format in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd HH:mm:ss"] {
            formatter.dateFormat = format
            if let date = formatter.date(from: trimmed) { return date }
        }
        return nil
    }

    /// 剩余秒数 → `mm:ss`（负数按 0）。
    public static func countdown(_ seconds: Int) -> String {
        let clamped = max(0, seconds)
        return String(format: "%d:%02d", clamped / 60, clamped % 60)
    }

    /// 已跑时长：不足 1 秒给 0.1s 精度，不足 1 分钟给整秒，再往上 `NmSSs`（对齐 Web `formatElapsed`）。
    public static func elapsed(_ seconds: TimeInterval) -> String {
        let ms = max(0, seconds) * 1000
        if ms < 1000 {
            return String(format: "%.1fs", (ms / 100).rounded(.down) / 10)
        }
        let total = Int((ms / 1000).rounded())
        if total < 60 { return "\(total)s" }
        return "\(total / 60)m" + String(format: "%02d", total % 60) + "s"
    }
}

public struct ApprovalSheet: View {
    public let approval: PendingApproval
    public let isActionable: Bool?
    public let ownershipNote: String?
    public let peerHandled: Bool
    public let submitState: ApprovalSubmitState
    public let onDecide: (Bool, String) -> Void

    @State private var reason: String = ""
    @State private var showSecondConfirmation = false
    /// 收到时刻：`createdAt` 解析不出来时当窗口起点
    @State private var receivedAt = Date()
    @FocusState private var reasonFocused: Bool
    @Environment(\.dismiss) private var dismiss

    /// 默认动作（Return）只给「无需二次确认且当前可批准」的审批；critical / needsSecondConfirmation 不绑快捷键，
    /// 必须用户点击「同意」打开二次确认弹窗后，再点「确认同意」才可批准。
    /// 拒绝理由输入框获得焦点时同样不绑默认动作，避免填写拒绝理由时误按 Return 变成同意。
    private var approveDefaultShortcut: KeyboardShortcut? {
        let model = self.model
        guard !model.needsSecondConfirmation, model.canApprove, !reasonFocused else { return nil }
        return .defaultAction
    }

    public init(
        approval: PendingApproval,
        isActionable: Bool? = nil,
        ownershipNote: String? = nil,
        peerHandled: Bool = false,
        submitState: ApprovalSubmitState = .idle,
        onDecide: @escaping (Bool, String) -> Void
    ) {
        self.approval = approval
        self.isActionable = isActionable
        self.ownershipNote = ownershipNote
        self.peerHandled = peerHandled
        self.submitState = submitState
        self.onDecide = onDecide
    }

    private var model: ApprovalCardModel {
        ApprovalCardModel(
            approval: approval,
            isActionable: isActionable,
            ownershipNote: ownershipNote,
            peerHandled: peerHandled
        )
    }

    private var trimmedReason: String {
        reason.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var sortedArgKeys: [String] {
        approval.toolArgs.keys.sorted()
    }

    private var riskBadge: (label: String, bg: Color, fg: Color) {
        let raw = (approval.riskLevel ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch raw {
        case "critical", "high":
            return (raw.uppercased(), FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        case "medium":
            return (raw.uppercased(), FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case "low":
            return (raw.uppercased(), FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case "":
            return ("未知风险", FachuanColor.muted, FachuanColor.mutedForeground)
        default:
            return (raw.uppercased(), FachuanColor.statusPurpleBg, FachuanColor.statusPurpleFg)
        }
    }

    private func impactColor(_ impact: ApprovalImpact) -> Color {
        switch impact {
        case .readOnly: return FachuanColor.statusBlueFg
        case .write: return FachuanColor.statusYellowFg
        case .delete, .external: return FachuanColor.statusRedFg
        case .unknown: return FachuanColor.statusYellowFg
        }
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

    /// 剩余窗口每秒刷新；不决定就按拒绝处理（fail-closed），所以数字必须看得见。
    private func countdownBadge(_ model: ApprovalCardModel) -> some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            let remaining = model.remainingSeconds(at: context.date, receivedAt: receivedAt)
            HStack(spacing: 3) {
                Image(systemName: "clock")
                    .font(FachuanType.micro)
                if remaining > 0 {
                    Text(FachuanTime.countdown(remaining))
                        .monospacedDigit()
                } else {
                    Text("已超时（按拒绝处理）")
                }
            }
            .font(FachuanType.micro)
            .foregroundStyle(remaining > 0 ? FachuanColor.mutedForeground : FachuanColor.statusRedFg)
            .accessibilityLabel(remaining > 0 ? "剩余 \(FachuanTime.countdown(remaining))" : "已超时")
        }
    }

    private func infoRow(_ label: String, _ value: String, tone: Color? = nil) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            Text(label)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(minWidth: 64, alignment: .leading)
            Text(value)
                .font(FachuanType.small)
                .foregroundStyle(tone ?? FachuanColor.foreground)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    public var body: some View {
        let model = self.model
        VStack(alignment: .leading, spacing: FachuanSpacing.md) {
            HStack(alignment: .center) {
                Text("工具审批")
                    .font(FachuanType.title)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                countdownBadge(model)
                Text(riskBadge.label)
                    .font(FachuanType.micro)
                    .foregroundStyle(riskBadge.fg)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, 2)
                    .background(riskBadge.bg, in: Capsule())
            }

            if model.waiterDead {
                Text("等待进程已失效，该审批可能已超时")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusRedFg)
            } else if let note = model.actionabilityNote {
                Text(note)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusYellowFg)
            }

            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                infoRow("范围", model.scopeText)
                infoRow(
                    "对象",
                    model.objectText ?? "对象未确认（参数中未识别出操作对象）",
                    tone: model.objectText == nil ? FachuanColor.statusYellowFg : nil
                )
                infoRow("动作", model.actionText)
                infoRow("影响", "\(model.impact.label) · \(model.impact.detail)", tone: impactColor(model.impact))
                infoRow("可否撤回", model.reversibilityText)
                infoRow("倒计时依据", model.windowBasisText)
            }
            .padding(FachuanSpacing.sm)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.card))

            if let blocked = model.approveBlockedReason {
                Text("\(blocked)（仍可拒绝）")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusYellowFg)
            }

            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text("工具")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(approval.toolName)
                    .font(FachuanType.lead)
                    .foregroundStyle(FachuanColor.foreground)
                    .textSelection(.enabled)
                if let agent = approval.agent, !agent.isEmpty {
                    Text("来自 \(agent)")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }

            if !approval.message.isEmpty {
                Text(approval.message)
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .textSelection(.enabled)
            }

            if let message = submitState.message {
                let colors = submitToneColor(submitState.tone)
                Text(message)
                    .font(FachuanType.meta)
                    .foregroundStyle(colors.fg)
                    .padding(FachuanSpacing.sm)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(colors.bg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                    .accessibilityIdentifier("approval.submitState")
            }

            if !sortedArgKeys.isEmpty {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    Text("参数")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                        ForEach(sortedArgKeys, id: \.self) { key in
                            HStack(alignment: .top, spacing: FachuanSpacing.sm) {
                                Text(key)
                                    .font(FachuanType.meta)
                                    .foregroundStyle(FachuanColor.mutedForeground)
                                    .frame(minWidth: 72, alignment: .leading)
                                Text(fachuanReadableJSON(approval.toolArgs[key] ?? .null))
                                    .font(FachuanType.small)
                                    .foregroundStyle(FachuanColor.foreground)
                                    .textSelection(.enabled)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                        }
                    }
                    .padding(FachuanSpacing.sm)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background(
                        FachuanColor.muted,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.card)
                    )
                }
            }

            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text("拒绝理由（可选）")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                TextField("填写拒绝理由", text: $reason)
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .textFieldStyle(.plain)
                    .focused($reasonFocused)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, FachuanSpacing.xs)
                    .background(
                        FachuanColor.card,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                            .stroke(FachuanColor.border, lineWidth: 1)
                    )
                    .disabled(!model.canReject || submitState.blocksActions)
            }

            Text("同意只表示提交决定，不代表工具已执行成功；工具结果以原会话的执行记录为准。")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)

            TimelineView(.periodic(from: .now, by: 1)) { context in
                let timedOut = model.isTimedOut(at: context.date, receivedAt: receivedAt)
                let locked = submitState.blocksActions || timedOut
                HStack(spacing: FachuanSpacing.sm) {
                    Spacer()
                    Button("关闭") {
                        dismiss()
                    }
                    .buttonStyle(.bordered)
                    .keyboardShortcut(.cancelAction)
                    .help("关闭审批详情（Esc，不会提交拒绝）")
                    .accessibilityIdentifier("approval.sheet.close")

                    Button("拒绝") {
                        onDecide(false, trimmedReason)
                    }
                    .buttonStyle(.bordered)
                    .tint(FachuanColor.destructive)
                    .disabled(!model.canReject || locked)

                    Button("同意") {
                        // IME 组词中（拒绝理由输入框有未上屏候选）不响应默认按钮的 Return，避免组词回车误批准。
                        guard !FachuanKeyboardComposing.isComposing() else { return }
                        if model.needsSecondConfirmation {
                            showSecondConfirmation = true
                        } else {
                            onDecide(true, trimmedReason)
                        }
                    }
                    .buttonStyle(.borderedProminent)
                    .tint(FachuanColor.primary)
                    .keyboardShortcut(approveDefaultShortcut)
                    .disabled(!model.canApprove || locked)
                    .help(
                        model.needsSecondConfirmation
                            ? "高风险操作：请点击后在弹窗中二次确认（不提供 Enter 快捷批准）"
                            : (reasonFocused ? "拒绝理由输入中：为避免误触，Enter 不触发同意" : "同意（Enter）")
                    )
                }
            }
        }
        .padding(FachuanSpacing.lg)
        .background(FachuanColor.background)
        .alert("再次确认是否同意？", isPresented: $showSecondConfirmation) {
            Button("确认同意", role: .destructive) {
                onDecide(true, trimmedReason)
            }
            // 安全默认：在二次确认弹窗里 Return 也落到「取消」，必须显式点击「确认同意」。
            Button("取消", role: .cancel) {}
                .keyboardShortcut(.defaultAction)
        } message: {
            Text("该操作风险较高，请确认是否允许执行 \(approval.toolName)（对象：\(model.objectText ?? "未确认")）。")
        }
    }
}

#Preview("Approval") {
    ApprovalSheet(
        approval: PendingApproval(
            approvalId: "ap-1",
            sessionId: "s-1",
            toolName: "delete_contract_file",
            toolArgs: [
                "case_id": .int(12),
                "path": .string("合同/模板/采购合同.docx"),
                "recursive": .bool(true),
            ],
            message: "将删除指定合同文件，是否继续？",
            riskLevel: "high",
            needsSecondConfirmation: true,
            agent: "pi"
        ),
        onDecide: { _, _ in }
    )
}
