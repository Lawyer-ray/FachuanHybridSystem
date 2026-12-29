// MAC-01：法院短信列表行右键菜单挂载 modifier（独立文件，避免把 503 行的
// MenuBarCourtSmsPane+DetailAndActions.swift 顶破存量行数水位）。
import SwiftUI
import FachuanKit

struct CourtSmsRowContextMenu: ViewModifier {
    let item: CourtSmsItem
    let store: MenuBarWorkbenchStore
    @Environment(\.fachuanPrivacyShielded) private var privacyShielded

    func body(content: Content) -> some View {
        let shielded = privacyShielded || FachuanFilePreviewAccess.isPrivacyShielded()
        content.fachuanMenuBarCourtSmsContextMenu(
            item: item,
            capabilities: ContextMenuCapabilities(
                isLoggedIn: true, isStreaming: false, isPrivacyShielded: shielded,
                hasWeChatService: MacSharingBridge.isWeChatAvailable
            )
        ) { action in
            switch action {
            case "menubar.courtSms.openDetail":
                store.openCourtSmsDetail(item.id)
            case "menubar.courtSms.copyContent":
                fachuanCopy(item.content)
            case "menubar.courtSms.sendToWeChat", "menubar.courtSms.copyFileToClipboard":
                let preferWeChat = action == "menubar.courtSms.sendToWeChat"
                Task { @MainActor in
                    if let doc = await store.downloadCourtSmsDocument(smsId: item.id, refIndex: 0) {
                        _ = MacSharingBridge.deliverData(doc.data, filename: doc.filename, preferWeChat: preferWeChat)
                    } else {
                        store.openCourtSmsDetail(item.id)
                    }
                }
            default:
                break
            }
        }
    }
}
