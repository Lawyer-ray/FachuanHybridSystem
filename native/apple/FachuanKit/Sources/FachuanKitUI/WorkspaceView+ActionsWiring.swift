// MAC-10 / MAC-17：成果区动作接线——Word 红线修订 `.docx` 导出、本地 Word 编辑会话环境桥、
// 出庭证据册合成与场控打印入口。`LocalDocumentEditSession` 属于 Apps/macOS 目标，本文件只暴露
// EnvironmentKey 由壳层注入；所有 AppKit 存盘 / 打印调用均以 `#if os(macOS)` 隔离。
import Foundation
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

// MARK: - MAC-10：Word 红线修订导出（DocxTrackChangesExporter）

public enum FachuanTrackedDocxExport {
    public static let fallbackBaseName = "候选稿-红线修订稿"

    /// 红线稿建议文件名：沿用原件名并追加「-红线修订稿」，不覆盖原文件。
    public static func suggestedFileName(for preview: DraftPreview) -> String {
        let base: String
        if let documentKey = preview.documentKey, !documentKey.isEmpty {
            let segment = documentKey.split(separator: "/").last.map(String.init) ?? documentKey
            let stem = (segment as NSString).deletingPathExtension.trimmingCharacters(in: .whitespacesAndNewlines)
            base = stem.isEmpty ? fallbackBaseName : "\(stem)-红线修订稿"
        } else {
            base = "\(fallbackBaseName)-v\(max(1, preview.draftRevision))"
        }
        return "\(base).docx"
    }
}

/// 导出标准 Word 红线修订稿并落盘：macOS 弹系统存盘面板，iOS 走系统分享；返回状态提示文本。
@MainActor
public func fachuanExportTrackedDocx(_ preview: DraftPreview, isPrivacyShielded: Bool = false) -> String {
    guard !isPrivacyShielded, !FachuanFilePreviewAccess.isPrivacyShielded() else {
        return "隐私遮罩中已阻止导出"
    }
    do {
        let data = try DocxTrackChangesExporter.exportFromDraftPreview(preview)
        let name = FachuanTrackedDocxExport.suggestedFileName(for: preview)
        guard let saved = fachuanSaveWorkspaceExport(data, suggestedName: name) else {
            return "已取消导出"
        }
        return "已导出 Word 红线修订稿：\(saved)"
    } catch {
        return "导出 Word 红线修订稿失败：\(error.localizedDescription)"
    }
}

@MainActor
private func fachuanSaveWorkspaceExport(_ data: Data, suggestedName: String) -> String? {
    #if os(macOS)
    let panel = NSSavePanel()
    panel.nameFieldStringValue = suggestedName
    panel.canCreateDirectories = true
    guard panel.runModal() == .OK, let url = panel.url else { return nil }
    do {
        try data.write(to: url, options: .atomic)
        return url.lastPathComponent
    } catch {
        return nil
    }
    #else
    return fachuanSaveData(data, suggestedName: suggestedName)
    #endif
}

// MARK: - MAC-10：本地 Word 编辑会话桥（壳层注入）

/// 点击「在本地 Word 中编辑并追踪…」时交给壳层的最小可信上下文。
/// 壳层据此创建 `LocalDocumentEditSession`（`loadedData` 已加载时可直接复用，否则由壳层按锚点读取原件）。
public struct FachuanLocalWordEditContext: Equatable, Sendable {
    public let accountIdentifier: String
    public let ownerKind: String
    public let ownerID: Int
    public let subpath: String
    public let filename: String
    public let baseVersion: String?
    public let loadedData: Data?
    public let loadedLastModified: String?

    public init(
        accountIdentifier: String,
        ownerKind: String,
        ownerID: Int,
        subpath: String,
        filename: String,
        baseVersion: String? = nil,
        loadedData: Data? = nil,
        loadedLastModified: String? = nil
    ) {
        self.accountIdentifier = accountIdentifier
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.subpath = subpath
        self.filename = filename
        self.baseVersion = baseVersion
        self.loadedData = loadedData
        self.loadedLastModified = loadedLastModified
    }
}

/// 壳层注入的本地 Word 编辑处理器（与 `FachuanFolderFileLoader` 同类壳层运行时桥）。
public struct FachuanLocalWordEditHandler: @unchecked Sendable {
    public let handle: @MainActor (FachuanLocalWordEditContext) -> Void

    public init(handle: @escaping @MainActor (FachuanLocalWordEditContext) -> Void) {
        self.handle = handle
    }
}

private struct FachuanLocalWordEditHandlerKey: EnvironmentKey {
    static let defaultValue: FachuanLocalWordEditHandler? = nil
}

public extension EnvironmentValues {
    /// 为 nil 时成果区不显示「在本地 Word 中编辑并追踪…」按钮（不报错、不降级入口）。
    var fachuanLocalWordEditHandler: FachuanLocalWordEditHandler? {
        get { self[FachuanLocalWordEditHandlerKey.self] }
        set { self[FachuanLocalWordEditHandlerKey.self] = newValue }
    }
}

struct LocalWordEditActionHost: View {
    let anchor: (ownerKind: String, ownerId: Int, subpath: String)?
    let accountIdentifier: String
    let loadedFile: DownloadedFolderFile?
    let baseVersion: String?
    @Environment(\.fachuanLocalWordEditHandler) private var handler
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    var body: some View {
        let blocked = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        if let handler, let anchor, !blocked {
            Button("在本地 Word 中编辑并追踪…") {
                handler.handle(makeContext(anchor))
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .help("写入本机受管编辑沙箱并唤起 Word/WPS，保存后提示查看差异并同步回案卷库")
            .accessibilityIdentifier("workspace.localWordEdit")
        }
    }

    private func makeContext(
        _ anchor: (ownerKind: String, ownerId: Int, subpath: String)
    ) -> FachuanLocalWordEditContext {
        let fallbackName = (anchor.subpath as NSString).lastPathComponent
        let loadedName = loadedFile?.filename.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return FachuanLocalWordEditContext(
            accountIdentifier: accountIdentifier,
            ownerKind: anchor.ownerKind,
            ownerID: anchor.ownerId,
            subpath: anchor.subpath,
            filename: loadedName.isEmpty ? fallbackName : loadedName,
            baseVersion: baseVersion,
            loadedData: loadedFile?.data,
            loadedLastModified: loadedFile?.lastModified
        )
    }
}

// MARK: - MAC-17 / MAC-18 / MAC-20：成果区复合高阶动作条（证据册 / 双屏投送 / 质证表导出）

/// 把证据册预填充、双屏外屏投送与证据核验导出收在一行容器内，不增加 `WorkspaceView.swift` 行数。
struct WorkspacePowerActionStrip: View {
    let loadedFile: DownloadedFolderFile?
    @Environment(\.fachuanPresenterPushHandler) private var presenter
    @Environment(\.fachuanVerificationBridge) private var verificationBridge
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    private var initialEvidence: [BinderEvidenceItem] {
        guard let loadedFile else { return [] }
        let stem = (loadedFile.filename as NSString).deletingPathExtension
        guard let item = EvidenceBinderFileImporter.makeItem(
            title: stem.isEmpty ? loadedFile.filename : stem,
            filename: loadedFile.filename,
            data: loadedFile.data
        ) else { return [] }
        return [item]
    }

    var body: some View {
        let blocked = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        if !blocked {
            FlowLayoutRow(spacing: FachuanSpacing.xs) {
                EvidenceBinderActionHost(initialEvidence: initialEvidence)
                if let presenter, let loadedFile, loadedFile.filename.lowercased().hasSuffix(".pdf") {
                    Button(presenter.isPresenting() ? "投送此卷宗至外屏" : "开启外屏质证并投送") {
                        presenter.pushEvidence(loadedFile.data, 0, nil)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .fachuanFont(.micro)
                    .accessibilityIdentifier("workspace.pushToPresenter")
                }
                if let verificationBridge, !verificationBridge.records.values.allSatisfy(\.isEmpty) {
                    Menu("导出质证表…") {
                        Button("导出 Markdown（《证据三性质证表》）") { verificationBridge.onExportMarkdown() }
                        Button("导出 CSV 表格") { verificationBridge.onExportCSV() }
                    }
                    .menuStyle(.borderlessButton)
                    .controlSize(.small)
                    .fachuanFont(.micro)
                    .accessibilityIdentifier("workspace.exportVerifications")
                }
            }
        }
    }
}

private struct FlowLayoutRow<Content: View>: View {
    let spacing: CGFloat
    @ViewBuilder let content: Content

    var body: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: spacing) { content }
            VStack(alignment: .leading, spacing: spacing) { content }
        }
    }
}

// MARK: - MAC-17：出庭证据册合成与场控打印入口

public struct EvidenceBinderActionHost: View {
    private let initialEvidence: [BinderEvidenceItem]
    private let config: BinderConfig
    @State private var showsWorkshop = false
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    public init(
        initialEvidence: [BinderEvidenceItem] = [],
        config: BinderConfig = BinderConfig()
    ) {
        self.initialEvidence = initialEvidence
        self.config = config
    }

    public var body: some View {
        let blocked = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        Group {
            if !blocked {
                Button("出庭证据册合成与场控打印…") { showsWorkshop = true }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    .fachuanFont(.micro)
                    .accessibilityIdentifier("workspace.evidenceBinder")
                    .sheet(isPresented: $showsWorkshop) {
                        EvidenceBinderWorkshopView(
                            initialEvidence: initialEvidence,
                            config: config,
                            onExport: { result in
                                guard !blocked else { return }
                                Self.exportVolumes(result)
                            },
                            onPrint: { data in
                                guard !blocked else { return }
                                Self.printBinder(data)
                            },
                            onClose: { showsWorkshop = false }
                        )
                    }
            }
        }
        .onChange(of: blocked) { _, isBlocked in
            if isBlocked { showsWorkshop = false }
        }
    }

    /// macOS 逐卷弹保存面板导出分卷 PDF；iOS 降级为合并 PDF 走系统分享。
    @MainActor
    static func exportVolumes(_ result: BinderComposeResult) {
        guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
        #if os(macOS)
        for volume in result.splitVolumes {
            _ = fachuanSaveWorkspaceExport(volume.data, suggestedName: volume.fileName)
        }
        #else
        _ = fachuanSaveWorkspaceExport(result.mergedData, suggestedName: "出庭证据册-合并.pdf")
        #endif
    }

    /// macOS 走双面长边翻转系统打印面板；iOS 降级为分享面板（可存「文件」后打印）。
    @MainActor
    static func printBinder(_ data: Data) {
        guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
        #if os(macOS)
        _ = EvidenceBinderPrinter.printPDF(data, jobTitle: "出庭证据册", duplex: true)
        #else
        _ = fachuanSaveWorkspaceExport(data, suggestedName: "出庭证据册-场控打印.pdf")
        #endif
    }
}
