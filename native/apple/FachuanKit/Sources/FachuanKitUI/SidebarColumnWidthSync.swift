// 侧栏列宽随界面字号同步（R4-002）：AppKit `NSSplitView` 只在列首次创建时读 `ideal`。
#if os(macOS)
import SwiftUI
import AppKit

/// 让既有 `NSSplitView` 在界面字号变化时真正跟随 `.navigationSplitViewColumnWidth(ideal:)`。
///
/// AppKit 只在列首次创建时读取 `ideal`：`fachuanTextScale` 从 1.0 变到 1.6 时
/// `ideal` 已从 304 → 348，但已存在的 divider 位置不会自动移动（R4-002 实测 160% 仍 304）。
/// 这个零尺寸观察器挂在侧栏列内容上，只在倍率真的变化时把 divider 一次性挪到
/// `ideal + 系统分栏 chrome`；不监听用户拖拽，因此不会与手动拖拽打架。
struct SidebarColumnWidthSync: NSViewRepresentable {
    let textScale: CGFloat
    let idealWidth: CGFloat
    let minimumWidth: CGFloat
    let maximumWidth: CGFloat

    final class Coordinator {
        var lastScale: CGFloat?
    }

    func makeCoordinator() -> Coordinator { Coordinator() }

    func makeNSView(context: Context) -> NSView {
        // 首次创建时 NavigationSplitView 已经按 ideal 布局，不重复设置 divider。
        context.coordinator.lastScale = textScale
        return NSView(frame: .zero)
    }

    func updateNSView(_ view: NSView, context: Context) {
        let previousScale = context.coordinator.lastScale
        context.coordinator.lastScale = textScale
        guard let previousScale, abs(previousScale - textScale) > 0.0001 else { return }
        let target = min(max(idealWidth, minimumWidth), maximumWidth)
        Task { @MainActor [weak view] in
            guard let view else { return }
            var ancestor: NSView? = view.superview
            while let current = ancestor, !(current is NSSplitView) { ancestor = current.superview }
            guard let split = ancestor as? NSSplitView,
                  let index = split.arrangedSubviews.firstIndex(where: { view.isDescendant(of: $0) })
            else { return }
            let arranged = split.arrangedSubviews[index].frame.width
            let content = (split.delegate as? NSSplitViewController)
                .flatMap { controller -> CGFloat? in
                    index < controller.splitViewItems.count
                        ? controller.splitViewItems[index].viewController.view.frame.width
                        : nil
                } ?? arranged
            // AppKit 分栏把玻璃内边距（实测 8pt）算在 arranged 列宽里，而 ideal 是内容宽。
            let chrome = max(0, arranged - content)
            let desired = target + chrome
            guard abs(desired - arranged) >= 0.5 else { return }
            split.setPosition(desired, ofDividerAt: index)
        }
    }
}
#endif
