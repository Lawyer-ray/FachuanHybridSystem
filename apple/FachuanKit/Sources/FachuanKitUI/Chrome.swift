// 品牌小件：orb、头像、流式三点动画、时间格式。
import SwiftUI
import FachuanKit

/// 单色 orb（对映 Web `.copilot-orb`）：前景色实底 + 反色 sparkles。
public struct FachuanOrb: View {
    public let size: CGFloat

    public init(size: CGFloat = 22) {
        self.size = size
    }

    public var body: some View {
        Circle()
            .fill(FachuanColor.foreground)
            .frame(width: size, height: size)
            .overlay(
                Image(systemName: "sparkles")
                    .font(.system(size: size * 0.5, weight: .semibold))
                    .foregroundStyle(FachuanColor.background)
            )
            .accessibilityHidden(true)
    }
}

/// 圆形文字头像（取姓名/用户名首字）。
public struct FachuanAvatar: View {
    public let name: String?
    public let size: CGFloat

    public init(name: String?, size: CGFloat = 26) {
        self.name = name
        self.size = size
    }

    private var initials: String {
        let trimmed = (name ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard let first = trimmed.first else { return "律" }
        return String(first).uppercased()
    }

    public var body: some View {
        Circle()
            .fill(FachuanColor.muted)
            .frame(width: size, height: size)
            .overlay(
                Text(initials)
                    .font(.system(size: size * 0.42, weight: .medium))
                    .foregroundStyle(FachuanColor.mutedForeground)
            )
            .overlay(Circle().stroke(FachuanColor.border, lineWidth: 1))
            .accessibilityHidden(true)
    }
}

/// 流式生成中的三点脉冲（纯时间驱动，无状态、无 timer）。
public struct StreamingDots: View {
    public let tint: Color

    public init(tint: Color = FachuanColor.mutedForeground) {
        self.tint = tint
    }

    public var body: some View {
        TimelineView(.animation(minimumInterval: 0.12)) { context in
            let t = context.date.timeIntervalSinceReferenceDate
            HStack(spacing: 3) {
                ForEach(0..<3, id: \.self) { index in
                    let phase = (t * 1.6 - Double(index) * 0.28).truncatingRemainder(dividingBy: 1)
                    let opacity = 0.25 + 0.75 * max(0, sin(phase * .pi))
                    Circle()
                        .fill(tint)
                        .frame(width: 4, height: 4)
                        .opacity(opacity)
                }
            }
        }
        .accessibilityLabel("正在生成")
    }
}

/// 会话时间显示：今天显示时刻，今年显示月日，跨年显示年月日。
public func fachuanShortDate(_ raw: String, now: Date = Date()) -> String {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return "" }
    let iso = ISO8601DateFormatter()
    iso.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    var date = iso.date(from: trimmed)
    if date == nil {
        iso.formatOptions = [.withInternetDateTime]
        date = iso.date(from: trimmed)
    }
    if date == nil {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        for format in ["yyyy-MM-dd'T'HH:mm:ss.SSSSSS", "yyyy-MM-dd'T'HH:mm:ss", "yyyy-MM-dd HH:mm:ss"] {
            formatter.dateFormat = format
            if let parsed = formatter.date(from: trimmed) { date = parsed; break }
        }
    }
    guard let date else { return trimmed.count > 16 ? String(trimmed.prefix(16)) : trimmed }
    let calendar = Calendar.current
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "zh_CN")
    if calendar.isDate(date, inSameDayAs: now) {
        formatter.dateFormat = "HH:mm"
    } else if calendar.component(.year, from: date) == calendar.component(.year, from: now) {
        formatter.dateFormat = "M月d日"
    } else {
        formatter.dateFormat = "yyyy/M/d"
    }
    return formatter.string(from: date)
}

/// 时刻（HH:mm）——消息气泡下的时间戳。
public func fachuanClock(_ date: Date?) -> String {
    guard let date else { return "" }
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "zh_CN")
    formatter.dateFormat = "HH:mm"
    return formatter.string(from: date)
}

/// 复制文本（iOS / macOS 通用）。
public func fachuanCopy(_ text: String) {
    #if os(iOS)
    UIPasteboard.general.string = text
    #elseif os(macOS)
    NSPasteboard.general.clearContents()
    NSPasteboard.general.setString(text, forType: .string)
    #endif
}
