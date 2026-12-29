// MAC-03 / MAC-08 / MAC-10：CopilotScreen 运行期环境桥接与双会话分屏挂载。
// 不增加 `CopilotScreen.swift` 行数或存储属性：由内部 ViewModifier 持有 `@State` 协调器。
import SwiftUI
#if os(macOS)
import PDFKit
#endif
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

    @State private var verificationLedger = EvidenceVerificationLedger()
    @State private var nudgeFeed = SquirrelNudgeFeed()
    @State private var showAudioTranscriber = false

    #if os(macOS)
    @State private var wordEdit = LocalWordEditCoordinator()
    @State private var splitPane = SplitPaneController()
    #endif

    func body(content: Content) -> some View {
        let folderLoader = FachuanFolderFileLoader { ownerKind, ownerId, subpath in
            try await store.fetchFolderFile(ownerKind: ownerKind, ownerId: ownerId, subpath: subpath)
        }
        let botSaveHandler = FachuanBotSaveHandler { draft in
            let clean = draft.normalized
            _ = try await store.saveBot(
                botId: clean.botId,
                name: clean.name,
                agentKind: clean.agentKind,
                model: clean.model,
                scopeOrigin: clean.scopeOrigin,
                scopeRefId: clean.scopeRefId,
                approvalTier: clean.approvalTier,
                skills: clean.skills,
                instructions: clean.instructions
            )
        }
        let skillManageBridge = FachuanSkillManageBridge(
            fetchDetail: { key in try await store.fetchSkillDetail(key: key) },
            update: { key, payload in try await store.updateSkill(key: key, payload) },
            duplicate: { key in try await store.duplicateSkill(key: key) }
        )
        let verificationBridge = FachuanVerificationPersistenceBridge(
            records: verificationLedger.recordsByKey,
            onRecord: { record in
                Task { @MainActor in
                    await verificationLedger.record(record, account: store.draft.key.account)
                }
            },
            onExportMarkdown: {
                let scopeTitle = store.currentScope?.title ?? ""
                if let md = EvidenceCrossExaminationExport.markdown(
                    records: verificationLedger.allRecords,
                    isPrivacyShielded: isPrivacyShielded,
                    scopeTitle: scopeTitle
                ) {
                    _ = fachuanSaveData(Data(md.utf8), suggestedName: "证据三性质证表.md")
                }
            },
            onExportCSV: {
                if let csv = EvidenceCrossExaminationExport.csv(
                    records: verificationLedger.allRecords,
                    isPrivacyShielded: isPrivacyShielded
                ) {
                    _ = fachuanSaveData(Data(csv.utf8), suggestedName: "证据三性质证表.csv")
                }
            }
        )
        let withCommonBridges = content
            .environment(\.fachuanLPRService, model.makeLPRService())
            .environment(\.fachuanFolderFileLoader, folderLoader)
            .environment(\.fachuanPrivacyShielded, isPrivacyShielded)
            .environment(\.fachuanBotSaveHandler, botSaveHandler)
            .environment(\.fachuanSkillManageBridge, skillManageBridge)
            .environment(\.fachuanVerificationBridge, verificationBridge)
            .environment(\.squirrelNudgeContext, nudgeFeed.sidebarContext)
            .environment(\.fachuanOpenAudioTranscriber, { showAudioTranscriber = true })
            .environment(\.fachuanActivityStatus, FachuanActivityStatus(
                notice: store.activityNotice,
                workReport: store.activeWorkReport
            ))
            .task(id: store.draft.key.account.identifier) {
                await verificationLedger.load(account: store.draft.key.account)
                nudgeFeed.switchAccount(accountKey: store.draft.key.account.identifier)
                nudgeFeed.onAction = { nudge in
                    if let caseId = nudge.caseId, caseId > 0 {
                        model.openInWeb(path: FachuanRoutes.caseWebPath(caseId))
                    } else {
                        model.requestedOpenTaskCenter = UUID()
                    }
                }
                let client = model.makeAuthenticatedAPIClient()
                while !Task.isCancelled {
                    await nudgeFeed.refreshIfDue(
                        client: client,
                        isPrivacyShielded: model.isPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
                    )
                    do {
                        try await Task.sleep(for: SquirrelNudgeFeed.heartbeatInterval)
                    } catch {
                        return
                    }
                }
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanOpenAudioTranscriber)) { _ in
                guard isActive, !isPrivacyShielded else { return }
                showAudioTranscriber = true
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanNotificationViewRevisions)) { _ in
                guard isActive else { return }
                SessionWindowNotification.post(.fachuanToggleInspector, windowToken: windowToken)
            }
            .onReceive(NotificationCenter.default.publisher(for: .fachuanNotificationAnswerNow)) { _ in
                guard isActive else { return }
                Task { @MainActor in await store.loadPending() }
            }
            .sheet(isPresented: $showAudioTranscriber) {
                LocalAudioTranscriberSheet(
                    onFillDraft: { text in
                        let existing = store.draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
                        let merged = existing.isEmpty ? text : existing + "\n\n" + text
                        store.setDraftText(merged, for: store.draftOwner)
                    },
                    onSaveNote: { text in
                        let existing = store.draft.text.trimmingCharacters(in: .whitespacesAndNewlines)
                        let merged = existing.isEmpty ? "【录音纪要】\n" + text : existing + "\n\n【录音纪要】\n" + text
                        store.setDraftText(merged, for: store.draftOwner)
                    },
                    onClose: { showAudioTranscriber = false }
                )
            }

        #if os(macOS)
        let presenter = CourtroomPresenterController.shared
        let presenterBridge = FachuanPresenterPushHandler(
            isPresenting: { presenter.isPresenting },
            pushEvidence: { data, page, spotlight in
                if !presenter.isPresenting { _ = presenter.startPresentation() }
                presenter.pushEvidence(data: data, page: page, spotlightRect: spotlight)
            },
            pushTimeline: { lines in
                if !presenter.isPresenting { _ = presenter.startPresentation() }
                presenter.pushTimeline(lines: lines)
            },
            pushRelations: { lines in
                if !presenter.isPresenting { _ = presenter.startPresentation() }
                presenter.pushRelations(lines: lines)
            }
        )
        let wordHandler = FachuanLocalWordEditHandler { ctx in
            wordEdit.onSyncedToServer = { ownerKind, ownerID, subpath in
                _ = WebBridgeHostAdapter.shared.notifyOnlyOfficeDirty(
                    ownerKind: ownerKind, ownerId: ownerID, subpath: subpath, dirty: true
                )
            }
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
                    .environment(\.fachuanPresenterPushHandler, presenterBridge)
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
                VStack(spacing: 0) {
                    if !isPrivacyShielded && presenter.isPresenting {
                        let slide = presenter.stageState.currentSlide
                        let currentPage: Int = {
                            if case .evidence(let page, _) = slide { return page }
                            return 0
                        }()
                        let currentSpotlight: CGRect? = {
                            if case .evidence(_, let rect) = slide { return rect }
                            return nil
                        }()
                        let pageCount = presenter.stageState.evidenceDocumentData.flatMap {
                            PDFDocument(data: $0)?.pageCount
                        } ?? 0
                        PresenterDirectorBar(
                            state: presenter.stageState,
                            isActive: presenter.isPresenting,
                            pageCount: pageCount,
                            currentPage: currentPage,
                            spotlightRect: currentSpotlight,
                            onPushPage: { page in
                                if let data = presenter.stageState.evidenceDocumentData {
                                    presenter.pushEvidence(data: data, page: page, spotlightRect: nil)
                                }
                            },
                            onSyncSpotlight: { rect in
                                if let data = presenter.stageState.evidenceDocumentData {
                                    presenter.pushEvidence(data: data, page: currentPage, spotlightRect: rect)
                                }
                            },
                            onBlackout: { presenter.blackout() },
                            onEnd: { presenter.stopPresentation() }
                        )
                    }
                    if !isPrivacyShielded && (wordEdit.isActive || wordEdit.errorMessage != nil) {
                        LocalWordEditStatusBar(
                            coordinator: wordEdit,
                            allowOverwrite: model.settings.docWriteBackEnabled,
                            apiClientProvider: { model.makeAuthenticatedAPIClient() }
                        )
                    }
                }
            }
            .onChange(of: isPrivacyShielded) { _, shielded in
                if shielded {
                    wordEdit.endActiveSession()
                    showAudioTranscriber = false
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
