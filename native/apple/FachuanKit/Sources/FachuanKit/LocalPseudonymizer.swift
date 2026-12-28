import CryptoKit
import Foundation

/// 端侧假名化类别。`label` 是占位符协议的一部分（不是 UI 文案）：
/// 云端只看到 `[公司_甲]` / `[自然人_乙]` / `[证件号_01]` 这类稳定代号，
/// 本机映射表负责还原真名。
public enum PseudonymCategory: String, Codable, CaseIterable, Hashable, Sendable {
    case organization
    case person
    case idNumber
    case creditCode
    case bankCard
    case phone
    case custom

    public var label: String {
        switch self {
        case .organization: return "公司"
        case .person: return "自然人"
        case .idNumber: return "证件号"
        case .creditCode: return "信用代码"
        case .bankCard: return "银行卡"
        case .phone: return "手机号"
        case .custom: return "保护词"
        }
    }

    /// 人和公司用天干序号（甲/乙/丙…），其余用两位数字（01/02…）。
    var usesChineseOrdinal: Bool {
        self == .organization || self == .person
    }

    static let chineseOrdinals: [Character] = ["甲", "乙", "丙", "丁", "戊", "己", "庚", "辛", "壬", "癸"]

    func placeholder(index: Int) -> String {
        let suffix: String
        if usesChineseOrdinal, index >= 1, index <= Self.chineseOrdinals.count {
            suffix = String(Self.chineseOrdinals[index - 1])
        } else if usesChineseOrdinal {
            suffix = String(index)
        } else {
            suffix = String(format: "%02d", index)
        }
        return "[\(label)_\(suffix)]"
    }

    func ordinalIndex(in placeholder: String) -> Int? {
        let head = "[\(label)_"
        guard placeholder.hasPrefix(head), placeholder.hasSuffix("]") else { return nil }
        let suffix = String(placeholder.dropFirst(head.count).dropLast())
        if let number = Int(suffix) { return number }
        guard suffix.count == 1, let character = suffix.first,
              let position = Self.chineseOrdinals.firstIndex(of: character) else { return nil }
        return position + 1
    }
}

/// 调用方可注入的实体（来自 NLTagger 或案件上下文），避免识别依赖运行环境。
public struct PseudonymEntity: Equatable, Hashable, Sendable {
    public let name: String
    public let category: PseudonymCategory

    public init(name: String, category: PseudonymCategory) {
        self.name = name
        self.category = category
    }
}

public struct PseudonymReplacement: Equatable, Sendable {
    public let original: String
    public let placeholder: String
    public let category: PseudonymCategory

    public init(original: String, placeholder: String, category: PseudonymCategory) {
        self.original = original
        self.placeholder = placeholder
        self.category = category
    }
}

public struct PseudonymizeResult: Equatable, Sendable {
    public let outgoingText: String
    public let updatedMap: PseudonymSessionMap
    public let replacements: [PseudonymReplacement]

    public init(outgoingText: String, updatedMap: PseudonymSessionMap, replacements: [PseudonymReplacement]) {
        self.outgoingText = outgoingText
        self.updatedMap = updatedMap
        self.replacements = replacements
    }
}

public enum PseudonymizerError: Error, Equatable, Sendable {
    case invalidSchema(String)
    case sealFailed
    case unsealFailed
}

// MARK: - 会话级双向映射表

/// 同一会话内原文 ↔ 占位符双射：多轮追问复用同一代号，持久化前用 AES-256-GCM 封装。
public struct PseudonymSessionMap: Codable, Equatable, Sendable {
    public static let currentSchemaVersion = 1

    public private(set) var schemaVersion: Int
    public private(set) var forward: [String: String]
    public private(set) var reverse: [String: String]

    private enum CodingKeys: String, CodingKey {
        case schemaVersion
        case forward
        case reverse
    }

    public init() {
        schemaVersion = Self.currentSchemaVersion
        forward = [:]
        reverse = [:]
    }

    public init(forward: [String: String], reverse: [String: String]) {
        schemaVersion = Self.currentSchemaVersion
        self.forward = forward
        self.reverse = reverse
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        // 缺 schemaVersion 记为 0，交给 validate() 拒绝，避免旧/异常结构混入。
        schemaVersion = try container.decodeIfPresent(Int.self, forKey: .schemaVersion) ?? 0
        forward = try container.decode([String: String].self, forKey: .forward)
        reverse = try container.decode([String: String].self, forKey: .reverse)
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(schemaVersion, forKey: .schemaVersion)
        try container.encode(forward, forKey: .forward)
        try container.encode(reverse, forKey: .reverse)
    }

    /// 同一实体同会话复用旧占位符；新实体按类别确定性续号（甲、乙… / 01、02…）。
    @discardableResult
    public mutating func register(entity: String, category: PseudonymCategory) -> String {
        guard !entity.isEmpty else { return entity }
        if let existing = forward[entity] { return existing }
        let maxIndex = reverse.keys.compactMap { category.ordinalIndex(in: $0) }.max() ?? 0
        let placeholder = category.placeholder(index: maxIndex + 1)
        forward[entity] = placeholder
        reverse[placeholder] = entity
        return placeholder
    }

    public func restore(_ text: String) -> String {
        guard !reverse.isEmpty, !text.isEmpty else { return text }
        return Self.replaceTokens(in: text, tokens: sortedTokens)
    }

    /// 空表也合法；任何非双射、空值、非法或超长占位符都拒绝（schema fail-closed）。
    public func validate() throws {
        guard schemaVersion == Self.currentSchemaVersion else {
            throw PseudonymizerError.invalidSchema("unsupported schemaVersion \(schemaVersion)")
        }
        guard forward.count == reverse.count else {
            throw PseudonymizerError.invalidSchema("forward/reverse count mismatch")
        }
        for (entity, placeholder) in forward {
            guard !entity.isEmpty, Self.isWellFormedPlaceholder(placeholder),
                  reverse[placeholder] == entity else {
                throw PseudonymizerError.invalidSchema("forward entry is not a valid bijection")
            }
        }
        for (placeholder, entity) in reverse {
            guard !entity.isEmpty, Self.isWellFormedPlaceholder(placeholder),
                  forward[entity] == placeholder else {
                throw PseudonymizerError.invalidSchema("reverse entry is not a valid bijection")
            }
        }
    }

    public func seal(using key: SymmetricKey, aad: String) throws -> Data {
        do {
            try validate()
            let plaintext = try JSONEncoder().encode(self)
            let sealed = try AES.GCM.seal(plaintext, using: key, authenticating: Data(aad.utf8))
            guard let combined = sealed.combined else { throw PseudonymizerError.sealFailed }
            return combined
        } catch let error as PseudonymizerError {
            throw error
        } catch {
            throw PseudonymizerError.sealFailed
        }
    }

    public static func unseal(_ sealedData: Data, using key: SymmetricKey, aad: String) throws -> PseudonymSessionMap {
        do {
            let box = try AES.GCM.SealedBox(combined: sealedData)
            let plaintext = try AES.GCM.open(box, using: key, authenticating: Data(aad.utf8))
            let decoded = try JSONDecoder().decode(PseudonymSessionMap.self, from: plaintext)
            try decoded.validate()
            return decoded
        } catch let error as PseudonymizerError {
            throw error
        } catch {
            throw PseudonymizerError.unsealFailed
        }
    }

    var sortedTokens: [(placeholder: String, entity: String)] {
        reverse.map { (placeholder: $0.key, entity: $0.value) }.sorted {
            if $0.placeholder.utf8.count != $1.placeholder.utf8.count {
                return $0.placeholder.utf8.count > $1.placeholder.utf8.count
            }
            return $0.placeholder < $1.placeholder
        }
    }

    /// 单遍扫描替换，避免还原后的原文再次被当作占位符二次替换。
    static func replaceTokens(in text: String, tokens: [(placeholder: String, entity: String)]) -> String {
        guard !tokens.isEmpty, !text.isEmpty else { return text }
        var result = String()
        result.reserveCapacity(text.count)
        var cursor = text.startIndex
        var segmentStart = cursor
        while cursor < text.endIndex {
            let character = text[cursor]
            if character == "[" || character == "〖" {
                let suffix = text[cursor...]
                if let token = tokens.first(where: { suffix.starts(with: $0.placeholder) }) {
                    if segmentStart < cursor { result.append(contentsOf: text[segmentStart..<cursor]) }
                    result += token.entity
                    cursor = text.index(cursor, offsetBy: token.placeholder.count)
                    segmentStart = cursor
                    continue
                }
            }
            cursor = text.index(after: cursor)
        }
        if segmentStart < text.endIndex { result.append(contentsOf: text[segmentStart...]) }
        return result
    }

    static func isWellFormedPlaceholder(_ value: String) -> Bool {
        guard let first = value.first, let last = value.last,
              value.count >= 3, value.utf8.count <= StreamingDePseudonymizer.maxTokenLength else {
            return false
        }
        let expectedClose: Character
        switch first {
        case "[": expectedClose = "]"
        case "〖": expectedClose = "〗"
        default: return false
        }
        guard last == expectedClose else { return false }
        let inner = value.dropFirst().dropLast()
        return !inner.isEmpty && !inner.contains(where: { "[]〖〗".contains($0) })
    }
}

// MARK: - 出站假名化

/// 纯本机出站识别管线：手动词最长前缀 → 正则确定性校验器 → 注入实体。
public struct LocalPseudonymizer: Sendable {
    public init() {}

    public func pseudonymize(
        text: String,
        manualTerms: [String] = [],
        map: PseudonymSessionMap = PseudonymSessionMap(),
        entities: [PseudonymEntity] = []
    ) -> PseudonymizeResult {
        guard !text.isEmpty else {
            return PseudonymizeResult(outgoingText: text, updatedMap: map, replacements: [])
        }

        var candidates: [Candidate] = []
        for term in manualTerms where !term.isEmpty {
            for range in literalRanges(of: term, in: text) {
                candidates.append(Candidate(range: range, category: .custom, priority: 0))
            }
        }
        candidates += regexCandidates(in: text)
        for entity in entities where !entity.name.isEmpty {
            for range in literalRanges(of: entity.name, in: text) {
                candidates.append(Candidate(range: range, category: entity.category, priority: 5))
            }
        }

        candidates.sort { lhs, rhs in
            if lhs.priority != rhs.priority { return lhs.priority < rhs.priority }
            if lhs.range.length != rhs.range.length { return lhs.range.length > rhs.range.length }
            return lhs.range.location < rhs.range.location
        }

        var selected: [Candidate] = []
        for candidate in candidates where !selected.contains(where: {
            NSIntersectionRange($0.range, candidate.range).length > 0
        }) {
            selected.append(candidate)
        }
        selected.sort { $0.range.location < $1.range.location }

        let ns = text as NSString
        var updatedMap = map
        var outgoing = ""
        var replacements: [PseudonymReplacement] = []
        var cursor = 0
        for candidate in selected {
            let location = candidate.range.location
            if location > cursor {
                outgoing += ns.substring(with: NSRange(location: cursor, length: location - cursor))
            }
            let original = ns.substring(with: candidate.range)
            let placeholder = updatedMap.register(entity: original, category: candidate.category)
            outgoing += placeholder
            replacements.append(
                PseudonymReplacement(original: original, placeholder: placeholder, category: candidate.category)
            )
            cursor = location + candidate.range.length
        }
        if cursor < ns.length {
            outgoing += ns.substring(with: NSRange(location: cursor, length: ns.length - cursor))
        }
        return PseudonymizeResult(outgoingText: outgoing, updatedMap: updatedMap, replacements: replacements)
    }

    // MARK: Detection

    private struct Candidate {
        let range: NSRange
        let category: PseudonymCategory
        let priority: Int
    }

    private func literalRanges(of term: String, in text: String) -> [NSRange] {
        let ns = text as NSString
        var ranges: [NSRange] = []
        var cursor = 0
        while cursor < ns.length {
            let search = NSRange(location: cursor, length: ns.length - cursor)
            let found = ns.range(of: term, options: [.literal], range: search)
            guard found.location != NSNotFound, found.length > 0 else { break }
            ranges.append(found)
            cursor = found.location + found.length
        }
        return ranges
    }

    private func regexCandidates(in text: String) -> [Candidate] {
        let ns = text as NSString
        let full = NSRange(location: 0, length: ns.length)
        var candidates: [Candidate] = []
        for match in Self.idNumberRegex.matches(in: text, options: [], range: full)
        where Self.isValidIDNumber(ns.substring(with: match.range)) {
            candidates.append(Candidate(range: match.range, category: .idNumber, priority: 1))
        }
        for match in Self.creditCodeRegex.matches(in: text, options: [], range: full)
        where Self.isValidCreditCode(ns.substring(with: match.range)) {
            candidates.append(Candidate(range: match.range, category: .creditCode, priority: 2))
        }
        for match in Self.bankCardRegex.matches(in: text, options: [], range: full)
        where Self.isValidBankCard(ns.substring(with: match.range)) {
            candidates.append(Candidate(range: match.range, category: .bankCard, priority: 3))
        }
        for match in Self.phoneRegex.matches(in: text, options: [], range: full) {
            candidates.append(Candidate(range: match.range, category: .phone, priority: 4))
        }
        return candidates
    }

    private static let idNumberRegex = try! NSRegularExpression(
        pattern: #"(?<![0-9A-Za-z])\d{17}[\dXx](?![0-9A-Za-z])"#
    )
    private static let creditCodeRegex = try! NSRegularExpression(
        pattern: #"(?<![0-9A-Za-z])[0-9A-HJ-NP-RTUWXY]{18}(?![0-9A-Za-z])"#,
        options: [.caseInsensitive]
    )
    private static let bankCardRegex = try! NSRegularExpression(
        pattern: #"(?<!\d)\d{13,19}(?!\d)"#
    )
    private static let phoneRegex = try! NSRegularExpression(
        pattern: #"(?<!\d)1[3-9]\d{9}(?!\d)"#
    )

    private static let idWeights = [7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2]
    private static let idCheckMap: [Character] = Array("10X98765432")
    private static let creditAlphabet: [Character] = Array("0123456789ABCDEFGHJKLMNPQRTUWXY")
    private static let creditWeights = [1, 3, 9, 27, 19, 26, 16, 17, 20, 29, 25, 13, 8, 24, 10, 30, 28]

    /// 18 位居民身份证：GB 11643 MOD 11-2 校验位。
    static func isValidIDNumber(_ value: String) -> Bool {
        let characters = Array(value.uppercased())
        guard characters.count == 18 else { return false }
        var sum = 0
        for index in 0..<17 {
            guard let digit = characters[index].wholeNumberValue else { return false }
            sum += digit * idWeights[index]
        }
        return characters[17] == idCheckMap[sum % 11]
    }

    /// 18 位统一社会信用代码：GB 32100 权重 31 取模校验。
    static func isValidCreditCode(_ value: String) -> Bool {
        let characters = Array(value.uppercased())
        guard characters.count == 18 else { return false }
        var sum = 0
        for index in 0..<17 {
            guard let position = creditAlphabet.firstIndex(of: characters[index]) else { return false }
            sum += position * creditWeights[index]
        }
        let checkIndex = (31 - (sum % 31)) % 31
        return characters[17] == creditAlphabet[checkIndex]
    }

    /// 13–19 位银行卡号：Luhn 校验。
    static func isValidBankCard(_ value: String) -> Bool {
        let characters = Array(value)
        guard (13...19).contains(characters.count) else { return false }
        var sum = 0
        for (offset, character) in characters.reversed().enumerated() {
            guard let digit = character.wholeNumberValue else { return false }
            if offset % 2 == 1 {
                let doubled = digit * 2
                sum += doubled > 9 ? doubled - 9 : doubled
            } else {
                sum += digit
            }
        }
        return sum % 10 == 0
    }
}

// MARK: - 入站流式边界驻留还原

/// SSE `delta` 可能在占位符中间劈开：尾部未闭合左界定符且未超过 `maxTokenLength` 字节时驻留，
/// 其余文本全量字典替换后立即吐出；`finish()` 或超长时原样冲刷，保证不吞字、不闪半截占位符。
public struct StreamingDePseudonymizer: Sendable {
    public static let maxTokenLength = 24

    private var map: PseudonymSessionMap
    private var holdbackBuffer = ""

    public init(map: PseudonymSessionMap = PseudonymSessionMap()) {
        self.map = map
    }

    public mutating func consume(_ delta: String) -> String {
        guard !delta.isEmpty else { return "" }
        holdbackBuffer += delta
        let split = splitHoldback(holdbackBuffer)
        holdbackBuffer = split.retained
        guard !split.emitted.isEmpty else { return "" }
        return map.restore(split.emitted)
    }

    public mutating func finish() -> String {
        guard !holdbackBuffer.isEmpty else { return "" }
        let pending = holdbackBuffer
        holdbackBuffer.removeAll(keepingCapacity: false)
        return map.restore(pending)
    }

    /// 屏锁 / 切会话 / 结束：同时清掉驻留半截占位符与还原映射表。
    public mutating func clearSensitiveState() {
        holdbackBuffer.removeAll(keepingCapacity: false)
        map = PseudonymSessionMap()
    }

    private func splitHoldback(_ buffer: String) -> (emitted: String, retained: String) {
        guard let openIndex = buffer.lastIndex(where: { $0 == "[" || $0 == "〖" }) else {
            return (buffer, "")
        }
        let closer: Character = buffer[openIndex] == "〖" ? "〗" : "]"
        let tail = buffer[openIndex...]
        if tail.dropFirst().contains(where: { $0 == closer }) {
            return (buffer, "")
        }
        guard tail.utf8.count < Self.maxTokenLength else {
            return (buffer, "")
        }
        return (String(buffer[..<openIndex]), String(tail))
    }
}
