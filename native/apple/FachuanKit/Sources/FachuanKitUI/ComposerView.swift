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
    @Binding private var text: String
    private let isStreaming: Bool
    private let isEnabled: Bool
    private let isSteering: Bool
    private let canSteer: Bool
    @Binding private var bgMode: Bool
    private let onSubmit: (SendMode) -> Void
    private let onPreview: (() -> Void)?
    private let onStop: () -> Void
    private let onPickAttachment: () -> Void
    private let mentionCandidates: [MentionCandidate]
    private let onMentionQuery: ((String) async -> [MentionCandidate])?
    private let onPickMention: ((MentionCandidate) -> Bool)?
    private let slashItems: [SlashItem]?
    private let skills: [SkillOut]
    private let hasSession: Bool
    private let compactionEnabled: Bool
    private let onCompact: (() -> Void)?
    private let onManageSkills: (() -> Void)?
    private let outputTokens: Int
    private let inputTokens: Int
    private let contextUsage: ContextUsage?
    private let isCompacting: Bool
    private let onPasteAttachment: (@MainActor (OutgoingAttachment) -> Void)?
    private let onPasteFileURLs: (@MainActor ([URL]) -> Void)?
    private let onPickFolder: (() -> Void)?
    private let backends: [BackendOption]
    private let selectedBackend: String?
    private let selectedModel: String
    private let selectedThinkingLevel: String
    private let onSelectBackend: ((String) -> Void)?
    private let onSelectModel: ((String) -> Void)?
    private let onSelectThinkingLevel: ((String) -> Void)?
    private let mentionScope: SessionScope?
    private let mentionDraftGeneration: String?
    private let mentionErrorText: String?
    /// 显式聚焦令牌：父视图递增后由原生编辑器异步拉焦点，不在 onAppear 同步硬抢。
    private let focusRequest: UUID?
    /// App 级 `NetworkMonitor` 注入的设备路径状态（不再在 ComposerView 内自建路径监视器）。
    private let networkPathStatus: NetworkPathStatus
    /// 最近一次传输失败分类；只影响 `@` 菜单提示，不参与发送校验。
    private let transportFailureKind: TransportFailureKind?
    /// 当前会话绑定的案卷 / 委托标题（用于顶部薄荷绿附属状态条）。
    private let activeScopeTitle: String?
    /// 首页居中空态下可将免责提示锚定到窗口底边，避免夹在输入框与快捷胶囊之间。
    private let showsDisclaimerFooter: Bool
    /// 聊天界面直接加载/切换项目或案件（替代侧栏狭小下拉）。
    private let scopeOptions: [ScopeOption]
    private let selectedScope: SessionScope
    private let onSelectScope: ((SessionScope) -> Void)?

    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    /// 当前识别到的 `@` / `/` token（来自原生编辑器的实际选区/光标）
    @State private var menuToken: MentionToken?
    /// Esc 关掉的 token 签名（起点 + 查询词）
    @State private var dismissedTokenSignature: String?
    @State private var mentionItems: [MentionCandidate] = []
    @State private var mentionStatus: MentionMenuStatus = .idle
    @State private var mentionIndex = 0
    @State private var slashIndex = 0
    @State private var mentionQueryTask: Task<Void, Never>?
    @State private var queryGate = MentionQueryGate()
    @State private var editorSelection = ComposerSelection.zero
    @State private var editorHeight: CGFloat = ComposerNativeEditor.minHeight
    @State private var isEditorFocused = false
    @State private var stripDismissed = false
    @State private var editorBridge = ComposerEditorBridge()
    @State private var dictation = SpeechDictationController()
    @State private var sendHapticTick = 0
    /// 合并父视图令牌与「提交后归还焦点」的内部令牌，直接喂给 ComposerNativeEditor。
    @State private var activeFocusRequest: UUID?
    #if os(iOS)
    @State private var pickedPhotos: [PhotosPickerItem] = []
    @State private var showDocumentScanner = false
    @State private var scannerNotice: String?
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
        scopeOptions: [ScopeOption] = [],
        selectedScope: SessionScope = .chat,
        onSelectScope: ((SessionScope) -> Void)? = nil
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
        self.scopeOptions = scopeOptions
        self.selectedScope = selectedScope
        self.onSelectScope = onSelectScope
    }

    private var trimmedText: String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var enabledSkillsCount: Int {
        skills.filter { $0.enabled && $0.effective }.count
    }

    private var normalizedScopeTitle: String? {
        guard let raw = activeScopeTitle?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty else { return nil }
        return raw
    }

    private var showTopStrip: Bool {
        !stripDismissed && (enabledSkillsCount > 0 || normalizedScopeTitle != nil)
    }

    /// 组词态：`editorSelection.isMarked` 驱动按钮视觉刷新，`editorBridge.isComposing` 实时读原生（非 @Observable，
    /// 只做保守兜底，不驱动刷新）。两者任一为真都不得发送/插话/追问。
    private var isComposing: Bool {
        editorSelection.isMarked || editorBridge.isComposing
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
                    inputTokens: inputTokens
                )
            }
        }
        .frame(maxWidth: 780)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, showsDisclaimerFooter ? FachuanSpacing.lg : 0)
        .padding(.top, showsDisclaimerFooter ? FachuanSpacing.sm : 0)
        .padding(.bottom, showsDisclaimerFooter ? FachuanSpacing.sm : 0)
        .onChange(of: text) { _, _ in refreshMenus() }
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
            if showTopStrip {
                ComposerTopStrip(
                    skills: skills,
                    activeScopeTitle: normalizedScopeTitle,
                    onManageSkills: onManageSkills,
                    onDismiss: {
                        FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.16)) {
                            stripDismissed = true
                        }
                    }
                )
            }
            if let dictationError = dictation.errorMessage, !dictationError.isEmpty {
                dictationErrorBar(dictationError)
            }
            inputField
            if isStreaming {
                hintRow
            }
            toolbar
        }
        .fachuanFloatingCard(
            cornerRadius: FachuanRadius.panel,
            isFocused: isEditorFocused
        )
    }

    // MARK: - 菜单

    /// 正在显示的菜单对应的 token；Esc 关掉的同一个 token 签名不再弹。
    private var activeMenuToken: MentionToken? {
        guard let menuToken else { return nil }
        if let dismissed = dismissedTokenSignature, dismissed == ComposerCursor.tokenSignature(menuToken) { return nil }
        if menuToken.trigger == "@", mentionCandidates.isEmpty, onMentionQuery == nil { return nil }
        return menuToken
    }

    private var slashSourceItems: [SlashItem] {
        if let slashItems { return slashItems }
        return SlashCommand.items(
            skills: skills,
            hasSession: hasSession,
            compactionEnabled: compactionEnabled
        )
    }

    private var visibleSlashItems: [SlashItem] {
        guard let token = activeMenuToken, token.trigger == "/" else { return [] }
        return SlashCommand.filter(slashSourceItems, query: token.query)
    }

    @ViewBuilder
    private func menu(_ token: MentionToken) -> some View {
        if token.trigger == "@" {
            if mentionItems.isEmpty {
                mentionNotice
            } else {
                MentionMenuView(
                    items: mentionItems,
                    selectedIndex: mentionIndex,
                    onHover: { mentionIndex = $0 },
                    onPick: { index in
                        guard mentionItems.indices.contains(index) else { return }
                        pickMention(mentionItems[index], token: token)
                    }
                )
            }
        } else {
            SlashMenuView(
                items: visibleSlashItems,
                selectedIndex: slashIndex,
                onHover: { slashIndex = $0 },
                onPick: { index in
                    let items = visibleSlashItems
                    guard items.indices.contains(index) else { return }
                    pickSlash(items[index], token: token)
                }
            )
        }
    }

    private var mentionNotice: some View {
        let notice = mentionStatus.notice ?? "没有匹配的引用对象 · 试试案件名或文件名"
        let icon: String = {
            switch mentionStatus {
            case .loading: return "magnifyingglass"
            case .offline: return "wifi.slash"
            case .unreachable: return "wifi.exclamationmark"
            case .forbidden: return "lock"
            default: return "at"
            }
        }()
        return HStack(spacing: FachuanSpacing.xs) {
            if case .loading = mentionStatus {
                ProgressView().controlSize(.mini)
            } else {
                Image(systemName: icon)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
            Text(notice)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(2)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .shadow(color: Color.black.opacity(0.08), radius: 6, x: 0, y: 2)
        .accessibilityLabel(notice)
    }

    /// 草稿/选区变化后重新识别 token；`@` 查询 150ms 去抖，并用 query+caret+草稿代次丢弃旧响应。
    private func refreshMenus() {
        mentionQueryTask?.cancel()
        queryGate.invalidate()
        let token = ComposerCursor.token(text: text, selection: editorSelection)
        guard let token else {
            menuToken = nil
            dismissedTokenSignature = nil
            mentionItems = []
            mentionStatus = .idle
            mentionIndex = 0
            slashIndex = 0
            return
        }
        let signature = ComposerCursor.tokenSignature(token)
        if let dismissed = dismissedTokenSignature, dismissed != signature {
            dismissedTokenSignature = nil
        }
        menuToken = token
        guard signature != dismissedTokenSignature else {
            mentionStatus = .idle
            return
        }
        if token.trigger == "@" {
            slashIndex = 0
            if let queryProvider = onMentionQuery {
                mentionItems = []
                mentionIndex = 0
                mentionStatus = .loading(query: token.query)
                let query = token.query
                let caret = token.end
                let start = token.start
                let generation = mentionDraftGeneration
                let scope = mentionScope
                let errorText = mentionErrorText
                let ticket = queryGate.begin(query: query, caretUTF16: caret, draftGeneration: generation)
                mentionQueryTask = Task { @MainActor in
                    try? await Task.sleep(nanoseconds: Mention.queryDebounceNanoseconds)
                    guard !Task.isCancelled else { return }
                    let result = await queryProvider(query)
                    guard !Task.isCancelled,
                          queryGate.accepts(ticket, query: query, caretUTF16: caret, draftGeneration: generation),
                          let live = menuToken,
                          live.trigger == "@", live.start == start, live.query == query, live.end == caret,
                          editorSelection.isCollapsed, editorSelection.location == caret,
                          !editorSelection.isMarked
                    else { return }
                    let ordered = Mention.prioritize(MentionMenuModel.ordered(result), scope: scope)
                    mentionItems = ordered
                    mentionIndex = 0
                    mentionStatus = Mention.menuStatus(
                        candidates: ordered, isOffline: networkPathStatus == .unsatisfied,
                        transportFailure: transportFailureKind, errorText: errorText, query: query
                    )
                }
            } else {
                let filtered = MentionMenuModel.filter(mentionCandidates, query: token.query)
                let ordered = Mention.prioritize(filtered, scope: mentionScope)
                mentionItems = ordered
                mentionIndex = 0
                mentionStatus = Mention.menuStatus(
                    candidates: ordered, isOffline: networkPathStatus == .unsatisfied,
                    transportFailure: transportFailureKind, errorText: mentionErrorText, query: token.query
                )
            }
        } else {
            mentionItems = []
            mentionStatus = .idle
            mentionIndex = 0
            slashIndex = 0
        }
    }

    private func applyInsertion(_ insertion: String, token: MentionToken) {
        if let edit = ComposerCursor.replaceToken(text: text, selection: editorSelection, token: token, with: insertion) {
            text = edit.text
            editorSelection = edit.selection
            editorBridge.requestSelection(edit.selection)
        } else {
            let result = Mention.insert(text: text, token: token, insertText: insertion)
            text = result.text
            let selection = ComposerSelection(location: result.caretUTF16, length: 0)
            editorSelection = selection
            editorBridge.requestSelection(selection)
        }
    }

    private func pickMention(_ candidate: MentionCandidate, token: MentionToken) {
        guard onPickMention?(candidate) != false else { dismissMenu(); return }
        applyInsertion("@\(candidate.label) ", token: token)
        closeMenu()
    }

    private func pickSlash(_ item: SlashItem, token: MentionToken) {
        guard !item.disabled else { return }
        if item.kind == "skill" {
            applyInsertion("/skill:\(item.id) ", token: token)
        } else if item.id == "compact" {
            applyInsertion("", token: token)
            onCompact?()
        } else if item.id == "manage-skills" {
            applyInsertion("", token: token)
            onManageSkills?()
        } else {
            applyInsertion("/\(item.id) ", token: token)
        }
        closeMenu()
    }

    private func closeMenu() {
        mentionQueryTask?.cancel()
        queryGate.invalidate()
        menuToken = nil
        mentionItems = []
        mentionStatus = .idle
        mentionIndex = 0
        slashIndex = 0
        dismissedTokenSignature = nil
    }

    private func dismissMenu() {
        dismissedTokenSignature = ComposerCursor.tokenSignature(menuToken)
        closeMenu(keepDismissed: true)
    }

    private func closeMenu(keepDismissed: Bool) {
        mentionQueryTask?.cancel()
        queryGate.invalidate()
        menuToken = nil
        mentionItems = []
        mentionStatus = .idle
        mentionIndex = 0
        slashIndex = 0
        if !keepDismissed { dismissedTokenSignature = nil }
    }

    private func moveSelection(in token: MentionToken, step: Int) {
        if token.trigger == "@" {
            let count = mentionItems.count
            guard count > 0 else { return }
            mentionIndex = (mentionIndex + step + count) % count
        } else {
            let items = visibleSlashItems
            guard !items.isEmpty else { return }
            var next = slashIndex
            for _ in 0..<items.count {
                next = (next + step + items.count) % items.count
                if !items[next].disabled { break }
            }
            slashIndex = next
        }
    }

    private func pickSelection(in token: MentionToken) {
        if token.trigger == "@" {
            guard mentionItems.indices.contains(mentionIndex) else { return }
            pickMention(mentionItems[mentionIndex], token: token)
        } else {
            let items = visibleSlashItems
            guard items.indices.contains(slashIndex) else { return }
            pickSlash(items[slashIndex], token: token)
        }
    }

    // MARK: - 宽裕无框输入区与流式提示

    private var placeholder: String {
        if isStreaming {
            return canSteer ? "插话：本轮下一段生效…" : "生成中…"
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
            if text.isEmpty {
                Text(placeholder)
                    .font(FachuanType.body)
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
                },
                onKey: { key, isMarked in handleNativeKey(key, isMarkedText: isMarked) },
                onHeightChange: { height in
                    let clamped = min(max(height, ComposerNativeEditor.minHeight), ComposerNativeEditor.maxHeight)
                    if abs(clamped - editorHeight) > 0.5 { editorHeight = clamped }
                },
                onFocusChange: { focused in
                    if isEditorFocused != focused { isEditorFocused = focused }
                },
                onPasteAttachments: { attachments in
                    guard let onPasteAttachment else { return }
                    for item in attachments { onPasteAttachment(item) }
                },
                onPasteFileURLs: onPasteFileURLs,
                focusRequest: activeFocusRequest
            )
            .frame(height: editorHeight)
            .accessibilityIdentifier("bot.composer.text")
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.horizontal, 14)
        .padding(.top, 10)
        .padding(.bottom, 6)
        .disabled(!isEnabled)
    }

    private var hintRow: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Text(canSteer
                ? "生成中 · 插话在本轮下一段生效；追问等本轮结束后再发"
                : "生成中 · 当前后端不支持插话，可等本轮结束后再发")
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 14)
        .padding(.bottom, 4)
    }

    /// 原生按键先过 `ComposerCursor.routeKey`：合成态全部交还输入法，⌘↩ 一次提交，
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
            scopeOptions: scopeOptions,
            selectedScope: selectedScope,
            hasSession: hasSession,
            onSelectScope: onSelectScope,
            isRecording: dictation.isRecording,
            onToggleDictation: {
                dictation.toggle(currentText: text) { transcript in
                    text = transcript
                }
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
            scopeOptions: scopeOptions,
            selectedScope: selectedScope,
            hasSession: hasSession,
            onSelectScope: onSelectScope,
            isRecording: dictation.isRecording,
            onToggleDictation: {
                dictation.toggle(currentText: text) { transcript in
                    text = transcript
                }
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

    // MARK: - iOS 相册加载 & macOS 粘贴兜底

    #if os(iOS)
    private func loadPickedPhotos(_ items: [PhotosPickerItem]) {
        guard let onPasteAttachment else { return }
        Task { @MainActor in
            for (idx, item) in items.enumerated() {
                guard let data = try? await item.loadTransferable(type: Data.self),
                      !data.isEmpty,
                      data.count <= DraftAttachment.maxBytes else { continue }
                let filename = "photo-\(Int(Date().timeIntervalSince1970))-\(idx + 1).jpg"
                onPasteAttachment(OutgoingAttachment(filename: filename, mime: "image/jpeg", data: data))
            }
        }
    }
    #endif

    #if os(macOS)
    /// 剪贴板里的图片或 Finder 文件直接成附件（兜底入口）。
    private func handlePaste(_ providers: [NSItemProvider]) {
        guard let onPasteAttachment else { return }
        for provider in providers {
            if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                Self.loadPastedFileAttachment(from: provider) { payload in
                    guard let payload else { return }
                    Task { @MainActor in onPasteAttachment(payload) }
                }
                continue
            }
            let kind: (identifier: String, ext: String, mime: String)
            if provider.hasItemConformingToTypeIdentifier(UTType.png.identifier) {
                kind = (UTType.png.identifier, "png", "image/png")
            } else if provider.hasItemConformingToTypeIdentifier(UTType.jpeg.identifier) {
                kind = (UTType.jpeg.identifier, "jpg", "image/jpeg")
            } else if provider.hasItemConformingToTypeIdentifier(UTType.tiff.identifier) {
                kind = (UTType.tiff.identifier, "tiff", "image/tiff")
            } else {
                continue
            }
            let filename = "paste-\(Int(Date().timeIntervalSince1970)).\(kind.ext)"
            Self.loadPastedImageAttachment(
                from: provider,
                typeIdentifier: kind.identifier,
                filename: filename,
                mime: kind.mime
            ) { payload in
                guard let payload else { return }
                Task { @MainActor in onPasteAttachment(payload) }
            }
        }
    }

    /// Swift 6：`NSItemProvider` 回调在后台 XPC 队列执行，同步 `nonisolated static` 包装避免继承 `@MainActor` 崩溃且不跨越 async sending 边界。
    nonisolated private static func loadPastedFileAttachment(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (OutgoingAttachment?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            guard let url = item as? URL, url.isFileURL else {
                completion(nil)
                return
            }
            let ext = url.pathExtension.lowercased()
            guard DraftAttachment.allowedExtensions.contains(ext) else {
                completion(nil)
                return
            }
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            guard let data = try? Data(contentsOf: url), !data.isEmpty,
                  data.count <= DraftAttachment.maxBytes else {
                completion(nil)
                return
            }
            completion(OutgoingAttachment(
                filename: url.lastPathComponent,
                mime: Self.mime(for: ext),
                data: data
            ))
        }
    }

    nonisolated private static func loadPastedImageAttachment(
        from provider: NSItemProvider,
        typeIdentifier: String,
        filename: String,
        mime: String,
        completion: @escaping @Sendable (OutgoingAttachment?) -> Void
    ) {
        provider.loadDataRepresentation(forTypeIdentifier: typeIdentifier) { data, _ in
            guard let data, !data.isEmpty, data.count <= DraftAttachment.maxBytes else {
                completion(nil)
                return
            }
            completion(OutgoingAttachment(filename: filename, mime: mime, data: data))
        }
    }

    nonisolated private static func mime(for ext: String) -> String {
        switch ext {
        case "pdf": return "application/pdf"
        case "docx": return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        case "doc": return "application/msword"
        case "png": return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "tif", "tiff": return "image/tiff"
        case "txt": return "text/plain"
        default: return "application/octet-stream"
        }
    }
    #endif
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
