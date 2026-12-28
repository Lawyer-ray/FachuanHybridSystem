import CoreFoundation
import Foundation

// MAC-04：零词库拼音首字母引擎（CFStringTransform，无第三方词典）。预构建 (fullPinyin, initials) 索引，
// 支持前缀/首字母/子序列打分；多音字用「词组覆写 + 单字备选读音」变体覆盖；热路径为 ASCII 字节循环（掩码 + Bloom 预筛），千条 < 2ms。

// MARK: - 公共模型

public struct PinyinMatchCandidate: Identifiable, Equatable, Sendable {
    public var id: String; public var title: String; public var subtitle: String; public var keywords: [String]
    public init(id: String, title: String, subtitle: String = "", keywords: [String] = []) {
        self.id = id; self.title = title; self.subtitle = subtitle; self.keywords = keywords
    }
}

/// 匹配档位（rawValue 越小越强；同分时强档位靠前）。
public enum PinyinMatchTier: Int, Comparable, Sendable {
    case exact = 0, prefix = 1, initials = 2, substring = 3, subsequence = 4
    public static func < (lhs: PinyinMatchTier, rhs: PinyinMatchTier) -> Bool { lhs.rawValue < rhs.rawValue }
}

public struct PinyinMatchResult: Identifiable, Equatable, Sendable {
    public let candidate: PinyinMatchCandidate; public let score: Int; public let tier: PinyinMatchTier
    public var id: String { candidate.id }
    public init(candidate: PinyinMatchCandidate, score: Int, tier: PinyinMatchTier) {
        self.candidate = candidate; self.score = score; self.tier = tier
    }
}

// MARK: - 多音字词表（高频姓氏 / 法律与日常词组）
private enum PinyinLexicon {
    struct PhraseRule: Sendable { let phrase: String; let syllables: [String] }
    /// 词组覆写：`词 音节 音节;...`；只作为变体追加，不覆盖默认读音，两种读法都可命中。
    private static let phraseTable = """
    重庆 chong qing;重新 chong xin;重审 chong shen;重申 chong shen;重整 chong zheng;重婚 chong hun;重启 chong qi;重建 chong jian;重组 chong zu;重构 chong gou;重修 chong xiu;重来 chong lai;重做 chong zuo;重叠 chong die;
    银行 yin hang;行长 hang zhang;行业 hang ye;分行 fen hang;支行 zhi hang;总行 zong hang;同行 tong hang;内行 nei hang;外行 wai hang;行家 hang jia;行号 hang hao;行规 hang gui;排行 pai hang;
    长城 chang cheng;长春 chang chun;长期 chang qi;长度 chang du;长征 chang zheng;董事长 dong shi zhang;院长 yuan zhang;庭长 ting zhang;市长 shi zhang;成长 cheng zhang;厦门 xia men;
    调解 tiao jie;调整 tiao zheng;调节 tiao jie;协调 xie tiao;调停 tiao ting;调岗 tiao gang;调查 diao cha;调取 diao qu;
    还款 huan kuan;归还 gui huan;偿还 chang huan;返还 fan huan;退还 tui huan;朝阳 chao yang;尉迟 yu chi;长孙 zhang sun
    """
    /// 单字备选读音：常见姓氏（曾/单/解/查/区/仇/朴/乐…）与法律高频多音字（重/行/长/调/还…）。
    private static let alternateTable = "重 chong;行 hang;长 chang;曾 zeng;单 shan;解 xie;查 zha;区 ou;仇 qiu;朴 piao;乐 yue;厦 xia;调 tiao;还 huan;翟 zhai;尉 yu;召 shao;折 she;柏 bo;薄 bo;茜 xi;秘 bi;盖 ge;缪 miao;车 ju;员 yun"
    /// 按首字分桶并按词组长度降序：每字只查同首字规则，避免 O(字数 × 全表)。
    static let phraseIndex: [Character: [PhraseRule]] = {
        var index: [Character: [PhraseRule]] = [:]
        for entry in phraseTable.split(separator: ";") {
            let parts = entry.split(whereSeparator: { $0.isWhitespace })
            guard parts.count >= 2, let first = parts[0].first else { continue }
            index[first, default: []].append(PhraseRule(phrase: String(parts[0]), syllables: parts.dropFirst().map(String.init)))
        }
        for key in index.keys { index[key]?.sort { $0.phrase.count > $1.phrase.count } }
        return index
    }()
    static let alternateReadings: [Character: [String]] = {
        var table: [Character: [String]] = [:]
        for entry in alternateTable.split(separator: ";") {
            let parts = entry.split(whereSeparator: { $0.isWhitespace })
            guard parts.count >= 2, let character = parts[0].first else { continue }
            table[character] = parts.dropFirst().map(String.init)
        }
        return table
    }()
}

// MARK: - 文本形式缓存（按字符串哈希去重）
struct PinyinVariant: Sendable {
    let full: [UInt8]; let initials: [UInt8]; let fullMask: UInt64; let initialsMask: UInt64
    init(full: [UInt8], initials: [UInt8]) {
        self.full = full; self.initials = initials
        self.fullMask = PinyinMatcher.symbolMask(full); self.initialsMask = PinyinMatcher.symbolMask(initials)
    }
}

/// 全局缓存：单字拼音与整串 `(full, initials)` 变体按源字符串去重（Dictionary 以 String 的 Hasher 为键）。
final class PinyinTextCache: @unchecked Sendable {
    static let shared = PinyinTextCache()
    static let maxVariants = 6
    private static let formCacheLimit = 8_192
    private let lock = NSLock()
    private var syllableCache: [Character: String] = [:]
    private var formsCache: [String: [PinyinVariant]] = [:]
    func forms(for text: String) -> [PinyinVariant] {
        lock.lock()
        if let cached = formsCache[text] { lock.unlock(); return cached }
        let built = buildForms(for: text)
        if formsCache.count >= Self.formCacheLimit { formsCache.removeAll(keepingCapacity: true) }
        formsCache[text] = built
        lock.unlock()
        return built
    }
    private struct Segment {
        var character: Character?; var full: String; var initial: String; var alternates: [String]
    }
    private func buildForms(for text: String) -> [PinyinVariant] {
        let base = segments(for: text, usePhraseOverrides: false)
        var variants: [(full: String, initials: String)] = []
        var seenFulls = Set<String>()
        func append(_ segments: [Segment]) {
            guard variants.count < Self.maxVariants else { return }
            var full = ""; var initials = ""
            for segment in segments { full += segment.full; initials += segment.initial }
            guard !full.isEmpty, seenFulls.insert(full).inserted else { return }
            variants.append((full, initials))
        }
        append(base)
        // 单字备选读音：每个多音字只替换自身（不做笛卡尔积，避免长标题组合爆炸）。
        for (index, segment) in base.enumerated() where segment.character != nil && !segment.alternates.isEmpty {
            for alternate in segment.alternates {
                guard variants.count < Self.maxVariants else { break }
                var mutated = base
                mutated[index].full = alternate
                mutated[index].initial = String(alternate.prefix(1))
                append(mutated)
            }
        }
        append(segments(for: text, usePhraseOverrides: true))
        return variants.map { PinyinVariant(full: Array($0.full.utf8), initials: Array($0.initials.utf8)) }
    }
    private func segments(for text: String, usePhraseOverrides: Bool) -> [Segment] {
        let characters = Array(text)
        var result: [Segment] = []
        var latinRun = ""
        func flushLatinRun() {
            guard !latinRun.isEmpty else { return }
            let lower = latinRun.lowercased()
            result.append(Segment(character: nil, full: lower, initial: String(lower.prefix(1)), alternates: []))
            latinRun = ""
        }
        var cursor = 0
        while cursor < characters.count {
            let character = characters[cursor]
            if usePhraseOverrides, let rules = PinyinLexicon.phraseIndex[character] {
                var matched: PinyinLexicon.PhraseRule?
                for rule in rules where Self.matchesPhrase(rule.phrase, in: characters, at: cursor) { matched = rule; break }
                if let matched {
                    flushLatinRun()
                    for syllable in matched.syllables {
                        result.append(Segment(character: nil, full: syllable, initial: String(syllable.prefix(1)), alternates: []))
                    }
                    cursor += matched.phrase.count; continue
                }
            }
            if Self.isHan(character) {
                flushLatinRun()
                let syllable = syllableLocked(for: character)
                if !syllable.isEmpty {
                    result.append(Segment(
                        character: character, full: syllable, initial: String(syllable.prefix(1)),
                        alternates: usePhraseOverrides ? [] : (PinyinLexicon.alternateReadings[character] ?? [])
                    ))
                }
            } else if character.isASCII && (character.isLetter || character.isNumber) {
                latinRun.append(character)
            } else { flushLatinRun() }
            cursor += 1
        }
        flushLatinRun()
        return result
    }
    private func syllableLocked(for character: Character) -> String {
        if let cached = syllableCache[character] { return cached }
        let mutable = NSMutableString(string: String(character))
        CFStringTransform(mutable, nil, kCFStringTransformToLatin, false)
        CFStringTransform(mutable, nil, kCFStringTransformStripCombiningMarks, false)
        let bytes = (mutable as String).lowercased().unicodeScalars.compactMap { scalar -> UInt8? in
            (scalar.value >= 97 && scalar.value <= 122) ? UInt8(scalar.value) : nil
        }
        let syllable = String(bytes: bytes, encoding: .utf8) ?? ""
        syllableCache[character] = syllable
        return syllable
    }
    private static func matchesPhrase(_ phrase: String, in characters: [Character], at start: Int) -> Bool {
        let phraseChars = Array(phrase)
        guard start + phraseChars.count <= characters.count else { return false }
        for offset in 0..<phraseChars.count where characters[start + offset] != phraseChars[offset] { return false }
        return true
    }
    static func isHan(_ character: Character) -> Bool {
        for scalar in character.unicodeScalars where (0x3400...0x4DBF).contains(scalar.value)
            || (0x4E00...0x9FFF).contains(scalar.value) || (0xF900...0xFAFF).contains(scalar.value) { return true }
        return false
    }
}

// MARK: - 索引结构

/// 不可变索引条目；用 `final class` 让千条遍历只做一次引用计数，而非拷贝含多个数组的 struct。
private final class PinyinIndexEntry: Sendable {
    let order: Int; let candidate: PinyinMatchCandidate; let titleText: String
    /// 关键词 + 副标题的小写原文（中文查询直接匹配）。
    let secondaryTexts: [String]; let titleVariants: [PinyinVariant]
    /// 关键词 + 副标题的全部 full/initials 变体，段间用 0x00 分隔（连续匹配一次扫完）。
    let secondaryBlob: [UInt8]; let blobMask: UInt64
    /// 次级 blob 内相邻字节对的 128 位 Bloom 签名：没命中即可跳过连续扫描。
    let blobBloomLow: UInt64; let blobBloomHigh: UInt64
    init(order: Int, candidate: PinyinMatchCandidate, titleText: String, secondaryTexts: [String], titleVariants: [PinyinVariant], secondaryBlob: [UInt8]) {
        self.order = order; self.candidate = candidate; self.titleText = titleText
        self.secondaryTexts = secondaryTexts; self.titleVariants = titleVariants; self.secondaryBlob = secondaryBlob
        self.blobMask = PinyinMatcher.symbolMask(secondaryBlob)
        let bloom = PinyinMatcher.bigramBloom(secondaryBlob)
        self.blobBloomLow = bloom.low; self.blobBloomHigh = bloom.high
    }
}

// MARK: - 匹配器

public struct PinyinMatcher: Sendable {
    /// 查询长度上限（按 Character 截断）：超长粘贴直接截断，避免匹配退化为无界扫描。
    public static let maxQueryLength = 64
    /// 关键词/副标题权重 80%：次级最高 900 × 80% = 720；标题已有 > 720 的连续/前缀匹配时直接跳扫次级。
    private static let secondaryWeight = 80
    private static let skipSecondaryThreshold = 720
    private static let tierMaxRaw = PinyinMatchTier.subsequence.rawValue // 4
    /// 小 limit 用无闭包的 Top-K 插入（避免 `sort` 比较闭包在 Debug 下的调用开销）；大 limit 回退全量排序。
    private static let topKInsertionLimit = 64
    private let entries: [PinyinIndexEntry]
    public init(index candidates: [PinyinMatchCandidate]) { self.init(index: candidates, cache: .shared) }
    init(index candidates: [PinyinMatchCandidate], cache: PinyinTextCache) {
        var entries: [PinyinIndexEntry] = []
        entries.reserveCapacity(candidates.count)
        for candidate in candidates {
            let titleTrimmed = candidate.title.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !titleTrimmed.isEmpty else { continue }
            let titleVariants = cache.forms(for: titleTrimmed)
            guard !titleVariants.isEmpty else { continue }
            var secondaryTexts: [String] = []
            var blob: [UInt8] = []
            for keyword in candidate.keywords { Self.appendSecondary(keyword, texts: &secondaryTexts, blob: &blob, cache: cache) }
            Self.appendSecondary(candidate.subtitle, texts: &secondaryTexts, blob: &blob, cache: cache)
            entries.append(PinyinIndexEntry(
                order: entries.count, candidate: candidate, titleText: titleTrimmed.lowercased(),
                secondaryTexts: secondaryTexts, titleVariants: titleVariants, secondaryBlob: blob
            ))
        }
        self.entries = entries
    }
    private static func appendSecondary(_ source: String, texts: inout [String], blob: inout [UInt8], cache: PinyinTextCache) {
        let trimmed = source.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        texts.append(trimmed.lowercased())
        for variant in cache.forms(for: trimmed) {
            blob.append(contentsOf: variant.full); blob.append(0)
            blob.append(contentsOf: variant.initials); blob.append(0)
        }
    }
    /// 搜索候选；空 query 返回空，`limit <= 0` 返回空；同分按索引原序稳定排列。
    public func search(_ query: String, limit: Int = 12) -> [PinyinMatchResult] {
        guard limit > 0 else { return [] }
        let normalized = Self.normalizedQuery(query)
        guard !normalized.isEmpty else { return [] }
        var tokens: [QueryToken] = []
        for raw in normalized.split(whereSeparator: { $0.isWhitespace }) {
            let token = Self.preparedToken(String(raw))
            if !token.bytes.isEmpty { tokens.append(token) }
        }
        guard !tokens.isEmpty else { return [] }
        var top: [RankedHit] = []
        if limit > Self.topKInsertionLimit {
            for entry in entries {
                guard let packed = Self.score(entry: entry, tokens: tokens) else { continue }
                top.append(RankedHit(order: entry.order, packed: packed))
            }
            top.sort { lhs, rhs in lhs.packed != rhs.packed ? lhs.packed > rhs.packed : lhs.order < rhs.order }
        } else {
            top.reserveCapacity(limit)
            for entry in entries {
                guard let packed = Self.score(entry: entry, tokens: tokens) else { continue }
                Self.insertTop(RankedHit(order: entry.order, packed: packed), into: &top, limit: limit)
            }
        }
        return top.prefix(limit).map { hit in
            PinyinMatchResult(candidate: entries[hit.order].candidate, score: hit.packed >> 3,
                              tier: PinyinMatchTier(rawValue: Self.tierMaxRaw - (hit.packed & 7)) ?? .subsequence)
        }
    }
    private static func insertTop(_ hit: RankedHit, into top: inout [RankedHit], limit: Int) {
        let count = top.count
        if count >= limit {
            let worst = top[count - 1]
            guard hit.packed > worst.packed || (hit.packed == worst.packed && hit.order < worst.order) else { return }
        }
        var position = min(count, limit - 1)
        while position > 0 {
            let previous = top[position - 1]
            if hit.packed > previous.packed || (hit.packed == previous.packed && hit.order < previous.order) {
                position -= 1
            } else { break }
        }
        top.insert(hit, at: position)
        if top.count > limit { top.removeLast() }
    }

    // MARK: 查询预处理与预筛
    private struct QueryToken {
        let text: String; let bytes: [UInt8]; let mask: UInt64
        let bloomLow: UInt64; let bloomHigh: UInt64; let hasBigrams: Bool; let isASCIIPath: Bool
    }
    private struct RankedHit { let order: Int; let packed: Int }
    static func normalizedQuery(_ query: String) -> String {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !trimmed.isEmpty else { return "" }
        return trimmed.count <= maxQueryLength ? trimmed : String(trimmed.prefix(maxQueryLength))
    }
    private static func preparedToken(_ raw: String) -> QueryToken {
        let lower = raw.lowercased()
        var allASCIIAlnum = !lower.isEmpty
        for scalar in lower.unicodeScalars {
            let value = scalar.value
            if !((value >= 97 && value <= 122) || (value >= 48 && value <= 57)) { allASCIIAlnum = false; break }
        }
        let bytes = Array(lower.utf8)
        let bloom = bigramBloom(bytes)
        return QueryToken(
            text: lower, bytes: bytes, mask: symbolMask(bytes), bloomLow: bloom.low, bloomHigh: bloom.high,
            hasBigrams: bytes.count >= 2, isASCIIPath: allASCIIAlnum
        )
    }
    /// 36 位字符掩码：a-z → 0...25，0-9 → 26...35（仅 ASCII）。
    static func symbolMask(_ bytes: [UInt8]) -> UInt64 {
        var mask: UInt64 = 0
        for byte in bytes {
            if byte >= 97 && byte <= 122 { mask |= UInt64(1) << UInt64(byte - 97) }
            else if byte >= 48 && byte <= 57 { mask |= UInt64(1) << UInt64(26 + byte - 48) }
        }
        return mask
    }
    /// 相邻字节对（不跨 0x00 分隔符）的 128 位 Bloom 签名。连续命中必然命中全部查询二元组。
    static func bigramBloom(_ bytes: [UInt8]) -> (low: UInt64, high: UInt64) {
        var low: UInt64 = 0; var high: UInt64 = 0
        let count = bytes.count
        guard count >= 2 else { return (low, high) }
        var index = 0
        while index + 1 < count {
            let first = bytes[index]; let second = bytes[index + 1]
            if first != 0 && second != 0 {
                let slot = (Int(first) &* 131 &+ Int(second)) & 127
                if slot < 64 { low |= UInt64(1) << UInt64(slot) } else { high |= UInt64(1) << UInt64(slot - 64) }
            }
            index += 1
        }
        return (low, high)
    }

    // MARK: 聚合打分
    /// 打包格式：`(score << 3) | (4 - tier.rawValue)`；更大者更优（同分时强档位低 3 位更大）。
    private static func score(entry: PinyinIndexEntry, tokens: [QueryToken]) -> Int? {
        var totalScore = 0; var worstTierRaw = 0
        for token in tokens {
            let packed = bestMatch(token: token, entry: entry)
            guard packed > 0 else { return nil }
            totalScore += packed >> 3
            let tierRaw = tierMaxRaw - (packed & 7)
            if tierRaw > worstTierRaw { worstTierRaw = tierRaw }
        }
        return ((totalScore / tokens.count) << 3) | (tierMaxRaw - worstTierRaw)
    }
    private static func bestMatch(token: QueryToken, entry: PinyinIndexEntry) -> Int {
        if token.isASCIIPath {
            var best = matchTitleVariants(token: token, variants: entry.titleVariants)
            if (best >> 3) <= skipSecondaryThreshold, !entry.secondaryBlob.isEmpty,
               (entry.blobMask & token.mask) == token.mask,
               !token.hasBigrams || bloomMatches(entry: entry, token: token) {
                let secondary = applyWeight(matchSecondaryBlob(token.bytes, blob: entry.secondaryBlob), weight: secondaryWeight)
                if secondary > best { best = secondary }
            }
            return best
        }
        var best = matchText(token.text, text: entry.titleText)
        if (best >> 3) <= skipSecondaryThreshold {
            for text in entry.secondaryTexts {
                let secondary = applyWeight(matchText(token.text, text: text), weight: secondaryWeight)
                if secondary > best { best = secondary }
            }
        }
        return best
    }
    private static func bloomMatches(entry: PinyinIndexEntry, token: QueryToken) -> Bool {
        (entry.blobBloomLow & token.bloomLow) == token.bloomLow && (entry.blobBloomHigh & token.bloomHigh) == token.bloomHigh
    }
    private static func applyWeight(_ packed: Int, weight: Int) -> Int {
        guard packed > 0 else { return 0 }
        return (max(1, (packed >> 3) * weight / 100) << 3) | (packed & 7)
    }

    // MARK: 热路径（ASCII 字节，无闭包/嵌套函数）
    private static func matchTitleVariants(token: QueryToken, variants: [PinyinVariant]) -> Int {
        var best = 0
        let tokenMask = token.mask; let tokenBytes = token.bytes
        for variant in variants {
            var variantBest = 0
            if (variant.initialsMask & tokenMask) == tokenMask {
                variantBest = matchVariant(tokenBytes, variant.initials, isInitials: true, prefixOnly: false)
            }
            if (variant.fullMask & tokenMask) == tokenMask {
                // 首字母已拿到 > 760（前缀/靠前首字母）：全拼只有 exact/prefix 能反超，跳过长串扫描。
                let packed = matchVariant(tokenBytes, variant.full, isInitials: false, prefixOnly: (variantBest >> 3) > 760)
                if packed > variantBest { variantBest = packed }
            }
            if variantBest > best { best = variantBest }
        }
        return best
    }
    private static func matchVariant(_ token: [UInt8], _ haystack: [UInt8], isInitials: Bool, prefixOnly: Bool) -> Int {
        let needleCount = token.count; let haystackCount = haystack.count
        guard needleCount > 0, needleCount <= haystackCount else { return 0 }
        if haystackCount == needleCount {
            return equalsBytes(haystack, token) ? (((isInitials ? 980 : 1000) << 3) | 4) : 0
        }
        if startsWithBytes(haystack, token) {
            let diff = haystackCount - needleCount
            return ((900 - (diff < 60 ? diff : 60)) << 3) | 3
        }
        if prefixOnly { return 0 }
        if let index = firstIndexBytes(token, in: haystack) {
            if isInitials { let penalty = index * 4; return ((820 - (penalty < 120 ? penalty : 120)) << 3) | 2 }
            let penalty = index * 3
            return ((760 - (penalty < 100 ? penalty : 100)) << 3) | 1
        }
        guard let score = subsequenceScoreBytes(token, in: haystack, isInitials: isInitials) else { return 0 }
        return score << 3
    }
    /// 次级字段（关键词 / 副标题）只做连续匹配（标题负责子序列）；blob 用 0x00 分隔变体，Bloom 命中才扫描。
    private static func matchSecondaryBlob(_ token: [UInt8], blob: [UInt8]) -> Int {
        guard !token.isEmpty, token.count <= blob.count else { return 0 }
        guard let index = firstIndexBytes(token, in: blob) else { return 0 }
        if index == 0 { return (900 << 3) | 3 }
        let penalty = index * 3
        return ((760 - (penalty < 100 ? penalty : 100)) << 3) | 1
    }
    private static func matchText(_ token: String, text: String) -> Int {
        guard !token.isEmpty else { return 0 }
        if text == token { return (1000 << 3) | 4 }
        if text.hasPrefix(token) {
            let diff = text.count - token.count
            return ((900 - (diff < 60 ? diff : 60)) << 3) | 3
        }
        if let range = text.range(of: token) {
            let penalty = text.distance(from: text.startIndex, to: range.lowerBound) * 3
            return ((780 - (penalty < 100 ? penalty : 100)) << 3) | 1
        }
        return 0
    }
    private static func equalsBytes(_ lhs: [UInt8], _ rhs: [UInt8]) -> Bool {
        guard lhs.count == rhs.count else { return false }
        var index = 0
        while index < lhs.count { if lhs[index] != rhs[index] { return false }; index += 1 }
        return true
    }
    private static func startsWithBytes(_ haystack: [UInt8], _ needle: [UInt8]) -> Bool {
        guard !needle.isEmpty, needle.count <= haystack.count else { return false }
        var index = 0
        while index < needle.count { if haystack[index] != needle[index] { return false }; index += 1 }
        return true
    }
    private static func firstIndexBytes(_ needle: [UInt8], in haystack: [UInt8]) -> Int? {
        let needleCount = needle.count; let haystackCount = haystack.count
        guard needleCount > 0, needleCount <= haystackCount else { return nil }
        let last = haystackCount - needleCount
        let firstByte = needle[0]
        var index = 0
        while index <= last {
            if haystack[index] == firstByte {
                var offset = 1
                while offset < needleCount && haystack[index + offset] == needle[offset] { offset += 1 }
                if offset == needleCount { return index }
            }
            index += 1
        }
        return nil
    }
    private static func subsequenceScoreBytes(_ needle: [UInt8], in haystack: [UInt8], isInitials: Bool) -> Int? {
        let needleCount = needle.count; let haystackCount = haystack.count
        guard needleCount > 0, needleCount <= haystackCount else { return nil }
        var matched = 0; var first = -1; var last = -1; var index = 0
        while index < haystackCount {
            if haystack[index] == needle[matched] {
                if first < 0 { first = index }
                last = index
                matched += 1
                if matched == needleCount { break }
            }
            index += 1
        }
        guard matched == needleCount else { return nil }
        let gaps = (last - first + 1) - needleCount
        let firstPenalty = min(first * (isInitials ? 3 : 2), 80)
        let gapPenalty = min(gaps * (isInitials ? 8 : 6), 200)
        let score = (isInitials ? 640 : 580) - firstPenalty - gapPenalty
        return score > 1 ? score : 1
    }
}
