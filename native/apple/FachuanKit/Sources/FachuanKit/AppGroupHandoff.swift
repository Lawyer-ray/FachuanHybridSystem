import Foundation

/// App Group 跨扩展交接（iOS Share Extension / macOS Services → 主 App）。
///
/// 共享扩展将用户从微信/邮件/Safari 分享的文本或材料暂存到 App Group 私有目录，
/// 通过 `fachuan://share-intake/<batchID>` 唤起主 App，主 App 导入草稿后立即销毁暂存批次。
public enum AppGroupHandoff {
    /// iOS App Group 标识保持 `group.top.xlaw.fachuan` 不变。
    public static let suiteName = "group.top.xlaw.fachuan"
    /// macOS 宿主与扩展 Info.plist 的 App Group 标识键（值为 `$(TeamIdentifierPrefix)top.xlaw.fachuan`）。
    public static let appGroupIdentifierInfoPlistKey = "FachuanAppGroupIdentifier"
    public static let inboxFolderName = "SharedInbox"

    /// 分享入口（Share Extension / Finder 快速操作）在归属确认小窗里选择的落点。
    public enum ShareBatchDestination: String, Codable, Equatable, Sendable {
        case activeCase
        case newChatDraft
        case courtSmsMaterial
    }

    /// 当前进程实际使用的 App Group 标识：
    /// - iOS：既有 `suiteName`；
    /// - macOS：必须从 `Bundle.main` 的 `FachuanAppGroupIdentifier` 读取
    ///   （`$(TeamIdentifierPrefix)top.xlaw.fachuan`），缺失/空白/`group.*` 一律 nil（fail-closed）。
    public static var effectiveSuiteName: String? {
        effectiveSuiteName(
            infoPlistValue: Bundle.main.object(forInfoDictionaryKey: appGroupIdentifierInfoPlistKey) as? String
        )
    }

    /// 平台分流纯函数（单测入口）。
    static func effectiveSuiteName(infoPlistValue: String?) -> String? {
        #if os(iOS)
        return suiteName
        #elseif os(macOS)
        guard let raw = infoPlistValue?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty,
              !raw.lowercased().hasPrefix("group."),
              !raw.contains("/") else { return nil }
        return raw
        #else
        _ = infoPlistValue
        return nil
        #endif
    }

    public struct SharedFileItem: Codable, Equatable, Sendable {
        public let storedName: String
        public let originalFilename: String
        public let mime: String
        public let byteCount: Int

        public init(storedName: String, originalFilename: String, mime: String, byteCount: Int) {
            self.storedName = storedName
            self.originalFilename = originalFilename
            self.mime = mime
            self.byteCount = byteCount
        }
    }

    public struct SharedBatchManifest: Codable, Equatable, Sendable {
        public let batchID: String
        public let createdAt: Date
        public let text: String?
        public let files: [SharedFileItem]
        public let destination: ShareBatchDestination?

        public init(
            batchID: String,
            createdAt: Date = Date(),
            text: String?,
            files: [SharedFileItem],
            destination: ShareBatchDestination? = nil
        ) {
            self.batchID = batchID
            self.createdAt = createdAt
            self.text = text
            self.files = files
            self.destination = destination
        }
    }

    public struct LoadedBatch: Sendable {
        public let batchID: String
        public let text: String?
        public let attachments: [OutgoingAttachment]
        public let destination: ShareBatchDestination?

        public init(
            batchID: String,
            text: String?,
            attachments: [OutgoingAttachment],
            destination: ShareBatchDestination? = nil
        ) {
            self.batchID = batchID
            self.text = text
            self.attachments = attachments
            self.destination = destination
        }
    }

    /// 校验容器 URL 当前是否真实可写。
    ///
    /// Apple 文档：macOS 上即使 App Group 无效，`containerURL(forSecurityApplicationGroupIdentifier:)`
    /// 仍会返回预期形态的非 nil URL；只判 nil 会把配置错误静默当成成功。因此 macOS 必须验证目录存在且可写。
    public static func isUsableContainer(_ url: URL) -> Bool {
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: url.path, isDirectory: &isDirectory),
              isDirectory.boolValue else { return false }
        return FileManager.default.isWritableFile(atPath: url.path)
    }

    public static func defaultContainerURL() -> URL? {
        guard let identifier = effectiveSuiteName,
              let url = FileManager.default.containerURL(forSecurityApplicationGroupIdentifier: identifier) else {
            return nil
        }
        #if os(macOS)
        // macOS 上即使 App Group 无效，containerURL 仍可能返回非 nil URL；必须验证目录真实可写。
        guard isUsableContainer(url) else { return nil }
        #endif
        return url
    }

    /// 校验批次 ID 仅允许 UUID / 字母数字与连字符，杜绝目录穿越。
    public static func isValidBatchID(_ id: String) -> Bool {
        guard !id.isEmpty, id.count <= 64 else { return false }
        return id.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "-") }
    }

    /// 清洗文件名：仅保留末段且去除控制字符。
    public static func sanitizedFilename(_ raw: String) -> String {
        let base = URL(fileURLWithPath: raw).lastPathComponent
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "\\", with: "_")
            .replacingOccurrences(of: "\0", with: "")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if base.isEmpty || base == "." || base == ".." {
            return "shared-file.bin"
        }
        return base
    }

    /// 把目录/文件标记为不进 iCloud / iTunes 备份（C-13）：分享暂存含用户从微信/邮件/文件
    /// 分享的合同正文与附件原件，不得随设备备份外流到云端。
    private static func excludeFromBackup(_ url: URL) {
        var mutable = url
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? mutable.setResourceValues(values)
    }

    /// 收紧目录权限为 `0700`（`createDirectory` 的 attributes 对已存在目录不生效，必须显式再设）。
    private static func restrictDirectory(_ url: URL) {
        try? FileManager.default.setAttributes([.posixPermissions: 0o700], ofItemAtPath: url.path)
        excludeFromBackup(url)
    }

    /// 写入后收紧单个暂存文件（C-13）：`0600` + 排除备份；iOS 另加 `.completeFileProtection`
    /// （写入时已带，这里再显式设一次防止 `.atomic` 重命名后丢失保护类）。
    private static func protectStagedFile(_ url: URL) {
        try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
        #if os(iOS)
        try? FileManager.default.setAttributes(
            [.protectionKey: FileProtectionType.complete],
            ofItemAtPath: url.path
        )
        #endif
        excludeFromBackup(url)
    }

    /// 扩展侧写入一个共享批次，返回可传入 `fachuan://share-intake/<batchID>` 的批次 ID。
    @discardableResult
    public static func stageBatch(
        text: String?,
        attachments: [OutgoingAttachment],
        destination: ShareBatchDestination? = nil,
        containerURL: URL? = defaultContainerURL()
    ) throws -> String {
        guard let root = containerURL else {
            throw CocoaError(.fileNoSuchFile)
        }
        let batchID = UUID().uuidString.lowercased()
        let inbox = root.appending(path: inboxFolderName, directoryHint: .isDirectory)
        let dir = inbox.appending(path: batchID, directoryHint: .isDirectory)
        try FileManager.default.createDirectory(
            at: inbox,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        restrictDirectory(inbox)
        try FileManager.default.createDirectory(
            at: dir,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: 0o700]
        )
        restrictDirectory(dir)

        var items: [SharedFileItem] = []
        for (idx, att) in attachments.prefix(10).enumerated() {
            // 分享入口按 50MB 准入（见 ShareItemExtractor）；输入框附件仍保持 20MB 上限。
            guard !att.data.isEmpty, att.data.count <= ShareItemExtractor.maxBytes else { continue }
            let cleanName = sanitizedFilename(att.filename)
            let ext = URL(fileURLWithPath: cleanName).pathExtension.lowercased()
            guard ext.isEmpty || DraftAttachment.allowedExtensions.contains(ext) else { continue }
            let stored = "item-\(idx)-\(UUID().uuidString.prefix(8))"
            let fileURL = dir.appending(path: stored)
            #if os(iOS)
            try att.data.write(to: fileURL, options: [.atomic, .completeFileProtection])
            #else
            try att.data.write(to: fileURL, options: [.atomic])
            #endif
            protectStagedFile(fileURL)
            items.append(SharedFileItem(
                storedName: stored,
                originalFilename: cleanName,
                mime: att.mime,
                byteCount: att.data.count
            ))
        }

        let trimmedText = text?.trimmingCharacters(in: .whitespacesAndNewlines)
        let manifest = SharedBatchManifest(
            batchID: batchID,
            text: (trimmedText?.isEmpty == false) ? trimmedText : nil,
            files: items,
            destination: destination
        )
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        let data = try encoder.encode(manifest)
        let manifestURL = dir.appending(path: "manifest.json")
        #if os(iOS)
        try data.write(to: manifestURL, options: [.atomic, .completeFileProtection])
        #else
        try data.write(to: manifestURL, options: [.atomic])
        #endif
        protectStagedFile(manifestURL)
        return batchID
    }

    /// 主 App 读取并立即销毁指定批次（一次消费，不残留敏感材料）。
    public static func consumeBatch(
        batchID: String,
        containerURL: URL? = defaultContainerURL()
    ) -> LoadedBatch? {
        guard isValidBatchID(batchID), let root = containerURL else { return nil }
        let dir = root
            .appending(path: inboxFolderName, directoryHint: .isDirectory)
            .appending(path: batchID, directoryHint: .isDirectory)
        defer { try? FileManager.default.removeItem(at: dir) }

        let manifestURL = dir.appending(path: "manifest.json")
        guard let manifestData = try? Data(contentsOf: manifestURL) else { return nil }
        let decoder = JSONDecoder()
        decoder.dateDecodingStrategy = .iso8601
        guard let manifest = try? decoder.decode(SharedBatchManifest.self, from: manifestData) else {
            return nil
        }

        var loaded: [OutgoingAttachment] = []
        for item in manifest.files {
            guard !item.storedName.contains("/"), !item.storedName.contains("..") else { continue }
            let fileURL = dir.appending(path: item.storedName)
            guard let data = try? Data(contentsOf: fileURL),
                  !data.isEmpty,
                  data.count <= ShareItemExtractor.maxBytes else { continue }
            loaded.append(OutgoingAttachment(
                filename: sanitizedFilename(item.originalFilename),
                mime: item.mime,
                data: data
            ))
        }
        return LoadedBatch(
            batchID: manifest.batchID,
            text: manifest.text,
            attachments: loaded,
            destination: manifest.destination
        )
    }

    /// 清理超过 24 小时未被消费的过期共享批次。
    public static func purgeExpired(
        olderThan seconds: TimeInterval = 86_400,
        containerURL: URL? = defaultContainerURL()
    ) {
        guard let root = containerURL else { return }
        let inbox = root.appending(path: inboxFolderName, directoryHint: .isDirectory)
        guard let children = try? FileManager.default.contentsOfDirectory(
            at: inbox,
            includingPropertiesForKeys: [.contentModificationDateKey]
        ) else { return }
        let cutoff = Date().addingTimeInterval(-seconds)
        for child in children {
            let values = try? child.resourceValues(forKeys: [.contentModificationDateKey])
            if let modified = values?.contentModificationDate, modified < cutoff {
                try? FileManager.default.removeItem(at: child)
            }
        }
        excludeFromBackup(inbox)
    }

    /// 清空全部未消费的共享批次（C-13）：登录切换 / 退登时调用，旧账号遗留的
    /// 分享暂存不得被下一个账号读取，也不得长期留在 App Group 容器里。
    public static func purgeAll(containerURL: URL? = defaultContainerURL()) {
        guard let root = containerURL else { return }
        let inbox = root.appending(path: inboxFolderName, directoryHint: .isDirectory)
        guard let children = try? FileManager.default.contentsOfDirectory(
            at: inbox,
            includingPropertiesForKeys: nil
        ) else { return }
        for child in children {
            try? FileManager.default.removeItem(at: child)
        }
    }
}
