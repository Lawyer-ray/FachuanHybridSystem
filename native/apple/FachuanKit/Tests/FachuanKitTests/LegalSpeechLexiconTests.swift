import Foundation
import XCTest
@testable import FachuanKit
@testable import FachuanKitUI

/// MAC-32：300+ 法律词表动态注入 + 强制端侧录音离线转写（分段器 / 文件白名单 / 隐私与文案）。
final class LegalSpeechLexiconTests: XCTestCase {
    /// `.../native/apple/FachuanKit/Tests/FachuanKitTests/LegalSpeechLexiconTests.swift` → `.../native/apple`
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()
        .deletingLastPathComponent()

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func iconLinesMissingAccessibility(in source: String) -> [Int] {
        let lines = source.components(separatedBy: .newlines)
        var missing: [Int] = []
        for (index, line) in lines.enumerated() where line.contains("Image(systemName:") {
            let end = min(lines.count, index + 6)
            let chain = lines[index..<end].joined(separator: "\n")
            if !chain.contains(".accessibilityHidden(true)") && !chain.contains(".accessibilityLabel(") {
                missing.append(index + 1)
            }
        }
        return missing
    }

    // MARK: - 内置词表

    func testBuiltinTermsAtLeast300UniqueAndContainRequiredPhrases() {
        let terms = LegalSpeechLexicon.builtinTerms
        XCTAssertGreaterThanOrEqual(terms.count, 300, "内置法律词表必须 ≥ 300 条")
        XCTAssertEqual(Set(terms).count, terms.count, "内置词表不得有重复词")
        let required = [
            "诉前财产保全", "不当得利", "表见代理", "连带保证责任", "善意取得", "红字冲销",
            "管辖权异议", "举证期限", "认缴出资加速到期", "诉讼时效", "代位求偿权", "缔约过失责任",
        ]
        for term in required {
            XCTAssertTrue(terms.contains(term), "缺少高频法律术语：\(term)")
        }
        XCTAssertTrue(terms.allSatisfy {
            !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                && $0.count <= LegalSpeechLexicon.maxTermLength
        })
    }

    func testBuiltinGroupsCoverAllCategoriesWithoutDuplicates() {
        let groups = LegalSpeechLexicon.builtinGroups
        XCTAssertEqual(groups.map(\.category), LegalSpeechCategory.allCases)
        var flattened: [String] = []
        for group in groups {
            XCTAssertGreaterThanOrEqual(group.terms.count, 30, "\(group.category.title) 词条过少")
            XCTAssertEqual(Set(group.terms).count, group.terms.count, "\(group.category.title) 内部重复")
            XCTAssertFalse(group.category.title.isEmpty)
            flattened.append(contentsOf: group.terms)
        }
        XCTAssertEqual(Set(flattened).count, flattened.count, "跨类别不得重复")
        XCTAssertEqual(flattened.count, LegalSpeechLexicon.builtinTerms.count)
        XCTAssertEqual(Set(LegalSpeechLexicon.builtinTerms), Set(flattened))
        // 轮询交错：默认截断到前 100 条时 9 个类别均至少有 1 条。
        let first100 = Array(LegalSpeechLexicon.builtinTerms.prefix(100))
        for group in groups {
            XCTAssertTrue(first100.contains(group.terms[0]), "默认 100 条未覆盖 \(group.category.title)")
        }
    }

    // MARK: - mergedTerms 优先级 / 去重 / 边界 / 幂等

    func testMergedTermsPrioritizesDynamicEntitiesThenDocumentStemsThenBuiltin() {
        let context = LegalSpeechContext(
            parties: ["示例甲公司"],
            aliases: ["甲公司"],
            documentStems: ["2026年度供货框架协议"]
        )
        let merged = LegalSpeechLexicon.mergedTerms(context: context)
        XCTAssertEqual(Array(merged.prefix(3)), ["示例甲公司", "甲公司", "2026年度供货框架协议"])
        XCTAssertEqual(merged.count, 100)
        XCTAssertEqual(Set(merged).count, merged.count)
        let builtinPart = Array(merged.dropFirst(3))
        XCTAssertEqual(builtinPart, Array(LegalSpeechLexicon.builtinTerms.prefix(97)))
        XCTAssertTrue(builtinPart.allSatisfy { LegalSpeechLexicon.builtinTerms.contains($0) })
    }

    func testMergedTermsIncludesCallerProvidedContextualTermsFirst() {
        let merged = LegalSpeechLexicon.mergedTerms(
            context: LegalSpeechContext(parties: ["示例甲公司"]),
            supplementalTerms: [" 示例补充条款 ", "表见代理"]
        )
        XCTAssertEqual(Array(merged.prefix(4)), ["示例补充条款", "表见代理", "示例甲公司", "诉讼时效"])
        XCTAssertEqual(merged.filter { $0 == "表见代理" }.count, 1, "与内置词表重叠时只保留首个高权条")
        XCTAssertEqual(merged.count, 100)
    }

    func testMergedTermsDeduplicatesWhitespaceCaseAndBuiltinOverlap() {
        let context = LegalSpeechContext(
            parties: [" 示例甲公司 ", "示例 甲公司", "示例甲公司", "EXAMPLE LAW FIRM", "example law firm"],
            aliases: ["示例甲公司", "  EXAMPLE   LAW   FIRM "],
            documentStems: ["表见 代理", "表见代理"]
        )
        let merged = LegalSpeechLexicon.mergedTerms(context: context)
        XCTAssertEqual(Array(merged.prefix(3)), ["示例甲公司", "EXAMPLE LAW FIRM", "表见 代理"])
        XCTAssertEqual(merged.count, 100)
        XCTAssertEqual(Set(merged).count, merged.count)
        func dedupeCount(_ needle: String) -> Int {
            merged.filter { $0.filter { !$0.isWhitespace }.lowercased() == needle }.count
        }
        XCTAssertEqual(dedupeCount("示例甲公司"), 1)
        XCTAssertEqual(dedupeCount("examplelawfirm"), 1)
        XCTAssertEqual(dedupeCount("表见代理"), 1, "「表见 代理」已占位，内置「表见代理」不得再次注入")
    }

    func testMergedTermsFiltersBlankAndOverlongAndClampsLimit() {
        let maxLen = LegalSpeechLexicon.maxTermLength
        let allowed = String(repeating: "甲", count: maxLen)
        let tooLong = String(repeating: "甲", count: maxLen + 1)
        let wrappedLong = String(repeating: "乙", count: 40)
        let context = LegalSpeechContext(
            parties: ["", "   ", "\n\t", allowed, tooLong],
            aliases: [" "],
            documentStems: [wrappedLong]
        )
        let merged = LegalSpeechLexicon.mergedTerms(
            context: context,
            supplementalTerms: ["  ", tooLong, "示例补充"]
        )
        XCTAssertEqual(Array(merged.prefix(2)), ["示例补充", allowed])
        XCTAssertFalse(merged.contains(tooLong))
        XCTAssertFalse(merged.contains(wrappedLong))
        XCTAssertFalse(merged.contains(""))
        XCTAssertEqual(merged.count, 100)
        XCTAssertTrue(LegalSpeechLexicon.mergedTerms(context: context, limit: 0).isEmpty)
        XCTAssertTrue(LegalSpeechLexicon.mergedTerms(context: context, limit: -5).isEmpty)
        XCTAssertEqual(LegalSpeechLexicon.mergedTerms(context: context, limit: 5).count, 5)
        XCTAssertEqual(LegalSpeechLexicon.mergedTerms(context: context, limit: 500).count, 100, "硬上限 100")
    }

    func testMergedTermsEmptyContextFallsBackToBuiltinPrefixAndIsIdempotent() {
        let defaultTerms = LegalSpeechLexicon.mergedTerms()
        XCTAssertEqual(defaultTerms, Array(LegalSpeechLexicon.builtinTerms.prefix(100)))
        XCTAssertEqual(LegalSpeechLexicon.mergedTerms(context: LegalSpeechContext()), defaultTerms)

        let context = LegalSpeechContext(
            parties: ["示例甲公司", "示例自然人甲"],
            aliases: ["甲公司"],
            documentStems: ["借款合同"]
        )
        let first = LegalSpeechLexicon.mergedTerms(context: context)
        XCTAssertEqual(first, LegalSpeechLexicon.mergedTerms(context: context), "同输入必须幂等")
        XCTAssertEqual(LegalSpeechLexicon.mergedTerms(supplementalTerms: first), first, "已合并列表再合并保持不变")
        XCTAssertEqual(LegalSpeechLexicon.mergedTerms(context: context, supplementalTerms: first), first)
    }

    // MARK: - 听写控制器

    func testSpeechDictationControllerInjectsContextualTermsAndGatesOnDeviceOnly() {
        let terms = SpeechDictationController.contextualStrings(for: [
            " 示例甲公司 ", "表见代理", "   ", String(repeating: "甲", count: 40),
        ])
        XCTAssertEqual(terms.first, "示例甲公司")
        XCTAssertTrue(terms.contains("表见代理"))
        XCTAssertEqual(Set(terms).count, terms.count)
        XCTAssertEqual(terms.count, 100)
        XCTAssertTrue(terms.allSatisfy { $0.count <= LegalSpeechLexicon.maxTermLength })

        let rejected = SpeechDictationController.onDeviceOnlyRejectionMessage(
            requiresOnDeviceOnly: true, supportsOnDeviceRecognition: false
        )
        XCTAssertNotNil(rejected)
        XCTAssertTrue(rejected?.contains("离线语音包") ?? false)
        XCTAssertTrue(rejected?.contains("不会回退上传云端") ?? false)
        XCTAssertNil(SpeechDictationController.onDeviceOnlyRejectionMessage(requiresOnDeviceOnly: true, supportsOnDeviceRecognition: true))
        XCTAssertNil(SpeechDictationController.onDeviceOnlyRejectionMessage(requiresOnDeviceOnly: false, supportsOnDeviceRecognition: false))
        XCTAssertNil(SpeechDictationController.onDeviceOnlyRejectionMessage(requiresOnDeviceOnly: false, supportsOnDeviceRecognition: true))
    }

    // MARK: - 源码契约（强制端侧 / 设计令牌 / 无障碍 / textScale）

    func testSpeechDictationControllerAndTranscriberSourceEnforceOnDeviceOnlyContracts() throws {
        let controller = try source("FachuanKit/Sources/FachuanKitUI/SpeechDictationController.swift")
        XCTAssertTrue(controller.contains("contextualTerms: [String] = []"))
        XCTAssertTrue(controller.contains("requiresOnDeviceOnly: Bool = false"))
        XCTAssertTrue(controller.contains("req.contextualStrings = mergedContextualStrings"))
        XCTAssertTrue(controller.contains("req.requiresOnDeviceRecognition = true"))
        XCTAssertTrue(controller.contains("nonisolated private static func startRecognitionTask"))
        XCTAssertFalse(controller.contains("requiresOnDeviceRecognition = false"))

        let sheet = try source("FachuanKit/Sources/FachuanKitUI/LocalAudioTranscriberSheet.swift")
        XCTAssertTrue(sheet.contains("SFSpeechURLRecognitionRequest(url: url)"))
        XCTAssertTrue(sheet.contains("request.requiresOnDeviceRecognition = true"))
        XCTAssertTrue(sheet.contains("request.contextualStrings = LegalSpeechLexicon.mergedTerms()"))
        XCTAssertTrue(sheet.contains("onFillDraft"))
        XCTAssertTrue(sheet.contains("onSaveNote"))
        XCTAssertFalse(sheet.contains("requiresOnDeviceRecognition = false"), "绝不允许端侧降级")
        XCTAssertFalse(sheet.contains("URLSession"), "本地转写不得包含任何网络上传路径")
        XCTAssertTrue(sheet.contains("nonisolated private static func startFileRecognitionTask"))
        XCTAssertTrue(sheet.contains("nonisolated private static func loadDroppedFileURL"))
        // 设计令牌与 textScale：全部文本走 .fachuanFont，不写死系统字号或原始色值。
        XCTAssertTrue(sheet.contains(".fachuanFont("))
        XCTAssertFalse(sheet.contains(".font(.system("))
        XCTAssertFalse(sheet.contains("Color(red:"))
        XCTAssertFalse(sheet.contains("FachuanColor.mutedForeground.opacity("))
        // 每个 Image(systemName:) 必须在紧随修饰链上声明 accessibilityHidden(true) 或 accessibilityLabel。
        XCTAssertEqual(iconLinesMissingAccessibility(in: sheet), [], "存在未分类图标")
        XCTAssertGreaterThanOrEqual(sheet.components(separatedBy: "Image(systemName:").count - 1, 2)
    }

    // MARK: - 停顿分段器

    func testSegmenterSplitsByPauseThresholdAndJoinsChinese() {
        let timed = [
            AudioTranscriptTimedSegment(substring: "今天", timestamp: 0.0, duration: 0.4),
            AudioTranscriptTimedSegment(substring: "我们", timestamp: 0.4, duration: 0.4),
            AudioTranscriptTimedSegment(substring: "核对", timestamp: 0.8, duration: 0.4),
            AudioTranscriptTimedSegment(substring: "合同", timestamp: 2.5, duration: 0.5),
            AudioTranscriptTimedSegment(substring: "条款", timestamp: 3.0, duration: 0.5),
        ]
        let segments = AudioTranscriptSegmenter.segments(from: timed)
        XCTAssertEqual(segments.map(\.text), ["今天我们核对", "合同条款"])
        XCTAssertEqual(segments.map(\.id), [0, 1])
        XCTAssertEqual(segments[0].startTime, 0.0, accuracy: 0.0001)
        XCTAssertEqual(segments[0].endTime, 1.2, accuracy: 0.0001)
        XCTAssertEqual(segments[1].startTime, 2.5, accuracy: 0.0001)
        XCTAssertEqual(segments[1].endTime, 3.5, accuracy: 0.0001)
        XCTAssertEqual(AudioTranscriptSegmenter.formattedText(from: segments), "今天我们核对\n\n合同条款")
    }

    func testSegmenterBoundaryGapAndCustomThreshold() {
        let below = [
            AudioTranscriptTimedSegment(substring: "甲", timestamp: 0.0, duration: 0.5),
            AudioTranscriptTimedSegment(substring: "乙", timestamp: 1.49, duration: 0.5),
        ]
        XCTAssertEqual(AudioTranscriptSegmenter.segments(from: below).map(\.text), ["甲乙"], "间隔 0.99s < 1.0s 不切段")

        let atThreshold = [
            AudioTranscriptTimedSegment(substring: "甲", timestamp: 0.0, duration: 0.5),
            AudioTranscriptTimedSegment(substring: "乙", timestamp: 1.5, duration: 0.5),
        ]
        XCTAssertEqual(AudioTranscriptSegmenter.segments(from: atThreshold).map(\.text), ["甲", "乙"], "间隔 = 阈值切段")

        let custom = [
            AudioTranscriptTimedSegment(substring: "甲", timestamp: 0.0, duration: 0.5),
            AudioTranscriptTimedSegment(substring: "乙", timestamp: 1.0, duration: 0.5),
        ]
        XCTAssertEqual(AudioTranscriptSegmenter.segments(from: custom, pauseThreshold: 0.4).map(\.text), ["甲", "乙"])
        XCTAssertEqual(AudioTranscriptSegmenter.segments(from: custom, pauseThreshold: 0.6).map(\.text), ["甲乙"])
        // 非有限阈值回退默认 1.0s：间隔 0.5s 不切段。
        XCTAssertEqual(AudioTranscriptSegmenter.segments(from: custom, pauseThreshold: .nan).map(\.text), ["甲乙"])
    }

    func testSegmenterHandlesEmptyBlankInvalidTimingAndClear() {
        XCTAssertTrue(AudioTranscriptSegmenter.segments(from: []).isEmpty)
        XCTAssertEqual(AudioTranscriptSegmenter.formattedText(from: []), "")
        let blanks = [
            AudioTranscriptTimedSegment(substring: "   ", timestamp: 0, duration: 0.2),
            AudioTranscriptTimedSegment(substring: "\n\t", timestamp: 0.3, duration: 0.2),
        ]
        XCTAssertTrue(AudioTranscriptSegmenter.segments(from: blanks).isEmpty)

        let messy = [
            AudioTranscriptTimedSegment(substring: "   ", timestamp: 0, duration: 0.2),
            AudioTranscriptTimedSegment(substring: "有效", timestamp: .nan, duration: .infinity),
            AudioTranscriptTimedSegment(substring: "内容", timestamp: -5, duration: -1),
        ]
        let segments = AudioTranscriptSegmenter.segments(from: messy)
        XCTAssertEqual(segments.map(\.text), ["有效内容"])
        XCTAssertTrue(segments.allSatisfy {
            $0.startTime.isFinite && $0.endTime.isFinite && $0.startTime >= 0 && $0.endTime >= $0.startTime
        })
        XCTAssertEqual(AudioTranscriptSegmenter.formattedText(from: segments), "有效内容")
        XCTAssertEqual(AudioTranscriptSegmenter.formattedText(from: [
            AudioTranscriptSegment(id: 0, startTime: 0, endTime: 1, text: "   "),
            AudioTranscriptSegment(id: 1, startTime: 1, endTime: 2, text: "第一段"),
        ]), "第一段")
    }

    func testSegmenterJoinsLatinWordsWithSpaceAndChineseWithout() {
        let latin = [
            AudioTranscriptTimedSegment(substring: "Hello,", timestamp: 0, duration: 0.3),
            AudioTranscriptTimedSegment(substring: "world", timestamp: 0.3, duration: 0.3),
            AudioTranscriptTimedSegment(substring: "今天", timestamp: 0.6, duration: 0.3),
        ]
        XCTAssertEqual(AudioTranscriptSegmenter.segments(from: latin).map(\.text), ["Hello, world今天"])
        XCTAssertEqual(AudioTranscriptSegmenter.joined(["Hello", "world"]), "Hello world")
        XCTAssertEqual(AudioTranscriptSegmenter.joined(["表见", "代理"]), "表见代理")
    }

    // MARK: - 文件白名单 / 隐私清理 / 离线文案 / 模型

    func testFilePolicySupportsFormatsAndSanitizesDisplayName() {
        for ext in ["m4a", "mp3", "wav", "M4A", "MP3", "WAV"] {
            let url = URL(fileURLWithPath: "/示例目录/案件录音/会谈.\(ext)")
            XCTAssertTrue(LocalAudioTranscriberFilePolicy.isSupported(url), "应支持 .\(ext)")
        }
        for ext in ["txt", "pdf", "mp4", "m4v"] {
            let url = URL(fileURLWithPath: "/示例目录/案件录音/会谈.\(ext)")
            XCTAssertFalse(LocalAudioTranscriberFilePolicy.isSupported(url))
        }
        XCTAssertFalse(LocalAudioTranscriberFilePolicy.isSupported(URL(fileURLWithPath: "/示例目录/案件录音/会谈")))
        XCTAssertFalse(LocalAudioTranscriberFilePolicy.isSupported(URL(string: "https://example.invalid/meeting.m4a")!))
        XCTAssertEqual(LocalAudioTranscriberFilePolicy.supportedExtensions, Set(["m4a", "mp3", "wav"]))

        let display = LocalAudioTranscriberFilePolicy.displayName(
            for: URL(fileURLWithPath: "/示例目录/案件录音/客户会谈.m4a")
        )
        XCTAssertEqual(display, "客户会谈.m4a")
        XCTAssertFalse(display.contains("/"), "不得把完整本机路径暴露给 UI")
        XCTAssertEqual(LocalAudioTranscriberFilePolicy.sanitizedDisplayName("   "), "未命名录音")
    }

    func testGuidanceMessagesMentionOfflinePackAndNeverCloudFallback() {
        let missing = LocalAudioTranscriberGuidance.offlinePackMissingMessage
        XCTAssertTrue(missing.contains("离线语音包"))
        XCTAssertTrue(missing.contains("不会将录音上传到云端"))
        let codes: [Int?] = [nil, 0, -1, 1234]
        for code in codes {
            let message = LocalAudioTranscriberGuidance.failureMessage(errorCode: code)
            XCTAssertTrue(message.contains("离线语音包"), "失败提示必须引导下载离线语音包")
            XCTAssertTrue(message.contains("不会将录音上传云端"), "失败提示必须声明不上云")
            XCTAssertFalse(message.contains("/"), "失败提示不得泄露本地路径")
            if let code {
                XCTAssertTrue(message.contains("\(code)"))
            }
        }
        let allMessages = [
            LocalAudioTranscriberGuidance.unsupportedFormatMessage,
            LocalAudioTranscriberGuidance.permissionMessage,
            LocalAudioTranscriberGuidance.serviceUnavailableMessage,
            LocalAudioTranscriberGuidance.importFailedMessage,
            LocalAudioTranscriberGuidance.emptyResultMessage,
            missing,
        ]
        XCTAssertTrue(allMessages.allSatisfy { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty })
    }

    @MainActor
    func testModelRejectsUnsupportedFormatAndHidesPathWithoutSpeech() async {
        let model = LocalAudioTranscriberModel(recognizer: nil)
        await model.transcribe(url: URL(fileURLWithPath: "/示例目录/案件录音/会议纪要.txt"))
        XCTAssertFalse(model.isTranscribing)
        XCTAssertEqual(model.errorMessage, LocalAudioTranscriberGuidance.unsupportedFormatMessage)
        XCTAssertEqual(model.selectedFileName, "会议纪要.txt")
        XCTAssertFalse(model.selectedFileName?.contains("/") ?? true)
        XCTAssertFalse(model.canExportDraft)
    }

    @MainActor
    func testModelUnavailableRecognizerDraftExportGateAndClear() async {
        let model = LocalAudioTranscriberModel(recognizer: nil)
        await model.transcribe(url: URL(fileURLWithPath: "/示例目录/案件录音/客户会谈.m4a"))
        XCTAssertFalse(model.isTranscribing)
        XCTAssertEqual(model.errorMessage, LocalAudioTranscriberGuidance.serviceUnavailableMessage)
        XCTAssertEqual(model.selectedFileName, "客户会谈.m4a")

        model.draftText = "   \n\t"
        XCTAssertFalse(model.canExportDraft)
        XCTAssertEqual(model.trimmedDraft, "")
        model.draftText = "  示例甲公司同意分期履行。\n"
        XCTAssertTrue(model.canExportDraft)
        XCTAssertEqual(model.trimmedDraft, "示例甲公司同意分期履行。")

        model.fail("模拟错误")
        XCTAssertEqual(model.errorMessage, "模拟错误")
        model.clear()
        XCTAssertNil(model.selectedFileName)
        XCTAssertTrue(model.segments.isEmpty)
        XCTAssertEqual(model.draftText, "")
        XCTAssertNil(model.errorMessage)
        XCTAssertFalse(model.isTranscribing)
        XCTAssertFalse(model.canExportDraft)
    }
}
