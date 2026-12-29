// 底部输入卡片工具栏：对齐 Codex / Antigravity 极简克制风格 + 法穿「关联项目」法律工作台特色。
// 左区：`+` 统一菜单（附件/案卷目录/技能管理/后台模式/预览）+「关联项目」胶囊；
// 右区（见 `ComposerToolbar+RightControls.swift`）：模型/推理下拉 + 上下文环 + 麦克风 + 发送球。
// 原子控件与尾注见 `ComposerToolbarControls.swift`。
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif
#if os(iOS)
import PhotosUI
#endif

// MARK: - 28pt 极简底部工具栏（Codex / Antigravity 节奏 + 法穿项目上下文）

struct ComposerToolbar: View {
    let isEnabled: Bool
    let isStreaming: Bool
    /// 停止中（耐心窗内）：Stop 圆内显示进度并禁点（见 `ComposerStopSendGlue.swift`）。
    let isStopping: Bool
    /// 刚变形的发送位在误触窗内：发送球禁用并吞点击。
    let isTapGuarded: Bool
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

    @Environment(\.colorScheme) var colorScheme
    @Environment(\.accessibilityReduceMotion) var reduceMotion
    @Environment(\.fachuanTextScale) var textScale
    @Environment(\.fachuanGlobalApproval) var globalApproval
    @Environment(\.fachuanOpenAudioTranscriber) var openAudioTranscriber

    /// 底栏 36–40 高随字号小步放大（Gemini 节奏）。
    var toolbarHeight: CGFloat { FachuanGeometryScale.scaled(32, textScale: textScale) }
    var actionSize: CGFloat { FachuanGeometryScale.scaled(28, textScale: textScale) }
    @State var showScopePicker = false
    @State var scopePickerAvailableHeight: CGFloat?
    @State var isPlusHovered = false
    @State var isUpdatingGlobalApproval = false

    var controlsDisabled: Bool { !isEnabled || isStreaming || isSteering }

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
        .fachuanChromeScale()
        .frame(minHeight: toolbarHeight)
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
            if globalApproval.onSetMode != nil {
                globalApprovalPill
            }
            if bgMode {
                activeBackgroundPill
            }
        }
    }

    private var globalApprovalPill: some View {
        let isAllowAll = globalApproval.mode == .allowAll
        return Button {
            guard let setter = globalApproval.onSetMode, !isUpdatingGlobalApproval else { return }
            let next: GlobalApprovalMode = isAllowAll ? .ask : .allowAll
            isUpdatingGlobalApproval = true
            Task {
                try? await setter(next)
                await MainActor.run { isUpdatingGlobalApproval = false }
            }
        } label: {
            HStack(spacing: 3.5) {
                if isUpdatingGlobalApproval {
                    ProgressView().controlSize(.mini)
                } else {
                    Image(systemName: isAllowAll ? "lock.open.fill" : "checkmark.shield")
                        .font(.system(size: 10.5, weight: .medium))
                        .accessibilityHidden(true)
                }
                Text(globalApproval.mode.shortLabel)
                    .fachuanFont(.meta, weight: isAllowAll ? .semibold : .regular)
                    .lineLimit(1)
            }
            .foregroundStyle(isAllowAll ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
            .padding(.horizontal, 8.5)
            .frame(height: actionSize)
            .fixedSize(horizontal: true, vertical: false)
        }
        .buttonStyle(ComposerIconButtonStyle(
            activeFill: isAllowAll ? FachuanColor.statusYellowBg : FachuanColor.muted.opacity(0.60),
            activeBorder: isAllowAll ? FachuanColor.statusYellowFg.opacity(0.35) : nil,
            cornerRadius: FachuanRadius.pill
        ))
        .disabled(isUpdatingGlobalApproval || !isEnabled)
        .accessibilityIdentifier("bot.composer.approvalMode")
        .accessibilityLabel(isAllowAll ? "当前免审批模式，点击恢复默认审批" : "当前需审批模式，点击放开全部权限")
        .help(
            isAllowAll
                ? "已放开全部常规审批（紧急操作仍保留二次确认）；点击恢复默认需审批"
                : "默认需审批（高危操作会弹窗确认）；点击一键放开全部权限（免审批）"
        )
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

            if let openAudioTranscriber {
                Button(action: openAudioTranscriber) {
                    Label("离线录音转写纪要…", systemImage: "waveform.badge.mic")
                }
                .disabled(!isEnabled)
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
                .frame(width: actionSize, height: actionSize)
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
            .frame(height: actionSize)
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
}
