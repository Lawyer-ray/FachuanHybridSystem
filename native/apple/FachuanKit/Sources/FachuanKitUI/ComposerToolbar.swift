// 底部输入卡片工具栏：28pt 统一底栏、幽灵菜单簇、圆形上下文进度环、高质感发送/停止球与克制免责声明尾注。
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif
#if os(iOS)
import PhotosUI
#endif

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

        @Environment(\.isEnabled) private var isEnabled
        @Environment(\.accessibilityReduceMotion) private var reduceMotion
        @State private var isHovered = false

        var body: some View {
            let shape = RoundedRectangle(cornerRadius: cornerRadius, style: .continuous)
            let fillColor: Color = {
                if let activeFill { return activeFill }
                if configuration.isPressed && isEnabled { return FachuanColor.muted }
                if isHovered && isEnabled { return FachuanColor.muted.opacity(0.85) }
                return Color.clear
            }()

            configuration.label
                .background(fillColor, in: shape)
                .overlay {
                    if let activeBorder {
                        shape.strokeBorder(activeBorder, lineWidth: 0.5)
                    }
                }
                .contentShape(shape)
                .opacity(isEnabled ? (configuration.isPressed ? 0.85 : 1) : 0.4)
                .onHover { isHovered = $0 }
                .animation(reduceMotion ? nil : .easeOut(duration: 0.12), value: isHovered)
        }
    }
}

// MARK: - 幽灵下拉标签（常态无底框，悬停柔灰）

private struct ComposerGhostMenuLabel: View {
    let text: String?
    let icon: String?
    let showChevron: Bool
    let isDisabled: Bool
    let isHighlighted: Bool
    var maxTextWidth: CGFloat? = nil

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var isHovered = false

    var body: some View {
        HStack(spacing: 4) {
            if let icon {
                Image(systemName: icon)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(isHighlighted && !isDisabled ? FachuanColor.foreground : FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
            if let text, !text.isEmpty {
                Text(text)
                    .fachuanFont(.meta)
                    .foregroundStyle(isDisabled ? FachuanColor.mutedForeground : FachuanColor.foreground)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .frame(maxWidth: maxTextWidth, alignment: .leading)
            }
            if showChevron {
                Image(systemName: "chevron.up.chevron.down")
                    .font(.system(size: 8.5, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
        }
        .padding(.horizontal, text == nil ? 6 : 7)
        .frame(height: 28)
        .background(
            isHovered && !isDisabled ? FachuanColor.muted.opacity(0.85) : Color.clear,
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        )
        .contentShape(RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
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
                        .stroke(FachuanColor.border, lineWidth: 2)
                    Circle()
                        .trim(from: 0, to: progress)
                        .stroke(stroke, style: StrokeStyle(lineWidth: 2, lineCap: .round))
                        .rotationEffect(.degrees(-90))
                        .animation(reduceMotion ? nil : .easeOut(duration: 0.25), value: percent)
                }
                .frame(width: 20, height: 20)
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

// MARK: - 28pt 统一底部工具栏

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

    let scopeOptions: [ScopeOption]
    let selectedScope: SessionScope
    let hasSession: Bool
    let onSelectScope: ((SessionScope) -> Void)?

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
                Spacer(minLength: 4)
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

    // MARK: Left Utility Cluster

    private var leftCluster: some View {
        HStack(spacing: 4) {
            // 0. 聊天区直接加载/切换项目或案件
            if let onSelectScope {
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
                            .font(.system(size: 11.5, weight: .medium))
                            .accessibilityHidden(true)
                        Text(scopeButtonLabel)
                            .fachuanFont(.meta, weight: isScopeBound ? .medium : .regular)
                            .lineLimit(1)
                            .truncationMode(.tail)
                        Image(systemName: "chevron.down")
                            .font(.system(size: 8.5, weight: .semibold))
                            .accessibilityHidden(true)
                    }
                    .foregroundStyle(isScopeBound ? FachuanColor.accentPillFg : FachuanColor.mutedForeground)
                    .padding(.horizontal, 8)
                    .frame(height: 28)
                    .frame(maxWidth: 164)
                }
                .buttonStyle(ComposerIconButtonStyle(
                    activeFill: isScopeBound ? FachuanColor.accentPillBg : nil,
                    activeBorder: isScopeBound ? FachuanColor.statusPurple.opacity(0.25) : nil,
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

            // 1. 添加附件
            Button(action: onPickAttachment) {
                Image(systemName: "paperclip")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 28, height: 28)
                    .accessibilityHidden(true)
            }
            .buttonStyle(ComposerIconButtonStyle())
            .disabled(isStreaming || !isEnabled)
            .accessibilityLabel("添加附件")
            .help("添加附件")

            // 2. 文件夹材料
            if let onPickFolder {
                Button(action: onPickFolder) {
                    Image(systemName: "folder")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 28, height: 28)
                        .accessibilityHidden(true)
                }
                .buttonStyle(ComposerIconButtonStyle())
                .disabled(isStreaming || !isEnabled)
                .accessibilityLabel("引用文件夹材料")
                .help("从绑定文件夹里挑文件或目录引用")
            }

            // 3. 技能抽屉（启用技能时薄荷绿柔亮胶囊）
            if let onManageSkills {
                let active = enabledSkillsCount > 0
                Button(action: onManageSkills) {
                    Image(systemName: "sparkles")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(active ? FachuanColor.composerStripFg : FachuanColor.mutedForeground)
                        .frame(width: 28, height: 28)
                        .accessibilityHidden(true)
                }
                .buttonStyle(ComposerIconButtonStyle(
                    activeFill: active ? FachuanColor.composerStripBg : nil,
                    activeBorder: active ? FachuanColor.statusGreen.opacity(0.25) : nil
                ))
                .disabled(!isEnabled)
                .accessibilityLabel(active ? "管理技能（已启用 \(enabledSkillsCount) 项）" : "管理技能")
                .help(active ? "技能管理 · 已启用 \(enabledSkillsCount) 项" : "管理可用技能")
            }

            // 4. iOS 相册 / 扫描仪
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

                if supportsDocumentScanner {
                    Button(action: onOpenDocumentScanner) {
                        Image(systemName: "doc.viewfinder")
                            .font(.system(size: 13, weight: .medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .frame(width: 28, height: 28)
                            .accessibilityHidden(true)
                    }
                    .buttonStyle(ComposerIconButtonStyle())
                    .disabled(controlsDisabled)
                    .accessibilityLabel("扫描纸质合同或证据")
                }
            }
            #endif

            // 5. 语音听写
            Button(action: onToggleDictation) {
                Image(systemName: isRecording ? "mic.fill" : "mic")
                    .font(.system(size: 13, weight: .medium))
                    .foregroundStyle(isRecording ? FachuanColor.statusRedFg : FachuanColor.mutedForeground)
                    .frame(width: 28, height: 28)
                    .accessibilityHidden(true)
            }
            .buttonStyle(ComposerIconButtonStyle(
                activeFill: isRecording ? FachuanColor.statusRedBg : nil,
                activeBorder: isRecording ? FachuanColor.statusRed.opacity(0.28) : nil
            ))
            .disabled(!isEnabled || isStreaming)
            .accessibilityLabel(isRecording ? "停止语音听写" : "语音听写")
            .help(isRecording ? "点击停止语音听写" : "语音听写输入（优先端侧离线识别）")

            // 6. 后台运行模式（关闭时 28×28 纯图标；开启时柔紫胶囊「后台」）
            Button {
                FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.16)) {
                    bgMode.toggle()
                }
            } label: {
                HStack(spacing: 4) {
                    Image(systemName: bgMode ? "clock.fill" : "clock")
                        .font(.system(size: bgMode ? 11.5 : 13, weight: .medium))
                        .accessibilityHidden(true)
                    if bgMode {
                        Text("后台")
                            .fachuanFont(.meta, weight: .medium)
                            .lineLimit(1)
                    }
                }
                .foregroundStyle(bgMode ? FachuanColor.accentPillFg : FachuanColor.mutedForeground)
                .padding(.horizontal, bgMode ? 8 : 0)
                .frame(minWidth: 28, minHeight: 28, maxHeight: 28)
            }
            .buttonStyle(ComposerIconButtonStyle(
                activeFill: bgMode ? FachuanColor.accentPillBg : nil,
                activeBorder: bgMode ? FachuanColor.statusPurple.opacity(0.25) : nil,
                cornerRadius: bgMode ? FachuanRadius.pill : FachuanRadius.ctl
            ))
            .disabled(isStreaming || !isEnabled)
            .accessibilityLabel("后台运行模式")
            .accessibilityValue(bgMode ? "开" : "关")
            .accessibilityIdentifier("bot.composer.background")
            .help(bgMode ? "后台运行已开启：提交的任务在后台执行" : "切换为后台运行：适合要跑几分钟的长任务")
        }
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

    // MARK: Right Action Cluster

    private var pickerCluster: some View {
        HStack(spacing: 4) {
            agentMenu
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
            if let onPreview, !isStreaming, !trimmedText.isEmpty {
                Button(action: onPreview) {
                    Image(systemName: "eye")
                        .font(.system(size: 13, weight: .medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 28, height: 28)
                        .accessibilityHidden(true)
                }
                .buttonStyle(ComposerIconButtonStyle())
                .disabled(!canSend)
                .accessibilityLabel("预览")
                .help("预览本次发送的完整内容")
            }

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
        if onSelectBackend != nil, !availableBackends.isEmpty {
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
                ComposerGhostMenuLabel(
                    text: currentBackend?.label ?? effectiveBackend,
                    icon: nil,
                    showChevron: true,
                    isDisabled: controlsDisabled,
                    isHighlighted: false,
                    maxTextWidth: 96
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
                ComposerGhostMenuLabel(
                    text: selectedModel.isEmpty ? "默认模型" : selectedModel,
                    icon: "cpu",
                    showChevron: true,
                    isDisabled: controlsDisabled,
                    isHighlighted: !selectedModel.isEmpty,
                    maxTextWidth: 148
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
                        if level == selectedThinkingLevel {
                            Label(Self.thinkingLabel(level), systemImage: "checkmark")
                                .labelStyle(.titleAndIcon)
                        } else {
                            Text(Self.thinkingLabel(level))
                        }
                    }
                }
            } label: {
                ComposerGhostMenuLabel(
                    text: hasExplicitLevel ? Self.thinkingLabel(selectedThinkingLevel) : nil,
                    icon: "brain",
                    showChevron: hasExplicitLevel,
                    isDisabled: controlsDisabled,
                    isHighlighted: hasExplicitLevel
                )
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .disabled(controlsDisabled)
            .accessibilityIdentifier("bot.composer.thinking")
            .accessibilityLabel("思考强度：\(Self.thinkingLabel(selectedThinkingLevel))")
            .help("思考强度（当前：\(Self.thinkingLabel(selectedThinkingLevel))）")
        }
    }

    static func thinkingLabel(_ level: String) -> String {
        switch level {
        case "off": return "不思考"
        case "minimal": return "极简"
        case "low": return "低"
        case "medium": return "中"
        case "high": return "高"
        case "xhigh": return "极高"
        case "max": return "最大"
        default: return level.isEmpty ? "默认" : level
        }
    }

    // MARK: Elevated Send / Stop Orb

    @ViewBuilder
    private var actionCluster: some View {
        if isStreaming {
            HStack(spacing: 6) {
                if canSteer, !trimmedText.isEmpty {
                    Button(action: onSubmitSteer) {
                        HStack(spacing: 3) {
                            if isSteering {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "bolt.fill")
                                    .font(.system(size: 9, weight: .semibold))
                                    .accessibilityHidden(true)
                            }
                            Text("插话")
                                .fachuanFont(.meta, weight: .medium)
                        }
                        .foregroundStyle(canSteerNow ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                        .padding(.horizontal, 9)
                        .frame(height: 28)
                        .background(canSteerNow ? FachuanColor.primary : FachuanColor.muted, in: Capsule())
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSteerNow)
                    .accessibilityLabel("插话")
                    .help("插话：当前工具调用结束后、下次模型调用前生效，不改已经生成的输出")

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
                    .help("追问：本轮结束后作为下一轮发送，不改当前这轮")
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
                    canSend ? FachuanColor.primary : FachuanColor.muted,
                    in: Capsule()
                )
                .shadow(
                    color: canSend ? Color.black.opacity(colorScheme == .dark ? 0.32 : 0.14) : Color.clear,
                    radius: 4,
                    x: 0,
                    y: 2
                )
            }
            .buttonStyle(.plain)
            .disabled(!canSend)
            .accessibilityLabel("提交后台任务")
            .accessibilityIdentifier("bot.composer.send")
            .help("提交后台任务（⌘↩）")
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
                            .fill(FachuanColor.muted)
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
            .help("发送（⌘↩）")
        }
    }
}

// MARK: - 卡片下方常驻克制免责声明尾注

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
        HStack(spacing: FachuanSpacing.sm) {
            if turnStatsText == nil {
                Spacer(minLength: 0)
            }

            HStack(spacing: 4) {
                if bgMode {
                    Image(systemName: "clock.badge.checkmark")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(FachuanColor.accentPillFg)
                        .accessibilityHidden(true)
                    Text("后台任务跑完会写入会话通知；高危操作会等你回来审批")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                } else {
                    Image(systemName: "exclamationmark.triangle.fill")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(FachuanColor.statusYellowFg)
                        .accessibilityHidden(true)
                    Text("AI 辅助内容仅供参考，重要法律结论与引用请以原件为准")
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
        .padding(.top, 6)
    }
}
