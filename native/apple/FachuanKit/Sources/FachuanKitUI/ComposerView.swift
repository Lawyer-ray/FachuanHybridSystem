// 输入区：统一圆角面板（`@` 引用 / `/` 命令菜单 + 多行输入 + 发送/停止/插话 + 底栏状态）。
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
    @State private var editorHeight: CGFloat = 22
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
        transportFailureKind: TransportFailureKind? = nil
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
    }

    private var trimmedText: String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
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
            belowPanel
        }
        .frame(maxWidth: 780)
        .frame(maxWidth: .infinity)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.md)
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
        VStack(alignment: .leading, spacing: 6) {
            inputField
            if isStreaming {
                hintRow
            }
            controlRow
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 8)
        .background(
            FachuanColor.card,
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .shadow(color: Color.black.opacity(0.04), radius: 4, x: 0, y: 2)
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
                Image(systemName: icon).font(FachuanType.meta)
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

    // MARK: - 子视图

    private var hintRow: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Text(canSteer
                ? "生成中 · 插话在本轮下一段生效；追问等本轮结束后再发"
                : "生成中 · 当前后端不支持插话，可等本轮结束后再发")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer()
        }
        .padding(.top, 4)
        .padding(.horizontal, 4)
    }

    private var attachmentButtons: some View {
        HStack(spacing: 2) {
            if let onPickFolder {
                Button(action: onPickFolder) {
                    Image(systemName: "folder")
                        .font(FachuanType.body)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 28, height: 28)
                }
                .buttonStyle(.plain)
                .disabled(isStreaming || !isEnabled)
                .opacity(isStreaming || !isEnabled ? 0.4 : 1)
                .accessibilityLabel("引用文件夹材料")
                .help("从绑定文件夹里挑文件或目录引用")
            }
            attachmentButton
        }
    }

    private var attachmentButton: some View {
        Button(action: onPickAttachment) {
            Image(systemName: "paperclip")
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.mutedForeground)
                .frame(width: 28, height: 28)
        }
        .buttonStyle(.plain)
        .disabled(isStreaming || !isEnabled)
        .opacity(isStreaming || !isEnabled ? 0.4 : 1)
        .accessibilityLabel("添加附件")
    }

    private var placeholder: String {
        if isStreaming {
            return canSteer ? "插话：本轮下一段生效…" : "生成中…"
        }
        if bgMode {
            return "后台运行：提交后可离开页面，跑完会在会话里通知你…"
        }
        if mentionScope?.kind == .caseGroup {
            return "在本案中提问…"
        }
        if mentionScope?.kind == .contract {
            return "在本委托中提问…"
        }
        return "发消息给法穿 Bot…"
    }

    private var inputField: some View {
        ZStack(alignment: .topLeading) {
            if text.isEmpty {
                Text(placeholder)
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.horizontal, 2)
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
                    let clamped = min(max(height, 22), 134)
                    if abs(clamped - editorHeight) > 0.5 { editorHeight = clamped }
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
        .padding(.horizontal, 2)
        .padding(.vertical, 4)
        .disabled(!isEnabled)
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

    // MARK: - 底栏（输入面板内）与面板下状态行

    private var controlsDisabled: Bool { !isEnabled || isStreaming || isSteering }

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

    private var controlRow: some View {
        HStack(spacing: FachuanSpacing.xs) {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 4) {
                    attachmentButtons
                    #if os(iOS)
                    iosCaptureButtons
                    #endif
                    voiceDictationButton
                    agentMenu
                    modelMenu
                    thinkingMenu
                    contextControl
                    bgModeButton
                }
                .padding(.trailing, 4)
            }
            if let onPreview, !isStreaming, !trimmedText.isEmpty {
                Button("预览", action: onPreview)
                    .font(FachuanType.micro)
                    .buttonStyle(.plain)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .disabled(!canSend)
                    .help("预览本次发送的完整内容")
            }
            actionButton
        }
    }

    private var voiceDictationButton: some View {
        Button {
            dictation.toggle(currentText: text) { transcript in
                text = transcript
            }
        } label: {
            Image(systemName: dictation.isRecording ? "mic.fill" : "mic")
                .font(.system(size: 12, weight: .medium))
                .foregroundStyle(dictation.isRecording ? FachuanColor.statusRedFg : FachuanColor.mutedForeground)
                .frame(width: 24, height: 24)
                .background(
                    dictation.isRecording ? FachuanColor.statusRedBg : Color.clear,
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                )
        }
        .buttonStyle(.plain)
        .disabled(!isEnabled || isStreaming)
        .accessibilityLabel(dictation.isRecording ? "停止语音听写" : "语音听写")
        .help(dictation.isRecording ? "点击停止语音听写" : "语音听写输入（优先端侧离线识别）")
    }

    #if os(iOS)
    @ViewBuilder
    private var iosCaptureButtons: some View {
        if onPasteAttachment != nil {
            PhotosPicker(selection: $pickedPhotos, maxSelectionCount: 5, matching: .images) {
                Image(systemName: "photo.on.rectangle")
                    .font(.system(size: 12, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 24, height: 24)
            }
            .buttonStyle(.plain)
            .disabled(controlsDisabled)
            .accessibilityLabel("从相册选择图片")

            if DocumentScannerSheet.isSupported {
                Button {
                    showDocumentScanner = true
                } label: {
                    Image(systemName: "doc.viewfinder")
                        .font(.system(size: 12, weight: .medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(width: 24, height: 24)
                }
                .buttonStyle(.plain)
                .disabled(controlsDisabled)
                .accessibilityLabel("扫描纸质合同或证据")
            }
        }
    }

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

    private func pillLabel(_ text: String, icon: String? = nil) -> some View {
        HStack(spacing: 3) {
            if let icon {
                Image(systemName: icon)
                    .font(FachuanType.micro)
            }
            Text(text)
                .font(FachuanType.meta)
                .lineLimit(1)
            Image(systemName: "chevron.down")
                .font(.system(size: 8, weight: .semibold))
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .foregroundStyle(controlsDisabled ? FachuanColor.mutedForeground : FachuanColor.foreground)
        .padding(.horizontal, 6)
        .padding(.vertical, 4)
        .background(
            FachuanColor.muted.opacity(controlsDisabled ? 0.5 : 1),
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
        )
        .contentShape(Rectangle())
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
                pillLabel(currentBackend?.label ?? effectiveBackend)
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
                pillLabel(selectedModel.isEmpty ? "默认模型" : selectedModel)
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
            Menu {
                ForEach(thinkingOptions, id: \.self) { level in
                    Button {
                        onSelectThinkingLevel?(level)
                    } label: {
                        if level == selectedThinkingLevel {
                            Label(thinkingLabel(level), systemImage: "checkmark")
                                .labelStyle(.titleAndIcon)
                        } else {
                            Text(thinkingLabel(level))
                        }
                    }
                }
            } label: {
                pillLabel(thinkingLabel(selectedThinkingLevel), icon: "brain")
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .fixedSize()
            .disabled(controlsDisabled)
            .accessibilityIdentifier("bot.composer.thinking")
            .accessibilityLabel("思考强度")
            .help("思考强度")
        }
    }

    private func thinkingLabel(_ level: String) -> String {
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

    @ViewBuilder
    private var contextControl: some View {
        if isCompacting {
            HStack(spacing: 3) {
                ProgressView().controlSize(.mini)
                Text("正在压缩上下文…")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .padding(.horizontal, 4)
        } else if let usage = contextUsage, let percent = usage.percent {
            let high = percent >= 80
            Button {
                onCompact?()
            } label: {
                HStack(spacing: 3) {
                    Circle()
                        .fill(high ? FachuanColor.statusYellow : FachuanColor.statusGreen)
                        .frame(width: 6, height: 6)
                    Text("上下文 \(percent)%")
                        .font(FachuanType.meta)
                        .foregroundStyle(high ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
                .padding(.horizontal, 6)
                .padding(.vertical, 4)
                .background(
                    FachuanColor.muted.opacity(0.6),
                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                )
            }
            .buttonStyle(.plain)
            .disabled(onCompact == nil || isCompacting || isStreaming)
            .accessibilityIdentifier("bot.composer.context")
            .help(usage.tokenDetailText.map { "上下文窗口占用：\($0)；点击手动压缩上下文" } ?? "上下文用量暂时未知")
        }
    }

    private var bgModeButton: some View {
        Button {
            bgMode.toggle()
        } label: {
            HStack(spacing: 3) {
                Image(systemName: "clock")
                    .font(FachuanType.micro)
                Text("后台")
                    .font(FachuanType.meta)
            }
            .foregroundStyle(bgMode ? FachuanColor.foreground : FachuanColor.mutedForeground)
            .padding(.horizontal, 6)
            .padding(.vertical, 4)
            .background(
                bgMode ? FachuanColor.secondary : Color.clear,
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
            )
        }
        .buttonStyle(.plain)
        .disabled(isStreaming || !isEnabled)
        .accessibilityLabel("后台运行模式")
        .accessibilityValue(bgMode ? "开" : "关")
        .accessibilityIdentifier("bot.composer.background")
        .help(bgMode ? "后台运行已开启：提交的任务在后台执行" : "切换为后台运行：适合要跑几分钟的长任务")
    }

    @ViewBuilder
    private var belowPanel: some View {
        if bgMode || turnStatsText != nil {
            HStack(spacing: FachuanSpacing.sm) {
                if bgMode {
                    Text("后台任务跑完会写入会话通知；高危操作会等你回来审批。")
                        .lineLimit(1)
                }
                Spacer(minLength: 0)
                if let stats = turnStatsText {
                    Text(stats)
                        .monospacedDigit()
                        .lineLimit(1)
                }
            }
            .font(FachuanType.micro)
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, 4)
            .padding(.top, 6)
        }
    }

    private var turnStatsText: String? {
        guard outputTokens > 0 else { return nil }
        if inputTokens > 0 { return "输出 \(outputTokens) tokens · 输入 \(inputTokens)" }
        return "输出 \(outputTokens) tokens"
    }

    // MARK: - 粘贴图片

    #if os(macOS)
    /// 剪贴板里的图片或 Finder 文件直接成附件（兜底入口）。
    private func handlePaste(_ providers: [NSItemProvider]) {
        guard let onPasteAttachment else { return }
        for provider in providers {
            if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                provider.loadObject(ofClass: NSURL.self) { item, _ in
                    guard let url = item as? URL, url.isFileURL else { return }
                    let ext = url.pathExtension.lowercased()
                    guard DraftAttachment.allowedExtensions.contains(ext) else { return }
                    let scoped = url.startAccessingSecurityScopedResource()
                    defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                    guard let data = try? Data(contentsOf: url), !data.isEmpty,
                          data.count <= DraftAttachment.maxBytes else { return }
                    let payload = OutgoingAttachment(filename: url.lastPathComponent, mime: Self.mime(for: ext), data: data)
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
            provider.loadDataRepresentation(forTypeIdentifier: kind.identifier) { data, _ in
                guard let data, !data.isEmpty, data.count <= DraftAttachment.maxBytes else { return }
                let payload = OutgoingAttachment(filename: filename, mime: kind.mime, data: data)
                Task { @MainActor in
                    onPasteAttachment(payload)
                }
            }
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

    @ViewBuilder
    private var actionButton: some View {
        if isStreaming {
            HStack(spacing: 6) {
                if canSteer, !trimmedText.isEmpty {
                    Button {
                        if canSteerNow, !editorBridge.isComposing { onSubmit(.steer) }
                    } label: {
                        HStack(spacing: 3) {
                            if isSteering {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "bolt.fill")
                                    .font(.system(size: 9, weight: .semibold))
                            }
                            Text("插话")
                                .font(FachuanType.meta)
                        }
                        .foregroundStyle(canSteerNow ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                        .padding(.horizontal, 8)
                        .frame(height: 28)
                        .background(canSteerNow ? FachuanColor.primary : FachuanColor.muted, in: Capsule())
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSteerNow)
                    .accessibilityLabel("插话")
                    .help("插话：当前工具调用结束后、下次模型调用前生效，不改已经生成的输出")

                    Button {
                        if canSteerNow, !editorBridge.isComposing { onSubmit(.followUp) }
                    } label: {
                        Text("追问")
                            .font(FachuanType.meta)
                            .foregroundStyle(canSteerNow ? FachuanColor.foreground : FachuanColor.mutedForeground)
                            .padding(.horizontal, 8)
                            .frame(height: 28)
                            .background(FachuanColor.secondary, in: Capsule())
                            .overlay(Capsule().stroke(FachuanColor.border, lineWidth: 1))
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSteerNow)
                    .accessibilityLabel("追问")
                    .help("追问：本轮结束后作为下一轮发送，不改当前这轮")
                }

                Button(action: onStop) {
                    HStack(spacing: 3) {
                        Image(systemName: "stop.fill")
                            .font(.system(size: 9, weight: .bold))
                        Text("停止")
                            .font(FachuanType.meta.weight(.medium))
                    }
                    .foregroundStyle(Color.white)
                    .padding(.horizontal, 10)
                    .frame(height: 28)
                    .background(FachuanColor.destructiveSolid, in: Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("停止生成")
                .help("停止生成（已生成部分会保留）")
            }
        } else {
            Button(action: submit) {
                HStack(spacing: 4) {
                    Image(systemName: bgMode ? "tray.and.arrow.up" : "arrow.up")
                        .font(.system(size: 11, weight: .bold))
                    Text(bgMode ? "提交后台任务" : "发送")
                        .font(FachuanType.meta.weight(.medium))
                        .lineLimit(1)
                }
                .foregroundStyle(canSend ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                .padding(.horizontal, 10)
                .frame(height: 28)
                .background(canSend ? FachuanColor.primary : FachuanColor.muted, in: Capsule())
            }
            .buttonStyle(.plain)
            .disabled(!canSend)
            .accessibilityLabel(bgMode ? "提交后台任务" : "发送")
            .accessibilityIdentifier("bot.composer.send")
            .help(bgMode ? "提交后台任务（⌘↩）" : "发送（⌘↩）")
        }
    }
}

// MARK: - 原生输入适配（PIT-006）

/// 父视图向原生编辑器下达「替换后把光标放到这里」的最小桥。
@MainActor
final class ComposerEditorBridge {
    #if os(macOS)
    weak var textView: NSTextView?
    #elseif os(iOS)
    weak var textView: UITextView?
    #endif
    private var pendingSelection: ComposerSelection?

    /// 原生编辑器当前是否处于 IME 组词态（实时读原生，不缓存；bridge 非 @Observable，不能用于驱动视图刷新）。
    var isComposing: Bool {
        #if os(macOS)
        textView?.hasMarkedText() ?? false
        #elseif os(iOS)
        textView?.markedTextRange != nil
        #endif
    }

    /// 只登记待应用选区；由 `updateNSView`/`updateUIView` 在同步完新正文后消费，
    /// 避免在 `tv.string` 尚未更新时直接设选区、随后又被外部同步覆盖回文末。
    func requestSelection(_ selection: ComposerSelection) {
        pendingSelection = selection
    }

    func consumePendingSelection() -> ComposerSelection? {
        defer { pendingSelection = nil }
        return pendingSelection
    }
}

#if os(macOS)
private extension ComposerKey {
    static func from(event: NSEvent) -> ComposerKey {
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        let isReturn = event.keyCode == 36 || event.keyCode == 76
        if isReturn {
            return flags.contains(.command) ? .commandReturn : .returnKey
        }
        if flags.contains(.command) { return .other }
        switch Int(event.keyCode) {
        case 126: return .upArrow
        case 125: return .downArrow
        case 53: return .escape
        default: return .other
        }
    }
}

private final class ComposerNSTextView: NSTextView {
    var onKey: ((ComposerKey) -> Bool)?
    var onPasteAttachments: (([OutgoingAttachment]) -> Void)?
    var onPasteFileURLs: (([URL]) -> Void)?

    /// 文本色是动态 NSColor；系统外观 / 高对比度切换后重设并重绘。
    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        textColor = NSColor(FachuanColor.foreground)
        needsDisplay = true
    }

    override func keyDown(with event: NSEvent) {
        if let onKey, onKey(.from(event: event)) { return }
        super.keyDown(with: event)
    }

    override func paste(_ sender: Any?) {
        let pb = NSPasteboard.general
        // 1) Finder / 微信里 ⌘C 复制的本地文件直贴为附件（全量交壳层预检，被拒文件会弹提示而非回落贴文件名）
        if let urls = pb.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL],
           !urls.isEmpty {
            let fileURLs = urls.filter(\.isFileURL)
            if !fileURLs.isEmpty {
                if let onPasteFileURLs {
                    onPasteFileURLs(fileURLs)
                    return
                }
                if let onPasteAttachments {
                    var loaded: [OutgoingAttachment] = []
                    for url in fileURLs {
                        let ext = url.pathExtension.lowercased()
                        guard DraftAttachment.allowedExtensions.contains(ext) else { continue }
                        let scoped = url.startAccessingSecurityScopedResource()
                        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
                        if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize),
                           size > DraftAttachment.maxBytes { continue }
                        guard let data = try? Data(contentsOf: url), !data.isEmpty,
                              data.count <= DraftAttachment.maxBytes else { continue }
                        loaded.append(OutgoingAttachment(filename: url.lastPathComponent, mime: Self.mime(for: ext), data: data))
                    }
                    if !loaded.isEmpty {
                        onPasteAttachments(loaded)
                        return
                    }
                }
            }
        }
        // 2) 剪贴板位图（截图：PNG / TIFF / JPEG）；有纯文本时优先让系统粘贴文本
        let hasText = pb.string(forType: .string)?.isEmpty == false
        if !hasText, let onPasteAttachments {
            let candidates: [(NSPasteboard.PasteboardType, String, String)] = [
                (.png, "png", "image/png"),
                (.tiff, "tiff", "image/tiff"),
                (NSPasteboard.PasteboardType("public.jpeg"), "jpg", "image/jpeg"),
            ]
            for (type, ext, mime) in candidates {
                if let data = pb.data(forType: type), !data.isEmpty, data.count <= DraftAttachment.maxBytes {
                    let filename = "paste-\(Int(Date().timeIntervalSince1970)).\(ext)"
                    onPasteAttachments([OutgoingAttachment(filename: filename, mime: mime, data: data)])
                    return
                }
            }
        }
        super.paste(sender)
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
}

private final class ComposerNSScrollView: NSScrollView {
    override func layout() {
        super.layout()
        guard let documentView else { return }
        var frame = documentView.frame
        let width = contentSize.width
        if abs(frame.size.width - width) > 0.5 {
            frame.size.width = width
            documentView.frame = frame
        }
    }
}

private struct ComposerNativeEditor: NSViewRepresentable {
    @Binding var text: String
    let isEnabled: Bool
    let bridge: ComposerEditorBridge
    let onSelectionChange: (ComposerSelection) -> Void
    let onKey: (ComposerKey, Bool) -> Bool
    let onHeightChange: (CGFloat) -> Void
    var onPasteAttachments: (([OutgoingAttachment]) -> Void)? = nil
    var onPasteFileURLs: (([URL]) -> Void)? = nil
    var focusRequest: UUID? = nil

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> ComposerNSScrollView {
        let scroll = ComposerNSScrollView()
        scroll.drawsBackground = false
        scroll.borderType = .noBorder
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        scroll.hasHorizontalScroller = false

        let tv = ComposerNSTextView(frame: .zero)
        tv.delegate = context.coordinator
        tv.isRichText = false
        tv.isEditable = isEnabled
        tv.isSelectable = true
        tv.drawsBackground = false
        tv.font = .systemFont(ofSize: 13)
        tv.textColor = NSColor(FachuanColor.foreground)
        tv.textContainerInset = NSSize(width: 0, height: 2)
        tv.textContainer?.lineFragmentPadding = 0
        tv.isVerticallyResizable = true
        tv.isHorizontallyResizable = false
        tv.autoresizingMask = [.width]
        tv.textContainer?.widthTracksTextView = true
        tv.isAutomaticQuoteSubstitutionEnabled = false
        tv.isAutomaticDashSubstitutionEnabled = false
        tv.isAutomaticTextReplacementEnabled = false
        tv.allowsUndo = true
        scroll.documentView = tv

        context.coordinator.textView = tv
        bridge.textView = tv
        tv.onKey = { [weak coordinator = context.coordinator] key in
            coordinator?.handleKey(key) ?? false
        }
        tv.onPasteAttachments = { [weak coordinator = context.coordinator] items in
            coordinator?.parent.onPasteAttachments?(items)
        }
        tv.onPasteFileURLs = { [weak coordinator = context.coordinator] urls in
            coordinator?.parent.onPasteFileURLs?(urls)
        }
        context.coordinator.reportSelectionSoon()
        context.coordinator.reportHeightSoon()
        context.coordinator.requestFocusIfNeeded()
        return scroll
    }

    func updateNSView(_ scroll: ComposerNSScrollView, context: Context) {
        context.coordinator.parent = self
        guard let tv = scroll.documentView as? ComposerNSTextView else { return }
        tv.isEditable = isEnabled
        tv.isSelectable = isEnabled
        let length = (text as NSString).length
        if tv.string != text {
            // PIT-006：中文/日文输入法组词态不得从外部覆盖 tv.string，防止打断未上屏候选。
            guard !tv.hasMarkedText() else { return }
            context.coordinator.isApplyingExternal = true
            tv.string = text
            if let pending = bridge.consumePendingSelection() {
                tv.setSelectedRange(ComposerCursor.clampedRange(pending.range, utf16Length: length))
            } else {
                tv.setSelectedRange(NSRange(location: length, length: 0))
            }
            context.coordinator.isApplyingExternal = false
            context.coordinator.reportSelectionSoon()
        } else if let pending = bridge.consumePendingSelection() {
            context.coordinator.isApplyingExternal = true
            tv.setSelectedRange(ComposerCursor.clampedRange(pending.range, utf16Length: length))
            context.coordinator.isApplyingExternal = false
            context.coordinator.reportSelectionSoon()
        }
        context.coordinator.reportHeightSoon()
        context.coordinator.requestFocusIfNeeded()
    }

    @MainActor
    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: ComposerNativeEditor
        weak var textView: ComposerNSTextView?
        var isApplyingExternal = false
        private var lastHeight: CGFloat = 0
        private var focusGate = ComposerFocusGate()
        private var focusTask: Task<Void, Never>?
        private var focusTaskToken: UUID?
        private var needsFocusRecheck = false

        init(_ parent: ComposerNativeEditor) { self.parent = parent }

        /// 显式 focus token → 异步拉焦点：等首帧入窗/窗口变 key/SwiftUI 提交完成，不 onAppear 硬抢。
        func requestFocusIfNeeded() {
            guard focusTask == nil else {
                // 旧任务仍在跑：只有令牌换了才需要在任务结束后复查，避免同令牌反复空转。
                if parent.focusRequest != focusTaskToken { needsFocusRecheck = true }
                return
            }
            guard focusGate.wantsFocus(
                token: parent.focusRequest,
                isEnabled: parent.isEnabled,
                hasMarkedText: textView?.hasMarkedText() ?? false
            ) else { return }
            focusTaskToken = parent.focusRequest
            focusTask = Task { @MainActor [weak self] in
                await self?.applyFocusWhenReady()
                guard let self else { return }
                self.focusTask = nil
                self.focusTaskToken = nil
                if self.needsFocusRecheck {
                    self.needsFocusRecheck = false
                    self.requestFocusIfNeeded()
                }
            }
        }

        private func applyFocusWhenReady() async {
            var windowWasReady = false
            // 首帧窗口可能尚未 key、或刚关闭 sheet：25 次尝试 / 24×60ms≈1.44s（旧 420ms 在冷启动/退场动画下不够）。
            for attempt in 0..<ComposerFocusGate.retryAttemptLimit {
                if attempt > 0 {
                    try? await Task.sleep(for: .milliseconds(ComposerFocusGate.retryIntervalMilliseconds))
                    if Task.isCancelled { return }
                }
                guard let tv = textView,
                      focusGate.wantsFocus(
                        token: parent.focusRequest,
                        isEnabled: parent.isEnabled,
                        hasMarkedText: tv.hasMarkedText()
                      ) else { return }
                guard let window = tv.window else { continue }
                // 模态 sheet / 窗口尚未 key：继续等（冷启动窗口变 key、关闭查找 sheet 退场动画都可能 >420ms）。
                guard window.attachedSheet == nil, window.isKeyWindow else { continue }
                windowWasReady = true
                if window.firstResponder === tv || window.makeFirstResponder(tv) {
                    focusGate.markHandled(parent.focusRequest)
                    return
                }
            }
            // 只有「窗口已 key 但 makeFirstResponder 失败」才消费令牌；窗口一直没 key 或组词中保留令牌，
            // 等窗口变 key / 下次视图更新再重试，且不会在其他窗口抢焦点。
            focusGate.finishRetryBudget(
                token: parent.focusRequest,
                windowWasReady: windowWasReady,
                hasMarkedText: textView?.hasMarkedText() ?? false
            )
        }

        func textDidChange(_ notification: Notification) {
            guard !isApplyingExternal, let textView else { return }
            if parent.text != textView.string { parent.text = textView.string }
            reportSelection()
            reportHeightSoon()
        }

        func textViewDidChangeSelection(_ notification: Notification) {
            guard !isApplyingExternal else { return }
            reportSelectionSoon()
        }

        func reportSelection() {
            guard let textView else { return }
            let selection = ComposerSelection(
                range: textView.selectedRange(),
                isMarked: textView.hasMarkedText()
            )
            parent.onSelectionChange(selection)
        }

        func reportSelectionSoon() {
            Task { @MainActor [weak self] in self?.reportSelection() }
        }

        func reportHeightSoon() {
            Task { @MainActor [weak self] in self?.reportHeight() }
        }

        private func reportHeight() {
            guard let textView else { return }
            let height: CGFloat
            if let layoutManager = textView.layoutManager, let container = textView.textContainer {
                layoutManager.ensureLayout(for: container)
                height = layoutManager.usedRect(for: container).height + textView.textContainerInset.height * 2
            } else {
                let lines = min(7, max(1, textView.string.components(separatedBy: "\n").count))
                height = CGFloat(lines) * 17 + textView.textContainerInset.height * 2
            }
            let clamped = min(max(ceil(height), 22), 134)
            guard abs(clamped - lastHeight) > 0.5 else { return }
            lastHeight = clamped
            parent.onHeightChange(clamped)
        }

        func handleKey(_ key: ComposerKey) -> Bool {
            guard let textView else { return false }
            let handled = parent.onKey(key, textView.hasMarkedText())
            if handled { reportSelectionSoon(); reportHeightSoon() }
            return handled
        }
    }
}
#elseif os(iOS)
private final class ComposerUITextView: UITextView {
    var onKey: ((ComposerKey, Bool) -> Bool)?

    override var keyCommands: [UIKeyCommand]? {
        var commands = super.keyCommands ?? []
        let up = UIKeyCommand(input: UIKeyCommand.inputUpArrow, modifierFlags: [], action: #selector(handleUp))
        let down = UIKeyCommand(input: UIKeyCommand.inputDownArrow, modifierFlags: [], action: #selector(handleDown))
        let escape = UIKeyCommand(input: UIKeyCommand.inputEscape, modifierFlags: [], action: #selector(handleEscape))
        let submit = UIKeyCommand(input: "\r", modifierFlags: .command, action: #selector(handleCommandReturn))
        commands.append(contentsOf: [up, down, escape, submit])
        return commands
    }

    private var isMarked: Bool { markedTextRange != nil }

    @objc private func handleUp() { _ = onKey?(.upArrow, isMarked) }
    @objc private func handleDown() { _ = onKey?(.downArrow, isMarked) }
    @objc private func handleEscape() { _ = onKey?(.escape, isMarked) }
    @objc private func handleCommandReturn() { _ = onKey?(.commandReturn, isMarked) }
}

private struct ComposerNativeEditor: UIViewRepresentable {
    @Binding var text: String
    let isEnabled: Bool
    let bridge: ComposerEditorBridge
    let onSelectionChange: (ComposerSelection) -> Void
    let onKey: (ComposerKey, Bool) -> Bool
    let onHeightChange: (CGFloat) -> Void
    var onPasteAttachments: (([OutgoingAttachment]) -> Void)? = nil
    var onPasteFileURLs: (([URL]) -> Void)? = nil
    var focusRequest: UUID? = nil

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> ComposerUITextView {
        let tv = ComposerUITextView()
        tv.delegate = context.coordinator
        tv.backgroundColor = .clear
        tv.isEditable = isEnabled
        tv.isSelectable = true
        tv.isScrollEnabled = false
        tv.font = .systemFont(ofSize: 13)
        tv.textColor = UIColor(FachuanColor.foreground)
        tv.textContainerInset = UIEdgeInsets(top: 2, left: 0, bottom: 2, right: 0)
        tv.textContainer.lineFragmentPadding = 0
        tv.autocorrectionType = .no
        tv.smartQuotesType = .no
        tv.smartDashesType = .no
        context.coordinator.textView = tv
        bridge.textView = tv
        tv.onKey = { [weak coordinator = context.coordinator] key, marked in
            coordinator?.handleKey(key, isMarked: marked) ?? false
        }
        context.coordinator.reportSelectionSoon()
        context.coordinator.reportHeightSoon()
        context.coordinator.requestFocusIfNeeded()
        return tv
    }

    func updateUIView(_ tv: ComposerUITextView, context: Context) {
        context.coordinator.parent = self
        tv.isEditable = isEnabled
        tv.isSelectable = isEnabled
        let length = (text as NSString).length
        let marked = tv.markedTextRange != nil
        if tv.text != text {
            guard !marked else { return }
            context.coordinator.isApplyingExternal = true
            tv.text = text
            context.coordinator.isApplyingExternal = false
            if let pending = bridge.consumePendingSelection() {
                tv.selectedRange = ComposerCursor.clampedRange(pending.range, utf16Length: length)
            } else {
                tv.selectedRange = NSRange(location: length, length: 0)
            }
            context.coordinator.reportSelectionSoon()
        } else if let pending = bridge.consumePendingSelection() {
            tv.selectedRange = ComposerCursor.clampedRange(pending.range, utf16Length: length)
            context.coordinator.reportSelectionSoon()
        }
        context.coordinator.reportHeightSoon()
        context.coordinator.requestFocusIfNeeded()
    }

    @MainActor
    final class Coordinator: NSObject, UITextViewDelegate {
        var parent: ComposerNativeEditor
        weak var textView: ComposerUITextView?
        var isApplyingExternal = false
        private var lastHeight: CGFloat = 0
        private var focusGate = ComposerFocusGate()
        private var focusTask: Task<Void, Never>?
        private var focusTaskToken: UUID?
        private var needsFocusRecheck = false

        init(_ parent: ComposerNativeEditor) { self.parent = parent }

        /// iOS 同口径：显式焦点令牌 + 异步拉焦点，组词态不抢。
        func requestFocusIfNeeded() {
            guard focusTask == nil else {
                if parent.focusRequest != focusTaskToken { needsFocusRecheck = true }
                return
            }
            guard focusGate.wantsFocus(
                token: parent.focusRequest,
                isEnabled: parent.isEnabled,
                hasMarkedText: textView?.markedTextRange != nil
            ) else { return }
            focusTaskToken = parent.focusRequest
            focusTask = Task { @MainActor [weak self] in
                await self?.applyFocusWhenReady()
                guard let self else { return }
                self.focusTask = nil
                self.focusTaskToken = nil
                if self.needsFocusRecheck {
                    self.needsFocusRecheck = false
                    self.requestFocusIfNeeded()
                }
            }
        }

        private func applyFocusWhenReady() async {
            var windowWasReady = false
            for attempt in 0..<ComposerFocusGate.retryAttemptLimit {
                if attempt > 0 {
                    try? await Task.sleep(for: .milliseconds(ComposerFocusGate.retryIntervalMilliseconds))
                    if Task.isCancelled { return }
                }
                guard let tv = textView,
                      focusGate.wantsFocus(
                        token: parent.focusRequest,
                        isEnabled: parent.isEnabled,
                        hasMarkedText: tv.markedTextRange != nil
                      ) else { return }
                guard tv.window != nil,
                      tv.window?.rootViewController?.presentedViewController == nil else { continue }
                windowWasReady = true
                if tv.isFirstResponder || tv.becomeFirstResponder() {
                    focusGate.markHandled(parent.focusRequest)
                    return
                }
            }
            focusGate.finishRetryBudget(
                token: parent.focusRequest,
                windowWasReady: windowWasReady,
                hasMarkedText: textView?.markedTextRange != nil
            )
        }

        func textView(_ textView: UITextView, shouldChangeTextIn range: NSRange, replacementText text: String) -> Bool {
            if text == "\n", textView.markedTextRange == nil {
                if parent.onKey(.returnKey, false) { return false }
            }
            return true
        }

        func textViewDidChange(_ textView: UITextView) {
            guard !isApplyingExternal, let textView = textView as? ComposerUITextView else { return }
            if parent.text != textView.text { parent.text = textView.text }
            reportSelection()
            reportHeightSoon()
        }

        func textViewDidChangeSelection(_ textView: UITextView) {
            guard !isApplyingExternal else { return }
            reportSelectionSoon()
        }

        func reportSelection() {
            guard let textView else { return }
            let selection = ComposerSelection(
                range: textView.selectedRange,
                isMarked: textView.markedTextRange != nil
            )
            parent.onSelectionChange(selection)
        }

        func reportSelectionSoon() {
            Task { @MainActor [weak self] in self?.reportSelection() }
        }

        func reportHeightSoon() {
            Task { @MainActor [weak self] in self?.reportHeight() }
        }

        private func reportHeight() {
            guard let textView else { return }
            let width = max(1, textView.bounds.width)
            let fitted = textView.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude)).height
            let clamped = min(max(ceil(fitted), 22), 134)
            guard abs(clamped - lastHeight) > 0.5 else { return }
            lastHeight = clamped
            parent.onHeightChange(clamped)
        }

        func handleKey(_ key: ComposerKey, isMarked: Bool) -> Bool {
            guard let textView else { return false }
            let handled = parent.onKey(key, isMarked || textView.markedTextRange != nil)
            if handled { reportSelectionSoon(); reportHeightSoon() }
            return handled
        }
    }
}
#endif

private struct ComposerPreview: View {
    @State private var emptyText = ""
    @State private var draftText = "帮我审查这份合同的违约责任条款"
    @State private var steerText = "顺便查一下这个案子的保全期限"

    var body: some View {
        VStack(spacing: FachuanSpacing.lg) {
            ComposerView(text: $emptyText, isStreaming: false, onSubmit: { _ in }, onStop: {}, onPickAttachment: {})
            ComposerView(text: $draftText, isStreaming: true, onSubmit: { _ in }, onStop: {}, onPickAttachment: {})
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
