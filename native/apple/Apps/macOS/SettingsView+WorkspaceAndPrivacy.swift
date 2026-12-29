#if os(macOS)
import AppKit
import SwiftUI
import FachuanKit
import FachuanKitUI
extension SettingsView {
    // MARK: - 3. 桌面与文书
    @ViewBuilder
    var workspaceContent: some View {
        SettingsGroup(title: "全局悬浮速问") {
            SettingsRow(
                title: "启用全局热键 ⌥Space 唤出悬浮速问窗",
                description: "在 Word、PDF 阅读器或微信之上按 Option + Space 即可快速提问或粘贴条款。"
            ) {
                Toggle("启用全局热键 ⌥Space", isOn: $settings.globalHotKeyEnabled)
                    .labelsHidden()
                    .toggleStyle(.switch)
            }
            hotKeyStatusRow
                .padding(.vertical, 14)
        }

        SettingsGroup(title: "菜单栏工作台") {
            SettingsRow(
                title: "显示菜单栏图标",
                description: "关闭后可从菜单栏移除法穿图标，仍可通过 Dock、⌥Space 悬浮速问或主窗口使用。"
            ) {
                Toggle("显示菜单栏图标", isOn: $settings.showMenuBarExtra)
                    .labelsHidden()
                    .toggleStyle(.switch)
            }

            SettingsRow(
                title: "主按钮点缀色",
                description: "菜单栏工作台主按钮与选中态的点缀色风味。"
            ) {
                Picker("主按钮点缀色", selection: $settings.menuBarFlavor) {
                    ForEach(MenuBarFlavor.allCases) { flavor in
                        Text(flavor.title).tag(flavor.rawValue)
                    }
                }
                .labelsHidden()
                .frame(width: SettingsLayout.trailingControlWidth, alignment: SettingsLayout.trailingAlignment)
            }

            SettingsRow(
                title: "空闲自动进入休憩剧场",
                description: "菜单栏弹窗无操作达到等待时长且无输入焦点时，自动切换到空岛光效或自定义视频。"
            ) {
                Toggle("空闲自动进入休憩剧场", isOn: $settings.menuBarIdleTheatreEnabled)
                    .labelsHidden()
                    .toggleStyle(.switch)
            }

            SettingsRow(
                title: "空闲等待时长",
                description: "空闲超过该时长后进入休憩剧场；可选 5/10/15/30/60 秒。"
            ) {
                Picker("空闲等待时长", selection: $settings.menuBarIdleTimeoutSeconds) {
                    Text("5 秒").tag(5)
                    Text("10 秒").tag(10)
                    Text("15 秒").tag(15)
                    Text("30 秒").tag(30)
                    Text("60 秒").tag(60)
                }
                .labelsHidden()
                .frame(width: SettingsLayout.trailingControlWidth, alignment: SettingsLayout.trailingAlignment)
                .disabled(!settings.menuBarIdleTheatreEnabled)
            }

            SettingsRow(
                title: "记住的菜单栏偏好",
                description: settings.menuBarLastTailDigits.isEmpty
                    ? "尚未记住法院短信代收的手机号后四位。"
                    : "已记住法院短信代收的手机号后四位；清除后下次需重新填写。"
            ) {
                Button("清除菜单栏偏好") {
                    settings.menuBarLastTailDigits = ""
                }
                .controlSize(.small)
                .disabled(settings.menuBarLastTailDigits.isEmpty)
                .accessibilityLabel("清除记住的手机号后四位")
            }

            SettingsRow(
                title: "休憩剧场自定义视频",
                description: settings.menuBarTheatreVideoBookmark == nil
                    ? "未选择本地视频；休憩剧场使用内置空岛光效。"
                    : "已选择本地视频，休憩剧场将静音循环播放；书签失效时自动回退内置光效。",
                showsDivider: false
            ) {
                Button("清除视频书签") {
                    settings.menuBarTheatreVideoBookmark = nil
                }
                .controlSize(.small)
                .disabled(settings.menuBarTheatreVideoBookmark == nil)
                .accessibilityLabel("清除休憩剧场视频书签")
            }
        }

        SettingsGroup(title: "访达云盘") {
            SettingsRow(
                title: "在访达侧边栏挂载「法穿案卷」云盘",
                description: "默认关闭。开启并在访达侧边栏「位置」中查看按需拉取的项目与案件案卷；退登或关闭会自动卸载并清除本机缓存。",
                showsDivider: false
            ) {
                Toggle("在访达侧边栏挂载「法穿案卷」云盘", isOn: $settings.fileProviderEnabled)
                    .labelsHidden()
                    .toggleStyle(.switch)
            }
        }

        SettingsGroup(title: "文书工作区") {
            SettingsRow(
                title: "允许候选稿经确认后写回原 DOCX",
                description: "默认关闭。开启后仍须逐次人工确认；系统会先核对原文件是否被改动，有冲突会停下来请你决定。",
                showsDivider: false
            ) {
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
                .labelsHidden()
                .toggleStyle(.switch)
                .alert("允许写回原 Word 文档？", isPresented: $showWriteBackConfirm) {
                    Button("取消", role: .cancel) {}
                    Button("允许写回", role: .destructive) {
                        settings.docWriteBackEnabled = true
                    }
                } message: {
                    Text("开启后，每次写回仍会请你确认；系统会先核对原文件是否被改动，有冲突会停下来，不会静默覆盖。")
                }
            }
        }

        SettingsGroup(title: "审限与系统日历") {
            SettingsRow(title: "同步法定期限到系统日历与提醒事项", description: DeadlineCalendarSyncController.shared.settingsDetailText, showsDivider: false) {
                DeadlineCalendarSyncSettingsToggle(model: model)
            }
        }

        SettingsGroup(title: "程序坞与快捷键") {
            SettingsRow(title: "在程序坞图标显示待办角标", description: "默认关闭。开启后在程序坞图标显示菜单栏三合一待办总数（>99 显示 99+）；隐私锁与未登录时自动清零。") {
                Toggle("在程序坞图标显示待办角标", isOn: Binding(get: { settings.dockBadgeEnabled }, set: { settings.dockBadgeEnabled = $0; model.syncDockBadge() })).labelsHidden().toggleStyle(.switch).accessibilityIdentifier("settings.dockBadgeEnabled")
            }
            ShortcutCustomizationSettingsRow()
        }
    }

    // MARK: - 4. 通知与隐私

    @ViewBuilder
    var privacyContent: some View {
        SettingsGroup(title: "通知") {
            SettingsRow(
                title: "任务完成时发送系统通知",
                description: "长耗时检索或后台任务结束、需要人工审批时弹出 macOS 通知提醒。",
                showsDivider: false
            ) {
                Toggle("任务完成时发送系统通知", isOn: $settings.notificationsEnabled)
                    .labelsHidden()
                    .toggleStyle(.switch)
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
            }
        }

        SettingsGroup(title: "隐私防窥与生物识别") {
            SettingsRow(
                title: "切到其他应用时遮挡窗口内容",
                description: "开启后，切到其他应用时自动遮住窗口内容（如双屏对照 Word / PDF 时）。系统锁屏时始终遮挡；默认关闭。"
            ) {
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
                .labelsHidden()
                .toggleStyle(.switch)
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
            }

            SettingsRow(
                title: "启用 Touch ID / 系统口令锁定",
                description: "离开应用返回或系统锁屏后需通过生物识别或系统密码解锁查看案件内容。",
                showsDivider: settings.biometricLockEnabled
            ) {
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
                .labelsHidden()
                .toggleStyle(.switch)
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
            }

            if settings.biometricLockEnabled {
                SettingsRow(
                    title: "离开应用后重新解锁的等待时间",
                    description: "离开时间超过该时长返回时触发解锁；系统锁屏会立即锁定。",
                    showsDivider: false
                ) {
                    Picker("离开应用后重新解锁的等待时间", selection: $settings.biometricLockTimeoutMinutes) {
                        Text("返回时立即验证").tag(0)
                        Text("1 分钟").tag(1)
                        Text("5 分钟").tag(5)
                        Text("15 分钟").tag(15)
                    }
                    .labelsHidden()
                    .frame(width: SettingsLayout.trailingControlWidth, alignment: SettingsLayout.trailingAlignment)
                }
            }
        }

        // MAC-19：屏幕共享隐身护盾 + 剪贴板防窃取。
        SettingsGroup(title: "屏幕共享与剪贴板防护") {
            SettingsRow(
                title: "屏幕共享隐身护盾",
                description: "线上开庭或会议共享屏幕时，把法穿全部窗口从共享与录屏画面中剔除（⌃⌥⌘H 一键开关）；系统通知横幅同步静默。"
            ) {
                Toggle("开启屏幕共享隐身护盾", isOn: $settings.screenShareStealthEnabled)
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .accessibilityIdentifier("settings.screenShareStealthEnabled")
            }

            SettingsRow(
                title: "复制内容免记入第三方剪贴板历史",
                description: "默认开启。复制内容会写入 Concealed / Transient 隐形标记，让 Paste、Raycast、Alfred、Maccy 等剪贴板历史工具跳过；极高敏内容 60 秒后自动清空。",
                showsDivider: false
            ) {
                Toggle("复制内容免记入第三方剪贴板历史", isOn: $settings.pasteboardHistoryOptOutEnabled)
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .accessibilityIdentifier("settings.pasteboardHistoryOptOutEnabled")
            }
        }

        SettingsGroup(title: "系统索引") {
            SettingsRow(
                title: "允许 Spotlight 索引会话标题",
                description: "仅索引会话标题，绝不含对话正文与附件内容；关闭或退出登录时立即清空。",
                showsDivider: false
            ) {
                Toggle("允许 Spotlight 索引会话标题", isOn: $settings.spotlightIndexingEnabled)
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .onChange(of: settings.spotlightIndexingEnabled) { _, enabled in
                        model.spotlightSettingChanged(enabled)
                    }
            }
        }
    }

    // MARK: - Hotkey Helpers

    var hotKeyState: SettingsPermissionState {
        GlobalHotKeyManager.shared.registrationState.permissionState
    }

    var hotKeyDetail: String {
        let key = ShortcutCustomizationStore.shared.binding(for: .quickAsk).displayString
        switch GlobalHotKeyManager.shared.status.registration {
        case .disabled: return "\(key) 唤出悬浮速问窗（当前关闭）。"
        case .active: return "\(key) 已注册，可在任意应用上唤出悬浮速问窗。"
        case .registrationConflict: return "\(key) 注册冲突（错误码 -9878）：可能与其他应用同时独占注册，可重试或在下方改键。"
        case let .failed(status): return "\(key) 注册失败（错误码 \(status)）；可重试或检查系统键盘快捷键。"
        case .blockedBySystem: return "当前 macOS 版本限制沙盒应用使用仅 Option 的组合键，请升级系统或在下方改键。"
        }
    }

    @ViewBuilder
    private var hotKeyStatusRow: some View {
        let status = GlobalHotKeyManager.shared.status
        let lastCheckedAt = GlobalHotKeyManager.shared.lastCheckedAt
        HStack(alignment: .center, spacing: 12) {
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 6) {
                    Image(systemName: hotKeyStatusSymbol(status))
                        .font(.system(size: 12))
                        .foregroundStyle(hotKeyStatusColor(status))
                        .accessibilityHidden(true)
                    Text(hotKeyStatusTitle(status))
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                }
                if let detail = hotKeyStatusDetail(status) {
                    Text(detail)
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let lastCheckedAt {
                    Text("上次检测：\(lastCheckedAt.formatted(.dateTime.hour().minute().second()))")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
            .accessibilityElement(children: .combine)
            .accessibilityLabel("全局热键状态")
            .accessibilityValue(hotKeyStatusAccessibilityValue(status, lastCheckedAt: lastCheckedAt))
            .accessibilityIdentifier("settings.hotkeyStatus")

            Spacer(minLength: 12)

            Button("重新检测") {
                GlobalHotKeyManager.shared.recheck(enabled: settings.globalHotKeyEnabled)
            }
            .controlSize(.small)
            .frame(minWidth: 0, alignment: SettingsLayout.trailingAlignment)
            .disabled(!settings.globalHotKeyEnabled)
            .accessibilityLabel("重新检测全局热键状态")
            .accessibilityHint("重新读取系统快捷键并验证 ⌥Space 是否成功注册")
            .help("重新读取系统快捷键并验证 ⌥Space 是否成功注册")
        }
    }

    private func hotKeyStatusAccessibilityValue(_ status: GlobalHotKeyManager.Status, lastCheckedAt: Date?) -> String {
        var parts = [hotKeyStatusTitle(status)]
        if let detail = hotKeyStatusDetail(status) { parts.append(detail) }
        if let lastCheckedAt { parts.append("上次检测 \(lastCheckedAt.formatted(.dateTime.hour().minute().second()))") }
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
        case .disabled: return FachuanColor.mutedForeground
        case .active: return status.symbolicConflict ? FachuanColor.statusYellowFg : FachuanColor.statusGreenFg
        case .registrationConflict, .failed, .blockedBySystem: return FachuanColor.statusYellowFg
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
}

// MARK: - MAC-04：快捷键定制入口（录制与冲突判定委托 ShortcutCustomizationStore）

@MainActor
private struct ShortcutCustomizationSettingsRow: View {
    @State private var store = ShortcutCustomizationStore.shared
    @State private var recording: ShortcutAction?
    @State private var monitor: Any?
    @State private var showSheet = false

    var body: some View {
        SettingsRow(title: "自定义快捷键", description: "为全局速问、命令面板、新建会话等动作改用个人顺手的组合键；冲突会被拒绝并保留原键位。", showsDivider: false) {
            Button("自定义快捷键…") { showSheet = true }.controlSize(.small).accessibilityLabel("打开快捷键自定义")
        }
        .sheet(isPresented: $showSheet) { sheet }
    }

    private var sheet: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text("自定义快捷键").fachuanFont(.title, weight: .semibold)
            if let conflict = store.lastConflict, let message = ShortcutCustomizationStore.conflictMessage(conflict) {
                Text(message).fachuanFont(.small).foregroundStyle(FachuanColor.statusRedFg)
            }
            ScrollView {
                VStack(spacing: 0) {
                    ForEach(ShortcutAction.allCases) { action in
                        HStack(spacing: 8) {
                            Button {
                                recording = recording == action ? nil : action
                            } label: {
                                HStack(spacing: 8) {
                                    Text(action.title).fachuanFont(.body)
                                    Spacer(minLength: 8)
                                    Text(recording == action ? "请按新组合键…" : store.binding(for: action).displayString)
                                        .fachuanFont(.small, weight: .medium)
                                        .foregroundStyle(recording == action ? FachuanColor.statusBlueFg : FachuanColor.foreground)
                                }
                                .frame(maxWidth: .infinity)
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel("\(action.title)，当前快捷键 \(store.binding(for: action).displayString)")
                            .accessibilityHint(recording == action ? "请按下新的快捷键，按 Esc 取消" : "点击录制新快捷键")
                            Button("恢复默认") { store.reset(action) }.controlSize(.small).disabled(!store.isCustomized(action))
                        }
                        .padding(.vertical, 6)
                        Divider()
                    }
                }
            }
            HStack {
                Button("全部恢复默认") { store.resetAll(); recording = nil }.controlSize(.small)
                Spacer()
                Button("完成") { showSheet = false }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(20).frame(width: 460, height: 420)
        .onAppear { monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in handle(event) } }
        .onDisappear { if let monitor { NSEvent.removeMonitor(monitor) }; monitor = nil }
    }

    private func handle(_ event: NSEvent) -> NSEvent? {
        guard let action = recording else { return event }
        if event.keyCode == 53 { recording = nil; return nil }
        let binding = ShortcutCustomizationStore.binding(from: event)
        guard binding.isValid else { return nil }
        if store.setBinding(binding, for: action) == .none { recording = nil }
        return nil
    }
}
#endif
