import SwiftUI

@main
struct FachuanApp: App {
    @StateObject private var settings: SettingsStore
    @State private var model: AppModel

    init() {
        let settings = SettingsStore()
        _settings = StateObject(wrappedValue: settings)
        _model = State(initialValue: AppModel(settings: settings))
    }

    var body: some Scene {
        #if os(macOS)
        WindowGroup {
            AppRootView(settings: settings, model: model)
                .frame(minWidth: 900, minHeight: 600)
        }
        .defaultSize(width: 1100, height: 760)
        #else
        WindowGroup {
            AppRootView(settings: settings, model: model)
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
    let model: AppModel
    @State private var selectedTab: AppTab = .bot

    var body: some View {
        TabView(selection: $selectedTab) {
            BotTabView(model: model)
                .tabItem {
                    Label("法穿 Bot", systemImage: "bubble.left.and.bubble.right")
                }
                .tag(AppTab.bot)

            WebTabView(
                url: settings.webURLValue,
                apiBaseURL: settings.apiBaseURLValue,
                tokenRevision: model.tokenRevision,
                tokenProvider: { model.currentTokensSync() },
                onTokenReceived: { access, refresh in
                    Task { @MainActor in
                        model.saveWebTokens(access: access, refresh: refresh)
                    }
                },
                onLogout: {
                    Task { @MainActor in
                        model.webLogout()
                    }
                }
            )
            .tabItem {
                Label("法穿 Web", systemImage: "globe")
            }
            .tag(AppTab.web)
        }
        .task {
            await model.restore()
        }
    }
}
