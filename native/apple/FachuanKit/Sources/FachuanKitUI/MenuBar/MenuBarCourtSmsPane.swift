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
    @State private var copyNotice: String?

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
        HStack(alignment: .top, spacing: 0) {
            leftColumn
            rightColumn
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .clipped()
        .onAppear { handleAppear() }
        .task { await loadInitialIfNeeded() }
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

    private var leftColumn: some View {
        ZStack(alignment: .bottomLeading) {
            VStack(alignment: .leading, spacing: 8) {
                MenuBarSegmentedPicker(
                    options: [
                        (value: CourtSmsEntrySource.sms, title: "短信 + 后四位", count: 0),
                        (value: CourtSmsEntrySource.material, title: "客户材料", count: 0),
                    ],
                    selection: mode,
                    theme: theme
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
                }

                feedbackSection
            }
            .padding(.horizontal, 12)
            .padding(.top, 12)
            .padding(.bottom, 12)
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)

            Image(MenuBarTheme.linkAssetName, bundle: .module)
                .resizable()
                .scaledToFit()
                .frame(width: 132)
                .accessibilityHidden(true)
                .allowsHitTesting(false)
                .padding(.leading, 6)
                .padding(.bottom, 8)
        }
        .frame(width: 296, alignment: .topLeading)
        .frame(maxHeight: .infinity, alignment: .top)
        .clipped()
    }

    private var smsEntryForm: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let clipboardSms {
                clipboardPill(text: clipboardSms)
            }
            smsEditor
            digitsAndSubmitRow
            capabilitySection
        }
    }

    private func clipboardPill(text: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "doc.on.clipboard")
                .font(FachuanType.meta)
                .foregroundStyle(theme.accent(for: colorScheme))
                .accessibilityHidden(true)
            Text("检测到剪贴板法院短信")
                .font(FachuanType.meta.weight(.medium))
                .foregroundStyle(theme.accent(for: colorScheme))
                .lineLimit(1)
            Spacer(minLength: 0)
            Button("填入") {
                smsText = text
                clipboardSms = nil
            }
            .buttonStyle(.plain)
            .font(FachuanType.meta.weight(.semibold))
            .foregroundStyle(theme.accent(for: colorScheme))
            .accessibilityLabel("填入剪贴板法院短信")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background(
            theme.cardFillStrong(for: colorScheme),
            in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                .strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1)
        )
    }

    private var smsEditor: some View {
        TextEditor(text: $smsText)
            .font(FachuanType.small)
            .foregroundStyle(FachuanColor.foreground)
            .scrollContentBackground(.hidden)
            .padding(10)
            .frame(maxWidth: .infinity, minHeight: 72, maxHeight: .infinity, alignment: .topLeading)
            .background(
                theme.cardFill(for: colorScheme),
                in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
            )
            .overlay(alignment: .topLeading) {
                if smsText.isEmpty {
                    Text("粘贴法院送达短信全文，自动下载文书、匹配案件并归档…")
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, 15)
                        .padding(.vertical, 14)
                        .allowsHitTesting(false)
                }
            }
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                    .strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1)
            )
            .padding(.bottom, 88)
    }

    private var digitsAndSubmitRow: some View {
        HStack(spacing: 8) {
            HStack(spacing: 5) {
                Text("后四位")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                TextField("____", text: $digits)
                    .textFieldStyle(.plain)
                    .font(FachuanType.body.weight(.bold).monospacedDigit())
                    .foregroundStyle(FachuanColor.foreground)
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
            .background(
                theme.cardFillStrong(for: colorScheme),
                in: RoundedRectangle(cornerRadius: FachuanRadius.pill, style: .continuous)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.pill, style: .continuous)
                    .strokeBorder(
                        requiresDigits && digits.count != 4
                            ? FachuanColor.statusYellow
                            : theme.goldBorder(for: colorScheme),
                        lineWidth: 1
                    )
            )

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
                            .font(FachuanType.meta)
                            .accessibilityHidden(true)
                    }
                    Text(isBusy ? "处理中…" : "收短信")
                }
                .frame(maxWidth: .infinity)
            }
            .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
            .disabled(isBusy || smsText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        }
    }

    private var capabilitySection: some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(CourtSmsClipboardDetector.capabilityHint(store.courtSmsCapability))
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .fixedSize(horizontal: false, vertical: true)
            if requiresDigits {
                Text("必填：手机号后四位")
                    .font(FachuanType.meta.weight(.semibold))
                    .foregroundStyle(FachuanColor.statusYellowFg)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var materialEntryForm: some View {
        VStack(alignment: .leading, spacing: 8) {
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
                TextField("备注（可选）", text: $materialNote)
                    .textFieldStyle(.plain)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .padding(.horizontal, 12)
                    .frame(height: 34)
                    .background(
                        theme.cardFillStrong(for: colorScheme),
                        in: RoundedRectangle(cornerRadius: FachuanRadius.pill, style: .continuous)
                    )
                    .overlay(
                        RoundedRectangle(cornerRadius: FachuanRadius.pill, style: .continuous)
                            .strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1)
                    )
                    .onSubmit { submitMaterials() }

                Button("归档") {
                    submitMaterials()
                }
                .buttonStyle(MenuBarPrimaryButtonStyle(theme: theme))
                .disabled(isBusy || materials.isEmpty)
            }
        }
    }

    private var materialDropzone: some View {
        Button {
            pickMaterials()
        } label: {
            VStack(spacing: 5) {
                Image(systemName: "tray.and.arrow.down")
                    .font(FachuanType.title.weight(.light))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text("拖入案件材料，或点击添加")
                    .font(FachuanType.small.weight(.semibold))
                    .foregroundStyle(FachuanColor.foreground)
                Text("PDF / Word / 图片，自动命名入卷")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .padding(.horizontal, 14)
            .padding(.top, 14)
            .padding(.bottom, 86)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .frame(maxWidth: .infinity, minHeight: 130, maxHeight: .infinity)
        .background(
            theme.cardFill(for: colorScheme),
            in: RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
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
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.foreground)
                .lineLimit(1)
            Button {
                materials.removeAll { $0.id == file.id }
            } label: {
                Image(systemName: "xmark")
                    .font(FachuanType.micro.weight(.bold))
                    .foregroundStyle(FachuanColor.mutedForeground)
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
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusGreenFg)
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
                .font(FachuanType.meta)
                .foregroundStyle(
                    store.courtSmsCollect.phase == .failed
                        ? FachuanColor.statusRedFg
                        : FachuanColor.mutedForeground
                )
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func skippedMessage(_ skipped: [SkippedFile]) -> String {
        let details = skipped.map { file in
            file.reason.isEmpty ? file.name : "\(file.name)（\(file.reason)）"
        }
        return "部分材料未接收：" + details.joined(separator: "；")
    }

    // MARK: - Right column (368pt)

    private var rightColumn: some View {
        VStack(alignment: .leading, spacing: 8) {
            MenuBarSectionHeader("最近记录") {
                if store.courtSmsTotal > 0 {
                    Text("\(store.courtSmsTotal)")
                        .font(FachuanType.meta.monospacedDigit())
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
            .padding(.horizontal, 16)
            .padding(.top, 12)

            if let error = rightErrorMessage {
                MenuBarErrorBanner(
                    message: error,
                    onDismiss: store.lastError == error ? { store.clearFeedback() } : nil
                )
                .padding(.horizontal, 12)
            } else if let progress = rightProgressMessage {
                progressBanner(progress)
                    .padding(.horizontal, 12)
            }

            if let copyNotice, !copyNotice.isEmpty {
                Text(copyNotice)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusGreenFg)
                    .lineLimit(2)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 16)
            }

            if store.isCourtSmsFlowActive, let detail = store.courtSmsDetail {
                activeDetailSection(detail)
                    .padding(.horizontal, 12)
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
                                Divider()
                                    .overlay(FachuanColor.border.opacity(0.6))
                            }
                        }
                    }
                    .padding(.bottom, 8)
                }
            }
        }
        .frame(width: 368, alignment: .topLeading)
        .frame(maxHeight: .infinity, alignment: .top)
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.panel)
        .clipped()
    }

    private func progressBanner(_ message: String) -> some View {
        HStack(spacing: 6) {
            ProgressView()
                .controlSize(.small)
                .accessibilityHidden(true)
            Text(message)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 8)
        .padding(.vertical, 6)
        .background(
            theme.surfaceFill(for: colorScheme),
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                .strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1)
        )
        .accessibilityElement(children: .combine)
    }

    private func activeDetailSection(_ detail: CourtSmsDetail) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 6) {
                Text("当前处理 #\(detail.id)")
                    .font(FachuanType.meta.weight(.semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(CourtSmsPipeline.statusLabel(detail.status))
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Spacer(minLength: 0)
            }
            if detail.documents.isEmpty {
                Text("暂无可下载文书")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                ForEach(Array(detail.documents.enumerated()), id: \.offset) { index, document in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(document.name.isEmpty ? "文书 \(index + 1)" : document.name)
                            .font(FachuanType.small.weight(.medium))
                            .foregroundStyle(FachuanColor.foreground)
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
        .menuBarCard(theme: theme, cornerRadius: FachuanRadius.card)
    }

    private func smsRow(_ item: CourtSmsItem) -> some View {
        let dateText = formattedDate(item.receivedAt.isEmpty ? item.createdAt : item.receivedAt)
        return VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .top, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(rowTitle(item))
                        .font(FachuanType.small.weight(.semibold))
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(2)
                        .fixedSize(horizontal: false, vertical: true)
                    HStack(spacing: 6) {
                        if let caseName = item.caseName, !caseName.isEmpty {
                            Text(caseName)
                                .font(FachuanType.meta)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .lineLimit(1)
                        }
                        if !dateText.isEmpty {
                            Text(dateText)
                                .font(FachuanType.meta)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .lineLimit(1)
                        }
                    }
                }
                Spacer(minLength: 0)
                statusTag(for: item)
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
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .lineLimit(2)
            }
        }
        .padding(.horizontal, 16)
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func rowTitle(_ item: CourtSmsItem) -> String {
        let trimmed = item.content.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { return trimmed }
        if let caseName = item.caseName, !caseName.isEmpty { return caseName }
        return "法院短信 #\(item.id)"
    }

    private func formattedDate(_ raw: String) -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "" }
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = formatter.date(from: trimmed) {
            return fachuanRelativeDateTime(date)
        }
        formatter.formatOptions = [.withInternetDateTime]
        if let date = formatter.date(from: trimmed) {
            return fachuanRelativeDateTime(date)
        }
        return trimmed
    }

    private func statusTag(for item: CourtSmsItem) -> some View {
        let colors = statusColors(for: item.status)
        return MenuBarTag(
            text: statusLabel(for: item),
            foreground: colors.foreground,
            background: colors.background
        )
    }

    private func statusLabel(for item: CourtSmsItem) -> String {
        if item.isPendingManual { return "待配案" }
        if item.isCompleted { return "已归档" }
        return item.statusLabel
    }

    private func statusColors(for status: String) -> (foreground: Color, background: Color) {
        switch status {
        case "pending_manual":
            return (FachuanColor.statusYellowFg, FachuanColor.statusYellowBg)
        case "completed":
            return (FachuanColor.statusGreenFg, FachuanColor.statusGreenBg)
        case "failed", "download_failed":
            return (FachuanColor.statusRedFg, FachuanColor.statusRedBg)
        default:
            return (FachuanColor.statusBlueFg, FachuanColor.statusBlueBg)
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
            Button {
                copyDocumentToWechat(smsId: smsId, refIndex: refIndex, fallbackName: fallbackName)
            } label: {
                Text(downloadingKey == copyKey ? "复制中…" : "复制发微信")
            }
            .buttonStyle(MenuBarSecondaryButtonStyle(theme: theme, compact: true))
            .disabled(downloadingKey != nil || previewingKey != nil)

            Button {
                previewDocument(smsId: smsId, refIndex: refIndex)
            } label: {
                Text(previewingKey == previewKey ? "下载中…" : "预览")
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
        let normalizedDigits = CourtSmsClipboardDetector.normalizeTailDigits(digits)
        if normalizedDigits != digits {
            digits = normalizedDigits
        }
        if preferences.lastTailDigits != normalizedDigits {
            preferences.lastTailDigits = normalizedDigits
        }
        let content = smsText
        Task { @MainActor in
            let accepted = await store.submitCourtSms(content: content, digits: normalizedDigits)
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

    private func copyDocumentToWechat(smsId: Int, refIndex: Int, fallbackName: String) {
        let key = "copy-\(smsId)-\(refIndex)"
        guard downloadingKey == nil, previewingKey == nil else { return }
        downloadingKey = key
        copyNotice = nil
        Task { @MainActor in
            let file = await store.downloadCourtSmsDocument(smsId: smsId, refIndex: refIndex)
            if downloadingKey == key {
                downloadingKey = nil
            }
            guard let file else { return }
            let displayName = file.filename.isEmpty ? fallbackName : file.filename
            if MenuBarClipboard.copyDownloadedFile(file) {
                copyNotice = "已复制 \(displayName)，微信直接 ⌘V"
            } else if let copied = MenuBarClipboard.fallbackFilename(displayName) {
                copyNotice = "已复制文件名「\(copied)」，请在微信里手动粘贴"
            } else {
                copyNotice = "复制失败，请检查剪贴板权限"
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
}
