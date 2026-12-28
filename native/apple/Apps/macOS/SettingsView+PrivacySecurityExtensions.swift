// MAC-31 / MAC-15：设置页「通知与隐私」扩展分组——端侧假名化总开关 + 本机只读参考目录授权。
#if os(macOS)
import AppKit
import SwiftUI
import FachuanKit
import FachuanKitUI

extension SettingsView {
    @ViewBuilder
    var privacySecurityExtensionsContent: some View {
        PseudonymAndDeviceToolsSettingsGroup()
    }
}

@MainActor
private struct PseudonymAndDeviceToolsSettingsGroup: View {
    @AppStorage(PseudonymFeatureFlag.userDefaultsKey) private var pseudonymEnabled = false
    @State private var authorizedFolderName: String = DeviceToolAuthorization.displayName() ?? ""
    @State private var authorizationStatusNote: String?

    var body: some View {
        SettingsGroup(title: "端侧假名化与本地只读工具") {
            SettingsRow(
                title: "对话出站前启用端侧假名化保护",
                description: "默认关闭。开启后在发送前把当事方姓名、身份证号、手机号、统一社会信用代码与金额替换为会话内占位符，收到流式回复时自动在本地实时还原；锁屏或退登自动销毁映射表。"
            ) {
                Toggle("对话出站前启用端侧假名化保护", isOn: $pseudonymEnabled)
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .accessibilityIdentifier("settings.pseudonymEnabled")
                    .onChange(of: pseudonymEnabled) { _, enabled in
                        if !enabled {
                            PseudonymSessionCoordinator.shared.clearAllSensitiveState()
                        }
                    }
            }

            SettingsRow(
                title: "本地只读参考目录授权（Local MCP）",
                description: folderDescription,
                showsDivider: false
            ) {
                HStack(spacing: 8) {
                    if !authorizedFolderName.isEmpty {
                        Button("撤销授权") {
                            DeviceToolAuthorization.clear()
                            DeviceToolApprovalCenter.shared.denyAllPending()
                            authorizedFolderName = ""
                            authorizationStatusNote = "已撤销本机参考目录授权"
                        }
                        .controlSize(.small)
                        .accessibilityLabel("撤销本地只读参考目录授权")
                    }
                    Button(authorizedFolderName.isEmpty ? "选择目录…" : "更换目录…") {
                        pickAuthorizedFolder()
                    }
                    .controlSize(.small)
                    .accessibilityIdentifier("settings.deviceToolScopePicker")
                }
            }
        }
    }

    private var folderDescription: String {
        if let authorizationStatusNote, !authorizationStatusNote.isEmpty {
            return authorizationStatusNote
        }
        if !authorizedFolderName.isEmpty {
            return "已授权只读目录：\(authorizedFolderName)。模型请求读取或检索该目录内文件时，每次仍须你点击确认；不会访问授权目录以外的任何文件。"
        }
        return "默认未授权（fail-closed）。选择本机范本或参考资料目录后，模型仅在经你逐次确认时以只读方式检索该目录。"
    }

    private func pickAuthorizedFolder() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = false
        panel.prompt = "授权只读访问"
        panel.message = "仅授权法穿在经你逐次确认后以只读方式检索该目录内的参考文件。"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        if DeviceToolAuthorization.saveScope(url, displayName: url.lastPathComponent) {
            authorizedFolderName = url.lastPathComponent
            authorizationStatusNote = nil
        } else {
            authorizationStatusNote = "无法保存该目录的访问书签，请重新选择"
        }
    }
}
#endif
