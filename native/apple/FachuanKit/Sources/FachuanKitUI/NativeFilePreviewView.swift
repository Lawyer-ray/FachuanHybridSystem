// 原生原件预览主壳：按文件类型分派至 PDFKit / 纯文本 NSTextView / 文本抽取 / Quick Look。
// 预览引擎已拆分：
// - 状态栏与 OCR/抽取面板：`NativeFilePreviewView+Panels.swift`
// - 纯文本 NSTextView 预览与临时目录：`NativePlainTextPreview.swift`
// - PDFKit 封装与跳页弹窗：`NativePDFPreviewView.swift`
// - Quick Look 宿主视图：`NativeQuickLookPreviewView.swift`
import Foundation
import PDFKit
import SwiftUI
import FachuanKit

#if os(macOS)
import AppKit
#endif

public struct NativeFilePreviewView: View {
    public let file: DownloadedFolderFile
    public let searchQuery: String?
    /// 引用定位锚点：物理页直接跳到该页，节选锚点跳到查找命中。
    public let pageAnchor: EvidencePageAnchor?
    /// 父视图点「定位」时递增的令牌；变化时重新执行一次跳转。
    public let locateRequest: Int
    /// 外层容器（如菜单栏预览弹窗）自带标题栏/副本操作时关闭内部标题条，避免双文件名双排按钮。
    public let showsFileActionBar: Bool
    /// MAC-16：端侧识别加密缓存账号命名空间（nil = 不落缓存只内存识别）。
    public let visionAccount: AccountNamespace?
    /// MAC-16：扫描件右键「引用此段证据到输入框」回调。
    public let onQuoteVisionText: ((String) -> Void)?

    @Environment(\.fachuanPrivacyShielded) var environmentPrivacyShielded
    @State var tempURL: URL?
    @State var userSearchQuery = ""
    @State var activeMatchIndex = 0
    @State var matchCount = 0
    @State var plainText: String?
    @State var plainTextLoaded = false
    @State var plainMatchCount = 0
    @State var plainMatchTruncated = false
    @State var extractedText: String?
    @State var extractFailure: String?
    @State var pdfLayer: PDFTextLayerStatus?
    @State var showTextMode = true
    @State var ocrText: String?
    @State var ocrFailure: String?
    @State var isRecognizing = false
    @State var ocrTask: Task<Void, Never>?
    @State var dragHint: String?
    @State var isSearching = false
    @State var currentPageIndex = 0
    @State var pageCount = 0
    @State var zoomScale: CGFloat = 1
    @State var command: PDFViewerCommand?
    @State var commandCounter = 0
    @State var showingGoToPage = false
    @State var localLocateToken = 0
    /// MAC-16：扫描件端侧 Vision 透明文本层状态与后台协调器（仅 `pdfLayer == .none` 启用）。
    @State var visionModel = PDFVisionOverlayModel()
    @State var visionCoordinator = PDFVisionCoordinator()
    @State var visionLoadID: UUID?

    public init(
        file: DownloadedFolderFile,
        searchQuery: String? = nil,
        pageAnchor: EvidencePageAnchor? = nil,
        locateRequest: Int = 0,
        showsFileActionBar: Bool = true,
        visionAccount: AccountNamespace? = nil,
        onQuoteVisionText: ((String) -> Void)? = nil
    ) {
        self.file = file
        self.searchQuery = searchQuery
        self.pageAnchor = pageAnchor
        self.locateRequest = locateRequest
        self.showsFileActionBar = showsFileActionBar
        self.visionAccount = visionAccount
        self.onQuoteVisionText = onQuoteVisionText
    }

    var isPDF: Bool {
        file.mimeType.contains("pdf") || (file.filename as NSString).pathExtension.lowercased() == "pdf"
    }

    var isPlainText: Bool {
        let ext = (file.filename as NSString).pathExtension.lowercased()
        return file.mimeType.hasPrefix("text/plain") || ext == "txt" || ext == "md"
    }

    var isExtractable: Bool {
        !file.isDangerousInline && DocumentTextExtractor.supports(filename: file.filename)
    }

    /// 只有可定位的锚点才驱动跳转与显示定位入口。
    var activeAnchor: EvidencePageAnchor? {
        guard let pageAnchor, pageAnchor.isLocatable else { return nil }
        return pageAnchor
    }

    var effectiveLocateRequest: Int {
        locateRequest &+ localLocateToken
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            #if os(macOS)
            if showsFileActionBar, !file.isDangerousInline {
                fileActionBar
            }
            #endif
            if file.isDangerousInline {
                VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
                    Label("为防止脚本执行，已禁用该格式的内联预览（\(file.filename)）。", systemImage: "shield.slash")
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.statusYellowFg)
                }
                .padding(FachuanSpacing.md)
                .frame(maxWidth: .infinity, alignment: .leading)
                .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
            } else if isPDF {
                if let anchor = activeAnchor {
                    HStack(spacing: FachuanSpacing.xs) {
                        Image(systemName: "mappin.and.ellipse")
                            .font(FachuanType.micro)
                            .accessibilityHidden(true)
                        Text(anchor.label)
                            .font(FachuanType.micro)
                        Spacer(minLength: 0)
                        Button("定位到引用处") { localLocateToken &+= 1 }
                            .buttonStyle(.borderless)
                            .controlSize(.mini)
                    }
                    .foregroundStyle(FachuanColor.mutedForeground)
                }
                pdfLayerNotice
                visionTextLayerBadge
                if pdfLayer == .present || pdfLayer?.usesVisionTextLayer == true {
                    pdfInteractiveSearchBar
                }
                if pdfLayer == .present, !cleanedSearchSeed.isEmpty {
                    pdfSearchStatusBar
                }
                if pdfLayer?.usesVisionTextLayer == true, !cleanedSearchSeed.isEmpty {
                    VisionSearchStatusBar(
                        scannedPageCount: visionModel.scannedPageCount,
                        totalPageCount: visionModel.totalPageCount,
                        matchCount: visionModel.matchCount,
                        activeMatchIndex: visionModel.activeMatchIndex,
                        isScanning: visionModel.isSearching,
                        onPrevious: { visionModel.previousMatch() },
                        onNext: { visionModel.nextMatch() },
                        onScanRemaining: {
                            visionModel.beginBackgroundScan()
                            Task { [visionCoordinator] in await visionCoordinator.scanRemainingPages() }
                        }
                    )
                }
                VStack(spacing: FachuanSpacing.xs) {
                    NativePDFRepresentable(
                        loadID: file.loadID,
                        data: file.data,
                        searchQuery: effectiveSearchQuery,
                        pageAnchor: activeAnchor,
                        locateRequest: effectiveLocateRequest,
                        activeMatchIndex: activeMatchIndex,
                        layerStatus: pdfLayer,
                        command: command,
                        onSearchChange: { count, searching in
                            if matchCount != count { matchCount = count }
                            if isSearching != searching { isSearching = searching }
                            let clamped = PDFFindMatchNavigator.clampedIndex(activeMatchIndex, count: count)
                            if activeMatchIndex != clamped { activeMatchIndex = clamped }
                        },
                        onPageChange: { index, total in
                            if pageCount != total { pageCount = total }
                            if currentPageIndex != index { currentPageIndex = index }
                            if visionLoadID == file.loadID {
                                Task { [visionCoordinator] in await visionCoordinator.setVisiblePage(index) }
                            }
                        },
                        onScaleChange: { scale in
                            if abs(zoomScale - scale) > 0.0005 { zoomScale = scale }
                        },
                        visionOverlay: !environmentPrivacyShielded && visionLoadID == file.loadID ? visionModel : nil
                    )
                    .frame(minHeight: 320, maxHeight: .infinity)
                    .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
                    if pageCount > 0 {
                        pdfPageZoomBar
                    }
                }
                pdfOCRPanel
            } else if isPlainText {
                if let text = plainText {
                    if plainMatchCount > 0 {
                        HStack(spacing: FachuanSpacing.xs) {
                            Image(systemName: "magnifyingglass")
                                .font(FachuanType.micro)
                                .accessibilityHidden(true)
                            Text(plainMatchTruncated
                                 ? "命中 ≥\(plainMatchCount) 处（仅高亮前 \(SearchMatchScanner.defaultMaxMatches) 处）"
                                 : "命中 \(plainMatchCount) 处")
                                .font(FachuanType.micro)
                                .monospacedDigit()
                        }
                        .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    NativePlainTextPreview(
                        text: text,
                        searchQuery: searchQuery,
                        onMatchCount: { count, truncated in
                            if plainMatchCount != count { plainMatchCount = count }
                            if plainMatchTruncated != truncated { plainMatchTruncated = truncated }
                        }
                    )
                    .frame(minHeight: 240, maxHeight: .infinity)
                    .background(FachuanColor.background, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
                } else if plainTextLoaded {
                    Text("无法以 UTF-8 文本预览该文件。")
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(FachuanSpacing.md)
                } else {
                    ProgressView("正在读取文本…")
                        .frame(maxWidth: .infinity, minHeight: 160)
                }
            } else if isExtractable {
                extractablePreview
            } else if let tempURL {
                quickLookPreview(url: tempURL)
            } else {
                ProgressView("正在准备原生预览…")
                    .frame(maxWidth: .infinity, minHeight: 160)
            }
        }
        .onAppear {
            refreshPlainText()
            prepareTempFileIfNeeded()
        }
        .task(id: isPDF && environmentPrivacyShielded ? nil : file.loadID) {
            guard !isPDF || !environmentPrivacyShielded else {
                stopVisionPreview()
                return
            }
            await loadPreviewMetadata()
        }
        .onChange(of: file.loadID) { _, _ in
            #if os(macOS)
            // 旧临时目录由旧宿主 dismantle → onRetire 先 close 预览再删目录，这里只清状态
            tempURL = nil
            #else
            // iOS 的 QLPreviewController 没有 onRetire 兜底：必须在这里删旧目录，
            // 否则每次切文件都会泄漏一个 fachuan-preview-* 临时目录
            cleanupTempFile()
            #endif
            activeMatchIndex = 0
            userSearchQuery = ""
            matchCount = 0
            isSearching = false
            currentPageIndex = 0
            pageCount = 0
            zoomScale = 1
            command = nil
            showingGoToPage = false
            localLocateToken = 0
            plainMatchCount = 0
            plainMatchTruncated = false
            dragHint = nil
            refreshPlainText()
            resetExtractionState()
            prepareTempFileIfNeeded()
        }
        .onChange(of: environmentPrivacyShielded, initial: true) { _, shielded in
            visionModel.isPrivacyShielded = shielded || FachuanFilePreviewAccess.isPrivacyShielded()
        }
        .onChange(of: searchQuery) { _, _ in
            activeMatchIndex = 0
        }
        .onChange(of: userSearchQuery) { _, _ in
            activeMatchIndex = 0
        }
        .onChange(of: cleanedSearchSeed) { _, seed in
            guard visionLoadID == file.loadID else { return }
            visionModel.setQuery(seed)
            guard !seed.isEmpty else { return }
            visionModel.beginBackgroundScan()
            Task { [visionCoordinator] in await visionCoordinator.scanRemainingPages() }
        }
        .onChange(of: visionModel.activeHighlight?.id) { _, _ in
            guard visionLoadID == file.loadID, let hit = visionModel.activeHighlight else { return }
            send(.goToVisionRect(pageIndex: hit.pageIndex, normalizedRect: hit.normalizedRect))
            Task { [visionCoordinator] in await visionCoordinator.setVisiblePage(hit.pageIndex) }
        }
        .onDisappear {
            ocrTask?.cancel()
            stopVisionPreview()
            cleanupTempFile()
        }
        .sheet(isPresented: $showingGoToPage) {
            PDFGoToPageSheet(pageCount: pageCount) { index in
                send(.goToPage(index))
                return nil
            }
        }
    }

    func send(_ action: PDFViewerCommand.Action) {
        commandCounter += 1
        command = PDFViewerCommand(id: commandCounter, action: action)
    }

    func resetExtractionState() {
        stopVisionPreview()
        extractedText = nil
        extractFailure = nil
        pdfLayer = nil
        ocrText = nil
        ocrFailure = nil
        isRecognizing = false
        ocrTask?.cancel()
        ocrTask = nil
        showTextMode = true
    }

    private func stopVisionPreview() {
        guard visionLoadID != nil else { return }
        visionLoadID = nil
        visionModel.reset()
        let previous = visionCoordinator
        visionCoordinator = PDFVisionCoordinator()
        Task { await previous.cancelAll() }
    }

    /// 一次后台探测同时取得页数。扫描件的摘要也在后台计算，PDFKit 对象不跨线程。
    nonisolated static func pdfMetadata(_ data: Data, allowVision: Bool) async -> (PDFTextLayerStatus, Int, String?) {
        await Task.detached(priority: .userInitiated) { () -> (PDFTextLayerStatus, Int, String?) in
            guard let document = PDFDocument(data: data) else { return (.unreadable, 0, nil) }
            let layer = DocumentTextExtractor.pdfTextLayerStatus(of: document)
            let digest = allowVision && layer == .none && document.pageCount > 0
                ? VisionOCRPageCache.documentDigest(of: data) : nil
            return (layer, document.pageCount, digest)
        }.value
    }

    @MainActor
    func loadPreviewMetadata() async {
        if isPDF {
            let allowed = !environmentPrivacyShielded && !FachuanFilePreviewAccess.isPrivacyShielded()
            let (layer, total, digest) = await Self.pdfMetadata(file.data, allowVision: allowed)
            guard !Task.isCancelled else { return }
            pdfLayer = layer
            if let digest { await startVisionTextLayerIfNeeded(digest: digest, total: total) }
        } else if isExtractable {
            let result = await DocumentTextExtractor.extractInBackground(data: file.data, filename: file.filename)
            guard !Task.isCancelled else { return }
            switch result {
            case .text(let text):
                extractedText = text
                extractFailure = nil
            case .unsupported:
                extractFailure = "暂不支持该格式的文本抽取"
            case .encrypted:
                extractFailure = "文件已加密，无法解析文本"
            case .failed(let message):
                extractFailure = message
            }
        }
    }

    func startOCR() {
        guard !isRecognizing else { return }
        isRecognizing = true
        ocrFailure = nil
        let data = file.data
        ocrTask = Task {
            do {
                let text = try await DocumentTextExtractor.recognizePage(pdfData: data, pageIndex: 0)
                guard !Task.isCancelled else { return }
                isRecognizing = false
                if text.isEmpty {
                    ocrFailure = "未识别到文字"
                } else {
                    ocrText = text
                }
            } catch is CancellationError {
                isRecognizing = false
            } catch {
                guard !Task.isCancelled else { return }
                isRecognizing = false
                ocrFailure = "识别失败：\(error.localizedDescription)"
            }
        }
    }

    func cancelOCR() {
        ocrTask?.cancel()
        ocrTask = nil
        isRecognizing = false
    }

    func refreshPlainText() {
        plainText = isPlainText ? String(data: file.data, encoding: .utf8) : nil
        plainTextLoaded = true
    }

    func prepareTempFileIfNeeded() {
        guard !file.isDangerousInline, !isPDF, !isPlainText, tempURL == nil else { return }
        let safeName = (file.filename as NSString).lastPathComponent
        var createdDir: URL?
        do {
            let dir = try PreviewTempDirectory.makeDirectory()
            createdDir = dir
            let target = dir.appendingPathComponent(safeName.isEmpty ? "preview.bin" : safeName)
            #if os(iOS)
            try file.data.write(to: target, options: [.atomic, .completeFileProtection])
            #else
            try file.data.write(to: target, options: [.atomic])
            #endif
            tempURL = target
        } catch {
            if let createdDir { try? FileManager.default.removeItem(at: createdDir) }
            tempURL = nil
        }
    }

    func cleanupTempFile() {
        guard let tempURL else { return }
        PreviewTempDirectory.remove(containing: tempURL)
        self.tempURL = nil
    }

    #if os(macOS)
    /// 原件标题条：文件名 + 「拖出」（NSFilePromiseProvider，沙盒安全）+「保存副本…」兜底。
    /// 「保存副本…」同时是拖出失败/目标应用不接受 promise 时的手动回退。
    var fileActionBar: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(spacing: FachuanSpacing.xs) {
                Text(file.filename)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
                    .truncationMode(.middle)
                Spacer(minLength: 0)
                FilePromiseDragHandle(file: file) { operation in
                    dragHint = operation.isEmpty
                        ? "拖出未完成；目标应用若不接受拖拽，请改用「保存副本…」。"
                        : nil
                }
                Button("保存副本…") { saveCopy() }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
            }
            if let dragHint {
                Text(dragHint)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.statusYellowFg)
            }
        }
    }

    func saveCopy() {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = file.filename
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            try? file.data.write(to: url, options: [.atomic])
        }
    }
    #endif
}
