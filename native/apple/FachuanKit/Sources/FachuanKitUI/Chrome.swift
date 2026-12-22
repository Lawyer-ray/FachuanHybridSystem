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
