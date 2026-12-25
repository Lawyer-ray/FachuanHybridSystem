// 品牌小件：orb、头像、流式三点动画、时间格式。
import Foundation
import SwiftUI
import FachuanKit
#if os(iOS)
import UIKit
#endif

/// 原生登录与 Bot 头像共用透明松鼠标记；桌面图标的深紫底不带入界面。
public struct FachuanOrb: View {
    public let size: CGFloat

    public init(size: CGFloat = 22) {
        self.size = size
    }

    public var body: some View {
        Image("FachuanMark", bundle: .module)
            .resizable()
            .scaledToFit()
            .frame(width: size, height: size)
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

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.scenePhase) private var scenePhase

    public init(tint: Color = FachuanColor.mutedForeground) {
        self.tint = tint
    }

    /// Reduce Motion 时冻结在统一亮度（不创建 TimelineView）；正常态按时间脉冲。
    static func opacity(index: Int, time: TimeInterval, reduceMotion: Bool) -> Double {
        if reduceMotion { return 0.55 }
        let phase = (time * 1.6 - Double(index) * 0.28).truncatingRemainder(dividingBy: 1)
        return 0.25 + 0.75 * max(0, sin(phase * .pi))
    }

    public var body: some View {
        Group {
            if reduceMotion {
                dots(time: 0)
            } else {
                TimelineView(.animation(minimumInterval: 0.12, paused: scenePhase != .active)) { context in
                    dots(time: context.date.timeIntervalSinceReferenceDate)
                }
            }
        }
        .accessibilityLabel("正在生成")
    }

    private func dots(time: TimeInterval) -> some View {
        HStack(spacing: 3) {
            ForEach(0..<3, id: \.self) { index in
                Circle()
                    .fill(tint)
                    .frame(width: 4, height: 4)
                    .opacity(Self.opacity(index: index, time: time, reduceMotion: reduceMotion))
            }
        }
    }
}

/// 会话时间显示：今天显示时刻，今年显示月日，跨年显示年月日。
/// 展示走 `Date.FormatStyle`（随 locale / 时区本地化）；解析仍固定 `en_US_POSIX`。
public func fachuanShortDate(
    _ raw: String,
    now: Date = Date(),
    locale: Locale = .current,
    timeZone: TimeZone = .current
) -> String {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return "" }
    guard let date = SessionFilter.parseTimestamp(trimmed) else {
        return trimmed.count > 16 ? String(trimmed.prefix(16)) : trimmed
    }
    var calendar = Calendar.current
    calendar.timeZone = timeZone
    let style = fachuanDateFormatStyle(locale: locale, timeZone: timeZone)
    if calendar.isDate(date, inSameDayAs: now) {
        return date.formatted(style.hour().minute())
    } else if calendar.component(.year, from: date) == calendar.component(.year, from: now) {
        return date.formatted(style.month().day())
    } else {
        return date.formatted(style.year().month().day())
    }
}

/// 版本时间线行时间（字符串入口，可注入 `now` / `locale` / `timeZone` 便于单测）：
/// 先按 `DocWriteTimestampParser` 解析为 `Date`，再委托 `fachuanRelativeDateTime`——
/// `<60` 秒「刚刚」/ `<24` 小时系统相对时间 / 更早或明显未来回退 `fachuanAbsoluteDateTime`，
/// 阈值只在 `FachuanRelativeTime.swift` 一处维护。
/// 解析失败时保留原文截断（与旧行为一致），绝不伪造当前时间。
public func fachuanRelativeDate(
    _ raw: String,
    now: Date = Date(),
    locale: Locale = Locale(identifier: "zh_CN"),
    timeZone: TimeZone = .current
) -> String {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return "" }
    guard let epoch = DocWriteTimestampParser.parseEpochSeconds(trimmed) else {
        return String(trimmed.prefix(16)).replacingOccurrences(of: "T", with: " ")
    }
    return fachuanRelativeDateTime(
        Date(timeIntervalSince1970: epoch),
        now: now,
        locale: locale,
        timeZone: timeZone
    )
}

/// 行上悬停提示的绝对时间：`yyyy-MM-dd HH:mm`（本机时区）；解析失败回退原文。
public func fachuanAbsoluteDate(_ raw: String, timeZone: TimeZone = .current) -> String {
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return "" }
    guard let epoch = DocWriteTimestampParser.parseEpochSeconds(trimmed) else { return trimmed }
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.timeZone = timeZone
    formatter.dateFormat = "yyyy-MM-dd HH:mm"
    return formatter.string(from: Date(timeIntervalSince1970: epoch))
}

/// 分钟级时刻字符串缓存：避免消息列表滚动/重绘时每行重复构造 `Date.FormatStyle` 与调用 ICU 格式化。
private final class FachuanClockCache: @unchecked Sendable {
    private struct Key: Hashable {
        let minuteBucket: Int64
        let localeID: String
        let timeZoneID: String
    }

    static let shared = FachuanClockCache()
    private let lock = NSLock()
    private var storage: [Key: String] = [:]

    func format(_ date: Date, locale: Locale, timeZone: TimeZone) -> String {
        let bucket = Int64(floor(date.timeIntervalSince1970 / 60.0))
        let key = Key(minuteBucket: bucket, localeID: locale.identifier, timeZoneID: timeZone.identifier)
        lock.lock()
        if let cached = storage[key] {
            lock.unlock()
            return cached
        }
        lock.unlock()

        let rendered = date.formatted(fachuanDateFormatStyle(locale: locale, timeZone: timeZone).hour().minute())
        lock.lock()
        if storage.count >= 512 {
            storage.removeAll(keepingCapacity: true)
        }
        storage[key] = rendered
        lock.unlock()
        return rendered
    }
}

/// 时刻（时:分）——消息气泡下的时间戳；12/24 小时制由 locale 决定。
public func fachuanClock(_ date: Date?, locale: Locale = .current, timeZone: TimeZone = .current) -> String {
    guard let date else { return "" }
    return FachuanClockCache.shared.format(date, locale: locale, timeZone: timeZone)
}

/// 空的 `Date.FormatStyle` 基座：只保留 locale / 日历 / 时区，由调用点按需追加年/月/日/时/分符号。
private func fachuanDateFormatStyle(locale: Locale, timeZone: TimeZone) -> Date.FormatStyle {
    Date.FormatStyle(
        date: .omitted,
        time: .omitted,
        locale: locale,
        calendar: .current,
        timeZone: timeZone
    )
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

/// 复制回执：macOS 追加社区约定的隐藏/临时粘贴板类型，尽量让剪贴板历史工具跳过。
public func fachuanCopyReceipt(_ text: String) {
    #if os(iOS)
    UIPasteboard.general.string = text
    #elseif os(macOS)
    let pasteboard = NSPasteboard.general
    pasteboard.clearContents()
    pasteboard.setString(text, forType: .string)
    pasteboard.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.ConcealedType"))
    pasteboard.setData(Data(), forType: NSPasteboard.PasteboardType("org.nspasteboard.TransientType"))
    #endif
}

/// 另存文本（候选稿/导出）：macOS 用 NSSavePanel；iOS 写临时文件后走系统分享，结束后清理。
/// 返回用户实际选定的文件名（macOS）或临时文件名（iOS）；取消时返回 nil。
@MainActor
public func fachuanSaveText(_ text: String, suggestedName: String, temporaryPrefix: String = "法穿候选稿-") -> String? {
    #if os(macOS)
    let panel = NSSavePanel()
    panel.nameFieldStringValue = suggestedName
    panel.canCreateDirectories = true
    guard panel.runModal() == .OK, let url = panel.url else { return nil }
    do {
        try text.write(to: url, atomically: true, encoding: .utf8)
        return url.lastPathComponent
    } catch {
        return nil
    }
    #elseif os(iOS)
    let url = FileManager.default.temporaryDirectory.appendingPathComponent(suggestedName)
    guard (try? text.write(to: url, atomically: true, encoding: .utf8)) != nil else { return nil }
    let activity = UIActivityViewController(activityItems: [url], applicationActivities: nil)
    activity.completionWithItemsHandler = { _, _, _, _ in
        guard url.lastPathComponent.hasPrefix(temporaryPrefix) else { return }
        try? FileManager.default.removeItem(at: url)
    }
    if let scene = UIApplication.shared.connectedScenes.compactMap({ $0 as? UIWindowScene }).first,
       let root = scene.windows.first?.rootViewController {
        root.present(activity, animated: true)
    }
    return suggestedName
    #else
    _ = text
    _ = suggestedName
    return nil
    #endif
}

/// 候选稿另存时的建议文件名：把 `subpath` 末段和候选版本拼在一起，避免直接覆盖原文件。
public func fachuanDraftSaveName(documentKey: String?, draftRevision: Int) -> String {
    let ext = "md"
    let base: String
    if let key = documentKey, !key.isEmpty {
        let segment = key.split(separator: "/").last.map(String.init) ?? key
        let stem = (segment as NSString).deletingPathExtension
        let originalExt = (segment as NSString).pathExtension.lowercased()
        base = "\(stem.isEmpty ? "候选稿" : stem)-候选v\(max(1, draftRevision)).\(originalExt.isEmpty ? ext : originalExt).md"
    } else {
        base = "候选稿-v\(max(1, draftRevision)).\(ext)"
    }
    return base
}

/// 空态时间感知问候语拆分版：前半句克制常规字重、称呼部分半粗体微强调，呈现柔和的桌面编辑感。
public func fachuanGreetingParts(
    userName: String?,
    now: Date = Date(),
    calendar: Calendar = .current
) -> (lead: String, highlight: String?) {
    let hour = calendar.component(.hour, from: now)
    let period: String
    switch hour {
    case 5..<9: period = "晨光初起"
    case 9..<12: period = "上午过半"
    case 12..<14: period = "午间小憩"
    case 14..<18: period = "下午过半"
    case 18..<23: period = "夜幕降临"
    default: period = "夜深了"
    }

    let trimmed = (userName ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else {
        return ("\(period)，接下来先忙哪一件？", nil)
    }
    let addressee = fachuanLawyerAddressee(from: trimmed)
    if hour >= 23 || hour < 5 {
        return ("\(period)，辛苦了，", addressee)
    }
    return ("\(period)，接下来先忙哪一件，", "\(addressee)？")
}

/// 空态时间感知问候语（优先基于 `LawyerUser.realName` 生成自然称呼，无中文实名时保持克制称谓）。
public func fachuanGreeting(
    userName: String?,
    now: Date = Date(),
    calendar: Calendar = .current
) -> String {
    let parts = fachuanGreetingParts(userName: userName, now: now, calendar: calendar)
    return parts.lead + (parts.highlight ?? "")
}

/// 从姓名/用户名生成得体称呼：2–4 字纯中文姓名取姓氏 +「律师」（兼容常见复姓与已带「律师」后缀）；其他保留原名。
public func fachuanLawyerAddressee(from rawName: String) -> String {
    let trimmed = rawName.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return "律师" }
    if trimmed.hasSuffix("律师") { return trimmed }
    let isPureCJK = trimmed.unicodeScalars.allSatisfy { scalar in
        (0x4E00...0x9FFF).contains(scalar.value)
    }
    guard isPureCJK, trimmed.count >= 2, trimmed.count <= 4 else {
        return trimmed
    }
    let compoundSurnames: Set<String> = [
        "欧阳", "太史", "端木", "上官", "司马", "东方", "独孤", "南宫",
        "万俟", "闻人", "夏侯", "诸葛", "尉迟", "公羊", "赫连", "澹台",
        "皇甫", "宗政", "濮阳", "公冶", "太叔", "申屠", "公孙", "慕容",
        "仲孙", "钟离", "长孙", "宇文", "司徒", "鲜于", "司空", "闾丘",
        "子车", "亓官", "司寇", "巫马", "公西", "颛孙", "壤驷", "公良",
        "漆雕", "乐正", "宰父", "谷梁", "拓跋", "夹谷", "轩辕", "令狐",
        "段干", "百里", "呼延", "东郭", "南门", "羊舌", "微生", "公户",
        "公玉", "公仪", "梁丘", "公仲", "公上", "公门", "公山", "公坚",
        "左丘", "公伯", "西门", "公祖", "第五", "公乘", "贯丘", "公皙",
        "南荣", "东里", "东宫", "仲长", "子书", "子桑", "即墨", "达奚", "褚师",
    ]
    if trimmed.count >= 3 {
        let prefix2 = String(trimmed.prefix(2))
        if compoundSurnames.contains(prefix2) {
            return "\(prefix2)律师"
        }
    }
    return "\(trimmed.prefix(1))律师"
}

/// 易读文件体积格式（替代原始字节数 `102400 B`）。
public func fachuanFileSize(_ bytes: Int) -> String {
    guard bytes > 0 else { return "0 B" }
    if bytes < 1024 { return "\(bytes) B" }
    let kb = Double(bytes) / 1024.0
    if kb < 1024 {
        return kb < 10 ? String(format: "%.1f KB", kb) : "\(Int(kb.rounded())) KB"
    }
    let mb = kb / 1024.0
    if mb < 1024 {
        return mb < 10 ? String(format: "%.1f MB", mb) : "\(Int(mb.rounded())) MB"
    }
    let gb = mb / 1024.0
    return String(format: "%.2f GB", gb)
}
