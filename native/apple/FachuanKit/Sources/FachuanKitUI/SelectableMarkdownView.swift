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
    static func build(
        blocks: [MarkdownBlock],
        knownCitations: Set<Int>
    ) -> NSAttributedString {
        let output = NSMutableAttributedString()
        for (idx, block) in blocks.enumerated() {
            if idx > 0 {
                output.append(NSAttributedString(string: "\n", attributes: [
                    .font: platformFont(size: 6, weight: .regular)
                ]))
            }
            switch block {
            case .heading(let level, let content):
                let size: CGFloat = level == 1 ? 18 : (level == 2 ? 14 : 13)
                let attr = inlineNSAttributed(content, fontSize: size, weight: .semibold, color: foregroundPlatformColor, known: knownCitations)
                applyParagraphStyle(to: attr, lineSpacing: 4, paragraphSpacing: 6)
                output.append(attr)

            case .paragraph(let content):
                let attr = inlineNSAttributed(content, fontSize: 13, weight: .regular, color: foregroundPlatformColor, known: knownCitations)
                applyParagraphStyle(to: attr, lineSpacing: 4, paragraphSpacing: 6)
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
                        .font: platformFont(size: 13, weight: .regular),
                        .foregroundColor: mutedPlatformColor
                    ])
                    line.append(inlineNSAttributed(parsed.text, fontSize: 13, weight: .regular, color: foregroundPlatformColor, known: knownCitations))
                    if itemIdx < items.count - 1 {
                        line.append(NSAttributedString(string: "\n"))
                    }
                    let indent = CGFloat(parsed.indentLevel) * 16
                    applyParagraphStyle(to: line, lineSpacing: 4, paragraphSpacing: 3, headIndent: 14 + indent, firstLineHeadIndent: indent)
                    output.append(line)
                }

            case .numbered(let items):
                for (itemIdx, item) in items.enumerated() {
                    let prefix = NSMutableAttributedString(string: "\(itemIdx + 1). ", attributes: [
                        .font: platformFont(size: 13, weight: .regular),
                        .foregroundColor: mutedPlatformColor
                    ])
                    prefix.append(inlineNSAttributed(item, fontSize: 13, weight: .regular, color: foregroundPlatformColor, known: knownCitations))
                    if itemIdx < items.count - 1 {
                        prefix.append(NSAttributedString(string: "\n"))
                    }
                    applyParagraphStyle(to: prefix, lineSpacing: 4, paragraphSpacing: 3, headIndent: 18, firstLineHeadIndent: 0)
                    output.append(prefix)
                }

            case .quote(let content):
                let attr = inlineNSAttributed(content, fontSize: 13, weight: .regular, color: mutedPlatformColor, known: knownCitations)
                applyParagraphStyle(to: attr, lineSpacing: 4, paragraphSpacing: 6, headIndent: 12, firstLineHeadIndent: 12)
                output.append(attr)

            case .math(let formula):
                let attr = NSMutableAttributedString(string: formula, attributes: [
                    .font: monospacedPlatformFont(size: 12.5),
                    .foregroundColor: foregroundPlatformColor
                ])
                applyParagraphStyle(to: attr, lineSpacing: 4, paragraphSpacing: 6, headIndent: 10, firstLineHeadIndent: 10)
                output.append(attr)

            case .divider:
                let attr = NSMutableAttributedString(string: "──────────", attributes: [
                    .font: platformFont(size: 11, weight: .regular),
                    .foregroundColor: mutedPlatformColor
                ])
                output.append(attr)

            case .code, .table:
                break
            }
        }
        return output
    }

    private static func inlineNSAttributed(
        _ source: String,
        fontSize: CGFloat,
        weight: PlatformFontWeight,
        color: PlatformColor,
        known: Set<Int>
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
                    attrs[.font] = monospacedPlatformFont(size: max(11, fontSize - 1))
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

/// 跨平台可跨段划词的原生 Markdown 文本视图：支持「选中即引用到输入框」与 `[Kn]` 链接点击。
struct SelectableMarkdownView: View {
    let attributedText: NSAttributedString
    let knownCitations: Set<Int>
    let onCitationTap: ((Int) -> Void)?
    let onQuoteSelection: ((String) -> Void)?

    @State private var measuredHeight: CGFloat = 20

    var body: some View {
        SelectableMarkdownRepresentable(
            attributedText: attributedText,
            knownCitations: knownCitations,
            onCitationTap: onCitationTap,
            onQuoteSelection: onQuoteSelection,
            onHeightChange: { height in
                if abs(height - measuredHeight) > 0.5 {
                    measuredHeight = height
                }
            }
        )
        .frame(maxWidth: .infinity, alignment: .leading)
        .frame(height: max(18, measuredHeight))
    }
}

#if os(macOS)
private final class SelectableMarkdownNSTextView: NSTextView {
    var onQuoteSelection: ((String) -> Void)?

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

private struct SelectableMarkdownRepresentable: NSViewRepresentable {
    let attributedText: NSAttributedString
    let knownCitations: Set<Int>
    let onCitationTap: ((Int) -> Void)?
    let onQuoteSelection: ((String) -> Void)?
    let onHeightChange: (CGFloat) -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> SelectableMarkdownNSTextView {
        let tv = SelectableMarkdownNSTextView()
        tv.isEditable = false
        tv.isSelectable = true
        tv.drawsBackground = false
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
        tv.textStorage?.setAttributedString(attributedText)
        context.coordinator.textView = tv
        context.coordinator.reportHeightSoon()
        return tv
    }

    func updateNSView(_ tv: SelectableMarkdownNSTextView, context: Context) {
        context.coordinator.parent = self
        tv.onQuoteSelection = onQuoteSelection
        if tv.attributedString() != attributedText {
            let previousSelection = tv.selectedRange()
            tv.textStorage?.setAttributedString(attributedText)
            if NSMaxRange(previousSelection) <= attributedText.length {
                tv.setSelectedRange(previousSelection)
            }
        }
        context.coordinator.reportHeightSoon()
    }

    @MainActor
    final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: SelectableMarkdownRepresentable
        weak var textView: SelectableMarkdownNSTextView?
        private var lastHeight: CGFloat = 0

        init(_ parent: SelectableMarkdownRepresentable) { self.parent = parent }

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

        func reportHeightSoon() {
            Task { @MainActor [weak self] in self?.reportHeight() }
        }

        private func reportHeight() {
            guard let tv = textView, let container = tv.textContainer, let layout = tv.layoutManager else { return }
            let width = tv.bounds.width
            guard width > 20 else { return }
            if abs(container.containerSize.width - width) > 0.5 {
                container.containerSize = NSSize(width: width, height: .greatestFiniteMagnitude)
            }
            layout.ensureLayout(for: container)
            let height = ceil(layout.usedRect(for: container).height) + 2
            guard abs(height - lastHeight) > 0.5 else { return }
            lastHeight = height
            parent.onHeightChange(height)
        }
    }
}
#elseif os(iOS)
private final class SelectableMarkdownUITextView: UITextView {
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

private struct SelectableMarkdownRepresentable: UIViewRepresentable {
    let attributedText: NSAttributedString
    let knownCitations: Set<Int>
    let onCitationTap: ((Int) -> Void)?
    let onQuoteSelection: ((String) -> Void)?
    let onHeightChange: (CGFloat) -> Void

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
        tv.attributedText = attributedText
        context.coordinator.textView = tv
        context.coordinator.reportHeightSoon()
        return tv
    }

    func updateUIView(_ tv: SelectableMarkdownUITextView, context: Context) {
        context.coordinator.parent = self
        tv.onQuoteSelection = onQuoteSelection
        if tv.attributedText != attributedText {
            tv.attributedText = attributedText
        }
        context.coordinator.reportHeightSoon()
    }

    @MainActor
    final class Coordinator: NSObject, UITextViewDelegate {
        var parent: SelectableMarkdownRepresentable
        weak var textView: SelectableMarkdownUITextView?
        private var lastHeight: CGFloat = 0

        init(_ parent: SelectableMarkdownRepresentable) { self.parent = parent }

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

        func reportHeightSoon() {
            Task { @MainActor [weak self] in self?.reportHeight() }
        }

        private func reportHeight() {
            guard let tv = textView else { return }
            let width = tv.bounds.width
            guard width > 20 else { return }
            let fitted = ceil(tv.sizeThatFits(CGSize(width: width, height: .greatestFiniteMagnitude)).height) + 2
            guard abs(fitted - lastHeight) > 0.5 else { return }
            lastHeight = fitted
            parent.onHeightChange(fitted)
        }
    }
}
#endif
