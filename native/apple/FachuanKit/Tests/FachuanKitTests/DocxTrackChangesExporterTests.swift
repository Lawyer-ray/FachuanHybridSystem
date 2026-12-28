import XCTest
@testable import FachuanKit

/// MAC-10 单元测试：
/// 1) 零依赖 Word 红线修订 `.docx` 导出（母版 / 原件段落多 run 改写 / 批注与关系注册 / XML 转义 / 多修订 ID / ZIP 回环 / DraftPreview 映射 / 错误路径）；
/// 2) 本地热监听会话 `Apps/macOS/LocalDocumentEditSession.swift` 源码守卫（FachuanKitTests 无法直接链接 Apps/macOS 源文件）。
final class DocxTrackChangesExporterTests: XCTestCase {
    private let fixedDate = Date(timeIntervalSince1970: 1_735_689_600) // 2025-01-01T00:00:00Z
    private let author = "法穿SI Copilot"
    private let dateText = "2025-01-01T00:00:00Z"

    private let sampleDocumentXML = """
    <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
    <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
    <w:p><w:pPr><w:jc w:val="both"/></w:pPr><w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">第一条：示例甲公司应于签收后十日内支付货款。</w:t></w:r></w:p>
    <w:p><w:r><w:t>第二条：示例乙公司应在收货后三日内验收。</w:t></w:r></w:p>
    <w:sectPr><w:pgSz w:w="11906" w:h="16838"/></w:sectPr>
    </w:body></w:document>
    """

    // MARK: - 1. 无原件母版导出

    func testTemplateExportContainsTrackedRevisionsCommentsAndValidZip() throws {
        let proposals = [
            DocxRevisionProposal(original: "十日内", replacement: "十五日内", reason: "付款期限按示例口径调整"),
            DocxRevisionProposal(original: "", replacement: "补充条款：示例乙公司应于验收后五日内开具发票。"),
        ]
        let data = try DocxTrackChangesExporter.export(originalDocx: nil, proposals: proposals, author: author, date: fixedDate)
        XCTAssertEqual(Array(data.prefix(4)), [0x50, 0x4B, 0x03, 0x04], "输出必须是合法 ZIP（PK\\x03\\x04）")
        let archive = try files(data)
        let required = [
            "[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml",
            "word/_rels/document.xml.rels", "docProps/core.xml", "word/comments.xml",
        ]
        XCTAssertTrue(required.allSatisfy { archive[$0] != nil }, "缺少母版部件：\(required.filter { archive[$0] == nil })")
        let document = text(archive["word/document.xml"])
        XCTAssertTrue(document.contains("<w:del w:id="))
        XCTAssertTrue(document.contains("<w:delText xml:space=\"preserve\">十日内</w:delText>"))
        XCTAssertTrue(document.contains("<w:ins w:id="))
        XCTAssertTrue(document.contains("<w:t xml:space=\"preserve\">十五日内</w:t>"))
        XCTAssertTrue(document.contains("<w:commentRangeStart w:id="))
        XCTAssertTrue(document.contains("<w:commentRangeEnd w:id="))
        XCTAssertTrue(document.contains("<w:commentReference w:id="))
        XCTAssertFalse(document.contains(">十日内</w:t>"), "原文必须转入 delText，不再作为普通文本存在")
        XCTAssertTrue(document.contains("补充条款：示例乙公司应于验收后五日内开具发票。"))
        let comments = text(archive["word/comments.xml"])
        XCTAssertTrue(comments.contains("w:author=\"\(author)\""))
        XCTAssertTrue(comments.contains("w:date=\"\(dateText)\""))
        XCTAssertTrue(comments.contains("付款期限按示例口径调整"))
        XCTAssertTrue(text(archive["docProps/core.xml"]).contains(dateText))
    }

    // MARK: - 2. 原件多 run 改写与格式保留

    func testOriginalDocxReplacesTextAcrossRunsAndPreservesFormatting() throws {
        let document = """
        <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>
        <w:p><w:pPr><w:jc w:val="both"/></w:pPr><w:r><w:rPr><w:b/></w:rPr><w:t xml:space="preserve">第一条：示例甲公司应于签收后</w:t></w:r><w:r w:rsidR="00A1"><w:t>十日内</w:t></w:r><w:r><w:t>支付货款。</w:t></w:r></w:p>
        <w:p><w:r><w:t>第二条：示例乙公司应在收货后三日内验收。</w:t></w:r></w:p>
        <w:sectPr/>
        </w:body></w:document>
        """
        let input = makeDocx(documentXML: document, deflateDocument: true)
        let data = try DocxTrackChangesExporter.export(
            originalDocx: input,
            proposals: [DocxRevisionProposal(original: "示例甲公司应于签收后十日内支付货款", replacement: "示例甲公司应于签收后十五日内支付货款")],
            author: author,
            date: fixedDate
        )
        let documentXML = text(try files(data)["word/document.xml"])
        XCTAssertTrue(documentXML.contains("<w:delText xml:space=\"preserve\">十日内</w:delText>"), "跨 run 原文必须逐段转入 delText")
        XCTAssertTrue(documentXML.contains("<w:delText xml:space=\"preserve\">示例甲公司应于签收后</w:delText>"))
        XCTAssertTrue(documentXML.contains("<w:t xml:space=\"preserve\">第一条：</w:t>"), "命中区间前的文本保留在普通 run")
        XCTAssertTrue(documentXML.contains("<w:t xml:space=\"preserve\">示例甲公司应于签收后十五日内支付货款</w:t>"), "替换文本写入 ins")
        XCTAssertTrue(documentXML.contains("<w:rPr><w:b/></w:rPr><w:delText"), "拆分 run 必须保留原 rPr")
        XCTAssertTrue(documentXML.contains("<w:r w:rsidR=\"00A1\"><w:delText"), "原 run 标签属性保留")
        XCTAssertTrue(documentXML.contains("<w:jc w:val=\"both\"/>"), "段落属性保留")
        XCTAssertTrue(documentXML.contains("第二条：示例乙公司应在收货后三日内验收。"), "未命中段落原样保留")
        XCTAssertFalse(documentXML.contains(">十日内</w:t>"), "原文不再以普通文本存在")
        XCTAssertFalse(documentXML.contains("w:commentRangeStart"), "无 reason 不应写批注标记")
        let insRange = try XCTUnwrap(documentXML.range(of: "<w:ins "))
        let suffixRange = try XCTUnwrap(documentXML.range(of: ">。</w:t>"))
        XCTAssertLessThan(insRange.lowerBound, suffixRange.lowerBound, "<w:ins> 必须在区间后的后缀文本之前")
    }

    // MARK: - 3-4. 批注、内容类型与关系注册 / 既有批注合并

    func testReasonWritesCommentsAndRegistersContentTypesAndRelationship() throws {
        let data = try DocxTrackChangesExporter.export(
            originalDocx: makeDocx(),
            proposals: [DocxRevisionProposal(original: "十日内", replacement: "十五日内", reason: "付款期限调整为十五日")],
            author: author,
            date: fixedDate
        )
        let archive = try files(data)
        let document = text(archive["word/document.xml"])
        let comments = text(archive["word/comments.xml"])
        let commentID = try XCTUnwrap(firstMatch(#"<w:comment w:id="(\d+)""#, in: comments))
        XCTAssertTrue(comments.contains("付款期限调整为十五日"))
        XCTAssertTrue(comments.contains("w:author=\"\(author)\""))
        XCTAssertTrue(document.contains("<w:commentRangeStart w:id=\"\(commentID)\"/>"))
        XCTAssertTrue(document.contains("<w:commentRangeEnd w:id=\"\(commentID)\"/>"))
        XCTAssertTrue(document.contains("<w:commentReference w:id=\"\(commentID)\"/>"))
        let contentTypes = text(archive["[Content_Types].xml"])
        XCTAssertTrue(contentTypes.contains("/word/comments.xml"))
        XCTAssertTrue(contentTypes.contains("wordprocessingml.comments+xml"))
        let rels = text(archive["word/_rels/document.xml.rels"])
        XCTAssertTrue(rels.contains("relationships/comments") && rels.contains("Target=\"comments.xml\""))
        XCTAssertTrue(rels.contains("relationships/styles"), "既有 styles 关系必须保留")
        XCTAssertEqual(rels.components(separatedBy: "relationships/comments").count - 1, 1, "comments 关系只能注册一次")
    }

    func testMergesExistingCommentsWithoutDuplicatingRegistration() throws {
        let existingComments = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:comments xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"><w:comment w:id=\"3\" w:author=\"既有作者\" w:date=\"2024-01-01T00:00:00Z\"><w:p><w:r><w:t>既有意见</w:t></w:r></w:p></w:comment></w:comments>"
        let input = makeDocx(existingComments: existingComments, commentsRegistered: true)
        let data = try DocxTrackChangesExporter.export(
            originalDocx: input,
            proposals: [DocxRevisionProposal(original: "十日内", replacement: "十五日内", reason: "新增意见")],
            author: author,
            date: fixedDate
        )
        let archive = try files(data)
        let comments = text(archive["word/comments.xml"])
        XCTAssertTrue(comments.contains("既有意见"), "既有批注必须保留")
        XCTAssertTrue(comments.contains("新增意见"))
        XCTAssertTrue(comments.contains("<w:comment w:id=\"4\""), "新批注 id 必须跳过既有 id")
        let rels = text(archive["word/_rels/document.xml.rels"])
        XCTAssertEqual(rels.components(separatedBy: "relationships/comments").count - 1, 1)
        let contentTypes = text(archive["[Content_Types].xml"])
        XCTAssertEqual(contentTypes.components(separatedBy: "/word/comments.xml").count - 1, 1, "comments 内容类型覆盖不可重复")
    }

    // MARK: - 5. XML 转义与实体匹配

    func testEscapesXMLAndMatchesEncodedEntities() throws {
        let document = """
        <?xml version="1.0" encoding="UTF-8" standalone="yes"?>
        <w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>条款A &amp; B &lt;示例&gt; &quot;引号&quot;：示例民初号</w:t></w:r></w:p><w:sectPr/></w:body></w:document>
        """
        let data = try DocxTrackChangesExporter.export(
            originalDocx: makeDocx(documentXML: document),
            proposals: [DocxRevisionProposal(
                original: "条款A & B <示例> \"引号\"",
                replacement: "条款A & B <示例二> “新引号” 100%",
                reason: "含 & < > 符号的说明"
            )],
            author: author,
            date: fixedDate
        )
        let archive = try files(data)
        let doc = text(archive["word/document.xml"])
        XCTAssertTrue(doc.contains("<w:delText xml:space=\"preserve\">条款A &amp; B &lt;示例&gt; &quot;引号&quot;</w:delText>"))
        XCTAssertTrue(doc.contains("<w:t xml:space=\"preserve\">条款A &amp; B &lt;示例二&gt; “新引号” 100%</w:t>"))
        XCTAssertFalse(doc.contains("<示例二>"), "不得出现未转义标签")
        XCTAssertFalse(doc.contains("&amp;amp;"), "不得重复转义 &")
        XCTAssertTrue(doc.contains("：示例民初号"), "后缀文本保留")
        let comments = text(archive["word/comments.xml"])
        XCTAssertTrue(comments.contains("含 &amp; &lt; &gt; 符号的说明"))
    }

    // MARK: - 6. 空 proposals 母版 + 多修订唯一递增 id

    func testEmptyProposalsMasterAndMultipleRevisionsUseUniqueIncreasingIDs() throws {
        let empty = try DocxTrackChangesExporter.export(originalDocx: nil, proposals: [], author: author, date: fixedDate)
        let emptyArchive = try files(empty)
        XCTAssertEqual(
            Set(emptyArchive.keys),
            Set(["[Content_Types].xml", "_rels/.rels", "word/document.xml", "word/styles.xml", "word/_rels/document.xml.rels", "docProps/core.xml"])
        )
        let emptyDoc = text(emptyArchive["word/document.xml"])
        XCTAssertFalse(emptyDoc.contains("<w:ins "), "空 proposals 不应写入修订")
        XCTAssertFalse(emptyDoc.contains("<w:del "))

        let proposals = [
            DocxRevisionProposal(original: "十日内", replacement: "十五日内", reason: "期限调整"),
            DocxRevisionProposal(original: "三日内验收", replacement: ""),
            DocxRevisionProposal(original: "", replacement: "补充条款：示例乙公司应开具发票。"),
        ]
        let data = try DocxTrackChangesExporter.export(originalDocx: makeDocx(), proposals: proposals, author: author, date: fixedDate)
        let archive = try files(data)
        let doc = text(archive["word/document.xml"])
        let comments = text(archive["word/comments.xml"])
        let revisionIDs = allMatches(#"<w:(?:del|ins) w:id="(\d+)""#, in: doc).compactMap { Int($0) }
        XCTAssertEqual(revisionIDs.count, 4, "1 替换(删+增) + 1 纯删除 + 1 纯新增 = 4 个修订元素")
        XCTAssertEqual(revisionIDs, revisionIDs.sorted(), "修订 id 必须按文档顺序递增")
        XCTAssertEqual(Set(revisionIDs).count, revisionIDs.count, "修订 id 必须唯一")
        let commentIDs = allMatches(#"<w:comment w:id="(\d+)""#, in: comments).compactMap { Int($0) }
        XCTAssertEqual(commentIDs.count, 1)
        XCTAssertTrue(revisionIDs.allSatisfy { !commentIDs.contains($0) }, "批注 id 与修订 id 不得撞号")
        XCTAssertTrue(doc.contains("<w:commentRangeStart w:id=\"\(commentIDs[0])\"/>"))
        XCTAssertTrue(doc.contains("补充条款：示例乙公司应开具发票。"))
        XCTAssertEqual(doc.components(separatedBy: "<w:ins ").count - 1, 2, "替换与新增各一个 ins")
        XCTAssertEqual(doc.components(separatedBy: "<w:del ").count - 1, 2, "替换删除 + 纯删除各一个 del")
        XCTAssertTrue(doc.contains("<w:delText xml:space=\"preserve\">三日内验收</w:delText>"), "纯删除 proposal 只写 del 不写 ins")
    }

    // MARK: - 7. ZIP STORE / DEFLATE 回环

    func testZipRoundTripAndInflatesDeflatedEntries() throws {
        let compressedArchive = TestDocxArchive.build([
            ("word/document.xml", Data("<w:document><w:body><w:p><w:r><w:t>示例内容</w:t></w:r></w:p></w:body></w:document>".utf8), true),
            ("word/styles.xml", Data("<w:styles/>".utf8), false),
        ])
        let decoded = try files(compressedArchive)
        XCTAssertEqual(
            text(decoded["word/document.xml"]),
            "<w:document><w:body><w:p><w:r><w:t>示例内容</w:t></w:r></w:p></w:body></w:document>",
            "必须用 Compression(COMPRESSION_ZLIB) 解压 DEFLATE 条目"
        )
        XCTAssertEqual(text(decoded["word/styles.xml"]), "<w:styles/>")

        let first = try DocxTrackChangesExporter.export(
            originalDocx: makeDocx(deflateDocument: true),
            proposals: [DocxRevisionProposal(original: "十日内", replacement: "十五日内", reason: "期限调整")],
            author: author,
            date: fixedDate
        )
        let firstArchive = try files(first)
        XCTAssertTrue(text(firstArchive["word/document.xml"]).contains("<w:delText xml:space=\"preserve\">十日内</w:delText>"))
        XCTAssertTrue(text(firstArchive["word/comments.xml"]).contains("期限调整"))

        // 用自身导出的 ZIP 作为下一次导出的原件（STORE 回环），修订另一段落
        let second = try DocxTrackChangesExporter.export(
            originalDocx: first,
            proposals: [DocxRevisionProposal(original: "三日内验收", replacement: "五日内验收")],
            author: author,
            date: fixedDate
        )
        let secondArchive = try files(second)
        let secondDoc = text(secondArchive["word/document.xml"])
        XCTAssertTrue(secondDoc.contains("<w:delText xml:space=\"preserve\">十日内</w:delText>") && secondDoc.contains("十五日内"), "第一轮修订保留")
        XCTAssertTrue(secondDoc.contains("<w:delText xml:space=\"preserve\">三日内验收</w:delText>"))
        XCTAssertTrue(secondDoc.contains("<w:t xml:space=\"preserve\">五日内验收</w:t>"))
        XCTAssertTrue(text(secondArchive["word/comments.xml"]).contains("期限调整"), "既有 comments.xml 合并保留")
    }

    // MARK: - 8. DraftPreview 映射（真实 DraftArtifact 结构）

    func testDraftPreviewMappingUsesAcceptedItemsAndRealArtifactStructure() throws {
        let acceptedReplace = RevisionProposal(
            stableID: "p1", documentVersion: 1, anchor: .snippet("十日内"),
            original: "十日内", candidate: "十五日内", reason: "采纳理由"
        )
        let pendingReplace = RevisionProposal(
            stableID: "p2", documentVersion: 1, anchor: .snippet("三日内验收"),
            original: "三日内验收", candidate: "未采纳替换文本", reason: "未采纳理由"
        )
        let acceptedInsert = RevisionProposal(
            stableID: "p3", documentVersion: 1, anchor: .after("三日内验收"),
            original: "", candidate: "合同第三条：示例仲裁委员会仲裁。", reason: "新增理由", kind: .insert
        )
        var artifact = DraftArtifact(
            artifactID: "示例草稿",
            original: "合同第一条：示例甲公司应于签收后十日内支付货款。\n合同第二条：示例乙公司应在收货后三日内验收。",
            revisions: [acceptedReplace, pendingReplace, acceptedInsert]
        )
        artifact.accept("p1")
        artifact.accept("p3")
        let preview = artifact.mergedPreview()
        XCTAssertEqual(preview.acceptedCount, 2)
        let mapped = DocxTrackChangesExporter.proposals(from: preview)
        XCTAssertEqual(mapped.count, 2, "只有已采纳项进入红线条")
        XCTAssertEqual(mapped[0], DocxRevisionProposal(original: "十日内", replacement: "十五日内", reason: "采纳理由"))
        XCTAssertEqual(mapped[1], DocxRevisionProposal(original: "", replacement: "合同第三条：示例仲裁委员会仲裁。", reason: "新增理由"))
        XCTAssertEqual(DocxTrackChangesExporter.proposals(from: artifact), mapped)

        let data = try DocxTrackChangesExporter.exportFromDraftPreview(preview, originalDocx: nil, author: author, date: fixedDate)
        let archive = try files(data)
        let doc = text(archive["word/document.xml"])
        XCTAssertTrue(doc.contains("<w:delText xml:space=\"preserve\">十日内</w:delText>"))
        XCTAssertTrue(doc.contains("<w:t xml:space=\"preserve\">十五日内</w:t>"))
        XCTAssertTrue(doc.contains("合同第三条：示例仲裁委员会仲裁。"))
        XCTAssertFalse(doc.contains("未采纳替换文本"), "未决项不得进入红线条")
        let comments = text(archive["word/comments.xml"])
        XCTAssertTrue(comments.contains("采纳理由") && comments.contains("新增理由"))
        XCTAssertFalse(comments.contains("未采纳理由"))
    }

    // MARK: - 9. 错误路径

    func testInvalidArchiveUnlocatableOverlapAndMissingDocumentThrow() throws {
        XCTAssertThrowsError(try DocxTrackChangesExporter.export(originalDocx: Data([1, 2, 3]), proposals: [], author: author, date: fixedDate)) {
            XCTAssertEqual($0 as? DocxTrackChangesExporterError, .invalidArchive)
        }
        XCTAssertThrowsError(try DocxTrackChangesExporter.export(
            originalDocx: makeDocx(),
            proposals: [DocxRevisionProposal(original: "不存在的条款", replacement: "示例")],
            author: author, date: fixedDate
        )) {
            XCTAssertEqual($0 as? DocxTrackChangesExporterError, .revisionNotLocatable(0))
        }
        XCTAssertThrowsError(try DocxTrackChangesExporter.export(
            originalDocx: makeDocx(),
            proposals: [
                DocxRevisionProposal(original: "十日内支付货款。", replacement: "十五日内支付货款。"),
                DocxRevisionProposal(original: "支付货款。", replacement: "付清货款。"),
            ],
            author: author, date: fixedDate
        )) {
            XCTAssertEqual($0 as? DocxTrackChangesExporterError, .overlappingRevisions(1))
        }
        let missingDocument = TestDocxArchive.build([("[Content_Types].xml", Data("<Types/>".utf8), false)])
        XCTAssertThrowsError(try DocxTrackChangesExporter.export(originalDocx: missingDocument, proposals: [], author: author, date: fixedDate)) {
            XCTAssertEqual($0 as? DocxTrackChangesExporterError, .missingDocumentPart)
        }
        // 原件已含修订时，不允许在既有 <w:ins>/<w:del> 内再嵌套新修订（避免非法 OOXML）
        let first = try DocxTrackChangesExporter.export(
            originalDocx: makeDocx(),
            proposals: [DocxRevisionProposal(original: "十日内", replacement: "十五日内")],
            author: author, date: fixedDate
        )
        XCTAssertThrowsError(try DocxTrackChangesExporter.export(
            originalDocx: first,
            proposals: [DocxRevisionProposal(original: "十五日内", replacement: "二十日内")],
            author: author, date: fixedDate
        )) {
            XCTAssertEqual($0 as? DocxTrackChangesExporterError, .overlappingRevisions(0))
        }
    }

    // MARK: - 10. 本地热监听会话源码守卫

    func testLocalDocumentEditSessionSourceGuardsHotWatchAndSandboxContract() throws {
        // #filePath = .../native/apple/FachuanKit/Tests/FachuanKitTests/DocxTrackChangesExporterTests.swift
        let appleRoot = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let source = try String(contentsOf: appleRoot.appendingPathComponent("Apps/macOS/LocalDocumentEditSession.swift"), encoding: .utf8)
        XCTAssertTrue(source.contains("#if os(macOS)"))
        XCTAssertTrue(source.contains("struct LocalDocumentEditState") && source.contains("struct LocalDocumentEditTracker"))
        XCTAssertTrue(source.contains("struct LocalDocumentEditChange"))
        XCTAssertTrue(source.contains("open(path, O_EVTONLY)"))
        XCTAssertTrue(source.contains("DispatchSource.makeFileSystemObjectSource("))
        XCTAssertTrue(source.contains("[.write, .rename, .attrib, .delete]"))
        XCTAssertTrue(source.contains("reattachDelayMilliseconds = 150"))
        XCTAssertTrue(source.contains("isExcludedFromBackup = true"))
        XCTAssertTrue(source.contains("0o600") && source.contains("0o700"))
        XCTAssertTrue(source.contains("NSWorkspace.shared.open(fileURL)"))
        XCTAssertTrue(source.contains("nonisolated private static func deliver"))
        XCTAssertTrue(source.contains("Task { @MainActor in session.process(event) }"))
        XCTAssertTrue(source.contains("LiveEdit"))
        XCTAssertTrue(source.contains("endSession()"))
        XCTAssertTrue(source.contains("removeItem(at: sessionDirectory)"))
    }

    // MARK: - Helpers

    private func text(_ data: Data?) -> String {
        String(decoding: data ?? Data(), as: UTF8.self)
    }

    private func files(_ data: Data) throws -> [String: Data] {
        try DocxTrackChangesExporter.archiveEntries(data)
    }

    private func firstMatch(_ pattern: String, in string: String) -> String? {
        allMatches(pattern, in: string).first
    }

    private func allMatches(_ pattern: String, in string: String) -> [String] {
        guard let regex = try? NSRegularExpression(pattern: pattern) else { return [] }
        let ns = string as NSString
        return regex.matches(in: string, range: NSRange(location: 0, length: ns.length)).compactMap {
            $0.numberOfRanges > 1 ? ns.substring(with: $0.range(at: 1)) : ns.substring(with: $0.range)
        }
    }

    private func makeDocx(
        documentXML: String? = nil,
        deflateDocument: Bool = false,
        existingComments: String? = nil,
        commentsRegistered: Bool = false
    ) -> Data {
        let commentsOverride = existingComments == nil
            ? ""
            : "<Override PartName=\"/word/comments.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml\"/>"
        let contentTypes = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><Types xmlns=\"http://schemas.openxmlformats.org/package/2006/content-types\">"
            + "<Default Extension=\"rels\" ContentType=\"application/vnd.openxmlformats-package.relationships+xml\"/><Default Extension=\"xml\" ContentType=\"application/xml\"/>"
            + "<Override PartName=\"/word/document.xml\" ContentType=\"application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml\"/>"
            + commentsOverride + "</Types>"
        let commentsRelationship = commentsRegistered
            ? "<Relationship Id=\"rId2\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments\" Target=\"comments.xml\"/>"
            : ""
        let rels = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
            + "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles\" Target=\"styles.xml\"/>"
            + commentsRelationship + "</Relationships>"
        let rootRels = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><Relationships xmlns=\"http://schemas.openxmlformats.org/package/2006/relationships\">"
            + "<Relationship Id=\"rId1\" Type=\"http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument\" Target=\"word/document.xml\"/></Relationships>"
        let styles = "<?xml version=\"1.0\" encoding=\"UTF-8\" standalone=\"yes\"?><w:styles xmlns:w=\"http://schemas.openxmlformats.org/wordprocessingml/2006/main\"/>"
        var entries: [(name: String, data: Data, deflate: Bool)] = [
            ("[Content_Types].xml", Data(contentTypes.utf8), false),
            ("_rels/.rels", Data(rootRels.utf8), false),
            ("word/document.xml", Data((documentXML ?? sampleDocumentXML).utf8), deflateDocument),
            ("word/styles.xml", Data(styles.utf8), deflateDocument),
            ("word/_rels/document.xml.rels", Data(rels.utf8), false),
        ]
        if let existingComments {
            entries.append(("word/comments.xml", Data(existingComments.utf8), false))
        }
        return TestDocxArchive.build(entries)
    }
}

/// 测试用最小 ZIP 打包器（独立于导出的 ZIP 读取器）：支持 STORE 与 RFC 1951 raw DEFLATE（stored blocks）。
private enum TestDocxArchive {
    static func build(_ entries: [(name: String, data: Data, deflate: Bool)]) -> Data {
        var output = Data()
        var central = Data()
        for entry in entries {
            let name = Array(entry.name.utf8)
            let raw = [UInt8](entry.data)
            let payload = entry.deflate ? storedDeflate(raw) : raw
            let method: UInt16 = entry.deflate ? 8 : 0
            let crc = crc32(raw)
            let offset = UInt32(output.count)
            output.append(contentsOf: [0x50, 0x4B, 0x03, 0x04])
            output.append(contentsOf: le16(20) + le16(0x0800) + le16(method) + le16(0) + le16(0x5A21))
            output.append(contentsOf: le32(crc) + le32(UInt32(payload.count)) + le32(UInt32(raw.count)))
            output.append(contentsOf: le16(UInt16(name.count)) + le16(0))
            output.append(contentsOf: name)
            output.append(contentsOf: payload)

            central.append(contentsOf: [0x50, 0x4B, 0x01, 0x02])
            central.append(contentsOf: le16(20) + le16(20) + le16(0x0800) + le16(method) + le16(0) + le16(0x5A21))
            central.append(contentsOf: le32(crc) + le32(UInt32(payload.count)) + le32(UInt32(raw.count)))
            central.append(contentsOf: le16(UInt16(name.count)) + le16(0) + le16(0) + le16(0) + le16(0))
            central.append(contentsOf: le32(0) + le32(offset))
            central.append(contentsOf: name)
        }
        let centralOffset = UInt32(output.count)
        output.append(central)
        output.append(contentsOf: [0x50, 0x4B, 0x05, 0x06])
        output.append(contentsOf: le16(0) + le16(0) + le16(UInt16(entries.count)) + le16(UInt16(entries.count)))
        output.append(contentsOf: le32(UInt32(central.count)) + le32(centralOffset) + le16(0))
        return output
    }

    /// 合法 RFC 1951 raw DEFLATE（stored blocks），用于让导出器走 `COMPRESSION_ZLIB` 解压分支。
    private static func storedDeflate(_ payload: [UInt8]) -> [UInt8] {
        var output: [UInt8] = []
        var offset = 0
        repeat {
            let count = min(payload.count - offset, 65535)
            let isFinal = offset + count >= payload.count
            let length = UInt16(count)
            output.append(isFinal ? 0x01 : 0x00)
            output.append(contentsOf: le16(length) + le16(~length))
            output.append(contentsOf: payload[offset..<(offset + count)])
            offset += count
        } while offset < payload.count
        return output
    }

    private static func le16(_ value: UInt16) -> [UInt8] {
        [UInt8(value & 0xFF), UInt8((value >> 8) & 0xFF)]
    }

    private static func le32(_ value: UInt32) -> [UInt8] {
        [UInt8(value & 0xFF), UInt8((value >> 8) & 0xFF), UInt8((value >> 16) & 0xFF), UInt8((value >> 24) & 0xFF)]
    }

    private static func crc32(_ bytes: [UInt8]) -> UInt32 {
        var crc: UInt32 = 0xFFFF_FFFF
        for byte in bytes {
            crc ^= UInt32(byte)
            for _ in 0..<8 {
                crc = (crc & 1) == 1 ? (0xEDB8_8320 ^ (crc >> 1)) : (crc >> 1)
            }
        }
        return crc ^ 0xFFFF_FFFF
    }
}
