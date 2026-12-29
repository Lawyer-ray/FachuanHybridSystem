#if os(macOS)
import AppKit
import Combine
import SwiftUI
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
            return ["权限", "授权", "系统设置", "通知", "热键", "麦克风", "语音", "听写", "日历", "提醒", "访达", "云盘", "Safari", "扩展", "permission", "microphone", "speech", "calendar"]
        case .connection:
            return ["连接", "网络", "服务器", "API", "Web", "地址", "URL", "版本", "更新", "Sparkle", "开源许可", "许可", "依赖", "connection", "update", "version", "license"]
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

    @Environment(\.accessibilityReduceMotion) var reduceMotion
    @Environment(\.accessibilityReduceTransparency) var reduceTransparency
    @Environment(\.colorScheme) var colorScheme

    @State var selectedCategory: SettingsCategory = .general
    @State var searchText = ""
    @State var hoveredCategory: SettingsCategory?
    @State var isBackHovered = false

    @State var cacheCleared = false
    @State var cacheResetTask: Task<Void, Never>?
    @State var isClearingCache = false
    @State var showClearCacheConfirm = false
    @State var showWriteBackConfirm = false
    @State var permissions = SettingsPermissionMonitor()
    @State var loginItem = LoginItemController()
    @State var updater = AppUpdaterBridge.shared
    @State var diagnosticNotice: String?
    @State var settingsNotice: String?
    @State var showResetConfirmation = false
    @State var showLockOffConfirm = false
    @State var showBiometricOffConfirm = false
    @State var showLogoutConfirm = false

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

    var userDisplayName: String {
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
        .accessibilityAddTraits(isSelected ? .isSelected : [])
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
        .accessibilityAddTraits(isSelected ? .isSelected : [])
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
                    case .privacy:
                        privacyContent
                        privacySecurityExtensionsContent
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
}
#endif
