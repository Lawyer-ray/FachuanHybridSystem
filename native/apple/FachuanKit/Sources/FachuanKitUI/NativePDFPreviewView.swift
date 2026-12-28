// PDFKit 跨平台原生封装：异步防抖全文查找、高亮导航、翻页/缩放命令与跳页输入弹窗。
import Foundation
import SwiftUI
import PDFKit
import FachuanKit

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif
struct PDFViewerCommand: Equatable {
    enum Action: Equatable {
        case previousPage, nextPage
        case goToPage(Int)
        case goToVisionRect(pageIndex: Int, normalizedRect: CGRect)
        case zoomIn, zoomOut, fitWidth, actualSize
    }

    let id: Int
    let action: Action
}

struct PDFMatchBatch: @unchecked Sendable {
    let generation: Int
    let selections: [PDFSelection]
}

/// PDFKit 在后台查找线程回调；用锁缓冲 + 代际号合并到主线程，阻止旧查询的迟到批次。
final class PDFFindDelegate: NSObject, PDFDocumentDelegate, @unchecked Sendable {
    private let lock = NSLock()
    private var buffer: [(generation: Int, selection: PDFSelection)] = []
    private var generation = 0
    private var flushScheduled = false
    var onBatch: (@MainActor @Sendable (PDFMatchBatch) -> Void)?
    var onEnd: (@MainActor @Sendable (Int) -> Void)?

    func newSession() -> Int {
        lock.lock()
        defer { lock.unlock() }
        generation += 1
        buffer.removeAll()
        flushScheduled = false
        return generation
    }

    func currentGeneration() -> Int {
        lock.lock()
        defer { lock.unlock() }
        return generation
    }

    func didMatchString(_ instance: PDFSelection) {
        guard let copy = instance.copy() as? PDFSelection else { return }
        lock.lock()
        let arrivalGeneration = generation
        buffer.append((generation: arrivalGeneration, selection: copy))
        let shouldSchedule = !flushScheduled
        flushScheduled = true
        lock.unlock()
        if shouldSchedule {
            Task { @MainActor [weak self] in self?.flush() }
        }
    }

    func documentDidEndDocumentFind(_ notification: Notification) {
        let endedGeneration = currentGeneration()
        Task { @MainActor [weak self] in
            guard let self else { return }
            self.flush()
            self.onEnd?(endedGeneration)
        }
    }

    @MainActor
    private func flush() {
        lock.lock()
        flushScheduled = false
        let pending = buffer
        buffer.removeAll()
        lock.unlock()
        guard !pending.isEmpty else { return }
        let grouped = Dictionary(grouping: pending, by: { $0.generation })
        for gen in grouped.keys.sorted() {
            guard let items = grouped[gen], !items.isEmpty else { continue }
            onBatch?(PDFMatchBatch(generation: gen, selections: items.map(\.selection)))
        }
    }
}

@MainActor
struct NativePDFRepresentable {
    let loadID: UUID
    let data: Data
    let searchQuery: String?
    let pageAnchor: EvidencePageAnchor?
    let locateRequest: Int
    let activeMatchIndex: Int
    /// 文本层状态：只有 `.present` 才启动异步查找（扫描件/加密/损坏 PDF 不做无效全文扫描）。
    let layerStatus: PDFTextLayerStatus?
    let command: PDFViewerCommand?
    let onSearchChange: @MainActor (Int, Bool) -> Void
    let onPageChange: @MainActor (Int, Int) -> Void
    let onScaleChange: @MainActor (CGFloat) -> Void
    var visionOverlay: PDFVisionOverlayModel? = nil
    @MainActor
    final class Coordinator: NSObject {
        var lastLoadID: UUID?
        var lastQuery = ""
        var lastSearchEnabled = false
        var generation = 0
        var debounceTask: Task<Void, Never>?
        var lastAnchorKey = ""
        var lastLocateRequest = -1
        var selections: [PDFSelection] = []
        var pendingSelections: [PDFSelection] = []
        var isSearching = false
        var activeMatchIndex = 0
        var reportedMatchCount = -1
        var reportedIsSearching: Bool?
        var lastCommandID: Int?
        var lastNavigatedGeneration = -1
        var lastNavigatedIndex = -1
        var lastReportedPageIndex = -1
        var lastReportedPageCount = -1
        var lastReportedScale: CGFloat = -1
        weak var hostView: PDFView?
        let findDelegate = PDFFindDelegate()
        var onSearchChange: @MainActor (Int, Bool) -> Void = { _, _ in }
        var onPageChange: @MainActor (Int, Int) -> Void = { _, _ in }
        var onScaleChange: @MainActor (CGFloat) -> Void = { _ in }

        func attach(_ view: PDFView) {
            hostView = view
            let center = NotificationCenter.default
            center.addObserver(self, selector: #selector(handlePageChanged(_:)),
                               name: .PDFViewPageChanged, object: view)
            center.addObserver(self, selector: #selector(handleScaleChanged(_:)),
                               name: .PDFViewScaleChanged, object: view)
        }

        func dismantle(_ view: PDFView) {
            debounceTask?.cancel()
            debounceTask = nil
            NotificationCenter.default.removeObserver(self)
            if let document = view.document {
                document.cancelFindString()
                document.delegate = nil
            }
            view.highlightedSelections = nil
            generation = findDelegate.newSession()
            view.document = nil
            hostView = nil
        }

        func prepareForNewDocument(_ view: PDFView) {
            debounceTask?.cancel()
            debounceTask = nil
            if let oldDocument = view.document {
                oldDocument.cancelFindString()
                oldDocument.delegate = nil
            }
            generation = findDelegate.newSession()
            selections = []
            pendingSelections = []
            view.highlightedSelections = nil
            isSearching = false
            activeMatchIndex = 0
            lastQuery = ""
            lastSearchEnabled = false
            reportedMatchCount = -1
            reportedIsSearching = nil
            lastNavigatedGeneration = -1
            lastNavigatedIndex = -1
            lastReportedPageIndex = -1
            lastReportedPageCount = -1
            lastReportedScale = -1
        }

        func setQuery(_ term: String, pdfView: PDFView) {
            lastQuery = term
            debounceTask?.cancel()
            debounceTask = nil
            pdfView.document?.cancelFindString()
            generation = findDelegate.newSession()
            pendingSelections = []
            selections = []
            pdfView.highlightedSelections = nil
            activeMatchIndex = 0
            lastNavigatedGeneration = -1
            lastNavigatedIndex = -1
            guard !term.isEmpty else {
                isSearching = false
                reportSearchIfNeeded()
                return
            }
            isSearching = true
            reportSearchIfNeeded()
            debounceTask = Task { [weak self] in
                try? await Task.sleep(for: .milliseconds(250))
                guard !Task.isCancelled else { return }
                self?.beginFind(term, pdfView: pdfView)
            }
        }

        func clearSearch(pdfView: PDFView) {
            debounceTask?.cancel()
            debounceTask = nil
            pdfView.document?.cancelFindString()
            generation = findDelegate.newSession()
            pendingSelections = []
            selections = []
            pdfView.highlightedSelections = nil
            activeMatchIndex = 0
            lastNavigatedGeneration = -1
            lastNavigatedIndex = -1
            isSearching = false
            reportSearchIfNeeded()
        }

        private func beginFind(_ term: String, pdfView: PDFView) {
            guard lastQuery == term, let document = pdfView.document else { return }
            document.cancelFindString()
            let session = findDelegate.newSession()
            generation = session
            pendingSelections = []
            selections = []
            pdfView.highlightedSelections = nil
            lastNavigatedGeneration = -1
            lastNavigatedIndex = -1
            isSearching = true
            reportSearchIfNeeded()
            document.beginFindString(term, withOptions: [.caseInsensitive, .diacriticInsensitive])
        }

        func handleBatch(_ batch: PDFMatchBatch) {
            guard batch.generation == generation else { return }
            pendingSelections.append(contentsOf: batch.selections)
            selections = pendingSelections
            hostView?.highlightedSelections = selections
            reportSearchIfNeeded()
            navigateIfNeeded()
        }

        func handleEnd(_ endedGeneration: Int) {
            guard endedGeneration == generation else { return }
            selections = pendingSelections
            hostView?.highlightedSelections = selections
            isSearching = false
            reportSearchIfNeeded()
            navigateIfNeeded()
        }

        private func reportSearchIfNeeded() {
            let count = selections.count
            guard count != reportedMatchCount || reportedIsSearching != isSearching else { return }
            reportedMatchCount = count
            reportedIsSearching = isSearching
            let callback = onSearchChange
            let searching = isSearching
            Task { @MainActor in callback(count, searching) }
        }

        func navigateIfNeeded(force: Bool = false) {
            guard let pdfView = hostView, selections.indices.contains(activeMatchIndex) else { return }
            guard force || lastNavigatedGeneration != generation || lastNavigatedIndex != activeMatchIndex else { return }
            let selection = selections[activeMatchIndex]
            lastNavigatedGeneration = generation
            lastNavigatedIndex = activeMatchIndex
            pdfView.setCurrentSelection(selection, animate: true)
            if let page = selection.pages.first {
                let rect = selection.bounds(for: page)
                if !rect.isNull, !rect.isEmpty {
                    pdfView.go(to: rect.insetBy(dx: 0, dy: -60), on: page)
                    return
                }
            }
            pdfView.go(to: selection)
        }

        func apply(_ action: PDFViewerCommand.Action, to pdfView: PDFView) {
            let range = PDFZoomRange.preview
            if let document = pdfView.document, document.pageCount > 0 {
                let currentIndex: Int
                if let page = pdfView.currentPage {
                    let raw = document.index(for: page)
                    currentIndex = raw == NSNotFound ? 0 : raw
                } else {
                    currentIndex = 0
                }
                switch action {
                case .previousPage:
                    let target = PDFPageNavigator.previousIndex(from: currentIndex, pageCount: document.pageCount)
                    if let page = document.page(at: target) { pdfView.go(to: page) }
                case .nextPage:
                    let target = PDFPageNavigator.nextIndex(from: currentIndex, pageCount: document.pageCount)
                    if let page = document.page(at: target) { pdfView.go(to: page) }
                case .goToPage(let index):
                    let target = PDFPageNavigator.clampedIndex(index, pageCount: document.pageCount)
                    if let page = document.page(at: target) { pdfView.go(to: page) }
                case .goToVisionRect(let index, let rect): Self.goToVisionRect(index, rect, pdfView: pdfView)
                case .zoomIn, .zoomOut, .fitWidth, .actualSize:
                    break
                }
            }
            let currentScale = pdfView.scaleFactor > 0 ? pdfView.scaleFactor : 1
            switch action {
            case .zoomIn:
                pdfView.autoScales = false
                pdfView.scaleFactor = range.steppedIn(from: currentScale)
            case .zoomOut:
                pdfView.autoScales = false
                pdfView.scaleFactor = range.steppedOut(from: currentScale)
            case .fitWidth:
                pdfView.autoScales = true
            case .actualSize:
                pdfView.autoScales = false
                pdfView.scaleFactor = range.clamp(1)
            case .previousPage, .nextPage, .goToPage, .goToVisionRect:
                break
            }
            reportPageIfNeeded(pdfView)
            reportScaleIfNeeded(pdfView)
        }

        @objc private func handlePageChanged(_ notification: Notification) {
            guard let view = notification.object as? PDFView else { return }
            reportPageIfNeeded(view)
        }

        @objc private func handleScaleChanged(_ notification: Notification) {
            guard let view = notification.object as? PDFView else { return }
            reportScaleIfNeeded(view)
        }

        func reportPageIfNeeded(_ view: PDFView) {
            let total = view.document?.pageCount ?? 0
            var index = 0
            if let document = view.document, let page = view.currentPage {
                let raw = document.index(for: page)
                if raw != NSNotFound { index = raw }
            }
            let clamped = PDFPageNavigator.clampedIndex(index, pageCount: total)
            guard clamped != lastReportedPageIndex || total != lastReportedPageCount else { return }
            lastReportedPageIndex = clamped
            lastReportedPageCount = total
            let callback = onPageChange
            Task { @MainActor in callback(clamped, total) }
        }

        func reportScaleIfNeeded(_ view: PDFView) {
            let raw = view.scaleFactor
            guard raw.isFinite, raw > 0 else { return }
            let clamped = PDFZoomRange.preview.clamp(raw)
            guard abs(clamped - lastReportedScale) > 0.0005 else { return }
            lastReportedScale = clamped
            let callback = onScaleChange
            Task { @MainActor in callback(clamped) }
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    private static func anchorKey(_ anchor: EvidencePageAnchor) -> String {
        switch anchor {
        case .physicalPage(let page): return "page:\(page)"
        case .findInExcerpt(let text): return "find:\(text)"
        case .multipleMatches(let text, let count): return "multi:\(count):\(text)"
        case .unavailable: return ""
        }
    }

    func configure(_ pdfView: PDFView, coordinator: Coordinator) {
        coordinator.onSearchChange = onSearchChange
        coordinator.onPageChange = onPageChange
        coordinator.onScaleChange = onScaleChange
        coordinator.findDelegate.onBatch = { [weak coordinator] batch in
            coordinator?.handleBatch(batch)
        }
        coordinator.findDelegate.onEnd = { [weak coordinator] endedGeneration in
            coordinator?.handleEnd(endedGeneration)
        }
        coordinator.activeMatchIndex = activeMatchIndex
        var didLoad = false
        if coordinator.lastLoadID != loadID || pdfView.document == nil {
            coordinator.lastLoadID = loadID
            coordinator.prepareForNewDocument(pdfView)
            let document = PDFDocument(data: data)
            pdfView.document = document
            document?.delegate = coordinator.findDelegate
            pdfView.autoScales = true
            coordinator.lastAnchorKey = ""
            coordinator.lastLocateRequest = -1
            didLoad = true
        }
        let normalizedSearch = searchQuery?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let anchorQuery = pageAnchor?.excerptText ?? ""
        let cleaned = PDFSearchSeed.cleaned(normalizedSearch.isEmpty ? anchorQuery : normalizedSearch)
        let canSearch = layerStatus == .present
        if didLoad || cleaned != coordinator.lastQuery || canSearch != coordinator.lastSearchEnabled {
            coordinator.lastQuery = cleaned
            coordinator.lastSearchEnabled = canSearch
            if canSearch {
                coordinator.setQuery(cleaned, pdfView: pdfView)
            } else {
                coordinator.clearSearch(pdfView: pdfView)
            }
        }
        if didLoad {
            coordinator.lastCommandID = command?.id
        } else if let command, coordinator.lastCommandID != command.id {
            coordinator.lastCommandID = command.id
            coordinator.apply(command.action, to: pdfView)
        }
        let anchorKey = pageAnchor.map(Self.anchorKey) ?? ""
        let anchorChanged = !anchorKey.isEmpty && anchorKey != coordinator.lastAnchorKey
        let locateChanged = locateRequest != coordinator.lastLocateRequest
        if locateChanged { coordinator.lastLocateRequest = locateRequest }
        if let pageAnchor, pageAnchor.physicalPageNumber != nil, anchorChanged || locateChanged {
            if let doc = pdfView.document,
               let index = pageAnchor.pageIndex(pageCount: doc.pageCount),
               let target = doc.page(at: index) {
                pdfView.go(to: target)
            }
        }
        if !anchorKey.isEmpty {
            coordinator.lastAnchorKey = anchorKey
        }
        coordinator.navigateIfNeeded(force: locateChanged || anchorChanged)
        coordinator.syncVisionOverlay(visionOverlay, in: pdfView)
        coordinator.reportPageIfNeeded(pdfView)
        coordinator.reportScaleIfNeeded(pdfView)
    }
}

#if os(macOS)
/// PDFView 不会在系统外观切换时自行重设 backgroundColor；用子类在外观变化时重新解析动态 token。
final class FachuanPDFView: PDFView {
    var visionOverlay: PDFVisionOverlayModel?
    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        backgroundColor = NSColor(FachuanColor.muted)
        needsDisplay = true
    }
    override func menu(for event: NSEvent) -> NSMenu? { VisionPDFQuoteMenu.inject(into: super.menu(for: event), event: event, in: self) }
}

extension NativePDFRepresentable: NSViewRepresentable {
    func makeNSView(context: Context) -> PDFView {
        let view = FachuanPDFView()
        view.autoScales = true
        view.minScaleFactor = PDFZoomRange.preview.minimum
        view.maxScaleFactor = PDFZoomRange.preview.maximum
        view.displayMode = .singlePageContinuous
        view.displaysPageBreaks = true
        view.backgroundColor = NSColor(FachuanColor.muted)
        context.coordinator.attach(view)
        configure(view, coordinator: context.coordinator)
        return view
    }

    func updateNSView(_ nsView: PDFView, context: Context) {
        configure(nsView, coordinator: context.coordinator)
    }

    static func dismantleNSView(_ nsView: PDFView, coordinator: Coordinator) {
        coordinator.dismantle(nsView)
    }
}
#elseif os(iOS)
extension NativePDFRepresentable: UIViewRepresentable {
    func makeUIView(context: Context) -> PDFView {
        let view = PDFView()
        view.autoScales = true
        view.minScaleFactor = PDFZoomRange.preview.minimum
        view.maxScaleFactor = PDFZoomRange.preview.maximum
        view.displayMode = .singlePageContinuous
        view.displaysPageBreaks = true
        context.coordinator.attach(view)
        configure(view, coordinator: context.coordinator)
        return view
    }

    func updateUIView(_ uiView: PDFView, context: Context) {
        configure(uiView, coordinator: context.coordinator)
    }

    static func dismantleUIView(_ uiView: PDFView, coordinator: Coordinator) {
        coordinator.dismantle(uiView)
    }
}
#endif

// MARK: - 跳页输入

struct PDFGoToPageSheet: View {
    let pageCount: Int
    let onJump: (Int) -> String?

    @Environment(\.dismiss) private var dismiss
    @State private var input = ""
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.md) {
            Text("跳转到页码")
                .font(FachuanType.body)
            Text("共 \(pageCount) 页")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
            TextField("页码（1–\(pageCount)）", text: $input)
                .textFieldStyle(.roundedBorder)
                .onSubmit(submit)
            if let error {
                Text(error)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.statusRedFg)
            }
            HStack {
                Spacer(minLength: 0)
                Button("取消") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                Button("前往") { submit() }
                    .keyboardShortcut(.defaultAction)
                    .disabled(input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            }
        }
        .padding(FachuanSpacing.lg)
        .frame(minWidth: 220)
    }

    private func submit() {
        guard let index = PDFPageNavigator.parseJumpInput(input, pageCount: pageCount) else {
            error = "请输入 1–\(pageCount) 之间的页码"
            return
        }
        error = onJump(index)
        if error == nil { dismiss() }
    }
}

extension View {
    @ViewBuilder
    func pdfPreviewHelp(_ text: String) -> some View {
        #if os(macOS)
        self.help(text)
        #else
        self
        #endif
    }
}
