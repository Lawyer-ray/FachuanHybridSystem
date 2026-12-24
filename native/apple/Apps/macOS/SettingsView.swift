#if os(macOS)
import AppKit
import Combine
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
import FachuanKitUI

/// macOS 独立窗口内设置路由分组（对标 Codex 左侧分类导航 + 右侧纯净留白画布）。
enum SettingsCategory: String, CaseIterable, Identifiable {
    case account
    case general
    case workspace
    case privacy
    case permissions
    case connection
    case data

    var id: String { rawValue }

    var title: String {
        switch self {
        case .account: return "账户"
        case .general: return "常规与外观"
        case .workspace: return "桌面与文书"
        case .privacy: return "通知与隐私"
        case .permissions: return "系统权限"
        case .connection: return "连接与更新"
        case .data: return "数据与诊断"
        }
    }

    var subtitle: String {
        switch self {
        case .account: return "查看当前登录的律师账户与连接状态"
        case .general: return "外观主题、界面字号、窗口恢复与开机启动偏好"
        case .workspace: return "全局速问热键、菜单栏工作台与文书工作区写回安全门禁"
        case .privacy: return "系统通知、窗口防窥遮挡、Touch ID 锁定与聚焦索引"
        case .permissions: return "查看并管理 macOS 系统通知、热键、麦克风与听写权限"
        case .connection: return "配置服务端连接地址、查看版本号与自动更新偏好"
        case .data: return "管理本地加密离线缓存、设置备份、脱敏诊断与重置"
        }
    }

    var icon: String {
        switch self {
        case .account: return "person.circle"
        case .general: return "gearshape"
        case .workspace: return "command"
        case .privacy: return "lock.shield"
        case .permissions: return "hand.raised"
        case .connection: return "network"
        case .data: return "internaldrive"
        }
    }

    var searchKeywords: [String] {
        switch self {
        case .account:
            return ["账户", "个人资料", "用户名", "姓名", "手机", "退出", "登录", "account", "logout"]
        case .general:
            return ["常规", "外观", "浅色", "深色", "跟随系统", "字号", "字体", "缩放", "窗口", "恢复", "启动", "登录项", "开机", "appearance", "theme", "font"]
        case .workspace:
            return ["桌面", "文书", "热键", "快捷键", "Option", "Space", "速问", "菜单栏", "休憩", "剧场", "风味", "视频", "书签", "DOCX", "Word", "写回", "候选稿", "hotkey", "quickask", "menubar", "theatre"]
        case .privacy:
            return ["通知", "隐私", "安全", "遮挡", "防窥", "Touch ID", "指纹", "口令", "锁定", "超时", "Spotlight", "索引", "privacy", "biometric", "lock"]
        case .permissions:
            return ["权限", "授权", "系统设置", "通知", "热键", "麦克风", "语音", "听写", "permission", "microphone", "speech"]
        case .connection:
            return ["连接", "网络", "服务器", "API", "Web", "地址", "URL", "版本", "更新", "Sparkle", "connection", "update", "version"]
        case .data:
            return ["数据", "缓存", "SQLite", "离线", "清除", "导出", "诊断", "日志", "脱敏", "备份", "重置", "恢复默认", "cache", "diagnostic", "reset", "export"]
        }
    }

    func matches(query: String) -> Bool {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return true }
        let lower = trimmed.lowercased()
        if title.lowercased().contains(lower) || subtitle.lowercased().contains(lower) {
            return true
        }
        return searchKeywords.contains { $0.lowercased().contains(lower) }
    }

    static let appCategories: [SettingsCategory] = [.general, .workspace, .privacy, .permissions]
    static let systemCategories: [SettingsCategory] = [.connection, .data]
}

/// macOS 窗口内独立设置路由页（Swift 6 Observation）：
/// 左侧毛玻璃分类导航 + 搜索 + 返回应用，右侧居中留白、发丝线分隔的现代桌面偏好画布。
struct SettingsView: View {
    @Bindable var settings: SettingsStore
    let model: AppModel
    var initialCategory: SettingsCategory = .general
    var onClose: (() -> Void)? = nil

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorScheme) private var colorScheme

    @State private var selectedCategory: SettingsCategory = .general
    @State private var searchText = ""
    @State private var hoveredCategory: SettingsCategory?
    @State private var isBackHovered = false

    @State private var cacheCleared = false
    @State private var cacheResetTask: Task<Void, Never>?
    @State private var isClearingCache = false
    @State private var showClearCacheConfirm = false
    @State private var showWriteBackConfirm = false
    @State private var permissions = SettingsPermissionMonitor()
    @State private var loginItem = LoginItemController()
    @State private var updater = AppUpdaterBridge.shared
    @State private var diagnosticNotice: String?
    @State private var settingsNotice: String?
    @State private var showResetConfirmation = false
    @State private var showLockOffConfirm = false
    @State private var showBiometricOffConfirm = false
    @State private var showLogoutConfirm = false

    private var matchingCategories: [SettingsCategory] {
        SettingsCategory.allCases.filter { $0.matches(query: searchText) }
    }

    private var filteredAppCategories: [SettingsCategory] {
        SettingsCategory.appCategories.filter { $0.matches(query: searchText) }
    }

    private var filteredSystemCategories: [SettingsCategory] {
        SettingsCategory.systemCategories.filter { $0.matches(query: searchText) }
    }

    private var accountMatchesSearch: Bool {
        SettingsCategory.account.matches(query: searchText)
    }

    private var userDisplayName: String {
        guard let user = model.user else { return "未登录" }
        let real = (user.realName ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return real.isEmpty ? user.username : real
    }

    var body: some View {
        HStack(spacing: 0) {
            sidebarRail
                .frame(width: 244)

            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(width: 1)
                .ignoresSafeArea()

            detailCanvas
                .frame(maxWidth: .infinity, maxHeight: .infinity)
        }
        .background(FachuanColor.background.ignoresSafeArea())
        .onAppear {
            selectedCategory = initialCategory
            GlobalHotKeyManager.shared.recheck(enabled: settings.globalHotKeyEnabled)
            loginItem.refresh()
            updater.refresh()
        }
        .onChange(of: initialCategory) { _, next in
            selectedCategory = next
        }
        .onChange(of: searchText) { _, query in
            let matches = SettingsCategory.allCases.filter { $0.matches(query: query) }
            if !matches.isEmpty && !matches.contains(selectedCategory) {
                selectedCategory = matches[0]
            }
        }
        .task { await permissions.refresh() }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            loginItem.refresh()
            updater.refresh()
            Task { await permissions.refresh() }
        }
        .onDisappear { resetCacheCleared() }
        .onExitCommand {
            if !searchText.isEmpty {
                searchText = ""
            } else {
                onClose?()
            }
        }
    }

    // MARK: - Left Sidebar Rail

    private var sidebarRail: some View {
        VStack(alignment: .leading, spacing: 0) {
            // 顶部：返回应用
            if let onClose {
                Button(action: onClose) {
                    HStack(spacing: 7) {
                        Image(systemName: "arrow.left")
                            .font(.system(size: 12, weight: .medium))
                            .accessibilityHidden(true)
                        Text("返回应用")
                            .fachuanFont(.body, weight: .medium)
                        Spacer()
                    }
                    .foregroundStyle(FachuanColor.foreground)
                    .padding(.horizontal, 10)
                    .frame(height: 32)
                    .background(
                        isBackHovered ? FachuanColor.sidebarHover : Color.clear,
                        in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                    )
                    .contentShape(RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                }
                .buttonStyle(.plain)
                .onHover { isBackHovered = $0 }
                .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isBackHovered)
                .padding(.horizontal, 12)
                .padding(.top, 10)
                .padding(.bottom, 10)
                .accessibilityIdentifier("settings.backToApp")
                .help("返回主界面（Esc）")
            }

            // 紧凑设置搜索框
            HStack(spacing: 7) {
                Image(systemName: "magnifyingglass")
                    .font(.system(size: 11.5, weight: .regular))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                TextField("搜索设置", text: $searchText)
                    .textFieldStyle(.plain)
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.foreground)
                if !searchText.isEmpty {
                    Button {
                        searchText = ""
                    } label: {
                        Image(systemName: "xmark.circle.fill")
                            .font(.system(size: 12))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                    }
                    .buttonStyle(.plain)
                    .accessibilityLabel("清除搜索词")
                }
            }
            .padding(.horizontal, 10)
            .frame(height: 30)
            .background(
                FachuanColor.card.opacity(colorScheme == .dark ? 0.65 : 0.88),
                in: Capsule()
            )
            .overlay(
                Capsule().strokeBorder(FachuanColor.border.opacity(0.85), lineWidth: 0.75)
            )
            .padding(.horizontal, 14)
            .padding(.bottom, 16)

            // 分类导航列表
            ScrollView {
                VStack(alignment: .leading, spacing: 18) {
                    if accountMatchesSearch {
                        VStack(alignment: .leading, spacing: 4) {
                            sidebarSectionCaption("个人资料")
                            accountSidebarRow
                        }
                    }

                    if !filteredAppCategories.isEmpty {
                        VStack(alignment: .leading, spacing: 2) {
                            sidebarSectionCaption("应用")
                            ForEach(filteredAppCategories) { category in
                                sidebarCategoryRow(category)
                            }
                        }
                    }

                    if !filteredSystemCategories.isEmpty {
                        VStack(alignment: .leading, spacing: 2) {
                            sidebarSectionCaption("系统与数据")
                            ForEach(filteredSystemCategories) { category in
                                sidebarCategoryRow(category)
                            }
                        }
                    }

                    if matchingCategories.isEmpty {
                        Text("无匹配设置项")
                            .fachuanFont(.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .padding(.horizontal, 12)
                            .padding(.top, 8)
                    }
                }
                .padding(.horizontal, 12)
                .padding(.bottom, 20)
            }
            .scrollIndicators(.never)
        }
        .background(FachuanMaterial.sidebarBackground(reduceTransparency: reduceTransparency).ignoresSafeArea())
    }

    private func sidebarSectionCaption(_ title: String) -> some View {
        Text(title)
            .fachuanFont(.meta, weight: .medium)
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, 10)
            .padding(.bottom, 3)
    }

    private var accountSidebarRow: some View {
        let isSelected = selectedCategory == .account
        let isHovered = hoveredCategory == .account
        return Button {
            selectedCategory = .account
        } label: {
            HStack(spacing: 9) {
                FachuanAvatar(name: model.user == nil ? nil : userDisplayName, size: 24)
                VStack(alignment: .leading, spacing: 1) {
                    Text(userDisplayName)
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    if let username = model.user?.username, username != userDisplayName {
                        Text("@\(username)")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 4)
                Image(systemName: "chevron.right")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .background(
                isSelected ? FachuanColor.sidebarActive : (isHovered ? FachuanColor.sidebarHover : Color.clear),
                in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
            )
            .contentShape(RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
        }
        .buttonStyle(.plain)
        .onHover { hovered in
            hoveredCategory = hovered ? .account : (hoveredCategory == .account ? nil : hoveredCategory)
        }
        .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isHovered)
    }

    private func sidebarCategoryRow(_ category: SettingsCategory) -> some View {
        let isSelected = selectedCategory == category
        let isHovered = hoveredCategory == category
        return Button {
            selectedCategory = category
        } label: {
            HStack(spacing: 9) {
                Image(systemName: category.icon)
                    .font(.system(size: 13, weight: isSelected ? .medium : .regular))
                    .foregroundStyle(isSelected ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .frame(width: 18)
                    .accessibilityHidden(true)
                Text(category.title)
                    .fachuanFont(.body, weight: isSelected ? .medium : .regular)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer()
            }
            .padding(.horizontal, 10)
            .frame(height: 32)
            .background(
                isSelected ? FachuanColor.sidebarActive : (isHovered ? FachuanColor.sidebarHover : Color.clear),
                in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
            )
            .contentShape(RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
        }
        .buttonStyle(.plain)
        .onHover { hovered in
            hoveredCategory = hovered ? category : (hoveredCategory == category ? nil : hoveredCategory)
        }
        .animation(FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion), value: isHovered)
    }

    // MARK: - Right Detail Canvas

    private var detailCanvas: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 28) {
                if matchingCategories.isEmpty {
                    VStack(spacing: 10) {
                        Image(systemName: "magnifyingglass")
                            .font(.system(size: 24, weight: .light))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .accessibilityHidden(true)
                        Text("未找到与「\(searchText)」相关的设置")
                            .fachuanFont(.lead, weight: .medium)
                            .foregroundStyle(FachuanColor.foreground)
                        Button("清除搜索") { searchText = "" }
                            .buttonStyle(.bordered)
                            .controlSize(.small)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.top, 96)
                } else {
                    // 顶部页面标题与副标题
                    VStack(alignment: .leading, spacing: 6) {
                        Text(selectedCategory.title)
                            .fachuanFont(.hero, weight: .semibold)
                            .foregroundStyle(FachuanColor.foreground)
                        Text(selectedCategory.subtitle)
                            .fachuanFont(.body)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .padding(.bottom, 4)

                    switch selectedCategory {
                    case .account: accountContent
                    case .general: generalContent
                    case .workspace: workspaceContent
                    case .privacy: privacyContent
                    case .permissions: permissionsContent
                    case .connection: connectionContent
                    case .data: dataContent
                    }
                }
            }
            .frame(maxWidth: 680, alignment: .leading)
            .padding(.horizontal, 48)
            .padding(.top, 30)
            .padding(.bottom, 56)
            .frame(maxWidth: .infinity, alignment: .center)
        }
        .scrollIndicators(.never)
    }

    // MARK: - 1. 账户

    @ViewBuilder
    private var accountContent: some View {
        if let user = model.user {
            SettingsGroup(title: "详细信息") {
                SettingsRow(title: "姓名", description: "当前律师账户的实名信息") {
                    Text(userDisplayName)
                        .fachuanFont(.body, weight: .medium)
                        .foregroundStyle(FachuanColor.foreground)
                }
                SettingsRow(title: "用户名", description: "登录与协作展示标识") {
                    Text("@\(user.username)")
                        .fachuanFont(.body)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                if let phone = user.phone, !phone.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    SettingsRow(title: "手机号", description: "账户绑定联系方式") {
                        Text(phone)
                            .fachuanFont(.body)
                            .monospacedDigit()
                            .foregroundStyle(FachuanColor.foreground)
                    }
                }
                SettingsRow(title: "角色", description: "工作区权限身份") {
                    Text(user.isAdmin == true ? "管理员" : "律师成员")
                        .fachuanFont(.small, weight: .medium)
                        .foregroundStyle(FachuanColor.accentPillFg)
                        .padding(.horizontal, 9)
                        .padding(.vertical, 3)
                        .background(FachuanColor.accentPillBg, in: Capsule())
                }
                SettingsRow(title: "当前服务节点", description: "本轮会话实际连接的后端地址", showsDivider: false) {
                    Text(model.apiURL?.host() ?? settings.apiBaseURL)
                        .fachuanFont(.small)
                        .monospacedDigit()
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
            }

            SettingsGroup(title: "会话安全") {
                SettingsRow(
                    title: "退出登录",
                    description: "清除本机当前账号凭据与 Spotlight 会话标题索引；云端会话不受影响。",
                    showsDivider: false
                ) {
                    SettingsDangerButton(title: "退出登录") {
                        showLogoutConfirm = true
                    }
                    .alert("退出当前账号？", isPresented: $showLogoutConfirm) {
                        Button("取消", role: .cancel) {}
                        Button("退出登录", role: .destructive) {
                            onClose?()
                            Task { await model.logout() }
                        }
                    } message: {
                        Text("退出后需重新登录才能访问办案对话与文书工作区。")
                    }
                }
            }
        } else {
            SettingsGroup(title: "登录状态") {
                SettingsRow(
                    title: "尚未登录",
                    description: "返回主界面登录你的法穿律师账号即可开始使用。",
                    showsDivider: false
                ) {
                    if let onClose {
                        Button("返回登录", action: onClose)
                            .buttonStyle(.bordered)
                    }
                }
            }
        }
    }

    // MARK: - 2. 常规与外观

    @ViewBuilder
    private var generalContent: some View {
        SettingsGroup(title: "显示与排版") {
            SettingsRow(title: "外观", description: "在浅色、深色或跟随 macOS 系统外观之间切换") {
                Picker("外观", selection: $settings.appearance) {
                    Text("跟随系统").tag("system")
                    Text("浅色").tag("light")
                    Text("深色").tag("dark")
                }
                .labelsHidden()
                .pickerStyle(.segmented)
                .frame(width: 210)
                .onChange(of: settings.appearance) { _, _ in model.applyAppearance() }
            }

            SettingsRow(
                title: "界面字号",
                description: "快捷键 ⌘+ / ⌘− / ⌘0；仅影响原生界面，Web 标签页不受影响。",
                showsDivider: false
            ) {
                HStack(spacing: 8) {
                    Text("\(FachuanTextScale.percent(settings.textScale))%")
                        .fachuanFont(.body, weight: .medium)
                        .monospacedDigit()
                        .foregroundStyle(FachuanColor.foreground)
                        .frame(minWidth: 42, alignment: .trailing)
                    Stepper("", value: $settings.textScale, in: FachuanTextScale.range, step: FachuanTextScale.step)
                        .labelsHidden()
                    Button("恢复默认") {
                        settings.textScale = FachuanTextScale.defaultValue
                    }
                    .controlSize(.small)
                    .disabled(FachuanTextScale.isDefault(settings.textScale))
                }
            }
        }

        SettingsGroup(title: "窗口与启动") {
            SettingsRow(
                title: "退出时窗口恢复",
                description: "跟随系统时沿用 macOS「桌面与程序坞」里的窗口关闭偏好；上次窗口大小与位置始终由系统记住。"
            ) {
                Picker("退出时窗口恢复", selection: $settings.windowRestorationPolicy) {
                    Text("跟随系统").tag("system")
                    Text("退出后保留窗口").tag("always")
                    Text("退出即关闭窗口").tag("never")
                }
                .labelsHidden()
                .frame(width: 168)
            }

            SettingsRow(
                title: "登录时自动启动法穿",
                description: "默认关闭；仅在手动打开开关时向 macOS 系统登记登录项。",
                showsDivider: false
            ) {
                VStack(alignment: .trailing, spacing: 6) {
                    Toggle("登录时自动启动法穿", isOn: Binding(
                        get: { loginItem.state.isOn },
                        set: { loginItem.setEnabled($0) }
                    ))
                    .labelsHidden()
                    .toggleStyle(.switch)
                    .disabled(loginItem.state == .unavailable)

                    if loginItem.state == .requiresApproval {
                        Button("打开登录项系统设置") { loginItem.openSystemSettings() }
                            .controlSize(.small)
                    }
                }
            }

            if loginItem.state == .requiresApproval {
                Text("已在系统登记，但还需在「系统设置 › 通用 › 登录项」中允许。")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.top, 4)
            }
            if let loginItemError = loginItem.lastError {
                Text(loginItemError)
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.destructive)
                    .padding(.top, 4)
            }
        }
    }

    // MARK: - 3. 桌面与文书

    @ViewBuilder
    private var workspaceContent: some View {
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
                title: "主按钮点缀色",
                description: "菜单栏工作台主按钮与选中态的点缀色风味。"
            ) {
                Picker("主按钮点缀色", selection: $settings.menuBarFlavor) {
                    ForEach(MenuBarFlavor.allCases) { flavor in
                        Text(flavor.title).tag(flavor.rawValue)
                    }
                }
                .labelsHidden()
                .frame(width: 168)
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
                .frame(width: 120)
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
    }

    // MARK: - 4. 通知与隐私

    @ViewBuilder
    private var privacyContent: some View {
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
                    .frame(width: 168)
                }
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

    // MARK: - 5. 系统权限

    @ViewBuilder
    private var permissionsContent: some View {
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
                showsDivider: false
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
        }

        Text("打开设置页与回到前台时会自动刷新状态；已被拒绝的权限系统不会再次弹窗，请在系统设置中重新开启。")
            .fachuanFont(.small)
            .foregroundStyle(FachuanColor.mutedForeground)
    }

    // MARK: - 6. 连接与更新

    @ViewBuilder
    private var connectionContent: some View {
        SettingsGroup(title: "服务连接") {
            VStack(alignment: .leading, spacing: 10) {
                SettingsRow(
                    title: "API 地址",
                    description: "修改连接地址后，重新启动应用生效。",
                    showsDivider: false
                ) {
                    TextField("https://...", text: $settings.apiBaseURLDraft)
                        .textFieldStyle(.plain)
                        .fachuanFont(.small)
                        .monospacedDigit()
                        .padding(.horizontal, 10)
                        .frame(width: 280, height: 30)
                        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                        .overlay(
                            RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                .strokeBorder(
                                    settings.apiBaseURLIssue != nil ? FachuanColor.destructive : FachuanColor.border,
                                    lineWidth: 0.75
                                )
                        )
                }

                if let issue = settings.apiBaseURLIssue {
                    VStack(alignment: .leading, spacing: 6) {
                        HStack(spacing: 6) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .font(.system(size: 11))
                                .foregroundStyle(FachuanColor.destructive)
                                .accessibilityHidden(true)
                            Text("API 地址无效：\(issue.message)")
                                .fachuanFont(.small, weight: .medium)
                                .foregroundStyle(FachuanColor.destructive)
                        }
                        if let effective = settings.effectiveAPIBaseURLString {
                            HStack(spacing: 10) {
                                Text("当前仍在使用上一次有效地址：\(effective)")
                                    .fachuanFont(.meta)
                                    .foregroundStyle(FachuanColor.mutedForeground)
                                Spacer()
                                Button("改用当前生效地址") { settings.revertAPIBaseURLDraft() }
                                    .controlSize(.small)
                            }
                        } else {
                            HStack(spacing: 10) {
                                Text("当前没有生效地址：应用已停止联网，修正并重启后生效。")
                                    .fachuanFont(.meta)
                                    .foregroundStyle(FachuanColor.mutedForeground)
                                Spacer()
                                Button("恢复默认地址") { settings.useDefaultAPIBaseURLDraft() }
                                    .controlSize(.small)
                            }
                        }
                    }
                    .padding(12)
                    .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                    .padding(.bottom, 10)
                }

                Rectangle()
                    .fill(FachuanColor.borderLight)
                    .frame(height: 0.75)
            }

            SettingsRow(
                title: "Web 地址",
                description: "内嵌「Web」标签页使用的前端地址。",
                showsDivider: false
            ) {
                TextField("https://...", text: $settings.webURL)
                    .textFieldStyle(.plain)
                    .fachuanFont(.small)
                    .monospacedDigit()
                    .padding(.horizontal, 10)
                    .frame(width: 280, height: 30)
                    .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                            .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                    )
            }
        }

        SettingsGroup(title: "版本与更新") {
            SettingsRow(title: "当前版本", description: "法穿SI Copilot macOS 客户端版本号") {
                Text(AppVersionInfo.current.displayText)
                    .fachuanFont(.body)
                    .monospacedDigit()
                    .foregroundStyle(FachuanColor.foreground)
                    .accessibilityIdentifier("settings.update.currentVersion")
            }

            SettingsRow(title: "自动检查更新", description: "在后台定期检查官方签名版本更新") {
                Toggle("自动检查更新", isOn: Binding(
                    get: { updater.automaticallyChecksForUpdates },
                    set: { updater.setAutomaticallyChecksForUpdates($0) }
                ))
                .labelsHidden()
                .toggleStyle(.switch)
            }

            SettingsRow(
                title: "手动检查更新",
                description: updater.canCheckForUpdates ? "立即查询是否有可用新版本" : "本地开发构建未启用自动更新通道",
                showsDivider: false
            ) {
                Button("检查新版本") {
                    updater.checkForUpdates()
                }
                .controlSize(.small)
                .disabled(!updater.canCheckForUpdates)
            }
        }
    }

    // MARK: - 7. 数据与诊断

    @ViewBuilder
    private var dataContent: some View {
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
                description: settingsNotice ?? "只导出 12 项非敏感外观与行为开关；连接地址、凭据与本地缓存均不会写入文件。"
            ) {
                Button("导出设置…") {
                    exportPortableSettings()
                }
                .controlSize(.small)
            }

            SettingsRow(
                title: "恢复默认设置",
                description: "将 20 项设备偏好恢复为默认值；不会退出登录，也不会删除本地加密缓存与草稿。",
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

    // MARK: - Hotkey & Permissions Helpers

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

    // MARK: - Actions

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

    private func resetSettings() {
        settings.resetToDefaults()
        model.applyAppearance()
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

// MARK: - Editorial Settings Primitives (纯净发丝线排版，零灰框表单感)

private struct SettingsGroup<Content: View>: View {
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

private struct SettingsRow<Trailing: View>: View {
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

private struct SettingsDangerButton: View {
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
private struct PermissionStatusRow<Trailing: View>: View {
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
        case .allowed, .enabled: return FachuanColor.statusGreenFg
        case .notDetermined: return FachuanColor.statusYellowFg
        case .denied, .restricted, .failed: return FachuanColor.statusRedFg
        case .disabled: return FachuanColor.mutedForeground
        }
    }
}
#endif
