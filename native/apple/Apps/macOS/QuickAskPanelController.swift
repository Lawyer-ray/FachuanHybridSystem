#if os(macOS)
import AppKit
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
import FachuanKitUI

/// Spotlight 风格的全局悬浮速问面板（`⌥Space` 唤出；MAC-05 两段式原地流式 + MAC-20 `/cc` 利冲 + MAC-31 假名化 + C-12 隐私锁）。
@MainActor
final class QuickAskPanelController {
    static let shared = QuickAskPanelController()
    private var panel: QuickAskPanel?
    private(set) var session: QuickAskSessionController?
    let dictation = SpeechDictationController()
    let conflictModel = QuickAskConflictCheckModel()
    private var dictationRequestInFlight = false

    init() {
        _ = NotificationCenter.default.addObserver(
            forName: NSApplication.willResignActiveNotification, object: nil, queue: .main
        ) { [weak self] _ in
            Task { @MainActor in
                guard let self, !self.isPinned, !self.isDictationStarting else { return }
                self.dismiss()
            }
        }
    }

    var isDictationStarting: Bool { dictationRequestInFlight }
    var isPinned: Bool { session?.isPinned ?? false }

    func toggle(model: AppModel) {
        if let panel, panel.isVisible { dismiss(); return }
        guard model.canUseQuickAsk else { dismiss(); return }
        show(model: model)
    }

    func show(model: AppModel) {
        guard model.canUseQuickAsk else { dismiss(); return }
        dictation.stop(); dictation.clearError(); conflictModel.reset(); session?.resetForPrivacyLock()
        let newSession = makeSession(model: model); session = newSession
        let content = QuickAskPanelView(
            model: model, dictation: dictation, session: newSession, conflictModel: conflictModel,
            onSubmit: { [weak self] text in self?.submit(model: model, text: text) },
            onPinChange: { [weak self] pinned in self?.applyPin(pinned) },
            onPhaseChange: { [weak self] expanded in self?.resizePanel(expanded: expanded) },
            onDismiss: { [weak self] in self?.dismiss() }
        )
        let hosting = NSHostingController(rootView: content.fachuanTextScale(model.settings.textScale))
        hosting.sizingOptions = []
        let targetPanel: QuickAskPanel
        if let existing = panel {
            existing.contentViewController = hosting; targetPanel = existing
        } else {
            let created = QuickAskPanel(
                contentRect: NSRect(origin: .zero, size: QuickAskPanelMetrics.collapsedSize),
                styleMask: [.titled, .fullSizeContentView, .nonactivatingPanel], backing: .buffered, defer: false
            )
            created.titleVisibility = .hidden; created.titlebarAppearsTransparent = true
            created.isMovableByWindowBackground = true; created.level = .statusBar
            created.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            created.isFloatingPanel = true; created.hidesOnDeactivate = false
            created.animationBehavior = .none; created.becomesKeyOnlyIfNeeded = false
            created.isRestorable = false; created.backgroundColor = .clear
            created.isOpaque = false; created.hasShadow = true; created.contentViewController = hosting
            self.panel = created; targetPanel = created
        }
        targetPanel.hidesOnDeactivate = !newSession.isPinned
        let collapsed = NSRect(origin: .zero, size: QuickAskPanelMetrics.collapsedSize)
        let frameSize = targetPanel.frameRect(forContentRect: collapsed).size
        let pointerScreen = NSScreen.screens.first { $0.frame.contains(NSEvent.mouseLocation) }
        if let screen = pointerScreen ?? NSScreen.main ?? NSScreen.screens.first {
            let frame = screen.visibleFrame
            targetPanel.setFrame(NSRect(
                x: (frame.midX - frameSize.width / 2).rounded(),
                y: (frame.maxY - frameSize.height - 120).rounded(),
                width: frameSize.width, height: frameSize.height
            ), display: false)
        }
        ScreenShareStealthController.shared.applyToAllWindows()
        targetPanel.orderFrontRegardless()
        targetPanel.makeKey()
    }

    /// MAC-05：NSServices 四语义入口（审阅 / 条款风险 / 改写 / 法院短信）统一进入原地流式速问舱。
    func presentService(_ kind: QuickAskServiceKind, text: String, model: AppModel) {
        // C-12：服务入口与热键同源门禁——遮罩 / 未登录时绝不展示缓存回答或发起请求。
        guard model.canUseQuickAsk else {
            dismiss()
            return
        }
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        show(model: model)
        submit(model: model, text: kind.prompt(for: trimmed), serviceKind: kind)
    }

    /// 提交到当前速问独立会话（不改写主窗口正在看的会话），并收敛两段式面板高度。
    func submit(model: AppModel, text: String, serviceKind: QuickAskServiceKind? = nil) {
        guard model.canUseQuickAsk, let current = session else {
            session?.resetForPrivacyLock()
            dismiss()
            return
        }
        // MAC-20：识别 `/cc 主体名称` 走确定性利冲检索，不发给大模型。
        if routeConflictCheckIfNeeded(model: model, text: text, serviceKind: serviceKind, conflictModel: conflictModel) {
            resizePanel(expanded: true)
            return
        }
        let store = model.store
        let resolved = QuickAskSessionController.resolvedScope(store?.selectedScope ?? .chat)
        // MAC-31：假名化开启时速问同步出站脱敏，不泄露原文 PII。
        let outgoingText: String = {
            guard PseudonymFeatureFlag.isEnabled(),
                  let account = model.currentAccount else { return text }
            let key = "quickask:\(account.identifier):\(resolved.refId ?? 0)"
            return PseudonymSessionCoordinator.shared.pseudonymize(
                text, sessionKey: key, manualTerms: PseudonymFeatureFlag.manualTerms()
            )
        }()
        let thinking = store?.selectedThinkingLevel ?? ""
        let accepted = current.submit(
            text: outgoingText, scope: resolved,
            attachedScopeLabel: QuickAskSessionController.scopeLabel(for: resolved),
            model: store?.selectedModel ?? "", thinking: thinking,
            agents: QuickAskSessionController.agentSpecs(
                selectedAgents: store?.selectedAgents ?? [], backend: store?.selectedBackend,
                model: store?.selectedModel, thinking: thinking
            ),
            serviceKind: serviceKind
        )
        // 门禁在提交瞬间失效：resetForPrivacyLock 已清缓冲（仍 idle）→ 立刻收起面板；
        // 槽位满：phase = .failed（isExpanded=true）保留面板提示并可 ⌘R 重试。
        guard accepted || current.isExpanded else {
            dismiss()
            return
        }
        resizePanel(expanded: current.isExpanded)
    }

    private func makeSession(model: AppModel) -> QuickAskSessionController {
        let transport: QuickAskTransport
        if let apiURL = model.apiURL, let credentials = model.credentials {
            let api = LiveCopilotAPI(
                baseURL: apiURL, tokenStore: credentials, session: model.session, monitor: model.networkMonitor
            )
            transport = QuickAskTransport(api: api)
        } else {
            transport = .unavailable
        }
        let created = QuickAskSessionController(
            transport: transport,
            canUseQuickAskProvider: { [weak model] in model?.canUseQuickAsk == true },
            activeRunCountProvider: { [weak model] in model?.store?.activeRunCount ?? 0 }
        )
        let store = model.store
        created.adoptContext(
            scope: store?.selectedScope ?? .chat,
            model: store?.selectedModel ?? "", thinking: store?.selectedThinkingLevel ?? ""
        )
        created.onOpenInMain = { [weak self, weak model] sessionId in
            self?.dismiss()
            guard let model else { return }
            Task { @MainActor in await model.openQuickAskRecentSession(sessionId) }
        }
        return created
    }

    /// 两段式高度平滑切换（580×176 ↔ 580×440），顶边锚定不跳动；`accessibilityReduceMotion` 时直接跳变。
    private func resizePanel(expanded: Bool) {
        guard let panel else { return }
        let target = expanded ? QuickAskPanelMetrics.expandedSize : QuickAskPanelMetrics.collapsedSize
        let frameSize = panel.frameRect(forContentRect: NSRect(origin: .zero, size: target)).size
        var frame = panel.frame
        guard abs(frame.height - frameSize.height) > 0.5 else { return }
        frame.origin.y -= frameSize.height - frame.height
        frame.size = frameSize
        if NSWorkspace.shared.accessibilityDisplayShouldReduceMotion {
            panel.setFrame(frame, display: true)
        } else {
            NSAnimationContext.runAnimationGroup { context in
                context.duration = 0.22
                context.allowsImplicitAnimation = true
                panel.animator().setFrame(frame, display: true)
            }
        }
    }

    /// 图钉切换：钉住后 `hidesOnDeactivate = false` 且失焦不收起；取消后恢复自动收起。
    private func applyPin(_ pinned: Bool) {
        panel?.hidesOnDeactivate = !pinned
    }

    /// 速问听写统一入口：启动在途可收敛（权限弹窗关闭后恢复面板 key），面板被收起时立刻停掉迟到启动。
    func toggleDictation(
        isPrivacyBlocked: Bool,
        isLoggedIn: Bool,
        currentText: String,
        onTranscript: @escaping @MainActor (String) -> Void
    ) {
        guard QuickAskDictation.canToggle(
            isPrivacyBlocked: isPrivacyBlocked,
            isLoggedIn: isLoggedIn,
            isRecording: dictation.isRecording
        ) else { return }
        if dictation.isRecording {
            dictation.stop()
            return
        }
        guard !dictationRequestInFlight else { return }
        dictationRequestInFlight = true
        Task { @MainActor [weak self] in
            guard let self else { return }
            let scopeTitle = OpenEventBridge.shared.currentModel?.store?.currentScope?.title ?? ""
            let contextTerms = LegalSpeechLexicon.mergedTerms(
                context: LegalSpeechContext(aliases: scopeTitle.isEmpty ? [] : [scopeTitle])
            )
            await self.dictation.start(
                currentText: currentText,
                contextualTerms: contextTerms,
                onTranscript: onTranscript
            )
            self.dictationRequestInFlight = false
            if self.panel?.isVisible == true {
                // 权限弹窗可能让非活跃面板失去 key；授权成功后恢复焦点继续说话。
                self.panel?.makeKey()
            } else {
                // 面板在启动在途被收起（Esc / 隐私遮罩）：迟到的启动结果立即停掉，绝不在后台开麦。
                self.dictation.stop()
            }
        }
    }

    /// 收起面板：停录音 + C-12 立即销毁速问内存流缓冲（`resetForPrivacyLock`）再 orderOut。
    func dismiss() {
        dictation.stop()
        conflictModel.reset()
        session?.resetForPrivacyLock()
        session = nil
        panel?.hidesOnDeactivate = false
        panel?.orderOut(nil)
    }
}

/// `.nonactivatingPanel` 只保证不激活整个 App；`canBecomeKey` 让 TextField 仍能拿到键盘焦点。
private final class QuickAskPanel: NSPanel {
    override var canBecomeKey: Bool { true }

    override func resignKey() {
        super.resignKey()
        // 图钉钉住时失焦不自动收起（`hidesOnDeactivate` 也同步为 false）。
        guard !QuickAskPanelController.shared.isPinned else { return }
        // 自家 dismiss() 的 orderOut 也会回调 resignKey（此时 isVisible 已为 false）；
        // 只有用户点到别处（isVisible 仍为 true）且无系统模态时才自动关闭。
        // 听写权限弹窗在途时不自动关闭：面板保留，授权结束由 controller 恢复 key。
        guard isVisible, NSApp.modalWindow == nil else { return }
        guard !QuickAskPanelController.shared.isDictationStarting else { return }
        QuickAskPanelController.shared.dismiss()
    }
}

private struct QuickAskPanelView: View {
    @Bindable var model: AppModel
    let dictation: SpeechDictationController
    let session: QuickAskSessionController
    let conflictModel: QuickAskConflictCheckModel
    let onSubmit: (String) -> Void
    let onPinChange: (Bool) -> Void
    let onPhaseChange: (Bool) -> Void
    let onDismiss: () -> Void

    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @Environment(\.colorSchemeContrast) private var colorSchemeContrast

    @State private var prompt = ""
    @State private var attachments: [OutgoingAttachment] = []
    @State private var attachmentNotice: String?
    @State private var isDropTargeted = false
    @FocusState private var isFocused: Bool

    private var chrome: FachuanChromePlan {
        FachuanMaterial.panelChrome(
            reduceTransparency: reduceTransparency,
            increaseContrast: colorSchemeContrast == .increased
        )
    }

    /// C-12：隐私遮罩（系统锁屏 / 生物识别锁 / lockOnInactive 切后台）生效时，
    /// 面板内只显示不可用提示，不渲染输入框，也不允许任何发送/带入草稿。
    private var isPrivacyBlocked: Bool {
        !model.canUseQuickAsk
    }

    private var canDirectSend: Bool {
        guard !isPrivacyBlocked, let store = model.store else { return false }
        if !attachments.isEmpty {
            return QuickAskDraftPolicy.canAutoSend(
                text: prompt,
                attachments: attachments,
                isScopeConfirmed: store.isScopeConfirmed,
                isStreaming: store.isStreaming,
                isSubmitting: store.isSubmitting,
                isCreatingSession: store.isCreatingSession,
                runStatusBlocksSend: store.runStatus?.blocksSend == true
            )
        }
        return !prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && session.phase != .streaming
            && store.activeRunCount < QuickAskSessionController.maxConcurrent
    }

    /// 最近会话：隐私锁 / 未登录 / 无 store 时为空（不订阅也不透出会话列表）。
    private var recentSessions: [QuickAskRecentSession] {
        guard !isPrivacyBlocked, model.user != nil else { return [] }
        return model.quickAskRecentSessions()
    }

    var body: some View {
        let recent = recentSessions
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            header

            if isPrivacyBlocked {
                Text(verbatim: "当前已锁定，解锁后可使用全局速问。")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.vertical, 8)
                    .accessibilityIdentifier("quickAsk.privacyLocked")
            } else if model.user == nil {
                Text("尚未登录，请先打开主窗口登录后使用全局速问。")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.vertical, 8)
            } else if conflictModel.isActive {
                QuickAskConflictCheckPanel(
                    model: conflictModel,
                    onSaveRecord: { record in
                        let md = QuickAskConflictCheckModel.auditMarkdown(for: record)
                        fachuanCopy(md)
                        _ = fachuanSaveData(Data(md.utf8), suggestedName: "利冲初筛留痕-\(record.entity).md")
                    },
                    onDismiss: { onPhaseChange(false) }
                )
            } else if session.isExpanded {
                // MAC-05：⌘↩ 后不关闭面板，原地流式输出（580×440 展开态）。
                QuickAskResultView(session: session, onCopy: { copyAnswer() })
            } else {
                TextField("输入法律问题或粘贴待审条款…", text: $prompt, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(FachuanType.lead)
                    .lineLimit(1...2)
                    .focused($isFocused)
                    .padding(8)
                    .background(FachuanColor.card.opacity(reduceTransparency ? 1 : 0.85), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.card)
                            .stroke(FachuanColor.border, lineWidth: 1)
                    )
                    .onSubmit {
                        if canDirectSend { sendDirectly() }
                    }

                if let message = dictation.errorMessage?.trimmingCharacters(in: .whitespacesAndNewlines), !message.isEmpty {
                    QuickAskNoticeBar(message: message, icon: "mic.slash") {
                        dictation.clearError()
                    }
                }
                if let attachmentNotice, !attachmentNotice.isEmpty {
                    QuickAskNoticeBar(message: attachmentNotice, icon: "exclamationmark.triangle") {
                        self.attachmentNotice = nil
                    }
                }
                if !attachments.isEmpty {
                    QuickAskAttachmentStrip(attachments: attachments) { removeAttachment($0) }
                }

                HStack(spacing: 8) {
                    Button("粘贴剪贴板") {
                        pasteFromClipboard()
                    }
                    .controlSize(.small)

                    Button {
                        QuickAskPanelController.shared.toggleDictation(
                            isPrivacyBlocked: isPrivacyBlocked,
                            isLoggedIn: model.user != nil,
                            currentText: prompt
                        ) { transcript in
                            prompt = transcript
                        }
                    } label: {
                        Image(systemName: dictation.isRecording ? "mic.fill" : "mic")
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(dictation.isRecording ? FachuanColor.statusRedFg : FachuanColor.mutedForeground)
                            .frame(width: 26, height: 24)
                            .contentShape(Rectangle())
                            .accessibilityHidden(true)
                    }
                    .buttonStyle(.plain)
                    .background(
                        dictation.isRecording ? FachuanColor.statusRedBg : FachuanColor.card.opacity(reduceTransparency ? 1 : 0.6),
                        in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                            .stroke(dictation.isRecording ? FachuanColor.statusRed.opacity(0.28) : FachuanColor.border, lineWidth: 1)
                    )
                    .disabled(!QuickAskDictation.canToggle(
                        isPrivacyBlocked: isPrivacyBlocked,
                        isLoggedIn: model.user != nil,
                        isRecording: dictation.isRecording
                    ))
                    .accessibilityLabel(QuickAskDictation.accessibilityLabel(isRecording: dictation.isRecording))
                    .help(QuickAskDictation.helpText(isRecording: dictation.isRecording))

                    Spacer()

                    Button("带入草稿") {
                        sendToDraft()
                    }
                    .controlSize(.small)
                    .disabled(!QuickAskDraftPolicy.hasContent(text: prompt, attachments: attachments))

                    Button("直接发送 ⌘↩") {
                        sendDirectly()
                    }
                    .buttonStyle(.borderedProminent)
                    .controlSize(.small)
                    .keyboardShortcut(.return, modifiers: .command)
                    .disabled(!canDirectSend)
                }

                if !recent.isEmpty && attachments.isEmpty && attachmentNotice == nil && dictation.errorMessage == nil {
                    recentSessionsSection(recent)
                }
            }
        }
        .padding(12)
        // 两段式高度由 `QuickAskPanelMetrics` 单源控制：idle = 176，提交后 = 440。
        .frame(width: QuickAskPanelMetrics.width, height: session.isExpanded ? QuickAskPanelMetrics.expandedHeight : QuickAskPanelMetrics.collapsedHeight, alignment: .top)
        .background {
            let shape = RoundedRectangle(cornerRadius: FachuanRadius.panel + 2)
            if chrome.usesMaterial {
                shape.fill(.ultraThinMaterial)
            } else {
                shape.fill(FachuanColor.card)
            }
        }
        .overlay {
            RoundedRectangle(cornerRadius: FachuanRadius.panel + 2)
                .stroke(chrome.usesStrongBorder ? FachuanColor.borderStrong : FachuanColor.border.opacity(chrome.borderOpacity), lineWidth: chrome.borderWidth)
        }
        .overlay {
            if isDropTargeted {
                RoundedRectangle(cornerRadius: FachuanRadius.panel + 2)
                    .stroke(FachuanColor.statusBlue.opacity(0.6), style: StrokeStyle(lineWidth: 2, dash: [6]))
                    .allowsHitTesting(false)
            }
        }
        .onDrop(of: [UTType.fileURL, UTType.image], isTargeted: $isDropTargeted) { providers in
            handleDrop(providers)
        }
        .onAppear { isFocused = true }
        .onDisappear { dictation.stop() }
        .onChange(of: session.isExpanded) { _, expanded in onPhaseChange(expanded) }
        .onChange(of: isPrivacyBlocked) { _, blocked in
            guard blocked else { return }
            dictation.stop()
            prompt = ""
            attachments = []
            attachmentNotice = nil
            session.resetForPrivacyLock()
        }
        .onExitCommand { dictation.stop(); onDismiss() }
    }

    // MARK: - Subviews

    private var header: some View {
        HStack(spacing: 8) {
            Image(systemName: "sparkles")
                .font(.system(size: 13, weight: .semibold))
                .accessibilityHidden(true)
                .foregroundStyle(FachuanColor.statusPurpleFg)
            Text("法穿SI Copilot 速问")
                .font(FachuanType.lead)
                .foregroundStyle(FachuanColor.foreground)
            Text(session.attachedScopeLabel)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
                .padding(.horizontal, 6).padding(.vertical, 2)
                .background(FachuanColor.muted, in: Capsule())
                .accessibilityLabel("当前归属：\(session.attachedScopeLabel)")
            Spacer(minLength: 0)
            Button {
                session.togglePinned()
                onPinChange(session.isPinned)
            } label: {
                Image(systemName: session.isPinned ? "pin.fill" : "pin")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(session.isPinned ? FachuanColor.statusBlueFg : FachuanColor.mutedForeground)
                    .frame(width: 22, height: 22).contentShape(Rectangle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel(session.isPinned ? "取消图钉" : "图钉固定面板")
            .help(session.isPinned ? "取消图钉：失焦自动收起" : "图钉：失焦不自动收起")
            Text(GlobalHotKeyManager.shared.status.registration == .active ? "⌥Space / Esc 关闭" : "Esc 关闭")
                .font(FachuanType.micro).foregroundStyle(FachuanColor.mutedForeground)
        }
    }

    private func recentSessionsSection(_ sessions: [QuickAskRecentSession]) -> some View {
        ScrollView(.horizontal, showsIndicators: false) {
            HStack(spacing: 6) {
                ForEach(sessions) { session in recentSessionRow(session) }
            }
        }
    }

    private func recentSessionRow(_ session: QuickAskRecentSession) -> some View {
        let title = session.title
        let label = "打开最近会话：\(title)"
        return Button {
            openRecentSession(session.id)
        } label: {
            HStack(spacing: 4) {
                Image(systemName: "bubble.left")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text(title)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 4)
            .background(
                FachuanColor.card.opacity(reduceTransparency ? 1 : 0.85),
                in: RoundedRectangle(cornerRadius: FachuanRadius.pill)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.pill)
                    .stroke(FachuanColor.border, lineWidth: 1)
            )
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
    }

    // MARK: - Actions

    /// ⌘C：复制纯净结论 / 改写结论并自动收起面板，回归原软件直接粘贴。
    private func copyAnswer() {
        guard !isPrivacyBlocked else {
            onDismiss()
            return
        }
        let cleaned = QuickAskCopyPolicy.cleaned(session.streamedText)
        guard !cleaned.isEmpty else { return }
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        pasteboard.setString(cleaned, forType: .string)
        dictation.stop()
        onDismiss()
    }

    private func openRecentSession(_ sessionId: String) {
        // C-12：隐私锁 / 退登态不得借最近会话切换或唤起主窗；切换本身不发送任何内容。
        guard !isPrivacyBlocked, model.user != nil else { return }
        dictation.stop()
        onDismiss()
        Task { @MainActor in
            await model.openQuickAskRecentSession(sessionId)
        }
    }

    private func sendToDraft() {
        // C-12：发送入口再次校验隐私锁状态（按钮禁用与状态切换之间存在竞态窗口）。
        guard !isPrivacyBlocked else { prompt = ""; attachments = []; onDismiss(); return }
        guard QuickAskDraftPolicy.hasContent(text: prompt, attachments: attachments) else { return }
        dictation.stop()
        model.ingestEcosystemDraft(text: prompt, attachments: attachments, autoSend: false)
        prompt = ""
        attachments = []
        onDismiss()
    }

    private func sendDirectly() {
        // C-12：直接发送入口再次校验隐私锁状态，锁定时绝不向已登录 Store 提交消息。
        guard !isPrivacyBlocked else { prompt = ""; attachments = []; onDismiss(); return }
        guard canDirectSend else { return }
        dictation.stop()
        if attachments.isEmpty {
            // MAC-05：纯文本 ⌘↩ 进入原地流式速问（不收起面板、不写主窗口当前会话）。
            let text = prompt
            prompt = ""
            onSubmit(text)
            return
        }
        // 带附件仍走既有主窗草稿直发（速问原地流不伪造附件回执）。
        model.ingestEcosystemDraft(text: prompt, attachments: attachments, autoSend: true)
        prompt = ""
        attachments = []
        onDismiss()
    }

    /// 剪贴板兜底：Finder 文件优先、其次纯文本（保持旧「粘贴剪贴板」语义）、最后剪贴板位图（截图）。
    private func pasteFromClipboard() {
        guard !isPrivacyBlocked, model.user != nil else { return }
        let pasteboard = NSPasteboard.general
        let fileURLs = QuickAskClipboard.fileURLs(from: pasteboard)
        if !fileURLs.isEmpty {
            Task { @MainActor in
                let result = await Task.detached(priority: .userInitiated) {
                    AttachmentIntake.load(from: fileURLs)
                }.value
                guard !isPrivacyBlocked, model.user != nil else { return }
                appendAttachments(result.loaded, rejected: result.rejected)
            }
            return
        }
        if let text = QuickAskClipboard.text(from: pasteboard) {
            prompt = text
            return
        }
        if let image = QuickAskClipboard.image(maxBytes: DraftAttachment.maxBytes) {
            appendAttachments([image], rejected: [])
        }
    }

    private func removeAttachment(_ id: String) {
        attachments.removeAll { $0.id == id }
    }

    private func appendAttachments(_ loaded: [OutgoingAttachment], rejected: [String]) {
        let result = QuickAskAttachmentDraft.merge(existing: attachments, incoming: loaded)
        attachments = result.attachments
        let allRejected = rejected + result.rejected
        if !allRejected.isEmpty {
            attachmentNotice = allRejected.joined(separator: "；")
        }
    }

    // MARK: - Drag & drop

    private func handleDrop(_ providers: [NSItemProvider]) -> Bool {
        guard !isPrivacyBlocked, model.user != nil, !providers.isEmpty else { return false }
        let incoming = providers
        Task { @MainActor in
            let result = await QuickAskDropCollector.collect(incoming)
            guard !isPrivacyBlocked, model.user != nil else { return }
            appendAttachments(result.loaded, rejected: result.rejected)
        }
        return true
    }
}
#endif
