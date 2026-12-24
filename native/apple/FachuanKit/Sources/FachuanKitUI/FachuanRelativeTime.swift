// 相对时间展示：核验记录等带 `Date` 的时间戳统一走这里。
//
// 分级：|Δ| < 60 秒 → 「刚刚」（含本机/服务端时钟偏差的未来 1 分钟内）；
// 60 秒 ≤ Δ < 24 小时 → 系统 `RelativeDateTimeFormatter`（随 locale，如 zh_CN「5分钟前」）；
// Δ ≥ 24 小时或明显未来时间 → `fachuanAbsoluteDateTime` 绝对时间（法律留痕优先完整日期，
// 不显示「昨天」这类会随渲染时刻漂移的措辞）。
import Foundation

/// 绝对时间：`Date.FormatStyle` 随 locale / 时区本地化（zh_CN 下如「2026年12月20日 18:05」）。
/// 注意：`Date.FormatStyle` 的时区必须走初始化器，链式 `.timeZone(_:)` 会命中符号重载。
public func fachuanAbsoluteDateTime(
    _ date: Date,
    locale: Locale = .current,
    timeZone: TimeZone = .current
) -> String {
    date.formatted(
        Date.FormatStyle(
            date: .omitted,
            time: .omitted,
            locale: locale,
            calendar: .current,
            timeZone: timeZone
        )
        .year().month().day().hour().minute()
    )
}

/// 相对时间（可注入 `now` 便于单测）：<60 秒「刚刚」；24 小时内相对时间；更早/未来回退绝对时间。
public func fachuanRelativeDateTime(
    _ date: Date,
    now: Date = Date(),
    locale: Locale = .current,
    timeZone: TimeZone = .current
) -> String {
    let delta = now.timeIntervalSince(date)
    if abs(delta) < 60 { return "刚刚" }
    if delta >= 60, delta < 86_400 {
        var calendar = Calendar.current
        calendar.timeZone = timeZone
        let formatter = RelativeDateTimeFormatter()
        formatter.locale = locale
        formatter.calendar = calendar
        formatter.unitsStyle = .short
        formatter.dateTimeStyle = .named
        return formatter.localizedString(for: date, relativeTo: now)
    }
    return fachuanAbsoluteDateTime(date, locale: locale, timeZone: timeZone)
}
