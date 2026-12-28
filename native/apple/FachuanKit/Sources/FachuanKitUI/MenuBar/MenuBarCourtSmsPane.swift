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
    let store: MenuBarWorkbenchStore
    let theme: MenuBarTheme
    @Binding var preferences: MenuBarPreferences
    let actions: MenuBarActionHandlers
    let onPreview: (DownloadedFolderFile) -> Void

    @Environment(\.colorScheme) var colorScheme
    @Environment(\.accessibilityReduceMotion) var reduceMotion

    @State var mode: CourtSmsEntrySource = .sms
    @State var smsText = ""
    @State var digits: String = ""
    @State var clipboardSms: String?
    @State var didCheckClipboard = false
    @State var materials: [OutgoingAttachment] = []
    @State var materialNote = ""
    @State var materialRejections: [String] = []
    @State var isDropTargeted = false
    @State var selectedCases: [Int: Int] = [:]
    /// 按条目 key 追踪在途下载：之前是全局单值 + 全行 disabled，
    /// 点一次复制会让整列表的复制/预览按钮一起变灰，看起来像全都触发了。
    @State var inFlightDocumentKeys: Set<String> = []
    @State var toast: MenuBarToastMessage?
    @State var toastTask: Task<Void, Never>?
    @State var smsFocused = false
    @State var materialNoteFocused = false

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
        .fachuanQuickLookOnSpace(
            isTextInputFocused: smsFocused || materialNoteFocused,
            isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded(),
            hasSelection: hasQuickLookTarget
        ) {
            triggerQuickLook()
        }
    }

    var hasQuickLookTarget: Bool {
        if mode == .material, !materials.isEmpty { return true }
        if store.isCourtSmsFlowActive, let detail = store.courtSmsDetail, !detail.documents.isEmpty { return true }
        return store.courtSmsItems.contains { $0.isCompleted && $0.hasDocuments }
    }

    /// MAC-02：空格速览客户材料首份或当前处理/最近完成短信的首件文书。
    func triggerQuickLook() {
        guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
        if mode == .material, let file = materials.first {
            _ = QuickLookLocalPreview.shared.present(data: file.data, filename: file.filename)
            return
        }
        if store.isCourtSmsFlowActive, let detail = store.courtSmsDetail, !detail.documents.isEmpty {
            let smsId = detail.id
            let fallbackName = detail.documents[0].name
            Task { @MainActor in
                guard let file = await store.downloadCourtSmsDocument(smsId: smsId, refIndex: 0) else { return }
                guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
                let name = file.filename.isEmpty ? fallbackName : file.filename
                _ = QuickLookLocalPreview.shared.present(data: file.data, filename: name)
            }
            return
        }
        guard let item = store.courtSmsItems.first(where: { $0.isCompleted && $0.hasDocuments }) else { return }
        Task { @MainActor in
            guard let file = await store.downloadCourtSmsDocument(smsId: item.id, refIndex: 0) else { return }
            guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
            _ = QuickLookLocalPreview.shared.present(data: file.data, filename: file.filename)
        }
    }

    var isBusy: Bool {
        store.isCourtSmsCollecting
            || store.courtSmsFlow.phase == .submitting
            || store.courtSmsFlow.phase == .processing
    }

    var requiresDigits: Bool {
        CourtSmsClipboardDetector.digitsRequired(store.courtSmsCapability)
    }

    var isCollectActive: Bool {
        store.isCourtSmsCollecting
            || store.courtSmsCollect.phase == .starting
            || store.courtSmsCollect.phase == .running
    }

    var showsStageStrip: Bool {
        isCollectActive
            || store.courtSmsFlow.phase != .idle
            || store.courtSmsCollect.phase == .done
            || store.courtSmsCollect.phase == .failed
    }

    var stageStages: [String] {
        if isCollectActive || store.courtSmsFlow.phase == .idle {
            return CourtSmsPipeline.smsStages
        }
        return store.courtSmsStages
    }

    var stageCurrent: Int {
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

    var stageFailedAt: Int? {
        if isCollectActive { return nil }
        if store.courtSmsFlow.phase != .idle {
            return store.courtSmsStageDisplay.failedAt
        }
        guard store.courtSmsCollect.phase == .failed else { return nil }
        return CourtSmsPipeline.collectStageIndex(for: store.courtSmsCollect.status)
    }

    var collectMessage: String? {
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

    var stageStripMessage: String? {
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

    var extraCollectMessage: String? {
        guard !isCollectActive, let collectMessage, collectMessage != stageStripMessage else { return nil }
        return collectMessage
    }

    var rightErrorMessage: String? {
        if let detailError = store.courtSmsDetail?.errorMessage, !detailError.isEmpty {
            return detailError
        }
        guard let error = store.lastError, !error.isEmpty else { return nil }
        if error == store.courtSmsFlow.submitError { return nil }
        if error == collectMessage { return nil }
        return error
    }

    var rightProgressMessage: String? {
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
}
