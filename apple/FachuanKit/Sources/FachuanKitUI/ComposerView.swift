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
    private let onSend: () -> Void
    private let onStop: () -> Void
    private let onSteer: (String) -> Void
    private let onFollowUp: ((String) -> Void)?
    private let onPickAttachment: () -> Void
    // 以下为对齐 Web Composer 的新增项（全部带默认值，现有调用方不受影响）
    private let sessionId: String?
    private let mentionCandidates: [MentionCandidate]
    private let onMentionQuery: ((String) async -> [MentionCandidate])?
    private let onPickMention: ((MentionCandidate) -> Void)?
    private let slashItems: [SlashItem]?
    private let skills: [SkillOut]
    private let hasSession: Bool
    private let compactionEnabled: Bool
    private let onCompact: (() -> Void)?
    private let onManageSkills: (() -> Void)?
    private let onSendAsTask: ((String) -> Void)?
    private let outputTokens: Int
    private let inputTokens: Int
    private let contextUsage: ContextUsage?
    private let isCompacting: Bool
    private let onPasteAttachment: (@MainActor (OutgoingAttachment) -> Void)?
    private let onPickFolder: (() -> Void)?

    @State private var bgMode = false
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
        onSend: @escaping () -> Void,
        onStop: @escaping () -> Void,
        onSteer: @escaping (String) -> Void = { _ in },
        onFollowUp: ((String) -> Void)? = nil,
        onPickAttachment: @escaping () -> Void,
        sessionId: String? = nil,
        mentionCandidates: [MentionCandidate] = [],
        onMentionQuery: ((String) async -> [MentionCandidate])? = nil,
        onPickMention: ((MentionCandidate) -> Void)? = nil,
        slashItems: [SlashItem]? = nil,
        skills: [SkillOut] = [],
        hasSession: Bool = false,
        compactionEnabled: Bool = true,
        onCompact: (() -> Void)? = nil,
        onManageSkills: (() -> Void)? = nil,
        onSendAsTask: ((String) -> Void)? = nil,
        outputTokens: Int = 0,
        inputTokens: Int = 0,
        contextUsage: ContextUsage? = nil,
        isCompacting: Bool = false,
        onPasteAttachment: (@MainActor (OutgoingAttachment) -> Void)? = nil,
        onPickFolder: (() -> Void)? = nil
    ) {
        self._text = text
        self.isStreaming = isStreaming
        self.isEnabled = isEnabled
        self.isSteering = isSteering
        self.canSteer = canSteer
        self.onSend = onSend
        self.onStop = onStop
        self.onSteer = onSteer
        self.onFollowUp = onFollowUp
        self.onPickAttachment = onPickAttachment
        self.sessionId = sessionId
        self.mentionCandidates = mentionCandidates
        self.onMentionQuery = onMentionQuery
        self.onPickMention = onPickMention
        self.slashItems = slashItems
        self.skills = skills
        self.hasSession = hasSession
        self.compactionEnabled = compactionEnabled
        self.onCompact = onCompact
        self.onManageSkills = onManageSkills
        self.onSendAsTask = onSendAsTask
        self.outputTokens = outputTokens
        self.inputTokens = inputTokens
        self.contextUsage = contextUsage
        self.isCompacting = isCompacting
        self.onPasteAttachment = onPasteAttachment
        self.onPickFolder = onPickFolder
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

    /// 草稿按会话存 `UserDefaults`：切会话/重启都不丢（律师常写一整段事实）。
    public static func draftKey(sessionId: String?) -> String {
        "fachuan.draft." + (sessionId ?? "new")
    }

    /// 提交当前输入：流式中 → 插话（steer）；后台模式 → 交给 `onSendAsTask`；否则 → 发送。
    private func submit() {
        if isStreaming {
            guard canSteerNow else { return }
            let value = trimmedText
            text = ""
            onSteer(value)
        } else {
            guard canSend else { return }
            if bgMode, let onSendAsTask {
                let value = trimmedText
                text = ""
                onSendAsTask(value)
            } else {
                onSend()
            }
        }
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let token = activeMenuToken {
                menu(token)
                    .padding(.bottom, FachuanSpacing.xs)
            }
            panel
        }
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.md)
        .onAppear { restoreDraftIfNeeded() }
        .onChange(of: sessionId) { _, newValue in
            // 切会话：每次输入已把旧稿写进旧 key，这里只负责载入新会话的稿子
            text = UserDefaults.standard.string(forKey: Self.draftKey(sessionId: newValue)) ?? ""
            dismissedTokenStart = nil
        }
        .onChange(of: text) { _, newValue in
            UserDefaults.standard.set(newValue, forKey: Self.draftKey(sessionId: sessionId))
            refreshMenus()
        }
        #if os(macOS)
        .onPasteCommand(of: [.png, .tiff, .image]) { providers in
            handlePaste(providers)
        }
        #endif
    }

    private var panel: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .bottom, spacing: FachuanSpacing.sm) {
                attachmentButtons
                inputField
                actionButton
            }
            if isStreaming {
                hintRow
            }
            footer
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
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
                mentionQueryTask?.cancel()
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
        text = Mention.insert(text: text, token: token, insertText: "@\(candidate.label) ").text
        closeMenu()
        onPickMention?(candidate)
    }

    private func pickSlash(_ item: SlashItem, token: MentionToken) {
        guard !item.disabled else { return }
        if item.kind == "skill" {
            text = Mention.insert(text: text, token: token, insertText: "/skill:\(item.id) ").text
        } else if item.id == "compact" {
            text = ""
            onCompact?()
        } else if item.id == "manage-skills" {
            text = ""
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

    // MARK: - 草稿持久化

    private func restoreDraftIfNeeded() {
        guard text.isEmpty else { return }
        guard let saved = UserDefaults.standard.string(forKey: Self.draftKey(sessionId: sessionId)),
              !saved.isEmpty else { return }
        text = saved
    }

    // MARK: - 子视图

    private var hintRow: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Text(canSteer ? "生成中 · 输入可插话，下一段生效" : "生成中 · 当前后端不支持插话")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            Spacer()
            if let onFollowUp, canSteer, !trimmedText.isEmpty {
                Button("本轮结束后追问") {
                    let value = trimmedText
                    text = ""
                    onFollowUp(value)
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
        if bgMode, onSendAsTask != nil {
            return "后台运行：提交后可离开页面，跑完会在会话里通知你…"
        }
        return "发消息给法穿 Bot…"
    }

    private var inputField: some View {
        ZStack(alignment: .topLeading) {
            if text.isEmpty {
                Text(placeholder)
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.horizontal, 5)
                    .padding(.vertical, 8)
                    .allowsHitTesting(false)
            }
            TextEditor(text: $text)
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.foreground)
                .scrollContentBackground(.hidden)
                .frame(minHeight: 36, maxHeight: 140)
                .padding(.vertical, 4)
                .disabled(!isEnabled)
                // onKeyPress 在 iOS 17 / macOS 14 都有：软键盘的 Enter 走同一条管线，
                // 菜单打开时「Enter 选中」在两端行为一致（裸 Enter 从不发送）。
                .onKeyPress { keyPress in
                    handleKeyPress(keyPress)
                }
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

    // MARK: - 底栏

    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            if bgMode, onSendAsTask != nil {
                Text("后台任务跑完会写入会话通知；高危操作会等你回来审批。")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            Spacer(minLength: 0)
            if isCompacting {
                HStack(spacing: 3) {
                    ProgressView().controlSize(.mini)
                    Text("正在压缩上下文…")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            } else if let usage = contextUsage, let percent = usage.percent {
                contextWatermark(percent: percent, usage: usage)
            }
            if let stats = turnStatsText {
                Text(stats)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .lineLimit(1)
            }
            if onSendAsTask != nil {
                bgModeToggle
            }
        }
        .padding(.top, 4)
        .padding(.horizontal, 4)
    }

    private var turnStatsText: String? {
        guard outputTokens > 0 else { return nil }
        if inputTokens > 0 { return "输出 \(outputTokens) tokens · 输入 \(inputTokens)" }
        return "输出 \(outputTokens) tokens"
    }

    @ViewBuilder
    private func contextWatermark(percent: Int, usage: ContextUsage) -> some View {
        let high = percent >= 80
        let label = Text("上下文 \(percent)%")
            .font(FachuanType.micro)
            .foregroundStyle(high ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
            .monospacedDigit()
        if let onCompact, !isStreaming {
            Button {
                onCompact()
            } label: {
                label
            }
            .buttonStyle(.plain)
            .help("上下文窗口占用：\(usage.used ?? 0) / \(usage.total ?? 0) tokens；点击手动压缩上下文")
        } else {
            label
                .help("上下文窗口占用：\(usage.used ?? 0) / \(usage.total ?? 0) tokens")
        }
    }

    private var bgModeToggle: some View {
        Toggle(isOn: $bgMode) {
            Text("后台")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
        .toggleStyle(.switch)
        .controlSize(.mini)
        .disabled(isStreaming || !isEnabled)
        .accessibilityLabel("后台运行模式")
        .help(bgMode ? "后台运行已开启：提交的任务在后台执行" : "切换为后台运行：适合要跑几分钟的长任务")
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
        }
    }
}

private struct ComposerPreview: View {
    @State private var emptyText = ""
    @State private var draftText = "帮我审查这份合同的违约责任条款"
    @State private var steerText = "顺便查一下这个案子的保全期限"

    var body: some View {
        VStack(spacing: FachuanSpacing.lg) {
            ComposerView(text: $emptyText, isStreaming: false, onSend: {}, onStop: {}, onPickAttachment: {})
            ComposerView(text: $draftText, isStreaming: true, onSend: {}, onStop: {}, onPickAttachment: {})
            ComposerView(
                text: $steerText, isStreaming: true, onSend: {}, onStop: {},
                onSteer: { _ in }, onFollowUp: { _ in }, onPickAttachment: {}
            )
        }
        .padding(.vertical)
        .background(FachuanColor.background)
    }
}

#Preview("Composer") {
    ComposerPreview()
}
