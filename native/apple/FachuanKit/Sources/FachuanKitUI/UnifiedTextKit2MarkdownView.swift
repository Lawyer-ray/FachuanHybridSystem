// MAC-07：流式→静态统一 TextKit 2 渲染管线
//
// 已闭合前序块在 streaming 期间进入 TextKit 2 容器（NSTextLayoutManager + NSTextContentStorage），
// 只对新增闭合块增量 textStorage.append 且绝不重置 selectedRange；活跃 tailBlock 用轻量单块
// TextKit 2 视图承接，闭合后并入主容器。容器与尾块共用按块高度模型（块间差 + 真实单块测量），
// done 翻转总高度严格 0pt；>4,000 字符启用 NSTextViewportLayoutController 非连续视口布局。
import Foundation
import SwiftUI
import FachuanKit

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

// MARK: - 分段：闭合前缀 vs 活跃尾块
struct UnifiedMarkdownSplit: Equatable { let closedBlocks: [MarkdownBlock]; let tailBlock: MarkdownBlock? }
enum UnifiedMarkdownSegmenter {
    /// 流式：最后一块为可续写 tailBlock，其余为已闭合前缀；非流式（done）：全部闭合。
    static func split(blocks: [MarkdownBlock], streaming: Bool = true) -> UnifiedMarkdownSplit {
        guard let last = blocks.last else { return UnifiedMarkdownSplit(closedBlocks: [], tailBlock: nil) }
        return streaming
            ? UnifiedMarkdownSplit(closedBlocks: Array(blocks.dropLast()), tailBlock: last)
            : UnifiedMarkdownSplit(closedBlocks: blocks, tailBlock: nil)
    }
}

// MARK: - 块原文（不丢字/不重复断言基准）
enum UnifiedMarkdownBlockText {
    static func rawText(of block: MarkdownBlock) -> String {
        switch block {
        case .heading(_, let text), .paragraph(let text), .quote(let text), .math(let text), .code(_, let text):
            return text
        case .table(let header, let rows):
            return ([header] + rows).map { $0.joined(separator: "\t") }.joined(separator: "\n")
        case .bullet(let items), .numbered(let items):
            return items.joined(separator: "\n")
        case .divider:
            return "──────────"
        }
    }
    static func joined(_ blocks: [MarkdownBlock]) -> String { blocks.map(rawText).joined(separator: "\n") }
}

// MARK: - 纯值高度模型（0pt 稳定性断言基准）
/// 只由块内容/宽度/字号决定的确定性模型，与 streaming 标志无关：
/// 闭合前缀堆叠 + 块间差 + 尾块高度 == 全部块堆叠高度，依赖于此不变式。
enum UnifiedMarkdownHeightModel {
    static func interBlockGap(after block: MarkdownBlock) -> CGFloat {
        switch block {
        case .bullet, .numbered: return 7
        case .divider: return 4
        default: return 10
        }
    }
    static func height(for block: MarkdownBlock, width: CGFloat, textScale: CGFloat = FachuanTextScale.defaultValue) -> CGFloat {
        let base: (font: CGFloat, line: CGFloat)
        switch block {
        case .heading(let level, _): base = level == 1 ? (18, 21) : (level == 2 ? (14, 17) : (13, 16))
        case .math: base = (12.5, 15)
        case .divider: base = (11, 13)
        default: base = (13, 16)
        }
        let scale = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        let fontSize = FachuanType.scaledSize(baseSize: base.font, textScale: scale)
        let lineHeight = FachuanType.scaledSize(baseSize: base.line, textScale: scale)
        let indent: CGFloat = switch block { case .bullet: 14; case .numbered: 18; case .quote: 12; case .math: 10; default: 0 }
        let usable = max(1, (width > 20 ? width : 480) - indent)
        let lines = UnifiedMarkdownBlockText.rawText(of: block).components(separatedBy: "\n").reduce(0) { total, line in
            let columns = line.unicodeScalars.reduce(CGFloat(0)) { $0 + ($1.value >= 0x2E80 ? fontSize : fontSize * 0.56) }
            return total + max(1, Int((columns / usable).rounded(.up)))
        }
        return CGFloat(max(1, lines)) * lineHeight
    }
    static func stackedHeight(_ blocks: [MarkdownBlock], width: CGFloat, textScale: CGFloat = FachuanTextScale.defaultValue) -> CGFloat {
        guard !blocks.isEmpty else { return 0 }
        var total: CGFloat = 0
        for (index, block) in blocks.enumerated() {
            if index > 0 { total += interBlockGap(after: blocks[index - 1]) }
            total += height(for: block, width: width, textScale: textScale)
        }
        return total
    }
}

// MARK: - 非连续视口策略 / 流式文档纯值状态
enum UnifiedTextKit2LayoutPolicy {
    /// >4,000 字符的超长法律意见书启用 TextKit 2 非连续视口布局（MAC-07）。
    static let nonContiguousCharacterThreshold = 4000
    static func usesNonContiguousLayout(characterCount: Int) -> Bool { characterCount > nonContiguousCharacterThreshold }
}
/// 闭合前缀 + 活跃尾块 + 选区的纯值状态：闭合前缀增长只走 `appendClosed`；
/// 选区仍在闭合前缀范围内时永不重置；`stableHeight` 与 streaming 标志无关。
struct StreamingTextKitDocument: Equatable {
    enum Change: Equatable { case unchanged, tailChanged, appended(Int), rebuilt }
    enum LayoutMode: Equatable { case contiguous, nonContiguous }
    struct ClosedAppend: Equatable {
        let blockIndex: Int; let appendedRange: NSRange; let insertedSeparator: Bool; let clearedTail: Bool
    }
    private(set) var closedBlocks: [MarkdownBlock] = []
    private(set) var tailBlock: MarkdownBlock?
    /// 闭合前缀在纯文本模型中的 UTF-16 长度（块间单个 `\n`）。
    private(set) var closedCharacterLength: Int = 0
    var selectedRange = NSRange(location: 0, length: 0)
    private(set) var appendCount = 0
    private(set) var rebuildCount = 0
    init() {}
    var isDone: Bool { tailBlock == nil }
    /// 当前帧完整原文（闭合前缀 + 尾块，块间 `\n`）：用于断言不丢字、不重复。
    var fullText: String {
        var blocks = closedBlocks
        if let tailBlock { blocks.append(tailBlock) }
        return UnifiedMarkdownBlockText.joined(blocks)
    }
    var totalCharacterCount: Int { fullText.utf16.count }
    var layoutMode: LayoutMode {
        UnifiedTextKit2LayoutPolicy.usesNonContiguousLayout(characterCount: totalCharacterCount) ? .nonContiguous : .contiguous
    }
    @discardableResult
    mutating func appendClosed(block: MarkdownBlock) -> ClosedAppend {
        let hadClosed = !closedBlocks.isEmpty
        let clearedTail = tailBlock == block
        if clearedTail { tailBlock = nil }
        let textLength = UnifiedMarkdownBlockText.rawText(of: block).utf16.count
        let start = closedCharacterLength + (hadClosed ? 1 : 0)
        closedBlocks.append(block)
        closedCharacterLength = start + textLength
        appendCount += 1
        clampSelectionIfNeeded()
        return ClosedAppend(blockIndex: closedBlocks.count - 1, appendedRange: NSRange(location: start, length: textLength),
                            insertedSeparator: hadClosed, clearedTail: clearedTail)
    }
    mutating func setTail(_ block: MarkdownBlock?) {
        tailBlock = block
        clampSelectionIfNeeded()
    }
    /// 用当前帧 blocks/streaming 更新：闭合前缀只增不减时走增量 append，其余重建；选区保持。
    @discardableResult
    mutating func apply(blocks: [MarkdownBlock], streaming: Bool) -> Change {
        let split = UnifiedMarkdownSegmenter.split(blocks: blocks, streaming: streaming)
        var change: Change
        if split.closedBlocks.starts(with: closedBlocks) {
            let newlyClosed = Array(split.closedBlocks.dropFirst(closedBlocks.count))
            if newlyClosed.isEmpty {
                change = .unchanged
            } else {
                for block in newlyClosed { appendClosed(block: block) }
                change = .appended(newlyClosed.count)
            }
        } else {
            closedBlocks = split.closedBlocks
            closedCharacterLength = closedBlocks.isEmpty ? 0 :
                closedBlocks.map { UnifiedMarkdownBlockText.rawText(of: $0).utf16.count }.reduce(0, +) + closedBlocks.count - 1
            tailBlock = nil; rebuildCount += 1; change = .rebuilt
        }
        if tailBlock != split.tailBlock {
            tailBlock = split.tailBlock
            if case .unchanged = change { change = .tailChanged }
        }
        clampSelectionIfNeeded()
        return change
    }
    func stableHeight(forWidth width: CGFloat, textScale: CGFloat = FachuanTextScale.defaultValue) -> CGFloat {
        var total = UnifiedMarkdownHeightModel.stackedHeight(closedBlocks, width: width, textScale: textScale)
        if let tailBlock {
            if let last = closedBlocks.last { total += UnifiedMarkdownHeightModel.interBlockGap(after: last) }
            total += UnifiedMarkdownHeightModel.height(for: tailBlock, width: width, textScale: textScale)
        }
        return total
    }
    private mutating func clampSelectionIfNeeded() {
        let length = closedCharacterLength
        guard NSMaxRange(selectedRange) > length else { return }
        let location = min(selectedRange.location, length)
        selectedRange = NSRange(location: location, length: min(selectedRange.length, length - location))
    }
}

// MARK: - TextKit 2 文本片段、高度测量与缓存
enum UnifiedTextKit2Text {
    /// 与 `UnifiedMarkdownDocumentBuilder` 的块间分隔符一致：`\n` + 6pt 系统字体（按倍率缩放）。
    static func separator(textScale: CGFloat) -> NSAttributedString {
        let scale = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        let size = FachuanType.scaledSize(baseSize: 6, textScale: scale)
        #if os(macOS)
        let font = NSFont.systemFont(ofSize: size, weight: .regular)
        #else
        let font = UIFontMetrics(forTextStyle: .callout).scaledFont(for: UIFont.systemFont(ofSize: size))
        #endif
        return NSAttributedString(string: "\n", attributes: [.font: font])
    }
}
/// 按块隔离的真实 TextKit 2 高度缓存：主容器与尾块共用同一块高度 + 固定块间差；
/// 流式每帧只测量正在增长的尾块，已闭合块 O(1) 命中缓存。
@MainActor
enum UnifiedTextKit2BlockMetrics {
    private struct Key: Hashable { let blockHash: UInt64; let widthHalfPoints: Int; let scaleThousandths: Int }
    private static var cache: [Key: CGFloat] = [:]
    private static let cacheLimit = 512
    static func stackedHeight(for blocks: [MarkdownBlock], knownCitations: Set<Int>, textScale: CGFloat, width: CGFloat) -> CGFloat {
        guard !blocks.isEmpty else { return 0 }
        var total: CGFloat = 0
        for (index, block) in blocks.enumerated() {
            if index > 0 { total += UnifiedMarkdownHeightModel.interBlockGap(after: blocks[index - 1]) }
            total += height(for: block, knownCitations: knownCitations, textScale: textScale, width: width)
        }
        return total
    }
    static func height(for block: MarkdownBlock, knownCitations: Set<Int>, textScale: CGFloat, width: CGFloat) -> CGFloat {
        let widthBucket = Int(max(width, 1) * 2)
        let scaleBucket = Int((FachuanTextScale.clamped(textScale) * 1000).rounded())
        let key = Key(blockHash: MarkdownParsedBlock.hash(block), widthHalfPoints: widthBucket, scaleThousandths: scaleBucket)
        if let cached = cache[key] { return cached }
        let attributed = UnifiedMarkdownDocumentBuilder.build(blocks: [block], knownCitations: knownCitations, textScale: textScale)
        let measured = max(1, measure(attributed, width: CGFloat(widthBucket) / 2))
        if cache.count >= cacheLimit { cache.removeAll(keepingCapacity: true) }
        cache[key] = measured
        return measured
    }
    /// 独立 TextKit 2 排版栈测量单块真实高度，不接触 UI 视图，也不触发 TextKit 1 回退。
    private static func measure(_ attributed: NSAttributedString, width: CGFloat) -> CGFloat {
        guard attributed.length > 0 else { return 0 }
        let contentStorage = NSTextContentStorage()
        contentStorage.attributedString = attributed
        let layoutManager = NSTextLayoutManager()
        contentStorage.addTextLayoutManager(layoutManager)
        let container = NSTextContainer(size: CGSize(width: max(1, width), height: .greatestFiniteMagnitude))
        container.lineFragmentPadding = 0; container.widthTracksTextView = false
        layoutManager.textContainer = container
        layoutManager.ensureLayout(for: contentStorage.documentRange)
        return ceil(layoutManager.usageBoundsForTextContainer.height)
    }
}

// MARK: - TextKit 2 容器同步（双端共用）
/// 闭合前缀同步到 NSTextStorage：前缀增长只 `append`（绝不 setAttributedString / 重置选区）；
/// 字号、引用集合变化或非前缀编辑才整篇重建（调用方负责恢复选区）。
@MainActor
final class UnifiedTextKit2DocumentSync {
    private(set) var document = StreamingTextKitDocument()
    private(set) var applyCount = 0
    private(set) var appendOperationCount = 0
    private(set) var rebuildOperationCount = 0
    private var appliedTextScale: CGFloat = FachuanTextScale.defaultValue
    private var appliedKnownCitations: Set<Int> = []
    @discardableResult
    func sync(blocks: [MarkdownBlock], textScale: CGFloat, knownCitations: Set<Int>, into textStorage: NSTextStorage) -> Bool {
        let scaleChanged = appliedTextScale != textScale || appliedKnownCitations != knownCitations
        let previous = document.closedBlocks
        let prefixMatches = blocks.count >= previous.count && Array(blocks.prefix(previous.count)) == previous
        var mutated = false
        if prefixMatches && !scaleChanged {
            let newBlocks = Array(blocks.dropFirst(previous.count))
            if !newBlocks.isEmpty {
                textStorage.beginEditing()
                for block in newBlocks {
                    if textStorage.length > 0 { textStorage.append(UnifiedTextKit2Text.separator(textScale: textScale)) }
                    textStorage.append(UnifiedMarkdownDocumentBuilder.build(blocks: [block], knownCitations: knownCitations, textScale: textScale))
                }
                textStorage.endEditing()
                appendOperationCount += newBlocks.count
                mutated = true
            } else if blocks.isEmpty && textStorage.length > 0 {
                textStorage.setAttributedString(NSAttributedString()); rebuildOperationCount += 1; mutated = true
            }
        } else if !blocks.isEmpty || textStorage.length > 0 {
            textStorage.setAttributedString(UnifiedMarkdownDocumentBuilder.build(blocks: blocks, knownCitations: knownCitations, textScale: textScale))
            rebuildOperationCount += 1
            mutated = true
        }
        appliedTextScale = textScale; appliedKnownCitations = knownCitations
        if mutated || document.closedBlocks != blocks {
            _ = document.apply(blocks: blocks, streaming: false)
            applyCount += 1
        }
        return mutated
    }
}

// MARK: - SwiftUI 视图
/// MAC-07 统一 Markdown 文本视图（散文块；code/table 由调用方按卡片渲染）：闭合前缀走 TextKit 2 连续容器，活跃尾块走轻量单块视图。
struct UnifiedTextKit2MarkdownView: View {
    static let nonContiguousCharacterThreshold = UnifiedTextKit2LayoutPolicy.nonContiguousCharacterThreshold
    let blocks: [MarkdownBlock]; let streaming: Bool; let textScale: CGFloat; let knownCitations: Set<Int>
    let onCitationTap: ((Int) -> Void)?; let onQuoteSelection: ((String) -> Void)?; let onCopy: ((String) -> Void)?
    var searchQuery: String? = nil
    @Environment(\.fachuanSearchQuery) private var envSearchQuery
    init(blocks: [MarkdownBlock], streaming: Bool = false, textScale: CGFloat = FachuanTextScale.defaultValue,
         knownCitations: Set<Int> = [], onCitationTap: ((Int) -> Void)? = nil,
         onQuoteSelection: ((String) -> Void)? = nil, onCopy: ((String) -> Void)? = nil, searchQuery: String? = nil) {
        self.blocks = blocks; self.streaming = streaming; self.textScale = textScale; self.searchQuery = searchQuery
        self.knownCitations = knownCitations; self.onCitationTap = onCitationTap
        self.onQuoteSelection = onQuoteSelection; self.onCopy = onCopy
    }
    var body: some View {
        let split = UnifiedMarkdownSegmenter.split(blocks: blocks, streaming: streaming)
        VStack(alignment: .leading, spacing: 0) {
            if !split.closedBlocks.isEmpty {
                UnifiedTextKit2Representable(
                    blocks: split.closedBlocks, textScale: textScale, knownCitations: knownCitations,
                    onCitationTap: onCitationTap, onQuoteSelection: onQuoteSelection, onCopy: onCopy,
                    searchQuery: searchQuery ?? envSearchQuery
                )
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            if let tail = split.tailBlock {
                UnifiedTextKit2Representable(
                    blocks: [tail], textScale: textScale, knownCitations: knownCitations,
                    onCitationTap: onCitationTap, onQuoteSelection: onQuoteSelection, onCopy: onCopy,
                    searchQuery: searchQuery ?? envSearchQuery
                )
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, split.closedBlocks.last.map(UnifiedMarkdownHeightModel.interBlockGap(after:)) ?? 0)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
// MARK: - macOS

#if os(macOS)
/// TextKit 2 NSTextView：`NSTextView(usingTextLayoutManager: true)` 构造；
/// 斩断与 SwiftUI 外层 ScrollView 的寄生绑定，滚轮直传响应链。
final class UnifiedTextKit2TextView: NSTextView {
    var onQuoteSelection: ((String) -> Void)?
    override var enclosingScrollView: NSScrollView? { nil }
    override func scrollWheel(with event: NSEvent) { nextResponder?.scrollWheel(with: event) }
    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        linkTextAttributes = [.foregroundColor: NSColor(FachuanColor.statusBlueFg), .cursor: NSCursor.pointingHand]
        needsDisplay = true
    }
}
struct UnifiedTextKit2Representable: NSViewRepresentable {
    let blocks: [MarkdownBlock]; let textScale: CGFloat; let knownCitations: Set<Int>
    let onCitationTap: ((Int) -> Void)?; let onQuoteSelection: ((String) -> Void)?; let onCopy: ((String) -> Void)?
    var searchQuery: String? = nil
    func makeCoordinator() -> Coordinator { Coordinator(self) }
    func makeNSView(context: Context) -> UnifiedTextKit2TextView {
        let textView = UnifiedTextKit2TextView(usingTextLayoutManager: true)
        textView.isEditable = false; textView.isSelectable = true; textView.drawsBackground = false
        textView.allowsUndo = false; textView.isAutomaticLinkDetectionEnabled = false
        textView.isAutomaticDataDetectionEnabled = false; textView.isAutomaticTextCompletionEnabled = false
        textView.isAutomaticSpellingCorrectionEnabled = false; textView.isContinuousSpellCheckingEnabled = false
        textView.isGrammarCheckingEnabled = false; textView.textContainerInset = .zero
        textView.textContainer?.lineFragmentPadding = 0; textView.textContainer?.widthTracksTextView = true
        textView.isHorizontallyResizable = false; textView.isVerticallyResizable = false
        textView.linkTextAttributes = [.foregroundColor: NSColor(FachuanColor.statusBlueFg), .cursor: NSCursor.pointingHand]
        textView.delegate = context.coordinator
        context.coordinator.textView = textView
        context.coordinator.update(in: textView)
        return textView
    }
    func updateNSView(_ textView: UnifiedTextKit2TextView, context: Context) {
        context.coordinator.parent = self
        context.coordinator.update(in: textView)
    }
    func sizeThatFits(_ proposal: ProposedViewSize, nsView textView: UnifiedTextKit2TextView, context: Context) -> CGSize? {
        context.coordinator.parent = self
        if let proposed = proposal.width, proposed.isFinite, proposed <= 20 { return CGSize(width: max(0, proposed), height: 18) }
        let width = proposal.width.flatMap { $0.isFinite ? $0 : nil } ?? (textView.bounds.width > 20 ? textView.bounds.width : 680)
        context.coordinator.update(in: textView)
        let height = UnifiedTextKit2BlockMetrics.stackedHeight(for: blocks, knownCitations: knownCitations, textScale: textScale, width: width)
        return CGSize(width: width, height: max(1, height))
    }
    @MainActor
    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: UnifiedTextKit2Representable
        weak var textView: UnifiedTextKit2TextView?
        let sync = UnifiedTextKit2DocumentSync()
        private(set) var usesNonContiguousViewport = false
        private var highlightState = UnifiedTextKit2SearchHighlight.State()
        init(_ parent: UnifiedTextKit2Representable) { self.parent = parent }
        func update(in textView: UnifiedTextKit2TextView) {
            guard let storage = textView.textStorage ?? textView.textContentStorage?.textStorage else { return }
            textView.onQuoteSelection = parent.onQuoteSelection
            let selection = textView.selectedRange()
            let mutated = sync.sync(blocks: parent.blocks, textScale: parent.textScale, knownCitations: parent.knownCitations, into: storage)
            if mutated, NSMaxRange(selection) <= storage.length, textView.selectedRange() != selection {
                textView.setSelectedRange(selection)
            }
            usesNonContiguousViewport = UnifiedTextKit2LayoutPolicy.usesNonContiguousLayout(characterCount: storage.length)
            if usesNonContiguousViewport, let layoutManager = textView.textLayoutManager {
                // 超长法律意见书：TextKit 2 非连续视口布局，只排版视口覆盖的片段。
                layoutManager.textViewportLayoutController.layoutViewport()
            }
            if mutated { textView.needsDisplay = true }
            UnifiedTextKit2SearchHighlight.apply(query: parent.searchQuery, to: textView, state: &highlightState, force: mutated)
        }
        func textView(_ textView: NSTextView, clickedOnLink link: Any, at charIndex: Int) -> Bool {
            let url: URL? = (link as? URL) ?? (link as? String).flatMap(URL.init(string:))
            guard let url else { return true }
            if let citeNo = CitationView.citeNo(from: url, known: parent.knownCitations), let onCitationTap = parent.onCitationTap {
                onCitationTap(citeNo); return true
            }
            if url.scheme?.lowercased() == CitationView.citationScheme { return true }
            if let scheme = url.scheme?.lowercased(), ["http", "https"].contains(scheme) { NSWorkspace.shared.open(url); return true }
            return true
        }
        func textView(_ textView: NSTextView, doCommandBy commandSelector: Selector) -> Bool {
            guard commandSelector == #selector(NSText.copy(_:)), let onCopy = parent.onCopy else { return false }
            let range = textView.selectedRange(); let ns = textView.string as NSString
            guard range.length > 0, NSMaxRange(range) <= ns.length else { return false }
            onCopy(ns.substring(with: range)); return true
        }
        func textView(_ view: NSTextView, menu: NSMenu, for event: NSEvent, at charIndex: Int) -> NSMenu? {
            guard parent.onQuoteSelection != nil else { return menu }
            let ns = view.string as NSString; let range = view.selectedRange()
            guard range.length > 0, NSMaxRange(range) <= ns.length else { return menu }
            let selected = ns.substring(with: range).trimmingCharacters(in: .whitespacesAndNewlines)
            guard !selected.isEmpty else { return menu }
            let item = NSMenuItem(title: "引用选段到输入框", action: #selector(handleQuoteSelection(_:)), keyEquivalent: "")
            item.target = self; item.representedObject = selected
            // [macOS 27] 回归：仅设 title 的菜单项会被截断，补 attributedTitle 兜底（MarkEdit #1794）。
            if #available(macOS 27.0, *) { item.attributedTitle = NSAttributedString(string: item.title) }
            menu.insertItem(NSMenuItem.separator(), at: 0); menu.insertItem(item, at: 0)
            return menu
        }
        @objc private func handleQuoteSelection(_ sender: NSMenuItem) {
            guard let selected = sender.representedObject as? String else { return }
            parent.onQuoteSelection?(selected)
        }
    }
}
#elseif os(iOS)
final class UnifiedTextKit2UITextView: UITextView {
    var onQuoteSelection: ((String) -> Void)?
    override func editMenu(for textRange: UITextRange, suggestedActions: [UIMenuElement]) -> UIMenu? {
        var items = suggestedActions
        if let selected = text(in: textRange)?.trimmingCharacters(in: .whitespacesAndNewlines),
           !selected.isEmpty, onQuoteSelection != nil {
            let quoteAction = UIAction(title: "引用到输入框", image: UIImage(systemName: "text.quote")) { [weak self] _ in
                self?.onQuoteSelection?(selected)
            }
            items.insert(quoteAction, at: 0)
        }
        return UIMenu(children: items)
    }
}
struct UnifiedTextKit2Representable: UIViewRepresentable {
    let blocks: [MarkdownBlock]; let textScale: CGFloat; let knownCitations: Set<Int>
    let onCitationTap: ((Int) -> Void)?; let onQuoteSelection: ((String) -> Void)?; let onCopy: ((String) -> Void)?
    var searchQuery: String? = nil
    func makeCoordinator() -> Coordinator { Coordinator(self) }
    func makeUIView(context: Context) -> UnifiedTextKit2UITextView {
        let textView = UnifiedTextKit2UITextView(usingTextLayoutManager: true)
        textView.isEditable = false; textView.isSelectable = true; textView.isScrollEnabled = false
        textView.backgroundColor = .clear; textView.textContainerInset = .zero
        textView.textContainer.lineFragmentPadding = 0
        textView.linkTextAttributes = [.foregroundColor: UIColor(FachuanColor.statusBlueFg)]
        textView.delegate = context.coordinator
        context.coordinator.textView = textView
        context.coordinator.update(in: textView)
        return textView
    }
    func updateUIView(_ textView: UnifiedTextKit2UITextView, context: Context) {
        context.coordinator.parent = self
        context.coordinator.update(in: textView)
    }
    func sizeThatFits(_ proposal: ProposedViewSize, uiView textView: UnifiedTextKit2UITextView, context: Context) -> CGSize? {
        context.coordinator.parent = self
        if let proposed = proposal.width, proposed.isFinite, proposed <= 20 { return CGSize(width: max(0, proposed), height: 18) }
        let width = proposal.width.flatMap { $0.isFinite ? $0 : nil } ?? (textView.bounds.width > 20 ? textView.bounds.width : 340)
        context.coordinator.update(in: textView)
        let height = UnifiedTextKit2BlockMetrics.stackedHeight(for: blocks, knownCitations: knownCitations, textScale: textScale, width: width)
        return CGSize(width: width, height: max(1, height))
    }
    @MainActor
    final class Coordinator: NSObject, UITextViewDelegate {
        var parent: UnifiedTextKit2Representable
        weak var textView: UnifiedTextKit2UITextView?
        let sync = UnifiedTextKit2DocumentSync()
        private(set) var usesNonContiguousViewport = false
        init(_ parent: UnifiedTextKit2Representable) { self.parent = parent }
        func update(in textView: UnifiedTextKit2UITextView) {
            let storage = textView.textStorage
            textView.onQuoteSelection = parent.onQuoteSelection
            let selection = textView.selectedRange
            let mutated = sync.sync(blocks: parent.blocks, textScale: parent.textScale, knownCitations: parent.knownCitations, into: storage)
            if mutated, NSMaxRange(selection) <= storage.length, textView.selectedRange != selection {
                textView.selectedRange = selection
            }
            usesNonContiguousViewport = UnifiedTextKit2LayoutPolicy.usesNonContiguousLayout(characterCount: storage.length)
            if usesNonContiguousViewport, let layoutManager = textView.textLayoutManager {
                layoutManager.textViewportLayoutController.layoutViewport()
            }
        }
        func textView(_ textView: UITextView, primaryActionFor textItem: UITextItem, defaultAction: UIAction) -> UIAction? {
            guard case .link(let url) = textItem.content else { return defaultAction }
            if let citeNo = CitationView.citeNo(from: url, known: parent.knownCitations), let onCitationTap = parent.onCitationTap {
                return UIAction { _ in onCitationTap(citeNo) }
            }
            if url.scheme?.lowercased() == CitationView.citationScheme { return UIAction { _ in } }
            if let scheme = url.scheme?.lowercased(), ["http", "https"].contains(scheme) { return defaultAction }
            return UIAction { _ in }
        }
    }
}
#endif
