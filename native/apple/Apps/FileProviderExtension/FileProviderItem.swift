#if os(macOS)
import FileProvider
import Foundation
import UniformTypeIdentifiers
import FachuanKit

/// `NSFileProviderItem` 实现：把访达条目映射为 `FileProviderItemIdentifier` + 展示元数据。
///
/// 所有属性不可变（`let`），由扩展在枚举 / 下载 / 上传回执处一次性构造。
final class FileProviderItem: NSObject, NSFileProviderItem {
    let itemIdentifier: NSFileProviderItemIdentifier
    let parentItemIdentifier: NSFileProviderItemIdentifier
    let filename: String
    let contentType: UTType
    let capabilities: NSFileProviderItemCapabilities
    let documentSize: NSNumber?
    let contentModificationDate: Date?
    let isUploaded: Bool
    let isDownloaded: Bool
    let itemVersion: NSFileProviderItemVersion
    let userInfo: [AnyHashable: Any]?

    init(
        identifier: FileProviderItemIdentifier,
        parent: FileProviderItemIdentifier,
        filename: String,
        contentType: UTType,
        capabilities: NSFileProviderItemCapabilities,
        documentSize: NSNumber? = nil,
        contentModificationDate: Date? = nil,
        isUploaded: Bool = true,
        isDownloaded: Bool = true,
        contentVersion: Data = Data("v0".utf8),
        itemVersion: NSFileProviderItemVersion? = nil,
        userInfo: [AnyHashable: Any]? = nil
    ) {
        self.itemIdentifier = identifier.systemIdentifier
        self.parentItemIdentifier = parent.systemIdentifier
        self.filename = filename
        self.contentType = contentType
        self.capabilities = capabilities
        self.documentSize = documentSize
        self.contentModificationDate = contentModificationDate
        self.isUploaded = isUploaded
        self.isDownloaded = isDownloaded
        self.itemVersion = itemVersion ?? NSFileProviderItemVersion(
            contentVersion: contentVersion,
            metadataVersion: Data("m1".utf8)
        )
        self.userInfo = userInfo
        super.init()
    }

    static func contentType(forFilename filename: String, isDirectory: Bool) -> UTType {
        if isDirectory { return .folder }
        let ext = (filename as NSString).pathExtension
        guard !ext.isEmpty, let type = UTType(filenameExtension: ext) else { return .data }
        return type
    }
}

// MARK: - 条目构造

extension FileProviderItem {
    static func root() -> FileProviderItem {
        FileProviderItem(
            identifier: .rootContainer,
            parent: .rootContainer,
            filename: FileProviderExtensionConfiguration.domainDisplayName,
            contentType: .folder,
            capabilities: [.allowsContentEnumerating],
            contentVersion: Data("root".utf8),
            userInfo: ["fachuan.kind": "root"]
        )
    }

    static func section(identifier: FileProviderItemIdentifier, filename: String) -> FileProviderItem {
        FileProviderItem(
            identifier: identifier,
            parent: .rootContainer,
            filename: filename,
            contentType: .folder,
            capabilities: [.allowsContentEnumerating],
            contentVersion: Data("section:\(identifier.rawValue)".utf8),
            userInfo: ["fachuan.kind": "section"]
        )
    }

    /// 合同 / 案件绑定文件夹（`contract:<id>` / `case:<id>`）。
    static func ownerFolder(
        kind: WorkspaceOwnerKind,
        ownerID: Int,
        filename: String
    ) -> FileProviderItem {
        let identifier = containerIdentifier(kind: kind, ownerID: ownerID, subpath: "")
        let parent: FileProviderItemIdentifier = kind == .contract ? .contractsSection : .casesSection
        return FileProviderItem(
            identifier: identifier,
            parent: parent,
            filename: filename.isEmpty ? "\(kind == .contract ? "合同" : "案件") \(ownerID)" : filename,
            contentType: .folder,
            capabilities: [.allowsContentEnumerating, .allowsAddingSubItems],
            contentVersion: Data("folder:\(identifier.rawValue)".utf8),
            userInfo: ["fachuan.kind": kind.rawValue, "fachuan.ownerId": ownerID]
        )
    }

    /// `folder-entries.folders` 中的一层子目录。
    static func folderEntry(
        kind: WorkspaceOwnerKind,
        ownerID: Int,
        parent: FileProviderItemIdentifier,
        entry: FolderEntry
    ) -> FileProviderItem? {
        guard let subpath = DocumentKey.trustedSubpath(entry.subpath), subpath == entry.subpath,
              let filename = safeEntryName(entry.name, fallbackSubpath: subpath) else { return nil }
        let identifier = FileProviderItemIdentifier.file(ownerKind: kind, ownerID: ownerID, subpath: subpath)
        return FileProviderItem(
            identifier: identifier,
            parent: parent,
            filename: filename,
            contentType: .folder,
            capabilities: [.allowsContentEnumerating, .allowsAddingSubItems],
            contentVersion: Data("folder:\(identifier.rawValue)".utf8),
            userInfo: fileUserInfo(kind: kind, ownerID: ownerID)
        )
    }

    /// `folder-entries.files` 中的一层文件。
    static func fileEntry(
        kind: WorkspaceOwnerKind,
        ownerID: Int,
        parent: FileProviderItemIdentifier,
        entry: FolderFileEntry
    ) -> FileProviderItem? {
        guard let subpath = DocumentKey.trustedSubpath(entry.subpath), subpath == entry.subpath,
              let filename = safeEntryName(entry.name, fallbackSubpath: subpath) else { return nil }
        let identifier = FileProviderItemIdentifier.file(ownerKind: kind, ownerID: ownerID, subpath: subpath)
        let modified = FileProviderDateParser.serverModifiedAt(entry.modifiedAt)
        return FileProviderItem(
            identifier: identifier,
            parent: parent,
            filename: filename,
            contentType: contentType(forFilename: filename, isDirectory: false),
            capabilities: [.allowsReading, .allowsWriting, .allowsDeleting],
            documentSize: NSNumber(value: max(0, entry.size)),
            contentModificationDate: modified,
            contentVersion: FileProviderContentVersion.make(epoch: modified?.timeIntervalSince1970),
            userInfo: fileUserInfo(kind: kind, ownerID: ownerID)
        )
    }

    /// `fetchContents` 回传的物化文件元数据：`contentVersion` 取 `Last-Modified` / `ETag`。
    static func downloadedFile(
        kind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String,
        filename: String,
        byteCount: Int,
        lastModified: String?,
        etag: String?
    ) -> FileProviderItem {
        let identifier = FileProviderItemIdentifier.file(ownerKind: kind, ownerID: ownerID, subpath: subpath)
        let parent = identifier.parentIdentifier ?? containerIdentifier(kind: kind, ownerID: ownerID, subpath: "")
        return FileProviderItem(
            identifier: identifier,
            parent: parent,
            filename: filename,
            contentType: contentType(forFilename: filename, isDirectory: false),
            capabilities: [.allowsReading, .allowsWriting, .allowsDeleting],
            documentSize: NSNumber(value: byteCount),
            contentModificationDate: FileProviderDateParser.httpDate(lastModified),
            contentVersion: FileProviderContentVersion.make(lastModified: lastModified, etag: etag),
            userInfo: fileUserInfo(kind: kind, ownerID: ownerID)
        )
    }

    /// 上传成功（`folder-save` / `folder-upload`）后返回的服务端条目。
    static func savedFile(
        kind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String,
        filename: String,
        byteCount: Int,
        modifiedAt: Date
    ) -> FileProviderItem {
        let identifier = FileProviderItemIdentifier.file(ownerKind: kind, ownerID: ownerID, subpath: subpath)
        let parent = identifier.parentIdentifier ?? containerIdentifier(kind: kind, ownerID: ownerID, subpath: "")
        return FileProviderItem(
            identifier: identifier,
            parent: parent,
            filename: filename.isEmpty ? (subpath as NSString).lastPathComponent : filename,
            contentType: contentType(forFilename: filename, isDirectory: false),
            capabilities: [.allowsReading, .allowsWriting, .allowsDeleting],
            documentSize: NSNumber(value: byteCount),
            contentModificationDate: modifiedAt,
            contentVersion: FileProviderContentVersion.make(epoch: modifiedAt.timeIntervalSince1970),
            userInfo: fileUserInfo(kind: kind, ownerID: ownerID)
        )
    }

    /// 409 冲突已另存副本后，原条目回落到服务端版本（`shouldFetchContent = true` 触发重新下载）。
    static func originalAfterConflict(
        item: NSFileProviderItem,
        identifier: FileProviderItemIdentifier,
        baseVersion: NSFileProviderItemVersion
    ) -> FileProviderItem {
        let parent = FileProviderItemIdentifier(systemIdentifier: item.parentItemIdentifier)
            ?? identifier.parentIdentifier
            ?? .rootContainer
        return FileProviderItem(
            identifier: identifier,
            parent: parent,
            filename: item.filename,
            contentType: contentType(forFilename: item.filename, isDirectory: false),
            capabilities: [.allowsReading, .allowsWriting, .allowsDeleting],
            documentSize: item.documentSize ?? nil,
            contentModificationDate: item.contentModificationDate ?? nil,
            itemVersion: baseVersion,
            userInfo: nil
        )
    }

    static func containerIdentifier(
        kind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String
    ) -> FileProviderItemIdentifier {
        if subpath.isEmpty {
            return kind == .contract ? .contract(ownerID) : .caseFolder(ownerID)
        }
        return .file(ownerKind: kind, ownerID: ownerID, subpath: subpath)
    }

    private static func fileUserInfo(kind: WorkspaceOwnerKind, ownerID: Int) -> [AnyHashable: Any] {
        // 不回写子路径/文件名：identifiers 已按契约编码，userInfo 只留非敏感归属。
        ["fachuan.kind": "file", "fachuan.ownerKind": kind.rawValue, "fachuan.ownerId": ownerID]
    }

    private static func safeEntryName(_ raw: String, fallbackSubpath: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        let fallback = (fallbackSubpath as NSString).lastPathComponent
        let name = trimmed.isEmpty ? fallback : raw
        guard !name.isEmpty, name != ".", name != "..",
              !name.contains("/"), !name.contains("\\"),
              !name.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) else {
            return nil
        }
        return name
    }
}
#endif
