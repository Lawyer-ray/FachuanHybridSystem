// BotChatView 侧栏列宽观察器（R4-002）：把字号同步与拖拽回写收在一个 `background` 里。
#if os(macOS)
import SwiftUI

extension BotChatView {
    /// 侧栏列背景观察器：`SidebarColumnWidthSync` 在字号倍率变化时对齐既有 `NSSplitView` divider；
    /// `GeometryReader` 在用户拖拽改变列宽时经 `persistSidebarWidth` 回写偏好。
    @ViewBuilder
    var sidebarColumnWidthObserver: some View {
        ZStack {
            SidebarColumnWidthSync(
                textScale: textScale,
                idealWidth: sidebarColumnIdealWidth,
                minimumWidth: layoutPolicy.sidebarMinimumWidth,
                maximumWidth: layoutDecision.sidebarMaximumWidth
            )
            GeometryReader { proxy in
                Color.clear
                    .onChange(of: proxy.size.width) { _, width in
                        persistSidebarWidth(width)
                    }
            }
        }
    }
}
#endif
