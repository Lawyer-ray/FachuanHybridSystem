// MAC-07/FIX-5：TextKit 2 容器内 `⌘F` 查找高亮（只写 NSTextLayoutManager 渲染属性，不改 textStorage）。
//
// 背景：MarkdownContentView 的散文块在 streaming/非 streaming 下统一走 `UnifiedTextKit2MarkdownView`，
// 原 `SelectableMarkdownView` 的 `searchQuery` 黄色高亮随之失效。这里复用 `SearchMatchScanner`
// 在 TextKit 2 的 `NSTextLayoutManager.addRenderingAttribute(.backgroundColor, ...)` 上叠加命中词，
// 不触碰 `textStorage`（保持流式 0pt 高度不变式与选区稳定）。
import Foundation
import FachuanKit

#if os(macOS)
import AppKit

@MainActor
enum UnifiedTextKit2SearchHighlight {
    static let highlightColor = NSColor.systemYellow.withAlphaComponent(0.35)

    /// 记录上一次应用的查询词，避免每帧重复扫描（流式追加时长度变化由调用方判断）。
    struct State: Equatable {
        var query: String = ""
        var highlightedLength: Int = -1
    }

    private static let tag = "fachuan.search.highlight"

    /// 应用（或清除）查找高亮。`force` 为 true 时即便查询未变也重新扫描（正文变更后）。
    @discardableResult
    static func apply(query: String?, to textView: NSTextView, state: inout State, force: Bool = false) -> Bool {
        let needle = (query ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        // 从未高亮或已经清空时，流式追加也不必让整篇文档的渲染属性失效。
        if needle.isEmpty && state.query.isEmpty { return false }
        guard let layoutManager = textView.textLayoutManager else { return false }
        let length = textView.textStorage?.length ?? 0
        if needle.isEmpty {
            clear(layoutManager: layoutManager, length: length)
            state = State()
            return true
        }
        guard force || needle != state.query || length != state.highlightedLength else { return false }
        clear(layoutManager: layoutManager, length: length)
        let text = textView.string
        let matches = SearchMatchScanner.matches(in: text, query: needle)
        guard let contentStorage = textView.textContentStorage else {
            state = State(query: needle, highlightedLength: length)
            return false
        }
        let origin = contentStorage.documentRange.location
        for range in matches.ranges where range.length > 0 && NSMaxRange(range) <= length {
            guard let start = contentStorage.location(origin, offsetBy: range.location),
                  let end = contentStorage.location(origin, offsetBy: NSMaxRange(range)),
                  let textRange = NSTextRange(location: start, end: end) else { continue }
            layoutManager.addRenderingAttribute(
                .backgroundColor,
                value: highlightColor,
                for: textRange
            )
        }
        state = State(query: needle, highlightedLength: length)
        return true
    }

    private static func clear(layoutManager: NSTextLayoutManager, length: Int) {
        guard length > 0 else { return }
        let end = layoutManager.documentRange.endLocation
        if let whole = NSTextRange(location: layoutManager.documentRange.location, end: end) {
            layoutManager.removeRenderingAttribute(.backgroundColor, for: whole)
            layoutManager.invalidateRenderingAttributes(for: whole)
        }
        _ = tag
    }
}
#endif
