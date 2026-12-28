import FachuanKit
import Foundation
import SwiftUI

/// 本地工具确认条的用户决定（纯值，可单测）。
public enum DeviceToolApprovalDecision: Equatable, Sendable {
    case allowOnce
    case deny
}

/// 隐私锁与确认条的纯值策略：隐私锁激活时横条隐藏，且任何「允许」都按拒绝处理。
public enum DeviceToolApprovalPolicy {
    public static func shouldShow(isPrivacyLocked: Bool) -> Bool { !isPrivacyLocked }

    public static func resolvedDecision(
        _ requested: DeviceToolApprovalDecision,
        isPrivacyLocked: Bool
    ) -> DeviceToolApprovalDecision {
        isPrivacyLocked ? .deny : requested
    }
}

/// 确认条展示所需的纯值快照：工具名 + 目标文件夹名 + 操作摘要 + 隐私锁状态。
///
/// 只展示相对路径与文件名，绝不展示本机绝对路径；文案在视图层用设计令牌渲染。
public struct DeviceToolApprovalPresentation: Equatable, Sendable {
    public let callId: String
    public let toolName: String
    public let toolDisplayName: String
    public let folderName: String
    public let summary: String
    public let isPrivacyLocked: Bool

    public init(request: LocalDeviceToolRequest, scopeName: String, isPrivacyLocked: Bool = false) {
        self.callId = request.callId
        self.toolName = request.tool.rawValue
        self.toolDisplayName = request.tool.displayName
        self.folderName = Self.targetFolderName(tool: request.tool, args: request.args, scopeName: scopeName)
        self.summary = request.operationSummary
        self.isPrivacyLocked = isPrivacyLocked
    }

    public var isVisible: Bool { DeviceToolApprovalPolicy.shouldShow(isPrivacyLocked: isPrivacyLocked) }
    public var canAllow: Bool { isVisible }

    /// 从参数取目标文件夹名（相对路径的父目录；无则回退参考目录名），永不拼接绝对路径。
    public static func targetFolderName(
        tool: LocalDeviceTool,
        args: [String: JSONValue],
        scopeName: String
    ) -> String {
        let raw: String
        switch tool {
        case .localFolderListAndGrep: raw = args["subpath"]?.stringValue ?? ""
        case .localVisionOCRExtract: raw = args["path"]?.stringValue ?? ""
        case .localDocxExportWithTemplate: raw = args["template_path"]?.stringValue ?? ""
        }
        let components = raw.split(separator: "/").map(String.init)
            .filter { !$0.isEmpty && $0 != "." && $0 != ".." }
        let folder = tool == .localFolderListAndGrep ? (components.last ?? "") : (components.dropLast().last ?? "")
        let base = scopeName.trimmingCharacters(in: .whitespacesAndNewlines)
        let root = base.isEmpty ? "本机参考目录" : base
        return folder.isEmpty ? root : "\(root) / \(folder)"
    }
}

/// 端侧 Local MCP 工具的原生确认横条（双端）。
///
/// 展示「本地工具请求待确认」+ 工具名 + 目标文件夹名 + 操作摘要 + [允许执行一次] [拒绝]。
/// 纯值 `presentation` + `@MainActor` 闭包；隐私锁时隐藏（`isVisible == false`），
/// 且允许按钮经 `DeviceToolApprovalPolicy.resolvedDecision` 兜底转为拒绝。
@MainActor
public struct DeviceToolApprovalBar: View {
    public let presentation: DeviceToolApprovalPresentation
    public let onAllow: @MainActor () -> Void
    public let onDeny: @MainActor () -> Void

    public init(
        presentation: DeviceToolApprovalPresentation,
        onAllow: @escaping @MainActor () -> Void,
        onDeny: @escaping @MainActor () -> Void
    ) {
        self.presentation = presentation
        self.onAllow = onAllow
        self.onDeny = onDeny
    }

    public var body: some View {
        if presentation.isVisible {
            content
        }
    }

    private var content: some View {
        HStack(alignment: .center, spacing: FachuanSpacing.md) {
            Image(systemName: "externaldrive.badge.checkmark")
                .font(FachuanType.small.weight(.medium))
                .foregroundStyle(FachuanColor.statusPurpleFg)
                .frame(width: 28, height: 28)
                .background(
                    FachuanColor.statusPurpleBg,
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                )
                .accessibilityHidden(true)

            VStack(alignment: .leading, spacing: 2) {
                Text("本地工具请求待确认")
                    .fachuanFont(.small, weight: .semibold)
                    .foregroundStyle(FachuanColor.foreground)
                Text("\(presentation.toolDisplayName) · \(presentation.folderName)")
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                    .truncationMode(.middle)
                Text(presentation.summary)
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(2)
            }
            .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)

            HStack(spacing: FachuanSpacing.xs) {
                Button {
                    onDeny()
                } label: {
                    Text("拒绝")
                        .font(FachuanType.meta.weight(.medium))
                        .foregroundStyle(FachuanColor.foreground)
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
                .accessibilityLabel("拒绝本地工具执行")
                .accessibilityIdentifier("bot.deviceTool.deny")

                Button {
                    allowTapped()
                } label: {
                    Text("允许执行一次")
                        .font(FachuanType.meta.weight(.semibold))
                        .foregroundStyle(FachuanColor.primaryForeground)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 5)
                        .background(
                            FachuanColor.primary,
                            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                        )
                        .opacity(presentation.canAllow ? 1 : 0.45)
                }
                .buttonStyle(.plain)
                .disabled(!presentation.canAllow)
                .accessibilityLabel("允许执行一次本地工具")
                .accessibilityIdentifier("bot.deviceTool.allow")
            }
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, 10)
        .fachuanFloatingCard(
            cornerRadius: FachuanRadius.panel,
            accentBorder: FachuanColor.statusPurple.opacity(0.45)
        )
        .accessibilityElement(children: .contain)
        .accessibilityIdentifier("bot.deviceTool.approvalBar")
    }

    private func allowTapped() {
        switch DeviceToolApprovalPolicy.resolvedDecision(.allowOnce, isPrivacyLocked: presentation.isPrivacyLocked) {
        case .allowOnce: onAllow()
        case .deny: onDeny()
        }
    }
}
