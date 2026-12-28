// 法穿 Bot 主界面核心壳：三栏布局、窗口偏好与主内容组合。
// 各领域职责已按文件拆分：
// - 配置桥接：`BotChatView+ConfigBridge.swift`
// - 弹层/生命周期：`BotChatView+Sheets.swift`
// - 消息流/滚动：`BotChatView+MessageStream.swift` + `ChatScrollSupport.swift`
// - 输入区/命令面板：`BotChatView+Composer.swift`
// - 顶栏/横幅：`BotChatView+Banners.swift`
// - 成果区检查器：`BotChatView+Workspace.swift`
// - 导出/附件：`BotChatView+ExportAndAttachments.swift`
// - 侧栏隔离/快捷卡：`BotChatSidebarContainer.swift`
// - 会话内查找：`SessionFindSheet.swift`
import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit

public struct BotChatView: View {
    public let config: BotChatConfiguration

    @State var review: SendSnapshot?
    @State var recovering = false
    @State var importerOwner: DraftOwner?
    @State var showFolderSheet = false
    @State var showSkillDrawer = false
    @State var activeDetailSection: SessionSidebarSection = .chat
    @State var showCommandPaletteOverlay = false
    /// 附件被拒的原因（不支持的格式 / 超限）——静默 `continue` 会让律师以为自己选上了
    @State var attachmentNotice: String?
    /// 历史附件下载：当前在飞的下载任务（切会话/切草稿时取消）。
    @State var attachmentDownloadTask: Task<Void, Never>?
    /// 下载成功的历史附件（弹原生预览 sheet；含文件名与字节，不落盘、不进日志）。
    @State var previewAttachment: DownloadedAttachmentPreview?
    #if os(macOS)
    @Environment(\.isEnabled) var isEnabled
    #endif
    @Environment(\.accessibilityReduceMotion) var reduceMotion
    @Environment(\.colorScheme) var colorScheme
    /// 界面字号倍率：驱动布局几何、侧栏理想宽与正文列宽决策。
    @Environment(\.fachuanTextScale) var textScale
    @State var showSessions = false
    /// 阅读位置只在当前窗口内按会话保存，不进草稿或发送快照。
    /// 放在非观察引用盒中：滚动过程写 `topID` 零视图失效，避免触发整窗（含侧栏）重绘。
    @State var readingStore = ReadingAnchorStore()
    /// 仅由底部「回到底部 / 有新内容」悬浮钮订阅的贴底态；与消息流及侧栏隔离。
    @State var scrollState = ChatScrollBottomState()
    @State var dropTargeted = false
    @State var showTaskCenter = false
    @State var showFind = false
    @State var findQuery = ""
    @State var findIndex = 0
    @State var pendingJumpMessageID: String?
    @State var exportNotice: String?
    /// 更早历史未加载时，点导出先停在「导出部分 / 先加载全部再导出」的选择条，不静默写 partial 文件。
    @State var exportPrompt: SessionExportPrompt?
    /// 全量导出状态机（驱动 loadOlderHistory 翻页到 hasOlder == false 并以权威条数收口为 complete）。
    @State var fullExport: SessionFullExportState?
    /// 全量导出的原导出参数（翻页完成后按同一格式/敏感选项写出）。
    @State var fullExportRequest: SessionExportPrompt?
    @State var fullExportWatchdog: Task<Void, Never>?
    /// 「复制整段答复」命中敏感内容（思考/工具）时的待确认载荷。
    @State var pendingSensitiveCopy: SessionExporter.SessionClipboardPayload?
    @State var measuredWidth: CGFloat = 0
    /// W23-03：三栏列宽/开合偏好（按账号 × 窗口角色分键，不用裸 @SceneStorage）。
    @State var layoutPreferences = ChatLayoutPreferences.default
    @State var layoutPreferencesLoaded = false
    @State var columnVisibility: NavigationSplitViewVisibility = .all
    @State var renderCache = MarkdownRenderCache()
    /// C1：当前窗口的成果区状态（切会话时由壳层重置或按会话隔离）。
    @State var workspace = WindowWorkspaceState(account: .temporary, session: "local")
    @State var workspaceBodyState: WorkspaceBodyState = .missing
    @State var workspaceCitation: Citation?
    @State var lastClosedSelection: WorkspaceSelection?
    @State var lastHandledWorkspaceReopenTrigger: UUID?
    /// C4：按 `DraftArtifactID` 隔离的候选稿与逐条修订历史（支持采纳/保留/撤回/重做）。
    @State var draftArtifacts: [DraftArtifactID: DraftArtifact] = [:]
    /// C3：本机核验记录（仅本机未同步，按目标 key 存储）。
    @State var localVerificationRecords: [String: [EvidenceVerificationRecord]] = [:]
    @State var showMultiLane = false
    @State var multiLaneSelection: MultiLaneSelection
    @State var showMemoryNote = false
    @State var memoryDraft = MemoryNoteDraft()
    @State var memoryRetainReason: MemoryNoteRetainReason?
    @State var isSubmittingMemoryNote = false
    @State var showReviewSynthesis = false
    @State var lastHandledTaskCenterTrigger: UUID?
    /// C13：正在取消排队的会话集合（按会话防连点，切会话不互相禁用）。
    @State var cancellingTaskSessionIds: Set<String> = []
    /// C13：按会话保存最近一次取消回执（同一份任务中心同源文案；切走不串显、切回仍可看到）。
    @State var taskCancelNotices: [String: TaskCancelTopBarModel.Notice] = [:]
    @State var composerFocusRequest: UUID?
    /// 点击悬浮审批条「详情」（或高风险/对象不明点「同意」）时打开完整 ApprovalSheet。
    @State var detailApprovalID: String?
    /// 多条待审批时的当前选中项（按 id 记忆，处理/消失后由队列模型回退到第一条）。
    @State var approvalQueue = PendingQueueSelection()
    /// 多条待答提问时的当前选中项（QuestionSheet 队列导航）。
    @State var questionQueue = PendingQueueSelection()
    /// 从任务中心「审批 / 回答」入口而来时，等待目标会话待办列表就绪后选中该条。
    @State var pendingQueueRequest: PendingQueueRequest?

    /// 推荐入口：使用领域聚合配置 `BotChatConfiguration`。
    public init(config: BotChatConfiguration) {
        self.config = config
        let initialLanes = config.conversation.selectedAgents.map {
            MultiLaneChoice(kind: $0.kind, model: $0.model, thinkingLevel: $0.thinkingLevel)
        }
        _multiLaneSelection = State(initialValue: MultiLaneSelection(
            lanes: initialLanes,
            defaultKind: config.conversation.selectedBackend
        ))
    }

    public var body: some View {
        bodyWithSessionActions
    }

    // MARK: - Layout & Preferences

    var layoutPolicy: ChatLayoutPolicy { .default }

    var layoutDecision: ChatLayoutDecision {
        ChatLayout.decide(width: layoutWidth ?? measuredWidth,
                          sidebarPreferred: layoutPreferences.sidebarVisible,
                          inspectorOpen: workspace.isOpen,
                          sidebarPreferredWidth: layoutPreferences.sidebarWidth,
                          inspectorPreferredWidth: layoutPreferences.inspectorWidth,
                          policy: layoutPolicy,
                          textScale: textScale)
    }

    /// 当前有效阅读宽度（正文列 / Composer / 横幅 / 空态统一同宽；宽屏自动放宽，上限 < Web max-w-6xl）。
    var effectiveReadingWidth: CGFloat {
        FachuanReadingTypography.readingColumnWidth(base: layoutDecision.readingWidth, textScale: textScale)
    }

    /// 实际喂给 `.navigationSplitViewColumnWidth(ideal:)` 的侧栏理想宽：
    /// 持久化偏好可能到 368，窄窗下必须夹到 `layoutDecision.sidebarMaximumWidth`，
    /// 否则分栏内禀最小宽大于可用宽度，AppKit 会把分栏居中导致侧栏左侧被裁。
    var sidebarColumnIdealWidth: CGFloat {
        max(layoutPolicy.sidebarMinimumWidth,
            min(layoutDecision.sidebarWidth, layoutDecision.sidebarMaximumWidth))
    }

    /// 系统 `.inspector` 的开关绑定：读 `showsDockedInspector`，关闭时沿用「记住上次选中再 close」。
    private var dockedInspectorBinding: Binding<Bool> {
        Binding(
            get: { showsDockedInspector },
            set: { isPresented in
                guard !isPresented, workspace.isOpen else { return }
                lastClosedSelection = workspace.selection
                workspace.close()
            }
        )
    }

    /// 临时账号（未登录）的 identifier 每次启动都是新 UUID，不能落盘。
    private func layoutOwnerIdentifier(_ account: AccountNamespace) -> String? {
        account.isPersistent ? account.identifier : nil
    }

    func loadLayoutPreferences(for account: AccountNamespace) {
        let loaded: ChatLayoutPreferences
        if let owner = layoutOwnerIdentifier(account) {
            loaded = ChatLayoutPreferencesStore().load(accountIdentifier: owner, role: windowRole, policy: layoutPolicy)
        } else {
            loaded = ChatLayoutPreferences.default.sanitized(policy: layoutPolicy)
        }
        layoutPreferences = loaded
        layoutPreferencesLoaded = true
        let visibility: NavigationSplitViewVisibility = loaded.sidebarVisible ? .all : .detailOnly
        if columnVisibility != visibility { columnVisibility = visibility }
    }

    func saveLayoutPreferences() {
        guard let owner = layoutOwnerIdentifier(workspaceAccount) else { return }
        ChatLayoutPreferencesStore().save(layoutPreferences, accountIdentifier: owner,
                                          role: windowRole, policy: layoutPolicy)
    }

    /// 侧栏列宽由系统分栏拖拽产生，只能用 GeometryReader 观测后回写；写入前 clamp 到 policy 区间。
    /// 窗口变窄时列宽会被决策夹到 `layoutDecision.sidebarWidth`，那不是用户拖拽的结果，不回写偏好。
    private func persistSidebarWidth(_ width: CGFloat) {
        guard layoutPreferencesLoaded, layoutOwnerIdentifier(workspaceAccount) != nil,
              width.isFinite, width >= 1 else { return }
        if abs(width - layoutDecision.sidebarWidth) < 1 { return }
        let clamped = min(max(width, layoutPolicy.sidebarMinimumWidth), layoutPolicy.sidebarMaximumWidth)
        guard abs(clamped - layoutPreferences.sidebarWidth) >= 1 else { return }
        layoutPreferences.sidebarWidth = clamped
        saveLayoutPreferences()
    }

    var showsDockedInspector: Bool {
        #if os(macOS)
        return workspace.isOpen && layoutDecision.canShowInspector
        #else
        return false
        #endif
    }

    func openTaskCenterView() {
        #if os(macOS)
        activeDetailSection = .taskCenter
        #else
        showTaskCenter = true
        #endif
    }

    func openSkillsView() {
        #if os(macOS)
        activeDetailSection = .skills
        #else
        showSkillDrawer = true
        #endif
    }

    private var sessionListView: some View {
        EquatableSessionListContainer(
            sessions: sessions,
            scopeOptions: scopeOptions,
            currentSessionId: activeDetailSection == .chat ? currentSessionId : nil,
            userName: userName,
            selectedScope: selectedScope,
            pendingSessionIds: pendingSessionIds,
            runningSessionIds: runningSessionIds,
            accountKey: accountKey,
            windowToken: windowToken,
            usageSummary: usageSummary,
            networkStatus: networkStatus,
            // 侧栏「技能与 MCP」角标统计用户/团队/律所自建技能 + 已启用的外部 MCP 服务
            skillsCount: skills.filter { $0.scope != "builtin" && $0.enabled && $0.effective }.count
                + mcpSlice.overview.externalServers.filter(\.enabled).count,
            intakeCount: wechatIntakeRecords.count,
            activeSection: activeDetailSection,
            draftSelectionGeneration: input.owner?.selection.generation,
            hasFolderLoader: onLoadFolder != nil,
            hasRename: onRenameSession != nil,
            hasLogout: onLogout != nil,
            hasRefresh: onRefreshSessions != nil,
            hasSettings: onOpenSettings != nil,
            onSelect: { id in
                showSessions = false
                activeDetailSection = .chat
                onSelectSession(id)
            },
            onNewSession: { scope in
                showSessions = false
                activeDetailSection = .chat
                onNewSession(scope)
            },
            onDelete: onDeleteSession,
            onRename: onRenameSession,
            onLogout: onLogout,
            onSelectScope: { scope in
                showSessions = false
                activeDetailSection = .chat
                onSelectScope?(scope)
            },
            onOpenTaskCenter: {
                showSessions = false
                openTaskCenterView()
            },
            onLoadFolder: onLoadFolder,
            onRefresh: onRefreshSessions,
            onOpenSettings: onOpenSettings,
            onNetworkRecheck: onNetworkRecheck,
            onNetworkDismiss: onNetworkDismiss,
            onOpenSkills: {
                showSessions = false
                handleManageSkills()
            },
            onOpenCommandPaletteHost: {
                #if os(macOS)
                return {
                    FachuanMotion.run(reduceMotion: reduceMotion, animation: .easeOut(duration: 0.14)) {
                        showFind = false
                        showCommandPaletteOverlay = true
                    }
                }
                #else
                return nil
                #endif
            }()
        )
        .equatable()
    }

    @ViewBuilder
    var rootLayout: some View {
        #if os(iOS)
        NavigationStack {
            chatContent
                .navigationTitle("法穿 Bot")
                .navigationBarTitleDisplayMode(.inline)
                .toolbar {
                    ToolbarItem(placement: .topBarLeading) {
                        Button { showSessions = true } label: {
                            Image(systemName: "list.bullet").accessibilityHidden(true)
                        }
                        .accessibilityLabel("会话列表")
                    }
                    ToolbarItem(placement: .topBarTrailing) {
                        Button { showFind = true } label: {
                            Image(systemName: "magnifyingglass").accessibilityHidden(true)
                        }
                        .accessibilityLabel("在当前会话查找")
                    }
                }
        }
        .sheet(isPresented: $showSessions) {
            NavigationStack {
                sessionListView
                    .navigationTitle("会话")
                    .navigationBarTitleDisplayMode(.inline)
                    .toolbar {
                        ToolbarItem(placement: .confirmationAction) { Button("完成") { showSessions = false } }
                    }
            }
        }
        #else
        Group {
            if layoutDecision.mode == .wide {
                NavigationSplitView(columnVisibility: $columnVisibility) {
                    sessionListView
                        // 后台的 Bot 仍保留草稿；要在侧栏这一列移除系统按钮，禁用视图只会把它变灰。
                        .toolbar(removing: isEnabled ? nil : .sidebarToggle)
                        // 列宽放在 toolbar(removing:) 外层，否则系统分栏会回落到 140 pt。
                        // 列宽全部读 ChatLayoutPolicy：ideal 取持久化偏好并按可用宽度夹紧，max 同源。
                        .navigationSplitViewColumnWidth(
                            min: layoutPolicy.sidebarMinimumWidth,
                            ideal: sidebarColumnIdealWidth,
                            max: layoutDecision.sidebarMaximumWidth
                        )
                        .background(GeometryReader { proxy in
                            Color.clear
                                .onChange(of: proxy.size.width) { _, width in
                                    persistSidebarWidth(width)
                                }
                        })
                } detail: {
                    macOSDetailPaneWithOptionalInspector
                }
            } else {
                // B1：小 Mac / iPad 分屏自动收侧栏，聊天优先；侧栏从工具栏按钮以 sheet 打开。
                NavigationStack {
                    macOSDetailPane
                        .toolbar {
                            ToolbarItem(placement: .navigation) {
                                Button { showSessions = true } label: {
                                    Image(systemName: "list.bullet").accessibilityHidden(true)
                                }
                                .accessibilityLabel("会话列表")
                            }
                        }
                }
            }
        }
        .sheet(isPresented: $showSessions) { sessionListView }
        #endif
    }

    #if os(macOS)
    /// 检查器只在能真正停靠时挂 `.inspector` 修饰符。
    ///
    /// AppKit `NSSplitView` 会把所有挂载列的 ideal 之和当作分栏内禀最小宽（即使 isPresented=false）；
    /// 挂着 `.inspector` 而窗口又放不下三列时，系统不会压缩列，而是把整张分栏居中（origin.x < 0），
    /// 侧栏左侧被裁掉。因此 `canShowInspector == false` 时根本不挂修饰符，由既有的 sheet 分支展示成果区；
    /// 停靠时也不给详情硬加 `minWidth: chatMinimumWidth`——聊天可用宽度由 `ChatLayout` 的列宽夹紧保证。
    @ViewBuilder
    var macOSDetailPaneWithOptionalInspector: some View {
        if layoutDecision.canShowInspector {
            macOSDetailPane
                .frame(maxWidth: .infinity)
                .inspector(isPresented: dockedInspectorBinding) {
                    workspaceInspectorView
                        .inspectorColumnWidth(
                            min: layoutPolicy.inspectorMinimumWidth,
                            ideal: layoutDecision.inspectorWidth,
                            max: layoutDecision.inspectorMaximumWidth
                        )
                }
        } else {
            macOSDetailPane
                .frame(minWidth: layoutPolicy.chatMinimumWidth, maxWidth: .infinity)
        }
    }
    #endif

    /// macOS 空对话且无阻塞提示/审批时采用居中迎宾画布，将悬浮输入框直接置于问候语与快捷胶囊之间。
    var usesCenteredEmptyHero: Bool {
        #if os(macOS)
        return messages.isEmpty
            && !isLoadingHistory
            && (errorMessage ?? "").isEmpty
            && input.status == nil
            && approvals.isEmpty
        #else
        return false
        #endif
    }

    var chatContent: some View {
        VStack(spacing: 0) {
            if showsTopBar { topBar }
            if let crossDeviceBanner {
                CrossDeviceBannerView(
                    model: crossDeviceBanner,
                    onRecheck: onCrossDeviceRecheck,
                    onDismiss: onCrossDeviceDismiss
                )
                .frame(maxWidth: effectiveReadingWidth)
                .frame(maxWidth: .infinity)
                .padding(.horizontal, FachuanSpacing.lg)
                .padding(.top, FachuanSpacing.xs)
            }
            if currentScope?.kind == .caseGroup,
               let caseId = currentScope?.refId,
               caseDeadlineSlice.caseId == caseId {
                CaseDeadlineStrip(
                    deadlines: caseDeadlineSlice.deadlines,
                    isLoading: caseDeadlineSlice.isLoading,
                    hasLoaded: caseDeadlineSlice.hasLoaded,
                    errorMessage: caseDeadlineSlice.errorMessage,
                    onRetry: caseDeadlineSlice.onRetry, onOpenWeb: deadlineWebAction,
                    onSyncToCalendar: caseDeadlineSlice.onSyncToCalendar
                )
                .frame(maxWidth: effectiveReadingWidth)
                .frame(maxWidth: .infinity)
                .padding(.horizontal, FachuanSpacing.lg)
                .padding(.top, FachuanSpacing.xs)
            }
            if let notice = visibleTaskCancelNotice {
                taskCancelNoticeView(notice)
            }
            if let networkStatus, networkStatus.isVisible {
                NetworkStatusBanner(
                    model: networkStatus,
                    onRecheck: onNetworkRecheck,
                    onDismiss: onNetworkDismiss
                )
                .frame(maxWidth: effectiveReadingWidth)
                .frame(maxWidth: .infinity)
                .padding(.horizontal, FachuanSpacing.lg)
                .padding(.top, FachuanSpacing.xs)
            }
            if let uiActionBanner {
                uiActionBannerView(uiActionBanner)
            }
            if let errorMessage, !errorMessage.isEmpty {
                errorBanner(errorMessage)
            }
            if usesCenteredEmptyHero {
                emptyStateView(showsCenteredComposer: true) {
                    VStack(spacing: 0) {
                        composerPreDockAccessories
                        composerWithPanels
                    }
                }
            } else {
                messageArea
                composerPreDockAccessories
                exportAssistantBar
                if let status = input.status {
                    let titles = Dictionary(sessions.map { ($0.sessionId, $0.title) }, uniquingKeysWith: { first, _ in first })
                    RunStatusView(status: status, input: input, sessionTitles: titles, select: onSelectSession)
                        .id(status.id)
                }
                if let pendingApproval = selectedApproval {
                    let queue = orderedApprovals
                    InlineApprovalBar(
                        approval: pendingApproval,
                        entry: approvalEntries[pendingApproval.approvalId],
                        isActionable: approvalEntries[pendingApproval.approvalId]?.isActionable,
                        ownershipNote: approvalOwnershipNote(pendingApproval),
                        queuedCount: queue.count,
                        queueIndex: approvalQueue.index(in: queue.map(\.approvalId)) ?? 0,
                        onSelectPrevious: {
                            let ids = orderedApprovals.map(\.approvalId)
                            approvalQueue.step(-1, in: ids)
                        },
                        onSelectNext: {
                            let ids = orderedApprovals.map(\.approvalId)
                            approvalQueue.step(1, in: ids)
                        },
                        onOpenDetail: { detailApprovalID = pendingApproval.approvalId },
                        onDecide: { approved, reason in
                            onApprove(pendingApproval.approvalId, approved, reason)
                        }
                    )
                    .frame(maxWidth: effectiveReadingWidth)
                    .frame(maxWidth: .infinity)
                    .padding(.horizontal, FachuanSpacing.lg)
                    .padding(.bottom, FachuanSpacing.sm)
                }
                composerWithPanels
            }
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
        .alert("复制敏感内容？", isPresented: pendingSensitiveCopyBinding, presenting: pendingSensitiveCopy) { payload in
            Button("取消", role: .cancel) { pendingSensitiveCopy = nil }
            Button("仍要复制") {
                finishCopy(payload)
                pendingSensitiveCopy = nil
            }
        } message: { payload in
            Text(payload.preflight.sensitivityNotice ?? "包含思考过程或工具调用记录，请确认后再粘贴到外部文档。")
        }
        .sheet(item: approvalDetailBinding) { presented in
            // `sheet(item:)` 的闭包参数是首次弹出时的快照；队列切换时从动态绑定取当前项，避免详情停留在旧审批。
            let approval = approvalDetailBinding.wrappedValue ?? presented
            let queue = orderedApprovals
            let ids = queue.map(\.approvalId)
            let index = ids.firstIndex(of: approval.approvalId) ?? 0
            ApprovalSheet(
                approval: approval,
                isActionable: approvalEntries[approval.approvalId]?.isActionable,
                ownershipNote: approvalOwnershipNote(approval),
                onDecide: { approved, reason in
                    detailApprovalID = nil
                    onApprove(approval.approvalId, approved, reason)
                }
            )
            .id(approval.approvalId)
            .overlay(alignment: .topTrailing) {
                if queue.count > 1 {
                    HStack(spacing: FachuanSpacing.xs) {
                        Button {
                            approvalQueue.step(-1, in: ids)
                            detailApprovalID = approvalQueue.selectedID(in: ids)
                        } label: {
                            Image(systemName: "chevron.left")
                                .accessibilityLabel("上一条审批详情")
                        }
                        .buttonStyle(.borderless)
                        .disabled(index <= 0)
                        .accessibilityIdentifier("approval.sheet.previous")

                        Text("第 \(index + 1)/\(queue.count) 条")
                            .font(FachuanType.meta.weight(.medium))
                            .foregroundStyle(FachuanColor.accentPillFg)
                            .monospacedDigit()
                            .padding(.horizontal, 8)
                            .padding(.vertical, 2)
                            .background(FachuanColor.accentPillBg, in: Capsule())
                            .accessibilityLabel("第 \(index + 1) 条，共 \(queue.count) 条待审批")

                        Button {
                            approvalQueue.step(1, in: ids)
                            detailApprovalID = approvalQueue.selectedID(in: ids)
                        } label: {
                            Image(systemName: "chevron.right")
                                .accessibilityLabel("下一条审批详情")
                        }
                        .buttonStyle(.borderless)
                        .disabled(index >= queue.count - 1)
                        .accessibilityIdentifier("approval.sheet.next")
                    }
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, 6)
                    .background(FachuanColor.card, in: Capsule())
                    .overlay(Capsule().strokeBorder(FachuanColor.border, lineWidth: 1))
                    .padding(FachuanSpacing.sm)
                }
            }
        }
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
