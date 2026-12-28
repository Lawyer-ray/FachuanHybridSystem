// 轮次大纲 popover 的版式纯函数（R4-001：视口高度与 LazyVStack 实际内容自洽）。
import Foundation
import FachuanKit

/// 轮次大纲 popover 的版式纯函数（高度按实际行数收缩，短列表不留大片空白）。
public enum TurnOutlinePanelMetrics {
    public static let width: CGFloat = 348
    public static let padding: CGFloat = 10
    public static let headerHeight: CGFloat = 34
    /// 头部下方 1px（0.5pt）分隔线，计入头部总高，`panelHeight` 与实际 VStack 高度严格相等。
    public static let headerDividerHeight: CGFloat = 0.5
    /// 行高基准：100% 下两行 12pt 预览（30pt 文本 + 12pt 上下内边距 = 42pt）与 20pt 轮号
    /// badge 都落在 52pt 内；160% 下两行 19pt 预览（46pt + 12pt = 58pt）仍在 65pt 内。
    public static let rowBaseHeight: CGFloat = 52
    public static let rowSpacing: CGFloat = 3
    public static let scrollMaxHeight: CGFloat = 360
    public static let maxVisibleRows = 12

    public static func rowHeight(textScale: CGFloat = 1) -> CGFloat {
        FachuanGeometryScale.scaled(rowBaseHeight, textScale: textScale)
    }

    public static func rowSpacing(textScale: CGFloat = 1) -> CGFloat {
        max(2, FachuanGeometryScale.scaled(rowSpacing, textScale: textScale))
    }

    /// 列表内容区左右/底部内边距（随字号小步放大）。
    public static func panelPadding(textScale: CGFloat = 1) -> CGFloat {
        FachuanGeometryScale.scaled(padding, textScale: textScale)
    }

    /// 头部（含 0.5pt 分隔线）实际高度。
    public static func headerTotalHeight(textScale: CGFloat = 1) -> CGFloat {
        FachuanGeometryScale.scaled(headerHeight, textScale: textScale) + headerDividerHeight
    }

    /// 列表内容实际高度：行高 + 行间距 + LazyVStack 顶部 `.padding(.top, gap)` + 底部 `.padding(.bottom, pad)`。
    /// 即 `count*row + (count-1)*gap + gap + pad`（= `count*row + count*gap + pad`）。
    public static func scrollContentHeight(turnCount: Int, textScale: CGFloat = 1) -> CGFloat {
        let count = max(0, turnCount)
        guard count > 0 else { return 0 }
        let row = rowHeight(textScale: textScale)
        let gap = rowSpacing(textScale: textScale)
        let pad = panelPadding(textScale: textScale)
        return CGFloat(count) * row + CGFloat(count - 1) * gap + gap + pad
    }

    /// 结果视口高度：与实际内容（含顶部 gap 与底部 pad）一致，超过 12 行封顶 360（内部滚动）。
    public static func viewportHeight(turnCount: Int, textScale: CGFloat = 1) -> CGFloat {
        min(scrollContentHeight(turnCount: turnCount, textScale: textScale), scrollMaxHeight)
    }

    /// popover 总高度 = 头部（含分隔线）+ 视口（视口已含列表顶部 gap 与底部 pad，无额外留白）。
    public static func panelHeight(turnCount: Int, textScale: CGFloat = 1) -> CGFloat {
        headerTotalHeight(textScale: textScale) + viewportHeight(turnCount: turnCount, textScale: textScale)
    }
}
