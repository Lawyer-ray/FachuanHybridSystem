#if os(macOS)
import AppKit
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
import FachuanKitUI

extension SettingsView {
    // MARK: - 5. 系统权限

    @ViewBuilder
    var permissionsContent: some View {
        SettingsGroup(title: "macOS 权限状态") {
            PermissionStatusRow(
                title: "系统通知",
                detail: permissions.notificationNotice ?? "任务完成提醒；需在系统设置中允许法穿发送通知。",
                state: permissions.notification,
                showsDivider: true
            ) {
                switch permissions.notification {
                case .notDetermined:
                    HStack(spacing: 6) {
                        Button("请求授权") {
                            Task {
                                await permissions.requestNotification()
                            }
                        }
                        .controlSize(.small)
                        if permissions.notificationNotice != nil {
                            Button("打开系统设置") {
                                SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.notifications)
                            }
                            .controlSize(.small)
                        }
                    }
                case .allowed, .enabled:
                    EmptyView()
                default:
                    Button("打开系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.notifications)
                    }
                    .controlSize(.small)
                }
            }

            PermissionStatusRow(
                title: "全局热键",
                detail: hotKeyDetail,
                state: hotKeyState,
                showsDivider: true
            ) {
                if hotKeyState == .failed {
                    Button("重试注册") { GlobalHotKeyManager.shared.retryRegistration() }
                        .controlSize(.small)
                    Button("系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.keyboard)
                    }
                    .controlSize(.small)
                }
            }

            PermissionStatusRow(
                title: "麦克风",
                detail: "语音听写需要采集麦克风音频；优先端侧离线识别。",
                state: permissions.microphone,
                showsDivider: true
            ) {
                switch permissions.microphone {
                case .notDetermined:
                    Button("请求授权") {
                        Task { await permissions.requestMicrophone() }
                    }
                    .controlSize(.small)
                case .denied, .restricted:
                    Button("打开系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.microphone)
                    }
                    .controlSize(.small)
                default:
                    EmptyView()
                }
            }

            PermissionStatusRow(
                title: "语音听写",
                detail: "听写需同时允许语音识别与麦克风；被拒绝后只能到系统设置重新允许。",
                state: permissions.speech,
                showsDivider: true
            ) {
                switch permissions.speech {
                case .notDetermined:
                    Button("请求授权") {
                        Task { await permissions.requestSpeech() }
                    }
                    .controlSize(.small)
                case .denied, .restricted:
                    Button("打开系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.speech)
                    }
                    .controlSize(.small)
                default:
                    EmptyView()
                }
            }

            PermissionStatusRow(
                title: "系统日历",
                detail: "将案件法定期限与开庭日程同步到系统日历「法穿·审限」。",
                state: permissions.calendars,
                showsDivider: true
            ) {
                switch permissions.calendars {
                case .notDetermined:
                    Button("请求授权") { Task { await permissions.requestCalendars() } }
                        .controlSize(.small)
                case .denied, .restricted:
                    Button("打开系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.calendars)
                    }
                    .controlSize(.small)
                default:
                    EmptyView()
                }
            }

            PermissionStatusRow(
                title: "提醒事项",
                detail: "在审限到期前创建可勾选的系统提醒事项清单。",
                state: permissions.reminders,
                showsDivider: true
            ) {
                switch permissions.reminders {
                case .notDetermined:
                    Button("请求授权") { Task { await permissions.requestReminders() } }
                        .controlSize(.small)
                case .denied, .restricted:
                    Button("打开系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.reminders)
                    }
                    .controlSize(.small)
                default:
                    EmptyView()
                }
            }

            PermissionStatusRow(
                title: "访达云盘扩展",
                detail: FileProviderMountCoordinator.shared.lastErrorMessage
                    ?? (FileProviderMountCoordinator.shared.isMounted
                        ? "「法穿案卷」已挂载到访达侧边栏「位置」。"
                        : "在「桌面与文书」开启访达云盘开关后按需挂载。"),
                state: FileProviderMountCoordinator.shared.lastErrorMessage != nil
                    ? .failed
                    : (FileProviderMountCoordinator.shared.isMounted ? .enabled : .disabled),
                showsDivider: true
            ) {
                if settings.fileProviderEnabled && !FileProviderMountCoordinator.shared.isMounted {
                    Button("重试挂载") {
                        FileProviderMountCoordinator.shared.sync(
                            enabled: settings.fileProviderEnabled,
                            isSignedIn: model.user != nil,
                            apiBaseURL: settings.apiBaseURLValue
                        )
                    }
                    .controlSize(.small)
                }
            }

            PermissionStatusRow(
                title: "Safari 网页摘录扩展",
                detail: "在 Safari 浏览法条/判例页面时一键摘录到法穿（需在 Safari 扩展设置中勾选启用）。",
                state: permissions.safariExtension,
                showsDivider: false
            ) {
                if !permissions.safariExtension.isGranted {
                    Button("打开 Safari 扩展") {
                        SettingsSystemSettingsLink.openSafariExtensionPreferences()
                    }
                    .controlSize(.small)
                }
            }
        }

        Text("打开设置页与回到前台时会自动刷新状态；已被拒绝的权限系统不会再次弹窗，请在系统设置中重新开启。")
            .fachuanFont(.small)
            .foregroundStyle(FachuanColor.mutedForeground)
    }

    // MARK: - 7. 数据与诊断

    @ViewBuilder
    var dataContent: some View {
        SettingsGroup(title: "本地加密离线缓存") {
            SettingsRow(
                title: "启用本地加密 SQLite 只读缓存",
                description: "弱网或离线时可快速回看最近打开过的会话内容。"
            ) {
                Toggle("启用本地加密 SQLite 只读缓存", isOn: $settings.offlineCacheEnabled)
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .onChange(of: settings.offlineCacheEnabled) { _, _ in
                        resetCacheCleared()
                    }
            }

            SettingsRow(
                title: "清除本地加密缓存",
                description: "只删除本机离线副本，不影响服务器上的会话与正在起草的文书。",
                showsDivider: false
            ) {
                HStack(spacing: 10) {
                    if isClearingCache {
                        ProgressView().controlSize(.small)
                    } else if cacheCleared {
                        Text("已清除")
                            .fachuanFont(.small)
                            .foregroundStyle(FachuanColor.statusGreenFg)
                            .accessibilityLabel("本地缓存已清除")
                    }
                    SettingsDangerButton(title: "清除缓存", disabled: isClearingCache) {
                        showClearCacheConfirm = true
                    }
                    .alert("清除本地加密缓存？", isPresented: $showClearCacheConfirm) {
                        Button("取消", role: .cancel) {}
                        Button("清除缓存", role: .destructive) {
                            Task { await clearOfflineCache() }
                        }
                    } message: {
                        Text("只删除本机离线副本，不影响服务器上的会话与正在起草的文书；清除后需联网重新加载。")
                    }
                }
            }
        }

        SettingsGroup(title: "数据与诊断") {
            SettingsRow(
                title: "匿名发送崩溃与卡顿性能统计",
                description: "默认关闭。仅上报版本号、构建号、系统版本、架构、卡顿时长与白名单模块偏移帧，不含案件、聊天内容、异常 message、环境变量或文件路径。"
            ) {
                Toggle("匿名发送崩溃与卡顿性能统计", isOn: Binding(
                    get: { MetricKitObserver.shared.isTelemetryUploadEnabled },
                    set: { MetricKitObserver.shared.setTelemetryUploadEnabled($0) }
                ))
                .labelsHidden()
                .toggleStyle(.switch)
                .accessibilityIdentifier("settings.metrickitUpload")
            }

            TelemetryPreviewRow()
        }

        SettingsGroup(title: "备份与脱敏诊断") {
            SettingsRow(
                title: "导出脱敏诊断包",
                description: diagnosticNotice ?? "导出已脱敏的运行诊断日志，用于排查异常，不含案件正文或凭据。"
            ) {
                Button("导出诊断包…") {
                    exportDiagnosticJSON()
                }
                .controlSize(.small)
            }

            SettingsRow(
                title: "导出设置",
                description: settingsNotice ?? "只导出 \(SettingsStore.PortableKey.allCases.count) 项非敏感外观与行为开关；连接地址、凭据与本地缓存均不会写入文件。"
            ) {
                Button("导出设置…") {
                    exportPortableSettings()
                }
                .controlSize(.small)
            }

            SettingsRow(
                title: "恢复默认设置",
                description: "将全部设备偏好与自定义快捷键恢复为默认值；不会退出登录，也不会删除本地加密缓存与草稿。",
                showsDivider: false
            ) {
                SettingsDangerButton(title: "恢复默认…") {
                    showResetConfirmation = true
                }
                .alert("恢复默认设置？", isPresented: $showResetConfirmation) {
                    Button("恢复默认设置", role: .destructive) { resetSettings() }
                    Button("取消", role: .cancel) {}
                } message: {
                    Text("外观跟随系统、切出自动遮挡关闭、写回原 DOCX 关闭、Touch ID 解锁关闭、Spotlight 索引关闭、通知开启、全局热键开启、离线缓存开启、自动更新开启、退出窗口恢复跟随系统、界面字号恢复默认、菜单栏恢复海拉鲁蓝且休憩剧场开启 15 秒（清除记住的后四位与视频书签）；连接地址恢复默认，重启后生效（环境变量覆盖的地址重启后仍会优先）。不会退出登录，也不会删除本地加密缓存与草稿。若通知此前关闭，恢复默认后可能再次请求系统通知授权。")
                }
            }
        }
    }

    // MARK: - Actions

    func clearOfflineCache() async {
        guard !isClearingCache else { return }
        isClearingCache = true
        defer { isClearingCache = false }
        await model.clearOfflineCache()
        cacheCleared = true
        cacheResetTask?.cancel()
        cacheResetTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(4))
            guard !Task.isCancelled else { return }
            cacheCleared = false
        }
    }

    func resetCacheCleared() {
        cacheResetTask?.cancel()
        cacheResetTask = nil
        cacheCleared = false
    }

    private func exportPortableSettings() {
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0"
        guard let data = try? settings.exportPortableSettings(appVersion: version, platform: "macOS") else {
            settingsNotice = "生成设置文件失败"
            return
        }
        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy-MM-dd"
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.json]
        panel.nameFieldStringValue = "fachuan-settings-\(formatter.string(from: Date())).json"
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try data.write(to: url, options: .atomic)
                settingsNotice = "已导出设置"
            } catch {
                settingsNotice = "写入失败：\(error.localizedDescription)"
            }
        } else {
            settingsNotice = nil
        }
    }

    private func resetSettings() {
        settings.resetToDefaults()
        ShortcutCustomizationStore.shared.resetAll()
        // AUDIT P3-1：macOS 设置页的「自动检查更新」绑的是 Sparkle（`AppUpdaterBridge`），
        // 与 `settings.autoCheckUpdates` 分离；恢复默认设置时同步把 Sparkle 自动检查开关打开。
        // `setAutomaticallyChecksForUpdates` 幂等：未配置 Sparkle 的构建只更新内存态，无副作用。
        AppUpdaterBridge.shared.setAutomaticallyChecksForUpdates(true)
        model.applyAppearance()
        model.syncDockBadge()
        model.spotlightSettingChanged(false)
        GlobalHotKeyManager.shared.configure(enabled: settings.globalHotKeyEnabled) { [model] in
            QuickAskPanelController.shared.toggle(model: model)
        }
        settingsNotice = "已恢复默认设置（连接地址重启后生效）"
    }

    private func exportDiagnosticJSON() {
        let version = AppVersionInfo.current.diagnosticVersion
        let data: Data
        do {
            data = try DiagnosticLogStore.shared.exportJSON(appVersion: version)
        } catch DiagnosticExportError.unsafeContent {
            diagnosticNotice = "诊断包含敏感内容，已阻止导出"
            return
        } catch {
            diagnosticNotice = String(localized: "生成诊断包失败", comment: "诊断包导出失败提示")
            return
        }
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.json]
        panel.nameFieldStringValue = "fachuan-diagnostics.json"
        if panel.runModal() == .OK, let url = panel.url {
            do {
                try data.write(to: url, options: .atomic)
                diagnosticNotice = String(localized: "已导出脱敏诊断包", comment: "诊断包导出成功提示")
            } catch {
                diagnosticNotice = String(format: String(localized: "写入失败：%@", comment: "诊断包写入失败：%@ 为系统错误描述"), error.localizedDescription)
            }
        }
    }
}

/// MAC-36：「上报报文预览」独立子视图 (扩展不能加存储属性，@State 放在子视图里)。
private struct TelemetryPreviewRow: View {
    @State private var preview: String?
    @State private var showing = false

    var body: some View {
        SettingsRow(
            title: "上报报文预览",
            description: "完全透明可查，仅本机可见。",
            showsDivider: false
        ) {
            Button("查看报文预览") {
                preview = MetricKitObserver.shared.recentRedactedPayloadJSON()
                    .map { String(decoding: $0, as: UTF8.self) }
                    ?? "暂无已采集的脱敏技术报文"
                showing = true
            }
            .controlSize(.small)
        }
        .alert("脱敏技术报文预览", isPresented: $showing) {
            Button("好", role: .cancel) {}
        } message: {
            Text(preview ?? "")
        }
    }
}

#endif
