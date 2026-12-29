// 绑定文件夹目录树（懒加载）：点文件成「文件引用」，点目录可展开或「引用此目录」。
//
// 数据源是逐层非递归的 `FolderEntries`（`GET /contracts|/cases/{id}/folder-entries`），
// 展开一层才取一层——一次把整棵树拉下来在卷宗目录上会卡住。只读展示：命名/移动仍在
// 工作台的文件树里做，这里专注「找材料 → 引用」（对齐 Web `FolderTreeDrawer`）。
import Observation
import SwiftUI
import FachuanKit

/// 目录树里选中一项的结果：文件节点 `isFolder == false`，目录节点 `isFolder == true`。
public struct FolderPick: Equatable, Sendable {
    /// 归属种类：`"case"` / `"contract"`
    public let kind: String
    public let ownerId: Int
    public let subpath: String
    public let name: String
    public let isFolder: Bool

    public init(kind: String, ownerId: Int, subpath: String, name: String, isFolder: Bool) {
        self.kind = kind
        self.ownerId = ownerId
        self.subpath = subpath
        self.name = name
        self.isFolder = isFolder
    }
}

/// 空格速览当前悬停的文件行（MAC-02）：owner 与文件一起记住，onTrigger 才拉原件。
struct FolderQuickLookTarget: Equatable, Sendable {
    let ownerKind: String
    let ownerId: Int
    let file: FolderFileEntry
}

/// 目录树的数据与展开状态：一层一份 `FolderEntries` 缓存，展开时才调 loader。
@MainActor
@Observable
final class FolderTreeModel {
    private let loadEntries: (String) async -> FolderEntries

    private(set) var entries: [String: FolderEntries] = [:]
    private(set) var loading: Set<String> = []
    private(set) var expanded: Set<String> = []
    var quickLookTarget: FolderQuickLookTarget?

    init(loadEntries: @escaping (String) async -> FolderEntries) {
        self.loadEntries = loadEntries
    }

    func isExpanded(_ subpath: String) -> Bool { expanded.contains(subpath) }
    func isLoading(_ subpath: String) -> Bool { loading.contains(subpath) }
    func entries(for subpath: String) -> FolderEntries? { entries[subpath] }

    func toggle(_ subpath: String) {
        if expanded.contains(subpath) {
            expanded.remove(subpath)
            return
        }
        expanded.insert(subpath)
        Task { await load(subpath) }
    }

    func load(_ subpath: String) async {
        guard !loading.contains(subpath) else { return }
        loading.insert(subpath)
        let result = await loadEntries(subpath)
        loading.remove(subpath)
        entries[subpath] = result
    }
}

public struct FolderTreeSheet: View {
    /// 标题，如「合同材料」/「案件材料」。
    public let title: String
    public let ownerKind: String
    public let ownerId: Int
    public let loadEntries: (String) async -> FolderEntries
    public let onPick: (FolderPick) -> Void

    @State private var model: FolderTreeModel
    @Environment(\.dismiss) private var dismiss
    @Environment(\.fachuanPrivacyShielded) private var privacyShielded
    @Environment(\.fachuanFolderFileLoader) private var environmentFolderFileLoader

    public init(
        title: String = "找材料",
        ownerKind: String,
        ownerId: Int,
        loadEntries: @escaping (String) async -> FolderEntries,
        onPick: @escaping (FolderPick) -> Void
    ) {
        self.title = title
        self.ownerKind = ownerKind
        self.ownerId = ownerId
        self.loadEntries = loadEntries
        self.onPick = onPick
        _model = State(initialValue: FolderTreeModel(loadEntries: loadEntries))
    }

    private var rootEntries: FolderEntries? { model.entries(for: "") }

    public var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 0) {
                pathHeader
                Divider().overlay(FachuanColor.border)
                ScrollView {
                    FolderLevelView(
                        model: model,
                        subpath: "",
                        depth: 0,
                        ownerKind: ownerKind,
                        ownerId: ownerId,
                        onPick: onPick
                    )
                    .padding(FachuanSpacing.sm)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .background(FachuanColor.background)
            .navigationTitle(title)
            #if os(iOS)
            .navigationBarTitleDisplayMode(.inline)
            #endif
            .toolbar {
                ToolbarItem(placement: .confirmationAction) {
                    Button("关闭") { dismiss() }
                }
            }
        }
        .fachuanQuickLookOnSpace(
            isTextInputFocused: false,
            isPrivacyShielded: privacyShielded || FachuanFilePreviewAccess.isPrivacyShielded(),
            hasSelection: model.quickLookTarget != nil
        ) {
            triggerQuickLook()
        }
        .task { await model.load("") }
    }

    @MainActor
    private func triggerQuickLook() {
        guard let target = model.quickLookTarget else { return }
        let loader = environmentFolderFileLoader ?? FachuanFilePreviewAccess.folderFileLoader
        fachuanQuickLookFolderFile(
            ownerKind: target.ownerKind,
            ownerId: target.ownerId,
            subpath: target.file.subpath,
            fallbackName: target.file.name,
            loader: loader
        )
    }

    private var pathHeader: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "folder")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text(rootEntries?.pathDisplay.isEmpty == false ? (rootEntries?.pathDisplay ?? "") : "正在读取目录…")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
                .truncationMode(.head)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
    }
}

/// 一层目录（递归：目录展开后再渲染一层自己）。
private struct FolderLevelView: View {
    @Environment(\.fachuanFolderFileLoader) private var folderFileLoader
    let model: FolderTreeModel
    let subpath: String
    let depth: Int
    let ownerKind: String
    let ownerId: Int
    let onPick: (FolderPick) -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            if model.isLoading(subpath) && model.entries(for: subpath) == nil {
                note("正在读取…")
            } else if let entries = model.entries(for: subpath) {
                if !entries.browsable {
                    note(entries.message ?? "该\(ownerKind == "case" ? "案件" : "合同")未绑定文件夹")
                } else if entries.folders.isEmpty && entries.files.isEmpty {
                    note("（空目录）")
                } else {
                    ForEach(entries.folders, id: \.subpath) { folder in
                        folderRow(folder)
                    }
                    ForEach(entries.files, id: \.subpath) { file in
                        fileRow(file)
                    }
                }
            } else {
                note("目录不可达")
            }
        }
    }

    private func folderRow(_ folder: FolderEntry) -> some View {
        let open = model.isExpanded(folder.subpath)
        return VStack(alignment: .leading, spacing: 2) {
            HStack(spacing: FachuanSpacing.sm) {
                Button {
                    model.toggle(folder.subpath)
                } label: {
                    HStack(spacing: FachuanSpacing.xs) {
                        Image(systemName: open ? "chevron.down" : "chevron.right")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(FachuanColor.mutedForeground)
                        Image(systemName: open ? "folder.fill" : "folder")
                            .font(FachuanType.meta)
                            .foregroundStyle(open ? FachuanColor.primary : FachuanColor.mutedForeground)
                        Text(folder.name)
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                        Spacer(minLength: 0)
                    }
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .accessibilityLabel("\(open ? "收起" : "展开")目录 \(folder.name)")

                Button("引用此目录") {
                    onPick(FolderPick(
                        kind: ownerKind, ownerId: ownerId,
                        subpath: folder.subpath, name: folder.name, isFolder: true
                    ))
                }
                .font(FachuanType.micro)
                .buttonStyle(.plain)
                .foregroundStyle(FachuanColor.statusBlueFg)
                .accessibilityLabel("引用目录 \(folder.name)")
            }
            .padding(.leading, CGFloat(depth) * 14 + 2)
            .padding(.trailing, 2)
            .padding(.vertical, 5)
            .fachuanContextMenu(
                items: ContextMenuPlanner.folderTreeRow(
                    isFolder: true, isFile: false, hasLocalData: false,
                    canDownload: false, canReference: true,
                    capabilities: ContextMenuCapabilities(
                        isLoggedIn: true,
                        isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded()
                    )
                )
            ) { action in
                if action == "folderTree.reference" {
                    onPick(FolderPick(
                        kind: ownerKind, ownerId: ownerId,
                        subpath: folder.subpath, name: folder.name, isFolder: true
                    ))
                }
            }

            if open {
                FolderLevelView(
                    model: model,
                    subpath: folder.subpath,
                    depth: depth + 1,
                    ownerKind: ownerKind,
                    ownerId: ownerId,
                    onPick: onPick
                )
            }
        }
    }

    private func fileRow(_ file: FolderFileEntry) -> some View {
        Button {
            onPick(FolderPick(
                kind: ownerKind, ownerId: ownerId,
                subpath: file.subpath, name: file.name, isFolder: false
            ))
        } label: {
            HStack(spacing: FachuanSpacing.xs) {
                Image(systemName: "doc.text")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(file.name)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.foreground)
                    .lineLimit(1)
                Spacer(minLength: 0)
            }
            .padding(.leading, CGFloat(depth) * 14 + 20)
            .padding(.trailing, 2)
            .padding(.vertical, 5)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel("引用文件 \(file.name)")
        .help("\(file.subpath) · 点一下引用")
        .onHover { hovering in
            MainActor.assumeIsolated {
                if hovering {
                    model.quickLookTarget = FolderQuickLookTarget(ownerKind: ownerKind, ownerId: ownerId, file: file)
                } else if model.quickLookTarget?.file.subpath == file.subpath {
                    model.quickLookTarget = nil
                }
            }
        }
        .fachuanContextMenu(
            items: ContextMenuPlanner.folderTreeRow(
                isFolder: false, isFile: true, hasLocalData: folderFileLoader != nil,
                canDownload: folderFileLoader != nil, canReference: true,
                capabilities: ContextMenuCapabilities(
                    isLoggedIn: true,
                    isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded(),
                    hasWeChatService: MacSharingBridge.isWeChatAvailable
                )
            )
        ) { action in
            handleFileContextAction(action, file: file)
        }
    }

    private func handleFileContextAction(_ action: String, file: FolderFileEntry) {
        if action == "folderTree.reference" {
            onPick(FolderPick(kind: ownerKind, ownerId: ownerId, subpath: file.subpath, name: file.name, isFolder: false))
            return
        }
        guard let loader = folderFileLoader else { return }
        Task { @MainActor in
            guard let downloaded = try? await loader.load(ownerKind, ownerId, file.subpath) else { return }
            switch action {
            case "folderTree.quickLook":
                _ = QuickLookLocalPreview.shared.present(data: downloaded.data, filename: downloaded.filename)
            case "folderTree.saveAs":
                _ = fachuanSaveData(downloaded.data, suggestedName: downloaded.filename)
            case "folderTree.sendToWeChat":
                _ = MacSharingBridge.deliverData(downloaded.data, filename: downloaded.filename, preferWeChat: true)
            case "folderTree.copyFileToClipboard":
                _ = MacSharingBridge.deliverData(downloaded.data, filename: downloaded.filename, preferWeChat: false)
            default:
                break
            }
        }
    }

    private func note(_ text: String) -> some View {
        Text(text)
            .font(FachuanType.meta)
            .foregroundStyle(FachuanColor.mutedForeground)
            .padding(.leading, CGFloat(depth) * 14 + 8)
            .padding(.vertical, 4)
    }
}

#Preview("Folder tree") {
    FolderTreeSheet(
        title: "合同材料",
        ownerKind: "contract",
        ownerId: 2,
        loadEntries: { subpath in
            if subpath.isEmpty {
                return FolderEntries(
                    browsable: true,
                    pathDisplay: "示例项目 / 合同材料",
                    subpath: "",
                    parentSubpath: "",
                    folders: [FolderEntry(name: "证据材料", subpath: "证据材料")],
                    files: [FolderFileEntry(name: "示例合同.docx", subpath: "示例合同.docx", size: 1024)]
                )
            }
            return FolderEntries(
                browsable: false,
                message: "未绑定文件夹",
                pathDisplay: "示例项目 / 合同材料 / 证据材料"
            )
        },
        onPick: { _ in }
    )
}
