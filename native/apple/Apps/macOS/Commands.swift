import AppKit
import SwiftUI
import FachuanKit
import FachuanKitUI

struct FachuanTabSwitchKey: FocusedValueKey {
    typealias Value = (Bool) -> Void
}

struct FachuanOpenSettingsKey: FocusedValueKey {
    typealias Value = () -> Void
}

extension FocusedValues {
    var fachuanSwitchTab: ((Bool) -> Void)? {
        get { self[FachuanTabSwitchKey.self] }
        set { self[FachuanTabSwitchKey.self] = newValue }
    }

    var fachuanOpenSettings: (() -> Void)? {
        get { self[FachuanOpenSettingsKey.self] }
        set { self[FachuanOpenSettingsKey.self] = newValue }
    }
}

/// macOS 菜单栏命令（主会话在 `FachuanApp` 挂 `.commands { FachuanCommands() }`）。
///
/// 主路径：`@FocusedValue` 读取当前前台窗口 `BotTabView` 注入的命令处理器，只落到该窗口；
/// 处理器不可用时才发定向兜底通知，并带 key window 的窗口令牌，不再无目标全局广播。
///
/// 菜单启用性与标题从当前前台窗口的处理器状态推导（HIG Menus：“Show people when a
/// menu item is unavailable.”；HIG The menu bar：“Ensure that each show/hide item title
/// reflects the current state of the corresponding view.”）：
/// - 「停止生成」只在拿到处理器且处理器报告 `isStreaming` 时可点；`@FocusedValue` 为 nil 时
///   按 key window 是否挂了 Bot 窗口令牌判定（MAC-R1-010：无令牌时 `postFallback` 会静默
///   return，不应显示为可点却无行为）；
/// - 「查找 / 成果区」只在能确认处理器可用时启用（fail-open 属于旧行为，本轮不动）；
/// - 「显示 / 隐藏成果区」标题随 `inspectorOpen` 翻转，键位用 HIG 标准 `⌥⌘I`
///   （Option-Command-I — Display an inspector window.）。
struct FachuanCommands: Commands {
    let settings: SettingsStore
    let model: AppModel
    @FocusedValue(\.fachuanWindowCommands) private var windowCommands
    @FocusedValue(\.fachuanSplitCommands) private var splitCommands
    @FocusedValue(\.fachuanSwitchTab) private var switchTab
    @FocusedValue(\.fachuanOpenSettings) private var openInWindowSettings
    @Environment(\.openWindow) private var openWindow

    /// 显式 init 必须写：结构体含 `private` 的 `@FocusedValue` 属性，合成的 memberwise init 会降为 private。
    init(settings: SettingsStore, model: AppModel) {
        self.settings = settings
        self.model = model
    }

    private var inspectorOpen: Bool { windowCommands?.inspectorOpen ?? false }
    /// 处理器缺失（焦点在非 SwiftUI 视图）时：只有 key window 挂着 Bot 窗口令牌才保持可用
    /// （MAC-R1-010 P3：无令牌时 `postFallback` 会静默 return，不应显示为可点却无行为）。
    private var canStopStreaming: Bool {
        if let windowCommands { return windowCommands.isStreaming }
        return NSApp?.keyWindow?.fachuanWindowToken != nil
    }
    private var canFindInSession: Bool { windowCommands.map { $0.findInSession != nil } ?? true }
    private var canToggleInspector: Bool { windowCommands.map { $0.toggleInspector != nil } ?? true }
    private var canSwitchSplit: Bool {
        guard let width = NSApp?.keyWindow?.frame.width else { return false }
        return width >= fachuanSplitMinimumWidth
    }

    var body: some Commands {
        // App：检查更新 + ⌘, 主窗口内设置。
        CommandGroup(after: .appInfo) {
            Button("检查更新…") {
                AppUpdaterBridge.shared.checkForUpdates()
            }
            .disabled(!AppUpdaterBridge.shared.canCheckForUpdates)
        }

        CommandGroup(replacing: .appSettings) {
            Button("设置…") {
                performOpenSettings()
            }
            .keyboardShortcut(",", modifiers: .command)
        }

        // File：新建（HIG 标准 ⌘N）+ 命令面板（跟随自定义快捷键存储）。
        CommandGroup(replacing: .newItem) {
            Button("新建会话") {
                performNewSession()
            }
            .keyboardShortcut(ShortcutCustomizationStore.shared.keyboardShortcut(for: .newSession))

            Button("新建独立办案窗口") {
                performOpenSecondaryWindow()
            }
            .keyboardShortcut("n", modifiers: [.command, .shift])

            // MAC-03：原生窗口标签页（同组标签写独立 draft_key）。
            Button("新建标签页") {
                performNewTab()
            }
            .keyboardShortcut("t", modifiers: .command)

            Button("命令面板") {
                performOpenCommandPalette()
            }
            .keyboardShortcut(ShortcutCustomizationStore.shared.keyboardShortcut(for: .openOmnibar))

            Button("聚焦会话搜索") {
                performFocusSearch()
            }
            .keyboardShortcut(ShortcutCustomizationStore.shared.keyboardShortcut(for: .focusSearch))
        }

        // File：会话级操作 + 打印 + 离线录音转写。
        CommandGroup(after: .newItem) {
            Button("停止生成") {
                performStopStreaming()
            }
            .keyboardShortcut(ShortcutCustomizationStore.shared.keyboardShortcut(for: .stopGeneration))
            .disabled(!canStopStreaming)

            Divider()

            Button("任务中心") {
                performOpenTaskCenter()
            }
            .keyboardShortcut(ShortcutCustomizationStore.shared.keyboardShortcut(for: .openTaskCenter))

            Button("离线录音转写纪要…") {
                NotificationCenter.default.post(name: .fachuanOpenAudioTranscriber, object: nil)
            }
            .keyboardShortcut("l", modifiers: [.option, .command])

            Divider()

            Button("打印…") {
                performPrintActiveWindow()
            }
            .keyboardShortcut("p", modifiers: .command)
        }

        // Edit：查找属于 Edit 菜单（HIG Keyboards：⌘F / ⌘G / ⇧⌘G）。
        CommandGroup(after: .textEditing) {
            Button("在当前会话查找") {
                performFindInSession()
            }
            .keyboardShortcut(ShortcutCustomizationStore.shared.keyboardShortcut(for: .findInSession))
            .disabled(!canFindInSession)

            Button("查找下一个") {
                NotificationCenter.default.post(name: .fachuanFindNavigate, object: nil, userInfo: ["direction": 1])
            }
            .keyboardShortcut("g", modifiers: .command)
            .disabled(!canFindInSession)

            Button("查找上一个") {
                NotificationCenter.default.post(name: .fachuanFindNavigate, object: nil, userInfo: ["direction": -1])
            }
            .keyboardShortcut("g", modifiers: [.command, .shift])
            .disabled(!canFindInSession)
        }

        // View：成果区开关（动态标题 + 自定义快捷键）+ 顶层标签切换。
        CommandGroup(after: .sidebar) {
            Button(inspectorOpen ? "隐藏成果区" : "显示成果区") {
                performToggleInspector()
            }
            .keyboardShortcut(ShortcutCustomizationStore.shared.keyboardShortcut(for: .toggleInspector))
            .disabled(!canToggleInspector)

            // MAC-03：同窗双会话分屏对照（⌘D / ⌘⇧W）。
            Button(splitCommands?.isSplitEnabled == true ? "退出双会话分屏" : "双会话分屏对照") {
                performToggleSplitConversation()
            }
            .keyboardShortcut("d", modifiers: .command)

            if splitCommands?.isSplitEnabled == true {
                Button("关闭对照分屏") {
                    splitCommands?.exitSplit()
                }
                .keyboardShortcut("w", modifiers: [.command, .shift])
            }

            Divider()

            Button("切换到 Bot") {
                performSwitchTab(isBot: true)
            }
            .keyboardShortcut(ShortcutCustomizationStore.shared.keyboardShortcut(for: .switchToBot))

            Button("切换到 Web") {
                performSwitchTab(isBot: false)
            }
            .keyboardShortcut(ShortcutCustomizationStore.shared.keyboardShortcut(for: .switchToWeb))

            Button("切换到并排") {
                NotificationCenter.default.post(name: .fachuanSwitchTab, object: nil, userInfo: ["tab": "split"])
            }
            .keyboardShortcut("3", modifiers: .command)
            .disabled(!canSwitchSplit)

            Divider()

            Button("置顶当前窗口") {
                performTogglePin()
            }
            .keyboardShortcut("p", modifiers: [.control, .command])
        }

        // View：双屏质证（⌃⌥⌘P，归还系统全屏 ⌃⌘F）+ 界面字号 + 投屏隐身。
        CommandGroup(after: .toolbar) {
            // MAC-18：双屏质证投屏（⌃⌥⌘P，不抢占系统全屏快捷键 ⌃⌘F）。
            Button(CourtroomPresenterController.shared.isPresenting ? "结束双屏质证投屏" : "开启双屏质证投屏") {
                if CourtroomPresenterController.shared.isPresenting {
                    CourtroomPresenterController.shared.stopPresentation()
                } else {
                    _ = CourtroomPresenterController.shared.startPresentation()
                }
            }
            .keyboardShortcut("p", modifiers: [.control, .option, .command])
            .disabled(!CourtroomPresenterController.shared.canEnableDualScreen && !CourtroomPresenterController.shared.isPresenting)

            Divider()

            Button("增大界面字号") {
                settings.textScale = FachuanTextScale.stepped(settings.textScale, by: FachuanTextScale.step)
            }
            .keyboardShortcut("=", modifiers: .command)
            .disabled(settings.textScale >= FachuanTextScale.range.upperBound - 0.001)

            Button("减小界面字号") {
                settings.textScale = FachuanTextScale.stepped(settings.textScale, by: -FachuanTextScale.step)
            }
            .keyboardShortcut("-", modifiers: .command)
            .disabled(settings.textScale <= FachuanTextScale.range.lowerBound + 0.001)

            Button("恢复默认字号") {
                settings.textScale = FachuanTextScale.defaultValue
            }
            .keyboardShortcut("0", modifiers: .command)
            .disabled(FachuanTextScale.isDefault(settings.textScale))

            Divider()

            // MAC-19：线上会议屏幕共享隐身护盾一键开关（⌃⌥⌘H）。
            Button(settings.screenShareStealthEnabled ? "关闭屏幕共享隐身护盾" : "开启屏幕共享隐身护盾") {
                settings.screenShareStealthEnabled.toggle()
            }
            .keyboardShortcut("h", modifiers: [.control, .option, .command])
        }

        // Help：诊断日志导出与快捷键设置跳转。
        CommandGroup(replacing: .help) {
            Button("快捷键与权限设置…") {
                performOpenSettings()
            }
            Button("导出脱敏诊断日志…") {
                performExportDiagnostics()
            }
        }
    }

    private func performNewSession() {
        if let windowCommands {
            windowCommands.newSession()
            return
        }
        postFallback(.fachuanNewSession)
    }

    private func performOpenSecondaryWindow() {
        openWindow(id: "secondary-bot")
    }

    /// MAC-03：新建同组标签页（优先并入当前 key window 的 tabGroup）。
    private func performNewTab() {
        WindowTabbingCoordinator.shared.configure()
        guard let host = NSApp.keyWindow else {
            openWindow(id: "secondary-bot")
            return
        }
        let existing = Set(NSApp.windows.map(ObjectIdentifier.init))
        openWindow(id: "secondary-bot")
        Task { @MainActor in
            for _ in 0..<20 {
                try? await Task.sleep(for: .milliseconds(25))
                if let fresh = NSApp.windows.first(where: {
                    !existing.contains(ObjectIdentifier($0))
                        && $0.identifier?.rawValue.hasPrefix("secondary-bot-AppWindow") == true
                }) {
                    _ = WindowTabbingCoordinator.shared.addTab(to: host, newWindow: fresh)
                    return
                }
            }
        }
    }

    /// MAC-03：切换当前窗口置顶（floating / normal）。
    private func performTogglePin() {
        guard let window = NSApp.keyWindow else { return }
        _ = WindowTabbingCoordinator.shared.togglePin(window: window)
    }

    private func performOpenCommandPalette() {
        if let windowCommands {
            windowCommands.openCommandPalette()
            return
        }
        postFallback(.fachuanOpenCommandPalette)
    }

    private func performFocusSearch() {
        if let focus = windowCommands?.focusSearch {
            focus()
            return
        }
        postFallback(.fachuanFocusSearch)
    }

    private func performFindInSession() {
        if let find = windowCommands?.findInSession {
            find()
            return
        }
        postFallback(.fachuanFindInSession)
    }

    private func performStopStreaming() {
        if let stop = windowCommands?.stopStreaming {
            stop()
            return
        }
        postFallback(.fachuanStopStreaming)
    }

    private func performToggleInspector() {
        if let toggle = windowCommands?.toggleInspector {
            toggle()
            return
        }
        postFallback(.fachuanToggleInspector)
    }

    private func performToggleSplitConversation() {
        if let splitCommands {
            splitCommands.toggleSplit()
            return
        }
        postFallback(.fachuanToggleSplitConversation)
    }

    private func performOpenTaskCenter() {
        if let open = windowCommands?.openTaskCenter {
            open()
            return
        }
        postFallback(.fachuanOpenTaskCenter)
    }

    private func performSwitchTab(isBot: Bool) {
        if let switchTab {
            switchTab(isBot)
            return
        }
        NotificationCenter.default.post(
            name: .fachuanSwitchTab,
            object: nil,
            userInfo: ["tab": isBot ? "bot" : "web"]
        )
    }

    private func performOpenSettings() {
        if let openInWindowSettings {
            openInWindowSettings()
            return
        }
        if let mainWindow = NSApp.windows.first(where: {
            MainWindowMatcher.isMain(windowID: $0.identifier?.rawValue, title: $0.title)
        }) {
            if mainWindow.isMiniaturized { mainWindow.deminiaturize(nil) }
            mainWindow.makeKeyAndOrderFront(nil)
            NSApp.activate()
        } else {
            openWindow(id: "main")
            NSApp.activate()
        }
        // MAC-R1-002：`openWindow(id: "main")` 与通知同一 runloop 时新窗口还没建好，
        // 同步 NotificationCenter.post 会丢；改为持久请求标记，由主窗口 `.onAppear` / `.onChange` 消费一次。
        model.requestOpenSettings()
    }

    private func performPrintActiveWindow() {
        guard let window = NSApp.keyWindow, let view = window.contentView else { return }
        let op = NSPrintOperation(view: view)
        op.showsPrintPanel = true
        op.showsProgressPanel = true
        op.runModal(for: window, delegate: nil, didRun: nil, contextInfo: nil)
    }

    private func performExportDiagnostics() {
        let entries = DiagnosticLogStore.shared.snapshot()
        let lines = entries.map { "[\($0.timestamp)] [\($0.category.rawValue)] [\($0.level.rawValue)] \($0.event.rawValue)" }
        let body = lines.isEmpty ? "暂无诊断日志记录。" : lines.joined(separator: "\n")
        _ = fachuanSaveData(Data(body.utf8), suggestedName: "fachuan-diagnostics.log")
    }

    /// FocusedValue 不可用（如焦点在非 SwiftUI 视图）时的兜底：只发给当前 key window 的 Bot 令牌。
    private func postFallback(_ name: Notification.Name) {
        guard let token = NSApp.keyWindow?.fachuanWindowToken else { return }
        SessionWindowNotification.post(name, windowToken: token)
    }
}
