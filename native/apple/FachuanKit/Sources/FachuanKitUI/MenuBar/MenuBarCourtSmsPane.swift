import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
#if os(macOS)
import AppKit
#endif

/// macOS 菜单栏「法院短信」页签：左 296pt 录入（短信 + 后四位 / 客户材料）+ 右 368pt 最近记录。
/// 只消费 `MenuBarWorkbenchStore` 的公开状态与动作，不直接依赖 AppModel / CopilotStore。
@MainActor
public struct MenuBarCourtSmsPane: View {
    private let store: MenuBarWorkbenchStore
    private let theme: MenuBarTheme
    @Binding private var preferences: MenuBarPreferences
    private let actions: MenuBarActionHandlers
    private let onPreview: (DownloadedFolderFile) -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @State private var mode: CourtSmsEntrySource = .sms
    @State private var smsText = ""
    @State private var digits: String = ""
    @State private var clipboardSms: String?
    @State private var didCheckClipboard = false
    @State private var materials: [OutgoingAttachment] = []
    @State private var materialNote = ""
    @State private var materialRejections: [String] = []
    @State private var isDropTargeted = false
    @State private var selectedCases: [Int: Int] = [:]
    @State private var downloadingKey: String?
    @State private var previewingKey: String?
    @State private var toast: MenuBarToastMessage?
    @State private var toastTask: Task<Void, Never>?
    @State private var smsFocused = false
    @State private var materialNoteFocused = false

    public init(
        store: MenuBarWorkbenchStore,
        theme: MenuBarTheme,
        preferences: Binding<MenuBarPreferences>,
        actions: MenuBarActionHandlers,
        onPreview: @escaping (DownloadedFolderFile) -> Void
    ) {
        self.store = store
        self.theme = theme
        self._preferences = preferences
        self.actions = actions
        self.onPreview = onPreview
        self._digits = State(initialValue: CourtSmsClipboardDetector.normalizeTailDigits(preferences.wrappedValue.lastTailDigits))
    }

    public var body: some View {
        // 原型 `.pane`：padding 12、双栏 gap 12；左 296 / 右占满剩余（688-24-296-12 = 356）。
        HStack(alignment: .top, spacing: 12) {
            leftColumn
                .frame(width: 296)
            rightColumn
        }
        .padding(12)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .clipped()
        .overlay(alignment: .bottom) {
            MenuBarToastView(toast: toast, theme: theme)
                .padding(.bottom, 18)
                .allowsHitTesting(false)
        }
        .onAppear { handleAppear() }
        .task { await loadInitialIfNeeded() }
        .onDisappear { toastTask?.cancel() }
    }

    private var isBusy: Bool {
        store.isCourtSmsCollecting
            || store.courtSmsFlow.phase == .submitting
            || store.courtSmsFlow.phase == .processing
    }

    private var requiresDigits: Bool {
        CourtSmsClipboardDetector.digitsRequired(store.courtSmsCapability)
    }

    private var isCollectActive: Bool {
        store.isCourtSmsCollecting
            || store.courtSmsCollect.phase == .starting
            || store.courtSmsCollect.phase == .running
    }

    private var showsStageStrip: Bool {
        isCollectActive
            || store.courtSmsFlow.phase != .idle
            || store.courtSmsCollect.phase == .done
            || store.courtSmsCollect.phase == .failed
    }

    private var stageStages: [String] {
        if isCollectActive || store.courtSmsFlow.phase == .idle {
            return CourtSmsPipeline.smsStages
        }
        return store.courtSmsStages
    }

    private var stageCurrent: Int {
        if isCollectActive {
            return CourtSmsPipeline.collectStageIndex(for: store.courtSmsCollect.status)
        }
        if store.courtSmsFlow.phase != .idle {
            return store.courtSmsStageDisplay.current
        }
        if store.courtSmsCollect.phase == .done {
            return CourtSmsPipeline.smsStages.count
        }
        return CourtSmsPipeline.collectStageIndex(for: store.courtSmsCollect.status)
    }

    private var stageFailedAt: Int? {
        if isCollectActive { return nil }
        if store.courtSmsFlow.phase != .idle {
            return store.courtSmsStageDisplay.failedAt
        }
        guard store.courtSmsCollect.phase == .failed else { return nil }
        return CourtSmsPipeline.collectStageIndex(for: store.courtSmsCollect.status)
    }

    private var collectMessage: String? {
        let state = store.courtSmsCollect
        guard state.phase != .idle else { return nil }
        if !state.message.isEmpty { return state.message }
        let stageText = CourtSmsClipboardDetector.collectStageText(state.status)
        if !stageText.isEmpty { return stageText }
        switch state.phase {
        case .starting: return "正在启动代收…"
        case .running: return "正在代收…"
        case .done: return "代收完成"
        case .failed: return "代收失败"
        case .idle: return nil
        }
    }

    private var stageStripMessage: String? {
        if isCollectActive { return collectMessage }
        if store.courtSmsCollect.phase == .failed, store.courtSmsFlow.phase == .idle {
            return collectMessage
        }
        switch store.courtSmsFlow.phase {
        case .submitting:
            return "正在提交…"
        case .processing:
            return "正在处理…"
        case .timeout:
            return "等太久了还没结果，稍后到「最近记录」里看看"
        case .done:
            switch store.courtSmsFlow.outcome {
            case .completed: return "已归档完成"
            case .failed: return "处理失败"
            case .manual: return "需要手动配案"
            case nil: return nil
            }
        case .idle:
            return nil
        }
    }

    private var extraCollectMessage: String? {
        guard !isCollectActive, let collectMessage, collectMessage != stageStripMessage else { return nil }
        return collectMessage
    }

    private var rightErrorMessage: String? {
        if let detailError = store.courtSmsDetail?.errorMessage, !detailError.isEmpty {
            return detailError
        }
        guard let error = store.lastError, !error.isEmpty else { return nil }
        if error == store.courtSmsFlow.submitError { return nil }
        if error == collectMessage { return nil }
        return error
    }

    private var rightProgressMessage: String? {
        if store.isLoadingCourtSms { return "正在加载最近记录…" }
        if store.isCourtSmsCollecting { return collectMessage ?? "正在代收…" }
        switch store.courtSmsFlow.phase {
        case .submitting:
            return "正在提交…"
        case .processing:
            let stages = store.courtSmsStages
            let current = store.courtSmsStageDisplay.current
            if current < stages.count {
                return "正在处理：\(stages[current])…"
            }
            return "正在处理…"
        case .idle, .done, .timeout:
            return nil
        }
    }

    // MARK: - Left column (296pt)

    /// 原型 `.sub-seg-btn` 两段标题：本机有插件（api 模式）不再要求后四位，标题不再写“+ 后四位”。
    private var smsModeTitle: String {
        requiresDigits ? "短信 + 后四位" : "法院短信"
    }

    private var leftColumn: some View {
        ZStack(alignment: .bottomLeading) {
            VStack(alignment: .leading, spacing: 10) {
                MenuBarSegmentedPicker(
                    options: [
                        (value: CourtSmsEntrySource.sms, title: smsModeTitle, count: 0),
                        (value: CourtSmsEntrySource.material, title: "客户材料", count: 0),
                    ],
                    selection: mode,
                    theme: theme,
                    style: .sub
                ) { selection in
                    mode = selection
                }

                if mode == .sms {
                    smsEntryForm
                } else {
                    materialEntryForm
                }

                if showsStageStrip {
                    MenuBarStageStrip(
                        stages: stageStages,
                        current: stageCurrent,
                        failedAt: stageFailedAt,
                        message: stageStripMessage,
                        theme: theme
                    )
                    .zIndex(8)
                }

                feedbackSection
                    .zIndex(8)
            }
            .padding(.horizontal, 0)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        }
        .frame(width: 296, alignment: .topLeading)
        .frame(maxHeight: .infinity, alignment: .top)
        // 林克站位由 `MenuBarRootView.linkLayer` 统一渲染（法院短信页 bottom 46 / width 132）。
    }

    private var smsEntryForm: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let clipboardSms {
                clipboardPill(text: clipboardSms)
            }
            smsEditor
            digitsAndSubmitRow
                .zIndex(8)
            capabilitySection
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private func clipboardPill(text: String) -> some View {
        HStack(spacing: 8) {
            Text("检测到剪贴板法院短信")
                .font(.system(size: 11.5, weight: .medium))
                .foregroundStyle(theme.accentText(for: colorScheme))
                .lineLimit(1)
            Spacer(minLength: 0)
            Button("填入") {
                smsText = text
                clipboardSms = nil
            }
            .buttonStyle(.plain)
            .font(.system(size: 11.5, weight: .semibold))
            .foregroundStyle(theme.accentText(for: colorScheme))
            .accessibilityLabel("填入剪贴板法院短信")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .frame(height: 34)
        .background(
            theme.cardFillStrong(for: colorScheme),
            in: RoundedRectangle(cornerRadius: 8, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(theme.hairline(for: colorScheme), lineWidth: 1)
        )
    }

    /// 原型 `.sms-input`：圆角 11、input-bg 0.70、内边距 11/12，**底部留 92pt** 给林克。
    private var smsEditor: some View {
        let shape = RoundedRectangle(cornerRadius: 11, style: .continuous)
        return MenuBarPlainTextEditor(
            text: $smsText,
            placeholder: "粘贴法院送达短信全文，自动下载文书、匹配案件并归档…",
            fontSize: 12.5,
            lineSpacing: 5.4,
            verticalInset: 11,
            onFocusChange: { smsFocused = $0 }
        )
        .padding(.horizontal, 12)
        .padding(.bottom, 92)
        .frame(maxWidth: .infinity, minHeight: 150, maxHeight: .infinity, alignment: .topLeading)
        .background(theme.inputFill(for: colorScheme), in: shape)
        .overlay(
            shape.strokeBorder(
                smsFocused
                    ? theme.borderStrongColor(for: colorScheme)
                    : (colorScheme == .dark ? theme.borderColor(for: colorScheme) : Color.white.opacity(0.52)),
                lineWidth: 1
            )
        )
    }

    private var digitsAndSubmitRow: some View {
        HStack(spacing: 8) {
            // 本机有插件（capability.mode == api）：直连法院接口不需要后四位，输入框整个不渲染。
            if requiresDigits {
                HStack(spacing: 5) {
                    Text("后四位")
                        .font(.system(size: 11.5))
                        .foregroundStyle(theme.fgMuted(for: colorScheme))
                        .lineLimit(1)
                    TextField("____", text: $digits)
                        .textFieldStyle(.plain)
                        .font(.system(size: 13, weight: .bold).monospacedDigit())
                        .foregroundStyle(theme.fg(for: colorScheme))
                        .multilineTextAlignment(.center)
                        .frame(width: 44)
                        .accessibilityLabel("手机号后四位")
                        .onSubmit { submitSms() }
                        .onChange(of: digits) { _, newValue in
                            let normalized = CourtSmsClipboardDetector.normalizeTailDigits(newValue)
                            if normalized != newValue {
                                digits = normalized
                            }
                            if preferences.lastTailDigits != normalized {
                                preferences.lastTailDigits = normalized
                            }
                        }
                }
                .padding(.horizontal, 11)
                .frame(height: 36)
                .background(theme.cardFillStrong(for: colorScheme), in: Capsule())
                .overlay(
                    Capsule().strokeBorder(
                        digits.count != 4 ? theme.amberFg(for: colorScheme) : theme.goldBorder(for: colorScheme),
                        lineWidth: 1
                    )
                )
                .shadow(color: Color.black.opacity(0.12), radius: 6, x: 0, y: 4)
            }

            Button {
                submitSms()
            } label: {
                HStack(spacing: 5) {
                    if isBusy {
                        ProgressView()
                            .controlSize(.small)
                            .accessibilityHidden(true)
                    } else {
                        Image(systemName: "sparkle")
                            .font(.system(size: 12))
                            .accessibilityHidden(true)
                    }
                    Text(isBusy ? "处理中…" : (requiresDigits ? "收短信" : "收短信"))
                }
                .frame(maxWidth: .infinity)
                .frame(height: 36)
            }
            .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
            .disabled(isBusy || smsText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
    }

    /// 原型里没有能力提示条；只在无插件机型（必须后四位）时给一行小字提醒。
    @ViewBuilder private var capabilitySection: some View {
        if requiresDigits {
            Text(CourtSmsClipboardDetector.capabilityHint(store.courtSmsCapability))
                .font(.system(size: 11))
                .foregroundStyle(theme.fgMuted(for: colorScheme))
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private var materialEntryForm: some View {
        VStack(alignment: .leading, spacing: 10) {
            materialDropzone
            if !materials.isEmpty {
                ScrollView(.horizontal, showsIndicators: false) {
                    HStack(spacing: 4) {
                        ForEach(materials) { file in
                            materialChip(file)
                        }
                    }
                    .padding(.vertical, 1)
                }
                .frame(maxHeight: 26)
            }
            HStack(spacing: 8) {
                TextField("", text: $materialNote, prompt: Text("备注（可选）").foregroundStyle(theme.fgSubtle(for: colorScheme)))
                    .textFieldStyle(.plain)
                    .font(.system(size: 12.5))
                    .foregroundStyle(theme.fg(for: colorScheme))
                    .padding(.horizontal, 12)
                    .frame(height: 36)
                    .background(theme.cardFillStrong(for: colorScheme), in: Capsule())
                    .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1))
                    .onSubmit { submitMaterials() }
                    .zIndex(8)

                Button("归档") {
                    submitMaterials()
                }
                .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
                .frame(height: 36)
                .disabled(isBusy || materials.isEmpty)
                .zIndex(8)
            }
        }
    }

    private var materialDropzone: some View {
        Button {
            pickMaterials()
        } label: {
            VStack(spacing: 5) {
                Image(systemName: "tray.and.arrow.down")
                    .font(.system(size: 18, weight: .light))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .accessibilityHidden(true)
                Text("拖入案件材料，或点击添加")
                    .font(.system(size: 12, weight: .semibold))
                    .foregroundStyle(theme.fg(for: colorScheme))
                Text("PDF / Word / 图片，自动命名入卷")
                    .font(.system(size: 11))
                    .foregroundStyle(theme.fgSubtle(for: colorScheme))
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(.horizontal, 14)
            .padding(.top, 14)
            .padding(.bottom, 72)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .frame(maxWidth: .infinity, minHeight: 150, maxHeight: .infinity)
        .background(theme.inputFill(for: colorScheme), in: RoundedRectangle(cornerRadius: 11, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: 11, style: .continuous)
                .strokeBorder(
                    isDropTargeted ? theme.accent(for: colorScheme) : theme.goldBorder(for: colorScheme),
                    style: StrokeStyle(lineWidth: 1.5, dash: [5, 4])
                )
        )
        .onDrop(of: [.fileURL], isTargeted: $isDropTargeted) { providers in
            handleMaterialDrop(providers)
        }
        .animation(
            FachuanMotion.animation(.easeOut(duration: 0.12), reduceMotion: reduceMotion),
            value: isDropTargeted
        )
    }

    private func materialChip(_ file: OutgoingAttachment) -> some View {
        HStack(spacing: 4) {
            Text(file.filename)
                .font(.system(size: 11))
                .foregroundStyle(theme.fg(for: colorScheme))
                .lineLimit(1)
            Button {
                materials.removeAll { $0.id == file.id }
            } label: {
                Image(systemName: "xmark")
                    .font(.system(size: 10, weight: .bold))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                    .accessibilityLabel("移除 \(file.filename)")
            }
            .buttonStyle(.plain)
        }
        .padding(.horizontal, 7)
        .padding(.vertical, 3)
        .background(
            theme.surfaceFill(for: colorScheme),
            in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                .strokeBorder(theme.goldBorder(for: colorScheme).opacity(0.5), lineWidth: 0.75)
        )
    }

    @ViewBuilder
    private var feedbackSection: some View {
        if let error = store.courtSmsFlow.submitError, !error.isEmpty {
            MenuBarErrorBanner(message: error)
        }
        if let intake = store.courtSmsFlow.materialIntake {
            if !intake.saved.isEmpty {
                Text("已接收 \(intake.saved.count) 份材料")
                    .font(.system(size: 11))
                    .foregroundStyle(theme.jadeFg(for: colorScheme))
            }
            if !intake.skipped.isEmpty {
                MenuBarErrorBanner(message: skippedMessage(intake.skipped))
            }
        }
        if !materialRejections.isEmpty {
            MenuBarErrorBanner(message: materialRejections.joined(separator: "；"))
        }
        if let extraCollectMessage {
            Text(extraCollectMessage)
                .font(.system(size: 11))
                .foregroundStyle(store.courtSmsCollect.phase == .failed ? theme.redFg(for: colorScheme) : theme.fgMuted(for: colorScheme))
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func skippedMessage(_ skipped: [SkippedFile]) -> String {
        let details = skipped.map { file in
            file.reason.isEmpty ? file.name : "\(file.name)（\(file.reason)）"
        }
        return "部分材料未接收：" + details.joined(separator: "；")
    }

    // MARK: - Right column（原型：占满剩余宽度 = 354pt，`.col-right` 圆角 12）

    private var rightColumn: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                Text("最近记录")
                    .font(.system(size: 11.5, weight: .semibold))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                Spacer(minLength: 0)
                if store.courtSmsTotal > 0 {
                    Text("\(store.courtSmsTotal)")
                        .font(.system(size: 11.5).monospacedDigit())
                        .foregroundStyle(theme.fgMuted(for: colorScheme))
                }
            }
            .padding(.horizontal, 16)
            .padding(.top, 13)
            .padding(.bottom, 6)

            if let error = rightErrorMessage {
                MenuBarErrorBanner(
                    message: error,
                    onDismiss: store.lastError == error ? { store.clearFeedback() } : nil
                )
                .padding(.horizontal, 16)
                .padding(.bottom, 8)
            } else if let progress = rightProgressMessage {
                progressBanner(progress)
                    .padding(.horizontal, 16)
                    .padding(.bottom, 8)
            }

            if store.isCourtSmsFlowActive, let detail = store.courtSmsDetail {
                activeDetailSection(detail)
                    .padding(.horizontal, 16)
                    .padding(.bottom, 8)
            }

            if store.courtSmsItems.isEmpty {
                MenuBarEmptyState(
                    symbol: "tray",
                    title: "暂无法院短信记录",
                    detail: "粘贴法院短信或拖入客户材料后，处理进度会显示在这里。"
                )
                .frame(maxHeight: .infinity)
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(store.courtSmsItems) { item in
                            smsRow(item)
                            if item.id != store.courtSmsItems.last?.id {
                                Rectangle()
                                    .fill(theme.hairline(for: colorScheme))
                                    .frame(height: 1)
                            }
                        }
                    }
                    .padding(.bottom, 14)
                }
                .scrollIndicators(.hidden)
            }
        }
        .frame(maxWidth: .infinity, alignment: .topLeading)
        .frame(maxHeight: .infinity, alignment: .top)
        .menuBarCard(theme: theme, cornerRadius: 12)
        .clipped()
    }

    private func progressBanner(_ message: String) -> some View {
        HStack(spacing: 6) {
            ProgressView()
                .controlSize(.small)
                .accessibilityHidden(true)
            Text(message)
                .font(.system(size: 11))
                .foregroundStyle(theme.fgMuted(for: colorScheme))
                .lineLimit(1)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(
            theme.surfaceFill(for: colorScheme),
            in: RoundedRectangle(cornerRadius: 8, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: 8, style: .continuous)
                .strokeBorder(theme.hairline(for: colorScheme), lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
    }

    private func activeDetailSection(_ detail: CourtSmsDetail) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text("当前处理 #\(detail.id)")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                Text(CourtSmsPipeline.statusLabel(detail.status))
                    .font(.system(size: 11))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
                Spacer(minLength: 0)
            }
            if detail.documents.isEmpty {
                Text("暂无可下载文书")
                    .font(.system(size: 11))
                    .foregroundStyle(theme.fgMuted(for: colorScheme))
            } else {
                ForEach(Array(detail.documents.enumerated()), id: \.offset) { index, document in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(document.name.isEmpty ? "文书 \(index + 1)" : document.name)
                            .font(.system(size: 12, weight: .medium))
                            .foregroundStyle(theme.fg(for: colorScheme))
                            .lineLimit(1)
                        completedDocumentActions(
                            smsId: detail.id,
                            refIndex: index,
                            fallbackName: document.name.isEmpty ? "court-sms-\(detail.id)-\(index)" : document.name
                        )
                    }
                }
            }
        }
        .padding(10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .menuBarCard(theme: theme, cornerRadius: 8, border: .subtle)
    }

    /// 原型 `.sms-row`：padding 12/0、标题 12.5/600、meta 11/muted，状态是纯文字 `.status-text`。
    private func smsRow(_ item: CourtSmsItem) -> some View {
        let dateText = formattedDate(item.receivedAt.isEmpty ? item.createdAt : item.receivedAt)
        return VStack(alignment: .leading, spacing: 7) {
            HStack(alignment: .top, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(rowTitle(item))
                        .font(.system(size: 12.5, weight: .semibold))
                        .foregroundStyle(theme.fg(for: colorScheme))
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                        .multilineTextAlignment(.leading)
                    HStack(spacing: 6) {
                        if let caseName = item.caseName, !caseName.isEmpty {
                            Text(caseName)
                                .font(.system(size: 11))
                                .foregroundStyle(theme.fgMuted(for: colorScheme))
                                .lineLimit(1)
                        }
                        if !dateText.isEmpty {
                            Text(dateText)
                                .font(.system(size: 11))
                                .foregroundStyle(theme.fgMuted(for: colorScheme))
                                .lineLimit(1)
                        }
                    }
                }
                Spacer(minLength: 0)
                statusText(for: item)
            }
            if item.isPendingManual {
                pendingManualActions(item)
            } else if item.isCompleted, item.hasDocuments {
                completedDocumentActions(
                    smsId: item.id,
                    refIndex: 0,
                    fallbackName: "法院文书-\(item.id)"
                )
            }
            if !item.isPendingManual, !item.isCompleted, let error = item.errorMessage, !error.isEmpty {
                Text(error)
                    .font(.system(size: 11))
                    .foregroundStyle(theme.redFg(for: colorScheme))
                    .lineLimit(2)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func rowTitle(_ item: CourtSmsItem) -> String {
        let trimmed = item.content.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { return trimmed }
        if let caseName = item.caseName, !caseName.isEmpty { return caseName }
        return "法院短信 #\(item.id)"
    }

    /// 列表时间：原型只给短款（今天 HH:mm，当年「M月d日」，跨年带年份）。
    /// 后端 `received_at` 是带 6 位小数 + `+08:00` 的 ISO 串，`ISO8601DateFormatter` 解不了，直接按字面拆。
    private func formattedDate(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        // 形如 2026-12-24T17:20:24.123456+08:00 / 2026-12-24 17:20:24 / 2026-12-24T17:20
        let separators: [Character] = ["T", " "]
        guard trimmed.count >= 16,
              trimmed[trimmed.index(trimmed.startIndex, offsetBy: 4)] == "-",
              trimmed[trimmed.index(trimmed.startIndex, offsetBy: 7)] == "-",
              let sepIndex = trimmed.firstIndex(where: { separators.contains($0) }) else {
            return trimmed.count > 16 ? String(trimmed.prefix(16)) : trimmed
        }
        let datePart = String(trimmed[trimmed.startIndex..<sepIndex])
        let timeStart = trimmed.index(after: sepIndex)
        let timePart = String(trimmed[timeStart...].prefix(5))
        let shanghai = TimeZone(identifier: "Asia/Shanghai") ?? .current
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = shanghai
        let nowParts = calendar.dateComponents([.year, .month, .day], from: Date())
        let yearPart = String(datePart.prefix(4))
        let monthPart = datePart.dropFirst(5).prefix(2)
        let dayPart = datePart.dropFirst(8).prefix(2)
        let sameDay = yearPart == String(format: "%04d", nowParts.year ?? 0)
            && Int(monthPart) == nowParts.month
            && Int(dayPart) == nowParts.day
        if sameDay { return timePart }
        let month = Int(monthPart) ?? 0
        let day = Int(dayPart) ?? 0
        if yearPart == String(format: "%04d", nowParts.year ?? 0) {
            return "\(month)月\(day)日"
        }
        return "\(yearPart)年\(month)月\(day)日"
    }

    private func statusText(for item: CourtSmsItem) -> some View {
        MenuBarStatusText(text: statusLabel(for: item), color: statusColors(for: item.status).foreground)
    }

    private func statusLabel(for item: CourtSmsItem) -> String {
        if item.isPendingManual { return "待配案" }
        if item.isCompleted { return "已归档" }
        return item.statusLabel
    }

    private func statusColors(for status: String) -> (foreground: Color, background: Color) {
        switch status {
        case "pending_manual":
            return (theme.amberFg(for: colorScheme), theme.amberBg(for: colorScheme))
        case "completed":
            return (theme.jadeFg(for: colorScheme), theme.jadeBg(for: colorScheme))
        case "failed", "download_failed":
            return (theme.redFg(for: colorScheme), theme.redBg(for: colorScheme))
        default:
            return (theme.skyFg(for: colorScheme), theme.skyBg(for: colorScheme))
        }
    }

    private func pendingManualActions(_ item: CourtSmsItem) -> some View {
        HStack(spacing: 6) {
            Picker("选择案件", selection: caseSelectionBinding(for: item.id)) {
                Text("选择案件…").tag(0)
                ForEach(store.courtSmsCaseOptions) { option in
                    Text(option.name.isEmpty ? "#\(option.caseId)" : option.name)
                        .tag(option.caseId)
                }
            }
            .pickerStyle(.menu)
            .labelsHidden()
            .controlSize(.small)
            .frame(maxWidth: 170, alignment: .leading)
            .disabled(store.isLoadingCourtSmsCaseOptions || store.courtSmsFlow.actionBusy)

            Button("归档") {
                assignCase(smsId: item.id)
            }
            .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme, compact: true))
            .disabled(selectedCaseId(for: item.id) == 0 || store.courtSmsFlow.actionBusy)

            Button("重试") {
                retryCourtSms(smsId: item.id)
            }
            .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
            .disabled(store.courtSmsFlow.actionBusy)
        }
    }

    private func caseSelectionBinding(for smsId: Int) -> Binding<Int> {
        Binding(
            get: { selectedCases[smsId] ?? 0 },
            set: { newValue in selectedCases[smsId] = newValue }
        )
    }

    private func selectedCaseId(for smsId: Int) -> Int {
        selectedCases[smsId] ?? 0
    }

    private func completedDocumentActions(smsId: Int, refIndex: Int, fallbackName: String) -> some View {
        let copyKey = "copy-\(smsId)-\(refIndex)"
        let previewKey = "preview-\(smsId)-\(refIndex)"
        return HStack(spacing: 6) {
            // 固定宽 + 不在按钮文字上切换忙碌文案：否则点一下就变「复制中…」会把同行按钮挤到跳。
            Button {
                copyDocument(smsId: smsId, refIndex: refIndex, fallbackName: fallbackName)
            } label: {
                Text("复制")
                    .frame(minWidth: 30)
            }
            .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme, compact: true))
            .disabled(downloadingKey != nil || previewingKey != nil)

            Button {
                previewDocument(smsId: smsId, refIndex: refIndex)
            } label: {
                Text("预览")
                    .frame(minWidth: 30)
            }
            .buttonStyle(MenuBarQuietButtonStyle(theme: theme, compact: true))
            .disabled(downloadingKey != nil || previewingKey != nil)
        }
    }

    // MARK: - Actions

    private func handleAppear() {
        guard !didCheckClipboard else { return }
        didCheckClipboard = true
        if digits.isEmpty {
            digits = CourtSmsClipboardDetector.normalizeTailDigits(preferences.lastTailDigits)
        }
        #if os(macOS)
        if let raw = NSPasteboard.general.string(forType: .string) {
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            if CourtSmsClipboardDetector.looksLikeCourtSms(trimmed) {
                clipboardSms = trimmed
            }
        }
        #endif
    }

    private func loadInitialIfNeeded() async {
        if store.courtSmsItems.isEmpty, !store.isLoadingCourtSms {
            await store.loadCourtSms()
        }
        if store.courtSmsItems.contains(where: { $0.isPendingManual }),
           store.courtSmsCaseOptions.isEmpty,
           !store.isLoadingCourtSmsCaseOptions {
            await store.loadCourtSmsCaseOptions()
        }
    }

    private func submitSms() {
        guard !isBusy else { return }
        // 有插件机型（capability.mode == api）不需要后四位：不读旧值、不带 digits 提交。
        let normalizedDigits: String
        if requiresDigits {
            normalizedDigits = CourtSmsClipboardDetector.normalizeTailDigits(digits)
            if normalizedDigits != digits {
                digits = normalizedDigits
            }
            if preferences.lastTailDigits != normalizedDigits {
                preferences.lastTailDigits = normalizedDigits
            }
        } else {
            normalizedDigits = ""
        }
        let content = smsText
        Task { @MainActor in
            let accepted = await store.submitCourtSms(content: content, digits: normalizedDigits.isEmpty ? nil : normalizedDigits)
            if accepted {
                smsText = ""
                clipboardSms = nil
            }
        }
    }

    private func submitMaterials() {
        guard !isBusy, !materials.isEmpty else { return }
        let files = materials
        let trimmedNote = materialNote.trimmingCharacters(in: .whitespacesAndNewlines)
        let note = trimmedNote.isEmpty ? nil : trimmedNote
        Task { @MainActor in
            let accepted = await store.submitCourtSmsMaterials(files: files, note: note)
            if accepted {
                materials = []
                materialNote = ""
                materialRejections = []
            }
        }
    }

    private func pickMaterials() {
        let picked = MenuBarFilePicker.pickCourtMaterials()
        applyPickedMaterials(loaded: picked.loaded, rejected: picked.rejected)
    }

    private func applyPickedMaterials(loaded: [OutgoingAttachment], rejected: [String]) {
        if !loaded.isEmpty {
            var names = Set(materials.map(\.filename))
            for file in loaded where names.insert(file.filename).inserted {
                materials.append(file)
            }
        }
        if !rejected.isEmpty {
            materialRejections = rejected
        } else if !loaded.isEmpty {
            materialRejections = []
        }
    }

    private func handleMaterialDrop(_ providers: [NSItemProvider]) -> Bool {
        let fileProviders = providers.filter { $0.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) }
        guard !fileProviders.isEmpty else { return false }
        Task { @MainActor in
            var urls: [URL] = []
            for provider in fileProviders {
                let url: URL? = await withCheckedContinuation { continuation in
                    Self.loadDroppedFileURL(from: provider) { resolved in
                        continuation.resume(returning: resolved)
                    }
                }
                if let url, url.isFileURL { urls.append(url) }
            }
            guard !urls.isEmpty else { return }
            let picked = MenuBarFilePicker.loadURLs(
                urls,
                allowedExtensions: Set(MenuBarFilePicker.courtMaterialExtensions),
                maxBytes: MenuBarFilePicker.courtMaterialMaxBytes
            )
            applyPickedMaterials(loaded: picked.loaded, rejected: picked.rejected)
        }
        return true
    }

    /// Swift 6：`NSItemProvider.loadObject` 在 XPC 后台队列回调，同步 `nonisolated static` 包装避免继承 `@MainActor`。
    nonisolated private static func loadDroppedFileURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            completion(item as? URL)
        }
    }

    private func assignCase(smsId: Int) {
        let caseId = selectedCaseId(for: smsId)
        guard caseId > 0 else { return }
        Task { @MainActor in
            let assigned = await store.assignCourtSmsCase(smsId: smsId, caseId: caseId)
            if assigned {
                selectedCases.removeValue(forKey: smsId)
            }
        }
    }

    private func retryCourtSms(smsId: Int) {
        Task { @MainActor in
            _ = await store.retryCourtSms(smsId: smsId)
        }
    }

    private func copyDocument(smsId: Int, refIndex: Int, fallbackName: String) {
        let key = "copy-\(smsId)-\(refIndex)"
        guard downloadingKey == nil, previewingKey == nil else { return }
        downloadingKey = key
        Task { @MainActor in
            let file = await store.downloadCourtSmsDocument(smsId: smsId, refIndex: refIndex)
            if downloadingKey == key {
                downloadingKey = nil
            }
            guard let file else { return }
            let displayName = file.filename.isEmpty ? fallbackName : file.filename
            if MenuBarClipboard.copyDownloadedFile(file) {
                showToast("已复制 \(displayName)")
            } else if let copied = MenuBarClipboard.fallbackFilename(displayName) {
                showToast("已复制文件名「\(copied)」")
            } else {
                showToast("复制失败，请检查剪贴板权限", style: .error)
            }
        }
    }

    private func previewDocument(smsId: Int, refIndex: Int) {
        let key = "preview-\(smsId)-\(refIndex)"
        guard downloadingKey == nil, previewingKey == nil else { return }
        previewingKey = key
        Task { @MainActor in
            let file = await store.downloadCourtSmsDocument(smsId: smsId, refIndex: refIndex)
            if previewingKey == key {
                previewingKey = nil
            }
            if let file {
                onPreview(file)
            }
        }
    }

    /// 悬浮 toast：固定在窗口底部、不占布局高度 → 不会因为出现/消失把列表顶下去。
    private func showToast(_ message: String, style: MenuBarToastMessage.Style = .success) {
        toastTask?.cancel()
        toast = MenuBarToastMessage(text: message, style: style)
        toastTask = Task { @MainActor in
            try? await Task.sleep(for: .seconds(2.2))
            guard !Task.isCancelled else { return }
            if toast?.text == message { toast = nil }
        }
    }
}
