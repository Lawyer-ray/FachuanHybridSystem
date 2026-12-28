#if os(macOS)
import AppKit
import CryptoKit
import Darwin
import Foundation

// MARK: - 纯值状态（不依赖真实文件系统，供无宿主单测）

/// 文件监听归一化事件：`.rename/.delete` 对应 Word/WPS 原子保存（写临时文件后 rename 覆盖目标路径）。
public enum LocalDocumentEditEvent: Equatable, Sendable {
    case write
    case rename
    case delete
    case attrib
    case reattached
    case watchFailed(String)
}

/// 纯状态机给宿主的动作：读盘比对摘要，或延迟 `150ms` 重挂监听。
public enum LocalDocumentEditAction: Equatable, Sendable {
    case readCurrentFile
    case reattachAfterDelay(milliseconds: Int)
}

/// 一次本地编辑会话的不可变身份 + 可变观测状态。
public struct LocalDocumentEditState: Equatable, Sendable {
    public let sessionID: UUID
    public let ownerKind: String
    public let ownerID: Int
    public let subpath: String
    public let filename: String
    /// 服务端原件基线 mtime（供既有 `WriteConfirmView` 乐观锁比对）。
    public let serverBaseMTime: Double?
    public internal(set) var initialSHA256: String
    public internal(set) var observedSHA256: String
    public internal(set) var hasExternalChange: Bool
    public internal(set) var changeCount: Int
    public internal(set) var isWatching: Bool
    public internal(set) var needsReattach: Bool
    public internal(set) var lastObservedAt: Date?
    public internal(set) var lastError: String?

    public var isDirty: Bool { observedSHA256 != initialSHA256 }

    public init(
        sessionID: UUID,
        ownerKind: String,
        ownerID: Int,
        subpath: String,
        filename: String,
        serverBaseMTime: Double? = nil,
        initialSHA256: String,
        observedSHA256: String? = nil,
        hasExternalChange: Bool = false,
        changeCount: Int = 0,
        isWatching: Bool = true,
        needsReattach: Bool = false,
        lastObservedAt: Date? = nil,
        lastError: String? = nil
    ) {
        self.sessionID = sessionID
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.subpath = subpath
        self.filename = filename
        self.serverBaseMTime = serverBaseMTime
        self.initialSHA256 = initialSHA256
        self.observedSHA256 = observedSHA256 ?? initialSHA256
        self.hasExternalChange = hasExternalChange
        self.changeCount = changeCount
        self.isWatching = isWatching
        self.needsReattach = needsReattach
        self.lastObservedAt = lastObservedAt
        self.lastError = lastError
    }
}

/// 检测到真实字节变化后的回调载荷：包含新字节、摘要与会话当前变更状态。
public struct LocalDocumentEditChange: Equatable, Sendable {
    public let state: LocalDocumentEditState
    public let newData: Data
    public let sha256: String

    public var sessionID: UUID { state.sessionID }
    public var hasExternalChange: Bool { state.hasExternalChange }

    public init(state: LocalDocumentEditState, newData: Data, sha256: String) {
        self.state = state
        self.newData = newData
        self.sha256 = sha256
    }
}

/// 本地编辑监听状态机：仅做事件 → 动作与 SHA-256 比对，不访问磁盘。
public struct LocalDocumentEditTracker: Equatable, Sendable {
    /// Word/WPS 保存 `.docx` 采用「写临时文件再原子 rename」：收到 rename/delete 后延迟 150ms 重挂。
    public static let reattachDelayMilliseconds = 150
    public private(set) var state: LocalDocumentEditState

    public init(state: LocalDocumentEditState) {
        self.state = state
    }

    public static func sha256Hex(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    /// 文件事件 → 宿主动作。`.rename/.delete` 让宿主延迟重挂；`.reattached` / `.write` 触发读盘比对。
    public mutating func receive(_ event: LocalDocumentEditEvent, at date: Date = Date()) -> [LocalDocumentEditAction] {
        switch event {
        case .write:
            return [.readCurrentFile]
        case .attrib:
            return []
        case .rename, .delete:
            state.isWatching = false
            state.needsReattach = true
            return [.reattachAfterDelay(milliseconds: Self.reattachDelayMilliseconds)]
        case .reattached:
            state.isWatching = true
            state.needsReattach = false
            state.lastError = nil
            return [.readCurrentFile]
        case .watchFailed(let message):
            state.isWatching = false
            state.needsReattach = false
            state.lastError = message
            return []
        }
    }

    /// 读盘后按真实字节 SHA-256 去重：只有相对上次观测的真实变化才返回变更回调。
    public mutating func recordObservedData(_ data: Data, at date: Date = Date()) -> LocalDocumentEditChange? {
        let digest = Self.sha256Hex(data)
        state.lastObservedAt = date
        guard digest != state.observedSHA256 else { return nil }
        state.observedSHA256 = digest
        state.hasExternalChange = digest != state.initialSHA256
        state.changeCount += 1
        state.lastError = nil
        return LocalDocumentEditChange(state: state, newData: data, sha256: digest)
    }

    /// 同步回案卷库成功后，把当前观测摘要抬升为新基线。
    public mutating func acknowledgeSynced() {
        state.initialSHA256 = state.observedSHA256
        state.hasExternalChange = false
    }

    public mutating func recordError(_ message: String) {
        state.lastError = message
    }

    public mutating func markStopped() {
        state.isWatching = false
        state.needsReattach = false
    }
}

// MARK: - O_EVTONLY 文件监听器（DispatchSource）

public enum LocalDocumentEditSessionError: Error, Equatable, Sendable, LocalizedError {
    case cannotWatchFile

    public var errorDescription: String? {
        "无法监听本地编辑文件"
    }
}

/// `DispatchSource.makeFileSystemObjectSource` 持有盒：隔离队列执行，只通过 `@Sendable` 事件回调向外通知。
/// Microsoft Word 保存 `.docx` 会原子替换路径，旧 inode 的监听随之失效；收到 rename/delete 后
/// 延迟 `150ms` 重新 `open(O_EVTONLY)` 续挂（最多重试 10 次），这是 macOS 文件监听经典必避坑。
final class LocalDocumentEditWatcher: @unchecked Sendable {
    private let path: String
    private let queue = DispatchQueue(label: "top.xlaw.fachuan.liveedit.watch", qos: .utility)
    private let lock = NSLock()
    private let onEvent: @Sendable (LocalDocumentEditEvent) -> Void
    private var source: DispatchSourceFileSystemObject?
    private var reattachWorkItem: DispatchWorkItem?
    private var isCancelled = false

    init(path: String, onEvent: @escaping @Sendable (LocalDocumentEditEvent) -> Void) {
        self.path = path
        self.onEvent = onEvent
    }

    deinit {
        cancel()
    }

    func start() throws {
        guard installSource() else { throw LocalDocumentEditSessionError.cannotWatchFile }
    }

    func cancel() {
        let current: (source: DispatchSourceFileSystemObject?, workItem: DispatchWorkItem?) = lock.withLock {
            guard !isCancelled else { return (nil, nil) }
            isCancelled = true
            let currentSource = source
            source = nil
            let currentWorkItem = reattachWorkItem
            reattachWorkItem = nil
            return (currentSource, currentWorkItem)
        }
        current.workItem?.cancel()
        current.source?.cancel()
    }

    private func installSource() -> Bool {
        let descriptor = open(path, O_EVTONLY)
        guard descriptor >= 0 else { return false }
        let newSource = DispatchSource.makeFileSystemObjectSource(
            fileDescriptor: descriptor,
            eventMask: [.write, .rename, .attrib, .delete],
            queue: queue
        )
        newSource.setEventHandler { [weak self] in
            guard let self else { return }
            self.handle(flags: self.currentEventFlags())
        }
        newSource.setCancelHandler { close(descriptor) }
        let installed = lock.withLock { () -> Bool in
            guard !isCancelled else { return false }
            source = newSource
            return true
        }
        if installed {
            newSource.resume()
        } else {
            newSource.cancel()
        }
        return installed
    }

    private func currentEventFlags() -> DispatchSource.FileSystemEvent {
        lock.withLock { source?.data ?? [] }
    }

    private func handle(flags: DispatchSource.FileSystemEvent) {
        guard !flags.isEmpty else { return }
        if flags.contains(.rename) || flags.contains(.delete) {
            onEvent(flags.contains(.delete) && !flags.contains(.rename) ? .delete : .rename)
            scheduleReattach(attempt: 0)
        } else if flags.contains(.write) {
            onEvent(.write)
        } else if flags.contains(.attrib) {
            onEvent(.attrib)
        }
    }

    private func scheduleReattach(attempt: Int) {
        let workItem = DispatchWorkItem { [weak self] in self?.reattach(attempt: attempt) }
        let shouldSchedule = lock.withLock { () -> Bool in
            guard !isCancelled, reattachWorkItem == nil else { return false }
            let oldSource = source
            source = nil
            reattachWorkItem = workItem
            oldSource?.cancel()
            return true
        }
        guard shouldSchedule else { return }
        queue.asyncAfter(deadline: .now() + .milliseconds(LocalDocumentEditTracker.reattachDelayMilliseconds), execute: workItem)
    }

    private func reattach(attempt: Int) {
        if lock.withLock({ isCancelled }) { return }
        if installSource() {
            lock.withLock { reattachWorkItem = nil }
            onEvent(.reattached)
            return
        }
        guard attempt < 9 else {
            lock.withLock { reattachWorkItem = nil }
            onEvent(.watchFailed("无法重新建立本地编辑监听"))
            return
        }
        let next = DispatchWorkItem { [weak self] in self?.reattach(attempt: attempt + 1) }
        let shouldRetry = lock.withLock { () -> Bool in
            guard !isCancelled else { return false }
            reattachWorkItem = next
            return true
        }
        if shouldRetry {
            queue.asyncAfter(deadline: .now() + .milliseconds(LocalDocumentEditTracker.reattachDelayMilliseconds), execute: next)
        }
    }
}

// MARK: - 单文件本地编辑会话（沙箱写入 + 打开系统编辑器 + 监听 + 清理）

/// 把 `(ownerKind, ownerId, subpath)` 原件写入应用私有受管编辑沙箱并热监听系统编辑器保存回写。
///
/// 生命周期：`init` 落盘 0600（排除备份）并开始监听 → `openInDefaultEditor()` 唤起 Word/WPS/Pages →
/// 检测到真实字节 SHA-256 变化后主线程回调 `onExternalChange` → 用户同步回案卷库后 `acknowledgeSynced()` →
/// 结束或切换文件时 `endSession()` 取消监听、关闭 fd、删除沙箱目录。
@MainActor
public final class LocalDocumentEditSession {
    public let sessionID: UUID
    public let fileURL: URL
    public let sessionDirectory: URL
    public let ownerKind: String
    public let ownerID: Int
    public let subpath: String
    public let filename: String
    public private(set) var tracker: LocalDocumentEditTracker
    private let onExternalChange: @MainActor (LocalDocumentEditChange) -> Void
    private let onError: (@MainActor (String) -> Void)?
    private var watcher: LocalDocumentEditWatcher?
    private var isEnded = false

    public var state: LocalDocumentEditState { tracker.state }

    public init(
        account: String,
        ownerKind: String,
        ownerID: Int,
        subpath: String,
        filename: String,
        data: Data,
        serverBaseMTime: Double? = nil,
        baseDirectory: URL? = nil,
        onExternalChange: @escaping @MainActor (LocalDocumentEditChange) -> Void,
        onError: (@MainActor (String) -> Void)? = nil
    ) throws {
        let sessionID = UUID()
        let safeName = Self.safeFilename(filename)
        let directory = Self.sandboxRoot(baseDirectory: baseDirectory)
            .appending(path: Self.accountComponent(account))
            .appending(path: sessionID.uuidString)
        let fileURL = directory.appending(path: safeName)
        do {
            try Self.prepareDirectory(directory)
            try Self.writeSandboxFile(data, to: fileURL)
        } catch {
            try? FileManager.default.removeItem(at: directory)
            throw error
        }
        self.sessionID = sessionID
        self.fileURL = fileURL
        self.sessionDirectory = directory
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.subpath = subpath
        self.filename = safeName
        self.onExternalChange = onExternalChange
        self.onError = onError
        let digest = LocalDocumentEditTracker.sha256Hex(data)
        self.tracker = LocalDocumentEditTracker(
            state: LocalDocumentEditState(
                sessionID: sessionID,
                ownerKind: ownerKind,
                ownerID: ownerID,
                subpath: subpath,
                filename: safeName,
                serverBaseMTime: serverBaseMTime,
                initialSHA256: digest,
                observedSHA256: digest,
                lastObservedAt: Date()
            )
        )
        // 后台 DispatchSource 回调经 nonisolated static 再 Task { @MainActor in } 回到主线程（Swift 6 严格并发）。
        let watcher = LocalDocumentEditWatcher(path: fileURL.path) { [weak self] event in
            LocalDocumentEditSession.deliver(event, to: self)
        }
        do {
            try watcher.start()
        } catch {
            try? FileManager.default.removeItem(at: directory)
            throw error
        }
        self.watcher = watcher
    }

    /// 唤起系统默认编辑器（Microsoft Word / WPS / Pages）。
    public func openInDefaultEditor() {
        guard !isEnded else { return }
        _ = NSWorkspace.shared.open(fileURL)
    }

    /// 同步回案卷库成功后抬升基线，后续再编辑重新计为一次外部变更。
    public func acknowledgeSynced() {
        tracker.acknowledgeSynced()
    }

    /// 结束会话：取消 DispatchSource、关闭 fd（取消处理器内关闭）、删除沙箱目录。
    public func endSession() {
        guard !isEnded else { return }
        isEnded = true
        watcher?.cancel()
        watcher = nil
        tracker.markStopped()
        try? FileManager.default.removeItem(at: sessionDirectory)
    }

    /// Application Support/<bundle>/LiveEdit 根目录。
    public static func sandboxRoot(baseDirectory: URL? = nil) -> URL {
        let base = baseDirectory
            ?? URL.applicationSupportDirectory.appending(path: Bundle.main.bundleIdentifier ?? "top.xlaw.fachuan.mac")
        return base.appending(path: "LiveEdit")
    }

    /// 账号目录名只存 SHA-256 前 16 位十六进制，避免账号标识出现在本地路径中。
    static func accountComponent(_ account: String) -> String {
        let trimmed = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return "anonymous" }
        let digest = SHA256.hash(data: Data(trimmed.utf8)).map { String(format: "%02x", $0) }.joined()
        return String(digest.prefix(16))
    }

    /// 只取末段文件名并剔除路径分隔符 / 控制字符，防目录穿越。
    static func safeFilename(_ raw: String) -> String {
        let last = (raw as NSString).lastPathComponent
        let cleaned = last.components(separatedBy: CharacterSet(charactersIn: "/\\:\u{0000}")).joined()
        let trimmed = cleaned.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty || trimmed == "." || trimmed == ".." ? "document.txt" : trimmed
    }

    nonisolated private static func deliver(_ event: LocalDocumentEditEvent, to session: LocalDocumentEditSession?) {
        guard let session else { return }
        Task { @MainActor in session.process(event) }
    }

    private func process(_ event: LocalDocumentEditEvent) {
        guard !isEnded else { return }
        for action in tracker.receive(event) {
            switch action {
            case .readCurrentFile:
                refreshFromDisk()
            case .reattachAfterDelay:
                // 监听器自身按 150ms 延迟重挂，成功后以 `.reattached` 事件回调；这里只同步纯状态。
                break
            }
        }
        if case .watchFailed(let message) = event {
            onError?(message)
        }
    }

    private func refreshFromDisk() {
        do {
            let data = try Data(contentsOf: fileURL)
            if let change = tracker.recordObservedData(data) {
                onExternalChange(change)
            }
        } catch {
            tracker.recordError("读取本地编辑文件失败")
            onError?("读取本地编辑文件失败：\(error.localizedDescription)")
        }
    }

    private static func prepareDirectory(_ directory: URL) throws {
        let manager = FileManager.default
        try manager.createDirectory(at: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        try manager.setAttributes([.posixPermissions: 0o700], ofItemAtPath: directory.path)
        try applyBackupExclusion(to: directory)
    }

    private static func writeSandboxFile(_ data: Data, to url: URL) throws {
        try data.write(to: url, options: .atomic)
        try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        try applyBackupExclusion(to: url)
    }

    private static func applyBackupExclusion(to url: URL) throws {
        var target = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try target.setResourceValues(values)
    }
}
#endif
