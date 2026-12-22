#if os(macOS)
import AppKit
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

/// macOS 原生设置窗口（Swift 6 Observation）：覆盖连接、外观、隐私与生物识别、全局热键、离线缓存、写回门禁、更新检查与诊断导出。
struct SettingsView: View {
    @Bindable var settings: SettingsStore
    let model: AppModel

    @State private var cacheCleared = false
    @State private var updateStatusText: String?
    @State private var isCheckingUpdate = false
    @State private var diagnosticNotice: String?

    var body: some View {
        Form {
            Section("连接") {
                TextField("API 地址", text: $settings.apiBaseURL)
                TextField("Web 地址", text: $settings.webURL)
                Text("修改连接地址后，重新启动应用生效。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Section("外观与桌面效率") {
                Picker("外观", selection: $settings.appearance) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                .pickerStyle(.segmented)

                Toggle("启用全局热键 ⌥Space 唤出悬浮速问窗", isOn: $settings.globalHotKeyEnabled)
                Text("在 Word、PDF 阅读器或微信之上按 Option + Space 即可快速提问或粘贴条款。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Section("通知与隐私安全") {
                Toggle("任务完成时发送系统通知", isOn: $settings.notificationsEnabled)
                    .onChange(of: settings.notificationsEnabled) { _, enabled in
                        model.notificationsSettingChanged(enabled)
                    }
                Toggle("切出窗口时自动遮挡内容", isOn: $settings.lockOnInactive)
                Text("关闭后便于双屏对照 Word / PDF；系统锁屏时仍会自动遮挡。")
                    .font(.caption)
                    .foregroundStyle(.secondary)

                Toggle("启用 Touch ID / 系统口令解锁", isOn: $settings.biometricLockEnabled)
                if settings.biometricLockEnabled {
                    Picker("锁屏/切后台锁定超时", selection: $settings.biometricLockTimeoutMinutes) {
                        Text("立即锁定").tag(0)
                        Text("1 分钟").tag(1)
                        Text("5 分钟").tag(5)
                        Text("15 分钟").tag(15)
                    }
                }

                Toggle("允许 Spotlight 索引会话标题", isOn: $settings.spotlightIndexingEnabled)
                    .onChange(of: settings.spotlightIndexingEnabled) { _, enabled in
                        model.spotlightSettingChanged(enabled)
                    }
                Text("仅索引标题，绝不含正文；关闭或退登时立即清空。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Section("本地加密离线缓存") {
                Toggle("启用本地加密 SQLite 只读缓存", isOn: $settings.offlineCacheEnabled)
                HStack {
                    Button("清除本地加密缓存", role: .destructive) {
                        Task {
                            await model.clearOfflineCache()
                            cacheCleared = true
                        }
                    }
                    if cacheCleared {
                        Text("已清除")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }

            Section("文书工作区") {
                Toggle("允许候选稿经确认后写回原 DOCX", isOn: $settings.docWriteBackEnabled)
                Text("默认关闭。开启后仍须通过文件锚、base_mtime 乐观锁与冲突检查，并逐次人工确认。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Section("版本与脱敏诊断") {
                Toggle("自动检查更新", isOn: $settings.autoCheckUpdates)
                HStack {
                    Button("检查新版本") {
                        Task { await checkUpdates() }
                    }
                    .disabled(isCheckingUpdate)
                    if isCheckingUpdate {
                        ProgressView().controlSize(.small)
                    } else if let updateStatusText {
                        Text(updateStatusText)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                HStack {
                    Button("导出脱敏诊断包…") {
                        exportDiagnosticJSON()
                    }
                    if let diagnosticNotice {
                        Text(diagnosticNotice)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
        }
        .formStyle(.grouped)
        .frame(minWidth: 480, minHeight: 520)
    }

    private func checkUpdates() async {
        isCheckingUpdate = true
        defer { isCheckingUpdate = false }
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0"
        updateStatusText = await model.checkForUpdates(currentVersion: version)
    }

    private func exportDiagnosticJSON() {
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0"
        guard let data = try? DiagnosticLogStore.shared.exportJSON(appVersion: version) else {
            diagnosticNotice = "生成诊断包失败"
            return
        }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.json]
        panel.nameFieldStringValue = "fachuan-diagnostics.json"
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try data.write(to: url, options: .atomic)
                diagnosticNotice = "已导出脱敏诊断包"
            } catch {
                diagnosticNotice = "写入失败：\(error.localizedDescription)"
            }
        }
    }
}
#endif
