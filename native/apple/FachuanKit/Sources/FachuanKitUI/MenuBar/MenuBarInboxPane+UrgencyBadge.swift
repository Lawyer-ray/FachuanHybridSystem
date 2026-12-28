import Foundation
import SwiftUI
import FachuanKit

// 菜单栏收件箱页签 · 立案退回补正红色警示徽标（MAC-20）。
// 只消费后端返回的 `urgency_tag` 纯字符串；行级/详情接入由主控在
// `MenuBarInboxPane.messageRowLabel` 与 `detailHeader` 里插入本徽标。

/// 收件箱紧急徽标的色档（纯值，单测只断言档位，不依赖 SwiftUI Color 相等性）。
public enum InboxUrgencyTone: Equatable, Sendable {
    case red
    case yellow
}

/// 收件箱紧急徽标纯值描述：标题、SF Symbol、色档与是否高优（菜单栏角标权重用）。
public struct InboxUrgencyBadge: Equatable, Sendable {
    public let tag: String
    public let title: String
    public let symbolName: String
    public let tone: InboxUrgencyTone
    public let isHighPriority: Bool

    public init(
        tag: String,
        title: String,
        symbolName: String,
        tone: InboxUrgencyTone,
        isHighPriority: Bool
    ) {
        self.tag = tag
        self.title = title
        self.symbolName = symbolName
        self.tone = tone
        self.isHighPriority = isHighPriority
    }

    /// VoiceOver 与悬停提示共用的完整句子。
    public var accessibilityText: String {
        isHighPriority ? "\(title)，高优处理" : title
    }
}

/// 把后端 `urgency_tag` 映射成徽标纯值：
/// 只认 `filing_correction`（退回补充材料 / 待补正 / 不予立案）→ 红标「立案退回补正」；
/// 其它值 / 空值返回 `nil`（不展示徽标，也不误报红灯）。
public func urgencyBadge(for urgencyTag: String?) -> InboxUrgencyBadge? {
    let normalized = (urgencyTag ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    guard normalized == "filing_correction" else { return nil }
    return InboxUrgencyBadge(
        tag: "filing_correction",
        title: "立案退回补正",
        symbolName: "exclamationmark.triangle.fill",
        tone: .red,
        isHighPriority: true
    )
}

/// 立案退回补正红色警示徽标：列表行顶部固定展示，并在菜单栏图标角标按高优权重计入。
///
/// 主控接线示例：
/// ```swift
/// if let badge = urgencyBadge(for: row.urgencyTag) {
///     FilingCorrectionUrgencyBadge(badge: badge)
/// }
/// ```
public struct FilingCorrectionUrgencyBadge: View {
    public let badge: InboxUrgencyBadge

    public init(badge: InboxUrgencyBadge) {
        self.badge = badge
    }

    public var body: some View {
        HStack(spacing: 3) {
            Image(systemName: badge.symbolName)
                .menuBarFont(10, weight: .bold)
                .accessibilityHidden(true)
            Text(badge.title)
                .menuBarFont(10, weight: .bold)
                .lineLimit(1)
        }
        .foregroundStyle(FachuanColor.statusRedFg)
        .padding(.horizontal, 6)
        .padding(.vertical, 1.5)
        .background(
            FachuanColor.statusRedBg,
            in: RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.tag, style: .continuous)
                .strokeBorder(FachuanColor.statusRed.opacity(0.45), lineWidth: 0.75)
        )
        .accessibilityElement(children: .combine)
        .accessibilityLabel(badge.accessibilityText)
    }
}
