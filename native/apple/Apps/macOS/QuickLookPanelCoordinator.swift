#if os(macOS)
import AppKit
import Foundation
import QuickLookUI
import FachuanKit
import FachuanKitUI

/// MAC-02 统一预览项：本地文件 URL，或按可信 `(ownerKind, ownerId, subpath)` 延迟拉取的远程原件。
struct QuickLookPreviewItem: Identifiable, Equatable, Sendable {
    enum Source: Equatable, Sendable {
        case local(URL)
        case remote(ownerKind: String, ownerId: Int, subpath: String)
    }

    let id: String
    let displayName: String
    let source: Source

    init(id: String, displayName: String, source: Source) {
        self.id = id
        self.displayName = displayName
        self.source = source
    }

    static func local(
        id: String = UUID().uuidString,
        displayName: String,
        url: URL
    ) -> QuickLookPreviewItem {
        QuickLookPreviewItem(id: id, displayName: displayName, source: .local(url))
    }

    static func remote(
        id: String = UUID().uuidString,
        displayName: String,
        ownerKind: String,
        ownerId: Int,
        subpath: String
    ) -> QuickLookPreviewItem {
        QuickLookPreviewItem(
            id: id,
            displayName: displayName,
            source: .remote(ownerKind: ownerKind, ownerId: ownerId, subpath: subpath)
        )
    }
}

/// 远程延迟拉取闭包：按可信 `(ownerKind, ownerId, subpath)` 拉取原件。
typealias QuickLookRemoteFetch = @MainActor (_ ownerKind: String, _ ownerId: Int, _ subpath: String) async throws -> DownloadedFolderFile

/// 仅本地项速览且未提供远程拉取闭包时，远程项保持加载占位（不崩溃、不泄露缓存）。
private enum QuickLookRemoteFetchError: Error {
    case missingFetcher
}

/// MAC-02：全局空格键 QuickLook 速览协调器。
///
/// - 统一接管 `QLPreviewPanel.shared()` 的数据源与代理（面板的 dataSource/delegate 是 assign，
///   由本单例强引用 `proxy` 保活）；
/// - 远程项先以 `previewItemURL == nil` 占位打开面板，拉取并落盘临时文件后 `reloadData()`；
/// - 空格硬门禁：NSTextView / NSTextField / Composer 编辑器 / IME `hasMarkedText()` 时绝不触发；
/// - 隐私锁联动：`privacyShieldChanged(isShielded: true)` 立即 `orderOut(nil)`、解绑数据源并删临时解密文件。
@MainActor
final class QuickLookPanelCoordinator: NSObject {
    static let shared = QuickLookPanelCoordinator()

    private var items: [QuickLookPreviewItem] = []
    private var currentIndex = 0
    private var resolvedURLs: [String: URL] = [:]
    private var fetchTasks: [String: Task<Void, Never>] = [:]
    private var onFetch: QuickLookRemoteFetch?
    private var temporaryDirectory: URL?
    private var sessionToken = UUID()
    private var isPrivacyShielded = false
    private var isTearingDownPanel = false
    private var observedPanel: QLPreviewPanel?
    /// QLPreviewPanel 的 `dataSource`/`delegate` 是 assign（弱持有）：由单例强引用代理，代理弱引用回 coordinator。
    private let proxy = QuickLookPanelProxy()

    private override init() {
        super.init()
        proxy.coordinator = self
    }

    // MARK: - 面板数据源读取

    var previewItemCount: Int { items.count }

    func previewItem(at index: Int) -> QLPreviewItem {
        guard items.indices.contains(index) else {
            return QuickLookPreviewNSItem(url: nil, title: "")
        }
        // 面板原生 ↑/↓ 翻页也会回调数据源：同步当前下标并触发新条目的远程延迟拉取。
        if currentIndex != index { currentIndex = index }
        let item = items[index]
        ensureRemoteLoaded(at: index)
        return QuickLookPreviewNSItem(url: resolvedURL(for: item), title: item.displayName)
    }

    // MARK: - 速览会话

    /// 开始一次速览会话并弹出系统 QuickLook 面板。
    /// 远程项先用占位打开面板，拉取完成后 `reloadData()` 刷新；隐私锁生效时直接拒绝。
    func beginPreview(
        items: [QuickLookPreviewItem],
        initialIndex: Int = 0,
        onFetch: @escaping QuickLookRemoteFetch
    ) {
        guard !isPrivacyShielded, !items.isEmpty else {
            endPreview()
            return
        }
        clearSession()
        self.items = items
        self.onFetch = onFetch
        self.currentIndex = min(max(initialIndex, 0), items.count - 1)
        presentPanel()
    }

    /// 结束速览：收起面板、解绑数据源并清空临时解密文件。
    func endPreview() {
        guard !isTearingDownPanel else {
            clearSession()
            return
        }
        isTearingDownPanel = true
        defer { isTearingDownPanel = false }
        if let panel = existingPanel {
            panel.orderOut(nil)
            detachPanel(panel)
        }
        clearSession()
    }

    /// 同组多附件切换（↑/↓）：夹住边界不回绕；远程项切换后触发延迟拉取。
    func moveSelection(delta: Int) {
        guard !items.isEmpty, delta != 0 else { return }
        let next = min(max(currentIndex + delta, 0), items.count - 1)
        guard next != currentIndex else { return }
        currentIndex = next
        existingPanel?.currentPreviewItemIndex = next
        ensureRemoteLoaded(at: next)
    }

    /// 统一空格入口：焦点 / IME / 隐私锁硬门禁 → 面板已开则关；未开且有选中项则弹出。
    /// 返回 true 表示空格已消费（调用方应吞掉事件），false 表示放行给文本输入 / 系统。
    @discardableResult
    func handleSpaceKey(
        items: [QuickLookPreviewItem] = [],
        initialIndex: Int = 0,
        onFetch: QuickLookRemoteFetch? = nil,
        window: NSWindow? = nil,
        firstResponder: Any? = nil,
        isPrivacyShielded: Bool
    ) -> Bool {
        if self.isPrivacyShielded != isPrivacyShielded {
            privacyShieldChanged(isShielded: isPrivacyShielded)
        }
        let keyResponder: Any? = (window ?? NSApp?.keyWindow)?.firstResponder
        let responder: Any? = firstResponder ?? keyResponder
        let textInputFocused = QuickLookFocusGuard.isTextInputFirstResponder(responder)
        let composing = FachuanKeyboardComposing.isComposing(firstResponder: responder)
        // 硬门禁早退：文本输入/组词/隐私锁下连共享面板都不创建，空格 100% 留给输入。
        guard QuickLookSpaceGuard.canOwnSpaceKey(
            isTextInputFocused: textInputFocused,
            hasMarkedText: composing,
            isPrivacyShielded: isPrivacyShielded
        ) else { return false }
        let panel = existingPanel
        let closingVisiblePanel = panel?.isVisible == true
        if closingVisiblePanel { isTearingDownPanel = true }
        defer { if closingVisiblePanel { isTearingDownPanel = false } }
        let action = QuickLookPanelControl.handleSpace(
            isTextInputFocused: textInputFocused,
            hasMarkedText: composing,
            isPrivacyShielded: isPrivacyShielded,
            hasSelection: !items.isEmpty,
            panel: panel
        ) { [weak self] in
            guard let self else { return }
            self.beginPreview(
                items: items,
                initialIndex: initialIndex,
                onFetch: onFetch ?? { _, _, _ in throw QuickLookRemoteFetchError.missingFetcher }
            )
        }
        if action == .closePanel {
            if let panel { detachPanel(panel) }
            clearSession()
        }
        return action != .ignore
    }

    /// 面板自身为 key window 时的按键兜底：Space / Esc 关闭，↑/↓ 切换同组条目。
    func handlePanelKeyDown(keyCode: UInt16, isARepeat: Bool) -> Bool {
        switch keyCode {
        case 49, 53: // Space / Esc
            guard !isARepeat else { return true }
            endPreview()
            return true
        case 126: // ↑
            moveSelection(delta: -1)
            return true
        case 125: // ↓
            moveSelection(delta: 1)
            return true
        default:
            return false
        }
    }

    // MARK: - 隐私锁联动

    /// 隐私锁变化：遮罩生效时立即收起系统面板、清空数据源与全部临时解密文件。
    func privacyShieldChanged(isShielded: Bool) {
        isPrivacyShielded = isShielded
        guard isShielded else { return }
        let panel = QLPreviewPanel.shared()
        QuickLookPanelControl.applyPrivacyShield(isShielded: true, panel: panel)
        if let panel {
            detachPanel(panel)
        }
        clearSession()
    }

    // MARK: - 响应链控制权（宿主窗口 / 视图转发）

    /// 宿主窗口 / 视图响应链转发入口（nonisolated，AppKit 的 `override func` 里可直接调用）。
    nonisolated static func acceptsPreviewPanelControlRequest(_ panel: QLPreviewPanel?) -> Bool {
        MainActor.assumeIsolated { QuickLookPanelCoordinator.shared.acceptsPreviewPanelControl(panel) }
    }

    nonisolated static func beginPreviewPanelControlRequest(_ panel: QLPreviewPanel?) {
        MainActor.assumeIsolated { QuickLookPanelCoordinator.shared.beginPreviewPanelControl(panel) }
    }

    nonisolated static func endPreviewPanelControlRequest(_ panel: QLPreviewPanel?) {
        MainActor.assumeIsolated { QuickLookPanelCoordinator.shared.endPreviewPanelControl(panel) }
    }

    nonisolated override func acceptsPreviewPanelControl(_ panel: QLPreviewPanel?) -> Bool {
        MainActor.assumeIsolated { !isPrivacyShielded && !items.isEmpty }
    }

    nonisolated override func beginPreviewPanelControl(_ panel: QLPreviewPanel?) {
        MainActor.assumeIsolated {
            guard let panel else { return }
            guard !isPrivacyShielded, !items.isEmpty else {
                panel.dataSource = nil
                panel.delegate = nil
                return
            }
            observePanel(panel)
            panel.dataSource = proxy
            panel.delegate = proxy
            panel.currentPreviewItemIndex = currentIndex
        }
    }

    nonisolated override func endPreviewPanelControl(_ panel: QLPreviewPanel?) {
        MainActor.assumeIsolated {
            guard let panel else { return }
            detachPanel(panel)
        }
    }

    // MARK: - 面板呈现与观察

    private var existingPanel: QLPreviewPanel? {
        QLPreviewPanel.sharedPreviewPanelExists() ? QLPreviewPanel.shared() : nil
    }

    private func presentPanel() {
        guard !isPrivacyShielded, !items.isEmpty, let panel = QLPreviewPanel.shared() else { return }
        observePanel(panel)
        panel.dataSource = proxy
        panel.delegate = proxy
        panel.currentPreviewItemIndex = currentIndex
        ensureRemoteLoaded(at: currentIndex)
        panel.makeKeyAndOrderFront(nil)
    }

    private func detachPanel(_ panel: QLPreviewPanel) {
        panel.dataSource = nil
        panel.delegate = nil
        stopObservingPanel(panel)
    }

    private func observePanel(_ panel: QLPreviewPanel) {
        if observedPanel === panel { return }
        if let observedPanel { stopObservingPanel(observedPanel) }
        observedPanel = panel
        let center = NotificationCenter.default
        center.addObserver(self, selector: #selector(handlePanelResignKey(_:)), name: NSWindow.didResignKeyNotification, object: panel)
        center.addObserver(self, selector: #selector(handlePanelWillClose(_:)), name: NSWindow.willCloseNotification, object: panel)
    }

    private func stopObservingPanel(_ panel: QLPreviewPanel) {
        let center = NotificationCenter.default
        center.removeObserver(self, name: NSWindow.didResignKeyNotification, object: panel)
        center.removeObserver(self, name: NSWindow.willCloseNotification, object: panel)
        if observedPanel === panel { observedPanel = nil }
    }

    @objc private func handlePanelResignKey(_ notification: Notification) {
        guard !isTearingDownPanel, !isPrivacyShielded, !items.isEmpty else { return }
        endPreview()
    }

    @objc private func handlePanelWillClose(_ notification: Notification) {
        guard let panel = notification.object as? QLPreviewPanel else { return }
        detachPanel(panel)
        clearSession()
    }

    // MARK: - 远程延迟拉取与临时解密文件

    private func resolvedURL(for item: QuickLookPreviewItem) -> URL? {
        switch item.source {
        case .local(let url):
            return url
        case .remote:
            return resolvedURLs[item.id]
        }
    }

    private func ensureRemoteLoaded(at index: Int) {
        guard items.indices.contains(index) else { return }
        let item = items[index]
        guard case .remote(let ownerKind, let ownerId, let subpath) = item.source else { return }
        guard resolvedURLs[item.id] == nil, fetchTasks[item.id] == nil, let onFetch else { return }
        let token = sessionToken
        fetchTasks[item.id] = Task { @MainActor [weak self] in
            defer {
                if let self, self.sessionToken == token {
                    self.fetchTasks[item.id] = nil
                }
            }
            do {
                let file = try await onFetch(ownerKind, ownerId, subpath)
                guard let self,
                      self.sessionToken == token,
                      !self.isPrivacyShielded,
                      !Task.isCancelled else { return }
                guard let url = await self.storeTemporaryFile(file) else { return }
                guard self.sessionToken == token, !self.isPrivacyShielded, !Task.isCancelled else {
                    self.discardTemporaryFile(at: url)
                    return
                }
                self.resolvedURLs[item.id] = url
                self.reloadPanelAfterFetch(itemID: item.id, index: index)
            } catch {
                // 拉取失败保持加载占位；再次激活该条或重新打开面板时可重试。
            }
        }
    }

    private func reloadPanelAfterFetch(itemID: String, index: Int) {
        guard let panel = existingPanel else { return }
        panel.reloadData()
        if panel.isVisible,
           currentIndex == index,
           items.indices.contains(index),
           items[index].id == itemID {
            panel.refreshCurrentPreviewItem()
        }
    }

    private func storeTemporaryFile(_ file: DownloadedFolderFile) async -> URL? {
        // 与既有原件预览一致：禁止内联预览高风险格式，不把可执行/脚本类原件落盘交给 QuickLook。
        guard !file.isDangerousInline, let directory = ensureTemporaryDirectory() else { return nil }
        let data = file.data
        let filename = file.filename
        do {
            return try await Task.detached(priority: .userInitiated) {
                try Self.writeTemporaryFile(data: data, filename: filename, directory: directory)
            }.value
        } catch {
            return nil
        }
    }

    private func ensureTemporaryDirectory() -> URL? {
        if let temporaryDirectory { return temporaryDirectory }
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("fachuan-quicklook-\(UUID().uuidString)", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            temporaryDirectory = directory
            return directory
        } catch {
            return nil
        }
    }

    nonisolated private static func writeTemporaryFile(data: Data, filename: String, directory: URL) throws -> URL {
        let itemDirectory = directory.appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: itemDirectory, withIntermediateDirectories: true)
        let url = itemDirectory.appendingPathComponent(sanitizedFilename(filename), isDirectory: false)
        try data.write(to: url, options: .atomic)
        return url
    }

    nonisolated private static func sanitizedFilename(_ raw: String) -> String {
        let last = (raw as NSString).lastPathComponent
        let cleaned = last
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "\\", with: "_")
            .replacingOccurrences(of: "\0", with: "")
            .replacingOccurrences(of: ":", with: "_")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if cleaned.isEmpty || cleaned == "." || cleaned == ".." {
            return "quicklook-item"
        }
        return cleaned
    }

    private func discardTemporaryFile(at url: URL) {
        let itemDirectory = url.deletingLastPathComponent()
        try? FileManager.default.removeItem(at: itemDirectory)
        try? FileManager.default.removeItem(at: itemDirectory.deletingLastPathComponent())
    }

    private func clearSession() {
        for task in fetchTasks.values { task.cancel() }
        fetchTasks.removeAll()
        items.removeAll()
        resolvedURLs.removeAll()
        onFetch = nil
        currentIndex = 0
        sessionToken = UUID()
        removeTemporaryFiles()
    }

    private func removeTemporaryFiles() {
        guard let directory = temporaryDirectory else { return }
        temporaryDirectory = nil
        try? FileManager.default.removeItem(at: directory)
    }
}

private struct QuickLookPreviewItemBox: @unchecked Sendable {
    let item: QLPreviewItem
}

/// 系统 QuickLook 面板的 dataSource / delegate 适配层。
/// QuickLookUI 的 ObjC 协议未标注 `@MainActor`：协议回调标注 `nonisolated`，
/// 实际回调都在主线程，用 `MainActor.assumeIsolated` 转回 coordinator（Swift 6 严格并发，零 `@preconcurrency` 告警）。
@MainActor
private final class QuickLookPanelProxy: NSObject, QLPreviewPanelDataSource, QLPreviewPanelDelegate {
    weak var coordinator: QuickLookPanelCoordinator?

    nonisolated func numberOfPreviewItems(in panel: QLPreviewPanel) -> Int {
        MainActor.assumeIsolated {
            coordinator?.previewItemCount ?? 0
        }
    }

    nonisolated func previewPanel(_ panel: QLPreviewPanel, previewItemAt index: Int) -> QLPreviewItem {
        MainActor.assumeIsolated {
            let item = coordinator?.previewItem(at: index) ?? QuickLookPreviewNSItem(url: nil, title: "")
            return QuickLookPreviewItemBox(item: item)
        }.item
    }

    nonisolated func previewPanel(_ panel: QLPreviewPanel, handle event: NSEvent) -> Bool {
        guard event.type == .keyDown else { return false }
        let blocking: NSEvent.ModifierFlags = [.command, .control, .option, .shift]
        let flags = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        guard flags.intersection(blocking).isEmpty else { return false }
        let keyCode = event.keyCode
        let isARepeat = event.isARepeat
        return MainActor.assumeIsolated {
            coordinator?.handlePanelKeyDown(keyCode: keyCode, isARepeat: isARepeat) ?? false
        }
    }
}

/// QLPreviewItem 适配：本地 / 已拉取项返回文件 URL；远程拉取中返回 nil（QuickLook 显示加载占位）。
private final class QuickLookPreviewNSItem: NSObject, QLPreviewItem {
    private let url: URL?
    private let title: String

    init(url: URL?, title: String) {
        self.url = url
        self.title = title
        super.init()
    }

    var previewItemURL: URL? { url }
    var previewItemTitle: String? { title.isEmpty ? nil : title }
}
#endif
