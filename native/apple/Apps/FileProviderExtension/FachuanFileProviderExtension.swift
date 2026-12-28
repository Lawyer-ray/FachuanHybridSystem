#if os(macOS)
import FileProvider
import Foundation
import UniformTypeIdentifiers
import FachuanKit

/// FileProvider 回调闭包非 Sendable；NSFileProviderReplicatedExtension 的回调约定是由系统在任意队列
/// 调用前的单次交接（调用一次），用 @unchecked Sendable 盒显式承接跨 Task 传递。
private struct SendableCompletion<Args>: @unchecked Sendable {
    let call: (Args) -> Void
    init(_ call: @escaping (Args) -> Void) { self.call = call }
    func callAsFunction(_ args: Args) { call(args) }
}

/// FileProvider 的 `NSFileProviderItem` / `NSFileProviderItemVersion` / `NSFileProviderDomain` 均非 Sendable，
/// 只在一次回调内交给后台 Task 消费；Swift 6.0 下 `nonisolated(unsafe)` 只解除隔离、不满足 Task 闭包的
/// sending 检查，改用 `@unchecked Sendable` 盒显式承担这条一次性交接。
private struct UncheckedSendableBox<Value>: @unchecked Sendable {
    let value: Value
    init(_ value: Value) { self.value = value }
}

/// MAC-09：`NSFileProviderReplicatedExtension`（非 UI）——访达「法穿案卷」云盘。
///
/// - 按需拉取目录与文件内容（dataless，不把整棵树缓存到磁盘）；
/// - `modifyItem` 走受控写回 + `FileProviderConflictPolicy`（409 另存冲突副本，绝不静默覆盖）；
/// - 只读共享 Keychain 中的 Access Token，401 通过 Darwin 通知请求主 App 刷新并返回未登录错误；
/// - 不写日志、不把文件名/正文写入通知载荷。
final class FachuanFileProviderExtension: NSObject, NSFileProviderReplicatedExtension {
    private let domain: NSFileProviderDomain
    private let urlSession: URLSession

    required init(domain: NSFileProviderDomain) {
        self.domain = domain
        let configuration = URLSessionConfiguration.ephemeral
        configuration.urlCache = nil
        configuration.requestCachePolicy = .reloadIgnoringLocalCacheData
        configuration.httpCookieStorage = nil
        configuration.httpShouldSetCookies = false
        self.urlSession = URLSession(configuration: configuration)
        super.init()
    }

    func invalidate() {
        urlSession.invalidateAndCancel()
    }

    // MARK: - item

    func item(
        for identifier: NSFileProviderItemIdentifier,
        request: NSFileProviderRequest,
        completionHandler: @escaping (NSFileProviderItem?, Error?) -> Void
    ) -> Progress {
        let progress = Progress(totalUnitCount: 1); let session = self.urlSession
        let finish = SendableCompletion<(NSFileProviderItem?, Error?)> { completionHandler($0, $1) }
        Task {
            do {
                let item = try await FachuanFileProviderExtension.resolveItem(systemIdentifier: identifier, session: session)
                finish((item, nil))
            } catch { finish((nil, FileProviderErrorFactory.from(error))) }
            progress.completedUnitCount = 1
        }
        return progress
    }

    // MARK: - fetchContents

    func fetchContents(
        for itemIdentifier: NSFileProviderItemIdentifier,
        version requestedVersion: NSFileProviderItemVersion?,
        request: NSFileProviderRequest,
        completionHandler: @escaping (URL?, NSFileProviderItem?, Error?) -> Void
    ) -> Progress {
        let progress = Progress(totalUnitCount: 1); let session = self.urlSession
        let finish = SendableCompletion<(URL?, NSFileProviderItem?, Error?)> { completionHandler($0, $1, $2) }
        Task {
            do {
                guard let identifier = FileProviderItemIdentifier(systemIdentifier: itemIdentifier),
                      case let .file(ownerKind, ownerID, subpath) = identifier else {
                    throw FileProviderAPIError.noSuchItem
                }
                let api = try FileProviderAPI.current(session: session)
                let downloaded = try await api.downloadFile(
                    ownerKind: ownerKind,
                    ownerID: ownerID,
                    subpath: subpath
                )
                let fileURL = try FachuanFileProviderExtension.writeTemporaryFile(data: downloaded.data, filename: downloaded.filename)
                let item = FileProviderItem.downloadedFile(
                    kind: ownerKind,
                    ownerID: ownerID,
                    subpath: subpath,
                    filename: downloaded.filename,
                    byteCount: downloaded.data.count,
                    lastModified: downloaded.lastModified,
                    etag: downloaded.etag
                )
                finish((fileURL, item, nil))
            } catch { finish((nil, nil, FileProviderErrorFactory.from(error))) }
            progress.completedUnitCount = 1
        }
        return progress
    }

    // MARK: - createItem

    func createItem(
        basedOn itemTemplate: NSFileProviderItem,
        fields: NSFileProviderItemFields,
        contents newContents: URL?,
        options: NSFileProviderCreateItemOptions = [],
        request: NSFileProviderRequest,
        completionHandler: @escaping (NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?) -> Void
    ) -> Progress {
        let progress = Progress(totalUnitCount: 1); let session = self.urlSession
        let finish = SendableCompletion<(NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?)> { completionHandler($0, $1, $2, $3) }
        // NSFileProviderItem 非 Sendable（一次性交接给后台 Task，经 @unchecked Sendable 盒承接）。
        let templateBox = UncheckedSendableBox(itemTemplate); let contents = newContents
        Task {
            do {
                let item = try await FachuanFileProviderExtension.createItem(
                    template: templateBox.value, contents: contents, session: session
                )
                finish((item, [], false, nil))
            } catch { finish((nil, [], false, FileProviderErrorFactory.from(error))) }
            progress.completedUnitCount = 1
        }
        return progress
    }

    // MARK: - modifyItem

    func modifyItem(
        _ item: NSFileProviderItem,
        baseVersion version: NSFileProviderItemVersion,
        changedFields: NSFileProviderItemFields,
        contents newContents: URL?,
        options: NSFileProviderModifyItemOptions = [],
        request: NSFileProviderRequest,
        completionHandler: @escaping (NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?) -> Void
    ) -> Progress {
        let progress = Progress(totalUnitCount: 1); let session = self.urlSession
        // NSFileProviderDomain / NSFileProviderItem / NSFileProviderItemVersion 非 Sendable；
        // 仅一次性交给后台 Task，经 @unchecked Sendable 盒承接。
        let domainBox = UncheckedSendableBox(self.domain)
        let finish = SendableCompletion<(NSFileProviderItem?, NSFileProviderItemFields, Bool, Error?)> { completionHandler($0, $1, $2, $3) }
        let sourceItemBox = UncheckedSendableBox(item); let baseVersionBox = UncheckedSendableBox(version)
        let fields = changedFields; let localURL = newContents
        Task {
            do {
                let sourceItem = sourceItemBox.value; let baseVersion = baseVersionBox.value
                guard fields.contains(.contents), let localURL else {
                    // 元数据类变更当前不支持：按系统约定回传同一组字段表示不支持，避免静默标成功。
                    finish((sourceItem, fields, false, nil))
                    progress.completedUnitCount = 1
                    return
                }
                guard let identifier = FileProviderItemIdentifier(systemIdentifier: sourceItem.itemIdentifier),
                      case let .file(ownerKind, ownerID, subpath) = identifier else {
                    throw FileProviderAPIError.unsupported
                }
                switch try await FachuanFileProviderExtension.applyContentModification(
                    item: sourceItem,
                    identifier: identifier,
                    ownerKind: ownerKind,
                    ownerID: ownerID,
                    subpath: subpath,
                    baseVersion: baseVersion,
                    localFileURL: localURL,
                    session: session,
                    domain: domainBox.value
                ) {
                case let .completed(updated, shouldFetchContent):
                    finish((updated, [], shouldFetchContent, nil))
                case let .failed(error): finish((nil, [], false, error))
                }
            } catch { finish((nil, [], false, FileProviderErrorFactory.from(error))) }
            progress.completedUnitCount = 1
        }
        return progress
    }

    // MARK: - deleteItem

    func deleteItem(
        identifier: NSFileProviderItemIdentifier,
        baseVersion version: NSFileProviderItemVersion,
        options: NSFileProviderDeleteItemOptions = [],
        request: NSFileProviderRequest,
        completionHandler: @escaping (Error?) -> Void
    ) -> Progress {
        let progress = Progress(totalUnitCount: 1); let session = self.urlSession
        let finish = SendableCompletion<Error?> { completionHandler($0) }
        Task {
            do {
                guard let identifier = FileProviderItemIdentifier(systemIdentifier: identifier),
                      case let .file(ownerKind, ownerID, subpath) = identifier else {
                    throw FileProviderAPIError.unsupported
                }
                let api = try FileProviderAPI.current(session: session)
                try await api.deleteEntry(ownerKind: ownerKind, ownerID: ownerID, subpath: subpath)
                finish(nil)
            } catch { finish(FileProviderErrorFactory.from(error)) }
            progress.completedUnitCount = 1
        }
        return progress
    }

    // MARK: - enumerator

    func enumerator(
        for containerItemIdentifier: NSFileProviderItemIdentifier,
        request: NSFileProviderRequest
    ) throws -> NSFileProviderEnumerator {
        if containerItemIdentifier == .rootContainer {
            return FileProviderEnumerator(scope: .root, session: urlSession)
        }
        if containerItemIdentifier == .workingSet {
            return FileProviderEnumerator(scope: .empty, session: urlSession)
        }
        guard let identifier = FileProviderItemIdentifier(systemIdentifier: containerItemIdentifier) else {
            throw FileProviderErrorFactory.makeError(.noSuchItem)
        }
        switch identifier {
        case .rootContainer:
            return FileProviderEnumerator(scope: .root, session: urlSession)
        case .contractsSection:
            return FileProviderEnumerator(scope: .contractsSection, session: urlSession)
        case .casesSection:
            return FileProviderEnumerator(scope: .casesSection, session: urlSession)
        case let .contract(ownerID):
            return FileProviderEnumerator(
                scope: .folder(ownerKind: .contract, ownerID: ownerID, subpath: ""),
                session: urlSession
            )
        case let .caseFolder(ownerID):
            return FileProviderEnumerator(
                scope: .folder(ownerKind: .caseGroup, ownerID: ownerID, subpath: ""),
                session: urlSession
            )
        case let .file(ownerKind, ownerID, subpath):
            return FileProviderEnumerator(
                scope: .folder(ownerKind: ownerKind, ownerID: ownerID, subpath: subpath),
                session: urlSession
            )
        }
    }

    // MARK: - 私有实现（nonisolated static，避免把非 Sendable 状态带进后台 Task）

    private enum ModificationOutcome {
        case completed(NSFileProviderItem, shouldFetchContent: Bool)
        case failed(NSError)
    }

    private static func resolveItem(
        systemIdentifier: NSFileProviderItemIdentifier,
        session: URLSession
    ) async throws -> NSFileProviderItem {
        guard let identifier = FileProviderItemIdentifier(systemIdentifier: systemIdentifier) else {
            throw FileProviderAPIError.noSuchItem
        }
        switch identifier {
        case .rootContainer:
            return FileProviderItem.root()
        case .contractsSection:
            return FileProviderItem.section(
                identifier: .contractsSection,
                filename: FileProviderExtensionConfiguration.contractsSectionName
            )
        case .casesSection:
            return FileProviderItem.section(
                identifier: .casesSection,
                filename: FileProviderExtensionConfiguration.casesSectionName
            )
        case let .contract(ownerID):
            let api = try FileProviderAPI.current(session: session)
            let name = try await api.fetchOwnerName(ownerKind: .contract, ownerID: ownerID)
            return FileProviderItem.ownerFolder(kind: .contract, ownerID: ownerID, filename: name)
        case let .caseFolder(ownerID):
            let api = try FileProviderAPI.current(session: session)
            let name = try await api.fetchOwnerName(ownerKind: .caseGroup, ownerID: ownerID)
            return FileProviderItem.ownerFolder(kind: .caseGroup, ownerID: ownerID, filename: name)
        case let .file(ownerKind, ownerID, subpath):
            let api = try FileProviderAPI.current(session: session)
            let parentSubpath = FileProviderItemIdentifier.parentSubpath(of: subpath)
            let entries = try await api.listFolderEntries(
                ownerKind: ownerKind,
                ownerID: ownerID,
                subpath: parentSubpath
            )
            guard entries.browsable else { throw FileProviderAPIError.noSuchItem }
            let parent = FileProviderEnumerator.containerIdentifier(
                ownerKind: ownerKind,
                ownerID: ownerID,
                subpath: parentSubpath
            )
            if let folder = entries.folders.first(where: { $0.subpath == subpath }),
               let item = FileProviderItem.folderEntry(
                   kind: ownerKind, ownerID: ownerID, parent: parent, entry: folder
               ) {
                return item
            }
            if let file = entries.files.first(where: { $0.subpath == subpath }),
               let item = FileProviderItem.fileEntry(
                   kind: ownerKind, ownerID: ownerID, parent: parent, entry: file
               ) {
                return item
            }
            throw FileProviderAPIError.noSuchItem
        }
    }

    private static func createItem(
        template: NSFileProviderItem,
        contents: URL?,
        session: URLSession
    ) async throws -> FileProviderItem {
        if let contentType = template.contentType, contentType.conforms(to: .directory) {
            throw FileProviderAPIError.unsupported
        }
        guard let parent = FileProviderItemIdentifier(systemIdentifier: template.parentItemIdentifier) else {
            throw FileProviderAPIError.unsupported
        }
        let ownerKind: WorkspaceOwnerKind
        let ownerID: Int
        let directorySubpath: String
        switch parent {
        case let .contract(id):
            ownerKind = .contract
            ownerID = id
            directorySubpath = ""
        case let .caseFolder(id):
            ownerKind = .caseGroup
            ownerID = id
            directorySubpath = ""
        case let .file(kind, id, subpath):
            ownerKind = kind
            ownerID = id
            directorySubpath = subpath
        default:
            throw FileProviderAPIError.unsupported
        }
        guard let contents else { throw FileProviderAPIError.rejected(status: 400) }
        let subpath: String
        switch FileProviderUploadPlan.newFileSubpath(directorySubpath: directorySubpath, filename: template.filename) {
        case .success(let value):
            subpath = value
        case .failure:
            throw FileProviderAPIError.rejected(status: 400)
        }
        let identifier = FileProviderItemIdentifier.file(
            ownerKind: ownerKind,
            ownerID: ownerID,
            subpath: subpath
        )
        let data: Data
        switch FileProviderUploadPlan.uploadRequest(
            itemIdentifier: identifier,
            baseMtime: nil,
            localFileURL: contents
        ) {
        case .success(let request):
            data = request.data
        case .failure:
            throw FileProviderAPIError.rejected(status: 400)
        }
        let api = try FileProviderAPI.current(session: session)
        let saved = try await api.uploadNewFile(
            ownerKind: ownerKind,
            ownerID: ownerID,
            directorySubpath: directorySubpath,
            filename: template.filename,
            data: data
        )
        return FileProviderItem.savedFile(
            kind: ownerKind,
            ownerID: ownerID,
            subpath: saved.subpath,
            filename: saved.name,
            byteCount: data.count,
            modifiedAt: saved.modifiedAt ?? Date()
        )
    }

    private static func applyContentModification(
        item: NSFileProviderItem,
        identifier: FileProviderItemIdentifier,
        ownerKind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String,
        baseVersion: NSFileProviderItemVersion,
        localFileURL: URL,
        session: URLSession,
        domain: NSFileProviderDomain
    ) async throws -> ModificationOutcome {
        let api = try FileProviderAPI.current(session: session)
        let baseMtime = try await resolveBaseMtime(
            baseVersion: baseVersion,
            ownerKind: ownerKind,
            ownerID: ownerID,
            subpath: subpath,
            api: api
        )
        let plan: FileProviderUploadRequest
        switch FileProviderUploadPlan.uploadRequest(
            itemIdentifier: identifier,
            baseMtime: baseMtime,
            localFileURL: localFileURL
        ) {
        case .success(let request):
            plan = request
        case .failure:
            throw FileProviderAPIError.rejected(status: 400)
        }
        let filename = (subpath as NSString).lastPathComponent
        let localModifiedAt = try? localFileURL
            .resourceValues(forKeys: [.contentModificationDateKey])
            .contentModificationDate
        let outcome = try await api.saveFile(
            ownerKind: ownerKind,
            ownerID: ownerID,
            subpath: subpath,
            baseMtime: plan.baseMtime,
            filename: filename,
            data: plan.data
        )
        let decision = FileProviderConflictPolicy.decide(
            httpStatus: outcome.httpStatus,
            localModifiedAt: localModifiedAt,
            serverModifiedAt: FileProviderDateParser.httpDate(outcome.lastModified),
            filename: filename,
            now: Date()
        )
        switch decision {
        case .uploadOK:
            let saved = outcome.saved
            let updated = FileProviderItem.savedFile(
                kind: ownerKind,
                ownerID: ownerID,
                subpath: saved?.subpath ?? subpath,
                filename: saved?.name ?? filename,
                byteCount: plan.data.count,
                modifiedAt: saved?.modifiedAt ?? Date()
            )
            return .completed(updated, shouldFetchContent: false)
        case let .createConflictCopy(copyName):
            let directory = FileProviderItemIdentifier.parentSubpath(of: subpath)
            let savedCopy = try await api.uploadNewFile(
                ownerKind: ownerKind,
                ownerID: ownerID,
                directorySubpath: directory,
                filename: copyName,
                data: plan.data
            )
            FileProviderAuthRefreshNotifier.notifyConflictCopyCreated()
            let parentSystemIdentifier = FileProviderItemIdentifier
                .file(ownerKind: ownerKind, ownerID: ownerID, subpath: savedCopy.subpath)
                .parentIdentifier?
                .systemIdentifier ?? .rootContainer
            if let manager = NSFileProviderManager(for: domain) {
                try? await manager.signalEnumerator(for: parentSystemIdentifier)
            }
            let original = FileProviderItem.originalAfterConflict(
                item: item,
                identifier: identifier,
                baseVersion: baseVersion
            )
            return .completed(original, shouldFetchContent: true)
        case let .fail(reason):
            return .failed(FileProviderErrorFactory.makeError(.cannotSynchronize, description: reason))
        case .retryLater:
            return .failed(FileProviderErrorFactory.makeError(.serverUnreachable))
        }
    }

    /// 优先使用枚举 / 下载时写入 `contentVersion` 的基线 mtime；缺失（如重导入）时补查目录列表。
    private static func resolveBaseMtime(
        baseVersion: NSFileProviderItemVersion,
        ownerKind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String,
        api: FileProviderAPI
    ) async throws -> Double? {
        if let fromVersion = FileProviderContentVersion.baseMtime(from: baseVersion.contentVersion) {
            return fromVersion
        }
        let parentSubpath = FileProviderItemIdentifier.parentSubpath(of: subpath)
        let entries = try await api.listFolderEntries(
            ownerKind: ownerKind,
            ownerID: ownerID,
            subpath: parentSubpath
        )
        guard let entry = entries.files.first(where: { $0.subpath == subpath }),
              let modified = FileProviderDateParser.serverModifiedAt(entry.modifiedAt) else {
            throw FileProviderAPIError.noSuchItem
        }
        return modified.timeIntervalSince1970
    }

    private static func writeTemporaryFile(data: Data, filename: String) throws -> URL {
        let ext = (filename as NSString).pathExtension
        let safeExt = ext.allSatisfy { $0.isASCII && ($0.isLetter || $0.isNumber) } ? ext : ""
        let leaf = "fachuan-fp-\(UUID().uuidString)" + (safeExt.isEmpty ? "" : ".\(safeExt)")
        let url = FileManager.default.temporaryDirectory.appending(path: leaf)
        try data.write(to: url, options: [.atomic])
        return url
    }
}
#endif
