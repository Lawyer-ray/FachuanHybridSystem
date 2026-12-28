import Foundation
import UniformTypeIdentifiers

/// 分享入口提取出的单个受支持文件（尚未落盘，仅内存态）。
public struct ShareExtractedFile: Equatable, Sendable {
    public let data: Data
    public let filename: String
    public let mime: String

    public init(data: Data, filename: String, mime: String) {
        self.data = data
        self.filename = filename
        self.mime = mime
    }
}

/// `NSItemProvider` 异步提取结果：纯文本、链接、受支持文件与被拒原因。
public struct ShareExtractedPayload: Equatable, Sendable {
    public let text: String?
    public let urls: [URL]
    public let files: [ShareExtractedFile]
    public let rejected: [String]

    public init(
        text: String? = nil,
        urls: [URL] = [],
        files: [ShareExtractedFile] = [],
        rejected: [String] = []
    ) {
        self.text = text
        self.urls = urls
        self.files = files
        self.rejected = rejected
    }

    /// 主 App 交接用的纯文本：正文 + 链接逐行合并（链接不丢失，且不自动发送）。
    public var mergedText: String? {
        let parts = ([text] + urls.map(\.absoluteString))
            .compactMap { $0?.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: "\n")
    }
}

/// iOS Share Extension / macOS Share Extension / Finder 快速操作共用的 `NSItemProvider` 提取器：
/// 仅接受 `.pdf / .docx / .doc / .png / .jpeg / .tiff / .plainText / .url` 与 50MB 上限；
/// 外部文件名一律经 `AppGroupHandoff.sanitizedFilename` 清洗后才进入暂存与拒绝原因。
public enum ShareItemExtractor {
    /// 单文件体量上限（与法院短信客户材料直投口径一致）。
    public static let maxBytes = 50 * 1024 * 1024
    public static let maxBytesText = "50MB"
    /// 扩展名白名单唯一来源（与输入框附件一致）。
    public static let allowedExtensions = DraftAttachment.allowedExtensions

    private struct SupportedFileType {
        let type: UTType
        let defaultExtension: String
    }

    private static let supportedFileTypes: [SupportedFileType] = {
        var entries: [SupportedFileType] = [
            SupportedFileType(type: .pdf, defaultExtension: "pdf"),
            SupportedFileType(type: .png, defaultExtension: "png"),
            SupportedFileType(type: .jpeg, defaultExtension: "jpg"),
            SupportedFileType(type: .tiff, defaultExtension: "tiff"),
        ]
        if let docx = UTType(filenameExtension: "docx") {
            entries.append(SupportedFileType(type: docx, defaultExtension: "docx"))
        }
        if let doc = UTType(filenameExtension: "doc") {
            entries.append(SupportedFileType(type: doc, defaultExtension: "doc"))
        }
        return entries
    }()

    /// 单文件准入结果（单测可直接调用 `validate`）。
    enum ValidationOutcome: Equatable {
        case accepted(ShareExtractedFile)
        case rejected(String)
    }

    private struct ProviderOutcome: Sendable {
        var text: String?
        var url: URL?
        var file: ShareExtractedFile?
        var rejected: [String] = []
    }

    /// 从 `NSExtensionItem` 集合提取（iOS / macOS 扩展入口）：合并 `attributedContentText` 与 provider 载荷。
    public static func extract(from items: [NSExtensionItem]) async -> ShareExtractedPayload {
        let providers = items.flatMap { $0.attachments ?? [] }
        let attributed = items
            .compactMap { $0.attributedContentText?.string }
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        let payload = await extract(from: providers)
        let merged = attributed + [payload.text].compactMap { $0 }
        let text = merged
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
            .joined(separator: "\n")
        return ShareExtractedPayload(
            text: text.isEmpty ? nil : text,
            urls: payload.urls,
            files: payload.files,
            rejected: payload.rejected
        )
    }

    /// 从 provider 集合提取：空输入返回空载荷；单项失败不影响其它项，失败原因写入 `rejected`。
    public static func extract(from providers: [NSItemProvider]) async -> ShareExtractedPayload {
        var texts: [String] = []
        var urls: [URL] = []
        var files: [ShareExtractedFile] = []
        var rejected: [String] = []

        for provider in providers {
            let outcome = await extract(from: provider)
            if let text = outcome.text { texts.append(text) }
            if let url = outcome.url { urls.append(url) }
            if let file = outcome.file { files.append(file) }
            rejected.append(contentsOf: outcome.rejected)
        }

        let mergedText = texts
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
            .joined(separator: "\n")
        return ShareExtractedPayload(
            text: mergedText.isEmpty ? nil : mergedText,
            urls: urls,
            files: files,
            rejected: rejected
        )
    }

    private static func extract(from provider: NSItemProvider) async -> ProviderOutcome {
        for entry in supportedFileTypes
        where provider.hasItemConformingToTypeIdentifier(entry.type.identifier) {
            let filename = normalizedFilename(
                suggestedName: provider.suggestedName,
                defaultExtension: entry.defaultExtension
            )
            let data = await loadData(from: provider, typeIdentifier: entry.type.identifier)
            if let data {
                switch validate(data: data, filename: filename) {
                case .accepted(let file):
                    return ProviderOutcome(file: file)
                case .rejected(let reason):
                    return ProviderOutcome(rejected: [reason])
                }
            }
            if let fileOutcome = await loadFileURLFallback(from: provider) {
                return fileOutcome
            }
            if case .rejected(let reason) = validate(data: nil, filename: filename) {
                return ProviderOutcome(rejected: [reason])
            }
            return ProviderOutcome()
        }

        if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) {
            return await loadFileURLFallback(from: provider)
                ?? ProviderOutcome(rejected: ["无法读取文件"])
        }

        if provider.hasItemConformingToTypeIdentifier(UTType.plainText.identifier) {
            let raw = await loadString(from: provider)
            let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            return trimmed.isEmpty ? ProviderOutcome() : ProviderOutcome(text: trimmed)
        }

        if provider.hasItemConformingToTypeIdentifier(UTType.url.identifier) {
            guard let url = await loadURL(from: provider) else {
                return ProviderOutcome(rejected: ["无法读取链接"])
            }
            if url.isFileURL {
                return fileOutcome(for: url)
            }
            return ProviderOutcome(url: url)
        }

        return ProviderOutcome()
    }

    /// provider 声明了受支持文档类型但数据表示读取失败时，允许回退到本地 `file://` 读取。
    private static func loadFileURLFallback(from provider: NSItemProvider) async -> ProviderOutcome? {
        guard provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier) else { return nil }
        guard let url = await loadURL(from: provider), url.isFileURL else { return nil }
        return fileOutcome(for: url)
    }

    private static func fileOutcome(for url: URL) -> ProviderOutcome {
        guard url.isFileURL else { return ProviderOutcome() }
        let filename = AppGroupHandoff.sanitizedFilename(url.lastPathComponent)
        let ext = URL(fileURLWithPath: filename).pathExtension.lowercased()
        guard allowedExtensions.contains(ext) else {
            return ProviderOutcome(rejected: ["\(filename)：不支持的格式"])
        }
        let scoped = url.startAccessingSecurityScopedResource()
        defer { if scoped { url.stopAccessingSecurityScopedResource() } }
        if let size = (try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize),
           let reason = sizeRejection(byteCount: size, filename: filename) {
            return ProviderOutcome(rejected: [reason])
        }
        let data = try? Data(contentsOf: url)
        switch validate(data: data, filename: filename) {
        case .accepted(let file):
            return ProviderOutcome(file: file)
        case .rejected(let reason):
            return ProviderOutcome(rejected: [reason])
        }
    }

    /// 单文件准入（单测入口）：清洗后的文件名必须命中原生扩展名白名单，且数据非空、不超过 50MB。
    static func validate(data: Data?, filename: String) -> ValidationOutcome {
        let cleaned = AppGroupHandoff.sanitizedFilename(filename)
        let ext = URL(fileURLWithPath: cleaned).pathExtension.lowercased()
        guard allowedExtensions.contains(ext) else {
            return .rejected("\(cleaned)：不支持的格式")
        }
        guard let data else {
            return .rejected("\(cleaned)：无法读取或超过 \(maxBytesText)")
        }
        if let reason = sizeRejection(byteCount: data.count, filename: cleaned) {
            return .rejected(reason)
        }
        return .accepted(ShareExtractedFile(
            data: data,
            filename: cleaned,
            mime: AttachmentIntake.mime(forExtension: ext)
        ))
    }

    /// 体量校验（单测入口）：0 字节与超过 50MB 均拒绝并给出可读原因。
    static func sizeRejection(byteCount: Int, filename: String) -> String? {
        let cleaned = AppGroupHandoff.sanitizedFilename(filename)
        if byteCount <= 0 {
            return "\(cleaned)：无法读取或超过 \(maxBytesText)"
        }
        if byteCount > maxBytes {
            return "\(cleaned)：超过 \(maxBytesText)"
        }
        return nil
    }

    /// 统一产出安全文件名（单测入口）：先经 `AppGroupHandoff.sanitizedFilename` 去掉目录与控制字符，
    /// 缺失或非白名单扩展名时补默认扩展名；绝不信任外部 `suggestedName`。
    static func normalizedFilename(
        suggestedName: String?,
        defaultExtension: String,
        fallbackSeed: Int = Int(Date().timeIntervalSince1970)
    ) -> String {
        let raw = suggestedName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let base = raw.isEmpty ? "shared-\(fallbackSeed)" : raw
        let cleaned = AppGroupHandoff.sanitizedFilename(base)
        let ext = URL(fileURLWithPath: cleaned).pathExtension.lowercased()
        if ext.isEmpty || !allowedExtensions.contains(ext) {
            return "\(cleaned).\(defaultExtension)"
        }
        return cleaned
    }

    private static func loadData(from provider: NSItemProvider, typeIdentifier: String) async -> Data? {
        await withCheckedContinuation { continuation in
            Self.loadRawData(from: provider, typeIdentifier: typeIdentifier) { data in
                continuation.resume(returning: data)
            }
        }
    }

    private static func loadURL(from provider: NSItemProvider) async -> URL? {
        await withCheckedContinuation { continuation in
            Self.loadObjectURL(from: provider) { url in
                continuation.resume(returning: url)
            }
        }
    }

    private static func loadString(from provider: NSItemProvider) async -> String? {
        await withCheckedContinuation { continuation in
            Self.loadObjectString(from: provider) { text in
                continuation.resume(returning: text)
            }
        }
    }

    nonisolated private static func loadObjectURL(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (URL?) -> Void
    ) {
        provider.loadObject(ofClass: NSURL.self) { item, _ in
            completion(item as? URL)
        }
    }

    nonisolated private static func loadObjectString(
        from provider: NSItemProvider,
        completion: @escaping @Sendable (String?) -> Void
    ) {
        provider.loadObject(ofClass: NSString.self) { item, _ in
            completion(item as? String)
        }
    }

    nonisolated private static func loadRawData(
        from provider: NSItemProvider,
        typeIdentifier: String,
        completion: @escaping @Sendable (Data?) -> Void
    ) {
        provider.loadDataRepresentation(forTypeIdentifier: typeIdentifier) { data, _ in
            completion(data)
        }
    }
}
