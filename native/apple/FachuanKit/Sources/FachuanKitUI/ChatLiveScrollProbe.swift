#if os(macOS)
import AppKit
import SwiftUI

/// 只跟踪消息区所属 NSScrollView 的用户滚动，不拦截滚轮、手势或辅助功能事件。
struct ChatLiveScrollProbe: NSViewRepresentable {
    @Environment(\.fachuanPrivacyShielded) private var privacyShielded
    let onChange: @MainActor (Bool) -> Void

    func makeNSView(context: Context) -> ChatLiveScrollView { ChatLiveScrollView() }

    func updateNSView(_ view: ChatLiveScrollView, context: Context) {
        view.onChange = privacyShielded ? nil : onChange
    }

    static func dismantleNSView(_ view: ChatLiveScrollView, coordinator: ()) {
        view.onChange = nil
    }
}

@MainActor
final class ChatLiveScrollView: NSView {
    private weak var observedScrollView: NSScrollView?
    private(set) var settleTimer: Timer?
    var onChange: (@MainActor (Bool) -> Void)? {
        didSet {
            guard onChange != nil else {
                // NSView 拆卸 / 更新期间不回写 Store，解除暂停由 SwiftUI 生命周期统一处理。
                detach()
                finish()
                return
            }
            attachIfNeeded()
        }
    }

    override func hitTest(_ point: NSPoint) -> NSView? { nil }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        if window == nil { detach() } else { attachIfNeeded() }
    }

    override func layout() {
        super.layout()
        // SwiftUI 首次 updateNSView 时外层 NSScrollView 可能还没接入视图树。
        attachIfNeeded()
    }

    private func attachIfNeeded() {
        guard onChange != nil, let scrollView = enclosingScrollView, observedScrollView !== scrollView else { return }
        detach()
        observedScrollView = scrollView
        let center = NotificationCenter.default
        center.addObserver(self, selector: #selector(didScroll), name: NSScrollView.willStartLiveScrollNotification, object: scrollView)
        center.addObserver(self, selector: #selector(didScroll), name: NSScrollView.didLiveScrollNotification, object: scrollView)
        center.addObserver(self, selector: #selector(didEnd), name: NSScrollView.didEndLiveScrollNotification, object: scrollView)
    }

    private func detach() {
        let center = NotificationCenter.default
        center.removeObserver(self, name: NSScrollView.willStartLiveScrollNotification, object: observedScrollView)
        center.removeObserver(self, name: NSScrollView.didLiveScrollNotification, object: observedScrollView)
        center.removeObserver(self, name: NSScrollView.didEndLiveScrollNotification, object: observedScrollView)
        observedScrollView = nil
    }

    /// 老式鼠标仅发 didLiveScroll，必须有静默兜底。连续滚动只调整同一个计时器的截止时间。
    @objc private func didScroll(_ note: Notification) {
        guard window?.attachedSheet == nil, !isHiddenOrHasHiddenAncestor else { return }
        let delay: TimeInterval = note.name == NSScrollView.willStartLiveScrollNotification ? 0.18 : 0.14
        if let settleTimer {
            settleTimer.fireDate = Date(timeIntervalSinceNow: delay)
            return
        }
        let timer = Timer(timeInterval: delay, repeats: false) { [weak self] _ in
            MainActor.assumeIsolated { self?.finish() }
        }
        settleTimer = timer
        RunLoop.main.add(timer, forMode: .common)
        onChange?(true)
    }

    @objc private func didEnd(_ note: Notification) {
        // 手指离板后给惯性滚动留出接续窗口。
        settleTimer?.fireDate = Date(timeIntervalSinceNow: 0.065)
    }

    private func finish() {
        guard let settleTimer else { return }
        settleTimer.invalidate()
        self.settleTimer = nil
        onChange?(false)
    }
}
#endif
