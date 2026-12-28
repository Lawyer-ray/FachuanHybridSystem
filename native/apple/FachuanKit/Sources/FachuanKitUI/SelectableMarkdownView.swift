// 统一富文本渲染容器（macOS NSTextView / iOS UITextView）：
// 解决 SwiftUI 多块独立 `Text` 无法跨段落拖选复制与无法编程获取选区的问题（CONTRACT.md:313），
// 支持跨段落/标题/列表/引用无缝划词，并在右键/编辑菜单提供「引用选段到输入框」。
import Foundation
import SwiftUI
import FachuanKit

#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

/// 把一段连续的非卡片 Markdown 块（标题/段落/列表/引用/公式/分割线）合并为单一 `NSAttributedString`，
/// 保留 `[Kn]` 行内引用链接与强调样式，使原生文本视图可跨段落拖选。
enum UnifiedMarkdownDocumentBuilder {
    /// 文档字号基准（1.0 时与既有视觉完全一致）：标题 18/14/13、正文 13、数学 12.5、分割线 11、块间距 6。
    /// `textScale` 来自环境 `\.fachuanTextScale`（0.9–1.6）；经 `FachuanType.scaledSize` 对非 1.0 倍率取整。
    static func build(
        blocks: [MarkdownBlock],
        knownCitations: Set<Int>,
        textScale: CGFloat = FachuanTextScale.defaultValue
    ) -> NSAttributedString {
        let scale = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        func scaled(_ base: CGFloat) -> CGFloat {
            FachuanType.scaledSize(baseSize: base, textScale: scale)
        }
        let bodySize = scaled(13)
        let lineSpacing = FachuanReadingTypography.lineSpacing(bodySize: bodySize)
        let paragraphSpacing = FachuanReadingTypography.paragraphSpacing(bodySize: bodySize); let codeInlineMinSize = scaled(11)
        let output = NSMutableAttributedString()
        for (idx, block) in blocks.enumerated() {
            if idx > 0 {
                output.append(NSAttributedString(string: "\n", attributes: [
                    .font: platformFont(size: scaled(6), weight: .regular)
                ]))
            }
            switch block {
            case .heading(let level, let content):
                let size: CGFloat = level == 1 ? scaled(18) : (level == 2 ? scaled(14) : bodySize)
                let attr = inlineNSAttributed(
                    content,
                    fontSize: size,
                    weight: .semibold,
                    color: foregroundPlatformColor,
                    known: knownCitations,
                    codeInlineMinSize: codeInlineMinSize
                )
                applyParagraphStyle(to: attr, lineSpacing: lineSpacing, paragraphSpacing: paragraphSpacing)
                output.append(attr)

            case .paragraph(let content):
                let attr = inlineNSAttributed(
                    content,
                    fontSize: bodySize,
                    weight: .regular,
                    color: foregroundPlatformColor,
                    known: knownCitations,
                    codeInlineMinSize: codeInlineMinSize
                )
                applyParagraphStyle(to: attr, lineSpacing: lineSpacing, paragraphSpacing: paragraphSpacing)
                output.append(attr)

            case .bullet(let items):
                for (itemIdx, rawItem) in items.enumerated() {
                    let parsed = ParsedListItem.parse(rawItem)
                    let bullet: String
                    if let checked = parsed.taskChecked {
                        bullet = checked ? "☑ " : "☐ "
                    } else {
                        bullet = parsed.indentLevel == 0 ? "• " : "◦ "
                    }
                    let line = NSMutableAttributedString(string: bullet, attributes: [
                        .font: platformFont(size: bodySize, weight: .regular),
                        .foregroundColor: mutedPlatformColor
                    ])
                    line.append(inlineNSAttributed(
                        parsed.text,
                        fontSize: bodySize,
                        weight: .regular,
                        color: foregroundPlatformColor,
                        known: knownCitations,
                        codeInlineMinSize: codeInlineMinSize
                    ))
                    if itemIdx < items.count - 1 {
                        line.append(NSAttributedString(string: "\n"))
                    }
                    let indent = CGFloat(parsed.indentLevel) * 16
                    applyParagraphStyle(to: line, lineSpacing: lineSpacing, paragraphSpacing: paragraphSpacing, headIndent: 14 + indent, firstLineHeadIndent: indent)
                    output.append(line)
                }

            case .numbered(let items):
                for (itemIdx, item) in items.enumerated() {
                    let prefix = NSMutableAttributedString(string: "\(itemIdx + 1). ", attributes: [
                        .font: platformFont(size: bodySize, weight: .regular),
                        .foregroundColor: mutedPlatformColor
                    ])
                    prefix.append(inlineNSAttributed(
                        item,
                        fontSize: bodySize,
                        weight: .regular,
                        color: foregroundPlatformColor,
                        known: knownCitations,
                        codeInlineMinSize: codeInlineMinSize
                    ))
                    if itemIdx < items.count - 1 {
                        prefix.append(NSAttributedString(string: "\n"))
                    }
                    applyParagraphStyle(to: prefix, lineSpacing: lineSpacing, paragraphSpacing: paragraphSpacing, headIndent: 18, firstLineHeadIndent: 0)
                    output.append(prefix)
                }

            case .quote(let content):
                let attr = inlineNSAttributed(
                    content,
                    fontSize: bodySize,
                    weight: .regular,
                    color: mutedPlatformColor,
                    known: knownCitations,
                    codeInlineMinSize: codeInlineMinSize
                )
                applyParagraphStyle(to: attr, lineSpacing: lineSpacing, paragraphSpacing: paragraphSpacing, headIndent: 12, firstLineHeadIndent: 12)
                output.append(attr)

            case .math(let formula):
                let attr = NSMutableAttributedString(string: formula, attributes: [
                    .font: monospacedPlatformFont(size: scaled(12.5)),
                    .foregroundColor: foregroundPlatformColor
                ])
                applyParagraphStyle(to: attr, lineSpacing: lineSpacing, paragraphSpacing: paragraphSpacing, headIndent: 10, firstLineHeadIndent: 10)
                output.append(attr)

            case .divider:
                let attr = NSMutableAttributedString(string: "──────────", attributes: [
                    .font: platformFont(size: scaled(11), weight: .regular),
                    .foregroundColor: mutedPlatformColor
                ])
                output.append(attr)

            case .code, .table:
                break
            }
        }
        // 预先一次性固化中文字体回退（SF → PingFang SC），避免 LazyVStack 滚动新建 NSTextView 时
        // 每次 setAttributedString 在主线程重新逐字扫描整段中文做 fixAttributes。
        if output.length > 0 {
            output.fixAttributes(in: NSRange(location: 0, length: output.length))
        }
        return output
    }
    private static func inlineNSAttributed(
        _ source: String,
        fontSize: CGFloat,
        weight: PlatformFontWeight,
        color: PlatformColor,
        known: Set<Int>,
        codeInlineMinSize: CGFloat = 11
    ) -> NSMutableAttributedString {
        let parsed = MarkdownInline.parse(source)
        let linked = MarkdownCitationLinker.linkCitations(in: parsed, known: known)
        let out = NSMutableAttributedString()
        for run in linked.runs {
            let text = String(linked[run.range].characters)
            let intent = run.inlinePresentationIntent
            var attrs: [NSAttributedString.Key: Any] = [
                .foregroundColor: color,
                .font: platformFont(size: fontSize, weight: weight)
            ]
            if let intent {
                if intent.contains(.code) {
                    // 行内代码字号：基准 fontSize-1，但不低于随倍率缩放的 11pt 下限（1.0 时 12pt ≥ 11pt，与既有行为一致）。
                    attrs[.font] = monospacedPlatformFont(size: max(codeInlineMinSize, fontSize - 1))
                } else if intent.contains(.stronglyEmphasized) {
                    attrs[.font] = platformFont(size: fontSize, weight: .semibold)
                } else if intent.contains(.emphasized) {
                    attrs[.font] = italicPlatformFont(size: fontSize)
                }
                if intent.contains(.strikethrough) {
                    attrs[.strikethroughStyle] = NSUnderlineStyle.single.rawValue
                }
            }
            if let link = run.link {
                attrs[.link] = link
                attrs[.foregroundColor] = bluePlatformColor
            }
            out.append(NSAttributedString(string: text, attributes: attrs))
        }
        return out
    }

    private static func applyParagraphStyle(
        to target: NSMutableAttributedString,
        lineSpacing: CGFloat,
        paragraphSpacing: CGFloat,
        headIndent: CGFloat = 0,
        firstLineHeadIndent: CGFloat = 0
    ) {
        guard target.length > 0 else { return }
        let style = NSMutableParagraphStyle()
        style.lineSpacing = lineSpacing
        style.paragraphSpacing = paragraphSpacing
        style.headIndent = headIndent
        style.firstLineHeadIndent = firstLineHeadIndent
        target.addAttribute(.paragraphStyle, value: style, range: NSRange(location: 0, length: target.length))
    }

    enum PlatformFontWeight { case regular, semibold }

    #if os(macOS)
    typealias PlatformColor = NSColor
    private static var foregroundPlatformColor: NSColor { NSColor(FachuanColor.foreground) }
    private static var mutedPlatformColor: NSColor { NSColor(FachuanColor.mutedForeground) }
    private static var bluePlatformColor: NSColor { NSColor(FachuanColor.statusBlueFg) }

    private static func platformFont(size: CGFloat, weight: PlatformFontWeight) -> NSFont {
        NSFont.systemFont(ofSize: size, weight: weight == .semibold ? .semibold : .regular)
    }

    private static func monospacedPlatformFont(size: CGFloat) -> NSFont {
        NSFont.monospacedSystemFont(ofSize: size, weight: .regular)
    }

    private static func italicPlatformFont(size: CGFloat) -> NSFont {
        NSFontManager.shared.convert(NSFont.systemFont(ofSize: size), toHaveTrait: .italicFontMask)
    }
    #else
    typealias PlatformColor = UIColor
    private static var foregroundPlatformColor: UIColor { UIColor(FachuanColor.foreground) }
    private static var mutedPlatformColor: UIColor { UIColor(FachuanColor.mutedForeground) }
    private static var bluePlatformColor: UIColor { UIColor(FachuanColor.statusBlueFg) }

    private static func platformFont(size: CGFloat, weight: PlatformFontWeight) -> UIFont {
        let base = UIFont.systemFont(ofSize: size, weight: weight == .semibold ? .semibold : .regular)
        return UIFontMetrics(forTextStyle: .callout).scaledFont(for: base)
    }

    private static func monospacedPlatformFont(size: CGFloat) -> UIFont {
        UIFont.monospacedSystemFont(ofSize: size, weight: .regular)
    }

    private static func italicPlatformFont(size: CGFloat) -> UIFont {
        UIFont.italicSystemFont(ofSize: size)
    }
    #endif
}

/// 文本查找命中结果：UTF-16 `NSRange`，最多 `limit` 条。
/// `isTruncated` 表示达到上限后仍有更多命中（UI 可提示“仅高亮前 N 处”）。
struct SearchMatchResult: Equatable {
    let ranges: [NSRange]
    let isTruncated: Bool
}

/// 大小写不敏感、不重叠、带上限的查找扫描：达到上限后立即停止，不扫完整篇长文。
enum SearchMatchScanner {
    static let defaultMaxMatches = 1000

    static func matches(in text: String, query: String, limit: Int = defaultMaxMatches) -> SearchMatchResult {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !needle.isEmpty, limit > 0, !text.isEmpty else {
            return SearchMatchResult(ranges: [], isTruncated: false)
        }
        let ns = text as NSString
        var ranges: [NSRange] = []
        var cursor = 0
        while cursor < ns.length {
            let found = ns.range(
                of: needle,
                options: [.caseInsensitive],
                range: NSRange(location: cursor, length: ns.length - cursor)
            )
            guard found.location != NSNotFound, found.length > 0 else { break }
            if ranges.count >= limit {
                return SearchMatchResult(ranges: ranges, isTruncated: true)
            }
            ranges.append(found)
            cursor = NSMaxRange(found)
        }
        return SearchMatchResult(ranges: ranges, isTruncated: false)
    }
}

/// 文档同步与高度测量缓存：
/// - 用「输入侧 `NSAttributedString` 引用/内容」而非 `tv.attributedString()` 判重，
///   避免 AppKit `NSTextStorage.fixAttributes` 对中文做字体回退（SF → PingFang SC）后
///   与输入属性串恒不相等，导致每次悬停/滚动都整段 `setAttributedString` + 全量重排。
/// - 缓存 `(textIdentity, width) -> height`，避免 `sizeThatFits` 重复触发 `NSLayoutManager.ensureLayout`。
struct AttributedDocumentSyncTracker {
    private var lastAppliedText: NSAttributedString?
    private var lastMeasuredText: NSAttributedString?
    private var lastMeasuredWidth: CGFloat = 0
    private var lastMeasuredHeight: CGFloat = 0

    mutating func shouldApply(_ incoming: NSAttributedString) -> Bool {
        if let last = lastAppliedText {
            // 文档缓存命中时是同一实例：O(1) 短路，这也是 `renderCache.document` 复用实例的前提。
            if last === incoming { return false }
            // 长度不同必然不同，直接重设，省掉 `isEqual(to:)` 的全量属性扫描。
            if last.length == incoming.length, last.isEqual(to: incoming) {
                lastAppliedText = incoming
                return false
            }
        }
        lastAppliedText = incoming
        lastMeasuredText = nil
        lastMeasuredHeight = 0
        return true
    }

    func cachedHeight(for incoming: NSAttributedString, width: CGFloat) -> CGFloat? {
        guard let measured = lastMeasuredText,
              measured === incoming || measured.isEqual(to: incoming),
              abs(width - lastMeasuredWidth) < 0.5,
              lastMeasuredHeight > 0 else {
            return nil
        }
        return lastMeasuredHeight
    }

    mutating func recordHeight(_ height: CGFloat, for incoming: NSAttributedString, width: CGFloat) {
        lastMeasuredText = incoming
        lastMeasuredWidth = width
        lastMeasuredHeight = height
    }
}

/// 跨平台可跨段划词的原生 Markdown 文本视图：支持「选中即引用到输入框」与 `[Kn]` 链接点击。
struct SelectableMarkdownView: View {
    let attributedText: NSAttributedString
    let knownCitations: Set<Int>
    let onCitationTap: ((Int) -> Void)?
    let onQuoteSelection: ((String) -> Void)?
    let searchQuery: String?
    let maxHighlightMatches: Int

    @Environment(\.markdownRenderCache) private var renderCache

    init(
        attributedText: NSAttributedString,
        knownCitations: Set<Int>,
        onCitationTap: ((Int) -> Void)? = nil,
        onQuoteSelection: ((String) -> Void)? = nil,
        searchQuery: String? = nil,
        maxHighlightMatches: Int = SearchMatchScanner.defaultMaxMatches
    ) {
        self.attributedText = attributedText
        self.knownCitations = knownCitations
        self.onCitationTap = onCitationTap
        self.onQuoteSelection = onQuoteSelection
        self.searchQuery = searchQuery
        self.maxHighlightMatches = maxHighlightMatches
    }

    var body: some View {
        SelectableMarkdownRepresentable(
            attributedText: attributedText,
            knownCitations: knownCitations,
            onCitationTap: onCitationTap,
            onQuoteSelection: onQuoteSelection,
            searchQuery: searchQuery,
            maxHighlightMatches: maxHighlightMatches,
            renderCache: renderCache
        )
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

#if os(macOS)
/// 批量更新临时属性时暂停 display validation：避免每加一条命中就触发一次
/// `invalidateDisplay(forCharacterRange:)`（与 CotEditor `ValidationIgnorable` 同思路）。
final class SearchHighlightLayoutManager: NSLayoutManager {
    var ignoresDisplayValidation = false

    override func invalidateDisplay(forCharacterRange charRange: NSRange) {
        guard !ignoresDisplayValidation else { return }
        super.invalidateDisplay(forCharacterRange: charRange)
    }
}

/// 只写 `NSLayoutManager` 临时属性（不碰 textStorage），整批移除+重加后只失效一次显示。
enum SearchHighlightRenderer {
    static let highlightColor = NSColor.systemYellow.withAlphaComponent(0.35)

    @MainActor
    static func apply(ranges: [NSRange], to textView: NSTextView) {
        guard let storage = textView.textStorage, let layoutManager = textView.layoutManager else { return }
        let length = storage.length
        let wholeRange = NSRange(location: 0, length: length)
        let batch = layoutManager as? SearchHighlightLayoutManager
        batch?.ignoresDisplayValidation = true
        defer {
            batch?.ignoresDisplayValidation = false
            if length > 0 {
                layoutManager.invalidateDisplay(forCharacterRange: wholeRange)
            }
        }
        guard length > 0 else { return }
        layoutManager.removeTemporaryAttribute(.backgroundColor, forCharacterRange: wholeRange)
        for range in ranges where range.length > 0 && NSMaxRange(range) <= length {
            layoutManager.addTemporaryAttribute(.backgroundColor, value: highlightColor, forCharacterRange: range)
        }
    }
}

final class SelectableMarkdownNSTextView: NSTextView {
    var onQuoteSelection: ((String) -> Void)?

    init() {
        let storage = NSTextStorage()
        let layoutManager = SearchHighlightLayoutManager()
        layoutManager.allowsNonContiguousLayout = true
        storage.addLayoutManager(layoutManager)
        let container = NSTextContainer(size: NSSize(width: 0, height: CGFloat.greatestFiniteMagnitude))
        container.widthTracksTextView = true
        layoutManager.addTextContainer(container)
        super.init(frame: .zero, textContainer: container)
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    /// 斩断与 SwiftUI 外层 HostingScrollView（NSScrollView）的寄生绑定：
    /// AppKit 的 NSTextView 默认沿 superview 抓住外层 NSScrollView 并监听其 NSClipView.boundsDidChangeNotification，
    /// 导致外层 120Hz 滚动时屏幕上所有挂载的 NSTextView 每像素同步唤醒重算字形区间与光标追踪区。
    override var enclosingScrollView: NSScrollView? { nil }

    /// 触控板/滚轮事件零损耗直传响应链上的外层 ScrollView，避免内层 NSTextView 拦截或抖动。
    override func scrollWheel(with event: NSEvent) {
        nextResponder?.scrollWheel(with: event)
    }

    /// 链接色是动态 NSColor；系统外观 / 高对比度切换后重设，避免继续用旧外观解析出的色值。
    override func viewDidChangeEffectiveAppearance() {
        super.viewDidChangeEffectiveAppearance()
        linkTextAttributes = [
            .foregroundColor: NSColor(FachuanColor.statusBlueFg),
            .cursor: NSCursor.pointingHand
        ]
        needsDisplay = true
    }

    override func menu(for event: NSEvent) -> NSMenu? {
        let base = super.menu(for: event) ?? NSMenu()
        let selected = currentSelectedText()
        if !selected.isEmpty, onQuoteSelection != nil {
            let item = NSMenuItem(
                title: "引用选段到输入框",
                action: #selector(handleQuoteSelection),
                keyEquivalent: ""
            )
            item.target = self
            // [macOS 27] 回归：仅设 title 的菜单项会被截断，27 上补 attributedTitle 兜底（MarkEdit #1794）。
            if #available(macOS 27.0, *) {
                item.attributedTitle = NSAttributedString(string: item.title)
            }
            base.insertItem(NSMenuItem.separator(), at: 0)
            base.insertItem(item, at: 0)
        }
        return base
    }

    private func currentSelectedText() -> String {
        let range = selectedRange()
        guard range.length > 0 else { return "" }
        let ns = string as NSString
        guard NSMaxRange(range) <= ns.length else { return "" }
        return ns.substring(with: range).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    @objc private func handleQuoteSelection() {
        let selected = currentSelectedText()
        guard !selected.isEmpty else { return }
        onQuoteSelection?(selected)
    }
}

struct SelectableMarkdownRepresentable: NSViewRepresentable {
    let attributedText: NSAttributedString
    let knownCitations: Set<Int>
    let onCitationTap: ((Int) -> Void)?
    let onQuoteSelection: ((String) -> Void)?
    let searchQuery: String?
    let maxHighlightMatches: Int
    let renderCache: MarkdownRenderCache

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> SelectableMarkdownNSTextView {
        let tv = SelectableMarkdownNSTextView()
        tv.wantsLayer = true
        tv.layerContentsRedrawPolicy = .onSetNeedsDisplay
        tv.isEditable = false
        tv.isSelectable = true
        tv.drawsBackground = false
        tv.allowsUndo = false
        tv.isAutomaticLinkDetectionEnabled = false
        tv.isAutomaticDataDetectionEnabled = false
        tv.isAutomaticTextCompletionEnabled = false
        tv.isAutomaticSpellingCorrectionEnabled = false
        tv.isContinuousSpellCheckingEnabled = false
        tv.isGrammarCheckingEnabled = false
        tv.textContainerInset = .zero
        tv.textContainer?.lineFragmentPadding = 0
        tv.textContainer?.widthTracksTextView = true
        tv.isHorizontallyResizable = false
        tv.isVerticallyResizable = false
        tv.linkTextAttributes = [
            .foregroundColor: NSColor(FachuanColor.statusBlueFg),
            .cursor: NSCursor.pointingHand
        ]
        tv.delegate = context.coordinator
        tv.onQuoteSelection = onQuoteSelection
        context.coordinator.textView = tv
        // 首次内容同步统一由 `measureSize`（高度缓存命中也要先把内容放进新 NSTextView）与
        // `updateNSView` 触发；这里不再额外 `setAttributedString`，避免回收新建 Coordinator 时重复全文拷贝。
        context.coordinator.applySearchHighlight(in: tv, force: false)
        return tv
    }

    func updateNSView(_ tv: SelectableMarkdownNSTextView, context: Context) {
        context.coordinator.parent = self
        tv.onQuoteSelection = onQuoteSelection
        let contentChanged = context.coordinator.syncContentIfNeeded(attributedText, in: tv)
        context.coordinator.applySearchHighlight(in: tv, force: contentChanged)
    }

    func sizeThatFits(_ proposal: ProposedViewSize, nsView tv: SelectableMarkdownNSTextView, context: Context) -> CGSize? {
        context.coordinator.parent = self
        if let proposed = proposal.width {
            // SwiftUI 每轮布局都会用 width=0 探最小尺寸；直接 O(1) 返回，避免 return nil 触发 tv.fittingSize Auto Layout 求解。
            if proposed.isFinite, proposed <= 20 {
                return CGSize(width: max(0, proposed), height: 18)
            }
            let width = proposed.isFinite ? proposed : (tv.bounds.width > 20 ? tv.bounds.width : 680)
            return context.coordinator.measureSize(for: attributedText, in: tv, width: width)
        }
        let width = tv.bounds.width > 20 ? tv.bounds.width : 680
        return context.coordinator.measureSize(for: attributedText, in: tv, width: width)
    }

    @MainActor
    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: SelectableMarkdownRepresentable
        weak var textView: SelectableMarkdownNSTextView?
        private var syncTracker = AttributedDocumentSyncTracker()
        private var lastHighlightQuery: String = ""
        private var lastHighlightedLength = -1
        private var hasActiveHighlights = false
        /// 实际写入 `textStorage` 的次数（仅供单测钉住「首次必同步、同实例不重复 set」）。
        private(set) var contentApplyCount = 0

        init(_ parent: SelectableMarkdownRepresentable) { self.parent = parent }

        @discardableResult
        func syncContentIfNeeded(_ incoming: NSAttributedString, in tv: SelectableMarkdownNSTextView) -> Bool {
            guard syncTracker.shouldApply(incoming) else { return false }
            let previousSelection = tv.selectedRange()
            tv.textStorage?.setAttributedString(incoming)
            if previousSelection.length > 0, NSMaxRange(previousSelection) <= incoming.length {
                tv.setSelectedRange(previousSelection)
            }
            contentApplyCount += 1
            return true
        }

        func measureSize(for incoming: NSAttributedString, in tv: SelectableMarkdownNSTextView, width: CGFloat) -> CGSize {
            // 统一入口：即使 renderCache 命中历史高度，新回收创建的 NSTextView 也必须先拿到正文，
            // 否则会空白；同一缓存实例重复测量由 syncTracker 的 `===` 短路，不会重复 set。
            _ = syncContentIfNeeded(incoming, in: tv)
            if let cached = parent.renderCache.measuredHeight(for: incoming, width: width) {
                if let container = tv.textContainer, abs(container.containerSize.width - width) > 0.5 {
                    container.containerSize = NSSize(width: width, height: .greatestFiniteMagnitude)
                }
                syncTracker.recordHeight(cached, for: incoming, width: width)
                return CGSize(width: width, height: cached)
            }
            if let cached = syncTracker.cachedHeight(for: incoming, width: width) {
                parent.renderCache.recordMeasuredHeight(cached, for: incoming, width: width)
                return CGSize(width: width, height: cached)
            }
            guard let container = tv.textContainer, let layout = tv.layoutManager else {
                return CGSize(width: width, height: 20)
            }
            if abs(container.containerSize.width - width) > 0.5 {
                container.containerSize = NSSize(width: width, height: .greatestFiniteMagnitude)
            }
            layout.ensureLayout(for: container)
            let height = max(18, ceil(layout.usedRect(for: container).height) + 2)
            syncTracker.recordHeight(height, for: incoming, width: width)
            parent.renderCache.recordMeasuredHeight(height, for: incoming, width: width)
            return CGSize(width: width, height: height)
        }

        func applySearchHighlight(in textView: NSTextView, force: Bool) {
            let query = (parent.searchQuery ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            let length = textView.textStorage?.length ?? 0
            if query.isEmpty {
                guard hasActiveHighlights else {
                    lastHighlightQuery = ""
                    lastHighlightedLength = length
                    return
                }
                lastHighlightQuery = ""
                lastHighlightedLength = length
                hasActiveHighlights = false
                SearchHighlightRenderer.apply(ranges: [], to: textView)
                return
            }
            guard force || query != lastHighlightQuery || length != lastHighlightedLength else { return }
            lastHighlightQuery = query
            lastHighlightedLength = length
            let result = SearchMatchScanner.matches(
                in: textView.string,
                query: query,
                limit: parent.maxHighlightMatches
            )
            hasActiveHighlights = !result.ranges.isEmpty
            SearchHighlightRenderer.apply(ranges: result.ranges, to: textView)
        }

        func textView(_ textView: NSTextView, clickedOnLink link: Any, at charIndex: Int) -> Bool {
            let url: URL?
            if let direct = link as? URL { url = direct }
            else if let str = link as? String { url = URL(string: str) }
            else { url = nil }
            guard let url else { return true }
            if let citeNo = CitationView.citeNo(from: url, known: parent.knownCitations),
               let onCitationTap = parent.onCitationTap {
                onCitationTap(citeNo)
                return true
            }
            if url.scheme?.lowercased() == CitationView.citationScheme { return true }
            if let scheme = url.scheme?.lowercased(), ["http", "https"].contains(scheme) {
                NSWorkspace.shared.open(url)
                return true
            }
            return true
        }
    }
}
#elseif os(iOS)
final class SelectableMarkdownUITextView: UITextView {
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

struct SelectableMarkdownRepresentable: UIViewRepresentable {
    let attributedText: NSAttributedString
    let knownCitations: Set<Int>
    let onCitationTap: ((Int) -> Void)?
    let onQuoteSelection: ((String) -> Void)?
    let searchQuery: String?
    let maxHighlightMatches: Int
    let renderCache: MarkdownRenderCache

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIView(context: Context) -> SelectableMarkdownUITextView {
        let tv = SelectableMarkdownUITextView()
        tv.isEditable = false
        tv.isSelectable = true
        tv.isScrollEnabled = false
        tv.backgroundColor = .clear
        tv.textContainerInset = .zero
        tv.textContainer.lineFragmentPadding = 0
        tv.linkTextAttributes = [.foregroundColor: UIColor(FachuanColor.statusBlueFg)]
        tv.delegate = context.coordinator
        tv.onQuoteSelection = onQuoteSelection
        context.coordinator.textView = tv
        // 首次内容同步统一由 `measureSize` / `updateUIView` 触发，避免 makeUIView 里重复赋值。
        return tv
    }

    func updateUIView(_ tv: SelectableMarkdownUITextView, context: Context) {
        context.coordinator.parent = self
        tv.onQuoteSelection = onQuoteSelection
        context.coordinator.syncContentIfNeeded(attributedText, in: tv)
    }

    func sizeThatFits(_ proposal: ProposedViewSize, uiView tv: SelectableMarkdownUITextView, context: Context) -> CGSize? {
        context.coordinator.parent = self
        if let proposed = proposal.width {
            if proposed.isFinite, proposed <= 20 {
                return CGSize(width: max(0, proposed), height: 18)
            }
            let width = proposed.isFinite ? proposed : (tv.bounds.width > 20 ? tv.bounds.width : 340)
            return context.coordinator.measureSize(for: attributedText, in: tv, width: width)
        }
        let width = tv.bounds.width > 20 ? tv.bounds.width : 340
        return context.coordinator.measureSize(for: attributedText, in: tv, width: width)
    }

    @MainActor
    final class Coordinator: NSObject, UITextViewDelegate {
        var parent: SelectableMarkdownRepresentable
        weak var textView: SelectableMarkdownUITextView?
        private var syncTracker = AttributedDocumentSyncTracker()
        /// 实际写入 `attributedText` 的次数（仅供单测/调试钉住首次必同步、同实例不重复赋值）。
        private(set) var contentApplyCount = 0

        init(_ parent: SelectableMarkdownRepresentable) { self.parent = parent }

        func syncContentIfNeeded(_ incoming: NSAttributedString, in tv: SelectableMarkdownUITextView) {
            guard syncTracker.shouldApply(incoming) else { return }
            tv.attributedText = incoming
            contentApplyCount += 1
        }

        func measureSize(for incoming: NSAttributedString, in tv: SelectableMarkdownUITextView, width: CGFloat) -> CGSize {
            // 统一入口：高度缓存命中时新回收的 UITextView 也必须先拿到正文。
            syncContentIfNeeded(incoming, in: tv)
            if let cached = parent.renderCache.measuredHeight(for: incoming, width: width) {
                syncTracker.recordHeight(cached, for: incoming, width: width)
                return CGSize(width: width, height: cached)
            }
            if let cached = syncTracker.cachedHeight(for: incoming, width: width) {
                parent.renderCache.recordMeasuredHeight(cached, for: incoming, width: width)
                return CGSize(width: width, height: cached)
            }
            let fitted = max(18, ceil(tv.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude)).height) + 2)
            syncTracker.recordHeight(fitted, for: incoming, width: width)
            parent.renderCache.recordMeasuredHeight(fitted, for: incoming, width: width)
            return CGSize(width: width, height: fitted)
        }

        func textView(_ textView: UITextView, primaryActionFor textItem: UITextItem, defaultAction: UIAction) -> UIAction? {
            guard case .link(let url) = textItem.content else { return defaultAction }
            if let citeNo = CitationView.citeNo(from: url, known: parent.knownCitations),
               let onCitationTap = parent.onCitationTap {
                return UIAction { _ in onCitationTap(citeNo) }
            }
            if url.scheme?.lowercased() == CitationView.citationScheme {
                return UIAction { _ in }
            }
            if let scheme = url.scheme?.lowercased(), ["http", "https"].contains(scheme) {
                return defaultAction
            }
            return UIAction { _ in }
        }
    }
}
#endif
