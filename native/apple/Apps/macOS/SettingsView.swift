#if os(macOS)
import AppKit
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
import FachuanKitUI

/// macOS 原生设置窗口（Swift 6 Observation）：覆盖连接、外观、隐私与生物识别、全局热键、离线缓存、写回门禁、更新检查与诊断导出。
struct SettingsView: View {
    @Bindable var settings: SettingsStore
    let model: AppModel

    @State private var cacheCleared = false
    @State private var cacheResetTask: Task<Void, Never>?
    @State private var isClearingCache = false
    @State private var showClearCacheConfirm = false
    @State private var showWriteBackConfirm = false
    @State private var permissions = SettingsPermissionMonitor()
    @State private var updateStatusText: String?
    @State private var isCheckingUpdate = false
    @State private var diagnosticNotice: String?
    @State private var settingsNotice: String?
    @State private var showResetConfirmation = false

    var body: some View {
        Form {
            Section("连接") {
                TextField("API 地址", text: $settings.apiBaseURLDraft)
                if let issue = settings.apiBaseURLIssue {
                    Label("API 地址无效：\(issue.message)", systemImage: "exclamationmark.triangle.fill")
                        .font(.caption)
                        .foregroundStyle(.red)
                    if let effective = settings.effectiveAPIBaseURLString {
                        Text("当前仍在使用上一次有效地址：\(effective)")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Button("改用当前生效地址") { settings.revertAPIBaseURLDraft() }
                            .controlSize(.small)
                    } else {
                        Text("当前没有生效地址：应用已停止联网，修正为有效地址并重新启动后才能连接服务器。")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                        Button("恢复默认地址") { settings.useDefaultAPIBaseURLDraft() }
                            .controlSize(.small)
                    }
                } else {
                    Text("修改连接地址后，重新启动应用生效。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                TextField("Web 地址", text: $settings.webURL)
            }

            Section("外观与桌面效率") {
                Picker("外观", selection: $settings.appearance) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                .pickerStyle(.segmented)

                HStack {
                    Stepper(value: $settings.textScale, in: FachuanTextScale.range, step: FachuanTextScale.step) {
                        Text("界面字号 \(FachuanTextScale.percent(settings.textScale))%")
                    }
                    Button("恢复默认") {
                        settings.textScale = FachuanTextScale.defaultValue
                    }
                    .disabled(FachuanTextScale.isDefault(settings.textScale))
                }
                Text("快捷键 ⌘+ / ⌘− / ⌘0；只影响原生界面，Web 标签页不受影响。")
                    .font(.caption)
                    .foregroundStyle(.secondary)

                Toggle("启用全局热键 ⌥Space 唤出悬浮速问窗", isOn: $settings.globalHotKeyEnabled)
                Text("在 Word、PDF 阅读器或微信之上按 Option + Space 即可快速提问或粘贴条款。")
                    .font(.caption)
                    .foregroundStyle(.secondary)

                Picker("退出时窗口恢复", selection: $settings.windowRestorationPolicy) {
                    Text("跟随系统").tag("system")
                    Text("退出后保留窗口").tag("always")
                    Text("退出即关闭窗口").tag("never")
                }
                Text("跟随系统时沿用 macOS「桌面与程序坞」里的窗口关闭偏好；只影响正常退出后窗口数量，上次窗口大小与位置始终由系统记住。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }

            Section("通知与隐私安全") {
                Toggle("任务完成时发送系统通知", isOn: $settings.notificationsEnabled)
                    .onChange(of: settings.notificationsEnabled) { _, enabled in
                        guard enabled else {
                            Task { await permissions.refresh() }
                            return
                        }
                        Task {
                            await model.requestNotificationPermission()
                            await permissions.refresh()
                        }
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

            permissionsSection

            Section("本地加密离线缓存") {
                Toggle("启用本地加密 SQLite 只读缓存", isOn: $settings.offlineCacheEnabled)
                    .onChange(of: settings.offlineCacheEnabled) { _, _ in
                        resetCacheCleared()
                    }
                HStack {
                    Button("清除本地加密缓存", role: .destructive) {
                        showClearCacheConfirm = true
                    }
                    .disabled(isClearingCache)
                    .alert("清除本地加密缓存？", isPresented: $showClearCacheConfirm) {
                        Button("取消", role: .cancel) {}
                        Button("清除缓存", role: .destructive) {
                            Task { await clearOfflineCache() }
                        }
                    } message: {
                        Text("只删除本机离线副本，不影响服务器上的会话与正在起草的文书；清除后需联网重新加载。")
                    }
                    if isClearingCache {
                        ProgressView().controlSize(.small)
                    } else if cacheCleared {
                        Text("已清除")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .accessibilityLabel("本地缓存已清除")
                    }
                }
            }

            Section("文书工作区") {
                Toggle("允许候选稿经确认后写回原 DOCX", isOn: Binding(
                    get: { settings.docWriteBackEnabled },
                    set: { newValue in
                        if newValue && !settings.docWriteBackEnabled {
                            showWriteBackConfirm = true
                        } else {
                            settings.docWriteBackEnabled = newValue
                        }
                    }
                ))
                .alert("允许写回原 Word 文档？", isPresented: $showWriteBackConfirm) {
                    Button("取消", role: .cancel) {}
                    Button("允许写回", role: .destructive) {
                        settings.docWriteBackEnabled = true
                    }
                } message: {
                    Text("开启后，每次写回仍会请你确认；系统会先核对原文件是否被改动，有冲突会停下来，不会静默覆盖。")
                }
                Text("默认关闭。开启后仍须逐次人工确认；系统会先核对原文件是否被改动，有冲突会停下来请你决定。")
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

            Section("备份与重置") {
                HStack {
                    Button("导出设置…") {
                        exportPortableSettings()
                    }
                    if let settingsNotice {
                        Text(settingsNotice)
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
                Text("只导出 12 项非敏感外观与行为开关；连接地址、默认后端、登录凭据、本地缓存与草稿都不会写入文件。")
                    .font(.caption)
                    .foregroundStyle(.secondary)

                Button("恢复默认设置…", role: .destructive) {
                    showResetConfirmation = true
                }
                .alert("恢复默认设置？", isPresented: $showResetConfirmation) {
                    Button("恢复默认设置", role: .destructive) { resetSettings() }
                    Button("取消", role: .cancel) {}
                } message: {
                    Text("外观跟随系统、切出自动遮挡关闭、写回原 DOCX 关闭、Touch ID 解锁关闭、Spotlight 索引关闭、通知开启、全局热键开启、离线缓存开启、自动更新开启、退出窗口恢复跟随系统、界面字号恢复默认；连接地址恢复默认，重启后生效（环境变量覆盖的地址重启后仍会优先）。不会退出登录，也不会删除本地加密缓存与草稿。若通知此前关闭，恢复默认后可能再次请求系统通知授权。")
                }
                Text("15 项设备偏好恢复为默认值；不会退出登录，也不会删除本地加密缓存与草稿。")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
        }
        .formStyle(.grouped)
        .frame(minWidth: 480, minHeight: 520)
        .task { await permissions.refresh() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            Task { await permissions.refresh() }
        }
        .onDisappear { resetCacheCleared() }
    }

    // MARK: - 权限状态

    @ViewBuilder
    private var permissionsSection: some View {
        Section {
            PermissionStatusRow(
                title: "系统通知",
                detail: "任务完成提醒；需在系统设置中允许法穿发送通知。",
                state: permissions.notification
            ) {
                switch permissions.notification {
                case .notDetermined:
                    Button("请求授权") {
                        Task {
                            await model.requestNotificationPermission()
                            await permissions.refresh()
                        }
                    }
                case .allowed, .enabled:
                    EmptyView()
                default:
                    Button("打开系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.notifications)
                    }
                }
            }

            PermissionStatusRow(
                title: "全局热键",
                detail: hotKeyDetail,
                state: hotKeyState
            ) {
                if hotKeyState == .failed {
                    Button("重试注册") { GlobalHotKeyManager.shared.retryRegistration() }
                    Button("系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.keyboard)
                    }
                }
            }

            PermissionStatusRow(
                title: "麦克风",
                detail: "语音听写需要采集麦克风音频；优先端侧离线识别。",
                state: permissions.microphone
            ) {
                switch permissions.microphone {
                case .notDetermined:
                    Button("请求授权") {
                        Task { await permissions.requestMicrophone() }
                    }
                case .denied, .restricted:
                    Button("打开系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.microphone)
                    }
                default:
                    EmptyView()
                }
            }

            PermissionStatusRow(
                title: "语音听写",
                detail: "听写需同时允许语音识别与麦克风；被拒绝后只能到系统设置重新允许。",
                state: permissions.speech
            ) {
                switch permissions.speech {
                case .notDetermined:
                    Button("请求授权") {
                        Task { await permissions.requestSpeech() }
                    }
                case .denied, .restricted:
                    Button("打开系统设置") {
                        SettingsSystemSettingsLink.open(SettingsSystemSettingsLink.speech)
                    }
                default:
                    EmptyView()
                }
            }
        } header: {
            Text("权限状态")
        } footer: {
            Text("打开设置页与回到前台时自动刷新；被拒绝后系统不会再次弹窗，只能到系统设置中重新允许。")
        }
    }

    private var hotKeyState: SettingsPermissionState {
        GlobalHotKeyManager.shared.registrationState.permissionState
    }

    private var hotKeyDetail: String {
        switch GlobalHotKeyManager.shared.registrationState {
        case .disabled:
            return "⌥Space 唤出悬浮速问窗（当前关闭）。"
        case .registered:
            return "⌥Space 已注册，可在任意应用上唤出悬浮速问窗。"
        case let .failed(status):
            return "⌥Space 注册失败（错误码 \(status)），可能被其他应用占用；可重试或检查系统键盘快捷键。"
        }
    }

    // MARK: - 危险动作确认与状态复位

    private func clearOfflineCache() async {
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

    private func resetCacheCleared() {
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

    /// 恢复设备偏好；连接地址走草稿校验流并需重启；外观与热键立即生效（主窗口关闭时也生效）。
    private func resetSettings() {
        settings.resetToDefaults()
        model.applyAppearance()
        GlobalHotKeyManager.shared.configure(enabled: settings.globalHotKeyEnabled) { [model] in
            QuickAskPanelController.shared.toggle(model: model)
        }
        settingsNotice = "已恢复默认设置（连接地址重启后生效）"
    }

    private func checkUpdates() async {
        isCheckingUpdate = true
        defer { isCheckingUpdate = false }
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0"
        updateStatusText = await model.checkForUpdates(currentVersion: version)
    }

    private func exportDiagnosticJSON() {
        let version = Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "1.0"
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

/// 设置页权限行：状态图标 + 名称/用途 + 状态文字 + 行尾动作（请求授权 / 打开系统设置 / 重试注册）。
private struct PermissionStatusRow<Trailing: View>: View {
    let title: String
    let detail: String
    let state: SettingsPermissionState
    let trailing: () -> Trailing

    init(title: String, detail: String, state: SettingsPermissionState,
         @ViewBuilder trailing: @escaping () -> Trailing) {
        self.title = title
        self.detail = detail
        self.state = state
        self.trailing = trailing
    }

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Image(systemName: state.symbolName)
                .foregroundStyle(state.tint)
                .frame(width: 18)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 2) {
                Text(title)
                Text(detail)
                    .font(.caption)
                    .foregroundStyle(.secondary)
            }
            Spacer(minLength: 8)
            Text(state.label)
                .font(.caption.weight(.medium))
                .foregroundStyle(state.tint)
            trailing()
        }
    }
}

private extension SettingsPermissionState {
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
        case .allowed, .enabled: return .green
        case .notDetermined: return .orange
        case .denied, .restricted, .failed: return .red
        case .disabled: return .secondary
        }
    }
}
#endif
