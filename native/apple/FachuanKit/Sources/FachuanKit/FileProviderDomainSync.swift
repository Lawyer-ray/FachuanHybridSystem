import Foundation

/// MAC-09：访达「法穿案卷」云盘的纯值协议层（仅依赖 Foundation，iOS / macOS 均可单测）。
///
/// 本文件只描述 Domain / ItemIdentifier 编码、冲突决策、Domain 生命周期与上传计划，
/// 不引用 FileProvider / AppKit；`NSFileProviderReplicatedExtension` 的系统类型映射
/// 放在 macOS 扩展目标内。

// MARK: - 配置与 Domain 标识

/// 扩展与主 App 共用的只读配置（Domain 开关由主 App 控制，默认关闭）。
public enum FileProviderExtensionConfiguration {
    /// 与 `FachuanFileProvider` 扩展 Bundle ID 一致。
    public static let domainIdentifier = "top.xlaw.fachuan.mac.fileprovider"
    /// 访达侧边栏「位置」中展示的域名。
    public static let domainDisplayName = "法穿案卷"
    /// 根容器下两个一级目录的展示名。
    public static let contractsSectionName = "项目（委托合同）"
    public static let casesSectionName = "案件（诉讼/非诉）"
    /// 与后端 `BoundFolderBrowseService.MAX_UPLOAD_BYTES` 及 `APIClient.getRaw` 同口径。
    public static let maxUploadBytes = FileProviderUploadPlan.maxBytes
    /// 主 App 写入 App Group UserDefaults 的部署地址键（缺省回落正式站）。
    public static let apiBaseURLDefaultsKey = "fachuan.fileprovider.apiBaseURL"
}

/// Domain 标识符：只接受非空、无路径/控制字符、且不是裸 `group.*` 的稳定字符串（fail-closed）。
public struct FileProviderDomainID: RawRepresentable, Equatable, Hashable, Sendable {
    public let rawValue: String

    public init?(rawValue: String) {
        guard !rawValue.isEmpty, rawValue.count <= 128,
              !rawValue.contains("/"), !rawValue.contains("\\"),
              !rawValue.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }),
              !rawValue.lowercased().hasPrefix("group.") else { return nil }
        self.rawValue = rawValue
    }

    /// 生产 Domain（`top.xlaw.fachuan.mac.fileprovider`）。
    public static let fachuanFileProvider = FileProviderDomainID(
        rawValue: FileProviderExtensionConfiguration.domainIdentifier
    )!
}

// MARK: - ItemIdentifier 编码

/// 根容器下一个一级目录的标识与展示名。
public struct FileProviderTopLevelDirectory: Equatable, Sendable {
    public let identifier: FileProviderItemIdentifier
    public let filename: String

    public init(identifier: FileProviderItemIdentifier, filename: String) {
        self.identifier = identifier
        self.filename = filename
    }
}

/// `NSFileProviderItemIdentifier` 的纯值表示：
/// - `.rootContainer` → 两个一级目录（`项目（委托合同）`、`案件（诉讼/非诉）`）；
/// - `contract:<id>` / `case:<id>` → 合同 / 案件绑定文件夹；
/// - `file:<kind>:<id>:<base64url_subpath>` → 文件夹内任意一层文件或子目录（UTF-8 子路径，支持中文）。
public enum FileProviderItemIdentifier: Equatable, Hashable, Sendable {
    case rootContainer
    case contractsSection
    case casesSection
    case contract(Int)
    case caseFolder(Int)
    case file(ownerKind: WorkspaceOwnerKind, ownerID: Int, subpath: String)

    /// 与系统 `NSFileProviderItemIdentifier.rootContainer.rawValue` 逐字一致，便于扩展目标直接映射。
    public static let rootContainerRawValue = "NSFileProviderRootContainerItemIdentifier"
    public static let contractsSectionRawValue = "section:contracts"
    public static let casesSectionRawValue = "section:cases"

    /// 根容器的两个一级目录（顺序固定：先项目后案件）。
    public static let topLevelDirectories: [FileProviderTopLevelDirectory] = [
        FileProviderTopLevelDirectory(
            identifier: .contractsSection,
            filename: FileProviderExtensionConfiguration.contractsSectionName
        ),
        FileProviderTopLevelDirectory(
            identifier: .casesSection,
            filename: FileProviderExtensionConfiguration.casesSectionName
        ),
    ]

    public var rawValue: String {
        switch self {
        case .rootContainer:
            return Self.rootContainerRawValue
        case .contractsSection:
            return Self.contractsSectionRawValue
        case .casesSection:
            return Self.casesSectionRawValue
        case .contract(let id):
            return "contract:\(id)"
        case .caseFolder(let id):
            return "case:\(id)"
        case let .file(ownerKind, ownerID, subpath):
            return "file:\(ownerKind.rawValue):\(ownerID):\(Self.base64URLEncode(subpath))"
        }
    }

    /// 解析失败一律 nil（未知前缀 / 非法 id / 未通过 `DocumentKey.trustedSubpath` 的子路径）。
    public init?(rawValue: String) {
        if rawValue == Self.rootContainerRawValue {
            self = .rootContainer
            return
        }
        if rawValue == Self.contractsSectionRawValue {
            self = .contractsSection
            return
        }
        if rawValue == Self.casesSectionRawValue {
            self = .casesSection
            return
        }
        let parts = rawValue.split(separator: ":", omittingEmptySubsequences: false).map(String.init)
        guard let head = parts.first else { return nil }
        switch head {
        case "contract":
            guard parts.count == 2, let id = Int(parts[1]), id > 0 else { return nil }
            self = .contract(id)
        case "case":
            guard parts.count == 2, let id = Int(parts[1]), id > 0 else { return nil }
            self = .caseFolder(id)
        case "file":
            guard parts.count == 4,
                  let ownerKind = WorkspaceOwnerKind(rawValue: parts[1]),
                  let ownerID = Int(parts[2]), ownerID > 0,
                  let subpath = Self.base64URLDecode(parts[3]),
                  DocumentKey.trustedSubpath(subpath) == subpath else { return nil }
            self = .file(ownerKind: ownerKind, ownerID: ownerID, subpath: subpath)
        default:
            return nil
        }
    }

    /// 父项：文件 / 子目录按 subpath 逐层回退，最上层回落到合同 / 案件根文件夹。
    public var parentIdentifier: FileProviderItemIdentifier? {
        switch self {
        case .rootContainer:
            return .rootContainer
        case .contractsSection, .casesSection:
            return .rootContainer
        case .contract:
            return .contractsSection
        case .caseFolder:
            return .casesSection
        case let .file(ownerKind, ownerID, subpath):
            let parentSubpath = Self.parentSubpath(of: subpath)
            if parentSubpath.isEmpty {
                return ownerKind == .contract ? .contract(ownerID) : .caseFolder(ownerID)
            }
            return .file(ownerKind: ownerKind, ownerID: ownerID, subpath: parentSubpath)
        }
    }

    /// `a/b/c.docx` → `a/b`；顶层条目返回空串。
    public static func parentSubpath(of subpath: String) -> String {
        var parts = subpath.split(separator: "/", omittingEmptySubsequences: false)
        guard parts.count > 1 else { return "" }
        parts.removeLast()
        return parts.joined(separator: "/")
    }

    private static let base64URLAlphabet: CharacterSet = {
        var set = CharacterSet()
        set.insert(charactersIn: "A"..."Z")
        set.insert(charactersIn: "a"..."z")
        set.insert(charactersIn: "0"..."9")
        set.insert(charactersIn: "-_")
        return set
    }()

    /// UTF-8 → base64url（去 padding，`-` / `_` 替代 `+` / `/`），中文按 UTF-8 字节编码。
    static func base64URLEncode(_ raw: String) -> String {
        Data(raw.utf8).base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    static func base64URLDecode(_ raw: String) -> String? {
        guard !raw.isEmpty, raw.unicodeScalars.allSatisfy({ base64URLAlphabet.contains($0) }) else { return nil }
        var padded = raw
            .replacingOccurrences(of: "-", with: "+")
            .replacingOccurrences(of: "_", with: "/")
        let remainder = padded.count % 4
        guard remainder != 1 else { return nil }
        if remainder > 0 {
            padded += String(repeating: "=", count: 4 - remainder)
        }
        guard let data = Data(base64Encoded: padded),
              let string = String(data: data, encoding: .utf8) else { return nil }
        return string
    }
}

// MARK: - 冲突安全策略（modifyItem）

/// `modifyItem` 上传结果的唯一决策出口。
public enum FileProviderConflictDecision: Equatable, Sendable {
    case uploadOK
    case createConflictCopy(name: String)
    case fail(reason: String)
    case retryLater
}

/// 409 冲突零丢稿策略：服务端返回 409 时绝不静默覆盖任一方，本地新稿另存冲突副本。
public enum FileProviderConflictPolicy {
    public static let conflictCopyPrefix = "本机冲突副本"

    /// 纯决策函数。
    ///
    /// - 2xx → `.uploadOK`；
    /// - 409 → `.createConflictCopy(name:)`（无论两端 mtime 谁更新，绝不静默覆盖）；
    /// - 408 / 412 / 425 / 429 / 5xx → `.retryLater`；
    /// - 其它 → `.fail(reason:)`。
    ///
    /// `localModifiedAt` / `serverModifiedAt` 仅作为冲突诊断上下文保留，**不参与**「谁赢」的判定。
    public static func decide(
        httpStatus: Int,
        localModifiedAt: Date?,
        serverModifiedAt: Date?,
        filename: String,
        now: Date
    ) -> FileProviderConflictDecision {
        switch httpStatus {
        case 200...299:
            return .uploadOK
        case 409:
            _ = (localModifiedAt, serverModifiedAt)
            guard let copyName = conflictCopyName(filename: filename, now: now) else {
                return .fail(reason: "文件名无效，无法创建本机冲突副本")
            }
            return .createConflictCopy(name: copyName)
        case 408, 412, 425, 429, 500...599:
            return .retryLater
        case 401:
            return .fail(reason: "登录状态已失效，请回到法穿重新登录")
        case 403:
            return .fail(reason: "没有该案卷的写入权限")
        case 404:
            return .fail(reason: "服务端不存在该文件")
        case 413:
            return .fail(reason: "文件超过服务端大小限制")
        default:
            return .fail(reason: "服务端拒绝了写入请求（HTTP \(httpStatus)）")
        }
    }

    /// `原文件名 (本机冲突副本 2026-12-27 19-50).docx`（时间按 `Asia/Shanghai` 固定口径，跨机器可复现）。
    public static func conflictCopyName(filename: String, now: Date) -> String? {
        let base = (filename as NSString).lastPathComponent
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !base.isEmpty, base != ".", base != "..",
              !base.contains("/"), !base.contains("\\"),
              !base.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7F }) else {
            return nil
        }
        let ns = base as NSString
        let ext = ns.pathExtension
        let stem = ns.deletingPathExtension
        guard !stem.isEmpty else { return nil }
        let suffix = " (\(conflictCopyPrefix) \(conflictTimestamp(now)))"
        return ext.isEmpty ? "\(stem)\(suffix)" : "\(stem)\(suffix).\(ext)"
    }

    private static func conflictTimestamp(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = CaseDeadlineBuilder.shanghaiTimeZone
        formatter.dateFormat = "yyyy-MM-dd HH-mm"
        return formatter.string(from: date)
    }
}

// MARK: - Domain 生命周期（默认关闭 + 退登 fail-closed）

public enum FileProviderDomainAction: Equatable, Sendable {
    case registerDomain
    case removeDomain(andWipeCache: Bool)
    case noChange
}

public enum FileProviderDomainLifecycle {
    /// 默认关闭：只有用户显式开启且已登录才注册 Domain；未登录一律卸载并擦除物化缓存。
    public static func apply(enabled: Bool, isSignedIn: Bool) -> FileProviderDomainAction {
        guard isSignedIn else { return .removeDomain(andWipeCache: true) }
        guard enabled else { return .removeDomain(andWipeCache: true) }
        return .registerDomain
    }

    /// 与当前注册状态对比：状态已一致时返回 `.noChange`，避免重复注册 / 重复卸载。
    public static func apply(
        enabled: Bool,
        isSignedIn: Bool,
        isDomainRegistered: Bool
    ) -> FileProviderDomainAction {
        switch apply(enabled: enabled, isSignedIn: isSignedIn) {
        case .registerDomain:
            return isDomainRegistered ? .noChange : .registerDomain
        case .removeDomain:
            return isDomainRegistered ? .removeDomain(andWipeCache: true) : .noChange
        case .noChange:
            return .noChange
        }
    }
}

// MARK: - 上传计划（本地 modifyItem → 受控写回请求）

public enum FileProviderUploadPlanError: Error, Equatable, Sendable {
    case notAFile
    case invalidOwnerID
    case unsafeSubpath
    case symbolicLink
    case emptyContent
    case tooLarge(byteCount: Int)
}

public struct FileProviderUploadTarget: Equatable, Sendable {
    public let ownerKind: WorkspaceOwnerKind
    public let ownerID: Int
    public let subpath: String
    public let baseMtime: Double?

    public init(ownerKind: WorkspaceOwnerKind, ownerID: Int, subpath: String, baseMtime: Double?) {
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.subpath = subpath
        self.baseMtime = baseMtime
    }
}

public struct FileProviderUploadRequest: Equatable, Sendable {
    public let ownerKind: WorkspaceOwnerKind
    public let ownerID: Int
    public let subpath: String
    public let baseMtime: Double?
    public let data: Data

    public init(
        ownerKind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String,
        baseMtime: Double?,
        data: Data
    ) {
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.subpath = subpath
        self.baseMtime = baseMtime
        self.data = data
    }
}

public enum FileProviderUploadPlan {
    public static let maxBytes = 50 * 1024 * 1024

    /// 校验文件条目标识与子路径（拒绝 `..`、前导 `/`、`\`、控制字符、空段）。
    public static func target(
        itemIdentifier: FileProviderItemIdentifier,
        baseMtime: Double?
    ) -> Result<FileProviderUploadTarget, FileProviderUploadPlanError> {
        guard case let .file(ownerKind, ownerID, subpath) = itemIdentifier else {
            return .failure(.notAFile)
        }
        guard ownerID > 0 else { return .failure(.invalidOwnerID) }
        guard DocumentKey.trustedSubpath(subpath) == subpath else {
            return .failure(.unsafeSubpath)
        }
        return .success(FileProviderUploadTarget(
            ownerKind: ownerKind,
            ownerID: ownerID,
            subpath: subpath,
            baseMtime: baseMtime
        ))
    }

    /// 纯函数上传计划：校验目标路径与字节数后产出 `(kind, id, subpath, base_mtime, data)`。
    public static func uploadRequest(
        itemIdentifier: FileProviderItemIdentifier,
        baseMtime: Double?,
        data: Data
    ) -> Result<FileProviderUploadRequest, FileProviderUploadPlanError> {
        switch target(itemIdentifier: itemIdentifier, baseMtime: baseMtime) {
        case .failure(let error):
            return .failure(error)
        case .success(let target):
            return uploadRequest(target: target, data: data)
        }
    }

    public static func uploadRequest(
        target: FileProviderUploadTarget,
        data: Data
    ) -> Result<FileProviderUploadRequest, FileProviderUploadPlanError> {
        if let failure = sizeFailure(byteCount: data.count) {
            return .failure(failure)
        }
        return .success(FileProviderUploadRequest(
            ownerKind: target.ownerKind,
            ownerID: target.ownerID,
            subpath: target.subpath,
            baseMtime: target.baseMtime,
            data: data
        ))
    }

    /// 系统交给扩展的本地新稿 URL：拒绝符号链接 / 非普通文件 / 超过 50MB。
    public static func uploadRequest(
        itemIdentifier: FileProviderItemIdentifier,
        baseMtime: Double?,
        localFileURL: URL,
        fileManager: FileManager = .default
    ) -> Result<FileProviderUploadRequest, FileProviderUploadPlanError> {
        let target: FileProviderUploadTarget
        switch self.target(itemIdentifier: itemIdentifier, baseMtime: baseMtime) {
        case .failure(let error):
            return .failure(error)
        case .success(let value):
            target = value
        }
        switch localFileData(at: localFileURL, fileManager: fileManager) {
        case .failure(let error):
            return .failure(error)
        case .success(let data):
            return uploadRequest(target: target, data: data)
        }
    }

    /// 读取本地文件字节：`lstat` 语义检查（不跟随符号链接）+ 读取后再校验大小（防 TOCTOU）。
    public static func localFileData(
        at url: URL,
        fileManager: FileManager = .default
    ) -> Result<Data, FileProviderUploadPlanError> {
        guard let attributes = try? fileManager.attributesOfItem(atPath: url.path),
              let type = attributes[.type] as? FileAttributeType else {
            return .failure(.notAFile)
        }
        if type == .typeSymbolicLink
            || (try? fileManager.destinationOfSymbolicLink(atPath: url.path)) != nil {
            return .failure(.symbolicLink)
        }
        guard type == .typeRegular else { return .failure(.notAFile) }
        if let size = attributes[.size] as? NSNumber, let failure = sizeFailure(byteCount: size.intValue) {
            return .failure(failure)
        }
        guard let data = try? Data(contentsOf: url) else { return .failure(.notAFile) }
        if let failure = sizeFailure(byteCount: data.count) {
            return .failure(failure)
        }
        return .success(data)
    }

    /// 新建文件（createItem）的相对路径：文件名与目录都必须是绑定根下的规范相对路径。
    public static func newFileSubpath(
        directorySubpath: String,
        filename: String
    ) -> Result<String, FileProviderUploadPlanError> {
        if !directorySubpath.isEmpty, DocumentKey.trustedSubpath(directorySubpath) != directorySubpath {
            return .failure(.unsafeSubpath)
        }
        guard DocumentKey.trustedSubpath(filename) == filename, filename.utf8.count <= 255 else {
            return .failure(.unsafeSubpath)
        }
        let joined = directorySubpath.isEmpty ? filename : "\(directorySubpath)/\(filename)"
        guard DocumentKey.trustedSubpath(joined) == joined else { return .failure(.unsafeSubpath) }
        return .success(joined)
    }

    /// 返回 nil 表示字节数在 `1...maxBytes` 内；否则返回具体拒绝原因（纯字节数校验，不必分配 50MB 数据）。
    public static func validateByteCount(_ byteCount: Int) -> FileProviderUploadPlanError? {
        if byteCount <= 0 { return .emptyContent }
        if byteCount > maxBytes { return .tooLarge(byteCount: byteCount) }
        return nil
    }

    private static func sizeFailure(byteCount: Int) -> FileProviderUploadPlanError? {
        validateByteCount(byteCount)
    }
}
