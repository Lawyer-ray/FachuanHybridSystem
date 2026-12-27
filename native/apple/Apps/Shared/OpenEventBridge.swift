import Foundation
import FachuanKit
#if os(macOS)
import AppKit
#endif

/// 外部唤起（`fachuan://` 深链与 LaunchServices `file://` 投递）的统一入口。
///
/// AppDelegate 可能在 `AppModel` 构造前收到冷启动事件（`application(_:open urls:)` /
/// `application(_:open:options:)`），先在此暂存，等 `FachuanApp.init` 注册模型后补投。
@MainActor
final class OpenEventBridge {
    static let shared = OpenEventBridge()

    private weak var model: AppModel?
    private var pendingURLs: [URL] = []
    #if os(macOS)
    private var openMainWindow: (() -> Void)?
    #endif
    private let terminationHooks = AppTerminationHooks()

    init() {}

    /// `FachuanApp.init` 创建 `AppModel` 后立即登记；AppDelegate 更早收到的事件不会丢。
    func register(model: AppModel) {
        self.model = model
        let urls = pendingURLs
        pendingURLs.removeAll()
        guard !urls.isEmpty else { return }
        model.enqueueOpenURLs(urls)
    }

    /// AppDelegate 的唯一入口：`fachuan://` 与 `file://` 都走这里。
    func receive(_ urls: [URL]) {
        guard !urls.isEmpty else { return }
        guard let model else {
            pendingURLs.append(contentsOf: urls)
            return
        }
        #if os(macOS)
        showMainWindow()
        #endif
        model.enqueueOpenURLs(urls)
    }

    #if os(macOS)
    func registerOpenMainWindow(_ action: @escaping () -> Void) {
        openMainWindow = action
    }

    /// 菜单栏常驻 / 主窗已关闭时，先找已有 `main-AppWindow`，否则交给 SwiftUI `openWindow(id: "main")`。
    func showMainWindow() {
        if let window = NSApp.windows.first(where: {
            $0.identifier?.rawValue.hasPrefix("main-AppWindow") == true
        }) {
            if window.isMiniaturized { window.deminiaturize(nil) }
            window.makeKeyAndOrderFront(nil)
        } else {
            openMainWindow?()
        }
        NSApp.activate()
    }

    /// Dock 图标点击 / 关闭主窗后重新打开：只做激活与唤起，不重复投递业务事件。
    func handleReopen(hasVisibleWindows: Bool) {
        if hasVisibleWindows {
            NSApp.activate()
        } else {
            showMainWindow()
        }
    }
    #endif

    // MARK: - 退出收尾（AUDIT P2-8）

    /// 由 `FachuanMacAppDelegate.applicationShouldTerminate`（及 `applicationWillTerminate` 兑底）调用：
    /// 同步 flush 主/副窗口草稿（不依赖 SwiftUI `onDisappear`，防 250ms 防抖丢最后一两句），
    /// 再清菜单栏受管临时目录（含案件正文）与本应用导出临时文件；幂等。
    func prepareForTermination() {
        terminationHooks.run(
            flush: { [weak self] in self?.flushAllDrafts() },
            cleanup: {
                MenuBarTemporaryFiles.cleanup()
                _ = SessionExportTerminationCleanup.runNow()
            }
        )
    }

    /// 同步封存所有已知 store 的草稿（主 store 独占加密档案；副窗口 store 为内存隔离，flush 安全无 op）。
    private func flushAllDrafts() {
        model?.store?.flushDrafts()
        for box in model?.secondaryStores ?? [] {
            box.value?.flushDrafts()
        }
    }

    /// 测试用：重置单例状态，避免测试之间互相持有模型。
    func resetForTesting() {
        model = nil
        pendingURLs.removeAll()
        terminationHooks.resetForTesting()
    }
}
