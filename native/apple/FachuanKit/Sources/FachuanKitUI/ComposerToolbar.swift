// 底部输入卡片工具栏：对齐 Codex / Antigravity 极简克制风格 + 法穿「关联项目」法律工作台特色。
// 左区：`+` 统一菜单（附件/案卷目录/技能管理/后台模式/预览）+「关联项目」胶囊；
// 右区：模型/推理内联文字下拉 + 上下文圆环 + 麦克风 + 悬浮圆形发送/停止球。
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif
#if os(iOS)
import PhotosUI
#endif

/// 收进 `+` 菜单的本地草稿 / 历史未送达恢复条目（避免在输入框上方漂浮碍眼提示）。
public struct ComposerDraftMenuItem: Identifiable {
    public let id: String
    public let title: String
    public let action: () -> Void

    public init(id: String, title: String, action: @escaping () -> Void) {
        self.id = id
        self.title = title
        self.action = action
    }
}

// MARK: - 轻量化悬浮图标按钮样式

struct ComposerIconButtonStyle: ButtonStyle {
    var activeFill: Color? = nil
    var activeBorder: Color? = nil
    var cornerRadius: CGFloat = FachuanRadius.ctl

    func makeBody(configuration: Configuration) -> some View {
        HoverBody(
            configuration: configuration,
            activeFill: activeFill,
            activeBorder: activeBorder,
            cornerRadius: cornerRadius
        )
    }

    private struct HoverBody: View {
        let configuration: Configuration
        let activeFill: Color?
        let activeBorder: Color?
        let cornerRadius: CGFloat

        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        @State private var isHovered = false

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            let fill: Color = {
                if configuration.isPressed { return FachuanColor.sidebarActive }
                if let activeFill { return activeFill }
                if isHovered { return FachuanColor.muted.opacity(0.9) }
                return .clear
            }()

            configuration.label
                .background(fill, in: shape)
                .overlay {
                    if let activeBorder {
                        shape.strokeBorder(activeBorder, lineWidth: 0.75)
                    }
                }
                .contentShape(shape)
                .onHover { isHovered = $0 }
                .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: isHovered)
        }
    }
}

// MARK: - 极简无箭头内联选择器（对齐 Codex「6 Luna 高」克制排版：静默纯文字 + 悬停柔和胶囊，消除冗余下拉箭头）

private struct ComposerInlineMenuLabel: View {
    let title: String
    let isDisabled: Bool
    let isPrimary: Bool
    var isSubtlePill: Bool = false
    var maxTextWidth: CGFloat? = nil

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var isHovered = false

    var body: some View {
        let shape = RoundedRectangle(cornerRadius: isSubtlePill ? FachuanRadius.pill : FachuanRadius.ctl, style: .continuous)
        let labelColor = isDisabled
            ? FachuanColor.mutedForeground
            : (isPrimary ? FachuanColor.foreground : FachuanColor.mutedForeground)
        let pillFill: Color = {
            if isSubtlePill {
                return FachuanColor.muted.opacity(isHovered && !isDisabled ? 1.0 : 0.72)
            }
            return isHovered && !isDisabled ? FachuanColor.muted.opacity(0.85) : Color.clear
        }()

        Text(title)
            .fachuanFont(.meta, weight: isPrimary ? .medium : .regular)
            .foregroundStyle(labelColor)
            .lineLimit(1)
            .truncationMode(.middle)
            .frame(maxWidth: maxTextWidth, alignment: .leading)
            .fixedSize(horizontal: true, vertical: false)
            .padding(.horizontal, isSubtlePill ? 8 : 7)
            .frame(height: isSubtlePill ? 22 : 26)
            .background(pillFill, in: shape)
            .overlay {
                if isSubtlePill {
                    shape.strokeBorder(
                        FachuanColor.border.opacity(isHovered && !isDisabled ? 0.95 : 0.65),
                        lineWidth: 0.6
                    )
                }
            }
            .contentShape(shape)
            .opacity(isDisabled ? 0.55 : 1)
            .onHover { isHovered = $0 }
            .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: isHovered)
    }
}

// MARK: - 圆形上下文用量进度环

struct ContextUsageRing: View {
    let contextUsage: ContextUsage?
    let isCompacting: Bool
    let isStreaming: Bool
    let onCompact: (() -> Void)?

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    private func ringColor(for percent: Int) -> Color {
        if percent >= 90 { return FachuanColor.statusRed }
        if percent >= 70 { return FachuanColor.statusYellow }
        return FachuanColor.mutedForeground
    }

    private func helpText(usage: ContextUsage, percent: Int) -> String {
        if let detail = usage.tokenDetailText {
            return "上下文窗口占用：\(detail)（\(percent)%）· 点击手动压缩上下文"
        }
        return "上下文窗口占用 \(percent)% · 点击手动压缩上下文"
    }

    var body: some View {
        if isCompacting {
            HStack(spacing: 4) {
                ProgressView()
                    .controlSize(.mini)
                Text("压缩中")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            .padding(.horizontal, 6)
            .frame(height: 28)
            .accessibilityElement(children: .combine)
            .accessibilityLabel("正在压缩上下文")
        } else if let usage = contextUsage, let percent = usage.percent {
            let clamped = CGFloat(min(100, max(0, percent))) / 100
            let progress = percent > 0 ? max(clamped, 0.04) : 0
            let stroke = ringColor(for: percent)

            Button {
                onCompact?()
            } label: {
                ZStack {
                    Circle()
                        .stroke(FachuanColor.border, lineWidth: 1.8)
                    Circle()
                        .trim(from: 0, to: progress)
                        .stroke(stroke, style: StrokeStyle(lineWidth: 1.8, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                        .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: percent)
                }
                .frame(width: 17, height: 17)
                .frame(width: 28, height: 28)
            }
            .buttonStyle(ComposerIconButtonStyle())
            .disabled(onCompact == nil || isCompacting || isStreaming)
            .accessibilityIdentifier("bot.composer.context")
            .accessibilityLabel("上下文用量 \(percent)%")
            .accessibilityValue("\(percent)%")
            .help(helpText(usage: usage, percent: percent))
        }
    }
}

// MARK: - 28pt 极简底部工具栏（Codex / Antigravity 节奏 + 法穿项目上下文）

struct ComposerToolbar: View {
    let isEnabled: Bool
    let isStreaming: Bool
    let isSteering: Bool
    let canSteer: Bool
    let canSend: Bool
    let canSteerNow: Bool
    let trimmedText: String
    @Binding var bgMode: Bool

    let onPickAttachment: () -> Void
    let onPickFolder: (() -> Void)?
    let onManageSkills: (() -> Void)?
    let enabledSkillsCount: Int
    let totalSkillsCount: Int

    let scopeOptions: [ScopeOption]
    let selectedScope: SessionScope
    let hasSession: Bool
    let onSelectScope: ((SessionScope) -> Void)?
    let localDraftMenus: [ComposerDraftMenuItem]
    let recoverableSendMenus: [ComposerDraftMenuItem]

    let isRecording: Bool
    let onToggleDictation: () -> Void

    #if os(iOS)
    @Binding var pickedPhotos: [PhotosPickerItem]
    let supportsPhotoAttachment: Bool
    let supportsDocumentScanner: Bool
    let onOpenDocumentScanner: () -> Void
    #endif

    let availableBackends: [BackendOption]
    let currentBackend: BackendOption?
    let effectiveBackend: String
    let modelOptions: [String]
    let selectedModel: String
    let thinkingOptions: [String]
    let selectedThinkingLevel: String
    let onSelectBackend: ((String) -> Void)?
    let onSelectModel: ((String) -> Void)?
    let onSelectThinkingLevel: ((String) -> Void)?

    let contextUsage: ContextUsage?
    let isCompacting: Bool
    let onCompact: (() -> Void)?

    let onPreview: (() -> Void)?
    let onSubmitNormal: () -> Void
    let onSubmitSteer: () -> Void
    let onSubmitFollowUp: () -> Void
    let onStop: () -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showScopePicker = false
    @State private var scopePickerAvailableHeight: CGFloat?
    @State private var isPlusHovered = false

    private var controlsDisabled: Bool { !isEnabled || isStreaming || isSteering }

    private var projectOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "contract" }
    }

    private var caseOptions: [ScopeOption] {
        scopeOptions.filter { $0.kind == "case" }
    }

    private var isScopeBound: Bool {
        selectedScope.kind != .chat && (selectedScope.refId ?? 0) > 0
    }

    private var scopeButtonLabel: String {
        guard isScopeBound else { return "关联项目" }
        let title = selectedScope.title.trimmingCharacters(in: .whitespacesAndNewlines)
        if !title.isEmpty { return title }
        return selectedScope.kind == .caseGroup ? "本案" : "本委托"
    }

    private var scopeButtonIcon: String {
        switch selectedScope.kind {
        case .contract: return "folder.fill"
        case .caseGroup: return "briefcase.fill"
        case .chat: return "briefcase"
        }
    }

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 6) {
                leftCluster
                Spacer(minLength: 8)
                rightCluster
            }
            HStack(spacing: 6) {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 4) {
                        leftCluster
                        pickerCluster
                    }
                    .padding(.trailing, 4)
                }
                trailingActionCluster
            }
        }
        .frame(minHeight: 30)
        .padding(.horizontal, 10)
        .padding(.top, 2)
        .padding(.bottom, 8)
    }

    // MARK: Left Cluster (`+` 统一工具菜单 + 法穿「关联项目」胶囊 + 激活态后台胶囊)

    private var leftCluster: some View {
        HStack(spacing: 4) {
            unifiedPlusMenu
            if let onSelectScope {
                scopePickerButton(onSelectScope: onSelectScope)
            }
            if bgMode {
                activeBackgroundPill
            }
        }
    }

    private var unifiedPlusMenu: some View {
        Menu {
            Button(action: onPickAttachment) {
                Label("添加附件…", systemImage: "paperclip")
            }
            .disabled(isStreaming || !isEnabled)

            if let onPickFolder {
                Button(action: onPickFolder) {
                    Label("引用案卷目录…", systemImage: "folder")
                }
                .disabled(isStreaming || !isEnabled)
            }

            #if os(iOS)
            if supportsDocumentScanner {
                Button(action: onOpenDocumentScanner) {
                    Label("扫描纸质合同或证据", systemImage: "doc.viewfinder")
                }
                .disabled(controlsDisabled)
            }
            #endif

            Divider()

            if let onManageSkills {
                Button(action: onManageSkills) {
                    let skillLabel = totalSkillsCount > 0
                        ? "技能中心（已启用 \(enabledSkillsCount)/\(totalSkillsCount)）"
                        : "技能中心"
                    Label(skillLabel, systemImage: "sparkles")
                }
                .disabled(!isEnabled)
            }

            Button {
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.16)) {
                    bgMode.toggle()
                }
            } label: {
                Label(bgMode ? "关闭后台运行模式" : "开启后台运行模式", systemImage: bgMode ? "clock.fill" : "clock")
            }
            .disabled(isStreaming || !isEnabled)
            .accessibilityIdentifier("bot.composer.background")

            if let onPreview, !isStreaming, !trimmedText.isEmpty {
                Divider()
                Button(action: onPreview) {
                    Label("预览本次发送内容", systemImage: "eye")
                }
                .disabled(!canSend)
            }

            if !localDraftMenus.isEmpty || !recoverableSendMenus.isEmpty {
                Divider()
                if !localDraftMenus.isEmpty {
                    Menu("其他本地草稿（\(localDraftMenus.count)）") {
                        ForEach(localDraftMenus) { item in
                            Button(item.title, action: item.action)
                        }
                    }
                }
                if !recoverableSendMenus.isEmpty {
                    Menu("恢复未送达内容（\(recoverableSendMenus.count)）") {
                        ForEach(recoverableSendMenus) { item in
                            Button(item.title, action: item.action)
                        }
                    }
                }
            }
        } label: {
            Text("+")
                .font(.system(size: 16, weight: .regular))
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: 28, height: 28)
                .background(
                    isPlusHovered ? FachuanColor.muted.opacity(0.9) : Color.clear,
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                )
                .contentShape(RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .onHover { isPlusHovered = $0 }
        .accessibilityLabel("更多输入工具（附件、技能、后台模式）")
        .help("添加附件、引用目录、管理技能或切换后台运行")
    }

    private func scopePickerButton(onSelectScope: @escaping (SessionScope) -> Void) -> some View {
        Button {
            #if os(macOS)
            let window = NSApp.keyWindow ?? NSApp.mainWindow
            let windowHeight = window?.contentLayoutRect.height
            let screenHeight = (window?.screen ?? NSScreen.main)?.visibleFrame.height
            scopePickerAvailableHeight = [windowHeight, screenHeight].compactMap { $0 }.min()
            #endif
            showScopePicker = true
        } label: {
            HStack(spacing: 4) {
                Image(systemName: scopeButtonIcon)
                    .font(.system(size: 11, weight: .medium))
                    .accessibilityHidden(true)
                Text(scopeButtonLabel)
                    .fachuanFont(.meta, weight: isScopeBound ? .medium : .regular)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .frame(maxWidth: 140, alignment: .leading)
                    .fixedSize(horizontal: true, vertical: false)
                Image(systemName: "chevron.down")
                    .font(.system(size: 8.5, weight: .semibold))
                    .accessibilityHidden(true)
            }
            .foregroundStyle(isScopeBound ? FachuanColor.accentPillFg : FachuanColor.mutedForeground)
            .padding(.horizontal, 9)
            .frame(height: 28)
            .fixedSize(horizontal: true, vertical: false)
        }
        .buttonStyle(ComposerIconButtonStyle(
            activeFill: isScopeBound ? FachuanColor.accentPillBg : FachuanColor.muted.opacity(0.65),
            activeBorder: isScopeBound ? FachuanColor.statusPurple.opacity(0.22) : nil,
            cornerRadius: FachuanRadius.pill
        ))
        .disabled(controlsDisabled)
        .accessibilityIdentifier("bot.composer.scope")
        .accessibilityLabel(isScopeBound ? "当前项目：\(scopeButtonLabel)" : "关联项目或案件")
        .help(
            hasSession
                ? "当前归属：\(scopeButtonLabel)。点击可切换其他项目并开启新对话"
                : (isScopeBound ? "已关联「\(scopeButtonLabel)」，点击切换或取消关联" : "选择项目（合同）或案件，关联对应案卷材料与文书目录")
        )
        #if os(macOS)
        .popover(isPresented: $showScopePicker, arrowEdge: .bottom) {
            scopePickerContent(onSelectScope: onSelectScope)
        }
        #else
        .sheet(isPresented: $showScopePicker) {
            scopePickerContent(onSelectScope: onSelectScope)
        }
        #endif
    }

    private var activeBackgroundPill: some View {
        Button {
            FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.16)) {
                bgMode = false
            }
        } label: {
            HStack(spacing: 3) {
                Image(systemName: "clock.fill")
                    .font(.system(size: 10.5, weight: .medium))
                    .accessibilityHidden(true)
                Text("后台")
                    .fachuanFont(.meta, weight: .medium)
                    .lineLimit(1)
                Image(systemName: "xmark")
                    .font(.system(size: 8, weight: .bold))
                    .accessibilityHidden(true)
            }
            .foregroundStyle(FachuanColor.accentPillFg)
            .padding(.horizontal, 8)
            .frame(height: 26)
            .fixedSize(horizontal: true, vertical: false)
        }
        .buttonStyle(ComposerIconButtonStyle(
            activeFill: FachuanColor.accentPillBg,
            activeBorder: FachuanColor.statusPurple.opacity(0.22),
            cornerRadius: FachuanRadius.pill
        ))
        .disabled(isStreaming || !isEnabled)
        .accessibilityLabel("关闭后台运行模式")
        .help("后台运行已开启，点击关闭")
    }

    private func scopePickerContent(onSelectScope: @escaping (SessionScope) -> Void) -> some View {
        ScopePickerSheet(
            projectOptions: projectOptions,
            caseOptions: caseOptions,
            selected: selectedScope,
            onPick: { scope in
                showScopePicker = false
                onSelectScope(scope)
            },
            onCancel: { showScopePicker = false },
            availableHeight: scopePickerAvailableHeight,
            headerTitle: hasSession ? "切换项目（开启新对话）" : "加载项目 / 案件",
            headerSubtitle: hasSession
                ? "当前会话归属保持不变，选择其他项目将开启新草稿"
                : "关联后可使用该项目的案卷材料与文书目录"
        )
    }

    // MARK: Right Cluster (干净文字型模型/推理选择 + 上下文环 + 麦克风 + 发送球)

    private var pickerCluster: some View {
        HStack(spacing: 4) {
            agentMenu
            if onSelectBackend != nil, availableBackends.count > 1, onSelectModel != nil, !modelOptions.isEmpty {
                Rectangle()
                    .fill(FachuanColor.border.opacity(0.8))
                    .frame(width: 1, height: 10)
            }
            modelMenu
            thinkingMenu

            ContextUsageRing(
                contextUsage: contextUsage,
                isCompacting: isCompacting,
                isStreaming: isStreaming,
                onCompact: onCompact
            )
        }
    }

    private var trailingActionCluster: some View {
        HStack(spacing: 4) {
            #if os(iOS)
            if supportsPhotoAttachment {
                PhotosPicker(selection: $pickedPhotos, maxSelectionCount: 5, matching: .images) {
                    Image(systemName: "photo.on.rectangle")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 28, height: 28)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .disabled(controlsDisabled)
                .accessibilityLabel("从相册选择图片")
            }
            #endif

            // 语音听写（对齐 Codex / Antigravity：紧邻发送球左侧）
            Button(action: onToggleDictation) {
                Image(systemName: isRecording ? "mic.fill" : "mic")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(isRecording ? FachuanColor.statusRedFg : FachuanColor.mutedForeground)
                    .frame(width: 28, height: 28)
                    .accessibilityHidden(true)
            }
            .buttonStyle(ComposerIconButtonStyle(
                activeFill: isRecording ? FachuanColor.statusRedBg : nil,
                activeBorder: isRecording ? FachuanColor.statusRed.opacity(0.28) : nil,
                cornerRadius: FachuanRadius.pill
            ))
            .disabled(!isEnabled || isStreaming)
            .accessibilityLabel(isRecording ? "停止语音听写" : "语音听写")
            .help(isRecording ? "点击停止语音听写" : "语音听写输入")

            actionCluster
                .padding(.leading, 2)
        }
    }

    private var rightCluster: some View {
        HStack(spacing: 4) {
            pickerCluster
            trailingActionCluster
        }
    }

    @ViewBuilder
    private var agentMenu: some View {
        if onSelectBackend != nil, availableBackends.count > 1 {
            Menu {
                ForEach(availableBackends) { option in
                    Button {
                        onSelectBackend?(option.kind)
                    } label: {
                        if option.kind == effectiveBackend {
                            Label(option.label, systemImage: "checkmark")
                                .labelStyle(.titleAndIcon)
                        } else {
                            Text(option.label)
                        }
                    }
                }
            } label: {
                ComposerInlineMenuLabel(
                    title: currentBackend?.label ?? effectiveBackend,
                    isDisabled: controlsDisabled,
                    isPrimary: false,
                    maxTextWidth: 88
                )
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .disabled(controlsDisabled)
            .accessibilityIdentifier("bot.composer.agent")
            .accessibilityLabel("Agent")
            .help("选择 Agent")
        }
    }

    @ViewBuilder
    private var modelMenu: some View {
        if onSelectModel != nil, !modelOptions.isEmpty {
            Menu {
                Button {
                    onSelectModel?("")
                } label: {
                    if selectedModel.isEmpty {
                        Label("默认模型", systemImage: "checkmark")
                            .labelStyle(.titleAndIcon)
                    } else {
                        Text("默认模型")
                    }
                }
                ForEach(modelOptions, id: \.self) { model in
                    Button {
                        onSelectModel?(model)
                    } label: {
                        if selectedModel == model {
                            Label(model, systemImage: "checkmark")
                                .labelStyle(.titleAndIcon)
                        } else {
                            Text(model)
                        }
                    }
                }
            } label: {
                ComposerInlineMenuLabel(
                    title: selectedModel.isEmpty ? "默认模型" : selectedModel,
                    isDisabled: controlsDisabled,
                    isPrimary: true,
                    maxTextWidth: 140
                )
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .disabled(controlsDisabled)
            .accessibilityIdentifier("bot.composer.model")
            .accessibilityLabel("模型")
            .help("选择模型")
        }
    }

    @ViewBuilder
    private var thinkingMenu: some View {
        if onSelectThinkingLevel != nil {
            let hasExplicitLevel = !selectedThinkingLevel.isEmpty && selectedThinkingLevel != "off"
            Menu {
                ForEach(thinkingOptions, id: \.self) { level in
                    Button {
                        onSelectThinkingLevel?(level)
                    } label: {
                        if selectedThinkingLevel == level {
                            Label(thinkingLabel(level), systemImage: "checkmark")
                                .labelStyle(.titleAndIcon)
                        } else {
                            Text(thinkingLabel(level))
                        }
                    }
                }
            } label: {
                ComposerInlineMenuLabel(
                    title: hasExplicitLevel ? thinkingShortLabel(selectedThinkingLevel) : "推理",
                    isDisabled: controlsDisabled,
                    isPrimary: hasExplicitLevel,
                    isSubtlePill: hasExplicitLevel,
                    maxTextWidth: 52
                )
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .disabled(controlsDisabled)
            .accessibilityIdentifier("bot.composer.thinking")
            .accessibilityLabel("思考强度：\(thinkingLabel(selectedThinkingLevel))")
            .help("思考强度：\(thinkingLabel(selectedThinkingLevel))")
        }
    }

    private func thinkingLabel(_ level: String) -> String {
        switch level {
        case "": return "默认思考"
        case "off": return "关闭思考"
        case "low": return "轻度思考"
        case "medium": return "中度思考"
        case "high": return "深度思考"
        case "xhigh": return "极深思考"
        case "max": return "最大思考"
        default: return level
        }
    }

    private func thinkingShortLabel(_ level: String) -> String {
        switch level {
        case "low": return "轻度"
        case "medium": return "中度"
        case "high": return "高"
        case "xhigh": return "极深"
        case "max": return "最大"
        default: return level
        }
    }

    // MARK: Send / Stop Orb

    @ViewBuilder
    private var actionCluster: some View {
        if isStreaming {
            HStack(spacing: 4) {
                if canSteer && !trimmedText.isEmpty {
                    Button(action: onSubmitSteer) {
                        Text("插话")
                            .fachuanFont(.meta, weight: .medium)
                            .foregroundStyle(canSteerNow ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                            .padding(.horizontal, 9)
                            .frame(height: 28)
                            .background(
                                canSteerNow ? FachuanColor.primary : FachuanColor.muted,
                                in: Capsule()
                            )
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSteerNow)
                    .accessibilityLabel("插话")
                    .help("插话：当前工具调用结束后、下次模型调用前生效")

                    Button(action: onSubmitFollowUp) {
                        Text("追问")
                            .fachuanFont(.meta)
                            .foregroundStyle(canSteerNow ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .padding(.horizontal, 9)
                            .frame(height: 28)
                            .background(FachuanColor.secondary, in: Capsule())
                            .overlay(Capsule().strokeBorder(FachuanColor.border, lineWidth: 0.75))
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSteerNow)
                    .accessibilityLabel("追问")
                    .help("追问：本轮结束后作为下一轮发送")
                }

                Button(action: onStop) {
                    ZStack {
                        Circle()
                            .fill(FachuanColor.destructiveSolid)
                        Image(systemName: "stop.fill")
                            .font(.system(size: 10, weight: .bold))
                            .foregroundStyle(Color.white)
                            .accessibilityHidden(true)
                    }
                    .frame(width: 30, height: 30)
                    .shadow(
                        color: FachuanColor.destructiveSolid.opacity(colorScheme == .dark ? 0.36 : 0.24),
                        radius: 4,
                        x: 0,
                        y: 2
                    )
                }
                .buttonStyle(.plain)
                .accessibilityLabel("停止生成")
                .help("停止生成（已生成部分会保留）")
            }
        } else if bgMode {
            Button(action: onSubmitNormal) {
                HStack(spacing: 4) {
                    Image(systemName: "tray.and.arrow.up")
                        .font(.system(size: 11, weight: .semibold))
                        .accessibilityHidden(true)
                    Text("后台提交")
                        .fachuanFont(.meta, weight: .medium)
                        .lineLimit(1)
                }
                .foregroundStyle(canSend ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                .padding(.horizontal, 10)
                .frame(height: 28)
                .background(
                    canSend ? FachuanColor.primary : FachuanColor.sidebarActive,
                    in: Capsule()
                )
            }
            .buttonStyle(.plain)
            .disabled(!canSend)
            .accessibilityLabel("提交后台任务")
            .accessibilityIdentifier("bot.composer.send")
            .help("提交后台任务（↵ 发送，⇧↵ 换行）")
        } else {
            Button(action: onSubmitNormal) {
                ZStack {
                    if canSend {
                        Circle()
                            .fill(
                                RadialGradient(
                                    colors: colorScheme == .dark
                                        ? [Color(red: 0.96, green: 0.96, blue: 0.99), FachuanColor.primary]
                                        : [Color(red: 0.25, green: 0.24, blue: 0.34), FachuanColor.primary],
                                    center: UnitPoint(x: 0.32, y: 0.24),
                                    startRadius: 1,
                                    endRadius: 20
                                )
                            )
                            .overlay(
                                Circle()
                                    .strokeBorder(
                                        LinearGradient(
                                            colors: [
                                                Color.white.opacity(colorScheme == .dark ? 0.28 : 0.22),
                                                Color.clear,
                                            ],
                                            startPoint: .topLeading,
                                            endPoint: .bottomTrailing
                                        ),
                                        lineWidth: 0.75
                                    )
                            )
                    } else {
                        Circle()
                            .fill(FachuanColor.sidebarActive)
                    }
                    Image(systemName: "arrow.up")
                        .font(.system(size: 13, weight: .semibold))
                        .foregroundStyle(canSend ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                }
                .frame(width: 30, height: 30)
                .shadow(
                    color: canSend ? Color.black.opacity(colorScheme == .dark ? 0.34 : 0.16) : Color.clear,
                    radius: 4,
                    x: 0,
                    y: 2
                )
            }
            .buttonStyle(.plain)
            .disabled(!canSend)
            .accessibilityLabel("发送")
            .accessibilityIdentifier("bot.composer.send")
            .help("发送（↵ 发送，⇧↵ 换行）")
        }
    }
}

// MARK: - 按需极简尾注（不再常驻黄色警告条；仅后台模式或本轮有用量统计时静默展示）

struct ComposerDisclaimerFooter: View {
    let bgMode: Bool
    let outputTokens: Int
    let inputTokens: Int

    private var turnStatsText: String? {
        guard outputTokens > 0 else { return nil }
        if inputTokens > 0 { return "输出 \(outputTokens) tokens · 输入 \(inputTokens)" }
        return "输出 \(outputTokens) tokens"
    }

    var body: some View {
        if bgMode || turnStatsText != nil {
            HStack(spacing: FachuanSpacing.sm) {
                if bgMode {
                    HStack(spacing: 4) {
                        Image(systemName: "clock.badge.checkmark")
                            .font(.system(size: 10, weight: .medium))
                            .foregroundStyle(FachuanColor.accentPillFg)
                            .accessibilityHidden(true)
                        Text("后台任务完成后将自动通知；高危写回操作仍会等你确认")
                            .fachuanFont(.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }
                }
                Spacer(minLength: 0)
                if let stats = turnStatsText {
                    Text(stats)
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                        .lineLimit(1)
                }
            }
            .padding(.horizontal, 6)
            .padding(.top, 5)
        }
    }
}
