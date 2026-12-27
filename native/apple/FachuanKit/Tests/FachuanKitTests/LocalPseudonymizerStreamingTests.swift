import CryptoKit
import Foundation
import XCTest
@testable import FachuanKit

final class LocalPseudonymizerStreamingTests: XCTestCase {
    private let validID = "110101199001010015" // privacy-allow 虚构证件号（校验位合法）
    private let invalidID = "110101199001010010" // privacy-allow 虚构证件号（校验位错误）
    private let validCreditCode = "91350100M000100Y43" // privacy-allow 虚构统一社会信用代码
    private let invalidCreditCode = "91350100M000100Y44" // privacy-allow 虚构统一社会信用代码（校验位错误）
    private let validBankCard = "6222020000000000000" // privacy-allow 虚构银行卡号
    private let invalidBankCard = "6222020000000000001" // privacy-allow 虚构银行卡号（Luhn 错误）
    private let validPhone = "13800000000" // privacy-allow 虚构手机号

    private func feedScalarByScalar(_ text: String, into de: inout StreamingDePseudonymizer) -> String {
        var out = ""
        for scalar in text.unicodeScalars {
            out += de.consume(String(scalar))
        }
        out += de.finish()
        return out
    }

    private func assertInvalidSchema(
        _ expression: @autoclosure () throws -> Void,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertThrowsError(try expression(), file: file, line: line) { error in
            guard let typed = error as? PseudonymizerError,
                  case PseudonymizerError.invalidSchema(_) = typed else {
                XCTFail("期望 invalidSchema，实际 \(error)", file: file, line: line)
                return
            }
        }
    }

    // MARK: - 出站

    func testPlaceholderFormatAndDeterministicOrdinalsPerCategory() {
        var map = PseudonymSessionMap()
        XCTAssertEqual(map.register(entity: "示例甲公司", category: .organization), "[公司_甲]")
        XCTAssertEqual(map.register(entity: "示例乙公司", category: .organization), "[公司_乙]")
        XCTAssertEqual(map.register(entity: "示例自然人甲", category: .person), "[自然人_甲]")
        XCTAssertEqual(map.register(entity: "示例自然人乙", category: .person), "[自然人_乙]")
        XCTAssertEqual(map.register(entity: validID, category: .idNumber), "[证件号_01]")
        XCTAssertEqual(map.register(entity: validCreditCode, category: .creditCode), "[信用代码_01]")
        XCTAssertEqual(map.register(entity: validBankCard, category: .bankCard), "[银行卡_01]")
        XCTAssertEqual(map.register(entity: validPhone, category: .phone), "[手机号_01]")
        XCTAssertEqual(map.register(entity: "手动保护对象", category: .custom), "[保护词_01]")
        // 同实体复用旧代号，不续号、不扩表
        XCTAssertEqual(map.register(entity: "示例甲公司", category: .organization), "[公司_甲]")
        XCTAssertEqual(map.reverse.count, 9)
        XCTAssertEqual(map.restore("由[公司_甲]与[自然人_乙]承担"), "由示例甲公司与示例自然人乙承担")
    }

    func testPseudonymizeDetectsIDCreditPhoneBankAndRejectsBadChecksums() {
        let text = "证件 \(validID)，信用代码 \(validCreditCode)，手机 \(validPhone)，账户 \(validBankCard)。"
            + "错误证件 \(invalidID)、错误代码 \(invalidCreditCode) 与错误账户 \(invalidBankCard) 不替换。"
        let result = LocalPseudonymizer().pseudonymize(text: text, map: PseudonymSessionMap())
        XCTAssertEqual(
            result.outgoingText,
            "证件 [证件号_01]，信用代码 [信用代码_01]，手机 [手机号_01]，账户 [银行卡_01]。"
                + "错误证件 \(invalidID)、错误代码 \(invalidCreditCode) 与错误账户 \(invalidBankCard) 不替换。"
        )
        XCTAssertEqual(result.replacements.map(\.category), [.idNumber, .creditCode, .phone, .bankCard])
        XCTAssertEqual(result.replacements.map(\.placeholder), ["[证件号_01]", "[信用代码_01]", "[手机号_01]", "[银行卡_01]"])
        XCTAssertEqual(result.updatedMap.restore(result.outgoingText), text)
        XCTAssertEqual(result.updatedMap.forward[validID], "[证件号_01]")
        XCTAssertFalse(result.outgoingText.contains(validID))
        XCTAssertFalse(result.outgoingText.contains(validCreditCode))
        XCTAssertFalse(result.outgoingText.contains(validPhone))
        XCTAssertFalse(result.outgoingText.contains(validBankCard))
    }

    func testManualTermsUseLongestPrefixAndOutrankValidators() {
        let text = "示例甲公司与示例乙公司约定联系 \(validPhone)。"
        let result = LocalPseudonymizer().pseudonymize(
            text: text,
            manualTerms: ["示例甲", "示例甲公司", "示例乙公司", validPhone],
            map: PseudonymSessionMap()
        )
        XCTAssertEqual(result.outgoingText, "[保护词_01]与[保护词_02]约定联系 [保护词_03]。")
        XCTAssertEqual(result.replacements.map(\.category), [.custom, .custom, .custom])
        XCTAssertNil(result.updatedMap.forward["示例甲"])
        XCTAssertEqual(result.updatedMap.forward["示例甲公司"], "[保护词_01]")
        XCTAssertEqual(result.updatedMap.forward[validPhone], "[保护词_03]")
    }

    func testInjectedEntitiesReusePlaceholderAcrossTurns() {
        let entities = [
            PseudonymEntity(name: "示例甲公司", category: .organization),
            PseudonymEntity(name: "示例自然人甲", category: .person),
        ]
        let pseudonymizer = LocalPseudonymizer()
        let first = pseudonymizer.pseudonymize(
            text: "示例甲公司与示例自然人甲通话。",
            manualTerms: [],
            map: PseudonymSessionMap(),
            entities: entities
        )
        XCTAssertEqual(first.outgoingText, "[公司_甲]与[自然人_甲]通话。")
        let second = pseudonymizer.pseudonymize(
            text: "再次确认示例自然人甲及示例甲公司的意见。",
            manualTerms: [],
            map: first.updatedMap,
            entities: entities
        )
        XCTAssertEqual(second.outgoingText, "再次确认[自然人_甲]及[公司_甲]的意见。")
        XCTAssertEqual(second.updatedMap.reverse.count, 2)
        XCTAssertEqual(second.updatedMap.forward.count, 2)
        let third = pseudonymizer.pseudonymize(
            text: "示例乙公司",
            manualTerms: [],
            map: second.updatedMap,
            entities: entities + [PseudonymEntity(name: "示例乙公司", category: .organization)]
        )
        XCTAssertEqual(third.outgoingText, "[公司_乙]")
        XCTAssertEqual(third.updatedMap.reverse.count, 3)
    }

    func testRegexValidatorsOutrankInjectedEntities() {
        let entities = [
            PseudonymEntity(name: validPhone, category: .person),
            PseudonymEntity(name: validID, category: .organization),
        ]
        let result = LocalPseudonymizer().pseudonymize(
            text: "\(validPhone) / \(validID)",
            manualTerms: [],
            map: PseudonymSessionMap(),
            entities: entities
        )
        XCTAssertEqual(result.outgoingText, "[手机号_01] / [证件号_01]")
        XCTAssertEqual(result.replacements.map(\.category), [.phone, .idNumber])
    }

    func testPlainTextDatesCaseNumbersAndAmountsAreNotPseudonymized() {
        let text = "2026年12月27日，案号（20XX）粤01民初某某号，金额 1000000000000 元。"
        let result = LocalPseudonymizer().pseudonymize(text: text, manualTerms: [], map: PseudonymSessionMap())
        XCTAssertEqual(result.outgoingText, text)
        XCTAssertTrue(result.replacements.isEmpty)
        XCTAssertTrue(result.updatedMap.forward.isEmpty)
    }

    // MARK: - 入站流式

    func testFifteenPlaceholdersStreamedAsSingleScalarChunksMatchRestoredTextByteForByte() {
        let entities = [
            PseudonymEntity(name: "示例甲公司", category: .organization),
            PseudonymEntity(name: "示例乙公司", category: .organization),
            PseudonymEntity(name: "示例丙公司", category: .organization),
            PseudonymEntity(name: "示例自然人甲", category: .person),
            PseudonymEntity(name: "示例自然人乙", category: .person),
        ]
        let original = """
        # 并购意向备忘录
        示例甲公司拟与示例乙公司及示例丙公司签署框架协议，示例自然人甲代表示例甲公司出席，示例自然人乙为项目联系人。
        > 要点一：示例甲公司应在交割前向示例自然人甲提供清单；示例乙公司承担尽调费用。
        > 要点二：示例自然人乙须在期限内回复示例丙公司；示例甲公司保留解除权。
        > 要点三：由示例乙公司牵头与示例甲公司、示例丙公司核对 [附件](https://example.invalid/doc)。
        """
        let result = LocalPseudonymizer().pseudonymize(
            text: original,
            manualTerms: [],
            map: PseudonymSessionMap(),
            entities: entities
        )
        XCTAssertEqual(result.replacements.count, 15)
        XCTAssertEqual(result.outgoingText.filter { $0 == "[" }.count, 16) // 15 个占位符 + 1 个 markdown 链接
        for entity in entities {
            XCTAssertFalse(result.outgoingText.contains(entity.name), "出站正文不得含真名：\(entity.name)")
        }
        var de = StreamingDePseudonymizer(map: result.updatedMap)
        let streamed = feedScalarByScalar(result.outgoingText, into: &de)
        XCTAssertEqual(Data(streamed.utf8), Data(original.utf8))
        XCTAssertEqual(streamed, original)
        XCTAssertEqual(de.finish(), "")
    }

    func testStreamingRestoresPlaceholderSplitAcrossFramesWithoutLeak() {
        var map = PseudonymSessionMap()
        _ = map.register(entity: "示例甲公司", category: .organization)

        var de = StreamingDePseudonymizer(map: map)
        XCTAssertEqual(de.consume("建议由[公"), "建议由")
        XCTAssertEqual(de.consume("司_甲]"), "示例甲公司")
        XCTAssertEqual(de.consume("承担"), "承担")
        XCTAssertEqual(de.finish(), "")

        var instant = StreamingDePseudonymizer(map: map)
        XCTAssertEqual(instant.consume("建议由[公司_甲]承担"), "建议由示例甲公司承担")

        var piecewise = StreamingDePseudonymizer(map: map)
        var collected = ""
        for chunk in ["建", "议", "[", "公", "司_", "甲", "]", "承担"] {
            let piece = piecewise.consume(chunk)
            XCTAssertFalse(piece.contains("公司_甲") || piece.contains("[公"), "不得闪出半截占位符：\(piece)")
            collected += piece
        }
        XCTAssertEqual(collected, "建议示例甲公司承担")
        XCTAssertEqual(piecewise.finish(), "")
    }

    func testStreamingLeavesMarkdownLinksAndUnknownBracketsUntouched() {
        var map = PseudonymSessionMap()
        _ = map.register(entity: "示例甲公司", category: .organization)
        var de = StreamingDePseudonymizer(map: map)
        let text = "详见 [示例协议文本](https://example.invalid/doc)、[未登记标签] 与 [公司_甲]。"
        let streamed = feedScalarByScalar(text, into: &de)
        XCTAssertEqual(streamed, "详见 [示例协议文本](https://example.invalid/doc)、[未登记标签] 与 示例甲公司。")

        var split = StreamingDePseudonymizer(map: map)
        XCTAssertEqual(split.consume("详见 [示例"), "详见 ")
        XCTAssertEqual(split.consume("协议文本](url)"), "[示例协议文本](url)")
        XCTAssertEqual(split.finish(), "")
    }

    func testStreamingHandlesAdjacentPlaceholdersAcrossChunkBoundaries() {
        var map = PseudonymSessionMap()
        _ = map.register(entity: "示例甲公司", category: .organization)
        _ = map.register(entity: "示例自然人甲", category: .person)

        var de = StreamingDePseudonymizer(map: map)
        XCTAssertEqual(de.consume("[公司_甲][自然"), "示例甲公司")
        XCTAssertEqual(de.consume("人_甲]，["), "示例自然人甲，")
        XCTAssertEqual(de.consume("公司_甲]"), "示例甲公司")
        XCTAssertEqual(de.finish(), "")

        var sameFrame = StreamingDePseudonymizer(map: map)
        XCTAssertEqual(sameFrame.consume("[公司_甲][自然人_甲]"), "示例甲公司示例自然人甲")
        XCTAssertEqual(sameFrame.finish(), "")
    }

    func testStreamingFinishFlushesHoldbackAndLeavesNoResidue() {
        var map = PseudonymSessionMap()
        _ = map.register(entity: "示例甲公司", category: .organization)

        var de = StreamingDePseudonymizer(map: map)
        XCTAssertEqual(de.consume("建议[公"), "建议")
        XCTAssertEqual(de.finish(), "[公")
        XCTAssertEqual(de.finish(), "")
        XCTAssertEqual(de.consume("后续"), "后续")

        var partial = StreamingDePseudonymizer(map: map)
        XCTAssertEqual(partial.consume("尾[公司_甲"), "尾")
        XCTAssertEqual(partial.finish(), "[公司_甲")
        XCTAssertEqual(partial.finish(), "")
    }

    func testClearSensitiveStateDropsHoldbackAndReverseMap() {
        var map = PseudonymSessionMap()
        _ = map.register(entity: "示例甲公司", category: .organization)
        var de = StreamingDePseudonymizer(map: map)
        XCTAssertEqual(de.consume("建议[公"), "建议")
        de.clearSensitiveState()
        XCTAssertEqual(de.finish(), "")
        XCTAssertEqual(de.consume("前缀[公司_甲]"), "前缀[公司_甲]")
    }

    func testAlternativeBracketDelimiterHoldsUntilClosedOrFinished() {
        var de = StreamingDePseudonymizer()
        XCTAssertEqual(de.consume("前〖未"), "前")
        XCTAssertEqual(de.consume("闭合〗后"), "〖未闭合〗后")
        XCTAssertEqual(de.finish(), "")

        var unfinished = StreamingDePseudonymizer()
        XCTAssertEqual(unfinished.consume("前〖未"), "前")
        XCTAssertEqual(unfinished.finish(), "〖未")
        XCTAssertEqual(unfinished.finish(), "")
    }

    func testOverlongOpenBracketFlushesWithoutUnboundedHoldback() {
        var map = PseudonymSessionMap()
        _ = map.register(entity: "示例甲公司", category: .organization)

        var probe = StreamingDePseudonymizer(map: map)
        let underLimit = "[" + String(repeating: "说", count: 7) // 22 字节 < 24，仍在窗口内驻留
        XCTAssertEqual(probe.consume(underLimit), "")
        XCTAssertEqual(probe.consume("说"), underLimit + "说") // 25 字节 ≥ 24，立即整体冲刷
        XCTAssertEqual(probe.finish(), "")

        var de = StreamingDePseudonymizer(map: map)
        let noise = String(repeating: "说", count: 30)
        let input = "前文[" + noise + "[公司_甲]后文"
        var out = ""
        for scalar in input.unicodeScalars {
            out += de.consume(String(scalar))
        }
        XCTAssertEqual(de.finish(), "")
        XCTAssertEqual(out, "前文[" + noise + "示例甲公司后文")

        var link = StreamingDePseudonymizer(map: map)
        let linkText = String(repeating: "链", count: 20)
        var linkOut = ""
        for scalar in ("[" + linkText + "](url)").unicodeScalars {
            linkOut += link.consume(String(scalar))
        }
        XCTAssertEqual(link.finish(), "")
        XCTAssertEqual(linkOut, "[" + linkText + "](url)")
    }

    // MARK: - 映射表加密与 schema

    func testSessionMapSealUnsealRoundTripAndRejectsWrongKeyOrAAD() throws {
        var map = PseudonymSessionMap()
        _ = map.register(entity: "示例甲公司", category: .organization)
        _ = map.register(entity: "示例自然人甲", category: .person)
        _ = map.register(entity: validID, category: .idNumber)
        let key = SymmetricKey(size: .bits256)
        let sealed = try map.seal(using: key, aad: "acct-1:session-1")
        XCTAssertFalse(sealed.isEmpty)

        let unsealed = try PseudonymSessionMap.unseal(sealed, using: key, aad: "acct-1:session-1")
        XCTAssertEqual(unsealed, map)
        XCTAssertEqual(unsealed.restore("[公司_甲]与[自然人_甲]"), "示例甲公司与示例自然人甲")

        let wrongKey = SymmetricKey(size: .bits256)
        XCTAssertThrowsError(try PseudonymSessionMap.unseal(sealed, using: wrongKey, aad: "acct-1:session-1")) { error in
            XCTAssertEqual(error as? PseudonymizerError, PseudonymizerError.unsealFailed)
        }
        XCTAssertThrowsError(try PseudonymSessionMap.unseal(sealed, using: key, aad: "acct-1:session-2")) { error in
            XCTAssertEqual(error as? PseudonymizerError, PseudonymizerError.unsealFailed)
        }
        var tampered = sealed
        tampered[tampered.index(before: tampered.endIndex)] ^= 0xFF
        XCTAssertThrowsError(try PseudonymSessionMap.unseal(tampered, using: key, aad: "acct-1:session-1"))
    }

    func testSessionMapSchemaValidationAllowsEmptyAndRejectsMalformed() throws {
        let empty = PseudonymSessionMap()
        XCTAssertNoThrow(try empty.validate())
        let key = SymmetricKey(size: .bits256)
        let sealed = try empty.seal(using: key, aad: "acct:empty")
        XCTAssertEqual(try PseudonymSessionMap.unseal(sealed, using: key, aad: "acct:empty"), empty)

        assertInvalidSchema(try PseudonymSessionMap(forward: ["示例": "[公司_甲]"], reverse: [:]).validate())
        assertInvalidSchema(try PseudonymSessionMap(
            forward: ["示例": "[公司_甲]"],
            reverse: ["[公司_甲]": "另一个示例"]
        ).validate())
        assertInvalidSchema(try PseudonymSessionMap(forward: ["": "[公司_甲]"], reverse: ["[公司_甲]": ""]).validate())
        assertInvalidSchema(try PseudonymSessionMap(forward: ["示例": "无括号"], reverse: ["无括号": "示例"]).validate())
        let overlong = "[超长占位符_" + String(repeating: "甲", count: 10) + "]"
        assertInvalidSchema(try PseudonymSessionMap(forward: ["示例": overlong], reverse: [overlong: "示例"]).validate())
        let wrongVersion = try JSONDecoder().decode(
            PseudonymSessionMap.self,
            from: Data(#"{"schemaVersion":99,"forward":{},"reverse":{}}"#.utf8)
        )
        assertInvalidSchema(try wrongVersion.validate())
        let missingVersion = try JSONDecoder().decode(
            PseudonymSessionMap.self,
            from: Data(#"{"forward":{},"reverse":{}}"#.utf8)
        )
        assertInvalidSchema(try missingVersion.validate())
    }
}
