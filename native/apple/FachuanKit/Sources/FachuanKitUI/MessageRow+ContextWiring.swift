// MAC-01 / MAC-02 壳层接线：MessageRow 助手行与 [Kn] 引用胶囊右键菜单、原件 QuickLook / 另存，
// 以及 App 壳注入的文件夹原件加载与隐私锁运行时桥。
import Foundation
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#endif

// MARK: - 壳层注入：原件读取与隐私遮罩同源

/// 壳层注入的受管文件夹原件读取器（只回调 `DownloadedFolderFile`，不把长寿命状态带进 FachuanKitUI）。
public struct FachuanFolderFileLoader: @unchecked Sendable {
    public let load: @MainActor (String, Int, String) async throws -> DownloadedFolderFile

    public init(load: @escaping @MainActor (String, Int, String) async throws -> DownloadedFolderFile) {
        self.load = load
    }
}

public enum FachuanFilePreviewAccessError: Error, Sendable {
    case unavailable
}

/// `FachuanKitUI` 的壳层运行时桥：壳层启动时注入原件读取器与 App 级隐私遮罩状态；
/// 未注入的预览 / 单测环境默认不读原件、不拦截。
@MainActor
public enum FachuanFilePreviewAccess {
    public static var folderFileLoader: FachuanFolderFileLoader?
    public static var isPrivacyShielded: @MainActor () -> Bool = { false }
}

private struct FachuanPrivacyShieldedKey: EnvironmentKey {
    static let defaultValue = false
}

private struct FachuanFolderFileLoaderKey: EnvironmentKey {
    static let defaultValue: FachuanFolderFileLoader? = nil
}

public extension EnvironmentValues {
    var fachuanPrivacyShielded: Bool {
        get { self[FachuanPrivacyShieldedKey.self] }
        set { self[FachuanPrivacyShieldedKey.self] = newValue }
    }

    var fachuanFolderFileLoader: FachuanFolderFileLoader? {
        get { self[FachuanFolderFileLoaderKey.self] }
        set { self[FachuanFolderFileLoaderKey.self] = newValue }
    }
}

// MARK: - 共用落地：QuickLook / 另存原件

@MainActor
public func fachuanQuickLookFolderFile(
    ownerKind: String,
    ownerId: Int,
    subpath: String,
    fallbackName: String,
    loader: FachuanFolderFileLoader?
) {
    guard !FachuanFilePreviewAccess.isPrivacyShielded(), let loader else { return }
    Task { @MainActor in
        guard let file = try? await loader.load(ownerKind, ownerId, subpath) else { return }
        guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return }
        let trimmed = file.filename.trimmingCharacters(in: .whitespacesAndNewlines)
        _ = QuickLookLocalPreview.shared.present(
            data: file.data,
            filename: trimmed.isEmpty ? fallbackName : trimmed
        )
    }
}

@MainActor
@discardableResult
public func fachuanSaveOriginalFile(_ file: DownloadedFolderFile) -> Bool {
    guard !FachuanFilePreviewAccess.isPrivacyShielded() else { return false }
    #if os(macOS)
    let panel = NSSavePanel()
    panel.nameFieldStringValue = file.filename
    panel.canCreateDirectories = true
    guard panel.runModal() == .OK, let url = panel.url else { return false }
    do {
        try file.data.write(to: url, options: [.atomic])
        return true
    } catch {
        return false
    }
    #else
    return false
    #endif
}

// MARK: - 菜单栏发票原件目标

public struct FachuanFolderQuickLookTarget: Equatable, Sendable {
    public let ownerKind: String
    public let ownerId: Int
    public let subpath: String
    public let fallbackName: String

    public init(ownerKind: String, ownerId: Int, subpath: String, fallbackName: String) {
        self.ownerKind = ownerKind
        self.ownerId = ownerId
        self.subpath = subpath
        self.fallbackName = fallbackName
    }
}

@MainActor
public func fachuanInvoiceQuickLookTarget(
    store: MenuBarWorkbenchStore,
    selectedConfirmed: ConfirmedInvoice?
) -> FachuanFolderQuickLookTarget? {
    let invoice: InvoiceIntakeItem?
    if let selected = store.selectedInvoiceIntake {
        invoice = selected
    } else if let selectedConfirmed {
        invoice = store.invoiceIntakes.first { $0.invoiceId == selectedConfirmed.invoiceId }
    } else {
        invoice = nil
    }
    guard let invoice,
          let ownerId = invoice.confirmedContractId ?? invoice.suggestedContractId,
          ownerId > 0 else { return nil }
    let subpath = invoice.invoiceFolderSubpath.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !subpath.isEmpty else { return nil }
    let fallback = invoice.invoiceDisplayFilename.trimmingCharacters(in: .whitespacesAndNewlines)
    return FachuanFolderQuickLookTarget(
        ownerKind: "contract",
        ownerId: ownerId,
        subpath: subpath,
        fallbackName: fallback
    )
}

@MainActor
public func fachuanRunInvoiceQuickLook(
    store: MenuBarWorkbenchStore,
    selectedConfirmed: ConfirmedInvoice?
) {
    guard let target = fachuanInvoiceQuickLookTarget(store: store, selectedConfirmed: selectedConfirmed) else { return }
    fachuanQuickLookFolderFile(
        ownerKind: target.ownerKind,
        ownerId: target.ownerId,
        subpath: target.subpath,
        fallbackName: target.fallbackName,
        loader: FachuanFilePreviewAccess.folderFileLoader
    )
}

// MARK: - MessageRow 助手行右键

extension View {
    func fachuanAssistantRowContext(_ row: MessageRow) -> some View {
        modifier(FachuanAssistantRowContextModifier(row: row))
    }

    func fachuanCitationRowContext(
        _ row: MessageRow,
        item: EvidenceItem,
        open: @escaping @MainActor () -> Void
    ) -> some View {
        modifier(FachuanCitationRowContextModifier(row: row, item: item, open: open))
    }
}

private struct FachuanAssistantRowContextModifier: ViewModifier {
    let row: MessageRow
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded

    func body(content: Content) -> some View {
        let message = row.message
        let isPrivacyShielded = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        let capabilities = ContextMenuCapabilities(
            isLoggedIn: true,
            isStreaming: message.streaming,
            isPrivacyShielded: isPrivacyShielded,
            hasWeChatService: false,
            canEditAndResend: row.onEditAndResend != nil,
            isHighRiskLocked: false
        )
        return content.fachuanAssistantContextMenu(
            message: message,
            canRegenerate: Self.canRegenerate(message),
            canContinue: Self.canContinue(message),
            canInsertToDraft: row.onInsertToDraft != nil,
            canCopyToNewSession: row.onCopyToNewSession != nil,
            canOpenCandidateDraft: row.onOpenCandidateDraft != nil,
            canSaveAsMemoryNote: row.onSaveAsMemoryNote != nil,
            capabilities: capabilities
        ) { action in
            Self.handle(action, row: row)
        }
    }

    private static func canRegenerate(_ message: CopilotMessage) -> Bool {
        guard message.role == .assistant, message.serverId != nil, !message.streaming else { return false }
        return message.finishReason == nil || message.finishReason == "ok" || message.finishReason == "degraded"
    }

    private static func canContinue(_ message: CopilotMessage) -> Bool {
        guard message.role == .assistant, message.serverId != nil, !message.streaming else { return false }
        if message.truncated { return true }
        return message.finishReason == "cancelled" || message.finishReason == "error"
    }

    @MainActor
    private static func handle(_ action: String, row: MessageRow) {
        switch action {
        case "assistant.copyMarkdown":
            fachuanCopy(SessionExporter.messageCopyText(row.message, markdown: true))
        case "assistant.copyPlainText":
            fachuanCopy(SessionExporter.messageCopyText(row.message, markdown: false))
        case "assistant.insertToDraft":
            guard let draft = MessageActions.retrieveDraft(from: row.message) else { return }
            row.onInsertToDraft?(draft.insertionText)
        case "assistant.editAndResend":
            row.onEditAndResend?(row.message)
        case "assistant.copyToNewSession":
            guard let copy = MessageActions.copyToNewSession(from: row.message) else { return }
            row.onCopyToNewSession?(copy.seedText)
        case "assistant.openCandidateDraft":
            row.onOpenCandidateDraft?(row.message)
        case "assistant.saveAsMemoryNote":
            row.onSaveAsMemoryNote?(row.message)
        case "assistant.regenerate":
            guard let serverId = row.message.serverId else { return }
            row.onRegenerate?(serverId, .regenerate)
        case "assistant.continueWriting":
            guard let serverId = row.message.serverId else { return }
            row.onRegenerate?(serverId, .continue)
        default:
            break
        }
    }
}

// MARK: - [Kn] 引用胶囊右键

private struct FachuanCitationRowContextModifier: ViewModifier {
    let row: MessageRow
    let item: EvidenceItem
    let open: @MainActor () -> Void
    @Environment(\.fachuanPrivacyShielded) private var environmentPrivacyShielded
    @Environment(\.fachuanFolderFileLoader) private var environmentFolderFileLoader

    func body(content: Content) -> some View {
        let loader = environmentFolderFileLoader ?? FachuanFilePreviewAccess.folderFileLoader
        let isPrivacyShielded = environmentPrivacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        let anchor = Self.originalAnchor(for: item, scope: row.evidenceScope)
        let hasOriginal = loader != nil && anchor != nil && !item.conflict
        let capabilities = ContextMenuCapabilities(
            isLoggedIn: true,
            isStreaming: row.message.streaming,
            isPrivacyShielded: isPrivacyShielded
        )
        return content.fachuanCitationContextMenu(
            evidence: item,
            hasOriginal: hasOriginal,
            capabilities: capabilities
        ) { action in
            Self.handle(action, item: item, anchor: anchor, loader: loader, open: open)
        }
    }

    private static func originalAnchor(
        for evidence: EvidenceItem,
        scope: SessionScope?
    ) -> (ownerKind: String, ownerId: Int, subpath: String)? {
        if let raw = evidence.subpath,
           let subpath = DocumentKey.trustedSubpath(raw), subpath.contains("."),
           let refId = evidence.refId, refId > 0,
           evidence.kind == "case" || evidence.kind == "contract" {
            return (evidence.kind, refId, subpath)
        }
        guard let scope, scope.kind != .chat, let refId = scope.refId, refId > 0,
              let subpath = DocumentKey.trustedSubpath(evidence.name), subpath.contains(".") else {
            return nil
        }
        return (scope.kind == .caseGroup ? "case" : "contract", refId, subpath)
    }

    @MainActor
    private static func handle(
        _ action: String,
        item: EvidenceItem,
        anchor: (ownerKind: String, ownerId: Int, subpath: String)?,
        loader: FachuanFolderFileLoader?,
        open: @MainActor () -> Void
    ) {
        switch action {
        case "citation.openInWorkspace":
            open()
        case "citation.copyLegalCitation":
            fachuanCopy(LegalCitationFormatter.format(evidence: item))
        case "citation.quickLook":
            guard let anchor else { return }
            fachuanQuickLookFolderFile(
                ownerKind: anchor.ownerKind,
                ownerId: anchor.ownerId,
                subpath: anchor.subpath,
                fallbackName: item.name,
                loader: loader
            )
        case "citation.saveOriginal":
            guard let anchor, let loader else { return }
            Task { @MainActor in
                guard let file = try? await loader.load(anchor.ownerKind, anchor.ownerId, anchor.subpath) else { return }
                _ = fachuanSaveOriginalFile(file)
            }
        default:
            break
        }
    }
}
