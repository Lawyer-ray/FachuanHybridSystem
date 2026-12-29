#if os(macOS)
import AppKit
import Observation
import PDFKit
import SwiftUI
import FachuanKit
import FachuanKitUI

/// PDF 单页位图缓存：避免聚光灯拖拽每一帧都在 SwiftUI `body` 里重复解析 `PDFDocument(data:)`。
@MainActor
private enum PresenterPageImageCache {
    private static var lastDataHash: Int = 0
    private static var lastDataCount: Int = 0
    private static var lastPage: Int = -1
    private static var cachedImage: NSImage?

    static func image(for data: Data, page: Int, render: (Data, Int) -> NSImage?) -> NSImage? {
        let count = data.count
        let hash = data.prefix(4096).hashValue ^ data.suffix(4096).hashValue
        if count == lastDataCount && hash == lastDataHash && page == lastPage, let cachedImage {
            return cachedImage
        }
        let rendered = render(data, page)
        lastDataCount = count
        lastDataHash = hash
        lastPage = page
        cachedImage = rendered
        return rendered
    }

    static func clear() {
        cachedImage = nil
        lastPage = -1
        lastDataCount = 0
        lastDataHash = 0
    }
}

// MARK: - 外屏公开舞台窗（物理上只持有 PresenterStageState）

@MainActor
final class PresenterStageWindow: NSWindow {
    private(set) var stageState: PresenterStageState
    private let hostingView: NSHostingView<PresenterStageView>

    init(state: PresenterStageState, frame: NSRect, windowLevel: NSWindow.Level) {
        self.stageState = state
        self.hostingView = NSHostingView(rootView: PresenterStageView(state: state))
        super.init(contentRect: frame, styleMask: [.borderless], backing: .buffered, defer: false)
        isOpaque = true
        backgroundColor = .black
        hasShadow = false
        isMovable = false
        isMovableByWindowBackground = false
        ignoresMouseEvents = true
        hidesOnDeactivate = false
        isReleasedWhenClosed = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        level = windowLevel
        setFrame(frame, display: true)
        contentView = hostingView
        hostingView.frame = NSRect(origin: .zero, size: frame.size)
        hostingView.autoresizingMask = [.width, .height]
    }

    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }

    /// 只接收纯值舞台状态；不持有任何业务模型对象。
    func apply(_ state: PresenterStageState) {
        stageState = state
        hostingView.rootView = PresenterStageView(state: state)
    }
}

// MARK: - 外屏三类白名单视图

struct PresenterStageView: View {
    let state: PresenterStageState

    var body: some View {
        ZStack {
            Color.black.ignoresSafeArea()
            switch state.currentSlide {
            case .evidence(let page, let spotlight):
                evidenceStage(page: page, spotlight: spotlight)
            case .timeline:
                listStage(title: "案件事实时间轴", lines: state.timelineLines)
            case .relations:
                listStage(title: "主体法律关系图", lines: state.relationLines)
            case .blank:
                standbyStage
            }
        }
        .accessibilityIdentifier("presenter.stage")
    }

    @ViewBuilder
    private func evidenceStage(page: Int, spotlight: CGRect?) -> some View {
        if let data = state.evidenceDocumentData,
           let image = PresenterPageImageCache.image(for: data, page: page, render: Self.pageImage(data:page:)) {
            GeometryReader { geometry in
                let fitted = Self.fitRect(for: image.size, in: geometry.size)
                ZStack(alignment: .topLeading) {
                    Image(nsImage: image)
                        .resizable()
                        .interpolation(.high)
                        .frame(width: fitted.width, height: fitted.height)
                        .position(x: fitted.midX, y: fitted.midY)
                        .accessibilityHidden(true)
                    if let spotlight, fitted.width > 0, fitted.height > 0 {
                        spotlightOverlay(
                            image: image, fitted: fitted, spotlight: spotlight, canvas: geometry.size
                        )
                    }
                }
            }
            .background(Color.black)
        } else {
            standbyStage
        }
    }

    @ViewBuilder
    private func spotlightOverlay(
        image: NSImage, fitted: CGRect, spotlight: CGRect, canvas: CGSize
    ) -> some View {
        let normalized = spotlight.standardized.intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
        let rect = CGRect(
            x: fitted.minX + normalized.minX * fitted.width,
            y: fitted.minY + normalized.minY * fitted.height,
            width: normalized.width * fitted.width,
            height: normalized.height * fitted.height
        )
        if !rect.isNull, rect.width > 1, rect.height > 1 {
            let dim = Color.black.opacity(CourtroomPresenterPlanner.spotlightDimOpacity)
            let bottomHeight = max(0, canvas.height - rect.maxY)
            let leftWidth = max(0, rect.minX)
            let rightWidth = max(0, canvas.width - rect.maxX)
            let sourceRect = Self.zoomedSourceRect(
                centerOn: normalized, zoom: CourtroomPresenterPlanner.spotlightZoomScale
            )
            let zoomedImage = Self.croppedImage(from: image, normalizedRect: sourceRect)
            ZStack(alignment: .topLeading) {
                Rectangle().fill(dim)
                    .frame(width: canvas.width, height: max(0, rect.minY))
                    .position(x: canvas.width / 2, y: max(0, rect.minY) / 2)
                Rectangle().fill(dim)
                    .frame(width: canvas.width, height: bottomHeight)
                    .position(x: canvas.width / 2, y: rect.maxY + bottomHeight / 2)
                Rectangle().fill(dim)
                    .frame(width: leftWidth, height: rect.height)
                    .position(x: leftWidth / 2, y: rect.midY)
                Rectangle().fill(dim)
                    .frame(width: rightWidth, height: rect.height)
                    .position(x: rect.maxX + rightWidth / 2, y: rect.midY)
                if let zoomed = zoomedImage {
                    Image(decorative: zoomed, scale: 1, orientation: .up)
                        .resizable()
                        .scaledToFill()
                        .frame(width: rect.width, height: rect.height)
                        .clipped()
                        .overlay(Rectangle().stroke(Color.yellow, lineWidth: 4))
                        .position(x: rect.midX, y: rect.midY)
                        .accessibilityHidden(true)
                } else {
                    Rectangle()
                        .stroke(Color.yellow, lineWidth: 4)
                        .frame(width: rect.width, height: rect.height)
                        .position(x: rect.midX, y: rect.midY)
                        .accessibilityHidden(true)
                }
            }
        }
    }

    private func listStage(title: String, lines: [String]) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
            Text(title)
                .font(FachuanType.display)
                .foregroundStyle(Color.white)
            if lines.isEmpty {
                Text("暂无内容")
                    .font(FachuanType.body)
                    .foregroundStyle(Color.white.opacity(0.6))
            } else {
                ForEach(Array(lines.prefix(12).enumerated()), id: \.offset) { _, line in
                    HStack(alignment: .top, spacing: FachuanSpacing.sm) {
                        Circle().fill(Color.white).frame(width: 8, height: 8).padding(.top, 8)
                        Text(line).font(FachuanType.lead).foregroundStyle(Color.white)
                    }
                }
            }
            Spacer(minLength: 0)
        }
        .padding(FachuanSpacing.xl)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .background(Color.black)
    }

    private var standbyStage: some View {
        VStack(spacing: FachuanSpacing.md) {
            Text("法穿")
                .font(FachuanType.hero)
                .foregroundStyle(Color.white.opacity(0.9))
            Text(state.standbyTitle)
                .font(FachuanType.title)
                .foregroundStyle(Color.white.opacity(0.75))
            Text("外屏待机 · 等待律师推送上屏")
                .font(FachuanType.small)
                .foregroundStyle(Color.white.opacity(0.45))
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(Color.black)
        .accessibilityIdentifier("presenter.stage.standby")
    }

    private static func pageImage(data: Data, page: Int) -> NSImage? {
        guard let document = PDFDocument(data: data), document.pageCount > 0 else { return nil }
        let index = max(0, min(page, document.pageCount - 1))
        return document.page(at: index)?.thumbnail(of: NSSize(width: 1600, height: 2263), for: .cropBox)
    }

    private static func fitRect(for imageSize: NSSize, in container: CGSize) -> CGRect {
        guard imageSize.width > 0, imageSize.height > 0, container.width > 0, container.height > 0 else {
            return .zero
        }
        let scale = min(container.width / imageSize.width, container.height / imageSize.height)
        let width = imageSize.width * scale
        let height = imageSize.height * scale
        return CGRect(x: (container.width - width) / 2, y: (container.height - height) / 2, width: width, height: height)
    }

    private static func zoomedSourceRect(centerOn rect: CGRect, zoom: CGFloat) -> CGRect {
        let width = rect.width / max(zoom, 1)
        let height = rect.height / max(zoom, 1)
        let source = CGRect(x: rect.midX - width / 2, y: rect.midY - height / 2, width: width, height: height)
            .intersection(CGRect(x: 0, y: 0, width: 1, height: 1))
        return source.isNull || source.width <= 0 || source.height <= 0 ? rect : source
    }

    private static func croppedImage(from image: NSImage, normalizedRect rect: CGRect) -> CGImage? {
        guard let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return nil }
        let width = CGFloat(cgImage.width)
        let height = CGFloat(cgImage.height)
        let pixelRect = CGRect(
            x: rect.minX * width, y: rect.minY * height,
            width: rect.width * width, height: rect.height * height
        ).integral
        let clamped = pixelRect.intersection(CGRect(x: 0, y: 0, width: width, height: height))
        guard !clamped.isNull, clamped.width >= 1, clamped.height >= 1 else { return nil }
        return cgImage.cropping(to: clamped)
    }
}

// MARK: - 内屏导播条

struct PresenterDirectorBar: View {
    let state: PresenterStageState
    let isActive: Bool
    let pageCount: Int
    let currentPage: Int
    let spotlightRect: CGRect?
    let onPushPage: @MainActor (Int) -> Void
    let onSyncSpotlight: @MainActor (CGRect?) -> Void
    let onBlackout: @MainActor () -> Void
    let onEnd: @MainActor () -> Void

    var body: some View {
        HStack(spacing: FachuanSpacing.sm) {
            PresenterStageView(state: state)
                .frame(width: 96, height: 54)
                .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.tag))
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.tag)
                        .strokeBorder(FachuanColor.borderStrong, lineWidth: 1)
                )
                .allowsHitTesting(false)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text(isActive ? "外屏导播中" : "外屏未投屏")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.foreground)
                Text(slideSummary)
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
            Spacer(minLength: 0)
            Button("推送当前页上屏") { onPushPage(currentPage) }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(pageCount <= 0)
            Button("同步聚光灯") { onSyncSpotlight(spotlightRect) }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .disabled(spotlightRect == nil)
            Button("切黑场 (B)") { onBlackout() }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .keyboardShortcut("b", modifiers: [])
            Button("结束投屏 (Esc)") { onEnd() }
                .buttonStyle(.bordered)
                .controlSize(.small)
                .keyboardShortcut(.escape, modifiers: [])
                .disabled(!isActive)
        }
        .padding(.horizontal, FachuanSpacing.md)
        .padding(.vertical, FachuanSpacing.sm)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card).strokeBorder(FachuanColor.border, lineWidth: 1)
        )
        .accessibilityIdentifier("presenter.director.bar")
    }

    private var slideSummary: String {
        switch state.currentSlide {
        case .evidence(let page, let spotlight):
            let pageText = pageCount > 0 ? "\(min(max(page, 0), pageCount - 1) + 1) / \(pageCount)" : "\(page + 1)"
            return spotlight == nil ? "证据第 \(pageText) 页" : "证据第 \(pageText) 页 · 聚光灯"
        case .timeline:
            return "案件事实时间轴"
        case .relations:
            return "主体法律关系图"
        case .blank:
            return "黑场待机"
        }
    }
}

// MARK: - 双屏导演控制器（拔线同帧熔断）

@MainActor
@Observable
final class CourtroomPresenterController: NSObject {
    static let shared = CourtroomPresenterController()

    private(set) var stageState: PresenterStageState = .blackout
    private(set) var isPresenting = false
    private(set) var isPrivacyShielded = false
    private(set) var activeTargetDisplayID: CGDirectDisplayID?
    private(set) var screenMode: PresenterScreenMode = .unavailable

    @ObservationIgnored private var stageWindow: PresenterStageWindow?
    @ObservationIgnored private var observesScreens = false

    private override init() {
        super.init()
        installScreenObserver()
        refreshScreens()
    }

    var screens: [PresenterScreenDescriptor] {
        let mainID: CGDirectDisplayID = NSScreen.main.flatMap { Self.displayID(for: $0) } ?? 0
        return NSScreen.screens.compactMap { screen in
            guard let id = Self.displayID(for: screen) else { return nil }
            return PresenterScreenDescriptor(displayID: id, frame: screen.frame, isMain: id == mainID)
        }
    }

    var canEnableDualScreen: Bool { CourtroomPresenterPlanner.canEnableDualScreen(screens) }

    private static func displayID(for screen: NSScreen) -> CGDirectDisplayID? {
        (screen.deviceDescription[NSDeviceDescriptionKey(rawValue: "NSScreenNumber")] as? NSNumber)?.uint32Value
    }

    private func installScreenObserver() {
        guard !observesScreens else { return }
        observesScreens = true
        NotificationCenter.default.addObserver(
            self,
            selector: #selector(handleScreenParametersChange(_:)),
            name: NSApplication.didChangeScreenParametersNotification,
            object: nil
        )
    }

    @objc private func handleScreenParametersChange(_ notification: Notification) {
        refreshScreens()
    }

    /// 屏幕拓扑变化：目标外屏离线时必须在同一 RunLoop 同步 orderOut 并销毁舞台窗，绝不闪回主屏。
    func refreshScreens() {
        let descriptors = screens
        screenMode = CourtroomPresenterPlanner.mode(for: descriptors)
        let onlineIDs = descriptors.map(\.displayID)
        guard isPresenting else { return }
        if CourtroomPresenterPlanner.shouldOrderOutStage(
            activeTargetDisplayID: activeTargetDisplayID,
            onlineDisplayIDs: onlineIDs,
            privacyShielded: isPrivacyShielded
        ) {
            orderOutAndDestroyStage()
            return
        }
        if let targetID = activeTargetDisplayID, let screen = descriptors.first(where: { $0.displayID == targetID }) {
            stageWindow?.setFrame(CourtroomPresenterPlanner.stageFrame(for: screen, screens: descriptors), display: true)
        }
    }

    private func orderOutAndDestroyStage() {
        if let window = stageWindow {
            window.orderOut(nil)
            window.close()
            stageWindow = nil
        }
        isPresenting = false
        activeTargetDisplayID = nil
        stageState = CourtroomPresenterPlanner.stateAfterReconnect()
    }

    @discardableResult
    func startPresentation() -> Bool {
        guard !isPrivacyShielded else { return false }
        let descriptors = screens
        guard let targetID = CourtroomPresenterPlanner.targetDisplayID(preferred: nil, screens: descriptors),
            let screen = descriptors.first(where: { $0.displayID == targetID })
        else { return false }
        stopPresentation()
        stageState = CourtroomPresenterPlanner.stateAfterReconnect()
        let frame = CourtroomPresenterPlanner.stageFrame(for: screen, screens: descriptors)
        let level: NSWindow.Level
        if case .externalFullScreen = CourtroomPresenterPlanner.mode(for: descriptors) {
            level = NSWindow.Level(rawValue: Int(CGWindowLevelForKey(.mainMenuWindow)) + 1)
        } else {
            level = .floating
        }
        let window = PresenterStageWindow(
            state: stageState, frame: NSRect(origin: .zero, size: frame.size), windowLevel: level
        )
        window.setFrame(frame, display: true)
        stageWindow = window
        activeTargetDisplayID = targetID
        isPresenting = true
        window.orderFrontRegardless()
        return true
    }

    func stopPresentation() {
        if let window = stageWindow {
            window.orderOut(nil)
            window.close()
            stageWindow = nil
        }
        isPresenting = false
        activeTargetDisplayID = nil
        stageState = .blackout
        PresenterPageImageCache.clear()
    }

    func update(_ transform: (inout PresenterStageState) -> Void) {
        var next = stageState
        transform(&next)
        if isPrivacyShielded { next.currentSlide = .blank }
        stageState = next
        stageWindow?.apply(next)
    }

    func pushEvidence(data: Data, page: Int, spotlightRect: CGRect?) {
        let clamped = spotlightRect.flatMap {
            CourtroomPresenterPlanner.clampedSpotlightRect($0, within: CGRect(x: 0, y: 0, width: 1, height: 1))
        }
        update { state in
            state.evidenceDocumentData = data
            state.currentSlide = .evidence(page: max(0, page), spotlightRect: clamped)
        }
    }

    func pushTimeline(lines: [String]) {
        update { state in
            state.timelineLines = lines
            state.currentSlide = .timeline
        }
    }

    func pushRelations(lines: [String]) {
        update { state in
            state.relationLines = lines
            state.currentSlide = .relations
        }
    }

    func blackout() {
        update { $0.currentSlide = .blank }
    }

    /// 隐私锁联动：立即切黑场并关闭外屏窗（同一 RunLoop 同步执行）。
    func privacyShieldChanged(isShielded: Bool) {
        isPrivacyShielded = isShielded
        if isShielded {
            stageState = .blackout
            orderOutAndDestroyStage()
        }
    }
}
#endif
