// MAC-01：收款与发票行级右键菜单动作接线（独立文件，保持 MenuBarFinancePane.swift ≤ 500 行）。
import SwiftUI
import FachuanKit

struct PaymentRowContextMenu: ViewModifier {
    let item: PaymentIntakeItem
    let store: MenuBarWorkbenchStore

    func body(content: Content) -> some View {
        content.fachuanMenuBarPaymentContextMenu(
            item: item,
            capabilities: ContextMenuCapabilities(
                isLoggedIn: true, isStreaming: false,
                isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded(),
                hasWeChatService: MacSharingBridge.isWeChatAvailable
            )
        ) { action in
            switch action {
            case "menubar.finance.openDetail":
                store.selectFinanceItem(.payment(item.id))
            case "menubar.finance.copySummary":
                let amt = MenuBarFinanceFormat.amountText(item.amount, empty: "金额未识别")
                fachuanCopy("\(MenuBarFinanceFormat.payerText(item)) · \(amt)")
            default:
                break
            }
        }
    }
}

struct InvoiceRowContextMenu: ViewModifier {
    let item: InvoiceIntakeItem
    let store: MenuBarWorkbenchStore

    func body(content: Content) -> some View {
        content.fachuanMenuBarInvoiceContextMenu(
            item: item,
            capabilities: ContextMenuCapabilities(
                isLoggedIn: true, isStreaming: false,
                isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded(),
                hasWeChatService: MacSharingBridge.isWeChatAvailable
            )
        ) { action in
            switch action {
            case "menubar.finance.openDetail":
                store.selectFinanceItem(.invoice(item.id))
            case "menubar.finance.copySummary":
                let amt = MenuBarFinanceFormat.amountText(item.totalAmount, empty: "金额未识别")
                fachuanCopy("\(MenuBarFinanceFormat.buyerText(item)) · \(amt)")
            case "menubar.finance.sendToWeChat":
                Task { @MainActor in
                    if let file = await store.fetchInvoiceFile(intakeId: item.id) {
                        _ = MacSharingBridge.deliverData(file.data, filename: file.filename, preferWeChat: true)
                    } else {
                        store.selectFinanceItem(.invoice(item.id))
                    }
                }
            case "menubar.finance.copyFileToClipboard":
                Task { @MainActor in
                    if let invoiceId = item.invoiceId, invoiceId > 0 {
                        _ = await store.copyConfirmedInvoice(
                            invoiceId: invoiceId,
                            displayFilename: item.invoiceDisplayFilename,
                            intakeId: item.id
                        )
                    } else if let file = await store.fetchInvoiceFile(intakeId: item.id) {
                        _ = MacSharingBridge.deliverData(file.data, filename: file.filename, preferWeChat: false)
                    } else {
                        store.selectFinanceItem(.invoice(item.id))
                    }
                }
            default:
                break
            }
        }
    }
}
