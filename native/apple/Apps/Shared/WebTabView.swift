import Observation
import SwiftUI
import WebKit
import FachuanKit
import FachuanKitUI

#if os(iOS)
import UIKit
#elseif os(macOS)
import AppKit
#endif

// MARK: - SwiftUI 封装

extension WebViewCoordinator: WebBridgeDispatching {
    var isWebMountedForBridge: Bool { webView != nil }
}

/// Web 内容进程恢复状态：只在连续终止（首次自动重载仍失败）时显示原生恢复占位。
@MainActor
@Observable
final class WebRenderRecovery {
    private(set) var isShowingRecovery = false
    private(set) var retryGeneration = 0

    func showRecovery() { isShowingRecovery = true }

    func requestRetry() {
        isShowingRecovery = false
        retryGeneration &+= 1
    }
}

/// Web 首次加载就绪状态：在 SPA 真正挂出内容前盖一层原生底，避免首帧白闪。
@MainActor
@Observable
final class WebFirstLoadState {
    private(set) var isReady = false

    func markReady() {
        if !isReady { isReady = true }
    }
}

/// Web 标签外壳：在 WKWebView 之上叠一层内容进程恢复占位（固定通用文案，不渲染业务内容）。
@MainActor
struct WebTabView: View {
    let url: URL
    let apiBaseURL: URL
    let dataStore: WKWebsiteDataStore
    let onAccessRequired: () -> Void
    let tokens: (access: String, refresh: String)?
    let onTokenReceived: (String, String) -> Void
    let onLogout: () -> Void
    let refreshHandler: () async -> (access: String, refresh: String)?
    var navigationRequest: (id: UUID, path: String)? = nil
    var isActive: Bool = true
    /// MAC-30：休眠控制器（缺省 nil 保持旧行为，iOS 调用方无需改）。
    var lifecycle: WebLifecycleController? = nil
    /// MAC-06：界面字号倍率（`settings.textScale`）；nil 保持旧行为（iOS 调用方不传）。
    var textScale: CGFloat? = nil
    /// MAC-06：并排工作台标记；true 时 documentStart 注入 `window.__FACHUAN_NATIVE_SPLIT__`。
    var splitLayout: Bool = false

    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var recovery = WebRenderRecovery()
    @State private var firstLoad = WebFirstLoadState()

    var body: some View {
        WebContentView(
            url: url,
            apiBaseURL: apiBaseURL,
            dataStore: dataStore,
            onAccessRequired: onAccessRequired,
            tokens: tokens,
            onTokenReceived: onTokenReceived,
            onLogout: onLogout,
            refreshHandler: refreshHandler,
            navigationRequest: navigationRequest,
            recovery: recovery,
            firstLoad: firstLoad,
            retryGeneration: recovery.retryGeneration,
            isActive: isActive,
            reduceMotion: reduceMotion,
            lifecycle: lifecycle,
            textScale: textScale,
            splitLayout: splitLayout
        )
        .onChange(of: isActive, initial: true) { _, active in
            lifecycle?.noteWebVisibilityChanged(isVisible: active)
        }
        .overlay {
            if !firstLoad.isReady {
                // 加载中的 WKWebView 是一张白纸（实测白屏一直到 React 挂出 #root，冷开 ≈370–600ms，
                // 暗色主题下尤刺眼）；盖一层与 Bot 同色的原生底，就绪后淡出。
                WebFirstLoadCoverView()
                    .transition(.opacity)
            }
        }
        .overlay {
            if recovery.isShowingRecovery {
                WebContentRecoveryView { recovery.requestRetry() }
            }
        }
        .animation(
            FachuanMotion.animation(.easeOut(duration: FachuanMotion.tabSwitchDuration), reduceMotion: reduceMotion),
            value: firstLoad.isReady
        )
        // 兜底：网络挂起等异常导致始终没有 didFinish 时，遮罩不能无限盖着。
        .task(id: firstLoad.isReady) {
            guard !firstLoad.isReady else { return }
            try? await Task.sleep(for: .seconds(8))
            guard !Task.isCancelled else { return }
            firstLoad.markReady()
        }
    }
}

/// Web 首次加载遮罩：只给中性底 + 小号进度指示，不承载任何业务内容。
private struct WebFirstLoadCoverView: View {
    var body: some View {
        ZStack {
            Rectangle()
                .fill(FachuanColor.background)
                .ignoresSafeArea()
            ProgressView()
                .progressViewStyle(.circular)
                .controlSize(.small)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("正在载入网页")
        .accessibilityIdentifier("web.firstLoad.cover")
    }
}

/// 内容进程连续终止后的原生恢复占位：只给原因与重试，不显示任何旧页面残留。
private struct WebContentRecoveryView: View {
    let onRetry: () -> Void

    var body: some View {
        ZStack {
            Rectangle()
                .fill(FachuanColor.background)
                .ignoresSafeArea()
            VStack(spacing: FachuanSpacing.md) {
                Image(systemName: "exclamationmark.triangle")
                    .font(.system(size: 24, weight: .semibold))
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text("网页内容已中断")
                    .font(FachuanType.title)
                    .foregroundStyle(FachuanColor.foreground)
                Text("系统回收了网页内容进程，页面已停止显示。")
                    .font(FachuanType.body)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .multilineTextAlignment(.center)
                    .frame(maxWidth: 320)
                Button("重新加载", action: onRetry)
                    .buttonStyle(.borderedProminent)
            }
            .padding(FachuanSpacing.xl)
        }
        .accessibilityElement(children: .combine)
        .accessibilityIdentifier("web.recovery")
    }
}

@MainActor
private struct WebContentView {
    let url: URL
    let apiBaseURL: URL
    let dataStore: WKWebsiteDataStore
    let onAccessRequired: () -> Void
    let tokens: (access: String, refresh: String)?
    let onTokenReceived: (String, String) -> Void
    let onLogout: () -> Void
    let refreshHandler: () async -> (access: String, refresh: String)?
    let navigationRequest: (id: UUID, path: String)?
    let recovery: WebRenderRecovery
    let firstLoad: WebFirstLoadState
    let retryGeneration: Int
    let isActive: Bool
    /// SwiftUI 只向 View 传递 `@Environment`；`NSViewRepresentable` 拿不到环境值，所以由 `WebTabView` 显式传入。
    let reduceMotion: Bool
    let lifecycle: WebLifecycleController?
    let textScale: CGFloat?
    let splitLayout: Bool

    func makeCoordinator() -> WebViewCoordinator {
        let coordinator = WebViewCoordinator(
            webURL: url,
            apiBaseURL: apiBaseURL,
            onAccessRequired: onAccessRequired,
            tokens: tokens,
            initialNavigationRequest: navigationRequest,
            recovery: recovery,
            firstLoad: firstLoad,
            onTokenReceived: onTokenReceived,
            onLogout: onLogout,
            refreshHandler: refreshHandler,
            splitLayout: splitLayout
        )
        if let lifecycle {
            coordinator.onActiveDownloadsChanged = { [weak lifecycle] count in
                lifecycle?.noteDownloadsChanged(count)
            }
            lifecycle.currentPageURL = { [weak coordinator] in coordinator?.webView?.url }
            lifecycle.onDirtyProbeRequest = { [weak coordinator, weak lifecycle] in
                coordinator?.probeCanHibernate { can in lifecycle?.noteDirtyProbe(can) }
            }
        }
        WebBridgeHostAdapter.shared.attach(coordinator: coordinator)
        return coordinator
    }
}

#if os(iOS)
extension WebContentView: UIViewRepresentable {
    func makeUIView(context: Context) -> WKWebView {
        WebViewCoordinator.makeWebView(
            coordinator: context.coordinator,
            dataStore: dataStore,
            apiBaseURL: apiBaseURL,
            webURL: url
        )
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        context.coordinator.update(webURL: url, apiBaseURL: apiBaseURL, tokens: tokens, navigationRequest: navigationRequest, retryGeneration: retryGeneration, webView: webView, textScale: textScale, splitLayout: splitLayout)
    }

    static func dismantleUIView(_ uiView: WKWebView, coordinator: WebViewCoordinator) {
        WebBridgeHostAdapter.shared.detach(coordinator: coordinator)
        coordinator.detach(from: uiView)
    }
}
#elseif os(macOS)
extension WebContentView: NSViewRepresentable {
    func makeNSView(context: Context) -> WKWebView {
        let webView = WebViewCoordinator.makeWebView(
            coordinator: context.coordinator,
            dataStore: dataStore,
            apiBaseURL: apiBaseURL,
            webURL: url
        )
        webView.isHidden = !isActive
        return webView
    }

    func updateNSView(_ webView: WKWebView, context: Context) {
        // 非激活标签必须设为 isHidden，否则 WKWebView 的 NSTrackingArea 会在 ZStack 底层继续劫持鼠标光标（变成 IBeam 选字态）。
        // 切回 Bot 时延迟到透明度淡出播完再隐藏（与 FachuanApp 标签切换动画对齐），否则第一帧就硬切；
        // 切到 Web 立即取消隐藏，才能参与淡入。
        context.coordinator.updateVisibility(isActive: isActive, reduceMotion: reduceMotion, webView: webView)
        context.coordinator.update(webURL: url, apiBaseURL: apiBaseURL, tokens: tokens, navigationRequest: navigationRequest, retryGeneration: retryGeneration, webView: webView, textScale: textScale, splitLayout: splitLayout)
    }

    static func dismantleNSView(_ nsView: WKWebView, coordinator: WebViewCoordinator) {
        WebBridgeHostAdapter.shared.detach(coordinator: coordinator)
        coordinator.detach(from: nsView)
    }
}
#endif
