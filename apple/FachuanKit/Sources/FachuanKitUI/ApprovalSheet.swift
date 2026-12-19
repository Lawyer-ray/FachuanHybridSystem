// 工具审批弹窗：工具名 / 风险徽标 / 参数预览 / 拒绝理由 / 二次确认。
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

public struct ApprovalSheet: View {
    public let approval: PendingApproval
    public let onDecide: (Bool, String) -> Void

    @State private var reason: String = ""
    @State private var showSecondConfirmation = false

    public init(approval: PendingApproval, onDecide: @escaping (Bool, String) -> Void) {
        self.approval = approval
        self.onDecide = onDecide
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

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.md) {
            HStack(alignment: .center) {
                Text("工具审批")
                    .font(FachuanType.title)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                Text(riskBadge.label)
                    .font(FachuanType.micro)
                    .foregroundStyle(riskBadge.fg)
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, 2)
                    .background(riskBadge.bg, in: Capsule())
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
            }

            HStack(spacing: FachuanSpacing.sm) {
                Spacer()
                Button("拒绝") {
                    onDecide(false, trimmedReason)
                }
                .buttonStyle(.bordered)
                .tint(FachuanColor.destructive)

                Button("同意") {
                    if approval.needsSecondConfirmation {
                        showSecondConfirmation = true
                    } else {
                        onDecide(true, trimmedReason)
                    }
                }
                .buttonStyle(.borderedProminent)
                .tint(FachuanColor.primary)
            }
        }
        .padding(FachuanSpacing.lg)
        .background(FachuanColor.background)
        .alert("再次确认是否同意？", isPresented: $showSecondConfirmation) {
            Button("确认同意", role: .destructive) {
                onDecide(true, trimmedReason)
            }
            Button("取消", role: .cancel) {}
        } message: {
            Text("该操作风险较高，请确认是否允许执行 \(approval.toolName)。")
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
