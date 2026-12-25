// 长回答渲染纯函数与缓存：
// - `MarkdownRenderCache` 按「消息稳定 ID + 内容版本（FNV-1a hash）」缓存块级 parse，
//   流式只在旧文本前缀上重算变化尾部；未闭合围栏 / 尾部表格 / 尾列表 / 跨行强调
//   都留在重算窗口里，收尾 streaming=false 时全量校正，与一次性 parse 同义。
// - `MarkdownInline` 修中文标点后的 `**加粗**`（PIT-008）。
// - `MarkdownExport` / `MarkdownOutline` 提供表格 TSV 复制、代码复制与标题目录数据。
import Foundation
import SwiftUI
import FachuanKit

// MARK: - 块级 parse 缓存

final class MarkdownRenderCache: @unchecked Sendable {
    struct Statistics: Equatable {
        var fullParseCount = 0
        var incrementalParseCount = 0
        var hitCount = 0
        var evictionCount = 0
        var lastReusedBlockCount = 0
        var entryCount = 0
        var inlineParseCount = 0
        var inlineHitCount = 0
        var documentBuildCount = 0
        var documentHitCount = 0
        var codeHighlightBuildCount = 0
        var codeHighlightHitCount = 0
    }

    private struct InlineKey: Hashable {
        let source: String
        let known: Set<Int>
    }

    private struct InlineEntry {
        let value: AttributedString
        var lastUsed: UInt64
    }

    private struct DocumentEntry {
        let version: UInt64
        let known: Set<Int>
        let document: NSAttributedString
        var lastUsed: UInt64
    }

    private struct CodeHighlightKey: Hashable {
        let code: String
        let language: String
    }

    private struct CodeHighlightEntry {
        let value: AttributedString
        var lastUsed: UInt64
    }

    private struct HeightKey: Hashable {
        let docID: ObjectIdentifier
        let quantizedWidth: Int
    }

    private struct HeightEntry {
        let height: CGFloat
        var lastUsed: UInt64
    }

    private struct Entry {
        let text: String
        let streaming: Bool
        let lines: [String]
        let endedWithCR: Bool
        let blocks: [MarkdownParsedBlock]
        var lastUsed: UInt64

        var lineCount: Int { lines.count }
    }

    static let shared = MarkdownRenderCache()

    private let capacity: Int
    private let inlineCapacity: Int
    private let documentCapacity: Int
    private let codeHighlightCapacity: Int
    private let heightCapacity: Int
    private let lock = NSLock()
    private var entries: [String: Entry] = [:]
    private var inlineEntries: [InlineKey: InlineEntry] = [:]
    private var documentEntries: [String: DocumentEntry] = [:]
    private var codeHighlightEntries: [CodeHighlightKey: CodeHighlightEntry] = [:]
    private var heightEntries: [HeightKey: HeightEntry] = [:]
    private var tick: UInt64 = 0
    private var stats = Statistics()

    init(capacity: Int = 200) {
        self.capacity = max(1, capacity)
        self.inlineCapacity = max(64, capacity * 4)
        self.documentCapacity = max(16, capacity * 2)
        self.codeHighlightCapacity = max(32, capacity)
        self.heightCapacity = max(64, capacity * 4)
    }

    var statistics: Statistics {
        lock.lock()
        defer { lock.unlock() }
        var snapshot = stats
        snapshot.entryCount = entries.count
        return snapshot
    }

    /// 删除单条消息的缓存；消息被删除/替代时调用。
    func invalidate(_ stableID: String) {
        lock.lock()
        defer { lock.unlock() }
        entries.removeValue(forKey: stableID)
        let prefix = "\(stableID)#"
        var removedDocIDs: Set<ObjectIdentifier> = []
        documentEntries = documentEntries.filter { key, entry in
            if key.hasPrefix(prefix) {
                removedDocIDs.insert(ObjectIdentifier(entry.document))
                return false
            }
            return true
        }
        if !removedDocIDs.isEmpty {
            heightEntries = heightEntries.filter { !removedDocIDs.contains($0.key.docID) }
        }
    }

    /// 会话释放 / 退登时清空。
    func removeAll() {
        lock.lock()
        defer { lock.unlock() }
        entries.removeAll()
        inlineEntries.removeAll()
        documentEntries.removeAll()
        codeHighlightEntries.removeAll()
        heightEntries.removeAll()
    }

    /// 内容版本：确定性的 FNV-1a 64 位 hash（仅进程内缓存，不跨端）。
    static func contentVersion(_ text: String) -> UInt64 {
        var hash: UInt64 = 0xcbf2_9ce4_8422_2325
        for byte in text.utf8 {
            hash ^= UInt64(byte)
            hash = hash &* 0x0000_0100_0000_01b3
        }
        return hash
    }

    func blocks(for stableID: String, text: String, streaming: Bool = false) -> [MarkdownBlock] {
        lock.lock()
        defer { lock.unlock() }
        tick &+= 1

        if var entry = entries[stableID] {
            if entry.streaming == streaming, entry.text.utf8.count == text.utf8.count, entry.text == text {
                stats.hitCount += 1
                stats.lastReusedBlockCount = entry.blocks.count
                entry.lastUsed = tick
                entries[stableID] = entry
                return entry.blocks.map(\.block)
            }

            // 流式追加：仅对新增 suffix 做行切分并复用已闭合块，避免每 33ms 对全文 O(N) 重扫重分。
            if streaming, entry.streaming, text.utf8.count > entry.text.utf8.count, text.hasPrefix(entry.text) {
                let oldTextEndsWithNewline = entry.text.hasSuffix("\n")
                let reused = reusableBlockCount(in: entry, oldTextEndsWithNewline: oldTextEndsWithNewline)
                let suffixText = String(text.dropFirst(entry.text.count))
                let newLines = Self.appendNormalizedLines(
                    existing: entry.lines,
                    endedWithCR: entry.endedWithCR,
                    suffix: suffixText
                )
                let cutLine: Int
                if reused < entry.blocks.count {
                    cutLine = entry.blocks[reused].startLine
                } else {
                    cutLine = max(entry.lineCount - 1, 0)
                }
                let suffixLines = Array(newLines[min(cutLine, newLines.count)...])
                let suffix = MarkdownParser.parseLines(
                    suffixLines,
                    streaming: true,
                    lineOffset: cutLine
                )
                let merged = Array(entry.blocks.prefix(reused)) + suffix
                stats.incrementalParseCount += 1
                stats.lastReusedBlockCount = reused
                let updated = Entry(
                    text: text,
                    streaming: true,
                    lines: newLines,
                    endedWithCR: text.utf8.last == 0x0D,
                    blocks: merged,
                    lastUsed: tick
                )
                entries[stableID] = updated
                return merged.map(\.block)
            }
        }

        // 首次 / 收尾校正 / 非追加编辑：全量 parse。streaming=false 与一次性 parse 完全同义。
        let lines = MarkdownParser.normalizedLines(text)
        let parsed = FachuanLog.withInterval(PerfInterval.markdownParseFirst) {
            MarkdownParser.parseLines(lines, streaming: streaming, lineOffset: 0)
        }
        stats.fullParseCount += 1
        stats.lastReusedBlockCount = 0
        entries[stableID] = Entry(
            text: text,
            streaming: streaming,
            lines: lines,
            endedWithCR: text.utf8.last == 0x0D,
            blocks: parsed,
            lastUsed: tick
        )
        evictIfNeeded()
        return parsed.map(\.block)
    }

    /// O(delta) 增量拼接规范化行数组，与 `MarkdownParser.normalizedLines(old + suffix)` 严格等价（含跨片 `\r` + `\n`）。
    private static func appendNormalizedLines(
        existing: [String],
        endedWithCR: Bool,
        suffix: String
    ) -> [String] {
        var result = existing
        let suffixLines = MarkdownParser.normalizedLines(suffix)
        guard !result.isEmpty else { return suffixLines }
        if endedWithCR, suffix.hasPrefix("\n") {
            if result[result.count - 1].hasSuffix("\r") {
                result[result.count - 1].removeLast()
            }
            if suffixLines.count > 1 {
                result.append(contentsOf: suffixLines.dropFirst())
            } else {
                result.append("")
            }
            return result
        }
        result[result.count - 1] += suffixLines[0]
        if suffixLines.count > 1 {
            result.append(contentsOf: suffixLines.dropFirst())
        }
        return result
    }

    /// 行内 Markdown 解析 + `[Kn]` citation 链接缓存：`MarkdownContentView.body` 只查表，
    /// 未命中才走 Foundation 的 `AttributedString(markdown:)`（`MarkdownInline.parse`）。
    func inlineAttributed(_ source: String, knownCitations: Set<Int>) -> AttributedString {
        let key = InlineKey(source: source, known: knownCitations)
        lock.lock()
        if var entry = inlineEntries[key] {
            tick &+= 1
            entry.lastUsed = tick
            inlineEntries[key] = entry
            stats.inlineHitCount += 1
            lock.unlock()
            return entry.value
        }
        lock.unlock()

        let parsed = MarkdownInline.parse(source)
        let linked = MarkdownCitationLinker.linkCitations(in: parsed, known: knownCitations)

        lock.lock()
        tick &+= 1
        inlineEntries[key] = InlineEntry(value: linked, lastUsed: tick)
        stats.inlineParseCount += 1
        evictInlineEntriesIfNeeded()
        lock.unlock()
        return linked
    }

    /// 整段可拖选文档（`UnifiedMarkdownDocumentBuilder.build`）的结果缓存：
    /// 非流式正文按 `stableID + 内容版本 + citation 集合 + 片段序号` 命中，`body` 不再逐块重跑行内解析。
    func document(
        for stableID: String,
        version: UInt64,
        knownCitations: Set<Int>,
        sliceIndex: Int,
        build: () -> NSAttributedString
    ) -> NSAttributedString {
        let key = "\(stableID)#\(sliceIndex)"
        lock.lock()
        if let entry = documentEntries[key],
           entry.version == version,
           entry.known == knownCitations {
            tick &+= 1
            documentEntries[key]?.lastUsed = tick
            stats.documentHitCount += 1
            let cached = entry.document
            lock.unlock()
            return cached
        }
        lock.unlock()

        let built = build()

        lock.lock()
        tick &+= 1
        if let replaced = documentEntries[key] {
            let oldID = ObjectIdentifier(replaced.document)
            heightEntries = heightEntries.filter { $0.key.docID != oldID }
        }
        documentEntries[key] = DocumentEntry(
            version: version,
            known: knownCitations,
            document: built,
            lastUsed: tick
        )
        stats.documentBuildCount += 1
        evictDocumentEntriesIfNeeded()
        lock.unlock()
        return built
    }

    /// 跨 `LazyVStack` 复用周期的文档排版高度缓存：按 `(文档实例标识, 0.5pt 量化宽度)` 命中，
    /// 避免滚动反复创建 `NSTextView` / `Coordinator` 时同步重跑 `NSLayoutManager.ensureLayout`。
    func measuredHeight(for document: NSAttributedString, width: CGFloat) -> CGFloat? {
        guard width.isFinite, width > 0 else { return nil }
        let key = HeightKey(docID: ObjectIdentifier(document), quantizedWidth: Int((width * 2).rounded()))
        lock.lock()
        defer { lock.unlock() }
        guard var entry = heightEntries[key] else { return nil }
        tick &+= 1
        entry.lastUsed = tick
        heightEntries[key] = entry
        return entry.height
    }

    func recordMeasuredHeight(_ height: CGFloat, for document: NSAttributedString, width: CGFloat) {
        guard height > 0, width.isFinite, width > 0 else { return }
        let key = HeightKey(docID: ObjectIdentifier(document), quantizedWidth: Int((width * 2).rounded()))
        lock.lock()
        defer { lock.unlock() }
        tick &+= 1
        heightEntries[key] = HeightEntry(height: height, lastUsed: tick)
        evictHeightEntriesIfNeeded()
    }

    /// 代码块语法高亮缓存：流式/滚动重算 `body` 时同一代码块不再重复 tokenize。
    func highlightedCode(_ code: String, language: String) -> AttributedString {
        let key = CodeHighlightKey(code: code, language: language)
        lock.lock()
        if var entry = codeHighlightEntries[key] {
            tick &+= 1
            entry.lastUsed = tick
            codeHighlightEntries[key] = entry
            stats.codeHighlightHitCount += 1
            lock.unlock()
            return entry.value
        }
        lock.unlock()

        let highlighted = MarkdownSyntaxHighlighter.highlight(code, language: language)

        lock.lock()
        tick &+= 1
        codeHighlightEntries[key] = CodeHighlightEntry(value: highlighted, lastUsed: tick)
        stats.codeHighlightBuildCount += 1
        evictCodeHighlightEntriesIfNeeded()
        lock.unlock()
        return highlighted
    }

    /// 可复用块数：行号 < stableLimit 的行不会再被追加改写；位于 stableLimit 的末行
    /// 仍可能被续写，所以占用末行的块默认进重算窗口（标题/分割线/已闭合围栏除外）。
    private func reusableBlockCount(in entry: Entry, oldTextEndsWithNewline: Bool) -> Int {
        let blocks = entry.blocks
        guard !blocks.isEmpty else { return 0 }
        let stableLimit = max(entry.lineCount - 1, 0)
        var count = 0
        for (offset, parsed) in blocks.enumerated() {
            let isLast = offset == blocks.count - 1
            guard parsed.endLine <= stableLimit else { break }
            let terminatedBeforeMutableLine = parsed.endLine < stableLimit
            if terminatedBeforeMutableLine || !isLast || isNonExtendable(parsed, oldTextEndsWithNewline: oldTextEndsWithNewline) {
                count += 1
            } else {
                break
            }
        }
        // 尾部表格/未闭合围栏的识别依赖末行，可能把紧贴的上一段段落并回来；
        // 回退到该段落一起重算，避免旧块与全量 parse 不一致。
        if count < blocks.count, count > 0 {
            let next = blocks[count]
            let prev = blocks[count - 1]
            if prev.endLine == next.startLine, case .paragraph = prev.block {
                switch next.block {
                case .table:
                    count -= 1
                case .code:
                    if !oldTextEndsWithNewline { count -= 1 }
                default:
                    break
                }
            }
        }
        return count
    }

    private func isNonExtendable(_ parsed: MarkdownParsedBlock, oldTextEndsWithNewline: Bool) -> Bool {
        guard oldTextEndsWithNewline else { return false }
        switch parsed.block {
        case .heading, .divider:
            return true
        case .code:
            return parsed.closedFence
        default:
            return false
        }
    }

    /// 上限淘汰：容量满时逐出最久未使用的条目。
    private func evictIfNeeded() {
        while entries.count > capacity {
            guard let victim = entries.min(by: { $0.value.lastUsed < $1.value.lastUsed })?.key else { break }
            entries.removeValue(forKey: victim)
            stats.evictionCount += 1
        }
    }

    private func evictInlineEntriesIfNeeded() {
        while inlineEntries.count > inlineCapacity {
            guard let victim = inlineEntries.min(by: { $0.value.lastUsed < $1.value.lastUsed })?.key else { break }
            inlineEntries.removeValue(forKey: victim)
        }
    }

    private func evictDocumentEntriesIfNeeded() {
        while documentEntries.count > documentCapacity {
            guard let victim = documentEntries.min(by: { $0.value.lastUsed < $1.value.lastUsed }) else { break }
            let docID = ObjectIdentifier(victim.value.document)
            documentEntries.removeValue(forKey: victim.key)
            heightEntries = heightEntries.filter { $0.key.docID != docID }
        }
    }

    private func evictHeightEntriesIfNeeded() {
        while heightEntries.count > heightCapacity {
            guard let victim = heightEntries.min(by: { $0.value.lastUsed < $1.value.lastUsed })?.key else { break }
            heightEntries.removeValue(forKey: victim)
        }
    }

    private func evictCodeHighlightEntriesIfNeeded() {
        while codeHighlightEntries.count > codeHighlightCapacity {
            guard let victim = codeHighlightEntries.min(by: { $0.value.lastUsed < $1.value.lastUsed })?.key else { break }
            codeHighlightEntries.removeValue(forKey: victim)
        }
    }
}

// MARK: - 行内强调（PIT-008）

enum MarkdownInline {
    static let sentinel: Character = "\u{E000}"

    /// 在 CJK 标点与 `*` 之间插入私用区哨兵，让 CommonMark 的 flanking 规则把
    /// `**原告：**张三` 按字母边界闭合；行内代码内不插，`_` 不处理。
    static func prepare(_ source: String) -> String {
        let characters = Array(source)
        var output = ""
        output.reserveCapacity(characters.count)
        var index = 0
        while index < characters.count {
            if characters[index] == "`" {
                var run = 1
                while index + run < characters.count, characters[index + run] == "`" { run += 1 }
                var scan = index + run
                var closingIndex: Int?
                while scan < characters.count {
                    if characters[scan] == "`" {
                        var closingRun = 1
                        while scan + closingRun < characters.count, characters[scan + closingRun] == "`" { closingRun += 1 }
                        if closingRun == run {
                            closingIndex = scan
                            break
                        }
                        scan += closingRun
                    } else {
                        scan += 1
                    }
                }
                if let closingIndex {
                    output.append(contentsOf: characters[index..<(closingIndex + run)])
                    index = closingIndex + run
                } else {
                    output.append(contentsOf: characters[index..<(index + run)])
                    index += run
                }
                continue
            }
            if characters[index] == "*" {
                var run = 1
                while index + run < characters.count, characters[index + run] == "*" { run += 1 }
                if index > 0, isCJKPunctuation(characters[index - 1]) {
                    output.append(sentinel)
                }
                output.append(contentsOf: characters[index..<(index + run)])
                if index + run < characters.count, isCJKPunctuation(characters[index + run]) {
                    output.append(sentinel)
                }
                index += run
                continue
            }
            output.append(characters[index])
            index += 1
        }
        return output
    }

    static func parse(_ source: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        let parsed = (try? AttributedString(markdown: prepare(source), options: options)) ?? AttributedString(source)
        return stripSentinel(from: parsed)
    }

    static func stripSentinel(_ text: String) -> String {
        text.replacingOccurrences(of: String(sentinel), with: "")
    }

    static func stripSentinel(from source: AttributedString) -> AttributedString {
        let marker = String(sentinel)
        var output = AttributedString()
        for run in source.runs {
            let text = String(source[run.range].characters)
            let cleaned = text.contains(marker) ? text.replacingOccurrences(of: marker, with: "") : text
            var piece = AttributedString(cleaned)
            piece.mergeAttributes(run.attributes)
            output += piece
        }
        return output
    }

    static func isCJKPunctuation(_ character: Character) -> Bool {
        guard character.unicodeScalars.count == 1, let scalar = character.unicodeScalars.first else { return false }
        switch scalar.value {
        case 0x2010...0x2027,
             0x3000...0x303F,
             0xFE10...0xFE1F,
             0xFE30...0xFE4F,
             0xFF01...0xFF0F,
             0xFF1A...0xFF20,
             0xFF3B...0xFF40,
             0xFF5B...0xFF65:
            return true
        default:
            return false
        }
    }
}

// MARK: - 导出纯函数（表格 TSV / 代码复制）

enum MarkdownExport {
    static func tableTSV(header: [String], rows: [[String]]) -> String {
        let columnCount = max(header.count, rows.map(\.count).max() ?? 0)
        let allRows = [header] + rows
        return allRows.map { row in
            (0..<columnCount).map { column in
                sanitizeCell(column < row.count ? row[column] : "")
            }.joined(separator: "\t")
        }.joined(separator: "\n")
    }

    static func tableTSV(from block: MarkdownBlock) -> String? {
        guard case .table(let header, let rows) = block else { return nil }
        return tableTSV(header: header, rows: rows)
    }

    static func sanitizeCell(_ value: String) -> String {
        value
            .replacingOccurrences(of: "\t", with: " ")
            .replacingOccurrences(of: "\r\n", with: " ")
            .replacingOccurrences(of: "\n", with: " ")
    }

    static func codeCopyText(from block: MarkdownBlock) -> String? {
        guard case .code(_, let content) = block else { return nil }
        return content
    }

    static func codeLanguage(from block: MarkdownBlock) -> String? {
        guard case .code(let language, _) = block else { return nil }
        return language
    }
}

// MARK: - 长文标题目录

struct MarkdownHeading: Equatable, Identifiable {
    let blockIndex: Int
    let level: Int
    let title: String

    var id: String { MarkdownOutline.anchorID(blockIndex: blockIndex) }
}

enum MarkdownOutline {
    static func anchorID(blockIndex: Int) -> String {
        "md-heading-\(blockIndex)"
    }

    static func headings(in blocks: [MarkdownBlock]) -> [MarkdownHeading] {
        blocks.enumerated().compactMap { index, block in
            guard case .heading(let level, let title) = block else { return nil }
            return MarkdownHeading(blockIndex: index, level: level, title: title)
        }
    }
}

// MARK: - 环境注入

struct MarkdownRenderCacheKey: EnvironmentKey {
    static let defaultValue: MarkdownRenderCache = .shared
}

extension EnvironmentValues {
    var markdownRenderCache: MarkdownRenderCache {
        get { self[MarkdownRenderCacheKey.self] }
        set { self[MarkdownRenderCacheKey.self] = newValue }
    }
}
