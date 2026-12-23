import XCTest

/// 守 `native/apple/Apps/Shared/Localizable.xcstrings` 的契约：
/// - 源语言必须是中文（zh-Hans）；
/// - 已有 English 译文非空、不含残留汉字（品牌白名单除外）、占位符与源 key 一致；
/// - 未填 English 的 key 必须显式标 `shouldTranslate: false`（草案期防漏网）。
final class LocalizationCatalogTests: XCTestCase {
    // MARK: - Catalog JSON 结构

    private struct Catalog: Decodable {
        let sourceLanguage: String
        let strings: [String: Entry]
    }

    private struct Entry: Decodable {
        let shouldTranslate: Bool?
        let localizations: [String: Localization]?
    }

    private struct Localization: Decodable {
        let stringUnit: StringUnit?
        let variations: Variations?
    }

    private struct Variations: Decodable {
        let plural: [String: VariationValue]?
    }

    private struct VariationValue: Decodable {
        let stringUnit: StringUnit?
    }

    private struct StringUnit: Decodable {
        let state: String?
        let value: String?
    }

    /// English 译文允许保留的 CJK 片段（品牌名等），检查前先移除。
    private static let allowedCJK: [String] = ["法穿SI Copilot", "法穿"]

    /// 现有 7 个 seed key：防止迁移/合并时被误删。
    private static let seedKeys: [String] = [
        "法穿SI Copilot",
        "新建会话",
        "设置",
        "任务中心",
        "发送",
        "停止生成",
        "正在显示本地加密只读缓存，联网后自动同步最新内容",
    ]

    /// Tests/FachuanKitTests/LocalizationCatalogTests.swift → native/apple
    private static let catalogURL: URL = URL(filePath: #filePath)
        .deletingLastPathComponent() // FachuanKitTests
        .deletingLastPathComponent() // Tests
        .deletingLastPathComponent() // FachuanKit
        .deletingLastPathComponent() // native/apple
        .appending(path: "Apps/Shared/Localizable.xcstrings")

    private func loadCatalog() throws -> Catalog {
        let data = try Data(contentsOf: Self.catalogURL)
        return try JSONDecoder().decode(Catalog.self, from: data)
    }

    private func values(in localization: Localization) -> [String] {
        var out: [String] = []
        if let value = localization.stringUnit?.value {
            out.append(value)
        }
        let plurals: [String: VariationValue] = localization.variations?.plural ?? [:]
        for variation in plurals.values {
            if let value = variation.stringUnit?.value {
                out.append(value)
            }
        }
        return out
    }

    // MARK: - 源语言与结构

    func testSourceLanguageIsSimplifiedChinese() throws {
        let catalog = try loadCatalog()
        XCTAssertEqual(catalog.sourceLanguage, "zh-Hans")
        XCTAssertFalse(catalog.strings.isEmpty, "catalog 不应为空")
    }

    func testSeedKeysArePresent() throws {
        let catalog = try loadCatalog()
        for key in Self.seedKeys {
            XCTAssertNotNil(catalog.strings[key], "seed key 被删了：\(key)")
        }
    }

    func testLocalizedValuesAreNonEmpty() throws {
        let catalog = try loadCatalog()
        for (key, entry) in catalog.strings {
            for (language, localization) in entry.localizations ?? [:] {
                let values = values(in: localization)
                XCTAssertFalse(values.isEmpty, "\(key) → \(language) 没有 stringUnit.value")
                for value in values {
                    XCTAssertFalse(value.isEmpty, "\(key) → \(language) 值为空")
                }
            }
        }
    }

    func testSimplifiedChineseValueMatchesSourceKey() throws {
        let catalog = try loadCatalog()
        for (key, entry) in catalog.strings {
            guard let zh = entry.localizations?["zh-Hans"] else { continue }
            for value in values(in: zh) {
                XCTAssertEqual(value, key, "zh-Hans 源值应与 key 一致：\(key)")
            }
        }
    }

    // MARK: - English 译文契约

    func testUntranslatedKeysAreExplicitlyMarked() throws {
        let catalog = try loadCatalog()
        for (key, entry) in catalog.strings {
            let hasEnglish = !(entry.localizations?["en"].map(values(in:)) ?? []).isEmpty
            if !hasEnglish {
                XCTAssertEqual(
                    entry.shouldTranslate,
                    false,
                    "\(key) 缺 en 译文；Phase 1 草案期请标 shouldTranslate: false，翻完再打开"
                )
            }
        }
    }

    func testPlaceholdersMatchSourceKey() throws {
        let catalog = try loadCatalog()
        for (key, entry) in catalog.strings {
            guard let en = entry.localizations?["en"] else { continue }
            let expected = placeholderSignature(key)
            for value in values(in: en) {
                XCTAssertEqual(
                    placeholderSignature(value),
                    expected,
                    "占位符不一致：\(key) → \(value)"
                )
            }
        }
    }

    func testEnglishTranslationsContainNoHan() throws {
        let catalog = try loadCatalog()
        for (key, entry) in catalog.strings {
            guard let en = entry.localizations?["en"] else { continue }
            for value in values(in: en) {
                var stripped = value
                for allowed in Self.allowedCJK {
                    stripped = stripped.replacingOccurrences(of: allowed, with: "")
                }
                XCTAssertFalse(containsHan(stripped), "\(key) 的 en 译文残留汉字：\(value)")
            }
        }
    }

    // MARK: - 占位符解析（位置参数按位比较，字面 %% 不误判）

    private func placeholderSignature(_ text: String) -> [String] {
        let raw = rawPlaceholders(in: text)
        let hasPositional = raw.contains { $0.position != nil }
        let hasSequential = raw.contains { $0.position == nil }
        if hasPositional && hasSequential {
            return raw.map { "\($0.position.map(String.init) ?? "?")\($0.type)" } + ["mixed"]
        }
        var next = 1
        var out: [String] = []
        for token in raw {
            let position = token.position ?? next
            next = max(next, position + 1)
            out.append("\(position):\(token.type)")
        }
        return out.sorted()
    }

    private func rawPlaceholders(in text: String) -> [(position: Int?, type: String)] {
        let chars = Array(text)
        let symbols = ["lld", "llu", "ld", "lf", "@", "d", "f", "u", "s"]
        var out: [(position: Int?, type: String)] = []
        var index = 0
        while index < chars.count {
            guard chars[index] == "%" else {
                index += 1
                continue
            }
            if index + 1 < chars.count, chars[index + 1] == "%" {
                index += 2 // 字面百分号
                continue
            }
            var cursor = index + 1
            var digits = ""
            while cursor < chars.count, chars[cursor].isNumber {
                digits.append(chars[cursor])
                cursor += 1
            }
            var position: Int?
            if !digits.isEmpty, cursor < chars.count, chars[cursor] == "$" {
                position = Int(digits)
                cursor += 1
            } else {
                cursor = index + 1
            }
            var matched: String?
            for symbol in symbols {
                let symbolChars = Array(symbol)
                if cursor + symbolChars.count <= chars.count,
                   Array(chars[cursor..<(cursor + symbolChars.count)]) == symbolChars {
                    matched = symbol
                    break
                }
            }
            if let matched {
                out.append((position: position, type: matched))
                index = cursor + matched.count
            } else {
                index += 1
            }
        }
        return out
    }

    private func containsHan(_ text: String) -> Bool {
        text.unicodeScalars.contains { scalar in
            let value = scalar.value
            return (0x3400...0x4DBF).contains(value)
                || (0x4E00...0x9FFF).contains(value)
                || (0xF900...0xFAFF).contains(value)
        }
    }
}
