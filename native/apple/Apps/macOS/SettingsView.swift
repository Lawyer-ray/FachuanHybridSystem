import SwiftUI

/// macOS 设置窗口内容（主会话在 `FachuanApp` 的 `Settings` 场景里挂它）。
///
/// 直接绑 `SettingsStore` 的三个 `@Published`：改一下写一次 `UserDefaults`。
/// 外观要落到 `NSApp.appearance`，由 `AppModel.applyAppearance()` 负责。
struct SettingsView: View {
    @ObservedObject var settings: SettingsStore
    let onNotificationsChanged: ((Bool) -> Void)?

    var body: some View {
        Form {
            Section("连接") {
                TextField("API 地址", text: $settings.apiBaseURL)
                TextField("Web 地址", text: $settings.webURL)
                Text("修改连接地址后，重新启动应用生效。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Section("外观") {
                Picker("外观", selection: $settings.appearance) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                .pickerStyle(.segmented)
            }
            Section("通知与隐私") {
                Toggle("任务完成时发送系统通知", isOn: $settings.notificationsEnabled)
                    .onChange(of: settings.notificationsEnabled) { _, enabled in
                        onNotificationsChanged?(enabled)
                    }
                Toggle("切出窗口时自动遮挡内容", isOn: $settings.lockOnInactive)
                Text("关闭后便于双屏对照 Word / PDF；系统锁屏时仍会自动遮挡。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Section("文书工作区") {
                Toggle("允许候选稿经确认后写回原 DOCX", isOn: $settings.docWriteBackEnabled)
                Text("默认关闭。开启后仍须通过文件锚、base_mtime 乐观锁与冲突检查，并逐次人工确认。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .frame(minWidth: 420)
    }
}
