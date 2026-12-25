// 预览临时目录管理与纯文本/Markdown 只读 NSTextView 预览。
import Foundation
import SwiftUI
#if os(macOS)
import AppKit
#endif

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
final class PlainTextNSTextView: NSTextView {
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
struct NativePlainTextPreview: NSViewRepresentable {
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
struct NativePlainTextPreview: View {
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
