#if os(iOS)
import SwiftUI
import FachuanKit
import FachuanKitUI

/// iOS 原生设置面板（补齐 iOS 端缺失的设置入口：连接、外观、Face ID 锁、离线缓存、写回门禁、更新检查与脱敏诊断导出）。
struct iOSSettingsView: View {
    @Bindable var settings: SettingsStore
    let model: AppModel
    @Environment(\.dismiss) private var dismiss

    @State private var cacheCleared = false
    @State private var updateStatusText: String?
    @State private var isCheckingUpdate = false
    @State private var diagnosticExportURL: URL?
    @State private var diagnosticNotice: String?
    @State private var showOpenSourceLicenses = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("API 地址", text: $settings.apiBaseURLDraft)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    if let issue = settings.apiBaseURLIssue {
                        Label("API 地址无效：\(issue.message)", systemImage: "exclamationmark.triangle.fill")
                            .font(.caption)
                            .foregroundStyle(.red)
                        if let effective = settings.effectiveAPIBaseURLString {
                            Text("当前仍在使用上一次有效地址：\(effective)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Button("改用当前生效地址") { settings.revertAPIBaseURLDraft() }
                        } else {
                            Text("当前没有生效地址：应用已停止联网，修正为有效地址并重新启动后才能连接服务器。")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Button("恢复默认地址") { settings.useDefaultAPIBaseURLDraft() }
                        }
                    }
                    TextField("Web 地址", text: $settings.webURL)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    if let issue = settings.webURLIssue {
                        Label("Web 地址无效：\(issue.message)", systemImage: "exclamationmark.triangle.fill")
                            .font(.caption)
                            .foregroundStyle(.red)
                        if let effective = settings.effectiveWebURLString {
                            Text("当前仍在使用上一次有效地址：\(effective)")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Button("改用当前生效地址") { settings.revertWebURLDraft() }
                        } else {
                            Text("当前没有生效地址：Web 标签页已停止加载（不向该地址注入登录态）。修正并重启后生效。")
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            Button("恢复默认地址") { settings.useDefaultWebURLDraft() }
                        }
                    }
                } header: {
                    Text("服务器连接")
                } footer: {
                    Text("只允许 https 或本机回环 http（127.0.0.1 / localhost / ::1）。修改连接地址后，重新启动应用生效。不同地址的登录凭据与加密缓存相互隔离。")
                }

                Section("外观") {
                    Picker("主题外观", selection: $settings.appearance) {
                        Text("跟随系统").tag("system")
                        Text("浅色").tag("light")
                        Text("深色").tag("dark")
                    }
                    .pickerStyle(.segmented)
                }

                Section {
                    Toggle("任务完成与审批通知", isOn: $settings.notificationsEnabled)
                        .onChange(of: settings.notificationsEnabled) { _, enabled in
                            model.notificationsSettingChanged(enabled)
                        }
                    Toggle("切入后台时自动遮挡画面", isOn: $settings.lockOnInactive)
                    Toggle("启用 Face ID / Touch ID 解锁", isOn: $settings.biometricLockEnabled)
                    if settings.biometricLockEnabled {
                        Picker("后台锁定超时", selection: $settings.biometricLockTimeoutMinutes) {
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
                } header: {
                    Text("通知与隐私安全")
                } footer: {
                    Text("Spotlight 索引仅包含标题、不含对话正文，退登时自动清空。")
                }

                Section {
                    Toggle("启用本地加密离线缓存", isOn: $settings.offlineCacheEnabled)
                    Button(role: .destructive) {
                        Task {
                            await model.clearOfflineCache()
                            cacheCleared = true
                        }
                    } label: {
                        HStack {
                            Text("清除本地加密缓存")
                            Spacer()
                            if cacheCleared {
                                Text("已清除").font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                } header: {
                    Text("离线与缓存")
                } footer: {
                    Text("使用每账号独立 AES-256-GCM 密钥在本地加密存储最近会话与历史页，方便高铁与法庭弱网离线查阅。")
                }

                Section {
                    Toggle("允许候选稿经确认后写回原 DOCX", isOn: $settings.docWriteBackEnabled)
                } header: {
                    Text("文书工作区")
                } footer: {
                    Text("默认关闭。开启后仍须通过文件锚、base_mtime 乐观锁与冲突检查，并逐次人工确认。")
                }

                Section("诊断与版本") {
                    Toggle("启动时自动检查更新", isOn: $settings.autoCheckUpdates)
                    Button {
                        Task { await checkUpdates() }
                    } label: {
                        HStack {
                            Text("检查新版本")
                            Spacer()
                            if isCheckingUpdate {
                                ProgressView()
                            } else if let updateStatusText {
                                Text(updateStatusText).font(.caption).foregroundStyle(.secondary)
                            }
                        }
                    }
                    .disabled(isCheckingUpdate)

                    if let url = diagnosticExportURL {
                        ShareLink(item: url) {
                            Label("分享脱敏诊断包（JSON）", systemImage: "square.and.arrow.up")
                        }
                    } else {
                        Button("生成脱敏诊断包") {
                            prepareDiagnosticBundle()
                        }
                    }
                    if let diagnosticNotice {
                        Text(diagnosticNotice)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }

                    Button("开源许可") {
                        showOpenSourceLicenses = true
                    }
                    .accessibilityIdentifier("settings.openSourceLicenses")
                }
            }
            .sheet(isPresented: $showOpenSourceLicenses) {
                OpenSourceLicensesView()
            }
            .navigationTitle("设置")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("完成") { dismiss() }
                }
            }
        }
    }

    private func checkUpdates() async {
        isCheckingUpdate = true
        defer { isCheckingUpdate = false }
        let version = AppVersionInfo.current.shortVersion
        let result = await model.checkForUpdates(currentVersion: version)
        // AUDIT P3-1：手动检查同样记录尝试时间（失败也记录），与自动检查共用 24h 节流口径。
        settings.lastUpdateCheckAt = Date()
        updateStatusText = result.summaryText
    }

    private func prepareDiagnosticBundle() {
        let version = AppVersionInfo.current.diagnosticVersion
        let data: Data
        do {
            data = try DiagnosticLogStore.shared.exportJSON(appVersion: version)
        } catch DiagnosticExportError.unsafeContent {
            diagnosticNotice = "诊断包含敏感内容，已阻止导出"
            return
        } catch {
            diagnosticNotice = "生成诊断包失败"
            return
        }
        let url = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-diagnostics-\(Int(Date().timeIntervalSince1970)).json")
        do {
            try data.write(to: url, options: .atomic)
            diagnosticExportURL = url
            diagnosticNotice = nil
        } catch {
            diagnosticNotice = "写入失败"
        }
    }
}
#endif
