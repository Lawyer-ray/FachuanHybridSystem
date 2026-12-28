import Foundation
import XCTest
@testable import FachuanKitUI

/// R2-004（P2 隐私 / MAC-R1-011 回归）：设置→账户页手机号必须脱敏展示，
/// 界面文案与 AX/VoiceOver 标签都不得出现完整 11 位明文。
/// 测试全部使用虚构占位号码（`13800000000` 等），不含任何真实联系方式。
final class MacR2PhoneMaskTests: XCTestCase {
    private static let appleRoot: URL = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // apple

    private func source(_ relativePath: String) throws -> String {
        try String(contentsOf: Self.appleRoot.appendingPathComponent(relativePath), encoding: .utf8)
    }

    private func hasConsecutiveDigits(_ text: String, count: Int) -> Bool {
        var run = 0
        for ch in text {
            if ch.isASCII && ch.isNumber {
                run += 1
                if run >= count { return true }
            } else {
                run = 0
            }
        }
        return false
    }

    // MARK: - 常规 11 位手机号

    func testElevenDigitPhoneKeepsFirstThreeAndLastFour() {
        XCTAssertEqual(SettingsPhoneMask.mask("13800000000"), "138****0000")
        XCTAssertEqual(SettingsPhoneMask.mask("13800000000").count, 11) // privacy-allow 虚构手机号
        XCTAssertEqual(SettingsPhoneMask.mask("13800000000").filter { $0 == "*" }.count, 4) // privacy-allow 虚构手机号
    }

    func testWhitespaceAndSeparatorsAreIgnoredForElevenDigits() {
        XCTAssertEqual(SettingsPhoneMask.mask("  138 0000 0000  "), "138****0000")
        XCTAssertEqual(SettingsPhoneMask.mask("138-0000-0000"), "138****0000")
        XCTAssertEqual(SettingsPhoneMask.mask(" 13800000000\n"), "138****0000")
    }

    func testMaskedOutputNeverContainsElevenConsecutiveDigits() {
        let samples: [String] = [
            "13800000000", // privacy-allow 虚构手机号
            " 138 0000 0000 ",
            "+86 138-0000-0000",
            "13800000000 / 13900000000", // privacy-allow 虚构手机号
            "010-12345678", // privacy-allow 虚构座机号
        ]
        for raw in samples {
            let masked = SettingsPhoneMask.mask(raw)
            XCTAssertFalse(
                hasConsecutiveDigits(masked, count: 11),
                "脱敏结果不得保留 11 位连续数字：\(raw) → \(masked)"
            )
            XCTAssertFalse(masked.contains(raw.trimmingCharacters(in: .whitespacesAndNewlines)))
        }
    }

    // MARK: - 长度边界（13 位带区号 / 7–10 位 / ≤4 位）

    func testNonElevenDigitNumbersMaskMiddleConservatively() {
        // 带 +86 区号的 13 位：保留前 2 后 2，中间全部 *。
        XCTAssertEqual(SettingsPhoneMask.mask("+86 138-0000-0000"), "86*********00")
        // 8 位座机：保留前 2 后 2。
        XCTAssertEqual(SettingsPhoneMask.mask("12345678"), "12****78")
        // 7 位：保留前 2 后 2。
        XCTAssertEqual(SettingsPhoneMask.mask("1234567"), "12***67")
        // 5 位：保留前 2 后 2。
        XCTAssertEqual(SettingsPhoneMask.mask("12345"), "12*45")
    }

    func testShortNumbersAreFullyMasked() {
        XCTAssertEqual(SettingsPhoneMask.mask("1234"), "****")
        XCTAssertEqual(SettingsPhoneMask.mask("12"), "**")
        XCTAssertEqual(SettingsPhoneMask.mask("1"), "*")
        XCTAssertEqual(SettingsPhoneMask.mask(""), "")
        XCTAssertEqual(SettingsPhoneMask.mask("   "), "")
    }

    // MARK: - 非数字内容

    func testNonDigitContentIsMaskedAndDropped() {
        XCTAssertEqual(SettingsPhoneMask.mask("abc"), "***")
        XCTAssertEqual(SettingsPhoneMask.mask("ab 12"), "**")
        XCTAssertEqual(SettingsPhoneMask.mask("–"), "*")
        // 混合字母与 11 位数字时，只按数字串掩码（字母不回显）。
        XCTAssertEqual(SettingsPhoneMask.mask("phone: 13800000000"), "138****0000")
    }

    // MARK: - 源码守卫：设置页必须走脱敏函数，不直接渲染明文

    func testSettingsAccountRowUsesMaskedPhoneForTextAndAccessibility() throws {
        let text = try source("Apps/macOS/SettingsView+AccountAndGeneral.swift")
        XCTAssertTrue(text.contains("SettingsPhoneMask.mask(phone)"), "手机号行必须经 SettingsPhoneMask.mask 脱敏")
        XCTAssertTrue(text.contains("Text(maskedPhone)"), "界面必须渲染脱敏后的 maskedPhone")
        XCTAssertTrue(text.contains(".accessibilityLabel(\"手机号 \\(maskedPhone)\")"), "AX/VoiceOver 标签不得暴露明文")
        XCTAssertFalse(text.contains("Text(phone)"), "禁止直接渲染原始手机号")
    }
}
