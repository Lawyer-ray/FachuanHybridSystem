// 输入区：统一圆角面板（`@` 引用 / `/` 命令菜单 + 多行输入 + 发送/停止/插话 + 底栏状态）。
// 中文输入法 PIT-006：不把裸 Enter 当发送（iOS 只点按钮；macOS 用 ⌘↩）。
// 菜单打开时 Enter 归菜单（选中高亮项）、上下键移动、Esc 关闭——裸 Enter 仍不会发送。
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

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
    private let onPickFolder: (() -> Void)?
    private let backends: [BackendOption]
    private let selectedBackend: String?
    private let selectedModel: String
    private let selectedThinkingLevel: String
    private let onSelectBackend: ((String) -> Void)?
    private let onSelectModel: ((String) -> Void)?
    private let onSelectThinkingLevel: ((String) -> Void)?

    /// 当前识别到的 `@` / `/` token（草稿末尾近似光标；TextEditor 拿不到光标位置）
    @State private var menuToken: MentionToken?
    /// Esc 关掉的 token 起点：同一个 token 不再弹（继续打字也不弹，改字才弹）
    @State private var dismissedTokenStart: Int?
    @State private var mentionItems: [MentionCandidate] = []
    @State private var mentionIndex = 0
    @State private var slashIndex = 0
    @State private var mentionQueryTask: Task<Void, Never>?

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
        onPickFolder: (() -> Void)? = nil,
        backends: [BackendOption] = [],
        selectedBackend: String? = nil,
        selectedModel: String = "",
        selectedThinkingLevel: String = "",
        onSelectBackend: ((String) -> Void)? = nil,
        onSelectModel: ((String) -> Void)? = nil,
        onSelectThinkingLevel: ((String) -> Void)? = nil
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
        self.onPickFolder = onPickFolder
        self.backends = backends
        self.selectedBackend = selectedBackend
        self.selectedModel = selectedModel
        self.selectedThinkingLevel = selectedThinkingLevel
        self.onSelectBackend = onSelectBackend
        self.onSelectModel = onSelectModel
        self.onSelectThinkingLevel = onSelectThinkingLevel
    }

    private var trimmedText: String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private var canSend: Bool {
        isEnabled && !isStreaming && !trimmedText.isEmpty && !isSteering
    }

    private var canSteerNow: Bool {
        isEnabled && isStreaming && canSteer && !trimmedText.isEmpty && !isSteering
    }

    /// 按钮与 ⌘↩ 只表达意图。校验、快照交接和失败恢复都由同一个所有者处理。
    private func submit() {
        if isStreaming {
            if canSteerNow { onSubmit(.steer) }
        } else if canSend {
            onSubmit(bgMode ? .background : .message)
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
        .onDisappear { mentionQueryTask?.cancel() }
        #if os(macOS)
        .onPasteCommand(of: [.png, .tiff, .image]) { providers in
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

    /// 正在显示的菜单对应的 token；Esc 关掉的同一个 token 不再弹。
    private var activeMenuToken: MentionToken? {
        guard let menuToken else { return nil }
        if let dismissed = dismissedTokenStart, dismissed == menuToken.start { return nil }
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
            MentionMenuView(
                items: mentionItems,
                selectedIndex: mentionIndex,
                onHover: { mentionIndex = $0 },
                onPick: { index in
                    guard mentionItems.indices.contains(index) else { return }
                    pickMention(mentionItems[index], token: token)
                }
            )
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

    /// 草稿变化后重新识别 token，并刷新候选（`@` 走异步查询或本地过滤；`/` 走命令过滤）。
    private func refreshMenus() {
        mentionQueryTask?.cancel()
        let caret = (text as NSString).length
        guard let token = Mention.detectToken(text: text, caretUTF16: caret) else {
            menuToken = nil
            dismissedTokenStart = nil
            mentionItems = []
            mentionIndex = 0
            slashIndex = 0
            return
        }
        if let dismissed = dismissedTokenStart, dismissed != token.start {
            dismissedTokenStart = nil
        }
        menuToken = token
        guard token.start != dismissedTokenStart else { return }
        if token.trigger == "@" {
            slashIndex = 0
            if let onMentionQuery {
                let query = token.query
                mentionItems = []
                mentionIndex = 0
                mentionQueryTask = Task { @MainActor in
                    let result = await onMentionQuery(query)
                    guard !Task.isCancelled,
                          menuToken?.trigger == "@",
                          menuToken?.query == query else { return }
                    mentionItems = MentionMenuModel.ordered(result)
                    mentionIndex = 0
                }
            } else {
                mentionItems = MentionMenuModel.filter(mentionCandidates, query: token.query)
                mentionIndex = 0
            }
        } else {
            mentionItems = []
            mentionIndex = 0
            slashIndex = 0
        }
    }

    private func pickMention(_ candidate: MentionCandidate, token: MentionToken) {
        guard onPickMention?(candidate) != false else { dismissMenu(); return }
        text = Mention.insert(text: text, token: token, insertText: "@\(candidate.label) ").text
        closeMenu()
    }

    private func pickSlash(_ item: SlashItem, token: MentionToken) {
        guard !item.disabled else { return }
        if item.kind == "skill" {
            text = Mention.insert(text: text, token: token, insertText: "/skill:\(item.id) ").text
        } else if item.id == "compact" {
            text = Mention.insert(text: text, token: token, insertText: "").text
            onCompact?()
        } else if item.id == "manage-skills" {
            text = Mention.insert(text: text, token: token, insertText: "").text
            onManageSkills?()
        } else {
            text = Mention.insert(text: text, token: token, insertText: "/\(item.id) ").text
        }
        closeMenu()
    }

    private func closeMenu() {
        menuToken = nil
        mentionItems = []
        mentionIndex = 0
        slashIndex = 0
        dismissedTokenStart = nil
    }

    private func dismissMenu() {
        dismissedTokenStart = menuToken?.start
        menuToken = nil
        mentionItems = []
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
            Text(canSteer ? "生成中 · 输入可插话，下一段生效" : "生成中 · 当前后端不支持插话")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer()
            if canSteer, !trimmedText.isEmpty {
                Button("本轮结束后追问") {
                    if canSteerNow { onSubmit(.followUp) }
                }
                .font(FachuanType.micro)
                .buttonStyle(.plain)
                .foregroundStyle(FachuanColor.statusBlueFg)
                .disabled(isSteering)
            }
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
        return "发消息给法穿 Bot…"
    }

    private var inputField: some View {
        // 随内容增高（1–7 行），不用固定高度的 TextEditor：后者会撑满 maxHeight
        // 并在右侧常驻滚动条，空框看起来像一块空白面板。
        TextField("", text: $text, prompt: Text(placeholder), axis: .vertical)
            .textFieldStyle(.plain)
            .accessibilityIdentifier("bot.composer.text")
            .font(FachuanType.body)
            .foregroundStyle(FachuanColor.foreground)
            .lineLimit(1...7)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 2)
            .padding(.vertical, 4)
            .disabled(!isEnabled)
            // onKeyPress 在 iOS 17 / macOS 14 都有：软键盘的 Enter 走同一条管线，
            // 菜单打开时「Enter 选中」在两端行为一致（裸 Enter 从不发送）。
            .onKeyPress { keyPress in
                handleKeyPress(keyPress)
            }
    }

    private func handleKeyPress(_ keyPress: KeyPress) -> KeyPress.Result {
        if keyPress.key == .return, keyPress.modifiers.contains(.command) {
            let ready = isStreaming ? canSteerNow : canSend
            guard ready else { return .handled }
            submit()
            return .handled
        }
        if let token = activeMenuToken {
            switch keyPress.key {
            case .upArrow:
                moveSelection(in: token, step: -1)
                return .handled
            case .downArrow:
                moveSelection(in: token, step: 1)
                return .handled
            case .return:
                guard keyPress.modifiers.isEmpty else { return .ignored }
                pickSelection(in: token)
                return .handled
            case .escape:
                dismissMenu()
                return .handled
            default:
                return .ignored
            }
        }
        return .ignored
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
    /// 剪贴板里的图片直接成附件（不落盘、再选一次文件）。只认 png / tiff 两种有把握的位图。
    private func handlePaste(_ providers: [NSItemProvider]) {
        guard let onPasteAttachment else { return }
        for provider in providers {
            let kind: (identifier: String, ext: String, mime: String)
            if provider.hasItemConformingToTypeIdentifier(UTType.png.identifier) {
                kind = (UTType.png.identifier, "png", "image/png")
            } else if provider.hasItemConformingToTypeIdentifier(UTType.tiff.identifier) {
                kind = (UTType.tiff.identifier, "tiff", "image/tiff")
            } else {
                continue
            }
            let filename = "paste-\(Int(Date().timeIntervalSince1970)).\(kind.ext)"
            provider.loadDataRepresentation(forTypeIdentifier: kind.identifier) { data, _ in
                guard let data, !data.isEmpty else { return }
                let payload = OutgoingAttachment(filename: filename, mime: kind.mime, data: data)
                Task { @MainActor in
                    onPasteAttachment(payload)
                }
            }
        }
    }
    #endif

    @ViewBuilder
    private var actionButton: some View {
        if isStreaming {
            HStack(spacing: 6) {
                Button(action: onStop) {
                    Image(systemName: "stop.fill")
                        .font(.system(size: 11, weight: .bold))
                        .foregroundStyle(Color.white)
                        .frame(width: 28, height: 28)
                        .background(FachuanColor.destructive, in: Circle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("停止")

                if canSteer {
                    Button(action: submit) {
                        Group {
                            if isSteering {
                                ProgressView().controlSize(.mini)
                            } else {
                                Image(systemName: "bolt.fill")
                                    .font(.system(size: 11, weight: .bold))
                            }
                        }
                        .foregroundStyle(canSteerNow ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                        .frame(width: 28, height: 28)
                        .background(canSteerNow ? FachuanColor.primary : FachuanColor.muted, in: Circle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!canSteerNow)
                    .accessibilityLabel("插话")
                    .help("插话：本轮工具调用后、下次模型调用前生效")
                }
            }
        } else {
            Button(action: submit) {
                Image(systemName: "arrow.up")
                    .font(.system(size: 12, weight: .bold))
                    .foregroundStyle(canSend ? FachuanColor.primaryForeground : FachuanColor.mutedForeground)
                    .frame(width: 28, height: 28)
                    .background(canSend ? FachuanColor.primary : FachuanColor.muted, in: Circle())
            }
            .buttonStyle(.plain)
            .disabled(!canSend)
            .accessibilityLabel("发送")
            .accessibilityIdentifier("bot.composer.send")
        }
    }
}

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
