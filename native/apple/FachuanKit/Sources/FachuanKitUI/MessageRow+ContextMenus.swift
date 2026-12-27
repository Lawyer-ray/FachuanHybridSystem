// MAC-01：消息流右键菜单挂载（助手整行 / 代码块 / 表格卡 / [Kn] 引用胶囊 + 通用挂载器）。
// 所有启停判据来自 FachuanKit.ContextMenuPlanner；这里只渲染、禁用态提示与回传动作 id。
// SwiftUI `.contextMenu` 不受 macOS 27 `NSMenuItem` title 截断回归影响，截断提示统一用 `.help`。
import Foundation
import SwiftUI
import FachuanKit

/// 通用右键菜单内容：按 `[ContextActionItem]` 顺序渲染；`items` 为空时（隐私锁/无能力）不挂菜单。
public struct FachuanContextMenuContent: View {
    public let items: [ContextActionItem]
    public let onSelect: @MainActor (String) -> Void

    public init(items: [ContextActionItem], onSelect: @escaping @MainActor (String) -> Void) {
        self.items = items
        self.onSelect = onSelect
    }

    public var body: some View {
        ForEach(items) { item in
            Button(role: item.isDestructive ? .destructive : nil) {
                onSelect(item.id)
            } label: {
                Label(item.title, systemImage: item.systemImage)
            }
            .disabled(!item.isEnabled)
            .help(item.isEnabled ? item.title : (item.disabledReason ?? item.title))
            .accessibilityLabel(item.isEnabled ? item.title : "\(item.title)（\(item.disabledReason ?? "不可用")）")
        }
    }
}

/// 通用挂载 modifier：`items.isEmpty` 时直接返回原视图（不展示空菜单）。
struct FachuanContextMenuModifier: ViewModifier {
    let items: [ContextActionItem]
    let onSelect: @MainActor (String) -> Void

    @ViewBuilder
    func body(content: Content) -> some View {
        if items.isEmpty {
            content
        } else {
            content.contextMenu {
                FachuanContextMenuContent(items: items, onSelect: onSelect)
            }
        }
    }
}

public extension View {
    /// 通用右键菜单挂载（九类对象共用）。
    func fachuanContextMenu(
        items: [ContextActionItem],
        onSelect: @escaping @MainActor (String) -> Void
    ) -> some View {
        modifier(FachuanContextMenuModifier(items: items, onSelect: onSelect))
    }

    /// 助手整行右键菜单（复制 Markdown / 纯文本 / 取回草稿 / 编辑后另发 / 复制到新会话 / 候选稿 / 案件笔记 / 重生成 / 继续写）。
    func fachuanAssistantContextMenu(
        message: CopilotMessage,
        canRegenerate: Bool,
        canContinue: Bool,
        canInsertToDraft: Bool,
        canCopyToNewSession: Bool,
        canOpenCandidateDraft: Bool,
        canSaveAsMemoryNote: Bool,
        capabilities: ContextMenuCapabilities,
        onSelect: @escaping @MainActor (String) -> Void
    ) -> some View {
        let hasContent = !message.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let items = ContextMenuPlanner.assistantRow(
            hasContent: hasContent,
            hasServerId: message.serverId != nil,
            canRegenerate: canRegenerate,
            canContinue: canContinue,
            canInsertToDraft: canInsertToDraft,
            canCopyToNewSession: canCopyToNewSession,
            canOpenCandidateDraft: canOpenCandidateDraft,
            canSaveAsMemoryNote: canSaveAsMemoryNote,
            capabilities: capabilities
        )
        return fachuanContextMenu(items: items, onSelect: onSelect)
    }

    /// 代码块右键菜单（复制代码 / 另存为脚本文件）。
    func fachuanCodeBlockContextMenu(
        code: String,
        canSaveAsScript: Bool,
        capabilities: ContextMenuCapabilities,
        onSelect: @escaping @MainActor (String) -> Void
    ) -> some View {
        let items = ContextMenuPlanner.codeBlock(
            hasCode: !code.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
            canSaveAsScript: canSaveAsScript,
            capabilities: capabilities
        )
        return fachuanContextMenu(items: items, onSelect: onSelect)
    }

    /// 表格卡右键菜单（复制单元格 / 复制本行 / 复制整表 TSV / 导出 .xlsx）。
    func fachuanTableContextMenu(
        cellText: String,
        rowText: String,
        tsvText: String,
        canExportXLSX: Bool,
        capabilities: ContextMenuCapabilities,
        onSelect: @escaping @MainActor (String) -> Void
    ) -> some View {
        let items = ContextMenuPlanner.tableCard(
            cellText: cellText,
            rowText: rowText,
            tsvText: tsvText,
            canExportXLSX: canExportXLSX,
            capabilities: capabilities
        )
        return fachuanContextMenu(items: items, onSelect: onSelect)
    }

    /// `[Kn]` 引用胶囊右键菜单（成果区打开 / QuickLook / 复制标准法律引注 / 保存原件）。
    func fachuanCitationContextMenu(
        evidence: EvidenceItem,
        hasOriginal: Bool,
        capabilities: ContextMenuCapabilities,
        onSelect: @escaping @MainActor (String) -> Void
    ) -> some View {
        let items = ContextMenuPlanner.citationChip(
            isConflict: evidence.conflict,
            hasOriginal: hasOriginal,
            capabilities: capabilities
        )
        return fachuanContextMenu(items: items, onSelect: onSelect)
    }
}
