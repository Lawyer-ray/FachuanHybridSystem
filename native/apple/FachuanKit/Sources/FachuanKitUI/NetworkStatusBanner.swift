// 网络/可达性单一横幅：只吃 `NetworkStatusModel` 值，不读全局状态、不接触业务 ID/正文。
// 只提供只读「重新核对」与「知道了」；视图本身不发请求、不展示敏感数据，也不自动重发消息。
import SwiftUI
import FachuanKit

public struct NetworkStatusBanner: View {
    public let model: NetworkStatusModel
    public let onRecheck: (() -> Void)?
    public let onDismiss: (() -> Void)?

    public init(
        model: NetworkStatusModel,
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
                        .accessibilityHidden(true)
                    Text(model.title)
                        .font(FachuanType.small)
                        .foregroundStyle(foregroundColor)
                        .lineLimit(2)
                    Spacer(minLength: 0)
                    if model.showsRecheckAction, let onRecheck {
                        Button("重新核对", action: onRecheck)
                            .font(FachuanType.meta)
                            .buttonStyle(.plain)
                            .foregroundStyle(FachuanColor.statusBlueFg)
                            .accessibilityLabel("重新核对网络与会话状态")
                            .accessibilityHint("只重新拉取状态，不会自动重发消息")
                    }
                    if model.showsDismissAction, let onDismiss {
                        Button("知道了", action: onDismiss)
                            .font(FachuanType.meta)
                            .buttonStyle(.plain)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityLabel("收起网络提示")
                    }
                }
                if let detail = model.detail, !detail.isEmpty {
                    Text(detail)
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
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
            .accessibilityIdentifier("bot.network.banner")
            .accessibilityLabel(model.accessibilityLabel)
        }
    }

    private var iconName: String {
        switch model.kind {
        case .offline: return "wifi.slash"
        case .serverUnreachable: return "exclamationmark.icloud"
        case .cachedOnly: return "internaldrive.fill"
        case .taskSyncStale: return "arrow.triangle.2.circlepath"
        case .recovered: return "checkmark.circle"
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
}

#if DEBUG
#Preview("网络横幅 · 没网有缓存") {
    NetworkStatusBanner(
        model: NetworkStatusModel(
            kind: .offline, tone: .warning, title: "当前离线",
            detail: "正在显示本地加密只读缓存；恢复后只同步内容，不会自动重发消息",
            showsRecheckAction: true, showsDismissAction: true, isVisible: true
        ),
        onRecheck: {}, onDismiss: {}
    )
    .padding()
    .frame(width: 780)
}

#Preview("网络横幅 · 服务器不可达") {
    NetworkStatusBanner(
        model: NetworkStatusModel(
            kind: .serverUnreachable, tone: .warning, title: "服务器暂时无法连接",
            detail: "设备网络正常，但服务未响应；请检查网络/VPN 或稍后重试",
            showsRecheckAction: true, showsDismissAction: true, isVisible: true
        ),
        onRecheck: {}, onDismiss: {}
    )
    .padding()
    .frame(width: 780)
}

#Preview("网络横幅 · 仅缓存") {
    NetworkStatusBanner(
        model: NetworkStatusModel(
            kind: .cachedOnly, tone: .info, title: "正在显示本地加密只读缓存",
            detail: "联网后自动同步最新内容；不会自动重发消息",
            showsRecheckAction: false, showsDismissAction: true, isVisible: true
        ),
        onRecheck: nil, onDismiss: {}
    )
    .padding()
    .frame(width: 780)
}

#Preview("网络横幅 · 已恢复") {
    NetworkStatusBanner(
        model: NetworkStatusModel(
            kind: .recovered, tone: .success, title: "网络已恢复",
            detail: "未自动重发；请先核对会话，再决定是否重试",
            showsRecheckAction: true, showsDismissAction: false, isVisible: true
        ),
        onRecheck: {}, onDismiss: nil
    )
    .padding()
    .frame(width: 780)
}
#endif
