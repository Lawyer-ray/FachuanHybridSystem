import Foundation

/// 聊天工作台的可用宽度裁决（纯函数，不含 SwiftUI 判定）。
///
/// 只用真实可用宽度与动态字号/减少动态效果等输入决定列数与默认面板，
/// 不把 CSS 像素当设备型号，也不在布局切换时重建会话数据。
public enum ChatLayoutMode: String, Equatable, Sendable {
    /// 宽 Mac / 宽 iPad：侧栏 + 聊天；打开来源/稿件时第三栏。
    case wide
    /// 小 Mac / 中等 iPad 分屏：聊天为主，侧栏可折叠为覆盖层。
    case medium
    /// iPhone / 紧凑尺寸：单栏，会话列表走系统导航。
    case compact
}

public struct ChatLayoutPolicy: Equatable, Sendable {
    public var wideMinimumWidth: CGFloat
    public var mediumMinimumWidth: CGFloat
    public var inspectorMinimumWidth: CGFloat
    public var sidebarMinimumWidth: CGFloat
    public var chatMinimumWidth: CGFloat
    public var maxReadingWidth: CGFloat

    public init(wideMinimumWidth: CGFloat = 880, mediumMinimumWidth: CGFloat = 700,
                inspectorMinimumWidth: CGFloat = 320, sidebarMinimumWidth: CGFloat = 272,
                chatMinimumWidth: CGFloat = 520, maxReadingWidth: CGFloat = 780) {
        self.wideMinimumWidth = wideMinimumWidth
        self.mediumMinimumWidth = mediumMinimumWidth
        self.inspectorMinimumWidth = inspectorMinimumWidth
        self.sidebarMinimumWidth = sidebarMinimumWidth
        self.chatMinimumWidth = chatMinimumWidth
        self.maxReadingWidth = maxReadingWidth
    }

    public static let `default` = ChatLayoutPolicy()
}

public struct ChatLayoutDecision: Equatable, Sendable {
    public var mode: ChatLayoutMode
    /// 侧栏默认展开（宽屏保持现有左导航；中屏默认收起，可手动覆盖）。
    public var sidebarVisible: Bool
    /// 当前可用宽度是否放得下 侧栏 + 聊天 + 检查器。
    public var canShowInspector: Bool
    /// 检查器打开时聊天可用的最小宽度（不足时检查器以覆盖/sheet 方式呈现）。
    public var inspectorAsOverlay: Bool
    public var chatWidth: CGFloat
    /// 正文与 Composer 共享的阅读宽度上限。
    public var readingWidth: CGFloat
}

public enum ChatLayout {
    /// 根据窗口/容器宽度裁决列数；宽度未知（0）按当前平台默认（宽）处理，不闪缩。
    public static func decide(width: CGFloat, sidebarPreferred: Bool = true,
                              inspectorOpen: Bool = false,
                              policy: ChatLayoutPolicy = .default) -> ChatLayoutDecision {
        let available = max(0, width)
        let mode: ChatLayoutMode
        if available == 0 || available >= policy.wideMinimumWidth {
            mode = .wide
        } else if available >= policy.mediumMinimumWidth {
            mode = .medium
        } else {
            mode = .compact
        }
        let sidebarVisible: Bool
        switch mode {
        case .wide: sidebarVisible = sidebarPreferred
        case .medium: sidebarVisible = false
        case .compact: sidebarVisible = false
        }
        let sidebarWidth = sidebarVisible ? policy.sidebarMinimumWidth : 0
        let remaining = max(0, available - sidebarWidth)
        let canShowInspector = inspectorOpen && (available == 0 || remaining >= policy.chatMinimumWidth + policy.inspectorMinimumWidth)
        let inspectorAsOverlay = inspectorOpen && !canShowInspector
        let inspectorWidth = canShowInspector ? policy.inspectorMinimumWidth : 0
        let chatWidth = max(0, available == 0 ? policy.maxReadingWidth + 64 : remaining - inspectorWidth)
        let readingWidth = min(policy.maxReadingWidth, max(0, chatWidth - 32))
        return ChatLayoutDecision(mode: mode, sidebarVisible: sidebarVisible,
                                  canShowInspector: canShowInspector,
                                  inspectorAsOverlay: inspectorAsOverlay,
                                  chatWidth: chatWidth, readingWidth: readingWidth)
    }
}
