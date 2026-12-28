import Compression
import Foundation
// MARK: - 修订提议与错误
/// 一条可直接写入 Word 修订模式的改动。`original` 为空=纯新增（插到文末段落），`replacement` 为空=纯删除；
/// 修订原文须完整落在同一个 `<w:p>` 段落内（与 DraftMergeEngine 段落锚同口径）。
public struct DocxRevisionProposal: Equatable, Sendable {
    public let original: String; public let replacement: String; public let reason: String
    public init(original: String, replacement: String, reason: String = "") { self.original = original; self.replacement = replacement; self.reason = reason }
}
public enum DocxTrackChangesExporterError: Error, Equatable, Sendable, LocalizedError {
    case invalidArchive, unsupportedCompressionMethod(UInt16), decompressionFailed, missingDocumentPart, missingParagraph
    case revisionNotLocatable(Int), overlappingRevisions(Int)
    public var errorDescription: String? {
        switch self {
        case .invalidArchive: return "不是有效的 .docx 压缩包"
        case .unsupportedCompressionMethod(let method): return "不支持的 ZIP 压缩方式（\(method)）"
        case .decompressionFailed: return "DOCX 压缩内容解压失败"
        case .missingDocumentPart: return "DOCX 缺少 word/document.xml"
        case .missingParagraph: return "DOCX 正文没有可用段落"
        case .revisionNotLocatable(let index): return "第 \(index + 1) 条修订无法在原件段落中定位"
        case .overlappingRevisions(let index): return "第 \(index + 1) 条修订与已应用修订范围重叠"
        }
    }
}
/// 零第三方依赖的标准 Word 红线修订（Track Changes）`.docx` 导出器：原件 `.docx`（或内置法律公文母版）→
/// 重打包合规 ZIP（STORE），在 `word/document.xml` 匹配段落写入 `<w:del>`（`<w:delText>`）+ `<w:ins>`，
/// 带 `reason` 时写入 `word/comments.xml` 并补齐内容类型与关系。
public enum DocxTrackChangesExporter {
    public static let defaultAuthor = "法穿SI Copilot"
    private static let wordNS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    private static let officeRelNS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    private static let packageRelNS = "http://schemas.openxmlformats.org/package/2006/relationships", contentTypesNS = "http://schemas.openxmlformats.org/package/2006/content-types"
    private static let commentsContentType = "application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml", commentsRelType = "\(officeRelNS)/comments"
    private static let xmlHeader = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?>\n"
    // MARK: 公共入口
    /// 把 `DraftPreview` 中所有「已采纳」条目映射为修订提议（未决 / 保留 / 冲突不进入红线条）。
    public static func proposals(from preview: DraftPreview) -> [DocxRevisionProposal] {
        preview.items.filter(\.isApplied).map {
            DocxRevisionProposal(original: $0.proposal.original, replacement: $0.appliedCandidate ?? $0.proposal.candidate, reason: $0.proposal.reason)
        }
    }
    public static func proposals(from artifact: DraftArtifact) -> [DocxRevisionProposal] { proposals(from: artifact.mergedPreview()) }
    /// 基于原件 `.docx`（`nil` 时使用内置法律公文母版）导出带红线修订与批注的 `.docx`。
    public static func export(originalDocx: Data?, proposals: [DocxRevisionProposal], author: String = defaultAuthor, date: Date = Date()) throws -> Data {
        try exportPackage(originalDocx: originalDocx, templateBody: nil, proposals: proposals, author: author, date: date)
    }
    public static func exportFromDraftPreview(_ preview: DraftPreview, originalDocx: Data? = nil, author: String = defaultAuthor, date: Date = Date()) throws -> Data {
        try exportPackage(originalDocx: originalDocx, templateBody: preview.original, proposals: proposals(from: preview), author: author, date: date)
    }
    private static func exportPackage(originalDocx: Data?, templateBody: String?, proposals: [DocxRevisionProposal], author: String, date: Date) throws -> Data {
        let dateText = isoDate(date)
        let authorName = author.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? defaultAuthor : author
        var entries: [ArchiveEntry]
        if let originalDocx { entries = try unzipEntries(originalDocx) } else {
            entries = templateEntries(bodyText: templateBody ?? proposals.map { $0.original.isEmpty ? "" : $0.original }.joined(separator: "\n"), date: dateText)
        }
        guard let documentIndex = entries.firstIndex(where: { $0.name == "word/document.xml" }) else { throw DocxTrackChangesExporterError.missingDocumentPart }
        let documentXML = String(decoding: entries[documentIndex].data, as: UTF8.self)
        let existingComments = entries.first { $0.name == "word/comments.xml" }.map { String(decoding: $0.data, as: UTF8.self) }
        let existingMax = max(maxTrailingNumber(in: documentXML, prefix: "w:id=\"") ?? 0, maxTrailingNumber(in: existingComments ?? "", prefix: "w:id=\"") ?? 0)
        var nextID = existingMax + 1
        let applied = try applyProposals(to: documentXML, proposals: proposals, author: authorName, date: dateText, nextID: &nextID)
        entries[documentIndex].data = Data(applied.documentXML.utf8)
        if !applied.comments.isEmpty {
            upsertEntry(name: "word/comments.xml", data: Data(mergeCommentsXML(existing: existingComments, newComments: applied.comments).utf8), in: &entries)
            ensureContentTypes(&entries); ensureCommentsRelationship(&entries)
        }
        return zipEntries(entries)
    }
    // MARK: 段落解析与修订写入
    private struct TextRun {
        let range: NSRange; let openTag: String; let runProperties: String; let text: String; let textStart: Int; let textLength: Int; let insideRevision: Bool
        var textEnd: Int { textStart + textLength }
    }
    private struct Paragraph { let range: NSRange; let xml: String; let runs: [TextRun]; let text: String; let textLength: Int }
    private struct ParagraphEdit { let range: NSRange; let replacement: String; let reason: String; let order: Int }
    private struct PointEvent { enum Kind { case commentStart(Int), insertion(Int), commentEnd(Int) }; let position: Int; let sortKey: Int; let kind: Kind }
    private struct RenderedComment { let id: Int; let xml: String }
    private struct AppliedResult { let documentXML: String; let comments: [RenderedComment] }
    private static func applyProposals(to documentXML: String, proposals: [DocxRevisionProposal], author: String, date: String, nextID: inout Int) throws -> AppliedResult {
        guard !proposals.isEmpty else { return AppliedResult(documentXML: documentXML, comments: []) }
        let paragraphs = parseParagraphs(in: documentXML as NSString)
        guard !paragraphs.isEmpty else { throw DocxTrackChangesExporterError.missingParagraph }
        var editsByParagraph: [Int: [ParagraphEdit]] = [:]
        for (index, proposal) in proposals.enumerated() {
            if proposal.original.isEmpty {
                guard !proposal.replacement.isEmpty else { continue }
                let last = paragraphs.count - 1; let range = NSRange(location: paragraphs[last].textLength, length: 0)
                editsByParagraph[last, default: []].append(ParagraphEdit(range: range, replacement: proposal.replacement, reason: proposal.reason, order: index))
                continue
            }
            guard let match = locate(original: proposal.original, in: paragraphs) else { throw DocxTrackChangesExporterError.revisionNotLocatable(index) }
            editsByParagraph[match.paragraph, default: []].append(ParagraphEdit(range: match.range, replacement: proposal.replacement, reason: proposal.reason, order: index))
        }
        var comments: [RenderedComment] = []; var replacements: [(NSRange, String)] = []
        for paragraphIndex in editsByParagraph.keys.sorted() {
            let rewritten = try rewriteParagraph(paragraphs[paragraphIndex], edits: editsByParagraph[paragraphIndex] ?? [], author: author, date: date, nextID: &nextID, comments: &comments)
            replacements.append((paragraphs[paragraphIndex].range, rewritten))
        }
        let mutable = NSMutableString(string: documentXML); for (range, xml) in replacements.reversed() { mutable.replaceCharacters(in: range, with: xml) }
        return AppliedResult(documentXML: mutable as String, comments: comments)
    }
    private static func locate(original: String, in paragraphs: [Paragraph]) -> (paragraph: Int, range: NSRange)? {
        for (index, paragraph) in paragraphs.enumerated() {
            let range = (paragraph.text as NSString).range(of: original, options: .literal)
            if range.location != NSNotFound { return (index, range) }
        }
        return nil
    }
    private static func overlapIndex(in edits: [ParagraphEdit]) -> Int? {
        guard edits.count > 1 else { return nil }
        for index in 1..<edits.count {
            let prev = edits[index - 1].range, cur = edits[index].range
            if (prev.length > 0 && cur.length > 0 && cur.location < prev.location + prev.length)
                || (prev.length > 0 && cur.length == 0 && prev.location < cur.location && cur.location < prev.location + prev.length)
                || (prev.length == 0 && cur.length > 0 && cur.location < prev.location && prev.location < cur.location + cur.length) { return index }
        }
        return nil
    }
    private static func rewriteParagraph(_ paragraph: Paragraph, edits input: [ParagraphEdit], author: String, date: String, nextID: inout Int, comments: inout [RenderedComment]) throws -> String {
        let edits = input.sorted { $0.range.location == $1.range.location ? $0.order < $1.order : $0.range.location < $1.range.location }
        if let index = overlapIndex(in: edits) { throw DocxTrackChangesExporterError.overlappingRevisions(index) }
        for (index, edit) in edits.enumerated() {
            let start = edit.range.location, end = start + edit.range.length
            let conflicts = paragraph.runs.contains { run in
                guard run.insideRevision && run.textLength > 0 else { return false }
                return edit.range.length == 0
                    ? (start > run.textStart && start <= run.textEnd)
                    : (start < run.textEnd && end > run.textStart)
            }
            if conflicts { throw DocxTrackChangesExporterError.overlappingRevisions(index) }
        }
        var events: [PointEvent] = []
        for (index, edit) in edits.enumerated() {
            let base = index * 10
            if !edit.reason.isEmpty { events.append(PointEvent(position: edit.range.location, sortKey: base, kind: .commentStart(index))) }
            if edit.range.length == 0 && !edit.replacement.isEmpty { events.append(PointEvent(position: edit.range.location, sortKey: base + 1, kind: .insertion(index))) }
            if edit.range.length > 0 && !edit.replacement.isEmpty { events.append(PointEvent(position: edit.range.location + edit.range.length, sortKey: base + 1, kind: .insertion(index))) }
            if !edit.reason.isEmpty { events.append(PointEvent(position: edit.range.location + edit.range.length, sortKey: base + 2, kind: .commentEnd(index))) }
        }
        events.sort { $0.position == $1.position ? $0.sortKey < $1.sortKey : $0.position < $1.position }
        let paragraphNS = paragraph.xml as NSString
        var output: [String] = []; var eventCursor = 0; var commentIDs: [Int: Int] = [:]; var idCounter = nextID
        func allocateID() -> Int { defer { idCounter += 1 }; return idCounter }
        func flush(upTo position: Int) {
            while eventCursor < events.count && events[eventCursor].position <= position {
                let event = events[eventCursor]; eventCursor += 1
                switch event.kind {
                case .commentStart(let editIndex):
                    let id = allocateID(); commentIDs[editIndex] = id; output.append("<w:commentRangeStart w:id=\"\(id)\"/>")
                case .insertion(let editIndex):
                    let edit = edits[editIndex]; let id = allocateID()
                    let properties = insertionRunProperties(at: edit.range.location, runs: paragraph.runs)
                    output.append("<w:ins w:id=\"\(id)\" w:author=\"\(escapeXML(author))\" w:date=\"\(date)\">" + runXML(openTag: "<w:r>", runProperties: properties, text: edit.replacement, deleted: false) + "</w:ins>")
                case .commentEnd(let editIndex):
                    guard let id = commentIDs[editIndex] else { continue }
                    output.append("<w:commentRangeEnd w:id=\"\(id)\"/><w:r><w:rPr><w:rStyle w:val=\"CommentReference\"/></w:rPr><w:commentReference w:id=\"\(id)\"/></w:r>")
                    comments.append(RenderedComment(id: id, xml: commentXML(id: id, author: author, date: date, reason: edits[editIndex].reason)))
                }
            }
        }
        func renderRun(_ run: TextRun) {
            let length = run.textLength
            if length == 0 { output.append(paragraphNS.substring(with: run.range)); return }
            var cuts: Set<Int> = [0, length]; var deletedRanges: [NSRange] = []
            for edit in edits {
                let start = edit.range.location, end = edit.range.location + edit.range.length
                if edit.range.length == 0 { if start > run.textStart && start < run.textEnd { cuts.insert(start - run.textStart) }; continue }
                guard start < run.textEnd && end > run.textStart else { continue }
                let lower = max(start, run.textStart) - run.textStart, upper = min(end, run.textEnd) - run.textStart
                cuts.insert(lower); cuts.insert(upper); deletedRanges.append(NSRange(location: lower, length: upper - lower))
            }
            let ordered = cuts.sorted(), runNS = run.text as NSString
            for index in 0..<(ordered.count - 1) {
                let lower = ordered[index], upper = ordered[index + 1]
                if upper <= lower { continue }
                flush(upTo: run.textStart + lower)
                let piece = runNS.substring(with: NSRange(location: lower, length: upper - lower)), segment = NSRange(location: lower, length: upper - lower)
                let isDeleted = deletedRanges.contains { $0.location < segment.location + segment.length && segment.location < $0.location + $0.length }
                if isDeleted {
                    output.append("<w:del w:id=\"\(allocateID())\" w:author=\"\(escapeXML(author))\" w:date=\"\(date)\">" + runXML(openTag: run.openTag, runProperties: run.runProperties, text: piece, deleted: true) + "</w:del>")
                } else { output.append(runXML(openTag: run.openTag, runProperties: run.runProperties, text: piece, deleted: false)) }
            }
        }
        if paragraph.runs.isEmpty {
            flush(upTo: paragraph.textLength); nextID = idCounter
            let inserted = output.joined()
            if inserted.isEmpty { return paragraph.xml }
            if paragraph.xml.hasSuffix("/>") { return String(paragraph.xml.dropLast(2)) + ">" + inserted + "</w:p>" }
            guard let close = paragraph.xml.range(of: "</w:p>", options: .backwards) else { return paragraph.xml }
            return String(paragraph.xml[..<close.lowerBound]) + inserted + "</w:p>"
        }
        var cursor = 0
        for run in paragraph.runs {
            if run.range.location > cursor { output.append(paragraphNS.substring(with: NSRange(location: cursor, length: run.range.location - cursor))) }
            renderRun(run); flush(upTo: run.textEnd); cursor = run.range.location + run.range.length
        }
        if cursor < paragraphNS.length { output.append(paragraphNS.substring(from: cursor)) }
        nextID = idCounter; return output.joined()
    }
    /// 从 `start` 起首个 `<name ...>` 元素（开标签后须为 `>` / 空格 / `/`，自动排除 `<w:rPr>`、`<w:tab>` 等同 prefix 标签）。
    private static func nextElement(_ name: String, in ns: NSString, from start: Int) -> (range: NSRange, openTag: String, content: NSRange?)? {
        var cursor = start
        while cursor < ns.length {
            let open = ns.range(of: "<\(name)", options: .literal, range: NSRange(location: cursor, length: ns.length - cursor))
            guard open.location != NSNotFound else { return nil }
            let afterName = open.location + (name as NSString).length + 1
            guard afterName < ns.length, isTagBoundary(ns.character(at: afterName)) else { cursor = afterName; continue }
            let gt = ns.range(of: ">", options: .literal, range: NSRange(location: afterName, length: ns.length - afterName)); guard gt.location != NSNotFound else { return nil }
            let openEnd = gt.location + 1
            let openTag = ns.substring(with: NSRange(location: open.location, length: openEnd - open.location))
            if openTag.hasSuffix("/>") { return (NSRange(location: open.location, length: openEnd - open.location), openTag, nil) }
            let close = ns.range(of: "</\(name)>", options: .literal, range: NSRange(location: openEnd, length: ns.length - openEnd)); guard close.location != NSNotFound else { return nil }
            return (NSRange(location: open.location, length: close.location + close.length - open.location), openTag, NSRange(location: openEnd, length: close.location - openEnd))
        }
        return nil
    }
    private static func isTagBoundary(_ character: unichar) -> Bool { character == 0x3E || character == 0x2F || character == 0x20 || character == 0x09 || character == 0x0A || character == 0x0D }
    private static func parseParagraphs(in xml: NSString) -> [Paragraph] {
        var result: [Paragraph] = []; var cursor = 0
        while cursor < xml.length, let element = nextElement("w:p", in: xml, from: cursor) {
            cursor = element.range.location + element.range.length
            let paragraphXML = xml.substring(with: element.range)
            guard element.content != nil else { result.append(Paragraph(range: element.range, xml: paragraphXML, runs: [], text: "", textLength: 0)); continue }
            let runs = parseRuns(in: paragraphXML); let text = runs.map(\.text).joined()
            result.append(Paragraph(range: element.range, xml: paragraphXML, runs: runs, text: text, textLength: (text as NSString).length))
        }
        return result
    }
    private static func parseRuns(in paragraphXML: String) -> [TextRun] {
        let ns = paragraphXML as NSString
        var runs: [TextRun] = []; var cursor = 0; var textOffset = 0
        while cursor < ns.length, let element = nextElement("w:r", in: ns, from: cursor) {
            cursor = element.range.location + element.range.length
            guard let content = element.content else { continue }
            let contentString = ns.substring(with: content)
            let prefix = ns.substring(to: element.range.location)
            let insideRevision = prefix.components(separatedBy: "<w:ins ").count > prefix.components(separatedBy: "</w:ins>").count
                || prefix.components(separatedBy: "<w:del ").count > prefix.components(separatedBy: "</w:del>").count
            let text = runText(in: contentString); let length = (text as NSString).length
            runs.append(TextRun(
                range: element.range, openTag: element.openTag, runProperties: runPropertiesXML(in: contentString),
                text: text, textStart: textOffset, textLength: length, insideRevision: insideRevision
            ))
            textOffset += length
        }
        return runs
    }
    private static func runPropertiesXML(in content: String) -> String {
        let ns = content as NSString
        guard let element = nextElement("w:rPr", in: ns, from: 0) else { return "" }
        return ns.substring(with: element.range)
    }
    private static func runText(in content: String) -> String {
        let ns = content as NSString
        var text = ""; var cursor = 0
        while cursor < ns.length, let element = nextElement("w:t", in: ns, from: cursor) {
            cursor = element.range.location + element.range.length
            if let range = element.content { text += decodeXML(ns.substring(with: range)) }
        }
        return text
    }
    private static func insertionRunProperties(at position: Int, runs: [TextRun]) -> String {
        if let run = runs.first(where: { $0.textLength > 0 && position >= $0.textStart && position <= $0.textEnd }) { return run.runProperties }
        return runs.last(where: { $0.textLength > 0 && $0.textEnd <= position })?.runProperties ?? runs.first(where: { $0.textLength > 0 })?.runProperties ?? ""
    }
    private static func runXML(openTag: String, runProperties: String, text: String, deleted: Bool) -> String {
        guard !text.isEmpty else { return "" }
        let tag = deleted ? "delText" : "t", lines = text.components(separatedBy: "\n"); var body = ""
        for (index, line) in lines.enumerated() {
            if index > 0 { body += "<w:br/>" }
            if !line.isEmpty || lines.count == 1 { body += "<w:\(tag) xml:space=\"preserve\">\(escapeXML(line))</w:\(tag)>" }
        }
        return "\(openTag)\(runProperties)\(body)</w:r>"
    }
    private static func commentXML(id: Int, author: String, date: String, reason: String) -> String {
        let initials = escapeXML(String(author.prefix(2))), body = runXML(openTag: "<w:r>", runProperties: "", text: reason, deleted: false)
        return "<w:comment w:id=\"\(id)\" w:author=\"\(escapeXML(author))\" w:date=\"\(date)\" w:initials=\"\(initials)\"><w:p>\(body)</w:p></w:comment>"
    }
    // MARK: XML 转义与实体解码
    private static func escapeXML(_ text: String) -> String {
        var output = ""
        for scalar in text.unicodeScalars {
            let value = scalar.value
            let legal = value == 0x09 || value == 0x0A || value == 0x0D || (value >= 0x20 && value <= 0xD7FF) || (value >= 0xE000 && value <= 0xFFFD) || value >= 0x10000
            guard legal else { continue }
            switch value {
            case 38: output += "&amp;"; case 60: output += "&lt;"; case 62: output += "&gt;"; case 34: output += "&quot;"; case 39: output += "&apos;"
            default: output.unicodeScalars.append(scalar)
            }
        }
        return output
    }
    private static func decodeXML(_ raw: String) -> String {
        guard raw.contains("&") else { return raw }
        var output = "", rest = raw[...]
        while let amp = rest.firstIndex(of: "&") {
            output.append(contentsOf: rest[..<amp]); let tail = rest[rest.index(after: amp)...]
            guard let semi = tail.firstIndex(of: ";"), tail.distance(from: tail.startIndex, to: semi) <= 10 else { output.append("&"); rest = tail; continue }
            let entity = String(tail[..<semi]); output += decodeEntity(entity) ?? "&\(entity);"; rest = tail[tail.index(after: semi)...]
        }
        output.append(contentsOf: rest)
        return output
    }
    private static func decodeEntity(_ entity: String) -> String? {
        switch entity {
        case "amp": return "&"; case "lt": return "<"; case "gt": return ">"; case "quot": return "\""; case "apos": return "'"
        default:
            let isHex = entity.hasPrefix("#x") || entity.hasPrefix("#X")
            guard entity.hasPrefix("#"), let value = UInt32(isHex ? String(entity.dropFirst(2)) : String(entity.dropFirst()), radix: isHex ? 16 : 10), let scalar = UnicodeScalar(value) else { return nil }
            return String(scalar)
        }
    }
    // MARK: 批注 / 关系 / 内容类型补齐
    private static func mergeCommentsXML(existing: String?, newComments: [RenderedComment]) -> String {
        let body = newComments.map(\.xml).joined()
        if let existing, existing.contains("</w:comments>") { return insertBeforeClosingTag(existing, closingTag: "</w:comments>", snippet: body) }
        return xmlHeader + "<w:comments xmlns:w=\"\(wordNS)\" xmlns:r=\"\(officeRelNS)\">" + body + "</w:comments>"
    }
    private static func ensureContentTypes(_ entries: inout [ArchiveEntry]) {
        let index = entries.firstIndex { $0.name == "[Content_Types].xml" }
        let override = "<Override PartName=\"/word/comments.xml\" ContentType=\"\(commentsContentType)\"/>"
        if let index, let existing = String(data: entries[index].data, encoding: .utf8) {
            guard !existing.contains("/word/comments.xml") else { return }
            entries[index].data = Data(insertBeforeClosingTag(existing, closingTag: "</Types>", snippet: override).utf8); return
        }
        let xml = xmlHeader + "<Types xmlns=\"\(contentTypesNS)\">"
            + "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/>"
            + "<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>" + override + "</Types>"
        upsertEntry(name: "[Content_Types].xml", data: Data(xml.utf8), in: &entries)
    }
    private static func ensureCommentsRelationship(_ entries: inout [ArchiveEntry]) {
        let index = entries.firstIndex { $0.name == "word/_rels/document.xml.rels" }
        let existing = index.map { String(decoding: entries[$0].data, as: UTF8.self) } ?? ""
        guard !existing.contains(commentsRelType), !existing.contains("Target=\"comments.xml\"") else { return }
        let relationship = "<Relationship Id=\"rId\((maxTrailingNumber(in: existing, prefix: "Id=\"rId") ?? 0) + 1)\" Type=\"\(commentsRelType)\" Target=\"comments.xml\"/>"
        let updated = index == nil ? xmlHeader + "<Relationships xmlns=\"\(packageRelNS)\">" + relationship + "</Relationships>"
            : insertBeforeClosingTag(existing, closingTag: "</Relationships>", snippet: relationship)
        upsertEntry(name: "word/_rels/document.xml.rels", data: Data(updated.utf8), in: &entries)
    }
    private static func insertBeforeClosingTag(_ xml: String, closingTag: String, snippet: String) -> String {
        guard let range = xml.range(of: closingTag, options: .backwards) else { return xml + snippet }
        return String(xml[..<range.lowerBound]) + snippet + String(xml[range.lowerBound...])
    }
    private static func upsertEntry(name: String, data: Data, in entries: inout [ArchiveEntry]) {
        if let index = entries.firstIndex(where: { $0.name == name }) { entries[index].data = data } else { entries.append(ArchiveEntry(name: name, data: data)) }
    }
    /// 扫描 `prefix` 后紧跟的十进制数字，返回最大值（如 `w:id="12"` / `Id="rId3"`）。
    private static func maxTrailingNumber(in xml: String, prefix: String) -> Int? {
        guard !xml.isEmpty else { return nil }
        var result: Int?, search = xml.startIndex
        while let range = xml.range(of: prefix, range: search..<xml.endIndex) {
            var cursor = range.upperBound; var digits = ""
            while cursor < xml.endIndex, let scalar = xml[cursor].unicodeScalars.first, scalar.value >= 48, scalar.value <= 57 {
                digits.unicodeScalars.append(scalar); cursor = xml.index(after: cursor)
            }
            if let value = Int(digits) { result = max(result ?? value, value) }
            search = cursor > range.upperBound ? cursor : range.upperBound
        }
        return result
    }
    // MARK: 内置法律公文母版（6 部件）
    private static func isoDate(_ date: Date) -> String {
        var calendar = Calendar(identifier: .gregorian); calendar.timeZone = TimeZone(identifier: "UTC") ?? .gmt
        let parts = calendar.dateComponents([.year, .month, .day, .hour, .minute, .second], from: date)
        return String(format: "%04d-%02d-%02dT%02d:%02d:%02dZ", parts.year ?? 1970, parts.month ?? 1, parts.day ?? 1, parts.hour ?? 0, parts.minute ?? 0, parts.second ?? 0)
    }
    private static func templateEntries(bodyText: String, date: String) -> [ArchiveEntry] {
        let paragraphs = bodyText.components(separatedBy: "\n").map { "<w:p><w:r><w:t xml:space=\"preserve\">\(escapeXML($0))</w:t></w:r></w:p>" }.joined()
        let documentXML = xmlHeader + "<w:document xmlns:w=\"\(wordNS)\" xmlns:r=\"\(officeRelNS)\"><w:body>" + paragraphs
            + "<w:sectPr><w:pgSz w:w=\"11906\" w:h=\"16838\"/>"
            + "<w:pgMar w:top=\"1440\" w:right=\"1800\" w:bottom=\"1440\" w:left=\"1800\" w:header=\"851\" w:footer=\"992\" w:gutter=\"0\"/>"
            + "</w:sectPr></w:body></w:document>"
        return [
            ArchiveEntry(name: "[Content_Types].xml", data: Data(templateContentTypesXML.utf8)), ArchiveEntry(name: "_rels/.rels", data: Data(templateRootRelsXML.utf8)),
            ArchiveEntry(name: "word/document.xml", data: Data(documentXML.utf8)), ArchiveEntry(name: "word/styles.xml", data: Data(templateStylesXML.utf8)),
            ArchiveEntry(name: "word/_rels/document.xml.rels", data: Data(templateDocumentRelsXML.utf8)), ArchiveEntry(name: "docProps/core.xml", data: Data(corePropsXML(date: date).utf8)),
        ]
    }
    private static let templateContentTypesXML = xmlHeader + "<Types xmlns=\"\(contentTypesNS)\">"
        + "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/>"
        + "<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>"
        + "<Override PartName=\"/word/styles.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml\"/>"
        + "<Override PartName=\"/docProps/core.xml\" ContentType=\"application/vnd.openxmlformats-package.core-properties+xml\"/></Types>"
    private static let templateRootRelsXML = xmlHeader + "<Relationships xmlns=\"\(packageRelNS)\">"
        + "<Relationship Id=\"rId1\" Type=\"\(officeRelNS)/officeDocument\" Target=\"word/document.xml\"/>"
        + "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties\" Target=\"docProps/core.xml\"/></Relationships>"
    private static let templateDocumentRelsXML = xmlHeader + "<Relationships xmlns=\"\(packageRelNS)\">"
        + "<Relationship Id=\"rId1\" Type=\"\(officeRelNS)/styles\" Target=\"styles.xml\"/></Relationships>"
    private static let templateStylesXML = xmlHeader + "<w:styles xmlns:w=\"\(wordNS)\"><w:docDefaults><w:rPrDefault><w:rPr>"
        + "<w:rFonts w:ascii=\"Times New Roman\" w:hAnsi=\"Times New Roman\" w:eastAsia=\"宋体\" w:cs=\"Times New Roman\"/>" + "<w:sz w:val=\"24\"/>"
        + "<w:szCs w:val=\"24\"/><w:lang w:val=\"en-US\" w:eastAsia=\"zh-CN\"/></w:rPr></w:rPrDefault>"
        + "<w:pPrDefault><w:pPr><w:spacing w:line=\"360\" w:lineRule=\"auto\"/><w:jc w:val=\"both\"/></w:pPr></w:pPrDefault></w:docDefaults>"
        + "<w:style w:type=\"paragraph\" w:default=\"1\" w:styleId=\"Normal\"><w:name w:val=\"Normal\"/><w:qFormat/>"
        + "<w:pPr><w:ind w:firstLineChars=\"200\" w:firstLine=\"480\"/></w:pPr></w:style>"
        + "<w:style w:type=\"character\" w:styleId=\"CommentReference\"><w:name w:val=\"annotation reference\"/><w:rPr><w:sz w:val=\"16\"/></w:rPr></w:style></w:styles>"
    private static func corePropsXML(date: String) -> String {
        xmlHeader + "<cp:coreProperties xmlns:cp=\"http://schemas.openxmlformats.org/package/2006/metadata/core-properties\""
            + " xmlns:dc=\"http://purl.org/dc/elements/1.1/\" xmlns:dcterms=\"http://purl.org/dc/terms/\" xmlns:xsi=\"http://www.w3.org/2001/XMLSchema-instance\">"
            + "<dc:creator>法穿SI Copilot</dc:creator><cp:lastModifiedBy>法穿SI Copilot</cp:lastModifiedBy>"
            + "<dcterms:created xsi:type=\"dcterms:W3CDTF\">\(date)</dcterms:created><dcterms:modified xsi:type=\"dcterms:W3CDTF\">\(date)</dcterms:modified></cp:coreProperties>"
    }

    // MARK: 最小 ZIP（写出 STORE；读取支持 STORE / DEFLATE）
    private struct ArchiveEntry { let name: String; var data: Data }
    /// 解包标准 `.docx` 压缩包为 `[name: data]`（校验 CRC，支持 STORE 与 DEFLATE），供单测回环校验。
    static func archiveEntries(_ data: Data) throws -> [String: Data] {
        var result: [String: Data] = [:]
        for entry in try unzipEntries(data) { result[entry.name] = entry.data }
        return result
    }
    private static func unzipEntries(_ data: Data) throws -> [ArchiveEntry] {
        let bytes = [UInt8](data)
        guard bytes.count >= 22, let eocd = (0...(bytes.count - 22)).reversed().first(where: { le32(bytes, $0) == 0x0605_4B50 }) else { throw DocxTrackChangesExporterError.invalidArchive }
        let total = Int(le16(bytes, eocd + 10)); var cursor = Int(le32(bytes, eocd + 16))
        guard cursor >= 0, cursor < bytes.count else { throw DocxTrackChangesExporterError.invalidArchive }
        var entries: [ArchiveEntry] = []
        for _ in 0..<total {
            guard cursor + 46 <= bytes.count, le32(bytes, cursor) == 0x0201_4B50 else { throw DocxTrackChangesExporterError.invalidArchive }
            let method = le16(bytes, cursor + 10), checksum = le32(bytes, cursor + 16)
            let compressedSize = le32(bytes, cursor + 20), uncompressedSize = le32(bytes, cursor + 24)
            let nameLength = Int(le16(bytes, cursor + 28)), extraLength = Int(le16(bytes, cursor + 30))
            let commentLength = Int(le16(bytes, cursor + 32)), localOffset = le32(bytes, cursor + 42)
            guard compressedSize != 0xFFFF_FFFF, uncompressedSize != 0xFFFF_FFFF, localOffset != 0xFFFF_FFFF, cursor + 46 + nameLength <= bytes.count else { throw DocxTrackChangesExporterError.invalidArchive }
            let name = String(decoding: bytes[(cursor + 46)..<(cursor + 46 + nameLength)], as: UTF8.self)
            cursor += 46 + nameLength + extraLength + commentLength
            if name.hasSuffix("/") { entries.append(ArchiveEntry(name: name, data: Data())); continue }
            let local = Int(localOffset)
            guard local >= 0, local + 30 <= bytes.count, le32(bytes, local) == 0x0403_4B50 else { throw DocxTrackChangesExporterError.invalidArchive }
            let dataStart = local + 30 + Int(le16(bytes, local + 26)) + Int(le16(bytes, local + 28)), size = Int(compressedSize)
            guard dataStart >= 0, dataStart + size <= bytes.count else { throw DocxTrackChangesExporterError.invalidArchive }
            let compressed = Array(bytes[dataStart..<(dataStart + size)]); let payload: [UInt8]
            switch method {
            case 0: payload = compressed
            case 8: payload = try inflate(compressed, uncompressedSize: Int(uncompressedSize))
            default: throw DocxTrackChangesExporterError.unsupportedCompressionMethod(method)
            }
            guard crc32(payload) == checksum else { throw DocxTrackChangesExporterError.invalidArchive }
            entries.append(ArchiveEntry(name: name, data: Data(payload)))
        }
        return entries
    }
    private static func inflate(_ source: [UInt8], uncompressedSize: Int) throws -> [UInt8] {
        guard uncompressedSize > 0 else { return [] }
        guard !source.isEmpty else { throw DocxTrackChangesExporterError.decompressionFailed }
        var destination = [UInt8](repeating: 0, count: uncompressedSize)
        let decoded = source.withUnsafeBufferPointer { src in
            destination.withUnsafeMutableBufferPointer { dst in
                compression_decode_buffer(dst.baseAddress!, uncompressedSize, src.baseAddress!, source.count, nil, COMPRESSION_ZLIB)
            }
        }
        guard decoded == uncompressedSize else { throw DocxTrackChangesExporterError.decompressionFailed }
        return destination
    }
    private static let crcTable: [UInt32] = {
        var table = [UInt32](repeating: 0, count: 256)
        for index in 0..<256 {
            var value = UInt32(index)
            for _ in 0..<8 { value = (value & 1) == 1 ? (0xEDB8_8320 ^ (value >> 1)) : (value >> 1) }
            table[index] = value
        }
        return table
    }()
    private static func crc32(_ bytes: [UInt8]) -> UInt32 {
        var crc: UInt32 = 0xFFFF_FFFF
        for byte in bytes { crc = crcTable[Int((crc ^ UInt32(byte)) & 0xFF)] ^ (crc >> 8) }
        return crc ^ 0xFFFF_FFFF
    }
    private static func le16(_ bytes: [UInt8], _ offset: Int) -> UInt16 { UInt16(bytes[offset]) | (UInt16(bytes[offset + 1]) << 8) }
    private static func le32(_ bytes: [UInt8], _ offset: Int) -> UInt32 {
        UInt32(bytes[offset]) | (UInt32(bytes[offset + 1]) << 8) | (UInt32(bytes[offset + 2]) << 16) | (UInt32(bytes[offset + 3]) << 24)
    }
    private static func appendLE16(_ values: [UInt16], to data: inout Data) {
        for value in values { var little = value.littleEndian; withUnsafeBytes(of: &little) { data.append(contentsOf: $0) } }
    }
    private static func appendLE32(_ values: [UInt32], to data: inout Data) {
        for value in values { var little = value.littleEndian; withUnsafeBytes(of: &little) { data.append(contentsOf: $0) } }
    }
    private static func zipEntries(_ entries: [ArchiveEntry]) -> Data {
        // 固定 DOS 时间戳 2025-01-01 00:00，保证导出字节可复现。
        let dosTime: UInt16 = 0, dosDate: UInt16 = 0x5A21
        var output = Data(), central = Data()
        for entry in entries {
            let nameBytes = Array(entry.name.utf8), payload = [UInt8](entry.data)
            let checksum = crc32(payload), size = UInt32(payload.count), offset = UInt32(output.count)
            appendLE32([0x0403_4B50], to: &output); appendLE16([20, 0x0800, 0, dosTime, dosDate], to: &output)
            appendLE32([checksum, size, size], to: &output); appendLE16([UInt16(nameBytes.count), 0], to: &output)
            output.append(contentsOf: nameBytes); output.append(contentsOf: payload)
            appendLE32([0x0201_4B50], to: &central); appendLE16([20, 20, 0x0800, 0, dosTime, dosDate], to: &central)
            appendLE32([checksum, size, size], to: &central); appendLE16([UInt16(nameBytes.count), 0, 0, 0, 0], to: &central)
            appendLE32([0, offset], to: &central); central.append(contentsOf: nameBytes)
        }
        let centralOffset = UInt32(output.count)
        output.append(central)
        appendLE32([0x0605_4B50], to: &output); appendLE16([0, 0, UInt16(entries.count), UInt16(entries.count)], to: &output)
        appendLE32([UInt32(central.count), centralOffset], to: &output); appendLE16([0], to: &output)
        return output
    }
}
