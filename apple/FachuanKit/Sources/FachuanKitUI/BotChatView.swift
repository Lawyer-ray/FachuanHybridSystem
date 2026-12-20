// 法穿 Bot 主界面：会话侧栏 + 居中消息流 + 统一圆角输入区。
import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

public struct BotChatView: View {
    public let messages: [CopilotMessage]
    public let sessions: [AgentSession]
    public let currentSessionId: String?
    public let isStreaming: Bool
    public let isLoadingHistory: Bool
    public let approvals: [PendingApproval]
    public let questions: [PendingQuestion]
    public let backends: [BackendOption]
    public let selectedBackend: String?
    public let selectedModel: String
    public let selectedThinkingLevel: String
    public let contextUsage: ContextUsage
    public let isCompacting: Bool
    public let scopeOptions: [ScopeOption]
    public let selectedScope: SessionScope
    public let userName: String?
    public let queuedSteers: [String]
    public let isSteering: Bool
    public let canSteer: Bool
    public let input: BotComposerInput
    public let onRevokeQueued: (() -> Void)?
    public let onRegenerate: ((Int, RegenerateMode) -> Void)?
    public let onCancelTool: ((String) -> Void)?
    public let onSelectSession: (String) -> Void
    public let onNewSession: (SessionScope) -> Void
    public let onDeleteSession: (String) -> Void
    public let onRenameSession: ((String, String) -> Void)?
    public let onStop: () -> Void
    public let onApprove: (String, Bool, String) -> Void
    public let onAnswer: (String, [QuestionAnswerItem], Bool) -> Void
    public let onRate: ((Int, String) -> Void)?
    public let onSelectBackend: ((String) -> Void)?
    public let onSelectModel: ((String) -> Void)?
    public let onSelectThinkingLevel: ((String) -> Void)?
    public let onCompact: (() -> Void)?
    public let onSelectScope: ((SessionScope) -> Void)?
    public let onLogout: (() -> Void)?
    public let onMentionQuery: ((String) async -> [MentionCandidate])?
    public let skills: [SkillOut]
    public let hasSession: Bool
    public let onManageSkills: (() -> Void)?
    public let onToggleSkill: ((String, Bool) -> Void)?
    public let background: BackgroundOut?
    public let uiActionBanner: (action: String, state: String)?
    public let errorMessage: String?
    public let lastErrorDetail: String?
    public let onDismissError: (() -> Void)?
    public let onRetry: (() -> Void)?
    public let onLoadOlder: (() -> Void)?
    public let hasOlder: Bool
    public let isLoadingOlder: Bool
    public let currentScope: SessionScope?
    public let onCancelTask: (() -> Void)?
    public let onLoadFolder: ((SessionScope, String) async -> FolderEntries)?

    @State private var review: SendSnapshot?
    @State private var recovering = false
    @State private var importerOwner: DraftOwner?
    @State private var showFolderSheet = false
    @State private var showSkillDrawer = false
    /// 附件被拒的原因（不支持的格式 / 超限）——静默 `continue` 会让律师以为自己选上了
    @State private var attachmentNotice: String?
    #if os(macOS)
    @Environment(\.isEnabled) private var isEnabled
    #else
    @State private var showSessions = false
    #endif
    /// 阅读位置只在当前窗口内按会话保存，不进草稿或发送快照。
    private struct ReadingAnchor {
        var topID: String?
        var atBottom = true
    }
    @State private var reading: [DraftKey: ReadingAnchor] = [:]
    @State private var dropTargeted = false

    public init(
        messages: [CopilotMessage], sessions: [AgentSession], currentSessionId: String?,
        isStreaming: Bool, isLoadingHistory: Bool = false,
        approvals: [PendingApproval], questions: [PendingQuestion],
        backends: [BackendOption], selectedBackend: String?,
        selectedModel: String = "", selectedThinkingLevel: String = "",
        contextUsage: ContextUsage = ContextUsage(), isCompacting: Bool = false,
        scopeOptions: [ScopeOption] = [], selectedScope: SessionScope = .chat,
        userName: String? = nil,
        queuedSteers: [String] = [], isSteering: Bool = false, canSteer: Bool = true,
        input: BotComposerInput,
        onRevokeQueued: (() -> Void)? = nil,
        onRegenerate: ((Int, RegenerateMode) -> Void)? = nil,
        onCancelTool: ((String) -> Void)? = nil,
        onSelectSession: @escaping (String) -> Void,
        onNewSession: @escaping (SessionScope) -> Void = { _ in },
        onDeleteSession: @escaping (String) -> Void,
        onRenameSession: ((String, String) -> Void)? = nil,
        onStop: @escaping () -> Void,
        onApprove: @escaping (String, Bool, String) -> Void,
        onAnswer: @escaping (String, [QuestionAnswerItem], Bool) -> Void,
        onRate: ((Int, String) -> Void)? = nil, onSelectBackend: ((String) -> Void)? = nil,
        onSelectModel: ((String) -> Void)? = nil,
        onSelectThinkingLevel: ((String) -> Void)? = nil,
        onCompact: (() -> Void)? = nil,
        onSelectScope: ((SessionScope) -> Void)? = nil,
        onLogout: (() -> Void)? = nil,
        onMentionQuery: ((String) async -> [MentionCandidate])? = nil,
        skills: [SkillOut] = [],
        hasSession: Bool = false,
        onManageSkills: (() -> Void)? = nil,
        onToggleSkill: ((String, Bool) -> Void)? = nil,
        background: BackgroundOut? = nil,
        uiActionBanner: (action: String, state: String)? = nil,
        errorMessage: String? = nil,
        lastErrorDetail: String? = nil,
        onDismissError: (() -> Void)? = nil,
        onRetry: (() -> Void)? = nil,
        onLoadOlder: (() -> Void)? = nil,
        hasOlder: Bool = false,
        isLoadingOlder: Bool = false,
        currentScope: SessionScope? = nil,
        onCancelTask: (() -> Void)? = nil,
        onLoadFolder: ((SessionScope, String) async -> FolderEntries)? = nil
    ) {
        self.messages = messages; self.sessions = sessions
        self.currentSessionId = currentSessionId; self.isStreaming = isStreaming
        self.isLoadingHistory = isLoadingHistory
        self.approvals = approvals; self.questions = questions
        self.backends = backends; self.selectedBackend = selectedBackend
        self.selectedModel = selectedModel
        self.selectedThinkingLevel = selectedThinkingLevel
        self.contextUsage = contextUsage
        self.isCompacting = isCompacting
        self.scopeOptions = scopeOptions
        self.selectedScope = selectedScope
        self.userName = userName
        self.queuedSteers = queuedSteers
        self.isSteering = isSteering
        self.canSteer = canSteer
        self.input = input
        self.onRevokeQueued = onRevokeQueued
        self.onRegenerate = onRegenerate
        self.onCancelTool = onCancelTool
        self.onSelectSession = onSelectSession; self.onNewSession = onNewSession
        self.onDeleteSession = onDeleteSession; self.onRenameSession = onRenameSession
        self.onStop = onStop; self.onApprove = onApprove
        self.onAnswer = onAnswer; self.onRate = onRate
        self.onSelectBackend = onSelectBackend
        self.onSelectModel = onSelectModel
        self.onSelectThinkingLevel = onSelectThinkingLevel
        self.onCompact = onCompact
        self.onSelectScope = onSelectScope
        self.onLogout = onLogout
        self.onMentionQuery = onMentionQuery
        self.skills = skills
        self.hasSession = hasSession
        self.onManageSkills = onManageSkills
        self.onToggleSkill = onToggleSkill
        self.background = background
        self.uiActionBanner = uiActionBanner
        self.errorMessage = errorMessage
        self.lastErrorDetail = lastErrorDetail
        self.onDismissError = onDismissError
        self.onRetry = onRetry
        self.onLoadOlder = onLoadOlder
        self.hasOlder = hasOlder
        self.isLoadingOlder = isLoadingOlder
        self.currentScope = currentScope
        self.onCancelTask = onCancelTask
        self.onLoadFolder = onLoadFolder
    }

    public var body: some View {
        rootLayout
            .sheet(item: pendingQuestionBinding) { pending in
                QuestionSheet(question: pending) { answers, skipped in
                    onAnswer(pending.questionId, answers, skipped)
                }
            }
            .onChange(of: input.owner) { _, _ in
                importerOwner = nil
                showFolderSheet = false
                review = nil
                attachmentNotice = nil
                dropTargeted = false
            }
            .onChange(of: sessions.map(\.sessionId)) { _, current in
                let visible = Set(current)
                reading = reading.filter { visible.contains($0.key.sessionID ?? "") }
            }
            .sheet(item: $review) { snapshot in
                SendReview(snapshot: snapshot, recovering: recovering, canRecover: input.draft.isEmpty) {
                    if recovering { input.recover(snapshot.id) }
                    else { input.confirm(snapshot) }
                }
            }
            .sheet(isPresented: $showSkillDrawer) {
                SkillDrawerSheet(skills: skills) { key, enabled in
                    onToggleSkill?(key, enabled)
                }
            }
            .dynamicTypeSize(...DynamicTypeSize.xxxLarge)
    }

    @ViewBuilder
    private var rootLayout: some View {
        #if os(iOS)
        NavigationStack {
            chatContent
                .navigationTitle("法穿 Bot")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button { showSessions = true } label: { Image(systemName: "list.bullet") }
                            .accessibilityLabel("会话列表")
                    }
                }
        }
        .sheet(isPresented: $showSessions) {
            NavigationStack {
                SessionListView(
                    sessions: sessions, scopeOptions: scopeOptions,
                    currentSessionId: currentSessionId, userName: userName,
                    selectedScope: selectedScope,
                    onSelect: { id in showSessions = false; onSelectSession(id) },
                    onNewSession: { scope in showSessions = false; onNewSession(scope) },
                    onDelete: onDeleteSession,
                    onRename: onRenameSession,
                    onLogout: onLogout,
                    onSelectScope: { showSessions = false; onSelectScope?($0) }
                )
                .navigationTitle("会话")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .confirmationAction) { Button("完成") { showSessions = false } }
                }
            }
        }
        #else
        NavigationSplitView {
            SessionListView(
                sessions: sessions, scopeOptions: scopeOptions,
                currentSessionId: currentSessionId, userName: userName,
                selectedScope: selectedScope,
                onSelect: onSelectSession,
                onNewSession: onNewSession,
                onDelete: onDeleteSession,
                onRename: onRenameSession,
                onLogout: onLogout,
                onSelectScope: { onSelectScope?($0) }
            )
            .navigationSplitViewColumnWidth(min: 220, ideal: 240, max: 300)
            // 后台的 Bot 仍保留草稿；要在侧栏这一列移除系统按钮，禁用视图只会把它变灰。
            .toolbar(removing: isEnabled ? nil : .sidebarToggle)
        } detail: {
            chatContent
        }
        #endif
    }

    private var chatContent: some View {
        VStack(spacing: 0) {
            backendHeader
            if let uiActionBanner {
                uiActionBannerView(uiActionBanner)
            }
            scopeContextBar
            if let errorMessage, !errorMessage.isEmpty {
                errorBanner(errorMessage)
            }
            messageArea
            if !queuedSteers.isEmpty {
                queuedSteerBar
            }
            if let attachmentNotice {
                attachmentNoticeRow(attachmentNotice)
            }
            if let status = input.status {
                RunStatusView(status: status, input: input, select: onSelectSession)
                    .id(status.id)
            }
            draftStatus
            if let quote = input.draft.quote {
                QuotedBar(quote: quote, onRemove: input.removeQuote)
            }
            if !input.draft.mentions.isEmpty {
                MentionChips(mentions: input.draft.mentions, onRemove: input.removeMention)
            }
            BackgroundRunsBar(background: background)
            if !input.draft.attachments.isEmpty {
                AttachmentChipsView(attachments: input.draft.attachments, onRemove: input.removeAttachment)
            }
            composer
                .background {
                    // 面板跟随单稿失效；同一会话提交后保留 TextEditor 焦点，下一句可直接输入。
                    Color.clear
                        .fileImporter(isPresented: presentingImporter, allowedContentTypes: [.data],
                                      allowsMultipleSelection: true, onCompletion: handleImport)
                        .sheet(isPresented: $showFolderSheet) { folderTreeSheet }
                        .id(input.owner)
                }
                .id(input.owner?.selection.generation)
        }
        .background(FachuanColor.background)
        #if os(macOS)
        .onDrop(of: [.fileURL], isTargeted: $dropTargeted) { providers in
            handleDrop(providers)
        }
        .overlay {
            if dropTargeted {
                RoundedRectangle(cornerRadius: FachuanRadius.panel)
                    .stroke(FachuanColor.statusBlue.opacity(0.6), style: StrokeStyle(lineWidth: 2, dash: [6]))
                    .padding(8)
                    .allowsHitTesting(false)
            }
        }
        #endif
        .sheet(item: pendingApprovalBinding) { approval in
            ApprovalSheet(approval: approval) { approved, reason in
                onApprove(approval.approvalId, approved, reason)
            }
        }
    }

    @ViewBuilder
    private var draftStatus: some View {
        if !input.scopeConfirmed || input.memoryOnly || !input.localDrafts.isEmpty || !input.recoverable.isEmpty {
            HStack(spacing: FachuanSpacing.sm) {
                if !input.scopeConfirmed {
                    Label("正在确认归属，暂不能发送", systemImage: "lock")
                } else if input.memoryOnly {
                    Label("草稿仅本次可用", systemImage: "lock.slash")
                }
                Spacer(minLength: 0)
                if !input.localDrafts.isEmpty {
                    Menu("本地草稿 (\(input.localDrafts.count))") {
                        ForEach(input.localDrafts, id: \.key) { item in
                            Button(draftLabel(item)) { input.selectLocal(item.key) }
                        }
                    }
                    .fixedSize()
                }
                if !input.recoverable.isEmpty {
                    Menu("查看待发送内容 (\(input.recoverable.count))") {
                        ForEach(input.recoverable) { snapshot in
                            Button(String(snapshot.text.prefix(36))) { recovering = true; review = snapshot }
                        }
                    }
                    .fixedSize()
                }
            }
            .font(FachuanType.meta)
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, FachuanSpacing.lg)
            .padding(.top, FachuanSpacing.xs)
        }
    }

    private func draftLabel(_ draft: ComposerDraft) -> String {
        let scope = scopeOptions.first { $0.id == "\(draft.key.kind?.rawValue ?? ""):\(draft.key.refID ?? 0)" }
        let text = draft.text.isEmpty ? "材料或待发消息" : String(draft.text.prefix(24))
        return "\(scope?.name ?? "通用对话") · \(text)"
    }

    private var composer: some View {
        ComposerView(
            text: input.text, isStreaming: isStreaming, isEnabled: !isLoadingHistory && input.scopeConfirmed,
            isSteering: isSteering || input.submitting || input.creating || input.status?.blocksSend == true, canSteer: canSteer,
            background: input.background, onSubmit: input.submit,
            onPreview: { recovering = false; review = input.preview() }, onStop: onStop,
            onPickAttachment: { if input.isCurrent() { importerOwner = input.owner } },
            onMentionQuery: onMentionQuery, onPickMention: input.pickMention,
            skills: skills, hasSession: hasSession, onCompact: onCompact,
            onManageSkills: { handleManageSkills() },
            contextUsage: contextUsage, isCompacting: isCompacting,
            onPasteAttachment: { addPastedAttachment($0) }, onPickFolder: folderPickAction
        )
    }

    /// 文件夹按钮：只有外部给得出目录加载器且有绑定业务范围时才出现
    private var folderPickAction: (() -> Void)? {
        guard onLoadFolder != nil, currentScope?.refId != nil else { return nil }
        return { showFolderSheet = true }
    }

    private func handleManageSkills() {
        if let onManageSkills {
            onManageSkills()
        } else {
            showSkillDrawer = true
        }
    }

    private var queuedSteerBar: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "text.bubble")
                .font(FachuanType.micro)
            Text("已插话 \(queuedSteers.count) 条，将在本轮生效")
                .font(FachuanType.meta)
                .lineLimit(1)
            Spacer()
            if let onRevokeQueued {
                Button("撤回", action: onRevokeQueued)
                    .font(FachuanType.meta)
                    .buttonStyle(.plain)
            }
        }
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 4)
    }

    private var availableBackends: [BackendOption] { backends.filter(\.available) }

    private var backendSelectionBinding: Binding<String> {
        Binding(get: {
            if let selectedBackend, availableBackends.contains(where: { $0.kind == selectedBackend }) {
                return selectedBackend
            }
            return availableBackends.first?.kind ?? ""
        }, set: { onSelectBackend?($0) })
    }

    private var currentBackend: BackendOption? {
        availableBackends.first { $0.kind == selectedBackend } ?? availableBackends.first
    }

    private var modelOptions: [String] {
        currentBackend?.models ?? []
    }

    private var thinkingOptions: [String] {
        let levels = currentBackend?.thinkingLevels ?? []
        return levels.isEmpty ? ["off", "low", "high", "xhigh", "max"] : levels
    }

    private var modelSelectionBinding: Binding<String> {
        Binding(get: { selectedModel }, set: { onSelectModel?($0) })
    }

    private var thinkingSelectionBinding: Binding<String> {
        Binding(get: { selectedThinkingLevel }, set: { onSelectThinkingLevel?($0) })
    }

    private var backendHeader: some View {
        HStack(spacing: FachuanSpacing.xs) {
            if availableBackends.isEmpty {
                Text("暂无可用后端")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                Picker("Agent", selection: backendSelectionBinding) {
                    ForEach(availableBackends) { Text($0.label).tag($0.kind) }
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .font(FachuanType.meta)
                .fixedSize()
            }
            if !modelOptions.isEmpty {
                Divider().frame(height: 16).overlay(FachuanColor.border)
                Picker("模型", selection: modelSelectionBinding) {
                    Text("默认模型").tag("")
                    ForEach(modelOptions, id: \.self) { Text($0).tag($0) }
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .font(FachuanType.meta)
                .frame(maxWidth: 200)
            }
            Divider().frame(height: 16).overlay(FachuanColor.border)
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
                HStack(spacing: 3) {
                    Image(systemName: "brain")
                        .font(FachuanType.micro)
                    Text(thinkingLabel(selectedThinkingLevel))
                        .font(FachuanType.meta)
                }
                .foregroundStyle(FachuanColor.foreground)
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .help("思考强度")

            Spacer(minLength: FachuanSpacing.sm)

            contextPill

            Menu {
                Button("导出 Markdown") { exportSession(markdown: true) }
                Button("导出纯文本") { exportSession(markdown: false) }
                Button("导出 Markdown（含思考与工具）") {
                    exportSession(markdown: true, includeThinking: true, includeTools: true)
                }
            } label: {
                Image(systemName: "square.and.arrow.up")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .menuStyle(.borderlessButton)
            .fixedSize()
            .disabled(messages.isEmpty)
            .help("导出当前会话为 Markdown / 纯文本")

            if isStreaming {
                HStack(spacing: FachuanSpacing.xs) {
                    StreamingDots(tint: FachuanColor.statusBlueFg)
                    Text("生成中")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.statusBlueFg)
                }
            }
        }
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.xs)
        .frame(height: 40)
        .background(FachuanColor.background.opacity(0.96))
        .overlay(alignment: .bottom) {
            Rectangle().fill(FachuanColor.border.opacity(0.6)).frame(height: 1)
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
    private var contextPill: some View {
        if let percent = contextUsage.percent {
            let high = percent >= 80
            Button {
                onCompact?()
            } label: {
                HStack(spacing: 3) {
                    if isCompacting {
                        ProgressView().controlSize(.mini)
                    } else {
                        Circle()
                            .fill(high ? FachuanColor.statusYellow : FachuanColor.statusGreen)
                            .frame(width: 6, height: 6)
                    }
                    Text("上下文 \(percent)%")
                        .font(FachuanType.meta)
                        .foregroundStyle(high ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
                        .monospacedDigit()
                }
            }
            .buttonStyle(.plain)
            .disabled(isCompacting || isStreaming)
            .help("上下文水位：\(contextUsage.used ?? 0) / \(contextUsage.total ?? 0) tokens；点击压缩")
        }
    }

    // MARK: - 顶栏下的上下文条 / 界面动作横幅 / 错误横幅

    private var currentSession: AgentSession? {
        guard let currentSessionId else { return nil }
        return sessions.first { $0.sessionId == currentSessionId }
    }

    /// 任务式会话还在跑（只有这两个态才能取消）
    private var taskIsActive: Bool {
        guard let state = currentSession?.taskState else { return false }
        return state == "queued" || state == "running"
    }

    /// 「本委托 · 项目名」/「本案 · 案件名」；任务式会话没业务范围时退回会话标题。
    private var scopeContextText: String {
        if let scope = currentScope, scope.kind != .chat {
            let unit = scope.kind == .caseGroup ? "本案" : "本委托"
            let fallback = scope.kind == .caseGroup
                ? "案件 #\(scope.refId ?? 0)"
                : "项目 #\(scope.refId ?? 0)"
            return "\(unit) · \(scope.title.isEmpty ? fallback : scope.title)"
        }
        let title = currentSession?.title ?? ""
        return title.isEmpty ? "任务会话" : "任务 · \(title)"
    }

    @ViewBuilder
    private var scopeContextBar: some View {
        let isTask = currentSession?.origin == "task"
        if currentScope != nil || isTask {
            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: currentScope?.kind == .caseGroup ? "briefcase" : "square.stack")
                    .font(FachuanType.micro)
                Text(scopeContextText)
                    .font(FachuanType.meta)
                    .lineLimit(1)
                if isTask, let state = currentSession?.taskState, let badge = TaskBadge.badge(for: state) {
                    let tone = taskBadgeColors(badge.tone)
                    Text(badge.label)
                        .font(FachuanType.micro)
                        .foregroundStyle(tone.fg)
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1)
                        .background(tone.bg, in: Capsule())
                }
                Spacer(minLength: 0)
                if isTask, taskIsActive, let onCancelTask {
                    Button("取消任务", action: onCancelTask)
                        .font(FachuanType.micro)
                        .buttonStyle(.plain)
                        .foregroundStyle(FachuanColor.destructive)
                }
            }
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.horizontal, FachuanSpacing.lg)
            .padding(.vertical, 4)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.secondary.opacity(0.4))
        }
    }

    private func taskBadgeColors(_ tone: String) -> (bg: Color, fg: Color) {
        switch tone {
        case "yellow": return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case "blue": return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case "green": return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        case "red": return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        default: return (FachuanColor.muted, FachuanColor.mutedForeground)
        }
    }

    /// 动作名 → 中文名；未知动作原样回落（「AI 操作了 ui_xxx」比一行空白更可诊断）。
    public static func uiActionLabel(_ action: String) -> String {
        switch action {
        case "ui_navigate": return "跳转页面"
        case "ui_copilot_open": return "打开助手"
        default: return action
        }
    }

    /// 动作执行态 → 文案；ok 只说完成，其余带动作名。
    public static func uiActionBannerText(action: String, state: String) -> String {
        switch state {
        case "ok": return "AI 已完成"
        case "error": return "AI 操作失败：\(uiActionLabel(action))"
        case "aborted": return "AI 操作已取消：\(uiActionLabel(action))"
        default: return "AI 正在操作：\(uiActionLabel(action))"
        }
    }

    private func uiActionBannerView(_ banner: (action: String, state: String)) -> some View {
        let tone: (bg: Color, fg: Color) = banner.state == "error"
            ? (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
            : (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        return HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: banner.state == "error" ? "exclamationmark.triangle" : "wand.and.stars")
                .font(FachuanType.micro)
            Text(Self.uiActionBannerText(action: banner.action, state: banner.state))
                .font(FachuanType.meta)
                .lineLimit(1)
            Spacer(minLength: 0)
        }
        .foregroundStyle(tone.fg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 4)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(tone.bg)
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(alignment: .top, spacing: FachuanSpacing.xs) {
            Image(systemName: "exclamationmark.triangle")
                .font(FachuanType.micro)
            VStack(alignment: .leading, spacing: 1) {
                Text(message)
                    .font(FachuanType.small)
                    .lineLimit(2)
                if let lastErrorDetail, !lastErrorDetail.isEmpty {
                    Text(lastErrorDetail)
                        .font(FachuanType.micro)
                        .lineLimit(2)
                        .opacity(0.85)
                }
            }
            Spacer(minLength: 0)
            if let onRetry {
                Button("重试", action: onRetry)
                    .font(FachuanType.meta)
                    .buttonStyle(.plain)
            }
            if let onDismissError {
                Button(action: onDismissError) {
                    Image(systemName: "xmark").font(FachuanType.micro)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("关闭错误提示")
            }
        }
        .foregroundStyle(FachuanColor.statusRedFg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.xs)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(FachuanColor.statusRedBg)
    }

    private func attachmentNoticeRow(_ notice: String) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "exclamationmark.triangle")
                .font(FachuanType.micro)
            Text(notice)
                .font(FachuanType.meta)
                .lineLimit(2)
            Spacer(minLength: 0)
            Button {
                attachmentNotice = nil
            } label: {
                Image(systemName: "xmark").font(FachuanType.micro)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭附件提示")
        }
        .foregroundStyle(FachuanColor.statusYellowFg)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, 4)
    }

    // MARK: - 目录树 sheet

    @ViewBuilder
    private var folderTreeSheet: some View {
        if let onLoadFolder, let scope = currentScope, let ownerId = scope.refId {
            FolderTreeSheet(
                title: scope.kind == .caseGroup ? "案件材料" : "合同材料",
                ownerKind: scope.kind == .caseGroup ? "case" : "contract",
                ownerId: ownerId,
                loadEntries: { subpath in await onLoadFolder(scope, subpath) },
                onPick: { pick in
                    showFolderSheet = false
                    _ = input.pickMention(MentionCandidate(
                        kind: pick.isFolder ? "folder" : "document",
                        label: pick.name,
                        sublabel: pick.subpath,
                        subpath: pick.subpath,
                        ownerKind: pick.kind,
                        ownerId: pick.ownerId
                    ))
                }
            )
        } else {
            Text("当前会话没有绑定文件夹")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .padding(FachuanSpacing.xl)
        }
    }

    private var messageArea: some View {
        let key = input.draft.key
        let groups = Self.messageGroups(messages)
        let anchor = reading[key] ?? ReadingAnchor()
        return ScrollViewReader { proxy in
            ScrollView {
                if isLoadingHistory && messages.isEmpty {
                    VStack(spacing: FachuanSpacing.sm) {
                        ProgressView()
                        Text("正在加载历史…")
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.top, 80)
                } else if messages.isEmpty {
                    emptyState
                } else {
                    VStack(spacing: 0) {
                        if hasOlder {
                            loadOlderRow
                        }
                        LazyVStack(alignment: .leading, spacing: FachuanSpacing.lg) {
                            ForEach(groups) { group in
                                messageGroup(group)
                                    .id(group.id)
                                    // 只在消息组跨过视口顶边时记录 ID，滚动像素与正文都不入索引。
                                    .onGeometryChange(for: Bool.self) { geometry in
                                        let frame = geometry.frame(in: .scrollView)
                                        return frame.minY <= FachuanSpacing.lg && frame.maxY > 0
                                    } action: { atTop in
                                        if atTop, input.isCurrent() { reading[key, default: ReadingAnchor()].topID = group.id }
                                    }
                            }
                            Color.clear
                                .frame(height: 1)
                                .id("bottom-anchor")
                                .onAppear { if input.isCurrent() { reading[key, default: ReadingAnchor()].atBottom = true } }
                                .onDisappear { if input.isCurrent() { reading[key, default: ReadingAnchor()].atBottom = false } }
                        }
                        .frame(maxWidth: 780, alignment: .leading)
                        .padding(.horizontal, FachuanSpacing.lg)
                        .padding(.vertical, FachuanSpacing.lg)
                        .frame(maxWidth: .infinity)
                    }
                }
            }
            .onChange(of: messages.last?.content.count) { _, _ in
                if anchor.atBottom { scrollToLast(proxy) }
            }
            .onChange(of: messages.last?.id) { _, _ in
                if anchor.atBottom { scrollToLast(proxy) }
            }
            .onAppear {
                if !anchor.atBottom, let id = anchor.topID, groups.contains(where: { $0.id == id }) {
                    proxy.scrollTo(id, anchor: .top)
                } else {
                    scrollToLast(proxy, animated: false)
                }
            }
            .overlay(alignment: .bottomTrailing) {
                if !anchor.atBottom && !messages.isEmpty {
                    Button {
                        scrollToLast(proxy)
                    } label: {
                        Image(systemName: "arrow.down")
                            .font(.system(size: 12, weight: .semibold))
                            .foregroundStyle(FachuanColor.foreground)
                            .frame(width: 30, height: 30)
                            .background(FachuanColor.card, in: Circle())
                            .overlay(Circle().stroke(FachuanColor.border, lineWidth: 1))
                            .shadow(color: Color.black.opacity(0.08), radius: 4, x: 0, y: 2)
                    }
                    .buttonStyle(.plain)
                    .padding(.trailing, FachuanSpacing.lg)
                    .padding(.bottom, 12)
                    .accessibilityLabel("回到底部")
                }
            }
        }
        .id(input.owner?.selection)
    }

    @ViewBuilder
    private func messageGroup(_ group: MessageGroup) -> some View {
        if group.rows.count == 1, let message = group.rows.first {
            MessageRow(message: message, userName: userName, onRate: onRate,
                       onRegenerate: onRegenerate, onCancelTool: onCancelTool)
        } else {
            MultiAnswerView(messages: group.rows, userName: userName, onRate: onRate,
                            onRegenerate: onRegenerate, onCancelTool: onCancelTool)
        }
    }

    /// 显式上翻才加载：不做无限滚动（长会话里自动加载会让人丢掉正在读的位置）。
    private var loadOlderRow: some View {
        Button {
            onLoadOlder?()
        } label: {
            HStack(spacing: FachuanSpacing.xs) {
                if isLoadingOlder {
                    ProgressView().controlSize(.mini)
                }
                Text(isLoadingOlder ? "加载中…" : "加载更早的消息")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, 5)
            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.card)
                    .stroke(FachuanColor.border, lineWidth: 1)
            )
        }
        .buttonStyle(.plain)
        .disabled(isLoadingOlder)
        .accessibilityLabel("加载更早的消息")
        .padding(.top, FachuanSpacing.md)
    }

    private var emptyState: some View {
        VStack(spacing: FachuanSpacing.md) {
            FachuanOrb(size: 44)
            Text("你好，我是法穿 Bot")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.foreground)
            Text(emptySubtitle)
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
            LazyVGrid(
                columns: [GridItem(.adaptive(minimum: 150), spacing: FachuanSpacing.sm)],
                spacing: FachuanSpacing.sm
            ) {
                ForEach(Self.quickPrompts(for: currentScope)) { item in
                    Button {
                        input.quickPrompt(item.prompt)
                    } label: {
                        HStack(spacing: FachuanSpacing.sm) {
                            Image(systemName: item.icon)
                                .font(FachuanType.meta)
                                .foregroundStyle(FachuanColor.primary)
                            Text(item.label)
                                .font(FachuanType.small)
                                .foregroundStyle(FachuanColor.foreground)
                                .lineLimit(1)
                            Spacer(minLength: 0)
                        }
                        .padding(.horizontal, FachuanSpacing.md)
                        .padding(.vertical, FachuanSpacing.sm)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.panel))
                        .overlay(
                            RoundedRectangle(cornerRadius: FachuanRadius.panel)
                                .stroke(FachuanColor.border, lineWidth: 1)
                        )
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.plain)
                    .disabled(!input.scopeConfirmed || input.creating || input.submitting || input.status?.blocksSend == true)
                    .help(item.prompt)
                    .accessibilityLabel(item.label)
                }
            }
            .frame(maxWidth: 420)
            Button(input.creating ? "正在新建…" : "新建会话") { onNewSession(selectedScope) }
                .disabled(input.creating || input.submitting)
                .buttonStyle(.borderedProminent)
                .tint(FachuanColor.primary)
                .controlSize(.small)
        }
        .padding(FachuanSpacing.xxl)
        .frame(maxWidth: .infinity)
        .padding(.top, 60)
    }

    private var emptySubtitle: String {
        switch currentScope?.kind {
        case .caseGroup: return "本案的材料、期限、文书初稿归我；对外发送不归我。文件也能直接拖进来。"
        case .contract: return "本委托的材料、期限、文书初稿归我；对外发送不归我。文件也能直接拖进来。"
        default: return "可以帮你检索合同、案件材料，或起草文书。"
        }
    }

    private func scrollToLast(_ proxy: ScrollViewProxy, animated: Bool = true) {
        guard !messages.isEmpty else { return }
        if animated {
            withAnimation(.easeOut(duration: 0.15)) { proxy.scrollTo("bottom-anchor", anchor: .bottom) }
        } else {
            proxy.scrollTo("bottom-anchor", anchor: .bottom)
        }
    }

    private func exportSession(markdown: Bool, includeThinking: Bool = false, includeTools: Bool = false) {
        let options = SessionExportOptions(includeThinking: includeThinking, includeTools: includeTools)
        let text = markdown ? SessionExporter.toMarkdown(messages, options: options)
            : SessionExporter.toPlainText(messages, options: options)
        #if os(macOS)
        let panel = NSSavePanel()
        panel.nameFieldStringValue = SessionExporter.filename(messages)
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            try? text.write(to: url, atomically: true, encoding: .utf8)
        }
        #else
        // iOS：写到临时目录并调起系统分享
        let url = FileManager.default.temporaryDirectory.appendingPathComponent(SessionExporter.filename(messages))
        if (try? text.write(to: url, atomically: true, encoding: .utf8)) != nil {
            let activity = UIActivityViewController(activityItems: [url], applicationActivities: nil)
            if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first,
               let root = scene.windows.first?.rootViewController {
                root.present(activity, animated: true)
            }
        }
        #endif
    }

    /// 旧面板的关闭事件不能关闭下一份草稿的面板，迟到的错误也不能在新上下文显示。
    private var presentingImporter: Binding<Bool> {
        guard let owner = input.owner else { return .constant(false) }
        return Binding(get: { importerOwner == owner }, set: { presented in
            if !presented, importerOwner == owner { importerOwner = nil }
        })
    }

    private func handleImport(_ result: Result<[URL], Error>) {
        guard input.isCurrent() else { return }
        switch result {
        case .success(let urls): addAttachments(from: urls)
        case .failure: attachmentNotice = "无法读取所选文件，请重新选择。"
        }
    }

    #if os(macOS)
    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        let files = providers.filter { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }
        guard input.scopeConfirmed, !files.isEmpty else { return false }
        // 捕获当前输入的回调；顺序读取，不让多个 provider 并发修改同一个数组。
        Task { @MainActor in
            var urls: [URL] = []
            for provider in files {
                let url: URL? = await withCheckedContinuation { continuation in
                    provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                        if let data = item as? Data {
                            continuation.resume(returning: URL(dataRepresentation: data, relativeTo: nil))
                        } else {
                            continuation.resume(returning: item as? URL)
                        }
                    }
                }
                guard input.isCurrent(), !Task.isCancelled else { return }
                if let url, url.isFileURL { urls.append(url) }
            }
            addAttachments(from: urls, unreadable: files.count - urls.count)
        }
        return true
    }
    #endif

    private func addAttachments(from urls: [URL], unreadable: Int = 0) {
        var loaded: [OutgoingAttachment] = []
        var rejected: [String] = unreadable > 0 ? ["有 \(unreadable) 个文件无法读取，请重新选择。"] : []
        for url in urls {
            guard url.isFileURL else { rejected.append("仅支持本地文件"); continue }
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            let filename = url.lastPathComponent
            let ext = url.pathExtension.lowercased()
            guard Self.allowedExtensions.contains(ext) else {
                rejected.append("\(filename)：不支持的格式")
                continue
            }
            if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize),
               size > Self.maxAttachmentBytes {
                rejected.append("\(filename)：超过 \(Self.maxAttachmentLimitText)")
                continue
            }
            guard let data = try? Data(contentsOf: url), data.count <= Self.maxAttachmentBytes else {
                rejected.append("\(filename)：无法读取或超过 \(Self.maxAttachmentLimitText)")
                continue
            }
            loaded.append(OutgoingAttachment(filename: filename, mime: Self.mime(forExtension: ext), data: data))
        }
        appendAttachments(loaded, rejected: rejected)
    }

    /// 剪贴板图片：同样过格式/体量预检，再追加到待发附件
    private func addPastedAttachment(_ attachment: OutgoingAttachment) {
        guard input.isCurrent() else { return }
        let ext = (attachment.filename as NSString).pathExtension.lowercased()
        guard Self.allowedExtensions.contains(ext) else {
            attachmentNotice = "\(attachment.filename)：不支持的格式"
            return
        }
        guard attachment.data.count <= Self.maxAttachmentBytes else {
            attachmentNotice = "\(attachment.filename)：超过 \(Self.maxAttachmentLimitText)"
            return
        }
        appendAttachments([attachment], rejected: [])
    }

    /// 被拒的附件必须说出原因：静默 `continue` 会让律师以为自己选上了。
    private func appendAttachments(_ loaded: [OutgoingAttachment], rejected: [String]) {
        if !loaded.isEmpty { input.addAttachments(loaded) }
        attachmentNotice = rejected.isEmpty ? nil : rejected.joined(separator: "；")
    }

    private static let allowedExtensions = DraftAttachment.allowedExtensions
    private static let maxAttachmentBytes = DraftAttachment.maxBytes
    private static let maxAttachmentLimitText = "20MB"
    private static func mime(forExtension ext: String) -> String {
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

    private var pendingApprovalBinding: Binding<PendingApproval?> {
        Binding(get: { approvals.first }, set: { _ in })
    }

    private var pendingQuestionBinding: Binding<PendingQuestion?> {
        Binding(get: { questions.first }, set: { _ in })
    }
}

/// 空态快捷卡：已有草稿时只预填（`prompt` 是给模型的完整问法，`label` 是卡面文字）。
public struct QuickPromptCard: Identifiable, Equatable, Sendable {
    public let id: String
    public let icon: String
    public let label: String
    public let prompt: String

    public init(id: String, icon: String, label: String, prompt: String) {
        self.id = id
        self.icon = icon
        self.label = label
        self.prompt = prompt
    }
}

extension BotChatView {
    /// 通用空态四张卡（对齐 Web `CopilotWelcome.GENERAL_SUGGESTIONS`）
    public static let generalQuickPrompts: [QuickPromptCard] = [
        QuickPromptCard(id: "cases", icon: "briefcase", label: "我的案件",
                        prompt: "列一下我名下的在办案件和各自的最新进展。"),
        QuickPromptCard(id: "deadlines", icon: "calendar", label: "到期期限",
                        prompt: "近两周有哪些到期的期限？按紧急程度排一下。"),
        QuickPromptCard(id: "receivables", icon: "creditcard", label: "未收款汇总",
                        prompt: "汇总一下未收款的合同和对应金额。"),
        QuickPromptCard(id: "followups", icon: "tray", label: "今日待跟进",
                        prompt: "我今天有什么该跟进的事？"),
    ]

    /// 本委托/本案内四张卡（对齐 Web `CONTEXT_SUGGESTIONS`）
    public static let scopeQuickPrompts: [QuickPromptCard] = [
        QuickPromptCard(id: "materials", icon: "folder", label: "梳理材料",
                        prompt: "请浏览绑定文件夹的全部材料，梳理案情要点与现有证据，给我一份摘要。"),
        QuickPromptCard(id: "next-steps", icon: "list.bullet", label: "进展与下一步",
                        prompt: "总结本案目前的进展，并列出下一步行动建议与对应的期限。"),
        QuickPromptCard(id: "risk-search", icon: "magnifyingglass", label: "对方风险检索",
                        prompt: "请检索各方当事人的公开涉诉与经营风险信息，重点看对方当事人。"),
        QuickPromptCard(id: "draft-outline", icon: "doc.text", label: "文书起草思路",
                        prompt: "结合现有材料，为下一步程序起草一份文书思路和提纲。"),
    ]

    /// 有业务范围用本委托/本案那套，否则用通用那套。
    public static func quickPrompts(for scope: SessionScope?) -> [QuickPromptCard] {
        scope == nil ? generalQuickPrompts : scopeQuickPrompts
    }
}

extension BotChatView {
    private struct MessageGroup: Identifiable {
        let id: String
        var rows: [CopilotMessage]
    }

    /// user 单独成组，连续的 assistant / 工具共用一组。用首条消息 ID 定位，前插历史不会改号。
    private static func messageGroups(_ messages: [CopilotMessage]) -> [MessageGroup] {
        var groups: [MessageGroup] = []
        for message in messages {
            if message.role != .user, let previous = groups.last?.rows.first, previous.role != .user {
                groups[groups.count - 1].rows.append(message)
            } else {
                groups.append(MessageGroup(id: message.id, rows: [message]))
            }
        }
        return groups
    }
}

private func previewBackends() -> [BackendOption] {
    let json = #"[{"kind":"pi","label":"法穿 Agent","description":"默认后端","available":true,"reason":""}]"#
    return (try? JSONDecoder().decode([BackendOption].self, from: Data(json.utf8))) ?? []
}

#Preview("Bot chat") {
    BotChatView(
        messages: [CopilotMessage(role: .user, content: "帮我看看这份合同的违约责任条款")],
        sessions: [AgentSession(sessionId: "s-1", title: "采购合同违约责任审查", updatedAt: "2026-12-19T10:30:00+08:00")],
        currentSessionId: "s-1", isStreaming: false, approvals: [], questions: [],
        backends: previewBackends(), selectedBackend: "pi", userName: "律师",
        input: BotComposerInput(owner: nil, isCurrent: { true }, draft: ComposerDraft(), text: .constant(""), background: .constant(false),
                                scopeConfirmed: true, memoryOnly: false, submitting: false, creating: false,
                                localDrafts: [], recoverable: [], submit: { _ in }, preview: { nil }, confirm: { _ in },
                                recover: { _ in }, selectLocal: { _ in }, quickPrompt: { _ in }, addAttachments: { _ in },
                                removeAttachment: { _ in }, pickMention: { _ in true }, removeMention: { _ in }, removeQuote: {}),
        onSelectSession: { _ in }, onNewSession: { _ in }, onDeleteSession: { _ in },
        onStop: {}, onApprove: { _, _, _ in },
        onAnswer: { _, _, _ in }, onRate: { _, _ in }
    )
}
