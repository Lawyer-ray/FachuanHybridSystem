import XCTest
import SwiftUI
@testable import FachuanKit
@testable import FachuanKitUI

final class EvidenceVerificationTests: XCTestCase {
    private func makeRecord(
        layer: VerificationLayer = .authorizedFolderFile,
        sourceKey: String = "contract:1:示例合同.pdf",
        version: String = "v1",
        decision: VerificationDecision = .support,
        isLocalOnly: Bool = true
    ) -> EvidenceVerificationRecord {
        EvidenceVerificationRecord(
            layer: layer,
            sourceKey: sourceKey,
            version: version,
            scope: "第 3.2 条",
            time: Date(timeIntervalSince1970: 1_780_000_000),
            user: "示例律师",
            decision: decision,
            note: "示例备注",
            isLocalOnly: isLocalOnly
        )
    }

    // MARK: - VerificationLayer

    func testVerificationLayerCopyNeverOverclaimsOriginalOrVerified() {
        let layers = VerificationLayer.allCases
        XCTAssertEqual(Set(layers.map(\.label)).count, layers.count)
        XCTAssertTrue(layers.allSatisfy { !$0.detail.isEmpty })

        XCTAssertEqual(VerificationLayer.citationSnapshot.label, "引用快照")
        XCTAssertTrue(VerificationLayer.citationSnapshot.detail.contains("不是原件全文"))
        XCTAssertFalse(VerificationLayer.citationSnapshot.isOriginalFile)
        XCTAssertFalse(VerificationLayer.citationSnapshot.isVerifiedVersion)

        XCTAssertEqual(VerificationLayer.authorizedFolderFile.label, "文件夹原件")
        XCTAssertTrue(VerificationLayer.authorizedFolderFile.detail.contains("尚未核验"))
        XCTAssertTrue(VerificationLayer.authorizedFolderFile.isOriginalFile)
        XCTAssertFalse(VerificationLayer.authorizedFolderFile.isVerifiedVersion)

        XCTAssertEqual(VerificationLayer.verifiedVersionPage.label, "已核验版本页")
        XCTAssertTrue(VerificationLayer.verifiedVersionPage.detail.contains("已按核验记录匹配"))
        XCTAssertTrue(VerificationLayer.verifiedVersionPage.isOriginalFile)
        XCTAssertTrue(VerificationLayer.verifiedVersionPage.isVerifiedVersion)

        XCTAssertEqual(VerificationLayer.unavailable.label, "原件不可用")
        XCTAssertTrue(VerificationLayer.unavailable.detail.contains("不能替代"))
        XCTAssertFalse(VerificationLayer.unavailable.isOriginalFile)
        XCTAssertFalse(VerificationLayer.unavailable.isVerifiedVersion)
    }

    // MARK: - EvidencePreviewState

    func testEvidencePreviewStatesCarryDistinctUnmisleadingCopy() {
        let states = EvidencePreviewState.allCases
        XCTAssertEqual(states.count, 7)
        XCTAssertEqual(Set(states.map(\.title)).count, states.count)
        XCTAssertEqual(Set(states.map(\.message)).count, states.count)
        XCTAssertTrue(states.allSatisfy { !$0.title.isEmpty && !$0.message.isEmpty })

        XCTAssertTrue(EvidencePreviewState.noExcerpt.message.contains("没有保存引用节选"))
        XCTAssertTrue(EvidencePreviewState.excerptOnly.message.contains("不能当作原件全文"))
        XCTAssertTrue(EvidencePreviewState.currentFileUnverifiedVersion.message.contains("尚未确认"))
        XCTAssertTrue(EvidencePreviewState.versionChanged.message.contains("不能沿用"))
        XCTAssertTrue(EvidencePreviewState.noPermission.message.contains("权限"))
        XCTAssertTrue(EvidencePreviewState.offline.message.contains("离线"))
        XCTAssertTrue(EvidencePreviewState.corrupt.message.contains("损坏"))
    }

    // MARK: - EvidenceVerificationRecord

    func testVerificationRecordFieldsDefaultToLocalOnlyAndRoundTrip() throws {
        let record = EvidenceVerificationRecord(
            layer: .citationSnapshot,
            sourceKey: "judgment:7:示例判决书.pdf",
            version: "v3",
            scope: "第 2 段",
            time: Date(timeIntervalSince1970: 1_780_000_000),
            user: "示例律师",
            decision: .oppose,
            note: "节选与原件不一致"
        )
        XCTAssertEqual(record.layer, .citationSnapshot)
        XCTAssertEqual(record.sourceKey, "judgment:7:示例判决书.pdf")
        XCTAssertEqual(record.version, "v3")
        XCTAssertEqual(record.scope, "第 2 段")
        XCTAssertEqual(record.user, "示例律师")
        XCTAssertEqual(record.decision, .oppose)
        XCTAssertEqual(record.note, "节选与原件不一致")
        XCTAssertTrue(record.isLocalOnly, "新建记录默认仅本机")
        XCTAssertEqual(record.localOnlyLabel, "仅本机 · 未同步")

        let encoded = try JSONEncoder().encode(record)
        let decoded = try JSONDecoder().decode(EvidenceVerificationRecord.self, from: encoded)
        XCTAssertEqual(decoded, record)

        let synced = makeRecord(isLocalOnly: false)
        XCTAssertNil(synced.localOnlyLabel)
        XCTAssertEqual(VerificationDecision.allCases.map(\.label), ["支持", "反对", "需补充"])
    }

    // MARK: - classifyFactClaim

    func testClassifyFactClaimRecognizesLegalBasis() {
        XCTAssertEqual(
            EvidenceVerifier.classifyFactClaim("根据《民法典》第五百七十七条规定，当事人一方不履行合同义务的，应当承担违约责任。"),
            .legalBasis
        )
        XCTAssertEqual(
            EvidenceVerifier.classifyFactClaim("《合同法》第五十二条规定了合同无效的情形。"),
            .legalBasis
        )
        XCTAssertEqual(FactClaimKind.legalBasis.label, "法律依据")
    }

    func testClassifyFactClaimRecognizesMaterialFact() {
        XCTAssertEqual(
            EvidenceVerifier.classifyFactClaim("《采购合同》第 3.2 条约定，乙方应于 2026 年 1 月 1 日前交付货物。"),
            .materialFact
        )
        XCTAssertEqual(
            EvidenceVerifier.classifyFactClaim("发票编号 FP-001 显示金额 12000 元。"),
            .materialFact
        )
        XCTAssertEqual(FactClaimKind.materialFact.label, "材料事实")
    }

    func testClassifyFactClaimRecognizesAIAnalysisAndAdvice() {
        XCTAssertEqual(
            EvidenceVerifier.classifyFactClaim("综合来看，现有证据对甲方较为有利，建议尽快提起诉讼并申请财产保全。"),
            .aiAnalysis
        )
        XCTAssertEqual(
            EvidenceVerifier.classifyFactClaim("建议依据合同第 3.2 条主张违约金。"),
            .aiAnalysis
        )
        XCTAssertEqual(FactClaimKind.aiAnalysis.label, "AI 分析")
    }

    func testClassifyFactClaimLeavesUnsupportedOrHedgedClaimsForVerification() {
        XCTAssertEqual(EvidenceVerifier.classifyFactClaim(""), .needsVerification)
        XCTAssertEqual(EvidenceVerifier.classifyFactClaim("   "), .needsVerification)
        XCTAssertEqual(EvidenceVerifier.classifyFactClaim("对方去年没有按约交付货物，应该承担责任。"), .needsVerification)
        XCTAssertEqual(EvidenceVerifier.classifyFactClaim("听说对方已经付过款"), .needsVerification)
        XCTAssertEqual(EvidenceVerifier.classifyFactClaim("合同可能未约定违约金"), .needsVerification)
        XCTAssertEqual(FactClaimKind.needsVerification.label, "待核实")
        XCTAssertEqual(FactClaimKind.allCases.map(\.label), ["材料事实", "法律依据", "AI 分析", "待核实"])
    }

    // MARK: - canReuseVerification

    func testCanReuseVerificationRequiresSameSourceAndVersion() {
        let record = makeRecord(layer: .authorizedFolderFile, sourceKey: "contract:1:示例合同.pdf", version: "v1")
        XCTAssertTrue(EvidenceVerifier.canReuseVerification(record, sourceKey: "contract:1:示例合同.pdf", version: "v1"))
        XCTAssertTrue(EvidenceVerifier.canReuseVerification(record, sourceKey: " contract:1:示例合同.pdf ", version: " v1 "))
        XCTAssertFalse(EvidenceVerifier.canReuseVerification(record, sourceKey: "contract:1:示例合同.pdf", version: "v2"), "版本变化不可沿用")
        XCTAssertFalse(EvidenceVerifier.canReuseVerification(record, sourceKey: "contract:2:示例合同.pdf", version: "v1"))
        XCTAssertFalse(EvidenceVerifier.canReuseVerification(record, sourceKey: "", version: "v1"))
        XCTAssertFalse(EvidenceVerifier.canReuseVerification(record, sourceKey: "contract:1:示例合同.pdf", version: ""))
        XCTAssertTrue(
            EvidenceVerifier.canReuseVerification(record, sourceKey: "contract:1:示例合同.pdf", version: "v1", layer: .authorizedFolderFile)
        )
        XCTAssertFalse(
            EvidenceVerifier.canReuseVerification(record, sourceKey: "contract:1:示例合同.pdf", version: "v1", layer: .verifiedVersionPage)
        )
        let unavailable = makeRecord(layer: .unavailable, sourceKey: "contract:1:示例合同.pdf", version: "v1")
        XCTAssertFalse(EvidenceVerifier.canReuseVerification(unavailable, sourceKey: "contract:1:示例合同.pdf", version: "v1"))
    }

    // MARK: - previewGate

    func testPreviewGateAllowsWhitelistedTypes() {
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "示例合同.PDF", mimeType: "application/pdf", byteCount: 1024),
            .allowed(.pdf)
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "现场照片.png", mimeType: "image/png", byteCount: 2048),
            .allowed(.image)
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "笔录.txt", mimeType: nil, byteCount: 16),
            .allowed(.plainText)
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "笔录", mimeType: "text/plain; charset=utf-8", byteCount: 16),
            .allowed(.plainText)
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "附件.pdf", mimeType: "application/octet-stream", byteCount: 10),
            .allowed(.pdf)
        )
        XCTAssertEqual(EvidencePreviewFileKind.pdf.label, "PDF")
        XCTAssertTrue(EvidenceVerifier.previewExtensionWhitelist.contains("pdf"))
        XCTAssertTrue(EvidenceVerifier.previewMIMETypeWhitelist.contains("text/plain"))
    }

    func testPreviewGateRejectsWebPagesAndURLs() {
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "page.html", mimeType: "text/html", byteCount: 100).rejection,
            .embeddedWebPage
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "伪装.pdf", mimeType: "text/html; charset=utf-8", byteCount: 100).rejection,
            .embeddedWebPage
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "https://example.test/a.pdf", mimeType: "application/pdf", byteCount: 100).rejection,
            .embeddedWebPage
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "icon.svg", mimeType: "image/svg+xml", byteCount: 100).rejection,
            .embeddedWebPage
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "script.js", mimeType: "application/javascript", byteCount: 100).rejection,
            .embeddedWebPage
        )
        XCTAssertFalse(EvidenceVerifier.previewExtensionWhitelist.contains("html"))
        XCTAssertFalse(EvidenceVerifier.previewExtensionWhitelist.contains("svg"))
        XCTAssertFalse(EvidenceVerifier.previewMIMETypeWhitelist.contains("text/html"))
        XCTAssertFalse(EvidenceVerifier.previewMIMETypeWhitelist.contains("application/javascript"))
    }

    func testPreviewGateEnforcesSizeLimitAndNonEmpty() {
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "示例合同.pdf", mimeType: nil, byteCount: 0).rejection,
            .emptyFile
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "示例合同.pdf", mimeType: nil, byteCount: 1025, maxBytes: 1024).rejection,
            .tooLarge(limitBytes: 1024)
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "示例合同.pdf", mimeType: nil, byteCount: 1024, maxBytes: 1024),
            .allowed(.pdf)
        )
        let overDefault = EvidenceVerifier.previewGate(
            fileName: "示例合同.pdf",
            mimeType: nil,
            byteCount: EvidenceVerifier.defaultPreviewByteLimit + 1
        )
        XCTAssertEqual(overDefault.rejection, .tooLarge(limitBytes: EvidenceVerifier.defaultPreviewByteLimit))
        XCTAssertTrue(overDefault.message.contains("上限"))
    }

    func testPreviewGateRejectsUnsupportedAndMismatchedTypes() {
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "起诉状.docx", mimeType: nil, byteCount: 10).rejection,
            .unsupportedType("docx")
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "材料.zip", mimeType: "application/zip", byteCount: 10).rejection,
            .unsupportedType("zip")
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "附件.pdf", mimeType: "image/png", byteCount: 10).rejection,
            .typeMismatch(fileExtension: "pdf", mimeType: "image/png")
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "附件", mimeType: nil, byteCount: 10).rejection,
            .missingType
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "附件", mimeType: "application/octet-stream", byteCount: 10).rejection,
            .missingType
        )
        XCTAssertEqual(
            EvidenceVerifier.previewGate(fileName: "附件.bin", mimeType: "application/pdf", byteCount: 10).rejection,
            .unsupportedType("bin")
        )
    }

    // MARK: - pageAnchor

    func testPageAnchorUsesPhysicalPageOnlyForStatuteOrJudgmentWithMatchingVersionMap() {
        let excerpt = "第五百七十七条 当事人一方不履行合同义务的，应当承担违约责任。"
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "statute",
                page: 12,
                excerpt: excerpt,
                citationVersion: "v2",
                verifiedVersion: "v2",
                pageMappingMatches: true
            ),
            .physicalPage(12)
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "judgment",
                page: 3,
                excerpt: excerpt,
                citationVersion: "v2",
                verifiedVersion: "v2",
                pageMappingMatches: true
            ),
            .physicalPage(3)
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "contract",
                page: 4,
                excerpt: "示例节选",
                citationVersion: "v2",
                verifiedVersion: "v2",
                pageMappingMatches: true
            ),
            .findInExcerpt("示例节选"),
            "合同页码是解析分段，不能当物理页"
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "statute",
                page: 12,
                excerpt: excerpt,
                citationVersion: "v2",
                verifiedVersion: "v1",
                pageMappingMatches: true
            ),
            .findInExcerpt(excerpt),
            "版本变化后页映射不可沿用"
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "statute",
                page: 12,
                excerpt: excerpt,
                citationVersion: "v2",
                verifiedVersion: "v2",
                pageMappingMatches: false
            ),
            .findInExcerpt(excerpt)
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "statute",
                page: nil,
                excerpt: excerpt,
                citationVersion: "v2",
                verifiedVersion: "v2",
                pageMappingMatches: true
            ),
            .findInExcerpt(excerpt)
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "statute",
                page: 12,
                excerpt: excerpt,
                citationVersion: nil,
                verifiedVersion: "v2",
                pageMappingMatches: true
            ),
            .findInExcerpt(excerpt)
        )
    }

    func testPageAnchorFallsBackToExcerptSearchAndMultipleMatches() {
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "contract",
                page: 4,
                excerpt: "违约金",
                originalText: "第一条 违约金；第二条 违约金；第三条 其他。"
            ),
            .multipleMatches("违约金", count: 2)
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(kind: "contract", page: 4, excerpt: "违约金", excerptMatchCount: 3),
            .multipleMatches("违约金", count: 3)
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "contract",
                page: 4,
                excerpt: "违约金",
                originalText: "仅此一处出现违约金。"
            ),
            .findInExcerpt("违约金")
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                kind: "contract",
                page: 4,
                excerpt: "未出现的节选",
                originalText: "完全不同的一页。"
            ),
            .unavailable
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(kind: "contract", page: 4, excerpt: nil),
            .unavailable
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(kind: "contract", page: 4, excerpt: "   "),
            .unavailable
        )

        let anchor = EvidencePageAnchor.physicalPage(12)
        XCTAssertEqual(anchor.label, "原件第 12 页")
        XCTAssertEqual(anchor.physicalPageNumber, 12)
        XCTAssertNil(EvidencePageAnchor.findInExcerpt("示例").physicalPageNumber)
        XCTAssertTrue(EvidencePageAnchor.findInExcerpt("示例").label.contains("查找"))
        XCTAssertTrue(EvidencePageAnchor.multipleMatches("示例", count: 4).label.contains("4"))
        XCTAssertTrue(EvidencePageAnchor.unavailable.label.contains("无法定位"))
    }

    func testPageAnchorCitationOverloadUsesCitationFields() {
        let citation = Citation(
            citeNo: 1,
            kind: "statute",
            refId: nil,
            name: "示例法条",
            page: 5,
            clause: nil,
            chunkId: nil,
            text: "第五百七十七条 示例节选",
            keywords: nil
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                citation: citation,
                citationVersion: "v1",
                verifiedVersion: "v1",
                pageMappingMatches: true
            ),
            .physicalPage(5)
        )
        XCTAssertEqual(
            EvidenceVerifier.pageAnchor(
                citation: citation,
                citationVersion: "v1",
                verifiedVersion: "v2",
                pageMappingMatches: true
            ),
            .findInExcerpt("第五百七十七条 示例节选")
        )
    }

    // MARK: - statusForError

    func testStatusForErrorDistinguishesForbiddenNotFoundRevocationOfflineAndCorrupt() {
        XCTAssertEqual(EvidenceVerifier.statusForError(.forbidden, hasExcerpt: true), .noPermission)
        XCTAssertEqual(EvidenceVerifier.statusForError(.notFound, hasExcerpt: true), .excerptOnly)
        XCTAssertEqual(EvidenceVerifier.statusForError(.notFound, hasExcerpt: false), .noExcerpt)
        XCTAssertEqual(EvidenceVerifier.statusForError(.permissionRevoked, hasExcerpt: true), .noPermission)
        XCTAssertEqual(EvidenceVerifier.statusForError(.offline, hasExcerpt: true), .offline)
        XCTAssertEqual(EvidenceVerifier.statusForError(.corrupt, hasExcerpt: true), .corrupt)

        XCTAssertTrue(EvidencePreviewFailure.forbidden.detail.contains("403"))
        XCTAssertTrue(EvidencePreviewFailure.notFound.detail.contains("404"))
        XCTAssertTrue(EvidencePreviewFailure.permissionRevoked.detail.contains("撤回"))
        XCTAssertTrue(EvidencePreviewFailure.offline.detail.contains("离线"))
        XCTAssertTrue(EvidencePreviewFailure.corrupt.detail.contains("损坏"))
        XCTAssertEqual(Set(EvidencePreviewFailure.allCases.map(\.detail)).count, 5)
    }

    func testStatusForErrorFromCodeAndAPIError() {
        XCTAssertEqual(EvidenceVerifier.statusForError(statusCode: 403), .noPermission)
        XCTAssertEqual(EvidenceVerifier.statusForError(statusCode: 404, hasExcerpt: true), .excerptOnly)
        XCTAssertEqual(EvidenceVerifier.statusForError(statusCode: 404, hasExcerpt: false), .noExcerpt)
        XCTAssertEqual(EvidenceVerifier.statusForError(failureCode: "PERMISSION_REVOKED", hasExcerpt: true), .noPermission)
        XCTAssertEqual(EvidenceVerifier.statusForError(failureCode: "FILE_CORRUPT", hasExcerpt: true), .corrupt)
        XCTAssertEqual(EvidenceVerifier.statusForError(failureCode: "NETWORK_TIMEOUT", hasExcerpt: true), .offline)
        XCTAssertEqual(EvidenceVerifier.statusForError(isOffline: true, hasExcerpt: true), .offline)
        XCTAssertEqual(EvidenceVerifier.statusForError(isCorrupt: true, hasExcerpt: true), .corrupt)
        XCTAssertEqual(EvidenceVerifier.statusForError(statusCode: 500, hasExcerpt: true), .excerptOnly)
        XCTAssertEqual(EvidenceVerifier.statusForError(statusCode: 500, hasExcerpt: false), .noExcerpt)

        XCTAssertEqual(EvidenceVerifier.statusForError(FachuanAPIError.http(status: 403, body: "")), .noPermission)
        XCTAssertEqual(
            EvidenceVerifier.statusForError(FachuanAPIError.http(status: 404, body: ""), hasExcerpt: true),
            .excerptOnly
        )
        XCTAssertEqual(EvidenceVerifier.statusForError(FachuanAPIError.unauthorized), .noPermission)
        XCTAssertEqual(EvidenceVerifier.statusForError(FachuanAPIError.network("offline")), .offline)
        XCTAssertEqual(EvidenceVerifier.statusForError(FachuanAPIError.decoding("bad"), hasExcerpt: true), .excerptOnly)
    }

    // MARK: - EvidencePreviewView (value-driven wiring)

    @MainActor
    func testEvidencePreviewViewDisablesActionsWithoutCallbackAndMarksLocalOnly() {
        let disabled = EvidencePreviewView(
            layer: .citationSnapshot,
            state: .excerptOnly,
            sourceName: "示例合同.pdf",
            excerpt: "示例节选",
            anchor: .findInExcerpt("示例节选"),
            records: [makeRecord(isLocalOnly: true)],
            onRecord: nil
        )
        XCTAssertFalse(disabled.verificationActionsEnabled, "没有核验回调时动作必须禁用")
        XCTAssertTrue(disabled.hasLocalOnlyRecords)
        XCTAssertEqual(disabled.trimmedExcerpt, "示例节选")

        let enabled = EvidencePreviewView(
            layer: .verifiedVersionPage,
            state: nil,
            sourceName: "示例判决书.pdf",
            excerpt: "   ",
            anchor: .physicalPage(2),
            records: [makeRecord(isLocalOnly: false)],
            onRecord: { _, _ in }
        )
        XCTAssertTrue(enabled.verificationActionsEnabled)
        XCTAssertFalse(enabled.hasLocalOnlyRecords)
        XCTAssertNil(enabled.trimmedExcerpt)
    }

    // MARK: - EvidencePageAnchor → UI / PDF 定位接线

    func testPageAnchorLocatabilityExcerptAndPageIndex() {
        XCTAssertTrue(EvidencePageAnchor.physicalPage(12).isLocatable)
        XCTAssertNil(EvidencePageAnchor.physicalPage(12).excerptText)
        XCTAssertEqual(EvidencePageAnchor.physicalPage(12).pageIndex(pageCount: 20), 11)
        XCTAssertNil(EvidencePageAnchor.physicalPage(21).pageIndex(pageCount: 20))
        XCTAssertNil(EvidencePageAnchor.physicalPage(0).pageIndex(pageCount: 20))
        XCTAssertTrue(EvidencePageAnchor.findInExcerpt(" 示例节选 ").isLocatable)
        XCTAssertEqual(EvidencePageAnchor.findInExcerpt(" 示例节选 ").excerptText, "示例节选")
        XCTAssertTrue(EvidencePageAnchor.multipleMatches("示例节选", count: 3).isLocatable)
        XCTAssertEqual(EvidencePageAnchor.multipleMatches("示例节选", count: 3).excerptText, "示例节选")
        XCTAssertFalse(EvidencePageAnchor.findInExcerpt("   ").isLocatable)
        XCTAssertNil(EvidencePageAnchor.findInExcerpt("   ").excerptText)
        XCTAssertFalse(EvidencePageAnchor.unavailable.isLocatable)
        XCTAssertNil(EvidencePageAnchor.unavailable.pageIndex(pageCount: 10))
    }

    @MainActor
    func testEvidencePreviewViewLocateRequiresCallbackAndLocatableAnchor() {
        let withCallback = EvidencePreviewView(
            layer: .citationSnapshot,
            state: .excerptOnly,
            sourceName: "示例合同.pdf",
            excerpt: "示例节选",
            anchor: .findInExcerpt("示例节选"),
            onLocate: {}
        )
        XCTAssertTrue(withCallback.canLocate)

        let withoutCallback = EvidencePreviewView(
            layer: .citationSnapshot,
            state: .excerptOnly,
            sourceName: "示例合同.pdf",
            excerpt: "示例节选",
            anchor: .findInExcerpt("示例节选")
        )
        XCTAssertFalse(withoutCallback.canLocate, "未提供定位回调时不能显示可用定位入口")

        let unavailable = EvidencePreviewView(
            layer: .citationSnapshot,
            state: .noExcerpt,
            sourceName: "示例合同.pdf",
            excerpt: nil,
            anchor: .unavailable,
            onLocate: {}
        )
        XCTAssertFalse(unavailable.canLocate, "无法定位的锚点必须禁用定位按钮")
    }

    @MainActor
    func testWorkspaceViewDerivesEvidenceAnchorFromCitationAndBody() {
        let account = AccountNamespace(
            apiURL: URL(string: "https://app.example.test/api/v1")!,
            userID: 7
        )
        var state = WindowWorkspaceState(account: account, session: "s1")
        let key = SourceKey(
            account: account,
            session: "s1",
            stableMessageID: "m1",
            lane: nil,
            citeNo: 1
        )
        let contract = Citation(
            citeNo: 1,
            kind: "contract",
            refId: 9,
            name: "示例采购合同.pdf",
            page: 4,
            clause: nil,
            chunkId: nil,
            text: "示例违约金条款",
            keywords: nil
        )
        XCTAssertTrue(state.openCitation(key, citation: contract))

        let withBody = WorkspaceView(
            state: state,
            bodyState: .available("示例违约金条款（本轮保存正文）"),
            onSelectTab: { _ in },
            onClose: {},
            sourceCitation: contract
        )
        XCTAssertEqual(withBody.evidencePageAnchor, .findInExcerpt("示例违约金条款（本轮保存正文）"))

        let missingBody = WorkspaceView(
            state: state,
            bodyState: .missing,
            onSelectTab: { _ in },
            onClose: {},
            sourceCitation: contract
        )
        XCTAssertEqual(missingBody.evidencePageAnchor, .findInExcerpt("示例违约金条款"))

        // 解析器分段页码（contract.page）不得被当成物理页。
        let statute = Citation(
            citeNo: 2,
            kind: "statute",
            refId: nil,
            name: "示例法条",
            page: 12,
            clause: nil,
            chunkId: nil,
            text: "第五百七十七条 示例内容",
            keywords: nil
        )
        let statuteView = WorkspaceView(
            state: state,
            bodyState: .missing,
            onSelectTab: { _ in },
            onClose: {},
            sourceCitation: statute
        )
        XCTAssertEqual(statuteView.evidencePageAnchor, .findInExcerpt("第五百七十七条 示例内容"))
        XCTAssertNil(statuteView.evidencePageAnchor.physicalPageNumber)

        let empty = Citation(
            citeNo: 3,
            kind: "contract",
            refId: 9,
            name: "示例采购合同.pdf",
            page: nil,
            clause: nil,
            chunkId: nil,
            text: "   ",
            keywords: nil
        )
        let emptyView = WorkspaceView(
            state: state,
            bodyState: .missing,
            onSelectTab: { _ in },
            onClose: {},
            sourceCitation: empty
        )
        XCTAssertEqual(emptyView.evidencePageAnchor, .unavailable)
    }
}
