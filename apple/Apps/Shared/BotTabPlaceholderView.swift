import SwiftUI

/// 「法穿 Bot」Tab 的占位壳。
///
/// TODO(集成): ui-bot lane 的 `FachuanKitUI` 与 kit-state 的 `CopilotStore` 就绪后，
/// 在此接入原生会话页（消息列表 + Composer + 审批/提问 Sheet），
/// 并用 `SettingsStore.lastSessionId` 恢复上次会话。
struct BotTabPlaceholderView: View {
    var body: some View {
        NavigationStack {
            ContentUnavailableView {
                Label("法穿 Bot · 原生会话（集成中）", systemImage: "bubble.left.and.bubble.right")
            } description: {
                Text("原生会话页将在集成阶段接入。")
            }
            .navigationTitle("法穿 Bot")
        }
    }
}
