// 跨设备同步横幅：只吃 `CrossDeviceBannerModel` 值，不读全局状态、不接触业务 ID
// 或正文。补查与关闭动作全部由调用方传入，视图本身不发请求、不展示敏感数据。
import SwiftUI
import FachuanKit

public struct CrossDeviceBannerView: View {
    public let model: CrossDeviceBannerModel
    public let onRecheck: (() -> Void)?
    public let onDismiss: (() -> Void)?

    public init(
        model: CrossDeviceBannerModel,
        onRecheck: (() -> Void)? = nil,
        onDismiss: (() -> Void)? = nil
    ) {
        self.model = model
        self.onRecheck = onRecheck
        self.onDismiss = onDismiss
    }

    public var body: some View {
        if model.isVisible {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
                    Image(systemName: iconName)
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(foregroundColor)
                    Text(model.statusText)
                        .font(FachuanType.small)
                        .foregroundStyle(foregroundColor)
                        .lineLimit(2)
                    Spacer(minLength: 0)
                    if model.showsRecheckAction, let onRecheck {
                        Button("立即补查", action: onRecheck)
                            .font(FachuanType.meta)
                            .buttonStyle(.plain)
                            .foregroundStyle(FachuanColor.statusBlueFg)
                            .accessibilityHint("重新拉取服务端权威状态并补查")
                    }
                    if model.showsDismissAction, let onDismiss {
                        Button("知道了", action: onDismiss)
                            .font(FachuanType.meta)
                            .buttonStyle(.plain)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                }
                if let detail = model.detailText, !detail.isEmpty {
                    Text(detail)
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if !model.notices.isEmpty {
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(Array(model.notices.enumerated()), id: \.offset) { _, notice in
                            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
                                Circle()
                                    .fill(color(for: notice.tone))
                                    .frame(width: 4, height: 4)
                                Text(notice.message)
                                    .font(FachuanType.micro)
                                    .foregroundStyle(FachuanColor.mutedForeground)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                    }
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, 6)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(backgroundColor, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.card)
                    .stroke(borderColor, lineWidth: 1)
            )
            .accessibilityElement(children: .contain)
            .accessibilityLabel(model.accessibilityLabel)
        }
    }

    private var iconName: String {
        switch model.tone {
        case .success: return "checkmark.circle"
        case .warning: return "exclamationmark.triangle"
        case .info: return "arrow.triangle.2.circlepath"
        case .neutral: return "circle"
        }
    }

    private var foregroundColor: Color {
        switch model.tone {
        case .success: return FachuanColor.statusGreenFg
        case .warning: return FachuanColor.statusYellowFg
        case .info: return FachuanColor.statusBlueFg
        case .neutral: return FachuanColor.foreground
        }
    }

    private var backgroundColor: Color {
        switch model.tone {
        case .success: return FachuanColor.statusGreenBg
        case .warning: return FachuanColor.statusYellowBg
        case .info: return FachuanColor.statusBlueBg
        case .neutral: return FachuanColor.muted
        }
    }

    private var borderColor: Color {
        switch model.tone {
        case .success: return FachuanColor.statusGreen.opacity(0.35)
        case .warning: return FachuanColor.statusYellow.opacity(0.35)
        case .info: return FachuanColor.statusBlue.opacity(0.35)
        case .neutral: return FachuanColor.border
        }
    }

    private func color(for tone: CrossDeviceBannerTone) -> Color {
        switch tone {
        case .success: return FachuanColor.statusGreen
        case .warning: return FachuanColor.statusYellow
        case .info: return FachuanColor.statusBlue
        case .neutral: return FachuanColor.mutedForeground
        }
    }
}

#Preview("Cross-device banner") {
    let state = CrossDeviceState(
        deviceID: "device-preview",
        accountID: "account-preview",
        pendingLocalOps: [
            CrossDevicePendingOp(
                id: "op-preview",
                entity: .approval(sessionID: "session-preview", approvalID: "approval-preview"),
                action: .approve
            )
        ]
    )
    let model = CrossDeviceBannerModel.make(
        state: state,
        notices: [CrossDeviceNotice(kind: .peerHandled)],
        isOffline: true,
        push: .unavailable
    )
    CrossDeviceBannerView(model: model, onRecheck: {}, onDismiss: {})
        .padding()
        .frame(width: 420)
        .background(FachuanColor.background)
}
