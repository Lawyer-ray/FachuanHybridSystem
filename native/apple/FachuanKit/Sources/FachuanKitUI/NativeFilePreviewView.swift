// 原生原件预览：PDF 走 PDFKit（支持节选词查找高亮，不拿解析段号当物理页码）；
// 其他安全文档（docx/图片/txt）走 Quick Look（macOS 内嵌 QLPreviewView，iOS 调 QLPreviewController）。
// 临时文件按预览会话隔离，退出或关闭视图即删除；拒绝内联渲染 HTML/SVG。
import Foundation
import SwiftUI
import PDFKit
import FachuanKit

#if os(macOS)
import AppKit
import QuickLookUI
#elseif os(iOS)
import UIKit
import QuickLook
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

    @State private var tempURL: URL?
    @State private var activeMatchIndex = 0
    @State private var matchCount = 0
    @State private var plainText: String?
    @State private var plainTextLoaded = false
    @State private var plainMatchCount = 0
    @State private var plainMatchTruncated = false
    @State private var extractedText: String?
    @State private var extractFailure: String?
    @State private var pdfLayer: PDFTextLayerStatus?
    @State private var showTextMode = true
    @State private var ocrText: String?
    @State private var ocrFailure: String?
    @State private var isRecognizing = false
    @State private var ocrTask: Task<Void, Never>?
    @State private var dragHint: String?
    @State private var isSearching = false
    @State private var currentPageIndex = 0
    @State private var pageCount = 0
    @State private var zoomScale: CGFloat = 1
    @State private var command: PDFViewerCommand?
    @State private var commandCounter = 0
    @State private var showingGoToPage = false
    @State private var localLocateToken = 0

    public init(
        file: DownloadedFolderFile,
        searchQuery: String? = nil,
        pageAnchor: EvidencePageAnchor? = nil,
        locateRequest: Int = 0,
        showsFileActionBar: Bool = true
    ) {
        self.file = file
        self.searchQuery = searchQuery
        self.pageAnchor = pageAnchor
        self.locateRequest = locateRequest
        self.showsFileActionBar = showsFileActionBar
    }

    private var isPDF: Bool {
        file.mimeType.contains("pdf") || (file.filename as NSString).pathExtension.lowercased() == "pdf"
    }

    private var isPlainText: Bool {
        let ext = (file.filename as NSString).pathExtension.lowercased()
        return file.mimeType.hasPrefix("text/plain") || ext == "txt" || ext == "md"
    }

    private var isExtractable: Bool {
        !file.isDangerousInline && DocumentTextExtractor.supports(filename: file.filename)
    }

    /// 只有可定位的锚点才驱动跳转与显示定位入口。
    private var activeAnchor: EvidencePageAnchor? {
        guard let pageAnchor, pageAnchor.isLocatable else { return nil }
        return pageAnchor
    }

    private var effectiveLocateRequest: Int {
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
                if pdfLayer == .present, !cleanedSearchSeed.isEmpty {
                    pdfSearchStatusBar
                }
                VStack(spacing: FachuanSpacing.xs) {
                    NativePDFRepresentable(
                        loadID: file.loadID,
                        data: file.data,
                        searchQuery: searchQuery,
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
                        },
                        onScaleChange: { scale in
                            if abs(zoomScale - scale) > 0.0005 { zoomScale = scale }
                        }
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
        .task(id: file.loadID) { await loadPreviewMetadata() }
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
        .onChange(of: searchQuery) { _, _ in
            activeMatchIndex = 0
        }
        .onDisappear {
            ocrTask?.cancel()
            cleanupTempFile()
        }
        .sheet(isPresented: $showingGoToPage) {
            PDFGoToPageSheet(pageCount: pageCount) { index in
                send(.goToPage(index))
                return nil
            }
        }
    }

    // MARK: - 文本抽取 / PDF 文本层 / OCR

    private var searchSeed: String {
        String(
            searchQuery?
                .trimmingCharacters(in: .whitespacesAndNewlines)
                .split(whereSeparator: { $0.isWhitespace })
                .prefix(8)
                .joined(separator: " ")
                .prefix(48) ?? ""
        )
    }

    private var cleanedSearchSeed: String {
        let normalized = searchQuery?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let raw = normalized.isEmpty ? (activeAnchor?.excerptText ?? "") : normalized
        return PDFSearchSeed.cleaned(raw)
    }

    private var zoomRange: PDFZoomRange { .preview }

    private var pdfSearchStatusBar: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "magnifyingglass")
                .font(FachuanType.micro)
                .accessibilityHidden(true)
            if isSearching {
                ProgressView()
                    .controlSize(.mini)
                Text(matchCount > 0 ? "正在查找… \(activeMatchIndex + 1)/\(matchCount)" : "正在查找…")
                    .font(FachuanType.micro)
                    .monospacedDigit()
            } else if matchCount > 0 {
                Text("节选命中 \(activeMatchIndex + 1)/\(matchCount)")
                    .font(FachuanType.micro)
                    .monospacedDigit()
            } else {
                Text("未找到节选关键词")
                    .font(FachuanType.micro)
            }
            Spacer(minLength: 0)
            if matchCount > 0 {
                Button("上一处") {
                    activeMatchIndex = PDFFindMatchNavigator.previousIndex(from: activeMatchIndex, count: matchCount)
                }
                .buttonStyle(.borderless)
                Button("下一处") {
                    activeMatchIndex = PDFFindMatchNavigator.nextIndex(from: activeMatchIndex, count: matchCount)
                }
                .buttonStyle(.borderless)
            }
        }
        .font(FachuanType.micro)
        .foregroundStyle(FachuanColor.mutedForeground)
    }

    private var pdfPageZoomBar: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Button { send(.previousPage) } label: {
                Image(systemName: "chevron.left")
                    .accessibilityHidden(true)
            }
            .buttonStyle(.borderless)
            .disabled(currentPageIndex <= 0)
            .accessibilityLabel("上一页")
            .pdfPreviewHelp("上一页")

            Button { showingGoToPage = true } label: {
                Text("第 \(currentPageIndex + 1) / \(pageCount) 页")
                    .font(FachuanType.micro)
                    .monospacedDigit()
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("第 \(currentPageIndex + 1) 页，共 \(pageCount) 页，点击跳页")
            .pdfPreviewHelp("点击跳页")

            Button { send(.nextPage) } label: {
                Image(systemName: "chevron.right")
                    .accessibilityHidden(true)
            }
            .buttonStyle(.borderless)
            .disabled(currentPageIndex >= pageCount - 1)
            .accessibilityLabel("下一页")
            .pdfPreviewHelp("下一页")

            Spacer(minLength: 0)

            Button { send(.zoomOut) } label: {
                Image(systemName: "minus.magnifyingglass")
                    .accessibilityHidden(true)
            }
            .buttonStyle(.borderless)
            .disabled(!zoomRange.canStepOut(from: zoomScale))
            .accessibilityLabel("缩小")
            .pdfPreviewHelp("缩小")

            Text(zoomRange.percentText(for: zoomScale))
                .font(FachuanType.micro)
                .monospacedDigit()
                .frame(minWidth: 34, alignment: .center)

            Button { send(.zoomIn) } label: {
                Image(systemName: "plus.magnifyingglass")
                    .accessibilityHidden(true)
            }
            .buttonStyle(.borderless)
            .disabled(!zoomRange.canStepIn(from: zoomScale))
            .accessibilityLabel("放大")
            .pdfPreviewHelp("放大")

            Button("适合宽度") { send(.fitWidth) }
                .buttonStyle(.borderless)
                .accessibilityLabel("适合宽度")
                .pdfPreviewHelp("适合宽度")

            Button("100%") { send(.actualSize) }
                .buttonStyle(.borderless)
                .accessibilityLabel("实际大小")
                .pdfPreviewHelp("实际大小")
        }
        .font(FachuanType.micro)
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, FachuanSpacing.xs)
    }

    private func send(_ action: PDFViewerCommand.Action) {
        commandCounter += 1
        command = PDFViewerCommand(id: commandCounter, action: action)
    }

    private var extractedMatchCount: Int {
        guard let extractedText else { return 0 }
        return DocumentTextExtractor.matchRanges(of: searchSeed, in: extractedText).count
    }

    private var highlightedExtractedText: AttributedString {
        guard let extractedText else { return AttributedString() }
        var attributed = AttributedString(extractedText)
        for range in DocumentTextExtractor.matchRanges(of: searchSeed, in: extractedText) {
            guard let lower = AttributedString.Index(range.lowerBound, within: attributed),
                  let upper = AttributedString.Index(range.upperBound, within: attributed) else { continue }
            attributed[lower..<upper].backgroundColor = FachuanColor.statusYellowBg
        }
        return attributed
    }

    private func noticeBanner(_ message: String, systemImage: String) -> some View {
        Label(message, systemImage: systemImage)
            .font(FachuanType.small)
            .foregroundStyle(FachuanColor.statusYellowFg)
            .padding(FachuanSpacing.sm)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
    }

    @ViewBuilder
    private var pdfLayerNotice: some View {
        if let pdfLayer {
            switch pdfLayer {
            case .none:
                noticeBanner("该 PDF 无文本层（扫描件），无法按文本检索。", systemImage: "text.viewfinder")
            case .locked:
                noticeBanner("该 PDF 已加密，无法检索或识别文字。", systemImage: "lock")
            case .unreadable:
                noticeBanner("该 PDF 无法打开（可能已损坏）。", systemImage: "exclamationmark.triangle")
            case .present:
                EmptyView()
            }
        }
    }

    @ViewBuilder
    private var pdfOCRPanel: some View {
        if pdfLayer == PDFTextLayerStatus.none {
            if let ocrText {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    HStack(spacing: FachuanSpacing.xs) {
                        Text("OCR 结果（仅供参考，不作为引用依据）")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                        Spacer(minLength: 0)
                        Button("清除") {
                            self.ocrText = nil
                            ocrFailure = nil
                        }
                        .buttonStyle(.borderless)
                    }
                    ScrollView {
                        Text(ocrText)
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.foreground)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(FachuanSpacing.sm)
                    }
                    .frame(maxHeight: 180)
                    .background(FachuanColor.background, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
                }
            } else if isRecognizing {
                HStack(spacing: FachuanSpacing.xs) {
                    ProgressView().controlSize(.mini)
                    Text("正在本机识别第 1 页文字…")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    Spacer(minLength: 0)
                    Button("取消") { cancelOCR() }
                        .buttonStyle(.borderless)
                }
            } else {
                HStack(spacing: FachuanSpacing.xs) {
                    Button {
                        startOCR()
                    } label: {
                        Label("识别第 1 页文字（本地）", systemImage: "text.viewfinder")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                    if let ocrFailure {
                        Text(ocrFailure)
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.statusYellowFg)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private var extractablePreview: some View {
        if extractedText != nil {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                HStack(spacing: FachuanSpacing.xs) {
                    Text(showTextMode ? "文本预览（仅供检索，版式以版式预览为准）" : file.filename)
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Picker("预览方式", selection: $showTextMode) {
                        Text("文本").tag(true)
                        Text("版式").tag(false)
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                    .controlSize(.mini)
                    .frame(width: 110)
                }
                if showTextMode {
                    if extractedMatchCount > 0 {
                        Text("节选命中 \(extractedMatchCount) 处")
                            .font(FachuanType.micro)
                            .monospacedDigit()
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    ScrollView {
                        Text(highlightedExtractedText)
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.foreground)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(FachuanSpacing.sm)
                    }
                    .frame(minHeight: 240, maxHeight: .infinity)
                    .background(FachuanColor.background, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
                } else if let tempURL {
                    quickLookPreview(url: tempURL)
                } else {
                    ProgressView("正在准备版式预览…")
                        .frame(maxWidth: .infinity, minHeight: 160)
                }
            }
        } else if let extractFailure {
            noticeBanner("文本抽取失败：\(extractFailure)；已回落到版式预览。", systemImage: "exclamationmark.triangle")
            if let tempURL {
                quickLookPreview(url: tempURL)
            } else {
                ProgressView("正在准备原生预览…")
                    .frame(maxWidth: .infinity, minHeight: 160)
            }
        } else {
            ProgressView("正在抽取文档文本…")
                .frame(maxWidth: .infinity, minHeight: 160)
        }
    }

    @ViewBuilder
    private func quickLookPreview(url tempURL: URL) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            #if os(macOS)
            if showsFileActionBar {
                HStack {
                    Text(file.filename)
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Button("保存副本…") { saveCopy() }
                        .buttonStyle(.bordered)
                        .controlSize(.mini)
                }
            }
            NativeQuickLookView(
                url: tempURL,
                onRetire: { url in PreviewTempDirectory.remove(containing: url) }
            )
            .id(file.loadID)   // 换文件必须重建宿主：QLPreviewView.close() 之后不可复用
            .frame(minHeight: 320, maxHeight: .infinity)
            .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
            .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
            #else
            NativeQuickLookView(url: tempURL)
                .frame(minHeight: 320, maxHeight: .infinity)
            #endif
        }
    }

    private func resetExtractionState() {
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

    @MainActor
    private func loadPreviewMetadata() async {
        if isPDF {
            let layer = await DocumentTextExtractor.pdfTextLayerStatus(pdfData: file.data)
            guard !Task.isCancelled, layer != pdfLayer else { return }
            pdfLayer = layer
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

    private func startOCR() {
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

    private func cancelOCR() {
        ocrTask?.cancel()
        ocrTask = nil
        isRecognizing = false
    }

    private func refreshPlainText() {
        plainText = isPlainText ? String(data: file.data, encoding: .utf8) : nil
        plainTextLoaded = true
    }

    private func prepareTempFileIfNeeded() {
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

    private func cleanupTempFile() {
        guard let tempURL else { return }
        PreviewTempDirectory.remove(containing: tempURL)
        self.tempURL = nil
    }

    #if os(macOS)
    /// 原件标题条：文件名 + 「拖出」（NSFilePromiseProvider，沙盒安全）+「保存副本…」兜底。
    /// 「保存副本…」同时是拖出失败/目标应用不接受 promise 时的手动回退。
    private var fileActionBar: some View {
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

    private func saveCopy() {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = file.filename
        panel.canCreateDirectories = true
        if panel.runModal() == .OK, let url = panel.url {
            try? file.data.write(to: url, options: [.atomic])
        }
    }
    #endif
}

// 预览临时目录：只认 `fachuan-preview-` 前缀，避免误删同目录下其它内容。
enum PreviewTempDirectory {
    static let prefix = "fachuan-preview-"

    static func makeDirectory() throws -> URL {
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("\(prefix)\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true,
                                                attributes: [.posixPermissions: 0o700])
        return dir
    }

    @discardableResult
    static func remove(containing fileURL: URL) -> Bool {
        let dir = fileURL.deletingLastPathComponent()
        guard dir.lastPathComponent.hasPrefix(prefix) else { return false }
        return (try? FileManager.default.removeItem(at: dir)) != nil
    }
}

#if os(macOS)
private final class PlainTextNSTextView: NSTextView {
    init() {
        let storage = NSTextStorage()
        let layoutManager = SearchHighlightLayoutManager()
        storage.addLayoutManager(layoutManager)
        let container = NSTextContainer(size: NSSize(width: 0, height: CGFloat.greatestFiniteMagnitude))
        container.widthTracksTextView = true
        layoutManager.addTextContainer(container)
        super.init(frame: .zero, textContainer: container)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }
}

/// 只读纯文本/Markdown 预览：原生 NSTextView + `NSLayoutManager` 临时属性搜索高亮（上限 1000）。
private struct NativePlainTextPreview: NSViewRepresentable {
    let text: String
    let searchQuery: String?
    let onMatchCount: (Int, Bool) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> NSScrollView {
        let scrollView = NSScrollView()
        scrollView.hasVerticalScroller = true
        scrollView.autohidesScrollers = true
        scrollView.drawsBackground = false
        scrollView.borderType = .noBorder

        let tv = PlainTextNSTextView()
        tv.isEditable = false
        tv.isSelectable = true
        tv.drawsBackground = false
        tv.textContainerInset = NSSize(width: 10, height: 10)
        tv.isVerticallyResizable = true
        tv.isHorizontallyResizable = false
        tv.autoresizingMask = [.width]
        tv.minSize = NSSize(width: 0, height: 0)
        tv.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: CGFloat.greatestFiniteMagnitude)
        tv.textContainer?.widthTracksTextView = true
        tv.textContainer?.containerSize = NSSize(width: 0, height: CGFloat.greatestFiniteMagnitude)
        tv.font = NSFont.systemFont(ofSize: 12.5)
        tv.textColor = NSColor(FachuanColor.foreground)
        tv.string = text
        scrollView.documentView = tv
        context.coordinator.textView = tv
        context.coordinator.applyHighlightIfNeeded(force: true)
        return scrollView
    }

    func updateNSView(_ scrollView: NSScrollView, context: Context) {
        context.coordinator.parent = self
        guard let tv = context.coordinator.textView else { return }
        if tv.string != text {
            tv.string = text
            context.coordinator.applyHighlightIfNeeded(force: true)
        } else {
            context.coordinator.applyHighlightIfNeeded(force: false)
        }
    }

    @MainActor
    final class Coordinator {
        var parent: NativePlainTextPreview
        weak var textView: PlainTextNSTextView?
        private var lastQuery: String?
        private var lastTextLength = -1
        private var lastReportedCount = -1
        private var lastReportedTruncated = false

        init(_ parent: NativePlainTextPreview) { self.parent = parent }

        func applyHighlightIfNeeded(force: Bool) {
            guard let tv = textView else { return }
            let query = (parent.searchQuery ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let length = tv.textStorage?.length ?? 0
            guard force || query != lastQuery || length != lastTextLength else { return }
            lastQuery = query
            lastTextLength = length
            let result = query.isEmpty
                ? SearchMatchResult(ranges: [], isTruncated: false)
                : SearchMatchScanner.matches(in: parent.text, query: query, limit: SearchMatchScanner.defaultMaxMatches)
            SearchHighlightRenderer.apply(ranges: result.ranges, to: tv)
            let count = result.ranges.count
            let truncated = result.isTruncated
            if lastReportedCount != count || lastReportedTruncated != truncated {
                lastReportedCount = count
                lastReportedTruncated = truncated
                let callback = parent.onMatchCount
                Task { @MainActor in callback(count, truncated) }
            }
        }
    }
}
#else
private struct NativePlainTextPreview: View {
    let text: String
    let searchQuery: String?
    let onMatchCount: (Int, Bool) -> Void

    var body: some View {
        ScrollView {
            Text(text)
                .font(FachuanType.small)
                .foregroundStyle(FachuanColor.foreground)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(FachuanSpacing.sm)
        }
    }
}
#endif

// MARK: - PDFKit 封装

private struct PDFViewerCommand: Equatable {
    enum Action: Equatable {
        case previousPage
        case nextPage
        case goToPage(Int)
        case zoomIn
        case zoomOut
        case fitWidth
        case actualSize
    }

    let id: Int
    let action: Action
}

private struct PDFMatchBatch: @unchecked Sendable {
    let generation: Int
    let selections: [PDFSelection]
}

/// PDFKit 在后台查找线程回调；用锁缓冲 + 代际号合并到主线程，阻止旧查询的迟到批次。
private final class PDFFindDelegate: NSObject, PDFDocumentDelegate, @unchecked Sendable {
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

    // Called on PDFKit's background find thread. The instance is reused across
    // callbacks, so copy it to keep the match around.
    func didMatchString(_ instance: PDFSelection) {
        guard let copy = instance.copy() as? PDFSelection else { return }
        lock.lock()
        // 代际号随命中到达时打标：flush 发生在主线程，可能晚于下一次 newSession；
        // 若在 flush 时才读 generation，旧搜索的命中会被误标成新代际。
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
        // Capture the generation at callback time: cancelFindString() reports
        // end synchronously, before a newer session has been started.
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
        // 按命中到达时打标的代际分桶；旧代际批次由 Coordinator 的 batch.generation == generation 丢弃。
        let grouped = Dictionary(grouping: pending, by: { $0.generation })
        for gen in grouped.keys.sorted() {
            guard let items = grouped[gen], !items.isEmpty else { continue }
            onBatch?(PDFMatchBatch(generation: gen, selections: items.map(\.selection)))
        }
    }
}

@MainActor
private struct NativePDFRepresentable {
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
            // Cancel before bumping the generation: cancelFindString() reports
            // end synchronously, and that end must belong to the old generation.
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
            case .previousPage, .nextPage, .goToPage:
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
        // 只有确认有文本层（.present）才启动查找，避免对扫描件做无效全文扫描。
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
        coordinator.reportPageIfNeeded(pdfView)
        coordinator.reportScaleIfNeeded(pdfView)
    }
}

#if os(macOS)
/// PDFView 不会在系统外观切换时自行重设 backgroundColor；用子类在外观变化时重新解析动态 token。
private final class FachuanPDFView: PDFView {
    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        backgroundColor = NSColor(FachuanColor.muted)
        needsDisplay = true
    }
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

/// Quick Look 退休状态机：保证 close 恰好一次、退休后同 URL 的迟到 update 被忽略。
struct QuickLookRetirementState: Equatable {
    private(set) var isRetired = false

    mutating func claimRetire() -> Bool {
        guard !isRetired else { return false }
        isRetired = true
        return true
    }

    mutating func shouldSync(currentURL: URL, nextURL: URL) -> Bool {
        if isRetired && nextURL == currentURL { return false }
        if nextURL != currentURL { isRetired = false }
        return true
    }
}

/// 宿主 NSView：唯一持有 `QLPreviewView`，统一收敛三条关闭路径（dismantle / 离开窗口 / 窗口关闭），
/// 并保证「先 close 再 onRetire 删临时目录」、目录至多删一次。
@MainActor
final class QuickLookHostView: NSView {
    private var preview: QLPreviewView?
    private var currentURL: URL
    private let onRetire: @MainActor (URL) -> Void
    private var state = QuickLookRetirementState()
    private var isRetiring = false
    private var isDismantled = false
    private weak var observedWindow: NSWindow?

    init(url: URL, onRetire: @escaping @MainActor (URL) -> Void) {
        self.currentURL = url
        self.onRetire = onRetire
        super.init(frame: .zero)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        if let window, observedWindow !== window {
            removeWillCloseObserver()
            observedWindow = window
            NotificationCenter.default.addObserver(
                self, selector: #selector(handleWindowWillClose(_:)),
                name: NSWindow.willCloseNotification, object: window
            )
        }
        syncPreview()
    }

    override func viewWillMove(toWindow newWindow: NSWindow?) {
        // 离开窗口只关闭预览、不删目录：窗口重新挂载时同一临时文件仍可重建预览。
        if window != nil, newWindow == nil { retirePreview() }
        super.viewWillMove(toWindow: newWindow)
    }

    func update(url: URL) {
        guard state.shouldSync(currentURL: currentURL, nextURL: url) else { return }
        currentURL = url
        syncPreview()
    }

    func dismantle() {
        guard !isDismantled else { return }
        isDismantled = true
        retireAndReleaseURL()
        removeWillCloseObserver()
        removeFromSuperview()
    }

    private func syncPreview() {
        // 未上屏不创建：对未进过窗口的 QLPreviewView 调 close() 会触发系统断言（_QLCrash）。
        guard !isDismantled, !isRetiring, !state.isRetired, window != nil else { return }
        if let preview {
            if preview.previewItem?.previewItemURL != currentURL {
                preview.previewItem = currentURL as NSURL
            }
            return
        }
        guard let view = QLPreviewView(frame: bounds, style: .normal) else { return }
        view.autostarts = true
        // 关闭权收归宿主：默认 true 会在关窗时隐式 close，再显式 close 二次关闭触发 _QLCrash。
        view.shouldCloseWithWindow = false
        view.autoresizingMask = [.width, .height]
        addSubview(view)
        view.previewItem = currentURL as NSURL
        preview = view
    }

    private func retirePreview() {
        guard !isRetiring, let view = preview else { return }
        isRetiring = true
        defer { isRetiring = false }
        preview = nil                       // 先摘槽位：close()/removeFromSuperview() 可能同步重入
        view.previewItem = nil
        view.close()
        view.removeFromSuperview()
    }

    private func retireAndReleaseURL() {
        retirePreview()
        if state.claimRetire() { onRetire(currentURL) }   // 先 close 再删临时目录，至多一次
    }

    private func removeWillCloseObserver() {
        NotificationCenter.default.removeObserver(self, name: NSWindow.willCloseNotification, object: nil)
        observedWindow = nil
    }

    @objc private func handleWindowWillClose(_ note: Notification) {
        guard self.window == nil || self.window === self.observedWindow else { return }
        retireAndReleaseURL()
        removeWillCloseObserver()
    }
}

private struct NativeQuickLookView: NSViewRepresentable {
    let url: URL
    let onRetire: @MainActor (URL) -> Void

    func makeNSView(context: Context) -> QuickLookHostView {
        QuickLookHostView(url: url, onRetire: onRetire)
    }

    func updateNSView(_ nsView: QuickLookHostView, context: Context) {
        nsView.update(url: url)
    }

    static func dismantleNSView(_ nsView: QuickLookHostView, coordinator: ()) {
        nsView.dismantle()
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

private struct NativeQuickLookView: UIViewControllerRepresentable {
    let url: URL

    final class Coordinator: NSObject, QLPreviewControllerDataSource {
        var url: URL
        init(url: URL) { self.url = url }
        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem {
            url as NSURL
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(url: url) }

    func makeUIViewController(context: Context) -> QLPreviewController {
        let controller = QLPreviewController()
        controller.dataSource = context.coordinator
        return controller
    }

    func updateUIViewController(_ uiViewController: QLPreviewController, context: Context) {
        context.coordinator.url = url
        uiViewController.reloadData()
    }
}
#endif


// MARK: - 跳页输入

private struct PDFGoToPageSheet: View {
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

private extension View {
    @ViewBuilder
    func pdfPreviewHelp(_ text: String) -> some View {
        #if os(macOS)
        self.help(text)
        #else
        self
        #endif
    }
}
