// 交互式 LPR 分段利息验算卡片（MAC-08）：对齐 backend/apps/finance/api/lpr_api.py 的
// `POST /api/v1/lpr/calculate` 字段契约（year_days/date_inclusion/principal_changes）。
// 在线走注入的服务端闭包；离线回退本机缓存 rates + `LPREngine` 纯函数镜像算子，并导出明细附表 .xlsx。
import Foundation
import Observation
import SwiftUI
import FachuanKit

// MARK: - 后端字段契约（snake_case 与 lpr_api.py 逐字段一致）
public enum LPRRateMode: String, Codable, Equatable, Sendable { case lpr, custom }
public enum LPRCustomRateUnit: String, Codable, Equatable, Sendable { case percent, permille, permyriad }
public enum LPRRateType: String, Codable, Equatable, Hashable, Sendable, CaseIterable {
    case oneYear = "1y", fiveYear = "5y"
    public var title: String { self == .oneYear ? "1年期" : "5年期以上" }
}
public enum LPRYearDays: Int, Codable, Equatable, Hashable, Sendable, CaseIterable {
    case days360 = 360, days365 = 365, actual = 0
    public var title: String { self == .days360 ? "360 天" : self == .days365 ? "365 天" : "实际天数（闰年 366）" }
}
public enum LPRDateInclusion: String, Codable, Equatable, Hashable, Sendable, CaseIterable {
    case both, startOnly = "start_only", endOnly = "end_only", neither
    public var title: String {
        switch self {
        case .both: return "算头算尾"
        case .startOnly: return "仅算起始日"
        case .endOnly: return "仅算截止日"
        case .neither: return "起止日均不计"
        }
    }
}
public struct LPRPrincipalChange: Codable, Equatable, Sendable {
    public var startDate: String; public var endDate: String; public var principal: String
    enum CodingKeys: String, CodingKey { case startDate = "start_date", endDate = "end_date", principal }
    public init(startDate: String, endDate: String, principal: String) { self.startDate = startDate; self.endDate = endDate; self.principal = principal }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        startDate = LPRDecimalCoding.flexibleString(c, .startDate) ?? ""
        endDate = LPRDecimalCoding.flexibleString(c, .endDate) ?? ""
        principal = LPRDecimalCoding.flexibleString(c, .principal) ?? ""
    }
}
public struct LPRCalculateRequest: Codable, Equatable, Sendable {
    public var startDate: String?; public var endDate: String?; public var principal: String?
    public var rateMode: LPRRateMode; public var rateType: LPRRateType; public var multiplier: String
    public var customRateUnit: LPRCustomRateUnit; public var customRateValue: String?
    public var yearDays: Int; public var dateInclusion: LPRDateInclusion
    public var principalChanges: [LPRPrincipalChange]?
    enum CodingKeys: String, CodingKey {
        case startDate = "start_date", endDate = "end_date", principal, rateMode = "rate_mode", rateType = "rate_type"
        case multiplier, customRateUnit = "custom_rate_unit", customRateValue = "custom_rate_value"
        case yearDays = "year_days", dateInclusion = "date_inclusion", principalChanges = "principal_changes"
    }
    public init(startDate: String? = nil, endDate: String? = nil, principal: String? = nil, rateMode: LPRRateMode = .lpr,
                rateType: LPRRateType = .oneYear, multiplier: String = "1", customRateUnit: LPRCustomRateUnit = .percent,
                customRateValue: String? = nil, yearDays: Int = 360, dateInclusion: LPRDateInclusion = .both,
                principalChanges: [LPRPrincipalChange]? = nil) {
        self.startDate = startDate; self.endDate = endDate; self.principal = principal; self.rateMode = rateMode
        self.rateType = rateType; self.multiplier = multiplier; self.customRateUnit = customRateUnit
        self.customRateValue = customRateValue; self.yearDays = yearDays; self.dateInclusion = dateInclusion; self.principalChanges = principalChanges
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        startDate = LPRDecimalCoding.flexibleString(c, .startDate); endDate = LPRDecimalCoding.flexibleString(c, .endDate); principal = LPRDecimalCoding.flexibleString(c, .principal)
        rateMode = try c.decodeIfPresent(LPRRateMode.self, forKey: .rateMode) ?? .lpr; rateType = try c.decodeIfPresent(LPRRateType.self, forKey: .rateType) ?? .oneYear
        multiplier = LPRDecimalCoding.flexibleString(c, .multiplier) ?? "1"; customRateUnit = try c.decodeIfPresent(LPRCustomRateUnit.self, forKey: .customRateUnit) ?? .percent; customRateValue = LPRDecimalCoding.flexibleString(c, .customRateValue)
        yearDays = try c.decodeIfPresent(Int.self, forKey: .yearDays) ?? 360; dateInclusion = try c.decodeIfPresent(LPRDateInclusion.self, forKey: .dateInclusion) ?? .both; principalChanges = try c.decodeIfPresent([LPRPrincipalChange].self, forKey: .principalChanges)
    }
}
public struct LPRCalculationPeriod: Codable, Equatable, Sendable {
    public var startDate: String; public var endDate: String; public var principal: Decimal; public var rate: Decimal
    public var rateUnit: String?; public var days: Int; public var yearDays: Int; public var interest: Decimal
    enum CodingKeys: String, CodingKey { case startDate = "start_date", endDate = "end_date", principal, rate; case rateUnit = "rate_unit", days, yearDays = "year_days", interest }
    public init(startDate: String, endDate: String, principal: Decimal, rate: Decimal, rateUnit: String? = nil,
                days: Int, yearDays: Int, interest: Decimal) {
        self.startDate = startDate; self.endDate = endDate; self.principal = principal; self.rate = rate; self.rateUnit = rateUnit; self.days = days; self.yearDays = yearDays; self.interest = interest
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        startDate = try c.decode(String.self, forKey: .startDate); endDate = try c.decode(String.self, forKey: .endDate)
        principal = try LPRDecimalCoding.decode(c, .principal); rate = try LPRDecimalCoding.decode(c, .rate); rateUnit = try c.decodeIfPresent(String.self, forKey: .rateUnit)
        days = try c.decode(Int.self, forKey: .days); yearDays = try c.decode(Int.self, forKey: .yearDays); interest = try LPRDecimalCoding.decode(c, .interest)
    }
}
public struct LPRCalculateResponse: Codable, Equatable, Sendable {
    public var success: Bool; public var totalInterest: Decimal?; public var totalPrincipal: Decimal?
    public var totalDays: Int?; public var startDate: String?; public var endDate: String?
    public var periods: [LPRCalculationPeriod]?; public var message: String?; public var code: String?; public var syncInfo: String?
    enum CodingKeys: String, CodingKey { case success, totalInterest = "total_interest", totalPrincipal = "total_principal", totalDays = "total_days"; case startDate = "start_date", endDate = "end_date", periods, message, code, syncInfo = "sync_info" }
    public init(success: Bool, totalInterest: Decimal? = nil, totalPrincipal: Decimal? = nil, totalDays: Int? = nil,
                startDate: String? = nil, endDate: String? = nil, periods: [LPRCalculationPeriod]? = nil,
                message: String? = nil, code: String? = nil, syncInfo: String? = nil) {
        self.success = success; self.totalInterest = totalInterest; self.totalPrincipal = totalPrincipal; self.totalDays = totalDays
        self.startDate = startDate; self.endDate = endDate; self.periods = periods; self.message = message; self.code = code; self.syncInfo = syncInfo
    }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        success = try c.decodeIfPresent(Bool.self, forKey: .success) ?? false
        totalInterest = LPRDecimalCoding.decodeOptional(c, .totalInterest); totalPrincipal = LPRDecimalCoding.decodeOptional(c, .totalPrincipal); totalDays = try c.decodeIfPresent(Int.self, forKey: .totalDays)
        startDate = try c.decodeIfPresent(String.self, forKey: .startDate); endDate = try c.decodeIfPresent(String.self, forKey: .endDate); periods = try c.decodeIfPresent([LPRCalculationPeriod].self, forKey: .periods)
        message = try c.decodeIfPresent(String.self, forKey: .message); code = try c.decodeIfPresent(String.self, forKey: .code); syncInfo = try c.decodeIfPresent(String.self, forKey: .syncInfo)
    }
}
public struct LPRRatePoint: Codable, Equatable, Sendable {
    public var effectiveDate: String; public var rate1y: Decimal; public var rate5y: Decimal
    enum CodingKeys: String, CodingKey { case effectiveDate = "effective_date", rate1y = "rate_1y", rate5y = "rate_5y" }
    public init(effectiveDate: String, rate1y: Decimal, rate5y: Decimal) { self.effectiveDate = effectiveDate; self.rate1y = rate1y; self.rate5y = rate5y }
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        effectiveDate = try c.decode(String.self, forKey: .effectiveDate); rate1y = try LPRDecimalCoding.decode(c, .rate1y); rate5y = try LPRDecimalCoding.decode(c, .rate5y)
    }
    /// 解析 `GET /api/v1/lpr/rates` 的 `{items:[...], total}` 响应。
    public static func decodeList(from data: Data) -> [LPRRatePoint]? {
        struct Payload: Decodable { let items: [LPRRatePoint] }
        return (try? JSONDecoder().decode(Payload.self, from: data))?.items
    }
}
enum LPRDecimalCoding {
    static func decode<K: CodingKey>(_ c: KeyedDecodingContainer<K>, _ key: K) throws -> Decimal {
        if let text = try? c.decode(String.self, forKey: key), let value = Decimal(string: text) { return value }
        if let n = try? c.decode(Double.self, forKey: key) { return Decimal(string: String(n)) ?? Decimal(n) }
        throw DecodingError.dataCorruptedError(forKey: key, in: c, debugDescription: "无法解析数值字段")
    }
    static func decodeOptional<K: CodingKey>(_ c: KeyedDecodingContainer<K>, _ key: K) -> Decimal? {
        if let text = try? c.decode(String.self, forKey: key), let value = Decimal(string: text) { return value }
        if let n = try? c.decode(Double.self, forKey: key) { return Decimal(string: String(n)) ?? Decimal(n) }
        return nil
    }
    static func flexibleString<K: CodingKey>(_ c: KeyedDecodingContainer<K>, _ key: K) -> String? {
        if let text = try? c.decodeIfPresent(String.self, forKey: key) { return text }
        if let value = try? c.decodeIfPresent(Int.self, forKey: key) { return String(value) }
        if let value = try? c.decodeIfPresent(Double.self, forKey: key) { return String(value) }
        return nil
    }
}

// MARK: - 纯值分段计息镜像算子（与后端 InterestCalculator 全口径对齐）
public enum LPREngine {
    /// 离线回退时必须显著展示的提示。
    public static let offlineNotice = "离线本地预估，联网后以服务端复核为准"
    public struct CivilDate: Equatable, Comparable, Hashable, Sendable {
        public let year: Int; public let month: Int; public let day: Int
        public init?(iso: String) {
            let parts = iso.trimmingCharacters(in: .whitespacesAndNewlines).split(whereSeparator: { $0 == "-" || $0 == "/" })
            guard parts.count == 3, let y = Int(parts[0]), let m = Int(parts[1]), let d = Int(parts[2]),
                  (1...12).contains(m), d >= 1, d <= Self.daysInMonth(year: y, month: m) else { return nil }
            year = y; month = m; day = d
        }
        public init(dayNumber: Int) {
            let z = dayNumber + 719_468
            let era = (z >= 0 ? z : z - 146_096) / 146_097
            let doe = z - era * 146_097
            let yoe = (doe - doe / 1460 + doe / 36524 - doe / 146_096) / 365
            let y = yoe + era * 400
            let doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
            let mp = (5 * doy + 2) / 153
            let d = doy - (153 * mp + 2) / 5 + 1
            let m = mp < 10 ? mp + 3 : mp - 9
            self.year = m <= 2 ? y + 1 : y; self.month = m; self.day = d
        }
        public var iso: String { "\(year)-\(month < 10 ? "0\(month)" : "\(month)")-\(day < 10 ? "0\(day)" : "\(day)")" }
        public var isLeapYear: Bool { Self.leap(year) }
        public var dayNumber: Int {
            let y = month <= 2 ? year - 1 : year; let era = (y >= 0 ? y : y - 399) / 400; let yoe = y - era * 400
            let mp = month > 2 ? month - 3 : month + 9; let doy = (153 * mp + 2) / 5 + day - 1
            return era * 146_097 + yoe * 365 + yoe / 4 - yoe / 100 + doy - 719_468
        }
        public func adding(days: Int) -> CivilDate { CivilDate(dayNumber: dayNumber + days) }
        public static func < (lhs: CivilDate, rhs: CivilDate) -> Bool { lhs.dayNumber < rhs.dayNumber }
        private static func leap(_ y: Int) -> Bool { (y % 4 == 0 && y % 100 != 0) || y % 400 == 0 }
        private static func daysInMonth(year: Int, month: Int) -> Int {
            if [1, 3, 5, 7, 8, 10, 12].contains(month) { return 31 }
            return [4, 6, 9, 11].contains(month) ? 30 : (leap(year) ? 29 : 28)
        }
    }
    private struct PrincipalRange { let start: CivilDate; let end: CivilDate; let principal: Decimal }
    private struct RateSegment { let start: CivilDate; let end: CivilDate; let rate1y: Decimal; let rate5y: Decimal }
    /// 与后端一致的 Decimal 四舍五入到分（Python `Decimal.quantize(.01)` 默认 ROUND_HALF_EVEN）。
    public static func round2(_ value: Decimal) -> Decimal {
        var input = value; var result = Decimal(); NSDecimalRound(&result, &input, 2, .bankers); return result
    }
    public static func parseDecimalText(_ raw: String) -> Decimal? {
        var text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        for token in ["¥", "￥", ",", "，", " ", "\u{00A0}", "元"] { text = text.replacingOccurrences(of: token, with: "") }
        guard !text.isEmpty, let value = Decimal(string: text), !value.isNaN else { return nil }; return value
    }
    /// 本地镜像：固定本金 / `principal_changes` 变动本金；分段利息逐段四舍五入到分后求和。
    public static func calculate(request: LPRCalculateRequest, rates: [LPRRatePoint]) -> LPRCalculateResponse {
        guard request.rateMode == .lpr else { return failure("离线本地预估仅支持 LPR 利率模式", code: "CUSTOM_RATE_UNSUPPORTED") }
        guard [0, 360, 365].contains(request.yearDays) else { return failure("年基准天数仅支持 360/365/0", code: "INVALID_YEAR_DAYS") }
        guard let multiplier = parseDecimalText(request.multiplier), multiplier > 0 else { return failure("利率倍数不合法", code: "INVALID_MULTIPLIER") }
        let rangesResult = principalRanges(request)
        if let error = rangesResult.error { return failure(error.message, code: error.code) }
        let ranges = rangesResult.ranges
        let adjusted = applyDateInclusion(start: ranges[0].start, end: ranges[ranges.count - 1].end, mode: request.dateInclusion)
        let periodsInput = ranges.enumerated().map { index, range in
            PrincipalRange(start: index == 0 ? adjusted.0 : range.start,
                           end: index == ranges.count - 1 ? adjusted.1 : range.end, principal: range.principal)
        }
        let sortedRates = rates.compactMap { point -> (date: CivilDate, rate1y: Decimal, rate5y: Decimal)? in
            guard let date = CivilDate(iso: point.effectiveDate) else { return nil }; return (date, point.rate1y, point.rate5y)
        }.sorted { $0.date < $1.date }
        guard let earliest = sortedRates.first else { return failure("本机缺少 LPR 利率缓存，联网后重试", code: "LPR_RATE_NOT_FOUND") }
        let calcStart = periodsInput[0].start; let calcEnd = periodsInput[periodsInput.count - 1].end
        if calcStart < earliest.date {
            return failure("\(calcStart.iso) 至 \(calcEnd.iso) 期间缺少 LPR 利率数据（本机缓存最早一条为 \(earliest.date.iso)）", code: "LPR_RATE_NOT_FOUND")
        }
        let relevant = sortedRates.filter { $0.date <= calcEnd }
        var segments: [RateSegment] = []
        for (index, rate) in relevant.enumerated() {
            let segStart = max(rate.date, calcStart)
            let segEnd = index + 1 < relevant.count ? min(relevant[index + 1].date.adding(days: -1), calcEnd) : calcEnd
            if segStart <= segEnd { segments.append(RateSegment(start: segStart, end: segEnd, rate1y: rate.rate1y, rate5y: rate.rate5y)) }
        }
        guard !segments.isEmpty else { return failure("缺少覆盖计息区间的 LPR 利率数据", code: "LPR_RATE_NOT_FOUND") }
        var periods: [LPRCalculationPeriod] = []; var totalInterest: Decimal = 0; var totalDays = 0
        for range in periodsInput {
            for segment in segments {
                let segStart = max(range.start, segment.start); let segEnd = min(range.end, segment.end)
                guard segStart <= segEnd else { continue }
                let baseRate = request.rateType == .oneYear ? segment.rate1y : segment.rate5y; let rate = baseRate * multiplier
                let yearDays = request.yearDays == 0 ? (segStart.isLeapYear ? 366 : 365) : request.yearDays
                let days = segEnd.dayNumber - segStart.dayNumber + 1
                let interest = round2(range.principal * (rate / Decimal(100)) * Decimal(days) / Decimal(yearDays))
                periods.append(LPRCalculationPeriod(startDate: segStart.iso, endDate: segEnd.iso, principal: range.principal,
                                                    rate: rate, rateUnit: nil, days: days, yearDays: yearDays, interest: interest))
                totalInterest += interest; totalDays += days
            }
        }
        guard !periods.isEmpty else { return failure("无法计算利息，请检查日期范围和利率数据", code: "CALCULATION_FAILED") }
        let weighted = periods.reduce(Decimal(0)) { $0 + $1.principal * Decimal($1.days) }
        let totalPrincipal = totalDays > 0 ? round2(weighted / Decimal(totalDays)) : Decimal(0)
        return LPRCalculateResponse(success: true, totalInterest: round2(totalInterest), totalPrincipal: totalPrincipal,
                                    totalDays: totalDays, startDate: periods[0].startDate,
                                    endDate: periods[periods.count - 1].endDate, periods: periods)
    }
    static func applyDateInclusion(start: CivilDate, end: CivilDate, mode: LPRDateInclusion) -> (CivilDate, CivilDate) {
        var calcStart = start; var calcEnd = end
        switch mode {
        case .neither: calcStart = start.adding(days: 1); calcEnd = end.adding(days: -1)
        case .startOnly: calcEnd = end.adding(days: -1)
        case .endOnly: calcStart = start.adding(days: 1)
        case .both: break
        }
        if calcStart > calcEnd { calcEnd = calcStart }; return (calcStart, calcEnd)
    }
    private static func principalRanges(_ request: LPRCalculateRequest) -> (ranges: [PrincipalRange], error: (message: String, code: String)?) {
        if let changes = request.principalChanges, !changes.isEmpty {
            var ranges: [PrincipalRange] = []
            for (index, change) in changes.enumerated() {
                guard let start = CivilDate(iso: change.startDate), let end = CivilDate(iso: change.endDate) else {
                    return ([], ("第\(index + 1)段本金日期格式应为 yyyy-MM-dd", "INVALID_DATE_FORMAT"))
                }
                guard let principal = parseDecimalText(change.principal), principal > 0 else { return ([], ("第\(index + 1)段本金必须大于 0", "INVALID_PRINCIPAL")) }
                guard start <= end else { return ([], ("第\(index + 1)段开始日期不能晚于结束日期", "INVALID_DATE_RANGE")) }
                ranges.append(PrincipalRange(start: start, end: end, principal: principal))
            }
            ranges.sort { $0.start < $1.start }
            if hasSamePrincipalOverlap(ranges) { return ([], ("同一笔本金的时间段重叠，请调整本金分段", "OVERLAPPING_PERIODS")) }
            return (ranges, nil)
        }
        guard let startText = request.startDate, let endText = request.endDate,
              let start = CivilDate(iso: startText), let end = CivilDate(iso: endText) else {
            return ([], ("固定本金模式需要填写开始日期、结束日期（yyyy-MM-dd）", "INVALID_DATE_FORMAT"))
        }
        guard let principalText = request.principal, let principal = parseDecimalText(principalText), principal > 0 else { return ([], ("本金必须大于 0", "INVALID_PRINCIPAL")) }
        guard start <= end else { return ([], ("开始日期必须早于或等于结束日期", "INVALID_DATE_RANGE")) }
        return ([PrincipalRange(start: start, end: end, principal: principal)], nil)
    }
    private static func hasSamePrincipalOverlap(_ ranges: [PrincipalRange]) -> Bool {
        var lastEnd: [Decimal: CivilDate] = [:]
        for range in ranges {
            if let existing = lastEnd[range.principal] {
                if range.start <= existing { return true }
                if range.end > existing { lastEnd[range.principal] = range.end }
            } else { lastEnd[range.principal] = range.end }
        }
        return false
    }
    private static func failure(_ message: String, code: String) -> LPRCalculateResponse {
        LPRCalculateResponse(success: false, message: message, code: code)
    }
}

// MARK: - 卡片种子、模型与明细导出
public struct LPRCalculatorSeed: Equatable, Sendable {
    public var principal: String; public var startDate: String; public var endDate: String
    public var rateType: LPRRateType; public var multiplier: String; public var yearDays: LPRYearDays
    public var dateInclusion: LPRDateInclusion; public var principalChanges: [LPRPrincipalChange]
    public init(principal: String = "", startDate: String = "", endDate: String = "", rateType: LPRRateType = .oneYear,
                multiplier: String = "1", yearDays: LPRYearDays = .days360, dateInclusion: LPRDateInclusion = .both,
                principalChanges: [LPRPrincipalChange] = []) {
        self.principal = principal; self.startDate = startDate; self.endDate = endDate; self.rateType = rateType
        self.multiplier = multiplier; self.yearDays = yearDays; self.dateInclusion = dateInclusion; self.principalChanges = principalChanges
    }
    /// 解析 ` ```fachuan-lpr ` 代码块（JSON，字段同后端请求）；非法/空内容回退默认种子。
    public static func parse(_ raw: String) -> LPRCalculatorSeed {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let data = trimmed.data(using: .utf8),
              let request = try? JSONDecoder().decode(LPRCalculateRequest.self, from: data) else { return LPRCalculatorSeed() }
        return LPRCalculatorSeed(principal: request.principal ?? "", startDate: request.startDate ?? "", endDate: request.endDate ?? "",
            rateType: request.rateType, multiplier: request.multiplier, yearDays: LPRYearDays(rawValue: request.yearDays) ?? .days360,
            dateInclusion: request.dateInclusion, principalChanges: request.principalChanges ?? [])
    }
}
public enum LPRCalculationSource: Equatable, Sendable {
    case server, localEstimate
    public var badge: String { self == .server ? "服务端权威结果" : "离线本地预估" }
}
@MainActor
@Observable
public final class LPRCalculatorModel {
    public var principal: String; public var startDate: String; public var endDate: String
    public var rateType: LPRRateType; public var multiplier: String; public var yearDays: LPRYearDays
    public var dateInclusion: LPRDateInclusion; public var principalChanges: [LPRPrincipalChange]
    public private(set) var result: LPRCalculateResponse?
    public private(set) var source: LPRCalculationSource?
    public private(set) var errorMessage: String?
    public private(set) var isCalculating = false
    @ObservationIgnored private let calculateOnServer: @MainActor (LPRCalculateRequest) async throws -> LPRCalculateResponse
    @ObservationIgnored private let cachedRatesProvider: @MainActor () -> [LPRRatePoint]
    public convenience init(seed: LPRCalculatorSeed = LPRCalculatorSeed(), cachedRates: [LPRRatePoint] = [],
                calculate: @escaping @MainActor (LPRCalculateRequest) async throws -> LPRCalculateResponse = { _ in throw URLError(.notConnectedToInternet) }) {
        self.init(seed: seed, ratesProvider: { cachedRates }, calculate: calculate)
    }
    public init(seed: LPRCalculatorSeed = LPRCalculatorSeed(), ratesProvider: @escaping @MainActor () -> [LPRRatePoint],
                calculate: @escaping @MainActor (LPRCalculateRequest) async throws -> LPRCalculateResponse = { _ in throw URLError(.notConnectedToInternet) }) {
        principal = seed.principal; startDate = seed.startDate; endDate = seed.endDate; rateType = seed.rateType; multiplier = seed.multiplier
        yearDays = seed.yearDays; dateInclusion = seed.dateInclusion; principalChanges = seed.principalChanges; self.cachedRatesProvider = ratesProvider; self.calculateOnServer = calculate
    }
    public var currentRequest: LPRCalculateRequest {
        let changes = principalChanges.filter { !($0.startDate.isEmpty && $0.endDate.isEmpty && $0.principal.isEmpty) }.map {
            LPRPrincipalChange(startDate: $0.startDate.trimmingCharacters(in: .whitespacesAndNewlines), endDate: $0.endDate.trimmingCharacters(in: .whitespacesAndNewlines), principal: $0.principal.trimmingCharacters(in: .whitespacesAndNewlines))
        }
        return LPRCalculateRequest(startDate: trimmedOrNil(startDate), endDate: trimmedOrNil(endDate), principal: trimmedOrNil(principal), rateMode: .lpr, rateType: rateType, multiplier: trimmedOrNil(multiplier) ?? "1", yearDays: yearDays.rawValue, dateInclusion: dateInclusion, principalChanges: changes.isEmpty ? nil : changes)
    }
    public func calculate() async {
        guard !isCalculating else { return }
        let request = currentRequest; isCalculating = true; errorMessage = nil
        defer { isCalculating = false }
        do {
            let response = try await calculateOnServer(request)
            if response.success { result = response; source = .server } else { applyLocalEstimate(request: request) }
        } catch { applyLocalEstimate(request: request) }
    }
    public func addPrincipalChange() {
        principalChanges.append(LPRPrincipalChange(startDate: startDate.trimmingCharacters(in: .whitespacesAndNewlines), endDate: endDate.trimmingCharacters(in: .whitespacesAndNewlines), principal: principal.trimmingCharacters(in: .whitespacesAndNewlines)))
    }
    public func removePrincipalChange(at index: Int) {
        guard principalChanges.indices.contains(index) else { return }; principalChanges.remove(at: index)
    }
    public func exportXLSXData() -> Data? {
        guard let result, result.success else { return nil }; return LPRInterestExport.xlsxData(request: currentRequest, response: result, source: source ?? .server)
    }
    private func applyLocalEstimate(request: LPRCalculateRequest) {
        let local = LPREngine.calculate(request: request, rates: cachedRatesProvider())
        if local.success { result = local; source = .localEstimate } else { result = nil; source = nil; errorMessage = local.message ?? "计算失败，请检查日期与本机缓存的 LPR 利率" }
    }
    private func trimmedOrNil(_ text: String) -> String? {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines); return trimmed.isEmpty ? nil : trimmed
    }
}
public enum LPRInterestExport {
    public static let suggestedFileName = "诉讼请求利息计算明细附表.xlsx"
    public static func xlsxData(request: LPRCalculateRequest, response: LPRCalculateResponse, source: LPRCalculationSource) -> Data? {
        guard let periods = response.periods, !periods.isEmpty else { return nil }
        var rows: [[XLSXCell]] = [[.text("序号"), .text("起始日"), .text("截止日"), .text("本金（元）"), .text("年利率（%）"), .text("计息天数"), .text("年基准天数"), .text("利息（元）")]]
        for (index, period) in periods.enumerated() {
            rows.append([.number(Double(index + 1)), .text(period.startDate), .text(period.endDate), .currency(doubleValue(period.principal)),
                         .number(doubleValue(period.rate)), .number(Double(period.days)), .number(Double(period.yearDays)), .currency(doubleValue(period.interest))])
        }
        rows.append([.text("合计"), .text(""), .text(""), response.totalPrincipal.map { XLSXCell.currency(doubleValue($0)) } ?? XLSXCell.text(""), .text(""),
                     response.totalDays.map { XLSXCell.number(Double($0)) } ?? XLSXCell.text(""), .text(""),
                     .formula("SUM(H2:H\(periods.count + 1))", cached: doubleValue(response.totalInterest ?? 0))])
        let note = scopeText(request) + (source == .localEstimate ? "；\(LPREngine.offlineNotice)。" : "；服务端权威计算。")
        rows.append([.text("计算口径：\(note)")])
        let columns: [XLSXColumn] = [
            XLSXColumn(width: 6, format: .number), XLSXColumn(width: 13, format: .text), XLSXColumn(width: 13, format: .text), XLSXColumn(width: 16, format: .currency),
            XLSXColumn(width: 12, format: .number), XLSXColumn(width: 10, format: .number), XLSXColumn(width: 12, format: .number), XLSXColumn(width: 16, format: .currency)]
        return XLSXExporter.export(sheets: [XLSXSheet(name: "利息计算明细", columns: columns, rows: rows, headerRowCount: 1)])
    }
    static func scopeText(_ request: LPRCalculateRequest) -> String {
        let yearDays = request.yearDays == 0 ? "实际天数（闰年 366）" : "\(request.yearDays) 天"; return "\(request.rateType.title) LPR × \(request.multiplier)，\(yearDays)基准，\(request.dateInclusion.title)"
    }
    static func doubleValue(_ value: Decimal) -> Double { NSDecimalNumber(decimal: value).doubleValue }
}
enum LPRDisplayFormat {
    static func money(_ value: Decimal) -> String {
        let formatter = NumberFormatter(); formatter.locale = Locale(identifier: "en_US_POSIX"); formatter.numberStyle = .decimal
        formatter.minimumFractionDigits = 2; formatter.maximumFractionDigits = 2
        return formatter.string(from: NSDecimalNumber(decimal: value)) ?? "\(value)"
    }
    static func rate(_ value: Decimal) -> String { NSDecimalNumber(decimal: value).stringValue }
}

// MARK: - 交互验算卡片
public struct LPRCalculatorCardView: View {
    @State private var model: LPRCalculatorModel
    private let onExportXLSX: ((Data) -> Void)?
    @MainActor
    public init(seed: LPRCalculatorSeed = LPRCalculatorSeed(), cachedRates: [LPRRatePoint] = [],
                calculate: @escaping @MainActor (LPRCalculateRequest) async throws -> LPRCalculateResponse = { _ in throw URLError(.notConnectedToInternet) }, onExportXLSX: ((Data) -> Void)? = nil) {
        self.init(seed: seed, ratesProvider: { cachedRates }, calculate: calculate, onExportXLSX: onExportXLSX)
    }
    @MainActor
    public init(seed: LPRCalculatorSeed = LPRCalculatorSeed(), ratesProvider: @escaping @MainActor () -> [LPRRatePoint],
                calculate: @escaping @MainActor (LPRCalculateRequest) async throws -> LPRCalculateResponse = { _ in throw URLError(.notConnectedToInternet) }, onExportXLSX: ((Data) -> Void)? = nil) {
        _model = State(initialValue: LPRCalculatorModel(seed: seed, ratesProvider: ratesProvider, calculate: calculate)); self.onExportXLSX = onExportXLSX
    }
    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            header; form
            if let error = model.errorMessage, !error.isEmpty {
                Text(error).fachuanFont(.meta).foregroundStyle(FachuanColor.statusRedFg).fixedSize(horizontal: false, vertical: true).accessibilityIdentifier("lpr.error")
            }
            if let result = model.result, result.success { resultSection(result) }
        }
        .padding(FachuanSpacing.md).background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1)).accessibilityIdentifier("lpr.card")
    }
    private var header: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Text("LPR 分段利息验算").fachuanFont(.lead, weight: .semibold).foregroundStyle(FachuanColor.foreground)
            Text(model.source?.badge ?? "按 LPR 分段计息").fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
            Spacer(minLength: 0)
        }
    }
    private var form: some View {
        @Bindable var model = model
        return VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.sm) { field("本金（元）", text: $model.principal); field("LPR 倍数（如 1.5）", text: $model.multiplier) }
            HStack(spacing: FachuanSpacing.sm) { field("起算日（yyyy-MM-dd）", text: $model.startDate); field("截止日（yyyy-MM-dd）", text: $model.endDate) }
            HStack(spacing: FachuanSpacing.sm) {
                Picker("LPR 品种", selection: $model.rateType) { ForEach(LPRRateType.allCases, id: \.self) { Text($0.title).tag($0) } }.pickerStyle(.segmented).fachuanFont(.micro)
                Picker("年基准", selection: $model.yearDays) { ForEach(LPRYearDays.allCases, id: \.self) { Text($0.title).tag($0) } }.pickerStyle(.segmented).fachuanFont(.micro)
                Picker("计息口径", selection: $model.dateInclusion) { ForEach(LPRDateInclusion.allCases, id: \.self) { Text($0.title).tag($0) } }.pickerStyle(.menu).fachuanFont(.micro)
            }
            if !model.principalChanges.isEmpty { principalChangeEditor }
            HStack(spacing: FachuanSpacing.sm) {
                Button("计算利息") { Task { await model.calculate() } }.buttonStyle(.borderedProminent).controlSize(.small).disabled(model.isCalculating).accessibilityIdentifier("lpr.calculate")
                Button("添加中途还款/本金变动") { model.addPrincipalChange() }.buttonStyle(.bordered).controlSize(.small)
                Spacer(minLength: 0)
                if model.isCalculating { ProgressView().controlSize(.small) }
                if model.result?.success == true {
                    Button("导出《诉讼请求利息计算明细附表.xlsx》") { exportXLSX() }.buttonStyle(.bordered).controlSize(.small).accessibilityIdentifier("lpr.exportXLSX")
                }
            }
        }
    }
    private var principalChangeEditor: some View {
        @Bindable var model = model
        return VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            Text("中途还款 / 分段本金（各段独立计息）").fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
            ForEach(Array(model.principalChanges.enumerated()), id: \.offset) { index, _ in
                HStack(spacing: FachuanSpacing.xs) {
                    TextField("起始日", text: $model.principalChanges[index].startDate).textFieldStyle(.roundedBorder).fachuanFont(.micro)
                    TextField("截止日", text: $model.principalChanges[index].endDate).textFieldStyle(.roundedBorder).fachuanFont(.micro)
                    TextField("该段本金（元）", text: $model.principalChanges[index].principal).textFieldStyle(.roundedBorder).fachuanFont(.micro)
                    Button("移除") { model.removePrincipalChange(at: index) }.buttonStyle(.plain).fachuanFont(.micro).foregroundStyle(FachuanColor.statusRedFg)
                }
            }
        }
    }
    private func field(_ title: String, text: Binding<String>) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
            TextField("", text: text).textFieldStyle(.roundedBorder).fachuanFont(.small).accessibilityLabel(title)
        }.frame(maxWidth: .infinity, alignment: .leading)
    }
    @ViewBuilder
    private func resultSection(_ result: LPRCalculateResponse) -> some View {
        if model.source == .localEstimate {
            Text(LPREngine.offlineNotice).fachuanFont(.meta).foregroundStyle(FachuanColor.statusYellowFg).padding(.horizontal, FachuanSpacing.sm).padding(.vertical, FachuanSpacing.xs)
                .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.tag)).accessibilityIdentifier("lpr.offline.notice")
        }
        HStack(spacing: FachuanSpacing.lg) {
            summary("合计利息（元）", LPRDisplayFormat.money(result.totalInterest ?? 0))
            summary("加权本金（元）", LPRDisplayFormat.money(result.totalPrincipal ?? 0))
            summary("总天数", "\(result.totalDays ?? 0)")
        }
        let periodRows = (result.periods ?? []).map { period in
            [period.startDate, period.endDate, LPRDisplayFormat.money(period.principal), LPRDisplayFormat.rate(period.rate),
             "\(period.days)", "\(period.yearDays)", LPRDisplayFormat.money(period.interest)]
        }
        if !periodRows.isEmpty { LegalTableView(header: ["起始日", "截止日", "本金（元）", "年利率（%）", "天数", "年基准", "利息（元）"], rows: periodRows) }
        if let syncInfo = result.syncInfo, !syncInfo.isEmpty { Text(syncInfo).fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground).fixedSize(horizontal: false, vertical: true) }
    }
    private func summary(_ title: String, _ value: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title).fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
            Text(value).fachuanFont(.lead, weight: .semibold).foregroundStyle(FachuanColor.foreground).monospacedDigit()
        }
    }
    @MainActor private func exportXLSX() {
        guard let data = model.exportXLSXData() else { return }
        if let onExportXLSX { onExportXLSX(data) } else { fachuanSaveData(data, suggestedName: LPRInterestExport.suggestedFileName) }
    }
}
