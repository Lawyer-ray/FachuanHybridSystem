import SwiftUI

/// 壳层临时的登录态容器（仅内存）。
///
/// TODO(集成): kit-net lane 的 `AuthManager` / `KeychainStore` 交付后，删除本类并改为：
/// - 启动时 `AuthManager.restoreSession()` 从 Keychain 恢复 token，`tokenProvider` 读 `AuthManager`；
/// - `onTokenReceived` 调 `AuthManager.save(tokens:)`，`onLogout` 调 `AuthManager.logout()`；
/// - Web 侧的 token 刷新经 `nativeAuth` 桥回 `AuthManager`（Token 单点：只有它能调 `/token/refresh`）。
/// 当前不 import FachuanKit，避免壳层依赖尚未交付的网络类型。
final class WebSessionState: ObservableObject {
    @Published private(set) var tokens: (access: String, refresh: String)?

    func store(access: String, refresh: String) {
        tokens = (access: access, refresh: refresh)
    }

    func clear() {
        tokens = nil
    }
}

@main
struct FachuanApp: App {
    @StateObject private var settings = SettingsStore()
    @StateObject private var webSession = WebSessionState()

    var body: some Scene {
        #if os(macOS)
        WindowGroup {
            AppRootView(settings: settings, webSession: webSession)
                .frame(minWidth: 900, minHeight: 600)
        }
        .defaultSize(width: 1100, height: 760)
        #else
        WindowGroup {
            AppRootView(settings: settings, webSession: webSession)
        }
        #endif
    }
}

private enum AppTab: Hashable {
    case bot
    case web
}

private struct AppRootView: View {
    @ObservedObject var settings: SettingsStore
    @ObservedObject var webSession: WebSessionState
    @State private var selectedTab: AppTab = .bot

    var body: some View {
        TabView(selection: $selectedTab) {
            BotTabPlaceholderView()
                .tabItem {
                    Label("法穿 Bot", systemImage: "bubble.left.and.bubble.right")
                }
                .tag(AppTab.bot)

            WebTabView(
                url: settings.webURLValue,
                apiBaseURL: settings.apiBaseURLValue,
                tokenProvider: { webSession.tokens },
                onTokenReceived: { access, refresh in
                    webSession.store(access: access, refresh: refresh)
                },
                onLogout: {
                    webSession.clear()
                }
            )
            .tabItem {
                Label("法穿 Web", systemImage: "globe")
            }
            .tag(AppTab.web)
        }
    }
}
