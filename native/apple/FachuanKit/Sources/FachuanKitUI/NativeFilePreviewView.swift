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

    public init(file: DownloadedFolderFile, searchQuery: String? = nil) {
        self.file = file
        self.searchQuery = searchQuery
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

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            #if os(macOS)
            if !file.isDangerousInline {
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
                if matchCount > 0 {
                    HStack(spacing: FachuanSpacing.xs) {
                        Image(systemName: "magnifyingglass")
                            .font(FachuanType.micro)
                            .accessibilityHidden(true)
                        Text("节选命中 \(activeMatchIndex + 1)/\(matchCount)")
                            .font(FachuanType.micro)
                            .monospacedDigit()
                        Spacer(minLength: 0)
                        Button("上一处") { activeMatchIndex = max(0, activeMatchIndex - 1) }
                            .buttonStyle(.borderless)
                            .disabled(activeMatchIndex <= 0)
                        Button("下一处") { activeMatchIndex = min(matchCount - 1, activeMatchIndex + 1) }
                            .buttonStyle(.borderless)
                            .disabled(activeMatchIndex >= matchCount - 1)
                    }
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                }
                pdfLayerNotice
                NativePDFRepresentable(
                    loadID: file.loadID,
                    data: file.data,
                    searchQuery: searchQuery,
                    activeMatchIndex: activeMatchIndex,
                    layerStatus: pdfLayer,
                    onMatchCount: { count in
                        if matchCount != count { matchCount = count }
                    }
                )
                .frame(minHeight: 320, maxHeight: .infinity)
                .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
                .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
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
            plainMatchCount = 0
            plainMatchTruncated = false
            dragHint = nil
            refreshPlainText()
            resetExtractionState()
            prepareTempFileIfNeeded()
        }
        .onDisappear {
            ocrTask?.cancel()
            cleanupTempFile()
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
                if matchCount == 0, !searchSeed.isEmpty {
                    Text("未找到节选关键词（可放宽关键词）")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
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

@MainActor
private struct NativePDFRepresentable {
    let loadID: UUID
    let data: Data
    let searchQuery: String?
    let activeMatchIndex: Int
    let layerStatus: PDFTextLayerStatus?
    let onMatchCount: @MainActor (Int) -> Void

    @MainActor
    final class Coordinator {
        var lastLoadID: UUID?
        var lastQuery = ""
        var lastSearchEnabled = false
        var selections: [PDFSelection] = []
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func configure(_ pdfView: PDFView, coordinator: Coordinator) {
        if coordinator.lastLoadID != loadID || pdfView.document == nil {
            coordinator.lastLoadID = loadID
            pdfView.document = PDFDocument(data: data)
            coordinator.lastQuery = ""
            coordinator.lastSearchEnabled = false
            coordinator.selections = []
        }
        let cleaned = searchQuery?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .split(whereSeparator: { $0.isWhitespace })
            .prefix(8)
            .joined(separator: " ") ?? ""
        // 只有确认有文本层（.present）才调 findString，避免对扫描件做无效全文扫描。
        let canSearch = layerStatus == .present
        if cleaned != coordinator.lastQuery || canSearch != coordinator.lastSearchEnabled {
            coordinator.lastQuery = cleaned
            coordinator.lastSearchEnabled = canSearch
            let callback = onMatchCount
            if canSearch, !cleaned.isEmpty, let doc = pdfView.document {
                let seed = String(cleaned.prefix(48))
                let hits = doc.findString(seed, withOptions: [.caseInsensitive])
                coordinator.selections = hits
                pdfView.highlightedSelections = hits
                let count = hits.count
                Task { @MainActor in callback(count) }
            } else {
                coordinator.selections = []
                pdfView.highlightedSelections = nil
                Task { @MainActor in callback(0) }
            }
        }
        if coordinator.selections.indices.contains(activeMatchIndex) {
            let selection = coordinator.selections[activeMatchIndex]
            pdfView.setCurrentSelection(selection, animate: true)
            pdfView.go(to: selection)
        }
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
        view.displayMode = .singlePageContinuous
        view.displaysPageBreaks = true
        view.backgroundColor = NSColor(FachuanColor.muted)
        configure(view, coordinator: context.coordinator)
        return view
    }

    func updateNSView(_ nsView: PDFView, context: Context) {
        configure(nsView, coordinator: context.coordinator)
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
        view.displayMode = .singlePageContinuous
        view.displaysPageBreaks = true
        configure(view, coordinator: context.coordinator)
        return view
    }

    func updateUIView(_ uiView: PDFView, context: Context) {
        configure(uiView, coordinator: context.coordinator)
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
