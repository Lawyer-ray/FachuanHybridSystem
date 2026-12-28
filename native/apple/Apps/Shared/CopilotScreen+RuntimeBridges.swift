// MAC-03 / MAC-08 / MAC-10：CopilotScreen 运行期环境桥接与双会话分屏挂载。
// 不增加 `CopilotScreen.swift` 行数或存储属性：由内部 ViewModifier 持有 `@State` 协调器。
import SwiftUI
import FachuanKit
import FachuanKitUI

extension CopilotScreen {
    @ViewBuilder
    func attachRuntimeBridges<Content: View>(to content: Content) -> some View {
        content.modifier(
            CopilotScreenRuntimeBridgesModifier(
                model: model,
                store: store,
                windowToken: commandWindowToken,
                isActive: isActive,
                isPrivacyShielded: shouldShowPrivacyShield
            )
        )
    }
}

private struct CopilotScreenRuntimeBridgesModifier: ViewModifier {
    let model: AppModel
    let store: CopilotStore
    let windowToken: UUID
    let isActive: Bool
    let isPrivacyShielded: Bool

    #if os(macOS)
    @State private var wordEdit = LocalWordEditCoordinator()
    @State private var splitPane = SplitPaneController()
    #endif

    func body(content: Content) -> some View {
        let folderLoader = FachuanFolderFileLoader { ownerKind, ownerId, subpath in
            try await store.fetchFolderFile(ownerKind: ownerKind, ownerId: ownerId, subpath: subpath)
        }
        let withCommonBridges = content
            .environment(\.fachuanLPRService, model.makeLPRService())
            .environment(\.fachuanFolderFileLoader, folderLoader)
            .environment(\.fachuanPrivacyShielded, isPrivacyShielded)

        #if os(macOS)
        let wordHandler = FachuanLocalWordEditHandler { ctx in
            wordEdit.startEditing(context: ctx) { ownerKind, ownerId, subpath in
                try await store.fetchFolderFile(ownerKind: ownerKind, ownerId: ownerId, subpath: subpath)
            }
        }
        let primaryTitle = store.sessions.first(where: { $0.sessionId == store.currentSessionId })?.title
            ?? SplitPaneSide.primary.defaultTitle
        let secondaryTitle = store.sessions.first(where: { $0.sessionId == splitPane.secondarySessionID })?.title
            ?? SplitPaneSide.secondary.defaultTitle

        CopilotSplitPaneHost(
            controller: splitPane,
            windowToken: windowToken,
            isActive: isActive,
            primaryTitle: primaryTitle,
            secondaryTitle: secondaryTitle,
            primary: {
                withCommonBridges
                    .environment(\.fachuanLocalWordEditHandler, wordHandler)
            },
            secondary: {
                SecondarySessionPreviewPane(
                    sessions: store.sessions,
                    primarySessionID: store.currentSessionId,
                    selectedSessionID: Binding(
                        get: { splitPane.secondarySessionID },
                        set: { splitPane.secondarySessionID = $0 }
                    ),
                    fetchHistory: { sessionId in
                        try await store.fetchReadOnlyHistory(sessionId: sessionId, limit: 80)
                    },
                    onOpenInPrimary: { sessionId in
                        store.beginSelection(sessionId)
                    },
                    onClose: { splitPane.exit() }
                )
            },
            workspace: { EmptyView() }
        )
            .safeAreaInset(edge: .bottom, spacing: 0) {
                if !isPrivacyShielded && (wordEdit.isActive || wordEdit.errorMessage != nil) {
                    LocalWordEditStatusBar(
                        coordinator: wordEdit,
                        allowOverwrite: model.settings.docWriteBackEnabled,
                        apiClientProvider: { model.makeAuthenticatedAPIClient() }
                    )
                }
            }
            .onChange(of: splitPane.isEnabled) { _, enabled in
                if enabled && splitPane.secondarySessionID == nil {
                    splitPane.secondarySessionID = SplitPaneSessionPlan.defaultSecondarySessionID(
                        sessions: store.sessions,
                        excluding: store.currentSessionId
                    )
                }
            }
            .onDisappear {
                wordEdit.endActiveSession()
            }
        #else
        withCommonBridges
        #endif
    }
}

#if os(macOS)
/// MAC-03：⌘D 同窗双会话对照右侧只读历史面板（不扰动主会话草稿与流式状态）。
private struct SecondarySessionPreviewPane: View {
    let sessions: [AgentSession]
    let primarySessionID: String?
    @Binding var selectedSessionID: String?
    let fetchHistory: (String) async throws -> [AgentHistoryMessage]
    let onOpenInPrimary: (String) -> Void
    let onClose: () -> Void

    @State private var messages: [AgentHistoryMessage] = []
    @State private var isLoading = false
    @State private var errorMessage: String?

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: FachuanSpacing.sm) {
                Picker("对照会话", selection: $selectedSessionID) {
                    Text("请选择对照会话…").tag(String?.none)
                    ForEach(sessions, id: \.sessionId) { session in
                        Text(session.title.isEmpty ? "未命名会话" : session.title)
                            .tag(Optional(session.sessionId))
                    }
                }
                .labelsHidden()
                .frame(maxWidth: 260)

                Spacer(minLength: 0)

                if let sid = selectedSessionID, sid != primarySessionID {
                    Button("切到主栏") { onOpenInPrimary(sid) }
                        .buttonStyle(.bordered)
                        .controlSize(.small)
                }
                Button {
                    onClose()
                } label: {
                    Image(systemName: "xmark")
                        .font(.system(size: 11, weight: .semibold))
                        .accessibilityHidden(true)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("退出双会话分屏")
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.sm)
            .background(FachuanColor.muted.opacity(0.6))

            Divider()

            if isLoading {
                ProgressView("正在加载对照会话…")
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if let errorMessage {
                Text(errorMessage)
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .padding(FachuanSpacing.md)
                    .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
            } else if selectedSessionID == nil {
                Text("在上方选择另一条历史会话，即可与左侧主会话同窗对照阅读。")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(FachuanSpacing.lg)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else if messages.isEmpty {
                Text("该会话暂无历史消息")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: FachuanSpacing.md) {
                        ForEach(messages, id: \.messageId) { msg in
                            let isUser = msg.role == "user"
                            VStack(alignment: .leading, spacing: 4) {
                                Text(isUser ? "提问" : "法穿助手")
                                    .fachuanFont(.micro, weight: .semibold)
                                    .foregroundStyle(isUser ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground)
                                Text(msg.content)
                                    .fachuanFont(.body)
                                    .foregroundStyle(FachuanColor.foreground)
                                    .textSelection(.enabled)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            .padding(FachuanSpacing.sm)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(
                                isUser ? FachuanColor.muted.opacity(0.75) : FachuanColor.card,
                                in: RoundedRectangle(cornerRadius: FachuanRadius.card)
                            )
                        }
                    }
                    .padding(FachuanSpacing.md)
                }
            }
        }
        .background(FachuanColor.background)
        .task(id: selectedSessionID) {
            await loadSelected()
        }
    }

    private func loadSelected() async {
        guard let sid = selectedSessionID, !sid.isEmpty else {
            messages = []
            errorMessage = nil
            return
        }
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }
        do {
            messages = try await fetchHistory(sid)
        } catch {
            errorMessage = "加载对照会话失败：\(error.localizedDescription)"
        }
    }
}
#endif
