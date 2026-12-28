// MAC-01：菜单栏工作台三页签行级右键菜单（法院短信 / 收件箱 / 收款与发票）。
// 纯值输入 + `@MainActor` 动作闭包，不引用 Store / AppModel；下载、微信直投、剪贴板兜底由壳层在 onAction 中执行。
import Foundation
import SwiftUI
import FachuanKit

public extension View {
    /// 法院短信列表行右键（含微信官方扩展 + 剪贴板兜底双通道；已完成且有文书时才可发送/复制文件）。
    func fachuanMenuBarCourtSmsContextMenu(
        item: CourtSmsItem,
        capabilities: ContextMenuCapabilities,
        onAction: @escaping @MainActor (String) -> Void
    ) -> some View {
        let items = ContextMenuPlanner.menuBarCourtSmsRow(
            hasContent: !item.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
            hasDocuments: item.hasDocuments,
            isCompleted: item.isCompleted,
            capabilities: capabilities
        )
        return fachuanContextMenu(items: items, onSelect: onAction)
    }

    /// 收件箱消息行右键（标记已读/未读、复制主题、微信直投、剪贴板兜底、转材料包、归档）。
    func fachuanMenuBarInboxContextMenu(
        row: InboxMessageRow,
        capabilities: ContextMenuCapabilities,
        onAction: @escaping @MainActor (String) -> Void
    ) -> some View {
        let items = ContextMenuPlanner.menuBarInboxRow(
            hasSubject: !row.subject.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
            hasAttachments: row.hasAttachments,
            isUnread: row.isUnread,
            canConvert: InboxDisplay.canConvert(row),
            canArchive: InboxDisplay.canArchive(row),
            capabilities: capabilities
        )
        return fachuanContextMenu(items: items, onSelect: onAction)
    }

    /// 收款待认领行右键（无发票原件文件，发送/复制文件通道保持禁用并说明原因）。
    func fachuanMenuBarPaymentContextMenu(
        item: PaymentIntakeItem,
        capabilities: ContextMenuCapabilities,
        onAction: @escaping @MainActor (String) -> Void
    ) -> some View {
        let amount = item.amount.trimmingCharacters(in: .whitespacesAndNewlines)
        let displayPayer = item.displayPayer.trimmingCharacters(in: .whitespacesAndNewlines)
        let payer = item.payerName.trimmingCharacters(in: .whitespacesAndNewlines)
        let items = ContextMenuPlanner.menuBarFinanceRow(
            kind: .payment,
            isPending: item.isPending,
            hasSummaryText: !amount.isEmpty || !displayPayer.isEmpty || !payer.isEmpty,
            hasInvoiceFile: false,
            capabilities: capabilities
        )
        return fachuanContextMenu(items: items, onSelect: onAction)
    }

    /// 发票待认领行右键（含微信官方扩展 + 剪贴板兜底双通道；发票原件已生成时启用）。
    func fachuanMenuBarInvoiceContextMenu(
        item: InvoiceIntakeItem,
        capabilities: ContextMenuCapabilities,
        onAction: @escaping @MainActor (String) -> Void
    ) -> some View {
        let total = (item.totalAmount ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let buyer = item.buyerName.trimmingCharacters(in: .whitespacesAndNewlines)
        let filename = item.invoiceDisplayFilename.trimmingCharacters(in: .whitespacesAndNewlines)
        let items = ContextMenuPlanner.menuBarFinanceRow(
            kind: .invoice,
            isPending: item.status == "pending",
            hasSummaryText: !total.isEmpty || !buyer.isEmpty,
            hasInvoiceFile: !filename.isEmpty || item.invoiceId != nil,
            capabilities: capabilities
        )
        return fachuanContextMenu(items: items, onSelect: onAction)
    }
}
