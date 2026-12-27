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
    /// 系统分栏（侧栏列内边距 + 分栏手柄 + 详情列内边距）实测吃掉的水平余量。
    ///
    /// AppKit `NSSplitView` 的内禀最小宽 = 侧栏 ideal + 分隔 + 详情最小宽 + 检查器 ideal（即使 inspector 已折叠），
    /// 再加上系统自身的分栏 chrome。窗口低于这个内禀最小宽时，系统不会压缩列，而是把整张分栏居中，
    /// 导致 `origin.x < 0`、侧栏左侧被裁掉（用户看到的标题只剩尾部）。把这段 chrome 计入可用宽度预算，
    /// 才能保证任何窗口宽度下侧栏要么完整可见、要么整栏收起。
    public var layoutChromeAllowance: CGFloat

    public init(wideMinimumWidth: CGFloat = 880, mediumMinimumWidth: CGFloat = 700,
                inspectorMinimumWidth: CGFloat = 340, sidebarMinimumWidth: CGFloat = 272,
                chatMinimumWidth: CGFloat = 520, maxReadingWidth: CGFloat = 780,
                sidebarIdealWidth: CGFloat = 304, sidebarMaximumWidth: CGFloat = 368,
                inspectorIdealWidth: CGFloat = 390, inspectorMaximumWidth: CGFloat = 460,
                dividerWidth: CGFloat = 1, sidebarRestoreMargin: CGFloat = 24,
                layoutChromeAllowance: CGFloat = 40) {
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
        self.layoutChromeAllowance = layoutChromeAllowance
    }

    public static let `default` = ChatLayoutPolicy()

    /// 侧栏 + 分隔线 + 聊天 + 分隔线 + 检查器同时停靠的名义最小宽度（默认 272+1+520+1+340 = 1134）。
    /// 注意：这只是三列几何之和，实际可用阈值还必须叠加 `layoutChromeAllowance`，
    /// 且侧栏/检查器用它们当前夹紧后的列宽（见 `dockedInspectorMinimumWidth(sidebarWidth:inspectorWidth:sidebarVisible:)`）。
    public var dockedInspectorMinimumWidth: CGFloat {
        sidebarMinimumWidth + dividerWidth + chatMinimumWidth + dividerWidth + inspectorMinimumWidth
    }

    /// 侧栏折叠时，聊天 + 分隔线 + 检查器停靠的名义最小宽度（默认 861）。
    public var collapsedSidebarInspectorMinimumWidth: CGFloat {
        chatMinimumWidth + dividerWidth + inspectorMinimumWidth
    }

    /// 侧栏保持展开所需的最小可用宽度：侧栏最小宽 + 分隔 + 聊天最小宽 + 系统分栏 chrome（默认 833）。
    public var wideSidebarMinimumAvailableWidth: CGFloat {
        sidebarMinimumWidth + dividerWidth + chatMinimumWidth + layoutChromeAllowance
    }

    /// 检查器能真正停靠（而非覆盖/sheet）所需的最小可用宽度：
    /// 侧栏当前列宽（折叠时为 0）+ 分隔 + 聊天最小宽 + 分隔 + 检查器当前列宽 + 系统分栏 chrome。
    public func dockedInspectorMinimumAvailableWidth(
        sidebarWidth: CGFloat, inspectorWidth: CGFloat, sidebarVisible: Bool
    ) -> CGFloat {
        (sidebarVisible ? sidebarWidth + dividerWidth : 0)
            + chatMinimumWidth + dividerWidth + inspectorWidth + layoutChromeAllowance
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
    /// 实际喂给 `.navigationSplitViewColumnWidth(ideal:)` 的侧栏理想宽：
    /// 已按可用宽度夹紧，保证 侧栏 ideal + 聊天最小宽 + 分栏 chrome ≤ 可用宽度。
    public var sidebarWidth: CGFloat
    /// 随可用宽度夹紧后的检查器上限（仅 `canShowInspector == true` 时非零语义）。
    public var inspectorMaximumWidth: CGFloat
    /// 实际喂给 `.inspectorColumnWidth(ideal:)` 的检查器理想宽：
    /// 已按可用宽度夹紧，保证三列 ideal 之和 + 分栏 chrome ≤ 可用宽度。
    public var inspectorWidth: CGFloat
}

public enum ChatLayout {
    private static func clamped(_ value: CGFloat, _ range: ClosedRange<CGFloat>, fallback: CGFloat) -> CGFloat {
        guard value.isFinite else { return fallback }
        return min(max(value, range.lowerBound), range.upperBound)
    }

    /// 根据窗口/容器宽度裁决列数；宽度未知（0）按当前平台默认（宽）处理，不闪缩。
    ///
    /// 关键不变量（AppKit `NSSplitView` 内禀最小宽 = 各列 ideal 之和 + chrome）：
    /// 只要某列挂着 `.navigationSplitViewColumnWidth` / `.inspectorColumnWidth` / 详情 `.frame(minWidth:)`，
    /// 系统就会把所有挂载的 ideal 之和作为分栏最小宽；窗口低于它时不是压缩列，而是居中分栏、左侧被裁。
    /// 因此这里返回的 `sidebarWidth` / `inspectorWidth` 都是**已按可用宽度夹紧、可以直接喂给系统分栏的理想宽**，
    /// 且 `canShowInspector` 只有在「侧栏 ideal + 聊天最小宽 + 检查器 ideal + 2*分隔 + chrome ≤ 可用宽度」时才为真。
    public static func decide(width: CGFloat, sidebarPreferred: Bool = true,
                              inspectorOpen: Bool = false,
                              sidebarPreferredWidth: CGFloat = ChatLayoutPolicy.default.sidebarIdealWidth,
                              inspectorPreferredWidth: CGFloat = ChatLayoutPolicy.default.inspectorIdealWidth,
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
        let prefSidebar = clamped(sidebarPreferredWidth,
                                  policy.sidebarMinimumWidth...policy.sidebarMaximumWidth,
                                  fallback: policy.sidebarIdealWidth)
        let prefInspector = clamped(inspectorPreferredWidth,
                                    policy.inspectorMinimumWidth...policy.inspectorMaximumWidth,
                                    fallback: policy.inspectorIdealWidth)

        // 非宽屏：单栏聊天，侧栏与检查器都走 sheet/覆盖层，不参与分栏几何。
        guard mode == .wide else {
            let chatWidth = max(0, available)
            return ChatLayoutDecision(
                mode: mode, sidebarVisible: false, canShowInspector: false,
                inspectorAsOverlay: inspectorOpen, chatWidth: chatWidth,
                readingWidth: min(policy.maxReadingWidth, max(0, chatWidth - 32)),
                sidebarMaximumWidth: policy.sidebarMaximumWidth, sidebarWidth: prefSidebar,
                inspectorMaximumWidth: policy.inspectorMaximumWidth, inspectorWidth: prefInspector
            )
        }

        // 宽度未知（首帧）沿用默认宽布局，不做几何夹紧。
        if available == 0 {
            let sidebarVisible = sidebarPreferred
            let inspectorDock = inspectorOpen
            let chatWidth = policy.maxReadingWidth + 64
            return ChatLayoutDecision(
                mode: .wide, sidebarVisible: sidebarVisible, canShowInspector: inspectorDock,
                inspectorAsOverlay: inspectorOpen && !inspectorDock,
                chatWidth: chatWidth, readingWidth: min(policy.maxReadingWidth, max(0, chatWidth - 32)),
                sidebarMaximumWidth: policy.sidebarMaximumWidth,
                sidebarWidth: prefSidebar,
                inspectorMaximumWidth: policy.inspectorMaximumWidth,
                inspectorWidth: prefInspector
            )
        }

        // 侧栏保持展开的前提：最小侧栏 + 分隔 + 聊天最小宽 + 分栏 chrome ≤ 可用宽。
        // 不足则整栏收起（中/窄窗走 NavigationStack + sheet），绝不留下被负偏移裁掉的半截侧栏。
        let sidebarVisible = sidebarPreferred && available >= policy.wideSidebarMinimumAvailableWidth

        // 检查器关闭时也要把侧栏理想宽夹到「剩余空间能给聊天至少 chatMin」。
        let sidebarMaxWithoutInspector = max(
            policy.sidebarMinimumWidth,
            min(policy.sidebarMaximumWidth,
                available - (policy.layoutChromeAllowance + policy.dividerWidth + policy.chatMinimumWidth))
        )
        let sidebarWidthWithoutInspector = sidebarVisible
            ? min(prefSidebar, sidebarMaxWithoutInspector)
            : prefSidebar

        // 检查器停靠阈值：用当前夹紧后的侧栏宽与检查器偏好宽，加 2 条分隔与分栏 chrome。
        let dockThreshold = policy.dockedInspectorMinimumAvailableWidth(
            sidebarWidth: sidebarWidthWithoutInspector,
            inspectorWidth: prefInspector,
            sidebarVisible: sidebarVisible
        )
        let canShowInspector = inspectorOpen && available >= dockThreshold
        let inspectorAsOverlay = inspectorOpen && !canShowInspector

        let sidebarMaximumWidth: CGFloat
        let sidebarWidth: CGFloat
        if sidebarVisible {
            let reservedForSidebar = policy.layoutChromeAllowance + policy.dividerWidth + policy.chatMinimumWidth
                + (canShowInspector ? policy.dividerWidth + prefInspector : 0)
            sidebarMaximumWidth = max(policy.sidebarMinimumWidth,
                                      min(policy.sidebarMaximumWidth, available - reservedForSidebar))
            sidebarWidth = min(prefSidebar, sidebarMaximumWidth)
        } else {
            sidebarMaximumWidth = sidebarMaxWithoutInspector
            sidebarWidth = prefSidebar
        }

        let inspectorMaximumWidth: CGFloat
        let inspectorWidth: CGFloat
        if canShowInspector {
            let reservedForInspector = policy.layoutChromeAllowance
                + (sidebarVisible ? sidebarWidth + policy.dividerWidth : 0)
                + policy.chatMinimumWidth + policy.dividerWidth
            inspectorMaximumWidth = max(policy.inspectorMinimumWidth,
                                        min(policy.inspectorMaximumWidth, available - reservedForInspector))
            inspectorWidth = min(prefInspector, inspectorMaximumWidth)
        } else {
            inspectorMaximumWidth = policy.inspectorMaximumWidth
            inspectorWidth = prefInspector
        }

        let used = policy.layoutChromeAllowance
            + (sidebarVisible ? sidebarWidth + policy.dividerWidth : 0)
            + (canShowInspector ? inspectorWidth + policy.dividerWidth : 0)
        let chatWidth = max(0, available - used)
        let readingWidth = min(policy.maxReadingWidth, max(0, chatWidth - 32))
        return ChatLayoutDecision(
            mode: mode, sidebarVisible: sidebarVisible,
            canShowInspector: canShowInspector, inspectorAsOverlay: inspectorAsOverlay,
            chatWidth: chatWidth, readingWidth: readingWidth,
            sidebarMaximumWidth: sidebarMaximumWidth, sidebarWidth: sidebarWidth,
            inspectorMaximumWidth: inspectorMaximumWidth, inspectorWidth: inspectorWidth
        )
    }
}
