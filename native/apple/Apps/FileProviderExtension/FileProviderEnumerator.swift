#if os(macOS)
import FileProvider
import Foundation
import FachuanKit

/// 枚举作用域：根容器（两个一级目录）、一级目录（合同 / 案件列表）、合同/案件文件夹（逐层）。
enum FileProviderEnumeratorScope: Equatable, Sendable {
    case root
    case contractsSection
    case casesSection
    case folder(ownerKind: WorkspaceOwnerKind, ownerID: Int, subpath: String)
    case empty
}

/// `NSFileProviderEnumerator` 实现：按需拉取后端目录树，不把整棵树缓存到磁盘。
final class FileProviderEnumerator: NSObject, NSFileProviderEnumerator {
    private let scope: FileProviderEnumeratorScope
    private let urlSession: URLSession

    init(scope: FileProviderEnumeratorScope, session: URLSession = .shared) {
        self.scope = scope
        self.urlSession = session
        super.init()
    }

    func invalidate() {}

    func enumerateItems(for observer: NSFileProviderEnumerationObserver, startingAt page: NSFileProviderPage) {
        let scope = self.scope
        let session = self.urlSession
        // observer 非 Sendable；枚举回调是一次性交接，用 @unchecked Sendable 盒跨 Task 传递。
        let boxed = SendableObserver(observer)
        Task {
            do {
                // 具名类型调用静态方法：Swift 6.0 下 `Self.` 在闭包里会隐式捕获非 Sendable 的 self。
                let items = try await FileProviderEnumerator.fetchItems(scope: scope, session: session)
                boxed.observer.didEnumerate(items)
                boxed.observer.finishEnumerating(upTo: nil)
            } catch {
                boxed.observer.finishEnumeratingWithError(FileProviderErrorFactory.from(error))
            }
        }
    }

    private static func fetchItems(
        scope: FileProviderEnumeratorScope,
        session: URLSession
    ) async throws -> [NSFileProviderItem] {
        switch scope {
        case .empty:
            return []
        case .root:
            return FileProviderItemIdentifier.topLevelDirectories.map { directory in
                FileProviderItem.section(identifier: directory.identifier, filename: directory.filename)
            }
        case .contractsSection:
            let api = try FileProviderAPI.current(session: session)
            let contracts = try await api.listContracts()
            return contracts.map { summary in
                FileProviderItem.ownerFolder(kind: .contract, ownerID: summary.id, filename: summary.name)
            }
        case .casesSection:
            let api = try FileProviderAPI.current(session: session)
            let cases = try await api.listCases()
            return cases.map { summary in
                FileProviderItem.ownerFolder(kind: .caseGroup, ownerID: summary.id, filename: summary.name)
            }
        case let .folder(ownerKind, ownerID, subpath):
            let api = try FileProviderAPI.current(session: session)
            let entries: FolderEntries
            do {
                entries = try await api.listFolderEntries(
                    ownerKind: ownerKind,
                    ownerID: ownerID,
                    subpath: subpath
                )
            } catch FileProviderAPIError.noSuchItem {
                // 文件条目也会被系统当作容器查询；子路径不是目录时返回空集而非报错。
                return []
            }
            guard entries.browsable else { return [] }
            let container = containerIdentifier(ownerKind: ownerKind, ownerID: ownerID, subpath: subpath)
            let folders = entries.folders.compactMap { entry in
                FileProviderItem.folderEntry(
                    kind: ownerKind,
                    ownerID: ownerID,
                    parent: container,
                    entry: entry
                )
            }
            let files = entries.files.compactMap { entry in
                FileProviderItem.fileEntry(
                    kind: ownerKind,
                    ownerID: ownerID,
                    parent: container,
                    entry: entry
                )
            }
            return folders + files
        }
    }

    static func containerIdentifier(
        ownerKind: WorkspaceOwnerKind,
        ownerID: Int,
        subpath: String
    ) -> FileProviderItemIdentifier {
        if subpath.isEmpty {
            return ownerKind == .contract ? .contract(ownerID) : .caseFolder(ownerID)
        }
        return .file(ownerKind: ownerKind, ownerID: ownerID, subpath: subpath)
    }
}
/// FileProvider 枚举 observer 非 Sendable；单次交接用 @unchecked Sendable 盒跨 Task 传递。
private struct SendableObserver: @unchecked Sendable {
    let observer: NSFileProviderEnumerationObserver
    init(_ observer: NSFileProviderEnumerationObserver) { self.observer = observer }
}

#endif
