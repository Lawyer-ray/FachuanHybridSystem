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
    public let userName: String?
    public let onSelectSession: (String) -> Void
    public let onNewSession: () -> Void
    public let onDeleteSession: (String) -> Void
    public let onSend: (String, [OutgoingAttachment]) -> Void
    public let onStop: () -> Void
    public let onApprove: (String, Bool, String) -> Void
    public let onAnswer: (String, [QuestionAnswerItem], Bool) -> Void
    public let onRate: ((Int, String) -> Void)?
    public let onSelectBackend: ((String) -> Void)?
    public let onLogout: (() -> Void)?

    @State private var draft = ""
    @State private var attachments: [OutgoingAttachment] = []
    @State private var showFileImporter = false
    @State private var showSessions = false

    public init(
        messages: [CopilotMessage], sessions: [AgentSession], currentSessionId: String?,
        isStreaming: Bool, isLoadingHistory: Bool = false,
        approvals: [PendingApproval], questions: [PendingQuestion],
        backends: [BackendOption], selectedBackend: String?, userName: String? = nil,
        onSelectSession: @escaping (String) -> Void, onNewSession: @escaping () -> Void,
        onDeleteSession: @escaping (String) -> Void,
        onSend: @escaping (String, [OutgoingAttachment]) -> Void, onStop: @escaping () -> Void,
        onApprove: @escaping (String, Bool, String) -> Void,
        onAnswer: @escaping (String, [QuestionAnswerItem], Bool) -> Void,
        onRate: ((Int, String) -> Void)? = nil, onSelectBackend: ((String) -> Void)? = nil,
        onLogout: (() -> Void)? = nil
    ) {
        self.messages = messages; self.sessions = sessions
        self.currentSessionId = currentSessionId; self.isStreaming = isStreaming
        self.isLoadingHistory = isLoadingHistory
        self.approvals = approvals; self.questions = questions
        self.backends = backends; self.selectedBackend = selectedBackend
        self.userName = userName
        self.onSelectSession = onSelectSession; self.onNewSession = onNewSession
        self.onDeleteSession = onDeleteSession; self.onSend = onSend
        self.onStop = onStop; self.onApprove = onApprove
        self.onAnswer = onAnswer; self.onRate = onRate
        self.onSelectBackend = onSelectBackend; self.onLogout = onLogout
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
                    sessions: sessions, currentSessionId: currentSessionId, userName: userName,
                    onSelect: { id in showSessions = false; onSelectSession(id) },
                    onNew: { showSessions = false; onNewSession() },
                    onDelete: onDeleteSession,
                    onLogout: onLogout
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
                sessions: sessions, currentSessionId: currentSessionId, userName: userName,
                onSelect: onSelectSession, onNew: onNewSession, onDelete: onDeleteSession,
                onLogout: onLogout
            )
            .navigationSplitViewColumnWidth(min: 220, ideal: 240, max: 300)
        } detail: {
            chatContent
        }
        #endif
    }

    private var chatContent: some View {
        VStack(spacing: 0) {
            backendHeader
            messageArea
            if !attachments.isEmpty {
                AttachmentChipsView(attachments: attachments, onRemove: { attachments.remove(at: $0) })
            }
            ComposerView(
                text: $draft, isStreaming: isStreaming, isEnabled: !isLoadingHistory,
                onSend: sendDraft, onStop: onStop,
                onPickAttachment: { showFileImporter = true }
            )
        }
        .background(FachuanColor.background)
        .fileImporter(
            isPresented: $showFileImporter, allowedContentTypes: [.data],
            allowsMultipleSelection: true, onCompletion: handleImport
        )
        .sheet(item: pendingApprovalBinding) { approval in
            ApprovalSheet(approval: approval) { approved, reason in
                onApprove(approval.approvalId, approved, reason)
            }
        }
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

    private var backendHeader: some View {
        HStack(spacing: FachuanSpacing.xs) {
            if availableBackends.isEmpty {
                Text("暂无可用后端")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                Picker("后端", selection: backendSelectionBinding) {
                    ForEach(availableBackends) { Text($0.label).tag($0.kind) }
                }
                .labelsHidden()
                .pickerStyle(.menu)
                .font(FachuanType.meta)
            }
            Spacer()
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
                            MessageRow(message: message, userName: userName, onRate: onRate)
                                .id(message.id)
                        }
                    }
                    .frame(maxWidth: 780, alignment: .leading)
                    .padding(.horizontal, FachuanSpacing.lg)
                    .padding(.vertical, FachuanSpacing.lg)
                    .frame(maxWidth: .infinity)
                }
            }
            .onChange(of: messages.last?.content.count) { _, _ in scrollToLast(proxy) }
            .onChange(of: messages.count) { _, _ in scrollToLast(proxy) }
            .onAppear { scrollToLast(proxy) }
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
            Button("新建会话", action: onNewSession)
                .buttonStyle(.borderedProminent)
                .tint(FachuanColor.primary)
                .controlSize(.small)
        }
        .padding(FachuanSpacing.xxl)
        .frame(maxWidth: .infinity)
        .padding(.top, 60)
    }

    private func scrollToLast(_ proxy: ScrollViewProxy) {
        guard let lastId = messages.last?.id else { return }
        withAnimation(.easeOut(duration: 0.15)) { proxy.scrollTo(lastId, anchor: .bottom) }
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
        onSelectSession: { _ in }, onNewSession: {}, onDeleteSession: { _ in },
        onSend: { _, _ in }, onStop: {}, onApprove: { _, _, _ in },
        onAnswer: { _, _, _ in }, onRate: { _, _ in }
    )
}
