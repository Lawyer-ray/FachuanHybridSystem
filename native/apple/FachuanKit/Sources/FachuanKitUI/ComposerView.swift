// 输入区：悬浮圆角卡片（附属薄荷状态条 + `@` 引用 / `/` 命令菜单 + 宽裕多行原生输入 + 28pt 底栏 + 克制免责尾注）。
// 中文输入法 PIT-006：不把裸 Enter 当发送（iOS 只点按钮；macOS 用 ⌘↩）。
// 菜单打开时 Enter 归菜单（选中高亮项）、上下键移动、Esc 关闭——裸 Enter 仍不会发送。
import SwiftUI
import Observation
import UniformTypeIdentifiers
import FachuanKit
#if os(macOS)
import AppKit
#elseif os(iOS)
import PhotosUI
import UIKit
#endif

public struct ComposerView: View {
    @Binding var text: String
    let isStreaming: Bool
    let isEnabled: Bool
    let isSteering: Bool
    let canSteer: Bool
    @Binding var bgMode: Bool
    let onSubmit: (SendMode) -> Void
    let onPreview: (() -> Void)?
    let onStop: () -> Void
    let onPickAttachment: () -> Void
    let mentionCandidates: [MentionCandidate]
    let onMentionQuery: ((String) async -> [MentionCandidate])?
    let onPickMention: ((MentionCandidate) -> Bool)?
    let slashItems: [SlashItem]?
    let skills: [SkillOut]
    let hasSession: Bool
    let compactionEnabled: Bool
    let onCompact: (() -> Void)?
    let onManageSkills: (() -> Void)?
    let outputTokens: Int
    let inputTokens: Int
    let contextUsage: ContextUsage?
    let isCompacting: Bool
    let onPasteAttachment: (@MainActor (OutgoingAttachment) -> Void)?
    let onPasteFileURLs: (@MainActor ([URL]) -> Void)?
    let onPickFolder: (() -> Void)?
    let backends: [BackendOption]
    let selectedBackend: String?
    let selectedModel: String
    let selectedThinkingLevel: String
    let onSelectBackend: ((String) -> Void)?
    let onSelectModel: ((String) -> Void)?
    let onSelectThinkingLevel: ((String) -> Void)?
    let mentionScope: SessionScope?
    let mentionDraftGeneration: String?
    let mentionErrorText: String?
    /// 显式聚焦令牌：父视图递增后由原生编辑器异步拉焦点，不在 onAppear 同步硬抢。
    let focusRequest: UUID?
    /// App 级 `NetworkMonitor` 注入的设备路径状态（不再在 ComposerView 内自建路径监视器）。
    let networkPathStatus: NetworkPathStatus
    /// 最近一次传输失败分类；只影响 `@` 菜单提示，不参与发送校验。
    let transportFailureKind: TransportFailureKind?
    /// 当前会话绑定的案卷 / 委托标题（用于顶部薄荷绿附属状态条）。
    let activeScopeTitle: String?
    /// 首页居中空态下可将免责提示锚定到窗口底边，避免夹在输入框与快捷胶囊之间。
    let showsDisclaimerFooter: Bool
    /// 有效阅读宽度（与消息列同宽；宽屏随 ChatLayout 自动放宽，不再写死 780）。
    let maxContentWidth: CGFloat
    /// 输入区底部右侧速度统计的气泡 key（稳定 id，不随 33ms 文本变化）。
    let turnStatsBubbleID: String?
    let turnStatsDraftKey: DraftKey?
    /// 聊天界面直接加载/切换项目或案件（替代侧栏狭小下拉）。
    let scopeOptions: [ScopeOption]
    let selectedScope: SessionScope
    let onSelectScope: ((SessionScope) -> Void)?
    let localDraftMenus: [ComposerDraftMenuItem]
    let recoverableSendMenus: [ComposerDraftMenuItem]

    @Environment(\.accessibilityReduceMotion) var reduceMotion
    /// 界面字号倍率（App 根注入）：驱动输入框正文/占位/工具栏文字字号；与 `FachuanNativeEditor` 共用。
    @Environment(\.fachuanTextScale) var textScale
    /// App 根按 `store.draftsInMemoryOnly` 注入：为真时输入区顶部提示「草稿仅本次可用」。
    @Environment(\.draftStorageMemoryOnly) var draftStorageMemoryOnly

    /// 当前识别到的 `@` / `/` token（来自原生编辑器的实际选区/光标）
    @State var menuToken: MentionToken?
    /// Esc 关掉的 token 签名（起点 + 查询词）
    @State var dismissedTokenSignature: String?
    @State var mentionItems: [MentionCandidate] = []
    @State var mentionStatus: MentionMenuStatus = .idle
    @State var mentionIndex = 0
    @State var slashIndex = 0
    @State var mentionQueryTask: Task<Void, Never>?
    @State var queryGate = MentionQueryGate()
    @State var editorSelection = ComposerSelection.zero
    @State var editorHeight: CGFloat = ComposerNativeEditor.minHeight
    @State var isEditorFocused = false
    @State var hasMarkedInput = false
    @State var editorBridge = ComposerEditorBridge()
    @State var dictation = SpeechDictationController()
    @State var sendHapticTick = 0
    /// 合并父视图令牌与「提交后归还焦点」的内部令牌，直接喂给 ComposerNativeEditor。
    @State var activeFocusRequest: UUID?
    #if os(iOS)
    @State var pickedPhotos: [PhotosPickerItem] = []
    @State var showDocumentScanner = false
    @State var scannerNotice: String?
    #endif

    public init(
        text: Binding<String>,
        isStreaming: Bool,
        isEnabled: Bool = true,
        isSteering: Bool = false,
        canSteer: Bool = true,
        background: Binding<Bool> = .constant(false),
        onSubmit: @escaping (SendMode) -> Void,
        onPreview: (() -> Void)? = nil,
        onStop: @escaping () -> Void,
        onPickAttachment: @escaping () -> Void,
        mentionCandidates: [MentionCandidate] = [],
        onMentionQuery: ((String) async -> [MentionCandidate])? = nil,
        onPickMention: ((MentionCandidate) -> Bool)? = nil,
        slashItems: [SlashItem]? = nil,
        skills: [SkillOut] = [],
        hasSession: Bool = false,
        compactionEnabled: Bool = true,
        onCompact: (() -> Void)? = nil,
        onManageSkills: (() -> Void)? = nil,
        outputTokens: Int = 0,
        inputTokens: Int = 0,
        contextUsage: ContextUsage? = nil,
        isCompacting: Bool = false,
        onPasteAttachment: (@MainActor (OutgoingAttachment) -> Void)? = nil,
        onPasteFileURLs: (@MainActor ([URL]) -> Void)? = nil,
        onPickFolder: (() -> Void)? = nil,
        backends: [BackendOption] = [],
        selectedBackend: String? = nil,
        selectedModel: String = "",
        selectedThinkingLevel: String = "",
        onSelectBackend: ((String) -> Void)? = nil,
        onSelectModel: ((String) -> Void)? = nil,
        onSelectThinkingLevel: ((String) -> Void)? = nil,
        mentionScope: SessionScope? = nil,
        mentionDraftGeneration: String? = nil,
        mentionErrorText: String? = nil,
        focusRequest: UUID? = nil,
        networkPathStatus: NetworkPathStatus = .unknown,
        transportFailureKind: TransportFailureKind? = nil,
        activeScopeTitle: String? = nil,
        showsDisclaimerFooter: Bool = true,
        maxContentWidth: CGFloat = 780,
        turnStatsBubbleID: String? = nil,
        turnStatsDraftKey: DraftKey? = nil,
        scopeOptions: [ScopeOption] = [],
        selectedScope: SessionScope = .chat,
        onSelectScope: ((SessionScope) -> Void)? = nil,
        localDraftMenus: [ComposerDraftMenuItem] = [],
        recoverableSendMenus: [ComposerDraftMenuItem] = []
    ) {
        self._text = text
        self.isStreaming = isStreaming
        self.isEnabled = isEnabled
        self.isSteering = isSteering
        self.canSteer = canSteer
        self._bgMode = background
        self.onSubmit = onSubmit
        self.onPreview = onPreview
        self.onStop = onStop
        self.onPickAttachment = onPickAttachment
        self.mentionCandidates = mentionCandidates
        self.onMentionQuery = onMentionQuery
        self.onPickMention = onPickMention
        self.slashItems = slashItems
        self.skills = skills
        self.hasSession = hasSession
        self.compactionEnabled = compactionEnabled
        self.onCompact = onCompact
        self.onManageSkills = onManageSkills
        self.outputTokens = outputTokens
        self.inputTokens = inputTokens
        self.contextUsage = contextUsage
        self.isCompacting = isCompacting
        self.onPasteAttachment = onPasteAttachment
        self.onPasteFileURLs = onPasteFileURLs
        self.onPickFolder = onPickFolder
        self.backends = backends
        self.selectedBackend = selectedBackend
        self.selectedModel = selectedModel
        self.selectedThinkingLevel = selectedThinkingLevel
        self.onSelectBackend = onSelectBackend
        self.onSelectModel = onSelectModel
        self.onSelectThinkingLevel = onSelectThinkingLevel
        self.mentionScope = mentionScope
        self.mentionDraftGeneration = mentionDraftGeneration
        self.mentionErrorText = mentionErrorText
        self.focusRequest = focusRequest
        _activeFocusRequest = State(initialValue: focusRequest)
        self.networkPathStatus = networkPathStatus
        self.transportFailureKind = transportFailureKind
        self.activeScopeTitle = activeScopeTitle
        self.showsDisclaimerFooter = showsDisclaimerFooter
        self.maxContentWidth = maxContentWidth
        self.turnStatsBubbleID = turnStatsBubbleID
        self.turnStatsDraftKey = turnStatsDraftKey
        self.scopeOptions = scopeOptions
        self.selectedScope = selectedScope
        self.onSelectScope = onSelectScope
        self.localDraftMenus = localDraftMenus
        self.recoverableSendMenus = recoverableSendMenus
    }

    private var trimmedText: String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var enabledSkillsCount: Int {
        skills.filter { $0.enabled && $0.effective }.count
    }

    /// 组词态：`editorSelection.isMarked` 驱动按钮视觉刷新，`editorBridge.isComposing` 实时读原生（非 @Observable，
    /// 只做保守兜底，不驱动刷新）。两者任一为真都不得发送/插话/追问。
    private var isComposing: Bool {
        hasMarkedInput || editorSelection.isMarked || editorBridge.isComposing
    }

    private var canSend: Bool {
        ComposerCursor.canSend(
            isEnabled: isEnabled,
            isStreaming: isStreaming,
            text: text,
            isSteering: isSteering,
            isMarked: isComposing
        )
    }

    private var canSteerNow: Bool {
        ComposerCursor.canSteerNow(
            isEnabled: isEnabled,
            isStreaming: isStreaming,
            canSteer: canSteer,
            text: text,
            isSteering: isSteering,
            isMarked: isComposing
        )
    }

    /// 按钮与 ⌘↩ 只表达意图。校验、快照交接和失败恢复都由同一个所有者处理。
    private func submit() {
        // PIT-006：IME 组词中（marked text 未上屏）不提交；按钮与 ⌘↩ 共用此入口，实时读原生状态。
        // `editorSelection.isMarked` 是视图侧兜底（`isComposing` 可能因桥接未绑定而拿不到）。
        guard !editorBridge.isComposing, !editorSelection.isMarked else { return }
        if dictation.isRecording { dictation.stop() }
        if isStreaming {
            if canSteerNow {
                sendHapticTick &+= 1
                onSubmit(.steer)
                // 发送后把焦点还给输入框（按钮/⌘↩ 两条路径都覆盖）。
                activeFocusRequest = UUID()
            }
        } else if canSend {
            sendHapticTick &+= 1
            onSubmit(bgMode ? .background : .message)
            activeFocusRequest = UUID()
        }
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let token = activeMenuToken {
                menu(token)
                    .padding(.bottom, FachuanSpacing.xs)
            }
            panel
            if showsDisclaimerFooter {
                ComposerDisclaimerFooter(
                    bgMode: bgMode,
                    outputTokens: outputTokens,
                    inputTokens: inputTokens,
                    turnStatsBubbleID: turnStatsBubbleID,
                    turnStatsDraftKey: turnStatsDraftKey,
                    isStreaming: isStreaming
                )
            }
        }
        .frame(maxWidth: maxContentWidth)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, showsDisclaimerFooter ? FachuanSpacing.lg : 0)
        .padding(.top, showsDisclaimerFooter ? FachuanSpacing.sm : 0)
        .padding(.bottom, showsDisclaimerFooter ? FachuanSpacing.sm : 0)
        .onChange(of: text) { _, _ in refreshMenus(); StreamPacingUI.noteTyping() }
        .onChange(of: editorSelection) { _, _ in refreshMenus() }
        .onChange(of: networkPathStatus) { _, _ in refreshMenus() }
        .onChange(of: transportFailureKind) { _, _ in refreshMenus() }
        .onChange(of: mentionDraftGeneration) { _, _ in queryGate.invalidate(); refreshMenus() }
        .onChange(of: focusRequest) { _, next in
            guard let next, next != activeFocusRequest else { return }
            activeFocusRequest = next
        }
        .onDisappear {
            dictation.stop()
            mentionQueryTask?.cancel()
            queryGate.invalidate()
        }
        #if os(iOS)
        .sensoryFeedback(.impact(flexibility: .soft), trigger: sendHapticTick)
        .onChange(of: pickedPhotos) { _, items in
            guard !items.isEmpty else { return }
            let batch = items
            pickedPhotos = []
            loadPickedPhotos(batch)
        }
        .fullScreenCover(isPresented: $showDocumentScanner) {
            DocumentScannerSheet(
                onScanned: { attachment in
                    showDocumentScanner = false
                    scannerNotice = nil
                    onPasteAttachment?(attachment)
                },
                onError: { message in
                    showDocumentScanner = false
                    scannerNotice = message
                },
                onCancel: {
                    showDocumentScanner = false
                }
            )
            .ignoresSafeArea()
        }
        #endif
        .background { EmptyView() }
        #if os(macOS)
        // 保留 SwiftUI 级粘贴兜底（如编辑器外聚焦时），主路径已由 ComposerNSTextView.paste(_:) 拦截。
        .onPasteCommand(of: [.fileURL, .png, .tiff, .jpeg, .image]) { providers in
            handlePaste(providers)
        }
        #endif
    }

    private var panel: some View {
        VStack(alignment: .leading, spacing: 0) {
            if draftStorageMemoryOnly {
                memoryOnlyNoticeBar
            }
            if let dictationError = dictation.errorMessage, !dictationError.isEmpty {
                dictationErrorBar(dictationError)
            }
            inputField
            toolbar
        }
        .fachuanFloatingCard(
            cornerRadius: FachuanRadius.panel,
            isFocused: isEditorFocused
        )
    }

    /// 草稿仅内存提示：与语音提示条同一套语义色；`memoryOnly == false` 时整个视图不存在。
    private var memoryOnlyNoticeBar: some View {
        HStack(spacing: 6) {
            Image(systemName: "externaldrive.badge.exclamationmark")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.statusYellowFg)
                .accessibilityHidden(true)
            Text(BotComposerInput.memoryOnlyNoticeText)
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.statusYellowFg)
                .lineLimit(2)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(FachuanColor.statusYellowBg)
        .overlay(alignment: .bottom) {
            Rectangle().fill(FachuanColor.borderLight).frame(height: 0.5)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("bot.composer.memoryOnlyNotice")
        .accessibilityLabel(BotComposerInput.memoryOnlyNoticeText)
    }

    // MARK: - 宽裕无框输入区与流式提示

    private var placeholder: String {
        if isStreaming {
            return "继续输入…"
        }
        if bgMode {
            return "后台运行：提交后可离开页面，跑完会在会话里通知你…"
        }
        if mentionScope?.kind == .caseGroup {
            return "在本案中提问，输入 @ 引用材料、/ 调用技能…"
        }
        if mentionScope?.kind == .contract {
            return "在本委托中提问，输入 @ 引用材料、/ 调用技能…"
        }
        return "输入法律问题，@ 引用案卷材料，/ 调用技能…"
    }

    private var inputField: some View {
        ZStack(alignment: .topLeading) {
            if text.isEmpty && !hasMarkedInput && !editorSelection.isMarked {
                Text(placeholder)
                    .fachuanFont(.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.vertical, 2)
                    .allowsHitTesting(false)
                    .accessibilityHidden(true)
            }
            // 原生 NSTextView / UITextView：拿得到真实 UTF-16 选区与 markedText，
            // 才能在中文组词、emoji、多行选区下正确识别 token 与替换区间（PIT-006）。
            ComposerNativeEditor(
                text: $text,
                isEnabled: isEnabled,
                bridge: editorBridge,
                onSelectionChange: { selection in
                    let mirrored = ComposerCursor.mirroredSelection(selection, in: text)
                    if editorSelection != mirrored { editorSelection = mirrored }
                    if hasMarkedInput != mirrored.isMarked { hasMarkedInput = mirrored.isMarked }
                },
                onKey: { key, isMarked in handleNativeKey(key, isMarkedText: isMarked) },
                onHeightChange: { height in
                    let clamped = min(max(height, ComposerNativeEditor.minHeight), ComposerNativeEditor.maxHeight)
                    if abs(clamped - editorHeight) > 0.5 { editorHeight = clamped }
                },
                onFocusChange: { focused in
                    if isEditorFocused != focused { isEditorFocused = focused }
                },
                onMarkedTextChange: { marked in
                    if hasMarkedInput != marked { hasMarkedInput = marked }
                },
                onPasteAttachments: { attachments in
                    guard let onPasteAttachment else { return }
                    for item in attachments { onPasteAttachment(item) }
                },
                onPasteFileURLs: onPasteFileURLs,
                focusRequest: activeFocusRequest,
                textScale: textScale
            )
            .frame(height: editorHeight)
            .accessibilityIdentifier("bot.composer.text")
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 16)
        .padding(.top, 12)
        .padding(.bottom, 6)
        .disabled(!isEnabled)
    }

    /// 原生按键先过 `ComposerCursor.routeKey`：合成态全部交还输入法，Enter / ⌘↩ 提交，Shift+Enter 换行，
    /// 菜单键只作用于菜单，Esc 不触发停止。
    private func handleNativeKey(_ key: ComposerKey, isMarkedText: Bool) -> Bool {
        let token = activeMenuToken
        let route = ComposerCursor.routeKey(key, isMarkedText: isMarkedText, menuOpen: token != nil)
        switch route {
        case .submit:
            submit()
            return true
        case .menuUp:
            if let token { moveSelection(in: token, step: -1) }
            return true
        case .menuDown:
            if let token { moveSelection(in: token, step: 1) }
            return true
        case .menuPick:
            if let token { pickSelection(in: token) }
            return true
        case .menuDismiss:
            dismissMenu()
            return true
        case .insertNewline, .pass:
            return false
        }
    }

    // MARK: - 底栏

    private var availableBackends: [BackendOption] { backends.filter(\.available) }

    private var currentBackend: BackendOption? {
        availableBackends.first { $0.kind == selectedBackend } ?? availableBackends.first
    }

    private var effectiveBackend: String { currentBackend?.kind ?? selectedBackend ?? "" }

    private var modelOptions: [String] { currentBackend?.models ?? [] }

    private var thinkingOptions: [String] {
        let levels = currentBackend?.thinkingLevels ?? []
        return levels.isEmpty ? ["off", "low", "high", "xhigh", "max"] : levels
    }

    private func dictationErrorBar(_ message: String) -> some View {
        HStack(spacing: 6) {
            Image(systemName: "mic.slash")
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.statusYellowFg)
                .accessibilityHidden(true)
            Text(message)
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.statusYellowFg)
                .lineLimit(2)
            Spacer(minLength: 0)
            Button {
                dictation.clearError()
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .frame(width: 20, height: 20)
                    .contentShape(Rectangle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭语音提示")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(FachuanColor.statusYellowBg)
        .overlay(alignment: .bottom) {
            Rectangle().fill(FachuanColor.borderLight).frame(height: 0.5)
        }
    }

    private var toolbar: some View {
        #if os(iOS)
        ComposerToolbar(
            isEnabled: isEnabled,
            isStreaming: isStreaming,
            isSteering: isSteering,
            canSteer: canSteer,
            canSend: canSend,
            canSteerNow: canSteerNow,
            trimmedText: trimmedText,
            bgMode: $bgMode,
            onPickAttachment: onPickAttachment,
            onPickFolder: onPickFolder,
            onManageSkills: onManageSkills,
            enabledSkillsCount: enabledSkillsCount,
            totalSkillsCount: skills.count,
            scopeOptions: scopeOptions,
            selectedScope: selectedScope,
            hasSession: hasSession,
            onSelectScope: onSelectScope,
            localDraftMenus: localDraftMenus,
            recoverableSendMenus: recoverableSendMenus,
            isRecording: dictation.isRecording,
            onToggleDictation: {
                let terms = activeScopeTitle.map { LegalSpeechLexicon.mergedTerms(context: LegalSpeechContext(aliases: [$0])) } ?? []
                dictation.toggle(currentText: text, contextualTerms: terms) { text = $0 }
            },
            pickedPhotos: $pickedPhotos,
            supportsPhotoAttachment: onPasteAttachment != nil,
            supportsDocumentScanner: DocumentScannerSheet.isSupported,
            onOpenDocumentScanner: { showDocumentScanner = true },
            availableBackends: availableBackends,
            currentBackend: currentBackend,
            effectiveBackend: effectiveBackend,
            modelOptions: modelOptions,
            selectedModel: selectedModel,
            thinkingOptions: thinkingOptions,
            selectedThinkingLevel: selectedThinkingLevel,
            onSelectBackend: onSelectBackend,
            onSelectModel: onSelectModel,
            onSelectThinkingLevel: onSelectThinkingLevel,
            contextUsage: contextUsage,
            isCompacting: isCompacting,
            onCompact: onCompact,
            onPreview: onPreview,
            onSubmitNormal: submit,
            onSubmitSteer: {
                if canSteerNow, !editorBridge.isComposing { onSubmit(.steer) }
            },
            onSubmitFollowUp: {
                if canSteerNow, !editorBridge.isComposing { onSubmit(.followUp) }
            },
            onStop: onStop
        )
        #else
        ComposerToolbar(
            isEnabled: isEnabled,
            isStreaming: isStreaming,
            isSteering: isSteering,
            canSteer: canSteer,
            canSend: canSend,
            canSteerNow: canSteerNow,
            trimmedText: trimmedText,
            bgMode: $bgMode,
            onPickAttachment: onPickAttachment,
            onPickFolder: onPickFolder,
            onManageSkills: onManageSkills,
            enabledSkillsCount: enabledSkillsCount,
            totalSkillsCount: skills.count,
            scopeOptions: scopeOptions,
            selectedScope: selectedScope,
            hasSession: hasSession,
            onSelectScope: onSelectScope,
            localDraftMenus: localDraftMenus,
            recoverableSendMenus: recoverableSendMenus,
            isRecording: dictation.isRecording,
            onToggleDictation: {
                let terms = activeScopeTitle.map { LegalSpeechLexicon.mergedTerms(context: LegalSpeechContext(aliases: [$0])) } ?? []
                dictation.toggle(currentText: text, contextualTerms: terms) { text = $0 }
            },
            availableBackends: availableBackends,
            currentBackend: currentBackend,
            effectiveBackend: effectiveBackend,
            modelOptions: modelOptions,
            selectedModel: selectedModel,
            thinkingOptions: thinkingOptions,
            selectedThinkingLevel: selectedThinkingLevel,
            onSelectBackend: onSelectBackend,
            onSelectModel: onSelectModel,
            onSelectThinkingLevel: onSelectThinkingLevel,
            contextUsage: contextUsage,
            isCompacting: isCompacting,
            onCompact: onCompact,
            onPreview: onPreview,
            onSubmitNormal: submit,
            onSubmitSteer: {
                if canSteerNow, !editorBridge.isComposing { onSubmit(.steer) }
            },
            onSubmitFollowUp: {
                if canSteerNow, !editorBridge.isComposing { onSubmit(.followUp) }
            },
            onStop: onStop
        )
        #endif
    }
}

private struct ComposerPreview: View {
    @State private var emptyText = ""
    @State private var draftText = "帮我审查这份合同的违约责任条款"
    @State private var steerText = "顺便查一下这个案子的保全期限"

    var body: some View {
        VStack(spacing: FachuanSpacing.lg) {
            ComposerView(
                text: $emptyText,
                isStreaming: false,
                onSubmit: { _ in },
                onStop: {},
                onPickAttachment: {},
                skills: [
                    SkillOut(key: "s1", name: "contract-review", title: "合同审查", enabled: true),
                    SkillOut(key: "s2", name: "evidence-matrix", title: "证据核对", enabled: true),
                ],
                onManageSkills: {},
                contextUsage: ContextUsage(used: 42000, total: 100000),
                activeScopeTitle: "示例买卖合同纠纷案"
            )
            ComposerView(text: $draftText, isStreaming: false, onSubmit: { _ in }, onStop: {}, onPickAttachment: {})
            ComposerView(
                text: $steerText, isStreaming: true, onSubmit: { _ in }, onStop: {},
                onPickAttachment: {}
            )
        }
        .padding(.vertical)
        .background(FachuanColor.background)
    }
}

#Preview("Composer") {
    ComposerPreview()
}
