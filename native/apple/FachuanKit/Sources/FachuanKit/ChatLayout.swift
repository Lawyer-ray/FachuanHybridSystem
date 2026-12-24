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

/// 三栏几何的单一真源：视图、阈值判定与偏好持久化都只读这里，禁止在 View 写字面量。
public struct ChatLayoutPolicy: Equatable, Sendable {
    public var wideMinimumWidth: CGFloat
    public var mediumMinimumWidth: CGFloat
    public var inspectorMinimumWidth: CGFloat
    public var sidebarMinimumWidth: CGFloat
    public var chatMinimumWidth: CGFloat
    public var maxReadingWidth: CGFloat
    public var sidebarIdealWidth: CGFloat
    public var sidebarMaximumWidth: CGFloat
    public var inspectorIdealWidth: CGFloat
    public var inspectorMaximumWidth: CGFloat
    /// 侧栏 / 检查器与正文之间由系统分栏绘制的分隔线宽度。
    public var dividerWidth: CGFloat
    /// 窄窗自动折叠侧栏后，回开时需要的滞回余量。
    public var sidebarRestoreMargin: CGFloat

    public init(wideMinimumWidth: CGFloat = 880, mediumMinimumWidth: CGFloat = 700,
                inspectorMinimumWidth: CGFloat = 340, sidebarMinimumWidth: CGFloat = 272,
                chatMinimumWidth: CGFloat = 520, maxReadingWidth: CGFloat = 780,
                sidebarIdealWidth: CGFloat = 304, sidebarMaximumWidth: CGFloat = 368,
                inspectorIdealWidth: CGFloat = 390, inspectorMaximumWidth: CGFloat = 460,
                dividerWidth: CGFloat = 1, sidebarRestoreMargin: CGFloat = 24) {
        self.wideMinimumWidth = wideMinimumWidth
        self.mediumMinimumWidth = mediumMinimumWidth
        self.inspectorMinimumWidth = inspectorMinimumWidth
        self.sidebarMinimumWidth = sidebarMinimumWidth
        self.chatMinimumWidth = chatMinimumWidth
        self.maxReadingWidth = maxReadingWidth
        self.sidebarIdealWidth = sidebarIdealWidth
        self.sidebarMaximumWidth = sidebarMaximumWidth
        self.inspectorIdealWidth = inspectorIdealWidth
        self.inspectorMaximumWidth = inspectorMaximumWidth
        self.dividerWidth = dividerWidth
        self.sidebarRestoreMargin = sidebarRestoreMargin
    }

    public static let `default` = ChatLayoutPolicy()

    /// 侧栏 + 分隔线 + 聊天 + 分隔线 + 检查器同时停靠的最小宽度（默认 272+1+520+1+340 = 1134）。
    public var dockedInspectorMinimumWidth: CGFloat {
        sidebarMinimumWidth + dividerWidth + chatMinimumWidth + dividerWidth + inspectorMinimumWidth
    }

    /// 侧栏折叠时，聊天 + 分隔线 + 检查器停靠的最小宽度（默认 861）。
    public var collapsedSidebarInspectorMinimumWidth: CGFloat {
        chatMinimumWidth + dividerWidth + inspectorMinimumWidth
    }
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
    /// 随可用宽度夹紧后的侧栏上限（窄窗拖不到 policy.sidebarMaximumWidth）。
    public var sidebarMaximumWidth: CGFloat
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
        let inspectorThreshold = sidebarVisible
            ? policy.dockedInspectorMinimumWidth
            : policy.collapsedSidebarInspectorMinimumWidth
        let canShowInspector = inspectorOpen && (available == 0 || available >= inspectorThreshold)
        let inspectorAsOverlay = inspectorOpen && !canShowInspector
        let inspectorWidth = canShowInspector ? policy.inspectorMinimumWidth + policy.dividerWidth : 0
        let chatWidth = max(0, available == 0 ? policy.maxReadingWidth + 64 : remaining - inspectorWidth)
        let readingWidth = min(policy.maxReadingWidth, max(0, chatWidth - 32))
        let sidebarMaximumWidth: CGFloat
        if available == 0 {
            sidebarMaximumWidth = policy.sidebarMaximumWidth
        } else {
            let reserved = policy.chatMinimumWidth + policy.dividerWidth
                + (canShowInspector ? policy.inspectorMinimumWidth + policy.dividerWidth : 0)
            sidebarMaximumWidth = max(policy.sidebarMinimumWidth,
                                      min(policy.sidebarMaximumWidth, available - reserved))
        }
        return ChatLayoutDecision(mode: mode, sidebarVisible: sidebarVisible,
                                  canShowInspector: canShowInspector,
                                  inspectorAsOverlay: inspectorAsOverlay,
                                  chatWidth: chatWidth, readingWidth: readingWidth,
                                  sidebarMaximumWidth: sidebarMaximumWidth)
    }
}
