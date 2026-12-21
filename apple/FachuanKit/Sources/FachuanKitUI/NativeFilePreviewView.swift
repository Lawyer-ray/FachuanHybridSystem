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

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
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
                NativePDFRepresentable(
                    loadID: file.loadID,
                    data: file.data,
                    searchQuery: searchQuery,
                    activeMatchIndex: activeMatchIndex,
                    onMatchCount: { count in
                        if matchCount != count { matchCount = count }
                    }
                )
                .frame(minHeight: 320, maxHeight: .infinity)
                .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
                .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
            } else if isPlainText, let text = String(data: file.data, encoding: .utf8) {
                ScrollView {
                    Text(text)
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
                    NativeQuickLookView(url: tempURL)
                        .frame(minHeight: 320, maxHeight: .infinity)
                        .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
                        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
                    #else
                    NativeQuickLookView(url: tempURL)
                        .frame(minHeight: 320, maxHeight: .infinity)
                    #endif
                }
            } else {
                ProgressView("正在准备原生预览…")
                    .frame(maxWidth: .infinity, minHeight: 160)
            }
        }
        .onAppear { prepareTempFileIfNeeded() }
        .onChange(of: file.loadID) { _, _ in
            cleanupTempFile()
            activeMatchIndex = 0
            matchCount = 0
            prepareTempFileIfNeeded()
        }
        .onDisappear { cleanupTempFile() }
    }

    private func prepareTempFileIfNeeded() {
        guard !file.isDangerousInline, !isPDF, !isPlainText, tempURL == nil else { return }
        let safeName = (file.filename as NSString).lastPathComponent
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-preview-\(UUID().uuidString)", isDirectory: true)
        let target = dir.appendingPathComponent(safeName.isEmpty ? "preview.bin" : safeName)
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            #if os(iOS)
            try file.data.write(to: target, options: [.atomic, .completeFileProtection])
            #else
            try file.data.write(to: target, options: [.atomic])
            #endif
            tempURL = target
        } catch {
            tempURL = nil
        }
    }

    private func cleanupTempFile() {
        guard let tempURL else { return }
        let dir = tempURL.deletingLastPathComponent()
        try? FileManager.default.removeItem(at: dir)
        self.tempURL = nil
    }

    #if os(macOS)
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

// MARK: - PDFKit 封装

@MainActor
private struct NativePDFRepresentable {
    let loadID: UUID
    let data: Data
    let searchQuery: String?
    let activeMatchIndex: Int
    let onMatchCount: @MainActor (Int) -> Void

    @MainActor
    final class Coordinator {
        var lastLoadID: UUID?
        var lastQuery = ""
        var selections: [PDFSelection] = []
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func configure(_ pdfView: PDFView, coordinator: Coordinator) {
        if coordinator.lastLoadID != loadID || pdfView.document == nil {
            coordinator.lastLoadID = loadID
            pdfView.document = PDFDocument(data: data)
            coordinator.lastQuery = ""
            coordinator.selections = []
        }
        let cleaned = searchQuery?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .split(whereSeparator: { $0.isWhitespace })
            .prefix(8)
            .joined(separator: " ") ?? ""
        if cleaned != coordinator.lastQuery {
            coordinator.lastQuery = cleaned
            let callback = onMatchCount
            if !cleaned.isEmpty, let doc = pdfView.document {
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
extension NativePDFRepresentable: NSViewRepresentable {
    func makeNSView(context: Context) -> PDFView {
        let view = PDFView()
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

private struct NativeQuickLookView: NSViewRepresentable {
    let url: URL

    func makeNSView(context: Context) -> QLPreviewView {
        let view = QLPreviewView(frame: .zero, style: .normal) ?? QLPreviewView()
        view.previewItem = url as NSURL
        return view
    }

    func updateNSView(_ nsView: QLPreviewView, context: Context) {
        if (nsView.previewItem as? URL) != url {
            nsView.previewItem = url as NSURL
        }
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
