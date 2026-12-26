// 长回答渲染纯函数与缓存：
// - `MarkdownRenderCache` 按「消息稳定 ID + 内容版本（FNV-1a hash）」缓存块级 parse，
//   流式只在旧文本前缀上重算变化尾部；未闭合围栏 / 尾部表格 / 尾列表 / 跨行强调
//   都留在重算窗口里，收尾 streaming=false 时全量校正，与一次性 parse 同义。
// - `MarkdownInline` 修中文标点后的 `**加粗**`（PIT-008）。
// - `MarkdownExport` / `MarkdownOutline` 提供表格 TSV 复制、代码复制与标题目录数据。
import Foundation
import SwiftUI
import FachuanKit

// MARK: - 稳定内容 hash（FNV-1a 64）

/// 进程内稳定 hash：既用于消息内容版本，也用于块内容 hash（Equatable 视图 O(1) 跳过未变块）。
/// 不跨进程持久化，避免 `Hasher` 每进程随机导致测试不可断言；FNV-1a 字节流可增量续算。
enum MarkdownStableHash {
    static let offsetBasis: UInt64 = 0xcbf2_9ce4_8422_2325
    static let prime: UInt64 = 0x0000_0100_0000_01b3

    struct State {
        var value: UInt64 = 0xcbf2_9ce4_8422_2325

        @inline(__always)
        mutating func mixByte(_ byte: UInt8) {
            value ^= UInt64(byte)
            value = value &* 0x0000_0100_0000_01b3
        }

        /// 小端 8 字节编码；用于在结构字段之间加入无歧义边界。
        mutating func mixInt(_ number: Int) {
            var remaining = UInt64(bitPattern: Int64(number))
            for _ in 0..<8 {
                mixByte(UInt8(truncatingIfNeeded: remaining))
                remaining >>= 8
            }
        }

        /// 字符串内容 + 合法 UTF-8 不可能出现的 0xFF 终止符。
        mutating func mixString(_ text: String) {
            for byte in text.utf8 { mixByte(byte) }
            mixByte(0xFF)
        }

        mutating func mixStrings(_ strings: [String]) {
            mixInt(strings.count)
            for string in strings { mixString(string) }
        }

        mutating func mixRows(_ rows: [[String]]) {
            mixInt(rows.count)
            for row in rows { mixStrings(row) }
        }
    }

    static func hash(_ text: String) -> UInt64 {
        var state = State()
        for byte in text.utf8 { state.mixByte(byte) }
        return state.value
    }

    /// FNV-1a 可增量续算：`extending(hash(a), with: b) == hash(a + b)`（字节前缀一致时成立）。
    static func extending(_ base: UInt64, with text: String) -> UInt64 {
        var state = State(value: base)
        for byte in text.utf8 { state.mixByte(byte) }
        return state.value
    }
}

/// 单次取块的只读快照：
/// - `blocks` 直接携带 `contentHash`，流式每帧不再 `merged.map(\.block)` 全量重建；
/// - `version` 是整段文本的 FNV-1a 版本号，非流式文档缓存直接复用，避免 body 每轮重算全文 hash。
struct MarkdownRenderSnapshot {
    let blocks: [MarkdownParsedBlock]
    let version: UInt64
}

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
        let textScale: Int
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
        var text: String
        var byteCount: Int
        let streaming: Bool
        var lines: [String]
        var endedWithCR: Bool
        var blocks: [MarkdownParsedBlock]
        var version: UInt64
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
        MarkdownStableHash.hash(text)
    }

    /// 兼容旧调用（单测 / 非渲染路径）：返回纯块数组；UI 热路径请用 `snapshot(for:)` 直接取带 hash 的解析块。
    func blocks(for stableID: String, text: String, streaming: Bool = false) -> [MarkdownBlock] {
        snapshot(for: stableID, text: text, streaming: streaming).blocks.map(\.block)
    }

    /// 取当前帧的块快照（带 contentHash 与全文版本号）：
    /// - 同帧复读：先比缓存的 UTF-8 字节数（O(1)），长度一致才做一次 `==` 确认命中；
    /// - 流式追加：按 UTF-8 字节前缀（`memcmp`）确认旧全文未变，直接进增量分支，不再做 `entry.text == text` 全文比较；
    /// - 非流式：仍要求精确相等才命中，收尾/编辑一律全量 parse 校正；
    /// - 命中/增量直接返回 entry 自身存储的 `[MarkdownParsedBlock]`（带 contentHash），不再每帧 `map(\.block)` 重建数组。
    func snapshot(for stableID: String?, text: String, streaming: Bool = false) -> MarkdownRenderSnapshot {
        let key: String
        let precomputedVersion: UInt64?
        if let stableID {
            key = stableID
            precomputedVersion = nil
        } else {
            let version = Self.contentVersion(text)
            key = "anon-\(version)"
            precomputedVersion = version
        }

        lock.lock()
        defer { lock.unlock() }
        tick &+= 1

        if var entry = entries.removeValue(forKey: key) {
            let incomingByteCount = text.utf8.count
            let entryByteCount = entry.byteCount

            if entry.streaming == streaming {
                // 同长度：只有精确相等才算命中（非流式重复请求、流式同帧复读都走这里）。
                if incomingByteCount == entryByteCount {
                    if entry.text == text {
                        stats.hitCount += 1
                        stats.lastReusedBlockCount = entry.blocks.count
                        entry.lastUsed = tick
                        entries[key] = entry
                        return MarkdownRenderSnapshot(blocks: entry.blocks, version: entry.version)
                    }
                } else if streaming, incomingByteCount > entryByteCount,
                          Self.utf8HasPrefix(text, prefix: entry.text) {
                    // 流式追加：仅对新增 suffix 做行切分并复用已闭合块，避免每 33ms 对全文 O(N) 重扫重分。
                    let oldTextEndsWithNewline = entry.text.hasSuffix("\n")
                    let reused = reusableBlockCount(in: entry, oldTextEndsWithNewline: oldTextEndsWithNewline)
                    let suffixText = Self.utf8Suffix(of: text, droppingByteCount: entryByteCount)
                    let cutLine: Int
                    if reused < entry.blocks.count {
                        cutLine = entry.blocks[reused].startLine
                    } else {
                        cutLine = max(entry.lineCount - 1, 0)
                    }
                    // 原地改写 entry.lines / entry.blocks（removeValue 后本地 entry 独占缓冲，避免每帧 COW 全量拷贝）。
                    Self.appendNormalizedLines(
                        existing: &entry.lines,
                        endedWithCR: entry.endedWithCR,
                        suffix: suffixText
                    )
                    let suffixLines = Array(entry.lines[min(cutLine, entry.lines.count)...])
                    let suffix = MarkdownParser.parseLines(
                        suffixLines,
                        streaming: true,
                        lineOffset: cutLine
                    )
                    if reused < entry.blocks.count {
                        entry.blocks.removeSubrange(reused...)
                    }
                    entry.blocks.append(contentsOf: suffix)
                    entry.text = text
                    entry.byteCount = incomingByteCount
                    entry.endedWithCR = text.utf8.last == 0x0D
                    entry.version = MarkdownStableHash.extending(entry.version, with: suffixText)
                    entry.lastUsed = tick
                    stats.incrementalParseCount += 1
                    stats.lastReusedBlockCount = reused
                    let snapshot = MarkdownRenderSnapshot(blocks: entry.blocks, version: entry.version)
                    entries[key] = entry
                    return snapshot
                }
            }
            // 未命中且不满足增量：旧 entry 已移除，走下方全量 parse 覆盖。
        }

        // 首次 / 收尾校正 / 非追加编辑：全量 parse。streaming=false 与一次性 parse 完全同义。
        let lines = MarkdownParser.normalizedLines(text)
        let parsed = FachuanLog.withInterval(PerfInterval.markdownParseFirst) {
            MarkdownParser.parseLines(lines, streaming: streaming, lineOffset: 0)
        }
        let version = precomputedVersion ?? Self.contentVersion(text)
        stats.fullParseCount += 1
        stats.lastReusedBlockCount = 0
        entries[key] = Entry(
            text: text,
            byteCount: text.utf8.count,
            streaming: streaming,
            lines: lines,
            endedWithCR: text.utf8.last == 0x0D,
            blocks: parsed,
            version: version,
            lastUsed: tick
        )
        evictIfNeeded()
        return MarkdownRenderSnapshot(blocks: parsed, version: version)
    }

    /// UTF-8 字节级前缀判定：流式追加以字节前缀为准（避免 String 字符规范等价比较与额外扫描）。
    /// 调用方已保证 `text` 的字节数 > `prefix` 的字节数。
    private static func utf8HasPrefix(_ text: String, prefix: String) -> Bool {
        let prefixCount = prefix.utf8.count
        guard prefixCount > 0 else { return true }
        var fastResult: Bool?
        prefix.utf8.withContiguousStorageIfAvailable { prefixBuffer in
            text.utf8.withContiguousStorageIfAvailable { textBuffer in
                if let prefixBase = prefixBuffer.baseAddress, let textBase = textBuffer.baseAddress {
                    fastResult = memcmp(textBase, prefixBase, prefixCount) == 0
                }
            }
        }
        if let fastResult { return fastResult }
        return text.utf8.starts(with: prefix.utf8)
    }

    /// 按 UTF-8 字节偏移取 suffix（O(delta)）：避免 `text.dropFirst(entry.text.count)` 的 O(n) 字符计数，
    /// 也避免跨片 CRLF 被 Swift 字符簇吞掉导致丢换行。
    private static func utf8Suffix(of text: String, droppingByteCount offset: Int) -> String {
        guard offset > 0 else { return text }
        if let suffix = text.utf8.withContiguousStorageIfAvailable({ buffer -> String in
            guard offset <= buffer.count else { return "" }
            return String(decoding: buffer[offset...], as: UTF8.self)
        }) {
            return suffix
        }
        let utf8 = text.utf8
        guard let start = utf8.index(utf8.startIndex, offsetBy: offset, limitedBy: utf8.endIndex) else {
            return ""
        }
        return String(decoding: utf8[start...], as: UTF8.self)
    }

    /// O(delta) 增量拼接规范化行数组，与 `MarkdownParser.normalizedLines(old + suffix)` 严格等价（含跨片 `\r` + `\n`）。
    private static func appendNormalizedLines(
        existing: inout [String],
        endedWithCR: Bool,
        suffix: String
    ) {
        let suffixLines = MarkdownParser.normalizedLines(suffix)
        guard !existing.isEmpty else {
            existing = suffixLines
            return
        }
        if endedWithCR, suffix.hasPrefix("\n") {
            if existing[existing.count - 1].hasSuffix("\r") {
                existing[existing.count - 1].removeLast()
            }
            if suffixLines.count > 1 {
                existing.append(contentsOf: suffixLines.dropFirst())
            } else {
                existing.append("")
            }
            return
        }
        existing[existing.count - 1] += suffixLines[0]
        if suffixLines.count > 1 {
            existing.append(contentsOf: suffixLines.dropFirst())
        }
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
    /// 非流式正文按 `stableID + 内容版本 + citation 集合 + 片段序号 + 字号倍率` 命中，`body` 不再逐块重跑行内解析。
    /// `textScale` 拼接进缓存键：界面字号 1.0→1.6 切换必须重建 NSAttributedString，不能复用旧字号文档。
    func document(
        for stableID: String,
        version: UInt64,
        knownCitations: Set<Int>,
        sliceIndex: Int,
        textScale: CGFloat = FachuanTextScale.defaultValue,
        build: () -> NSAttributedString
    ) -> NSAttributedString {
        let scaleBucket = Int((FachuanTextScale.clamped(textScale) * 1000).rounded())
        let key = "\(stableID)#\(sliceIndex)#s\(scaleBucket)"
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
    /// `textScale` 纳入缓存键：字号切换后高亮结果的 `.font` 属性也必须是新字号。
    func highlightedCode(
        _ code: String,
        language: String,
        textScale: CGFloat = FachuanTextScale.defaultValue
    ) -> AttributedString {
        let scaleBucket = Int((FachuanTextScale.clamped(textScale) * 1000).rounded())
        let key = CodeHighlightKey(code: code, language: language, textScale: scaleBucket)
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

        let highlighted = Self.scaledHighlight(
            MarkdownSyntaxHighlighter.highlight(code, language: language),
            textScale: textScale
        )

        lock.lock()
        tick &+= 1
        codeHighlightEntries[key] = CodeHighlightEntry(value: highlighted, lastUsed: tick)
        stats.codeHighlightBuildCount += 1
        evictCodeHighlightEntriesIfNeeded()
        lock.unlock()
        return highlighted
    }

    /// 高亮结果的代码字号基准为 12pt（与 `FachuanType.small` 同值）；非 1.0 倍率时按 token 权重同步缩放。
    /// 高亮器本体不动，1.0 时原样返回（保住既有逐属性视觉）。
    static func scaledHighlight(_ highlighted: AttributedString, textScale: CGFloat) -> AttributedString {
        let applied = textScale.isFinite ? textScale : FachuanTextScale.defaultValue
        guard abs(applied - FachuanTextScale.defaultValue) >= 0.0001 else { return highlighted }
        let baseSize = FachuanType.scaledSize(baseSize: 12, textScale: applied)
        var result = AttributedString()
        for run in highlighted.runs {
            var piece = AttributedString(String(highlighted[run.range].characters))
            piece.mergeAttributes(run.attributes)
            let isKeyword = run.foregroundColor == FachuanColor.statusPurpleFg
            piece.font = .system(
                size: baseSize,
                weight: isKeyword ? .semibold : .regular,
                design: .monospaced
            )
            result += piece
        }
        return result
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
