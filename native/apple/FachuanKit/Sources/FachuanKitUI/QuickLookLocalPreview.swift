// MAC-02：成果区本机原件空格速览（写受管临时文件 → QLPreviewPanel 打开；面板关闭与隐私锁立即清临时文件）。
// iOS 上为 no-op，保证双端编译。
import Foundation
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
import QuickLookUI

private struct QuickLookLocalItemBox: @unchecked Sendable {
    let item: QLPreviewItem?
}

/// 单件本机文件的系统 QuickLook 速览主持者：只在 `FachuanKitUI` 内闭环，不依赖 `CopilotStore` / `AppModel`。
/// 使用 `nonisolated` 协议回调 + `MainActor.assumeIsolated`，Swift 6 严格并发零 `@preconcurrency` 告警。
@MainActor
public final class QuickLookLocalPreview: NSObject, QLPreviewPanelDataSource, QLPreviewPanelDelegate {
    public static let shared = QuickLookLocalPreview()

    private var fileURL: URL?
    private var directory: URL?
    private var observedPanel: QLPreviewPanel?

    private override init() {
        super.init()
    }

    /// 打开速览：把字节写到 `0700` 受管临时目录后交给系统面板；返回是否成功打开。
    @discardableResult
    public func present(data: Data, filename: String) -> Bool {
        guard let panel = QLPreviewPanel.shared() else { return false }
        closeTempFile()
        let safeName = (filename as NSString).lastPathComponent
        let dirName = "fachuan-quicklook-\(UUID().uuidString)"
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(dirName, isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
            let target = dir.appendingPathComponent(safeName.isEmpty ? "preview.bin" : safeName)
            try data.write(to: target, options: [.atomic])
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: target.path)
            fileURL = target
            directory = dir
        } catch {
            try? FileManager.default.removeItem(at: dir)
            return false
        }
        observePanelClose(panel)
        panel.dataSource = self
        panel.delegate = self
        panel.reloadData()
        panel.makeKeyAndOrderFront(nil)
        return true
    }

    /// 关闭面板并彻底删除临时原件。
    public func dismiss() {
        if let panel = QLPreviewPanel.shared(), panel.isVisible {
            panel.orderOut(nil)
            panel.dataSource = nil
            panel.delegate = nil
        }
        stopObservingPanel()
        closeTempFile()
    }

    /// 隐私锁联动：立即收起面板并删除临时文件。
    public func privacyShieldChanged(isShielded: Bool) {
        guard isShielded else { return }
        dismiss()
    }

    private func observePanelClose(_ panel: QLPreviewPanel) {
        if observedPanel === panel { return }
        stopObservingPanel()
        observedPanel = panel
        NotificationCenter.default.addObserver(
            self, selector: #selector(handlePanelWillClose(_:)),
            name: NSWindow.willCloseNotification, object: panel
        )
    }

    private func stopObservingPanel() {
        guard let panel = observedPanel else { return }
        NotificationCenter.default.removeObserver(self, name: NSWindow.willCloseNotification, object: panel)
        observedPanel = nil
    }

    @objc private func handlePanelWillClose(_ notification: Notification) {
        if let panel = notification.object as? QLPreviewPanel {
            panel.dataSource = nil
            panel.delegate = nil
        }
        stopObservingPanel()
        closeTempFile()
    }

    private func closeTempFile() {
        if let directory {
            try? FileManager.default.removeItem(at: directory)
        }
        directory = nil
        fileURL = nil
    }

    public nonisolated func numberOfPreviewItems(in panel: QLPreviewPanel!) -> Int {
        MainActor.assumeIsolated { fileURL == nil ? 0 : 1 }
    }

    public nonisolated func previewPanel(_ panel: QLPreviewPanel!, previewItemAt index: Int) -> QLPreviewItem! {
        MainActor.assumeIsolated { QuickLookLocalItemBox(item: fileURL as NSURL?) }.item
    }
}
#else
/// iOS：系统无 QuickLook 面板，空格速览为空操作（半透明预览走 `quickLookPreview(url:)`）。
@MainActor
public final class QuickLookLocalPreview {
    public static let shared = QuickLookLocalPreview()
    private init() {}

    @discardableResult
    public func present(data: Data, filename: String) -> Bool { false }
    public func dismiss() {}
    public func privacyShieldChanged(isShielded: Bool) {}
}
#endif

/// MAC-02：成果区原件视图的空格速览挂载点（把 `QuickLookLocalPreview` 收在 `FachuanKitUI` 内，
/// `WorkspaceView` 不被拉长）。
public struct WorkspaceSpaceQuickLookModifier: ViewModifier {
    let file: DownloadedFolderFile
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    public init(file: DownloadedFolderFile) { self.file = file }

    public func body(content: Content) -> some View {
        let shielded = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        content.fachuanQuickLookOnSpace(
            isTextInputFocused: false,
            isPrivacyShielded: shielded,
            hasSelection: true
        ) {
            _ = QuickLookLocalPreview.shared.present(data: file.data, filename: file.filename)
        }
    }
}
