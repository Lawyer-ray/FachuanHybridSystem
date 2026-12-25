// Quick Look 跨平台原生预览宿主（macOS QLPreviewView 安全退休状态机 / iOS QLPreviewController）。
import Foundation
import SwiftUI

#if os(macOS)
import AppKit
import QuickLookUI

/// Quick Look 退休状态机：保证 close 恰好一次、退休后同 URL 的迟到 update 被忽略。
struct QuickLookRetirementState: Equatable {
    private(set) var isRetired = false

    mutating func claimRetire() -> Bool {
        guard !isRetired else { return false }
        isRetired = true
        return true
    }

    mutating func shouldSync(currentURL: URL, nextURL: URL) -> Bool {
        if isRetired && nextURL == currentURL { return false }
        if nextURL != currentURL { isRetired = false }
        return true
    }
}

/// 宿主 NSView：唯一持有 `QLPreviewView`，统一收敛三条关闭路径（dismantle / 离开窗口 / 窗口关闭），
/// 并保证「先 close 再 onRetire 删临时目录」、目录至多删一次。
@MainActor
final class QuickLookHostView: NSView {
    private var preview: QLPreviewView?
    private var currentURL: URL
    private let onRetire: @MainActor (URL) -> Void
    private var state = QuickLookRetirementState()
    private var isRetiring = false
    private var isDismantled = false
    private weak var observedWindow: NSWindow?

    init(url: URL, onRetire: @escaping @MainActor (URL) -> Void) {
        self.currentURL = url
        self.onRetire = onRetire
        super.init(frame: .zero)
    }

    required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented") }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        if let window, observedWindow !== window {
            removeWillCloseObserver()
            observedWindow = window
            NotificationCenter.default.addObserver(
                self, selector: #selector(handleWindowWillClose(_:)),
                name: NSWindow.willCloseNotification, object: window
            )
        }
        syncPreview()
    }

    override func viewWillMove(toWindow newWindow: NSWindow?) {
        // 离开窗口只关闭预览、不删目录：窗口重新挂载时同一临时文件仍可重建预览。
        if window != nil, newWindow == nil { retirePreview() }
        super.viewWillMove(toWindow: newWindow)
    }

    func update(url: URL) {
        guard state.shouldSync(currentURL: currentURL, nextURL: url) else { return }
        currentURL = url
        syncPreview()
    }

    func dismantle() {
        guard !isDismantled else { return }
        isDismantled = true
        retireAndReleaseURL()
        removeWillCloseObserver()
        removeFromSuperview()
    }

    private func syncPreview() {
        // 未上屏不创建：对未进过窗口的 QLPreviewView 调 close() 会触发系统断言（_QLCrash）。
        guard !isDismantled, !isRetiring, !state.isRetired, window != nil else { return }
        if let preview {
            if preview.previewItem?.previewItemURL != currentURL {
                preview.previewItem = currentURL as NSURL
            }
            return
        }
        guard let view = QLPreviewView(frame: bounds, style: .normal) else { return }
        view.autostarts = true
        // 关闭权收归宿主：默认 true 会在关窗时隐式 close，再显式 close 二次关闭触发 _QLCrash。
        view.shouldCloseWithWindow = false
        view.autoresizingMask = [.width, .height]
        addSubview(view)
        view.previewItem = currentURL as NSURL
        preview = view
    }

    private func retirePreview() {
        guard !isRetiring, let view = preview else { return }
        isRetiring = true
        defer { isRetiring = false }
        preview = nil                       // 先摘槽位：close()/removeFromSuperview() 可能同步重入
        view.previewItem = nil
        view.close()
        view.removeFromSuperview()
    }

    private func retireAndReleaseURL() {
        retirePreview()
        if state.claimRetire() { onRetire(currentURL) }   // 先 close 再删临时目录，至多一次
    }

    private func removeWillCloseObserver() {
        NotificationCenter.default.removeObserver(self, name: NSWindow.willCloseNotification, object: nil)
        observedWindow = nil
    }

    @objc private func handleWindowWillClose(_ note: Notification) {
        guard self.window == nil || self.window === self.observedWindow else { return }
        retireAndReleaseURL()
        removeWillCloseObserver()
    }
}

struct NativeQuickLookView: NSViewRepresentable {
    let url: URL
    let onRetire: @MainActor (URL) -> Void

    func makeNSView(context: Context) -> QuickLookHostView {
        QuickLookHostView(url: url, onRetire: onRetire)
    }

    func updateNSView(_ nsView: QuickLookHostView, context: Context) {
        nsView.update(url: url)
    }

    static func dismantleNSView(_ nsView: QuickLookHostView, coordinator: ()) {
        nsView.dismantle()
    }
}
#elseif os(iOS)
import UIKit
import QuickLook

struct NativeQuickLookView: UIViewControllerRepresentable {
    let url: URL

    final class Coordinator: NSObject, QLPreviewControllerDataSource {
        var url: URL
        init(url: URL) { self.url = url }
        func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }
        func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem {
            url as NSURL
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator(url: url) }

    func makeUIViewController(context: Context) -> QLPreviewController {
        let controller = QLPreviewController()
        controller.dataSource = context.coordinator
        return controller
    }

    func updateUIViewController(_ uiViewController: QLPreviewController, context: Context) {
        context.coordinator.url = url
        uiViewController.reloadData()
    }
}
#endif
