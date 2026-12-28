#if os(macOS)
import SwiftUI
import FachuanKit
import FachuanKitUI

// MARK: - Editorial Settings Primitives (纯净发丝线排版，零灰框表单感)

struct SettingsGroup<Content: View>: View {
    let title: String
    @ViewBuilder let content: () -> Content

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title)
                .fachuanFont(.body, weight: .semibold)
                .foregroundStyle(FachuanColor.foreground)
                .padding(.bottom, 10)

            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)

            content()
        }
    }
}

/// 设置页行尾控件统一对齐口径：所有 menu Picker 的固定宽列与 Toggle / Button 的右缘齐平。
enum SettingsLayout {
    /// 行尾控件标准列宽（160–180 之间的统一值）。
    static let trailingControlWidth: CGFloat = 168
    /// 行尾统一对齐方式：整理 menu Picker 在固定宽 frame 内居中绘制导致右缘缩进。
    static let trailingAlignment: Alignment = .trailing
}

struct SettingsRow<Trailing: View>: View {
    let title: String
    var description: String? = nil
    var showsDivider: Bool = true
    @ViewBuilder let trailing: () -> Trailing

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .center, spacing: 24) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(title)
                        .fachuanFont(.body, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                    if let description, !description.isEmpty {
                        Text(description)
                            .fachuanFont(.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                Spacer(minLength: 16)
                trailing()
                    .frame(minWidth: 0, alignment: SettingsLayout.trailingAlignment)
            }
            .padding(.vertical, 14)

            if showsDivider {
                Rectangle()
                    .fill(FachuanColor.borderLight)
                    .frame(height: 0.75)
            }
        }
    }
}

struct SettingsDangerButton: View {
    let title: String
    var disabled: Bool = false
    let action: () -> Void

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var isHovered = false

    var body: some View {
        Button(action: action) {
            Text(title)
                .fachuanFont(.small, weight: .medium)
                .foregroundStyle(FachuanColor.statusRedFg)
                .padding(.horizontal, 12)
                .padding(.vertical, 6)
                .background(
                    FachuanColor.statusRedBg.opacity(isHovered ? 1.0 : 0.85),
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                )
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                        .strokeBorder(FachuanColor.statusRed.opacity(isHovered ? 0.35 : 0.18), lineWidth: 0.75)
                )
        }
        .buttonStyle(.plain)
        .disabled(disabled)
        .opacity(disabled ? 0.5 : 1)
        .onHover { isHovered = $0 }
        .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isHovered)
    }
}

/// 设置页权限行：状态图标 + 名称/用途 + 状态文字 + 行尾动作。
struct PermissionStatusRow<Trailing: View>: View {
    let title: String
    let detail: String
    let state: SettingsPermissionState
    let showsDivider: Bool
    let trailing: () -> Trailing

    init(
        title: String,
        detail: String,
        state: SettingsPermissionState,
        showsDivider: Bool = true,
        @ViewBuilder trailing: @escaping () -> Trailing
    ) {
        self.title = title
        self.detail = detail
        self.state = state
        self.showsDivider = showsDivider
        self.trailing = trailing
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack(alignment: .center, spacing: 14) {
                Image(systemName: state.symbolName)
                    .font(.system(size: 15))
                    .foregroundStyle(state.tint)
                    .frame(width: 20)
                    .accessibilityHidden(true)

                VStack(alignment: .leading, spacing: 3) {
                    Text(title)
                        .fachuanFont(.body, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                    Text(detail)
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .fixedSize(horizontal: false, vertical: true)
                }

                Spacer(minLength: 12)

                Text(state.label)
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(state.tint)

                trailing()
            }
            .padding(.vertical, 14)

            if showsDivider {
                Rectangle()
                    .fill(FachuanColor.borderLight)
                    .frame(height: 0.75)
            }
        }
    }
}

extension SettingsPermissionState {
    var symbolName: String {
        switch self {
        case .allowed, .enabled: return "checkmark.circle.fill"
        case .notDetermined: return "questionmark.circle.fill"
        case .denied, .restricted, .failed: return "xmark.circle.fill"
        case .disabled: return "minus.circle.fill"
        }
    }

    var tint: Color {
        switch self {
        case .allowed, .enabled: return FachuanColor.statusGreenFg
        case .notDetermined: return FachuanColor.statusYellowFg
        case .denied, .restricted, .failed: return FachuanColor.statusRedFg
        case .disabled: return FachuanColor.mutedForeground
        }
    }
}
#endif
