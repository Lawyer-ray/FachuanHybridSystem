import Foundation

/// Dock 拖入 / Finder「打开方式」/ macOS Services / 粘贴附件共用的附件准入与读取。
///
/// 唯一白名单（`DraftAttachment.allowedExtensions`）、唯一体量上限（`DraftAttachment.maxBytes`）、
/// 唯一 MIME 表，以及可读的逐条拒绝原因（被拒的附件必须说出原因，不能静默跳过）。
public enum AttachmentIntake {
    public static let maxCount = 10
    public static let maxBytes = DraftAttachment.maxBytes
    public static let maxBytesText = "20MB"

    public struct Result: Equatable, Sendable {
        public let loaded: [OutgoingAttachment]
        public let rejected: [String]

        public init(loaded: [OutgoingAttachment], rejected: [String]) {
            self.loaded = loaded
            self.rejected = rejected
        }
    }

    /// 读取 LaunchServices 投递的 `file://` 或用户选择器返回的文件/目录；
    /// 拖入目录时安全展开其中的常规文件（跳隐藏文件与符号链接），超出 `maxCount` 截断并说明原因。
    public static func load(from urls: [URL]) -> Result {
        guard !urls.isEmpty else { return Result(loaded: [], rejected: []) }
        var expanded: [URL] = []
        var rejected: [String] = []
        for url in urls {
            guard url.isFileURL else {
                rejected.append("仅支持本地文件")
                continue
            }
            let scoped = url.startAccessingSecurityScopedResource()
            var isDir: ObjCBool = false
            let exists = FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir)
            if exists && isDir.boolValue {
                let enumerator = FileManager.default.enumerator(
                    at: url,
                    includingPropertiesForKeys: [.isRegularFileKey, .isSymbolicLinkKey],
                    options: [.skipsHiddenFiles, .skipsPackageDescendants]
                )
                while let child = enumerator?.nextObject() as? URL {
                    if let vals = try? child.resourceValues(forKeys: [.isRegularFileKey, .isSymbolicLinkKey]),
                       vals.isRegularFile == true, vals.isSymbolicLink != true {
                        expanded.append(child)
                        if expanded.count > maxCount { break }
                    }
                }
                if scoped { url.stopAccessingSecurityScopedResource() }
            } else {
                if scoped { url.stopAccessingSecurityScopedResource() }
                expanded.append(url)
            }
        }
        var loaded: [OutgoingAttachment] = []
        if expanded.count > maxCount {
            rejected.append("一次最多添加 \(maxCount) 个附件，多余文件已忽略。")
        }
        for url in expanded.prefix(maxCount) {
            let filename = url.lastPathComponent
            guard !filename.isEmpty else {
                rejected.append("无法读取文件")
                continue
            }
            let ext = url.pathExtension.lowercased()
            guard DraftAttachment.allowedExtensions.contains(ext) else {
                rejected.append("\(filename)：不支持的格式")
                continue
            }
            let scoped = url.startAccessingSecurityScopedResource()
            defer { if scoped { url.stopAccessingSecurityScopedResource() } }
            if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize), size > maxBytes {
                rejected.append("\(filename)：超过 \(maxBytesText)")
                continue
            }
            guard let data = try? Data(contentsOf: url), !data.isEmpty, data.count <= maxBytes else {
                rejected.append("\(filename)：无法读取或超过 \(maxBytesText)")
                continue
            }
            loaded.append(OutgoingAttachment(filename: filename, mime: mime(forExtension: ext), data: data))
        }
        return Result(loaded: loaded, rejected: rejected)
    }

    public static func mime(forExtension ext: String) -> String {
        switch ext.lowercased() {
        case "pdf": return "application/pdf"
        case "docx": return "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        case "doc": return "application/msword"
        case "png": return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "tif", "tiff": return "image/tiff"
        case "txt": return "text/plain"
        default: return "application/octet-stream"
        }
    }
}
