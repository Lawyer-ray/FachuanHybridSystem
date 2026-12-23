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
    @State private var updateResult: AppUpdateCheckResult?
    @State private var isCheckingUpdate = false
    @State private var diagnosticNotice: String?
    @State private var settingsNotice: String?
    @State private var showResetConfirmation = false
    @State private var showLockOffConfirm = false
    @State private var showBiometricOffConfirm = false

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
                // 主窗关闭、只剩设置窗时也要立即生效（AppRootView 的 onChange 此时不会触发）。
                .onChange(of: settings.appearance) { _, _ in model.applyAppearance() }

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
                hotKeyStatusRow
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
                Toggle("切到其他应用时遮挡窗口内容", isOn: Binding(
                    get: { settings.lockOnInactive },
                    set: { newValue in
                        if !newValue && settings.lockOnInactive {
                            showLockOffConfirm = true
                        } else {
                            settings.lockOnInactive = newValue
                        }
                    }
                ))
                .accessibilityIdentifier("settings.lockOnInactive")
                .accessibilityHint("开启后，切到其他应用时自动遮住窗口内容；系统锁屏时始终遮挡。")
                .alert("关闭切到其他应用时遮挡？", isPresented: $showLockOffConfirm) {
                    Button("取消", role: .cancel) {}
                    Button("关闭遮挡", role: .destructive) {
                        settings.lockOnInactive = false
                    }
                } message: {
                    Text("关闭后，切到其他应用时窗口内容会保持可见，便于双屏对照 Word / PDF。系统锁屏时仍会遮挡；已开启的 Touch ID 锁定不受影响。")
                }
                Text("开启后，切到其他应用时自动遮住窗口内容（如在 Word / PDF 上双屏对照时）。系统锁屏时始终遮挡；默认关闭。")
                    .font(.caption)
                    .foregroundStyle(.secondary)

                Toggle("启用 Touch ID / 系统口令锁定", isOn: Binding(
                    get: { settings.biometricLockEnabled },
                    set: { newValue in
                        if !newValue && settings.biometricLockEnabled {
                            showBiometricOffConfirm = true
                        } else {
                            settings.biometricLockEnabled = newValue
                        }
                    }
                ))
                .accessibilityIdentifier("settings.biometricLockEnabled")
                .accessibilityHint("关闭后，离开应用返回或系统锁屏时将不再要求验证。")
                .alert("关闭 Touch ID / 系统口令锁定？", isPresented: $showBiometricOffConfirm) {
                    Button("取消", role: .cancel) {}
                    Button("关闭锁定", role: .destructive) {
                        settings.biometricLockEnabled = false
                        model.biometricLock.reset()
                    }
                } message: {
                    Text("关闭后，离开应用返回或系统锁屏时将不再要求验证，案件内容可直接查看。可随时在此重新开启。")
                }
                if settings.biometricLockEnabled {
                    Picker("离开应用后重新解锁的等待时间", selection: $settings.biometricLockTimeoutMinutes) {
                        Text("返回时立即验证").tag(0)
                        Text("1 分钟").tag(1)
                        Text("5 分钟").tag(5)
                        Text("15 分钟").tag(15)
                    }
                    Text("离开应用再返回时，若离开时间超过该时间，需要解锁；系统锁屏会立即锁定，不受此时间影响。")
                        .font(.caption)
                        .foregroundStyle(.secondary)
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
                LabeledContent("当前版本") {
                    Text(AppVersionInfo.current.displayText)
                        .monospacedDigit()
                }
                .accessibilityIdentifier("settings.update.currentVersion")
                LabeledContent("上次检查") {
                    Text(lastCheckedText)
                        .monospacedDigit()
                }
                .accessibilityIdentifier("settings.update.lastChecked")
                HStack {
                    Button("检查新版本") {
                        Task { await checkUpdates() }
                    }
                    .disabled(isCheckingUpdate)
                    if isCheckingUpdate {
                        ProgressView().controlSize(.small)
                    }
                }
                if let updateResult {
                    updateResultRow(updateResult)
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
        .onAppear {
            GlobalHotKeyManager.shared.recheck(enabled: settings.globalHotKeyEnabled)
        }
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
        switch GlobalHotKeyManager.shared.status.registration {
        case .disabled:
            return "⌥Space 唤出悬浮速问窗（当前关闭）。"
        case .active:
            return "⌥Space 已注册，可在任意应用上唤出悬浮速问窗。"
        case .registrationConflict:
            return "⌥Space 注册冲突（错误码 -9878）：可能本应用重复注册，或与其他应用同时使用了系统独占注册；可重试注册或查看下方热键状态。"
        case let .failed(status):
            return "⌥Space 注册失败（错误码 \(status)）；可重试或检查系统键盘快捷键。"
        case .blockedBySystem:
            return "当前 macOS 版本限制沙盒应用使用仅 Option 的组合键，请升级系统后重试。"
        }
    }

    // MARK: - 全局热键状态行

    @ViewBuilder
    private var hotKeyStatusRow: some View {
        let status = GlobalHotKeyManager.shared.status
        let lastCheckedAt = GlobalHotKeyManager.shared.lastCheckedAt
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            VStack(alignment: .leading, spacing: 3) {
                HStack(spacing: 6) {
                    Image(systemName: hotKeyStatusSymbol(status))
                        .foregroundStyle(hotKeyStatusColor(status))
                        .accessibilityHidden(true)
                    Text(hotKeyStatusTitle(status))
                        .font(.caption)
                        .foregroundStyle(.primary)
                }
                if let detail = hotKeyStatusDetail(status) {
                    Text(detail)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let lastCheckedAt {
                    Text("上次检测：\(lastCheckedAt.formatted(.dateTime.hour().minute().second()))")
                        .font(.caption2)
                        .foregroundStyle(.secondary)
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityLabel("全局热键状态")
            .accessibilityValue(hotKeyStatusAccessibilityValue(status, lastCheckedAt: lastCheckedAt))
            .accessibilityIdentifier("settings.hotkeyStatus")

            Spacer(minLength: 8)

            Button("重新检测") {
                GlobalHotKeyManager.shared.recheck(enabled: settings.globalHotKeyEnabled)
            }
            .controlSize(.small)
            .disabled(!settings.globalHotKeyEnabled)
            .accessibilityLabel("重新检测全局热键状态")
            .accessibilityHint("重新读取系统快捷键并验证 ⌥Space 是否成功注册")
            .help("重新读取系统快捷键并验证 ⌥Space 是否成功注册")
        }
    }

    private func hotKeyStatusAccessibilityValue(
        _ status: GlobalHotKeyManager.Status,
        lastCheckedAt: Date?
    ) -> String {
        var parts = [hotKeyStatusTitle(status)]
        if let detail = hotKeyStatusDetail(status) {
            parts.append(detail)
        }
        if let lastCheckedAt {
            parts.append("上次检测 \(lastCheckedAt.formatted(.dateTime.hour().minute().second()))")
        }
        return parts.joined(separator: "，")
    }

    private func hotKeyStatusSymbol(_ status: GlobalHotKeyManager.Status) -> String {
        switch status.registration {
        case .disabled: return "minus.circle"
        case .active: return status.symbolicConflict ? "exclamationmark.triangle" : "checkmark.circle"
        case .registrationConflict, .failed: return "xmark.circle"
        case .blockedBySystem: return "nosign"
        }
    }

    private func hotKeyStatusColor(_ status: GlobalHotKeyManager.Status) -> Color {
        switch status.registration {
        case .disabled: return .secondary
        case .active: return status.symbolicConflict ? .orange : .green
        case .registrationConflict, .failed, .blockedBySystem: return .orange
        }
    }

    private func hotKeyStatusTitle(_ status: GlobalHotKeyManager.Status) -> String {
        switch status.registration {
        case .disabled:
            return "未启用：全局热键 ⌥Space 已关闭"
        case .active:
            if status.symbolicConflict {
                return "已注册：但与系统快捷键冲突，可能不生效"
            }
            if !status.symbolicProbeAvailable {
                return "已注册：未能读取系统快捷键列表，无法排除系统冲突"
            }
            return "已注册：⌥Space 可用"
        case .registrationConflict:
            return "注册失败：热键注册冲突（错误码 -9878）"
        case .failed(let code):
            return "注册失败：错误码 \(code)"
        case .blockedBySystem:
            return "注册失败：当前系统限制仅 Option 的组合键"
        }
    }

    private func hotKeyStatusDetail(_ status: GlobalHotKeyManager.Status) -> String? {
        switch status.registration {
        case .disabled:
            return "打开上方开关后启用 ⌥Space 唤出悬浮速问窗；开启后会自动检测注册状态。"
        case .active:
            if status.symbolicConflict {
                return "⌥Space 同时是已启用的系统快捷键（可能是输入源切换、聚焦等）。可到「系统设置 › 键盘 › 键盘快捷键」关闭或改键，再点「重新检测」。"
            }
            if !status.symbolicProbeAvailable {
                return "系统未返回快捷键列表（不影响热键本身）。可点「重新检测」重试，或到「系统设置 › 键盘 › 键盘快捷键」自行确认。"
            }
            return nil
        case .registrationConflict:
            return "可能本应用重复注册，或与其他应用同时使用了系统独占注册；Carbon 无法检测其他应用的非独占同键注册，若其他应用也用 ⌥Space，双方都可能触发。点「重新检测」可重试，也可从菜单栏图标使用速问。"
        case .failed:
            return "点「重新检测」可重试；若仍失败，重启应用或导出诊断包查看 global_hotkey_* 事件。也可从菜单栏图标使用速问。"
        case .blockedBySystem:
            return "macOS 15.0 / 15.1 的沙盒应用不允许仅 Option 的组合键；请升级到最新版 macOS 后点「重新检测」。也可从菜单栏图标使用速问。"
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

    /// 「上次检查」文案：本地时区绝对时间；无记录显示「从未」。
    private var lastCheckedText: String {
        guard let lastCheckedAt = settings.lastUpdateCheckAt else { return "从未" }
        return lastCheckedAt.formatted(date: .abbreviated, time: .standard)
    }

    /// 上次结果独立成行：检查中保留旧结果；失败态红字 + 行内「重试」。
    @ViewBuilder
    private func updateResultRow(_ result: AppUpdateCheckResult) -> some View {
        if let reason = result.failureReason {
            HStack(spacing: 8) {
                Text("检查失败：\(reason)")
                    .font(.caption)
                    .foregroundStyle(.red)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 8)
                Button("重试") {
                    Task { await checkUpdates() }
                }
                .controlSize(.small)
                .disabled(isCheckingUpdate)
                .accessibilityIdentifier("settings.update.retry")
            }
            .accessibilityIdentifier("settings.update.result")
        } else {
            Text(result.summaryText)
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityIdentifier("settings.update.result")
        }
    }

    private func checkUpdates() async {
        isCheckingUpdate = true
        defer { isCheckingUpdate = false }
        // 「上次检查」= 上次发起检查（失败也算），故在 await 之前写入。
        settings.lastUpdateCheckAt = Date()
        let version = AppVersionInfo.current.shortVersion
        updateResult = await model.checkForUpdates(currentVersion: version)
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
