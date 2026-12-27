#if os(macOS)
import AppKit
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
import FachuanKitUI

/// Spotlight 风格的全局悬浮速问面板（`⌥Space` 唤出，可在 Word / PDF / 微信之上直接速问或粘条款）。
/// Quick Entry 2.0：语音听写 + 最近 5 个会话（点击切换并唤起主窗，绝不自动发送）+ 拖入/粘贴附件带入草稿。
/// C-12 隐私锁不放松：锁定态不渲染输入区/听写/最近会话/附件，发送与带入草稿入口仍二次校验。
@MainActor
final class QuickAskPanelController {
    static let shared = QuickAskPanelController()

    private var panel: QuickAskPanel?
    /// 面板与听写共用同一实例：dismiss / 锁屏 / 失焦收起时统一 stop，避免面板隐藏后麦克风仍在采集。
    let dictation = SpeechDictationController()
    /// 听写启动在途标记（首次授权的系统弹窗会让非活跃面板失焦，此时不自动收起，授权完成后恢复 key）。
    private var dictationRequestInFlight = false

    /// 权限弹窗等启动在途阶段，`resignKey` 不得收起面板，否则迟到的启动会在后台开麦。
    var isDictationStarting: Bool {
        dictationRequestInFlight
    }

    func toggle(model: AppModel) {
        if let panel, panel.isVisible {
            dismiss()
            return
        }
        // C-12：系统锁屏 / 生物识别锁 / lockOnInactive 切后台时，全局热键不得唤出速问面板。
        guard model.canUseQuickAsk else {
            dismiss()
            return
        }
        show(model: model)
    }

    func show(model: AppModel) {
        // C-12：纵深防御——非热键调用方（菜单/服务）同样不得在遮罩态显示面板。
        guard model.canUseQuickAsk else {
            dismiss()
            return
        }
        // 每次唤出都是新会话：先停掉遗留录音并清掉上次的权限/设备报错，避免旧提示误导。
        dictation.stop()
        dictation.clearError()
        let content = QuickAskPanelView(model: model, dictation: dictation) { [weak self] in
            self?.dismiss()
        }
        let hosting = NSHostingController(rootView: content.fachuanTextScale(model.settings.textScale))
        // 最近会话/听写提示/附件区出现或消失时内容高度变化：让 hosting 驱动面板高度（顶部锚定不跳动）。
        hosting.sizingOptions = [.preferredContentSize]

        let targetPanel: QuickAskPanel
        if let existing = panel {
            existing.contentViewController = hosting
            targetPanel = existing
        } else {
            let created = QuickAskPanel(
                contentRect: NSRect(x: 0, y: 0, width: 580, height: 170),
                styleMask: [.titled, .fullSizeContentView, .nonactivatingPanel],
                backing: .buffered,
                defer: false
            )
            created.titleVisibility = .hidden
            created.titlebarAppearsTransparent = true
            created.isMovableByWindowBackground = true
            created.level = .statusBar
            created.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
            created.isFloatingPanel = true
            created.hidesOnDeactivate = false
            created.animationBehavior = .none
            created.becomesKeyOnlyIfNeeded = false
            created.isRestorable = false
            created.backgroundColor = .clear
            created.isOpaque = false
            created.hasShadow = true
            created.contentViewController = hosting
            self.panel = created
            targetPanel = created
        }

        // 内容自适应：用 hosting 的首选尺寸定初始 frame（回退旧基准 580×170），再按可见区顶部居中对齐。
        hosting.view.layoutSubtreeIfNeeded()
        let preferred = hosting.preferredContentSize
        let fitting = hosting.view.fittingSize
        let width = preferred.width > 0 ? preferred.width : (fitting.width > 0 ? fitting.width : 580)
        let height = preferred.height > 0 ? preferred.height : (fitting.height > 0 ? fitting.height : 170)
        let frameSize = targetPanel.frameRect(
            forContentRect: NSRect(origin: .zero, size: CGSize(width: width, height: height))
        ).size
        if let screen = NSScreen.main ?? NSScreen.screens.first {
            let frame = screen.visibleFrame
            let x = frame.midX - frameSize.width / 2
            let y = frame.maxY - frameSize.height - 120
            targetPanel.setFrame(
                NSRect(x: x.rounded(), y: y.rounded(), width: frameSize.width, height: frameSize.height),
                display: false
            )
        }
        // 焦点时序：先 orderFrontRegardless（App 未激活也能把面板放到本 level 最前，不改变 key/main），
        // 再 makeKey 让面板成 key（QuickAskPanel.canBecomeKey=true），重建的 contentViewController
        // 触发 SwiftUI .onAppear { isFocused = true } 落焦；不主动激活整个 App，避免把 Word/PDF 踢到后台。
        targetPanel.orderFrontRegardless()
        targetPanel.makeKey()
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
            await self.dictation.start(currentText: currentText, onTranscript: onTranscript)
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

    func dismiss() {
        dictation.stop()
        panel?.orderOut(nil)
    }
}

/// `.nonactivatingPanel` 只保证不激活整个 App；`canBecomeKey` 让 TextField 仍能拿到键盘焦点。
private final class QuickAskPanel: NSPanel {
    override var canBecomeKey: Bool { true }

    override func resignKey() {
        super.resignKey()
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

    /// 最近会话：隐私锁 / 未登录 / 无 store 时为空（不订阅也不透出会话列表）。
    private var recentSessions: [QuickAskRecentSession] {
        guard !isPrivacyBlocked, model.user != nil else { return [] }
        return model.quickAskRecentSessions()
    }

    var body: some View {
        let recent = recentSessions
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 8) {
                Image(systemName: "sparkles")
                    .font(.system(size: 13, weight: .semibold))
                    .accessibilityHidden(true)
                    .foregroundStyle(FachuanColor.statusPurpleFg)
                Text("法穿SI Copilot 速问")
                    .font(FachuanType.lead)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                Text(GlobalHotKeyManager.shared.status.registration == .active ? "⌥Space / Esc 关闭" : "Esc 关闭")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }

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
            } else {
                TextField("输入法律问题或粘贴待审条款…", text: $prompt, axis: .vertical)
                    .textFieldStyle(.plain)
                    .font(FachuanType.lead)
                    .lineLimit(2...5)
                    .focused($isFocused)
                    .padding(10)
                    .background(FachuanColor.card.opacity(reduceTransparency ? 1 : 0.85), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.card)
                            .stroke(FachuanColor.border, lineWidth: 1)
                    )
                    .onSubmit {
                        if canDirectSend { sendDirectly() }
                    }

                if let message = dictation.errorMessage?.trimmingCharacters(in: .whitespacesAndNewlines), !message.isEmpty {
                    noticeBar(message: message, icon: "mic.slash") {
                        dictation.clearError()
                    }
                }
                if let attachmentNotice, !attachmentNotice.isEmpty {
                    noticeBar(message: attachmentNotice, icon: "exclamationmark.triangle") {
                        self.attachmentNotice = nil
                    }
                }
                if !attachments.isEmpty {
                    attachmentList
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

                if !recent.isEmpty {
                    recentSessionsSection(recent)
                }
            }
        }
        .padding(14)
        .frame(width: 580)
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
                .stroke(
                    chrome.usesStrongBorder ? FachuanColor.borderStrong : FachuanColor.border.opacity(chrome.borderOpacity),
                    lineWidth: chrome.borderWidth
                )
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
        .onChange(of: isPrivacyBlocked) { _, blocked in
            guard blocked else { return }
            dictation.stop()
            prompt = ""
            attachments = []
            attachmentNotice = nil
        }
        .onExitCommand {
            dictation.stop()
            onDismiss()
        }
    }

    // MARK: - Subviews

    private var attachmentList: some View {
        VStack(alignment: .leading, spacing: 4) {
            ForEach(Array(attachments.prefix(3))) { file in
                HStack(spacing: 6) {
                    Image(systemName: "paperclip")
                        .font(.system(size: 10, weight: .medium))
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                    Text(file.filename)
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Button("移除") {
                        removeAttachment(file.id)
                    }
                    .controlSize(.mini)
                    .accessibilityLabel("移除附件 \(file.filename)")
                }
            }
            if attachments.count > 3 {
                Text("另有 \(attachments.count - 3) 个附件")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
        .padding(8)
        .background(FachuanColor.card.opacity(reduceTransparency ? 1 : 0.85), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }

    private func recentSessionsSection(_ sessions: [QuickAskRecentSession]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Image(systemName: "clock")
                    .font(.system(size: 10, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text("最近会话")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Spacer(minLength: 0)
                Text("点击切换并打开主窗口")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            ForEach(sessions) { session in
                recentSessionRow(session)
            }
        }
        .padding(8)
        .background(FachuanColor.card.opacity(reduceTransparency ? 1 : 0.85), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }

    private func recentSessionRow(_ session: QuickAskRecentSession) -> some View {
        let title = session.title
        let label = "打开最近会话：\(title)"
        return Button {
            openRecentSession(session.id)
        } label: {
            HStack(spacing: 6) {
                Image(systemName: "bubble.left")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text(title)
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
                Image(systemName: "arrow.up.right")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
            }
            .padding(.horizontal, 8)
            .padding(.vertical, 5)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
    }

    private func noticeBar(message: String, icon: String, onClose: @escaping () -> Void) -> some View {
        HStack(spacing: 6) {
            Image(systemName: icon)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.statusYellowFg)
                .accessibilityHidden(true)
            Text(message)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.statusYellowFg)
                .lineLimit(2)
            Spacer(minLength: 0)
            Button(action: onClose) {
                Image(systemName: "xmark")
                    .font(.system(size: 9, weight: .semibold))
                    .foregroundStyle(FachuanColor.statusYellowFg)
                    .frame(width: 20, height: 20)
                    .contentShape(Rectangle())
                    .accessibilityHidden(true)
            }
            .buttonStyle(.plain)
            .accessibilityLabel("关闭提示")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
    }

    // MARK: - Actions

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
        guard !isPrivacyBlocked else {
            prompt = ""
            attachments = []
            onDismiss()
            return
        }
        guard QuickAskDraftPolicy.hasContent(text: prompt, attachments: attachments) else { return }
        dictation.stop()
        model.ingestEcosystemDraft(text: prompt, attachments: attachments, autoSend: false)
        prompt = ""
        attachments = []
        onDismiss()
    }

    private func sendDirectly() {
        // C-12：直接发送入口再次校验隐私锁状态，锁定时绝不向已登录 Store 提交消息。
        guard !isPrivacyBlocked else {
            prompt = ""
            attachments = []
            onDismiss()
            return
        }
        guard canDirectSend else { return }
        dictation.stop()
        model.ingestEcosystemDraft(text: prompt, attachments: attachments, autoSend: true)
        prompt = ""
        attachments = []
        onDismiss()
    }

    /// 剪贴板兜底：Finder 文件优先、其次纯文本（保持旧「粘贴剪贴板」语义）、最后剪贴板位图（截图）。
    private func pasteFromClipboard() {
        guard !isPrivacyBlocked, model.user != nil else { return }
        let pasteboard = NSPasteboard.general
        if let urls = pasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL] {
            let fileURLs = urls.filter(\.isFileURL)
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
        }
        if let clip = pasteboard.string(forType: .string) {
            let trimmed = clip.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty {
                prompt = trimmed
                return
            }
        }
        let candidates: [(NSPasteboard.PasteboardType, String, String)] = [
            (.png, "png", "image/png"),
            (.tiff, "tiff", "image/tiff"),
            (NSPasteboard.PasteboardType("public.jpeg"), "jpg", "image/jpeg"),
        ]
        for (type, ext, mime) in candidates {
            if let data = pasteboard.data(forType: type), !data.isEmpty, data.count <= DraftAttachment.maxBytes {
                let filename = "paste-\(Int(Date().timeIntervalSince1970)).\(ext)"
                appendAttachments([OutgoingAttachment(filename: filename, mime: mime, data: data)], rejected: [])
                return
            }
        }
    }

    private func removeAttachment(_ id: String) {
        attachments.removeAll { $0.id == id }
    }

    private func appendAttachments(_ loaded: [OutgoingAttachment], rejected: [String]) {
        guard !loaded.isEmpty else {
            if !rejected.isEmpty { attachmentNotice = rejected.joined(separator: "；") }
            return
        }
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
            var urls: [URL] = []
            var images: [OutgoingAttachment] = []
            for provider in incoming {
                if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
                    let url: URL? = await withCheckedContinuation { continuation in
                        Self.loadDroppedURL(from: provider) { resolved in
                            continuation.resume(returning: resolved)
                        }
                    }
                    if let url, url.isFileURL {
                        urls.append(url)
                    }
                    continue
                }
                if let kind = Self.imageKind(for: provider) {
                    let data: Data? = await withCheckedContinuation { continuation in
                        Self.loadDroppedImageData(from: provider, typeIdentifier: kind.typeIdentifier) { resolved in
                            continuation.resume(returning: resolved)
                        }
                    }
                    if let data, !data.isEmpty, data.count <= DraftAttachment.maxBytes {
                        let filename = "drop-\(Int(Date().timeIntervalSince1970)).\(kind.ext)"
                        images.append(OutgoingAttachment(filename: filename, mime: kind.mime, data: data))
                    }
                }
            }
            guard !isPrivacyBlocked, model.user != nil else { return }
            var loaded = images
            var rejected: [String] = []
            if !urls.isEmpty {
                let files = urls
                let result = await Task.detached(priority: .userInitiated) {
                    AttachmentIntake.load(from: files)
                }.value
                loaded.append(contentsOf: result.loaded)
                rejected.append(contentsOf: result.rejected)
            }
            appendAttachments(loaded, rejected: rejected)
        }
        return true
    }

    private struct DroppedImageKind: Sendable {
        let typeIdentifier: String
        let ext: String
        let mime: String
    }

    /// Swift 6：`NSItemProvider` 回调在后台 XPC 队列执行，统一用 `nonisolated static` 包装避免继承 `@MainActor`。
    nonisolated private static func imageKind(for provider: NSItemProvider) -> DroppedImageKind? {
        if provider.hasItemConformingToTypeIdentifier(UTType.png.identifier) {
            return DroppedImageKind(typeIdentifier: UTType.png.identifier, ext: "png", mime: "image/png")
        }
        if provider.hasItemConformingToTypeIdentifier(UTType.jpeg.identifier) {
            return DroppedImageKind(typeIdentifier: UTType.jpeg.identifier, ext: "jpg", mime: "image/jpeg")
        }
        if provider.hasItemConformingToTypeIdentifier(UTType.tiff.identifier) {
            return DroppedImageKind(typeIdentifier: UTType.tiff.identifier, ext: "tiff", mime: "image/tiff")
        }
        return nil
    }

    nonisolated private static func loadDroppedURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            completion(item as? URL)
        }
    }

    nonisolated private static func loadDroppedImageData(
        from provider: NSItemProvider,
        typeIdentifier: String,
        completion: @escaping @Sendable (Data?) -> Void
    ) {
        provider.loadDataRepresentation(forTypeIdentifier: typeIdentifier) { data, _ in
            completion(data)
        }
    }
}
#endif
