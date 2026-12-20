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
    public let onSteer: ((String) -> Void)?
    public let onFollowUp: ((String) -> Void)?
    public let onRevokeQueued: (() -> Void)?
    public let onRegenerate: ((Int, RegenerateMode) -> Void)?
    public let onCancelTool: ((String) -> Void)?
    public let onSelectSession: (String) -> Void
    public let onNewSession: (SessionScope) -> Void
    public let onDeleteSession: (String) -> Void
    public let onSend: (String, [OutgoingAttachment]) -> Void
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

    @State private var draft = ""
    @State private var attachments: [OutgoingAttachment] = []
    @State private var showFileImporter = false
    #if os(macOS)
    @Environment(\.isEnabled) private var isEnabled
    #else
    @State private var showSessions = false
    #endif
    @State private var isAtBottom = true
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
        onSteer: ((String) -> Void)? = nil,
        onFollowUp: ((String) -> Void)? = nil,
        onRevokeQueued: (() -> Void)? = nil,
        onRegenerate: ((Int, RegenerateMode) -> Void)? = nil,
        onCancelTool: ((String) -> Void)? = nil,
        onSelectSession: @escaping (String) -> Void,
        onNewSession: @escaping (SessionScope) -> Void = { _ in },
        onDeleteSession: @escaping (String) -> Void,
        onSend: @escaping (String, [OutgoingAttachment]) -> Void, onStop: @escaping () -> Void,
        onApprove: @escaping (String, Bool, String) -> Void,
        onAnswer: @escaping (String, [QuestionAnswerItem], Bool) -> Void,
        onRate: ((Int, String) -> Void)? = nil, onSelectBackend: ((String) -> Void)? = nil,
        onSelectModel: ((String) -> Void)? = nil,
        onSelectThinkingLevel: ((String) -> Void)? = nil,
        onCompact: (() -> Void)? = nil,
        onSelectScope: ((SessionScope) -> Void)? = nil,
        onLogout: (() -> Void)? = nil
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
        self.onSteer = onSteer
        self.onFollowUp = onFollowUp
        self.onRevokeQueued = onRevokeQueued
        self.onRegenerate = onRegenerate
        self.onCancelTool = onCancelTool
        self.onSelectSession = onSelectSession; self.onNewSession = onNewSession
        self.onDeleteSession = onDeleteSession; self.onSend = onSend
        self.onStop = onStop; self.onApprove = onApprove
        self.onAnswer = onAnswer; self.onRate = onRate
        self.onSelectBackend = onSelectBackend
        self.onSelectModel = onSelectModel
        self.onSelectThinkingLevel = onSelectThinkingLevel
        self.onCompact = onCompact
        self.onSelectScope = onSelectScope
        self.onLogout = onLogout
    }

    public var body: some View {
        rootLayout
            .sheet(item: pendingQuestionBinding) { pending in
                QuestionSheet(question: pending) { answers, skipped in
                    onAnswer(pending.questionId, answers, skipped)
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
                    onLogout: onLogout,
                    onSelectScope: { onSelectScope?($0) }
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
            messageArea
            if !queuedSteers.isEmpty {
                queuedSteerBar
            }
            if !attachments.isEmpty {
                AttachmentChipsView(attachments: attachments, onRemove: { attachments.remove(at: $0) })
            }
            ComposerView(
                text: $draft, isStreaming: isStreaming, isEnabled: !isLoadingHistory,
                isSteering: isSteering, canSteer: canSteer,
                onSend: sendDraft, onStop: onStop,
                onSteer: { text in onSteer?(text) },
                onFollowUp: { text in onFollowUp?(text) },
                onPickAttachment: { showFileImporter = true }
            )
        }
        .background(FachuanColor.background)
        .fileImporter(
            isPresented: $showFileImporter, allowedContentTypes: [.data],
            allowsMultipleSelection: true, onCompletion: handleImport
        )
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

    private var messageArea: some View {
        ScrollViewReader { proxy in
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
                    LazyVStack(alignment: .leading, spacing: FachuanSpacing.lg) {
                        ForEach(messages) { message in
                            MessageRow(
                                message: message, userName: userName, onRate: onRate,
                                onRegenerate: onRegenerate, onCancelTool: onCancelTool
                            )
                            .id(message.id)
                        }
                        Color.clear
                            .frame(height: 1)
                            .id("bottom-anchor")
                            .onAppear { isAtBottom = true }
                            .onDisappear { isAtBottom = false }
                    }
                    .frame(maxWidth: 780, alignment: .leading)
                    .padding(.horizontal, FachuanSpacing.lg)
                    .padding(.vertical, FachuanSpacing.lg)
                    .frame(maxWidth: .infinity)
                }
            }
            .onChange(of: messages.last?.content.count) { _, _ in
                if isAtBottom { scrollToLast(proxy) }
            }
            .onChange(of: messages.count) { _, _ in scrollToLast(proxy) }
            .onAppear { scrollToLast(proxy) }
            .overlay(alignment: .bottomTrailing) {
                if !isAtBottom && !messages.isEmpty {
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
    }

    private var emptyState: some View {
        VStack(spacing: FachuanSpacing.md) {
            FachuanOrb(size: 44)
            Text("你好，我是法穿 Bot")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.foreground)
            Text("可以帮你检索合同、案件材料，或起草文书。")
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.mutedForeground)
                .multilineTextAlignment(.center)
            Button("新建会话") { onNewSession(selectedScope) }
                .buttonStyle(.borderedProminent)
                .tint(FachuanColor.primary)
                .controlSize(.small)
        }
        .padding(FachuanSpacing.xxl)
        .frame(maxWidth: .infinity)
        .padding(.top, 60)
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

    private func sendDraft() {
        let text = draft.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty, !isStreaming, !isLoadingHistory else { return }
        let payload = attachments
        draft = ""
        attachments = []
        onSend(text, payload)
    }

    private func handleImport(_ result: Result<[URL], Error>) {
        guard case .success(let urls) = result else { return }
        addAttachments(from: urls)
    }

    #if os(macOS)
    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        let group = DispatchGroup()
        var urls: [URL] = []
        let lock = NSLock()
        for provider in providers where provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
            group.enter()
            provider.loadItem(forTypeIdentifier: UTType.fileURL.identifier, options: nil) { item, _ in
                defer { group.leave() }
                var url: URL?
                if let data = item as? Data {
                    url = URL(dataRepresentation: data, relativeTo: nil)
                } else if let u = item as? URL {
                    url = u
                }
                if let url {
                    lock.lock()
                    urls.append(url)
                    lock.unlock()
                }
            }
        }
        group.notify(queue: .main) {
            addAttachments(from: urls)
        }
        return !providers.isEmpty
    }
    #endif

    private func addAttachments(from urls: [URL]) {
        var loaded: [OutgoingAttachment] = []
        for url in urls {
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            let filename = url.lastPathComponent
            let ext = url.pathExtension.lowercased()
            guard Self.allowedExtensions.contains(ext) else { continue }
            if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize),
               size > Self.maxAttachmentBytes { continue }
            guard let data = try? Data(contentsOf: url), data.count <= Self.maxAttachmentBytes else { continue }
            loaded.append(OutgoingAttachment(filename: filename, mime: Self.mime(forExtension: ext), data: data))
        }
        if !loaded.isEmpty { attachments.append(contentsOf: loaded) }
    }

    /// 与后端 `apps/agent/services/attachments.py` 的 ALLOWED_EXTENSIONS / MAX_SIZE_BYTES 对齐
    private static let allowedExtensions: Set<String> = ["pdf", "docx", "doc", "png", "jpg", "jpeg", "tif", "tiff", "txt"]
    private static let maxAttachmentBytes = 20 * 1024 * 1024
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
        onSelectSession: { _ in }, onNewSession: { _ in }, onDeleteSession: { _ in },
        onSend: { _, _ in }, onStop: {}, onApprove: { _, _, _ in },
        onAnswer: { _, _, _ in }, onRate: { _, _ in }
    )
}
