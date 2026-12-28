// MAC-01：法院短信列表行右键菜单挂载 modifier（独立文件，避免把 503 行的
// MenuBarCourtSmsPane+DetailAndActions.swift 顶破存量行数水位）。
import SwiftUI
import FachuanKit

struct CourtSmsRowContextMenu: ViewModifier {
    let item: CourtSmsItem
    let store: MenuBarWorkbenchStore

    func body(content: Content) -> some View {
        content.fachuanMenuBarCourtSmsContextMenu(
            item: item,
            capabilities: ContextMenuCapabilities(
                isLoggedIn: true, isStreaming: false, isPrivacyShielded: false,
                hasWeChatService: MacSharingBridge.isWeChatAvailable
            )
        ) { action in
            switch action {
            case "menubar.courtSms.openDetail":
                store.openCourtSmsDetail(item.id)
            case "menubar.courtSms.copyContent":
                fachuanCopy(item.content)
            default:
                break
            }
        }
    }
}
