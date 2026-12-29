import Foundation
import FachuanKit
import FachuanKitUI
#if os(macOS)
import AppKit
#endif

/// 主窗判定（R2-005，纯函数，可单测）：
/// - 单实例 `Window("法穿", id: "main")` 运行时 identifier 是 `main`；
/// - 旧 `WindowGroup("法穿", id: "main")` 构建 / AppKit 状态恢复可能残留 `main-AppWindow-1`、`main-AppWindow-2`；
/// - `secondary-bot` WindowGroup（独立办案窗口）是 `secondary-bot` / `secondary-bot-AppWindow-N`，绝不能当主窗；
/// - identifier 为空时退回标题「法穿」精确匹配（菜单栏/速问面板是别的窗口类型与标题）。
/// 非空 identifier 不认识时一律不命中（不因标题碰巧相同而误认其它窗口）。
enum MainWindowMatcher {
    static let mainTitle = "法穿"

    static func isMain(windowID: String?, title: String?) -> Bool {
        let id = (windowID ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        if !id.isEmpty {
            if id == "main" { return true }
            if id.contains("secondary") || id.hasPrefix("secondary-bot") { return false }
            if id.hasPrefix("main-AppWindow") { return true }
            return false
        }
        return title == mainTitle
    }
}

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
    private var openSecondaryWindow: (() -> Void)?
    #endif

    /// MAC-01：Dock 右键菜单只读访问当前 AppModel（壳层登记，未登记时返回 nil）。
    var currentModel: AppModel? { model }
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

    func registerOpenSecondaryWindow(_ action: @escaping () -> Void) {
        openSecondaryWindow = action
    }

    func openSecondaryWindowIfAvailable() {
        openSecondaryWindow?()
    }

    /// 菜单栏常驻 / 主窗已关闭 / `fachuan://` 深链唤起主窗（R2-005）：
    /// 单实例 `Window("法穿", id: "main")` 下 identifier 是 `main`（不再是旧 WindowGroup 的 `main-AppWindow-N`），
    /// 用 `MainWindowMatcher` 命中当前主窗（含已关闭仍留在 `NSApp.windows` 里的隐藏窗与旧状态恢复残留），
    /// 优先可见窗；一个都没有才交给 SwiftUI `openWindow(id: "main")`。
    func showMainWindow() {
        let candidates = NSApp.windows.filter {
            MainWindowMatcher.isMain(windowID: $0.identifier?.rawValue, title: $0.title)
        }
        if let window = candidates.first(where: \.isVisible) ?? candidates.first {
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
                #if os(macOS)
                LocalWordEditCoordinator.endAllActiveSessions()
                QuickLookLocalPreview.shared.dismiss()
                CourtroomPresenterController.shared.stopPresentation()
                #endif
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
