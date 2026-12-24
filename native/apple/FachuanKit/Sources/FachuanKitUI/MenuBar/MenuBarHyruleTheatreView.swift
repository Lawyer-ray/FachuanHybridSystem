import AVFoundation
import Foundation
import Observation
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
import QuartzCore
#else
import UIKit
#endif

// macOS 菜单栏休憩剧场：688×528 圆角舞台，默认 2.5D 空岛（肯·伯恩斯天空 + 昼夜 Canvas 动态），
// 可切左纳乌光箭自动/点击射击或本地循环实机视频。未激活/减弱动态效果时全部时间线暂停。

// MARK: - 布局与模式

private enum MenuBarTheatreLayout {
    static let contentWidth: CGFloat = 688
    static let contentHeight: CGFloat = 528
    /// 天空 Ken Burns：18 秒往返一周期，位置与缩放都保持缓动。
    static let kenBurnsCycleSeconds: Double = 18
    static let linkAspect: CGFloat = 286.0 / 350.0
    static let linkRestLeft: CGFloat = 6
    static let linkRestBottom: CGFloat = 46
    static let linkRestWidth: CGFloat = 132
    static let linkActiveLeft: CGFloat = 34
    static let linkActiveBottom: CGFloat = 60
    static let linkActiveWidth: CGFloat = 186

    static func linkWidth(isActive: Bool) -> CGFloat {
        isActive ? linkActiveWidth : linkRestWidth
    }

    static func linkHeight(isActive: Bool) -> CGFloat {
        linkWidth(isActive: isActive) * linkAspect
    }

    static func linkLeft(isActive: Bool) -> CGFloat {
        isActive ? linkActiveLeft : linkRestLeft
    }

    static func linkBottom(isActive: Bool) -> CGFloat {
        isActive ? linkActiveBottom : linkRestBottom
    }

    static func linkFrame(isActive: Bool) -> CGRect {
        let width = linkWidth(isActive: isActive)
        let height = width * linkAspect
        let left = linkLeft(isActive: isActive)
        let bottom = linkBottom(isActive: isActive)
        return CGRect(x: left, y: contentHeight - bottom - height, width: width, height: height)
    }
}

private enum MenuBarTheatreMode: String, CaseIterable, Identifiable {
    case scenic
    case arrow
    case video

    var id: String { rawValue }

    var title: String {
        switch self {
        case .scenic: return "2.5D 空岛"
        case .arrow: return "左纳乌光箭"
        case .video: return "放实机视频"
        }
    }
}

private struct MenuBarTheatreClickArrow: Equatable, Identifiable {
    let id = UUID()
    let start: TimeInterval
    let target: CGPoint

    static func == (lhs: MenuBarTheatreClickArrow, rhs: MenuBarTheatreClickArrow) -> Bool {
        lhs.id == rhs.id
    }
}

// MARK: - 主视图

public struct MenuBarHyruleTheatreView: View {
    private let theme: MenuBarTheme
    @Binding private var preferences: MenuBarPreferences
    private let isActive: Bool
    private let pendingCount: Int
    private let onExit: () -> Void

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var mode: MenuBarTheatreMode = .scenic
    @State private var videoHint: String?
    @State private var clickArrows: [MenuBarTheatreClickArrow] = []
    @State private var videoController = MenuBarTheatreVideoController()

    public init(theme: MenuBarTheme, preferences: Binding<MenuBarPreferences>, isActive: Bool, pendingCount: Int, onExit: @escaping () -> Void) {
        self.theme = theme
        self._preferences = preferences
        self.isActive = isActive
        self.pendingCount = pendingCount
        self.onExit = onExit
    }

    public var body: some View {
        ZStack {
            stageLayer
            linkLayer
            overlayLayer
        }
        .frame(width: MenuBarTheatreLayout.contentWidth, height: MenuBarTheatreLayout.contentHeight)
        .background(FachuanColor.background)
        .clipped()
        .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
                .strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1)
        )
        .modifier(MenuBarTheatreExitCommand(onExit: onExit))
        .onDisappear {
            videoController.pause()
        }
        .onChange(of: isActive) { _, active in
            if active, mode == .video {
                videoController.play()
            } else if !active {
                videoController.pause()
            }
        }
        .onChange(of: mode) { _, newMode in
            if newMode == .video, isActive {
                videoController.play()
            } else {
                videoController.pause()
            }
        }
    }

    // MARK: 舞台层

    @ViewBuilder private var stageLayer: some View {
        if mode == .video, videoController.isReady {
            ZStack {
                skyImage(time: 0, running: false)
                MenuBarTheatrePlayerLayerView(player: videoController.player, isActive: isActive)
                    .allowsHitTesting(false)
            }
            .frame(width: MenuBarTheatreLayout.contentWidth, height: MenuBarTheatreLayout.contentHeight)
            .clipped()
        } else {
            scenicLayer
        }
    }

    private var scenicLayer: some View {
        TimelineView(.animation(minimumInterval: 1.0/30.0, paused: !isActive || reduceMotion)) { timeline in
            let running = isActive && !reduceMotion
            let time = running ? timeline.date.timeIntervalSinceReferenceDate : 0
            ZStack {
                skyImage(time: time, running: running)
                Canvas { context, size in
                    let scene = MenuBarTheatreScene(
                        size: size,
                        time: time,
                        running: running,
                        isNight: colorScheme == .dark,
                        isActive: isActive,
                        showsOrbs: mode == .arrow,
                        clickArrows: clickArrows
                    )
                    MenuBarTheatreScenicPainter.draw(in: context, scene: scene)
                }
                .contentShape(Rectangle())
                .gesture(
                    SpatialTapGesture()
                        .onEnded { value in
                            handleCanvasTap(at: value.location)
                        }
                )
                .accessibilityHidden(true)
            }
            .frame(width: MenuBarTheatreLayout.contentWidth, height: MenuBarTheatreLayout.contentHeight)
            .clipped()
        }
    }

    private func skyImage(time: Double, running: Bool) -> some View {
        let cycle = running ? time : 0
        let phase = (cycle / MenuBarTheatreLayout.kenBurnsCycleSeconds).truncatingRemainder(dividingBy: 1)
        let wave = 0.5 - 0.5 * cos(2 * .pi * phase)
        let scale = 1.06 + 0.03 * wave
        let offsetX = (wave - 0.5) * 14
        let offsetY = sin(2 * .pi * phase) * 5
        return Image(theme.skyAssetName(for: colorScheme), bundle: .module)
            .resizable()
            .interpolation(.high)
            .scaledToFill()
            .frame(width: MenuBarTheatreLayout.contentWidth, height: MenuBarTheatreLayout.contentHeight)
            .scaleEffect(scale)
            .offset(x: offsetX, y: offsetY)
            .frame(width: MenuBarTheatreLayout.contentWidth, height: MenuBarTheatreLayout.contentHeight)
            .clipped()
            .accessibilityHidden(true)
    }

    private var linkLayer: some View {
        let width = MenuBarTheatreLayout.linkWidth(isActive: isActive)
        let height = width * MenuBarTheatreLayout.linkAspect
        let left = MenuBarTheatreLayout.linkLeft(isActive: isActive)
        let bottom = MenuBarTheatreLayout.linkBottom(isActive: isActive)
        return Image(MenuBarTheme.linkAssetName, bundle: .module)
            .resizable()
            .interpolation(.high)
            .scaledToFit()
            .frame(width: width, height: height)
            .position(
                x: left + width / 2,
                y: MenuBarTheatreLayout.contentHeight - bottom - height / 2
            )
            .animation(isActive ? FachuanMotion.animation(.smooth(duration: 0.55), reduceMotion: reduceMotion) : nil, value: isActive)
            .allowsHitTesting(false)
            .accessibilityHidden(true)
    }

    // MARK: HUD 覆盖层

    private var overlayLayer: some View {
        ZStack {
            topBar
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
                .padding(.top, 14)
                .padding(.leading, 16)
            VStack(spacing: 8) {
                if let videoHint {
                    videoHintBanner(videoHint)
                }
                bottomHUD
            }
            .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottom)
            .padding(.bottom, 14)
        }
    }

    private var topBar: some View {
        HStack(spacing: 8) {
            Button(action: onExit) {
                HStack(spacing: 5) {
                    Image(systemName: "leaf.fill")
                        .accessibilityHidden(true)
                        .font(.system(size: 10, weight: .semibold))
                        .foregroundStyle(MenuBarTheme.emerald)
                    Text("海拉鲁休憩中")
                        .font(.system(size: 11, weight: .semibold))
                        .foregroundStyle(FachuanColor.foreground)
                }
                .padding(.horizontal, 11)
                .frame(height: 28)
                .background(theme.cardFillStrong(for: colorScheme), in: Capsule())
                .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1))
            }
            .buttonStyle(.plain)
            .accessibilityLabel("海拉鲁休憩中，点击返回工作")

            HStack(spacing: 5) {
                Image(systemName: pendingCount > 0 ? "tray.full.fill" : "checkmark.seal.fill")
                    .accessibilityHidden(true)
                    .font(.system(size: 10, weight: .semibold))
                    .foregroundStyle(pendingCount > 0 ? theme.accent(for: colorScheme) : MenuBarTheme.emerald)
                Text(pendingLabel)
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(FachuanColor.foreground)
            }
            .padding(.horizontal, 10)
            .frame(height: 28)
            .background(theme.cardFill(for: colorScheme), in: Capsule())
            .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme).opacity(0.72), lineWidth: 0.75))
            .accessibilityElement(children: .combine)
        }
    }

    private var pendingLabel: String {
        pendingCount > 0 ? "\(pendingCount) 项待看" : "全部已清"
    }

    private var bottomHUD: some View {
        HStack(spacing: 4) {
            ForEach(MenuBarTheatreMode.allCases) { option in
                Button {
                    selectMode(option)
                } label: {
                    Text(option.title)
                        .font(.system(size: 11, weight: option == mode ? .semibold : .medium))
                        .lineLimit(1)
                        .foregroundStyle(option == mode ? Color.white : FachuanColor.foreground)
                        .padding(.horizontal, 11)
                        .frame(height: 28)
                        .background {
                            if option == mode {
                                Capsule().fill(theme.accentGradient(for: colorScheme))
                            }
                        }
                        .contentShape(Capsule())
                }
                .buttonStyle(.plain)
                .accessibilityAddTraits(option == mode ? [.isSelected] : [])
            }

            Rectangle()
                .fill(theme.goldBorder(for: colorScheme))
                .frame(width: 1, height: 18)
                .padding(.horizontal, 4)
                .accessibilityHidden(true)

            Button(action: onExit) {
                HStack(spacing: 4) {
                    Image(systemName: "arrow.uturn.backward")
                        .accessibilityHidden(true)
                        .font(.system(size: 10, weight: .bold))
                    Text("返回工作")
                        .font(.system(size: 11, weight: .semibold))
                }
                .foregroundStyle(Color.white)
                .padding(.horizontal, 12)
                .frame(height: 28)
                .background(theme.accentGradient(for: colorScheme), in: Capsule())
                .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .keyboardShortcut(.cancelAction)
            .accessibilityLabel("返回工作")
        }
        .padding(4)
        .background(theme.cardFillStrong(for: colorScheme), in: Capsule())
        .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1))
    }

    private func videoHintBanner(_ hint: String) -> some View {
        HStack(spacing: 8) {
            Image(systemName: "film")
                .accessibilityHidden(true)
                .font(.system(size: 11, weight: .semibold))
                .foregroundStyle(FachuanColor.foreground)
            Text(hint)
                .font(.system(size: 11, weight: .medium))
                .foregroundStyle(FachuanColor.foreground)
            Button {
                chooseVideo()
            } label: {
                Text("选择视频")
                    .font(.system(size: 11, weight: .semibold))
                    .foregroundStyle(Color.white)
                    .padding(.horizontal, 9)
                    .frame(height: 22)
                    .background(theme.accentGradient(for: colorScheme), in: Capsule())
                    .contentShape(Capsule())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("选择视频")
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 5)
        .background(theme.cardFillStrong(for: colorScheme), in: Capsule())
        .overlay(Capsule().strokeBorder(theme.goldBorder(for: colorScheme), lineWidth: 1))
    }

    // MARK: 模式切换与视频书签

    private func selectMode(_ target: MenuBarTheatreMode) {
        switch target {
        case .scenic:
            videoController.pause()
            mode = .scenic
            videoHint = nil
        case .arrow:
            videoController.pause()
            mode = .arrow
            videoHint = nil
        case .video:
            if mode == .video {
                chooseVideo()
            } else {
                enterVideoMode()
            }
        }
    }

    private func enterVideoMode() {
        guard let bookmark = $preferences.wrappedValue.theatreVideoBookmark, !bookmark.isEmpty else {
            fallBackToScenic()
            return
        }
        if videoController.load(bookmark: bookmark) {
            mode = .video
            videoHint = nil
            if isActive {
                videoController.play()
            } else {
                videoController.pause()
            }
        } else {
            fallBackToScenic()
        }
    }

    private func chooseVideo() {
        guard let url = MenuBarFilePicker.pickVideoFile() else {
            fallBackToScenic()
            return
        }
        do {
            let bookmark = try makeBookmark(for: url)
            $preferences.wrappedValue.theatreVideoBookmark = bookmark
            if videoController.load(bookmark: bookmark) {
                mode = .video
                videoHint = nil
                if isActive {
                    videoController.play()
                } else {
                    videoController.pause()
                }
            } else {
                fallBackToScenic()
            }
        } catch {
            fallBackToScenic()
        }
    }

    private func fallBackToScenic() {
        videoController.pause()
        mode = .scenic
        videoHint = "请重新选择视频"
    }

    private func makeBookmark(for url: URL) throws -> Data {
        let started = url.startAccessingSecurityScopedResource()
        defer {
            if started { url.stopAccessingSecurityScopedResource() }
        }
        #if os(macOS)
        return try url.bookmarkData(options: .withSecurityScope, includingResourceValuesForKeys: nil, relativeTo: nil)
        #else
        return try url.bookmarkData(options: [], includingResourceValuesForKeys: nil, relativeTo: nil)
        #endif
    }

    private func handleCanvasTap(at point: CGPoint) {
        guard isActive, !reduceMotion else { return }
        let now = Date().timeIntervalSinceReferenceDate
        clickArrows.removeAll { now - $0.start > 1.4 }
        clickArrows.append(MenuBarTheatreClickArrow(start: now, target: point))
    }
}

// MARK: - 返回工作快捷键（Escape）

private struct MenuBarTheatreExitCommand: ViewModifier {
    let onExit: () -> Void

    func body(content: Content) -> some View {
        #if os(macOS)
        content.onExitCommand(perform: onExit)
        #else
        content
        #endif
    }
}

// MARK: - 本地循环视频

@MainActor
@Observable
private final class MenuBarTheatreVideoController {
    @ObservationIgnored let player = AVQueuePlayer()
    @ObservationIgnored private var looper: AVPlayerLooper?
    @ObservationIgnored private var scopedURL: URL?
    @ObservationIgnored private var hasScopedAccess = false
    private(set) var isReady = false

    init() {
        player.isMuted = true
        player.actionAtItemEnd = .advance
    }

    func load(bookmark: Data) -> Bool {
        stop()
        guard !bookmark.isEmpty else {
            isReady = false
            return false
        }
        do {
            var isStale = false
            let url: URL
            #if os(macOS)
            url = try URL(resolvingBookmarkData: bookmark, options: .withSecurityScope, relativeTo: nil, bookmarkDataIsStale: &isStale)
            #else
            url = try URL(resolvingBookmarkData: bookmark, options: [], relativeTo: nil, bookmarkDataIsStale: &isStale)
            #endif
            let started = url.startAccessingSecurityScopedResource()
            guard FileManager.default.fileExists(atPath: url.path),
                  FileManager.default.isReadableFile(atPath: url.path) else {
                if started { url.stopAccessingSecurityScopedResource() }
                isReady = false
                return false
            }
            let item = AVPlayerItem(url: url)
            player.isMuted = true
            looper = AVPlayerLooper(player: player, templateItem: item)
            scopedURL = url
            hasScopedAccess = started
            _ = isStale
            isReady = true
            return true
        } catch {
            isReady = false
            return false
        }
    }

    func play() {
        guard isReady else { return }
        player.isMuted = true
        player.play()
    }

    func pause() {
        player.pause()
    }

    func stop() {
        player.pause()
        looper?.disableLooping()
        looper = nil
        player.removeAllItems()
        if hasScopedAccess {
            scopedURL?.stopAccessingSecurityScopedResource()
        }
        scopedURL = nil
        hasScopedAccess = false
        isReady = false
    }

    deinit {
        player.pause()
        looper?.disableLooping()
        if hasScopedAccess {
            scopedURL?.stopAccessingSecurityScopedResource()
        }
    }
}

#if os(macOS)
private struct MenuBarTheatrePlayerLayerView: NSViewRepresentable {
    let player: AVPlayer
    let isActive: Bool

    func makeNSView(context: Context) -> MenuBarTheatrePlayerHostView {
        let view = MenuBarTheatrePlayerHostView()
        view.playerLayer.player = player
        view.playerLayer.videoGravity = .resizeAspectFill
        view.playerLayer.backgroundColor = NSColor.clear.cgColor
        if !isActive { player.pause() }
        return view
    }

    func updateNSView(_ nsView: MenuBarTheatrePlayerHostView, context: Context) {
        if nsView.playerLayer.player !== player {
            nsView.playerLayer.player = player
        }
        nsView.playerLayer.videoGravity = .resizeAspectFill
        if !isActive { player.pause() }
    }
}

private final class MenuBarTheatrePlayerHostView: NSView {
    let playerLayer = AVPlayerLayer()

    override init(frame frameRect: NSRect) {
        super.init(frame: frameRect)
        wantsLayer = true
        layer = playerLayer
        playerLayer.videoGravity = .resizeAspectFill
        playerLayer.backgroundColor = NSColor.clear.cgColor
        playerLayer.needsDisplayOnBoundsChange = true
    }

    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    override func layout() {
        super.layout()
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        playerLayer.frame = bounds
        CATransaction.commit()
    }
}
#else
private struct MenuBarTheatrePlayerLayerView: UIViewRepresentable {
    let player: AVPlayer
    let isActive: Bool

    func makeUIView(context: Context) -> MenuBarTheatrePlayerHostView {
        let view = MenuBarTheatrePlayerHostView()
        view.playerLayer.player = player
        view.playerLayer.videoGravity = .resizeAspectFill
        if !isActive { player.pause() }
        return view
    }

    func updateUIView(_ uiView: MenuBarTheatrePlayerHostView, context: Context) {
        if uiView.playerLayer.player !== player {
            uiView.playerLayer.player = player
        }
        uiView.playerLayer.videoGravity = .resizeAspectFill
        if !isActive { player.pause() }
    }
}

private final class MenuBarTheatrePlayerHostView: UIView {
    override class var layerClass: AnyClass { AVPlayerLayer.self }
    var playerLayer: AVPlayerLayer { layer as! AVPlayerLayer }
}
#endif

// MARK: - 场景画布

private struct MenuBarTheatreScene {
    let size: CGSize
    let time: Double
    let running: Bool
    let isNight: Bool
    let isActive: Bool
    let showsOrbs: Bool
    let clickArrows: [MenuBarTheatreClickArrow]
}

private enum MenuBarTheatreScenicPainter {
    private struct OrbSpec {
        let base: CGPoint
        let ax: CGFloat
        let ay: CGFloat
        let speed: Double
        let phase: Double
        let radius: CGFloat
    }

    private static let orbSpecs: [OrbSpec] = [
        OrbSpec(base: CGPoint(x: 0.38, y: 0.30), ax: 22, ay: 14, speed: 0.42, phase: 0.2, radius: 6.5),
        OrbSpec(base: CGPoint(x: 0.54, y: 0.23), ax: 18, ay: 16, speed: 0.36, phase: 1.7, radius: 5.5),
        OrbSpec(base: CGPoint(x: 0.68, y: 0.34), ax: 24, ay: 12, speed: 0.48, phase: 2.8, radius: 7.0),
        OrbSpec(base: CGPoint(x: 0.47, y: 0.45), ax: 16, ay: 14, speed: 0.33, phase: 4.1, radius: 5.0),
        OrbSpec(base: CGPoint(x: 0.79, y: 0.22), ax: 14, ay: 10, speed: 0.40, phase: 5.2, radius: 5.8),
    ]

    static func draw(in context: GraphicsContext, scene: MenuBarTheatreScene) {
        if scene.isNight {
            drawNightAmbient(in: context, scene: scene)
        } else {
            drawDayAmbient(in: context, scene: scene)
        }
        let linkFrame = MenuBarTheatreLayout.linkFrame(isActive: scene.isActive)
        drawZonaiRuneRing(in: context, linkFrame: linkFrame, time: scene.time, isNight: scene.isNight)
        if scene.showsOrbs {
            drawOrbs(in: context, scene: scene)
            drawAutoArrow(in: context, scene: scene, linkFrame: linkFrame)
        }
        drawClickArrows(in: context, scene: scene, linkFrame: linkFrame)
    }

    // MARK: Day

    private static func drawDayAmbient(in context: GraphicsContext, scene: MenuBarTheatreScene) {
        drawSunShafts(in: context, size: scene.size, time: scene.time)
        drawClouds(in: context, size: scene.size, time: scene.time)
        drawGinkgoLeaves(in: context, size: scene.size, time: scene.time)
    }

    private static func drawSunShafts(in context: GraphicsContext, size: CGSize, time: Double) {
        let width = size.width
        let height = size.height
        let slant = width * 0.42
        let specs: [(top: CGFloat, topWidth: CGFloat, opacity: Double)] = [
            (width * 0.04, width * 0.15, 0.13),
            (width * 0.25, width * 0.18, 0.10),
            (width * 0.52, width * 0.15, 0.12),
            (width * 0.73, width * 0.12, 0.08),
        ]
        for (index, spec) in specs.enumerated() {
            let shimmer = 0.72 + 0.28 * (0.5 + 0.5 * sin(time * 0.38 + Double(index) * 1.7))
            let alpha = spec.opacity * shimmer
            let topLeft = CGPoint(x: spec.top, y: -height * 0.08)
            let topRight = CGPoint(x: spec.top + spec.topWidth, y: -height * 0.08)
            let bottomRight = CGPoint(x: spec.top + spec.topWidth + slant, y: height * 1.08)
            let bottomLeft = CGPoint(x: spec.top + slant, y: height * 1.08)
            var shaft = Path()
            shaft.move(to: topLeft)
            shaft.addLine(to: topRight)
            shaft.addLine(to: bottomRight)
            shaft.addLine(to: bottomLeft)
            shaft.closeSubpath()
            context.fill(
                shaft,
                with: .linearGradient(
                    Gradient(colors: [
                        Color(hex: 0xFFF3C9).opacity(alpha),
                        Color(hex: 0xFFE7A6).opacity(alpha * 0.38),
                        .clear,
                    ]),
                    startPoint: CGPoint(x: (topLeft.x + topRight.x) / 2, y: 0),
                    endPoint: CGPoint(x: (bottomLeft.x + bottomRight.x) / 2, y: height)
                )
            )
        }
    }

    private static func drawClouds(in context: GraphicsContext, size: CGSize, time: Double) {
        let width = size.width
        let height = size.height
        let travel = width + 280
        for index in 0..<4 {
            let n = Double(index)
            let speed = CGFloat(4.5 + n * 1.8)
            let rawX = CGFloat(n * 0.27) * travel + CGFloat(time) * speed
            let x = rawX.truncatingRemainder(dividingBy: travel) - 140
            let y = height * CGFloat(0.10 + 0.082 * n) + 5 * CGFloat(sin(time * 0.22 + n))
            let scale = CGFloat(0.72 + 0.18 * sin(n * 1.9))
            let alpha = 0.15 + 0.06 * (0.5 + 0.5 * sin(time * 0.17 + n))
            var cloud = Path()
            cloud.addEllipse(in: CGRect(x: x, y: y, width: 128 * scale, height: 36 * scale))
            cloud.addEllipse(in: CGRect(x: x + 42 * scale, y: y - 24 * scale, width: 98 * scale, height: 56 * scale))
            cloud.addEllipse(in: CGRect(x: x + 102 * scale, y: y - 8 * scale, width: 108 * scale, height: 42 * scale))
            context.fill(cloud, with: .color(Color.white.opacity(alpha)))
        }
    }

    private static func drawGinkgoLeaves(in context: GraphicsContext, size: CGSize, time: Double) {
        let width = size.width
        let height = size.height
        let gold = Color(hex: 0xE9B84C)
        let lightGold = Color(hex: 0xF6D472)
        let stemColor = Color(hex: 0xA97828)
        for index in 0..<14 {
            let n = Double(index)
            let fallSpeed = 14.0 + 15.0 * Double(noise(index + 11))
            let fallSpan = height + 80
            let baseX = noise(index + 3) * (width + 60) - 30
            let fall = (noise(index + 7) * Double(fallSpan) + time * fallSpeed).truncatingRemainder(dividingBy: Double(fallSpan))
            let sway = 24.0 * sin(time * (0.75 + 0.5 * Double(noise(index + 21))) + n * 1.7)
            let x = baseX + CGFloat(sway)
            let y = CGFloat(fall) - 40
            let rotation = time * (0.45 + 0.65 * Double(noise(index + 41))) + n
            let leafSize = CGFloat(7.0 + 5.0 * noise(index + 51))
            let alpha = 0.52 + 0.32 * Double(noise(index + 61))
            var leaf = context
            leaf.translateBy(x: x, y: y)
            leaf.rotate(by: .radians(rotation))
            leaf.fill(ginkgoLeafPath(size: leafSize), with: .color((index % 3 == 0 ? lightGold : gold).opacity(alpha)))
            var stem = Path()
            stem.move(to: .zero)
            stem.addLine(to: CGPoint(x: 0, y: leafSize * 0.75))
            leaf.stroke(stem, with: .color(stemColor.opacity(alpha * 0.7)), lineWidth: 1)
        }
    }

    private static func ginkgoLeafPath(size: CGFloat) -> Path {
        var path = Path()
        path.move(to: .zero)
        path.addLine(to: CGPoint(x: -size * 0.58, y: -size * 0.55))
        path.addQuadCurve(
            to: CGPoint(x: -size * 0.30, y: -size * 0.98),
            control: CGPoint(x: -size * 0.58, y: -size * 0.90)
        )
        path.addQuadCurve(
            to: .zero,
            control: CGPoint(x: -size * 0.12, y: -size * 0.62)
        )
        path.addQuadCurve(
            to: CGPoint(x: size * 0.30, y: -size * 0.98),
            control: CGPoint(x: size * 0.12, y: -size * 0.62)
        )
        path.addQuadCurve(
            to: CGPoint(x: size * 0.58, y: -size * 0.55),
            control: CGPoint(x: size * 0.58, y: -size * 0.90)
        )
        path.closeSubpath()
        return path
    }

    // MARK: Night

    private static func drawNightAmbient(in context: GraphicsContext, scene: MenuBarTheatreScene) {
        drawFireflies(in: context, size: scene.size, time: scene.time)
        drawShootingStar(in: context, size: scene.size, time: scene.time, running: scene.running)
    }

    private static func drawFireflies(in context: GraphicsContext, size: CGSize, time: Double) {
        let width = size.width
        let height = size.height
        for index in 0..<20 {
            let n = Double(index)
            let baseX = CGFloat(noise(index + 101)) * width
            let baseY = height * CGFloat(0.24 + 0.64 * noise(index + 131))
            let x = baseX + CGFloat(30.0 * sin(time * (0.35 + 0.35 * Double(noise(index + 151))) + n * 2.1))
            let y = baseY + CGFloat(20.0 * cos(time * (0.27 + 0.30 * Double(noise(index + 171))) + n * 1.3))
            let pulse = 0.35 + 0.65 * (0.5 + 0.5 * sin(time * (1.2 + 1.4 * Double(noise(index + 191))) + n * 3.1))
            let radius = CGFloat(1.4 + 1.8 * noise(index + 211))
            let outer = radius * 3.6
            context.fill(
                Path(ellipseIn: CGRect(x: x - outer, y: y - outer, width: outer * 2, height: outer * 2)),
                with: .color(MenuBarTheme.emerald.opacity(0.10 * pulse))
            )
            let glow = radius * 1.9
            context.fill(
                Path(ellipseIn: CGRect(x: x - glow, y: y - glow, width: glow * 2, height: glow * 2)),
                with: .color(MenuBarTheme.emerald.opacity(0.26 * pulse))
            )
            context.fill(
                Path(ellipseIn: CGRect(x: x - radius, y: y - radius, width: radius * 2, height: radius * 2)),
                with: .color(MenuBarTheme.emerald.opacity(0.86 * pulse))
            )
            let core = radius * 0.38
            context.fill(
                Path(ellipseIn: CGRect(x: x - core, y: y - core, width: core * 2, height: core * 2)),
                with: .color(Color.white.opacity(0.78 * pulse))
            )
        }
    }

    private static func drawShootingStar(in context: GraphicsContext, size: CGSize, time: Double, running: Bool) {
        guard running else { return }
        let period = 8.5
        let cycle = Int(floor(time / period))
        guard cycle % 2 == 0 else { return }
        let age = time - Double(cycle) * period
        let duration = 0.75
        guard age >= 0, age <= duration else { return }
        let progress = CGFloat(age / duration)
        let width = size.width
        let height = size.height
        let seed = cycle % 997
        let start = CGPoint(
            x: width * (0.16 + 0.24 * noise(seed + 17)),
            y: height * (0.07 + 0.08 * noise(seed + 29))
        )
        let end = CGPoint(x: start.x + width * 0.42, y: start.y + height * 0.24)
        let head = CGPoint(
            x: start.x + (end.x - start.x) * progress,
            y: start.y + (end.y - start.y) * progress
        )
        let tail = CGPoint(
            x: head.x - (end.x - start.x) * 0.34,
            y: head.y - (end.y - start.y) * 0.34
        )
        let alpha = CGFloat(sin(.pi * Double(progress)))
        var streak = Path()
        streak.move(to: tail)
        streak.addLine(to: head)
        context.stroke(
            streak,
            with: .linearGradient(
                Gradient(colors: [.clear, MenuBarTheme.emerald.opacity(Double(alpha))]),
                startPoint: tail,
                endPoint: head
            ),
            lineWidth: 2.4
        )
        let glow = 9.0
        context.fill(
            Path(ellipseIn: CGRect(x: head.x - glow, y: head.y - glow, width: glow * 2, height: glow * 2)),
            with: .color(MenuBarTheme.emerald.opacity(Double(alpha) * 0.18))
        )
        let core = 2.2
        context.fill(
            Path(ellipseIn: CGRect(x: head.x - core, y: head.y - core, width: core * 2, height: core * 2)),
            with: .color(Color.white.opacity(Double(alpha) * 0.92))
        )
    }

    // MARK: Rune ring

    private static func drawZonaiRuneRing(in context: GraphicsContext, linkFrame: CGRect, time: Double, isNight: Bool) {
        let radius = linkFrame.width * 0.25
        let center = CGPoint(
            x: linkFrame.maxX + linkFrame.width * 0.08,
            y: linkFrame.minY + linkFrame.height * 0.34
        )
        let rotation = time * 0.55
        let emerald = MenuBarTheme.emerald
        let gold = isNight ? Color(hex: 0xCDAE72) : Color(hex: 0xBA985C)

        let outerRect = CGRect(x: center.x - radius, y: center.y - radius, width: radius * 2, height: radius * 2)
        context.stroke(Path(ellipseIn: outerRect), with: .color(emerald.opacity(isNight ? 0.22 : 0.17)), lineWidth: 5)
        context.stroke(Path(ellipseIn: outerRect), with: .color(emerald.opacity(isNight ? 0.76 : 0.62)), lineWidth: 1.4)

        let innerRadius = radius * 0.68
        let innerRect = CGRect(x: center.x - innerRadius, y: center.y - innerRadius, width: innerRadius * 2, height: innerRadius * 2)
        context.stroke(Path(ellipseIn: innerRect), with: .color(gold.opacity(0.52)), lineWidth: 1)

        var dashes = Path()
        for index in 0..<12 {
            let start = rotation + Double(index) / 12.0 * 2.0 * .pi
            let end = start + 2.0 * .pi / 12.0 * 0.55
            dashes.addArc(
                center: center,
                radius: radius * 0.84,
                startAngle: .radians(start),
                endAngle: .radians(end),
                clockwise: false
            )
        }
        context.stroke(dashes, with: .color(gold.opacity(0.68)), lineWidth: 1.2)

        for index in 0..<8 {
            let angle = rotation + Double(index) * .pi / 4.0
            let dir = CGPoint(x: CGFloat(cos(angle)), y: CGFloat(sin(angle)))
            let inner = CGPoint(x: center.x + dir.x * radius * 0.86, y: center.y + dir.y * radius * 0.86)
            let outer = CGPoint(x: center.x + dir.x * radius * 1.04, y: center.y + dir.y * radius * 1.04)
            var tick = Path()
            tick.move(to: inner)
            tick.addLine(to: outer)
            context.stroke(tick, with: .color(emerald.opacity(0.68)), lineWidth: 1.2)
            if index % 2 == 0 {
                let diamondCenter = CGPoint(
                    x: center.x + dir.x * radius * 0.74,
                    y: center.y + dir.y * radius * 0.74
                )
                let size = radius * 0.07
                var diamond = Path()
                diamond.move(to: CGPoint(x: diamondCenter.x, y: diamondCenter.y - size))
                diamond.addLine(to: CGPoint(x: diamondCenter.x + size, y: diamondCenter.y))
                diamond.addLine(to: CGPoint(x: diamondCenter.x, y: diamondCenter.y + size))
                diamond.addLine(to: CGPoint(x: diamondCenter.x - size, y: diamondCenter.y))
                diamond.closeSubpath()
                context.fill(diamond, with: .color(gold.opacity(0.82)))
            }
        }

        for index in 0..<3 {
            let base = -rotation * 1.2 + Double(index) * 2.0 * .pi / 3.0
            let arcCenter = CGPoint(
                x: center.x + CGFloat(cos(base)) * radius * 0.34,
                y: center.y + CGFloat(sin(base)) * radius * 0.34
            )
            var swirl = Path()
            swirl.addArc(
                center: arcCenter,
                radius: radius * 0.16,
                startAngle: .radians(base),
                endAngle: .radians(base + 4.2),
                clockwise: false
            )
            context.stroke(swirl, with: .color(emerald.opacity(0.72)), lineWidth: 1.3)
        }

        let coreSize = radius * 0.12
        var core = Path()
        core.move(to: CGPoint(x: center.x, y: center.y - coreSize))
        core.addLine(to: CGPoint(x: center.x + coreSize, y: center.y))
        core.addLine(to: CGPoint(x: center.x, y: center.y + coreSize))
        core.addLine(to: CGPoint(x: center.x - coreSize, y: center.y))
        core.closeSubpath()
        context.stroke(core, with: .color(gold.opacity(0.78)), lineWidth: 1.2)
    }

    // MARK: Orbs / arrows

    private static func orbPosition(_ spec: OrbSpec, size: CGSize, time: Double) -> CGPoint {
        let x = spec.base.x * size.width + spec.ax * CGFloat(sin(time * spec.speed + spec.phase))
        let y = spec.base.y * size.height + spec.ay * CGFloat(cos(time * spec.speed * 0.83 + spec.phase * 1.6))
        return CGPoint(x: x, y: y)
    }

    private static func drawOrbs(in context: GraphicsContext, scene: MenuBarTheatreScene) {
        for spec in orbSpecs {
            let point = orbPosition(spec, size: scene.size, time: scene.time)
            let pulse = 0.72 + 0.28 * CGFloat(0.5 + 0.5 * sin(scene.time * 1.7 + spec.phase * 2.3))
            let radius = spec.radius * pulse
            let halo = radius * 3.4
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - halo, y: point.y - halo, width: halo * 2, height: halo * 2)),
                with: .color(MenuBarTheme.emerald.opacity(0.10))
            )
            let glow = radius * 1.9
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - glow, y: point.y - glow, width: glow * 2, height: glow * 2)),
                with: .color(Color(hex: 0xFFE7A1).opacity(0.24))
            )
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - radius, y: point.y - radius, width: radius * 2, height: radius * 2)),
                with: .color(Color(hex: 0xFFF4C8).opacity(0.94))
            )
            let core = radius * 0.42
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - core, y: point.y - core, width: core * 2, height: core * 2)),
                with: .color(Color.white.opacity(0.96))
            )
        }
    }

    private static func drawAutoArrow(in context: GraphicsContext, scene: MenuBarTheatreScene, linkFrame: CGRect) {
        guard scene.running, scene.showsOrbs, !orbSpecs.isEmpty else { return }
        let period = 4.6
        let flightDuration = 0.72
        let burstDuration = 0.65
        let cycle = Int(floor(scene.time / period))
        let age = scene.time - Double(cycle) * period
        let index = ((cycle % orbSpecs.count) + orbSpecs.count) % orbSpecs.count
        let target = orbPosition(orbSpecs[index], size: scene.size, time: scene.time)
        let launch = CGPoint(
            x: linkFrame.maxX - linkFrame.width * 0.20,
            y: linkFrame.minY + linkFrame.height * 0.40
        )
        let seed = cycle % 997
        if age < flightDuration {
            let progress = CGFloat(age / flightDuration)
            drawEnergyArrow(in: context, from: launch, to: target, progress: progress, seed: seed, color: MenuBarTheme.emerald)
        } else if age < flightDuration + burstDuration {
            let progress = CGFloat((age - flightDuration) / burstDuration)
            drawBurst(in: context, at: target, progress: progress, seed: seed, color: MenuBarTheme.emerald)
        }
    }

    private static func drawClickArrows(in context: GraphicsContext, scene: MenuBarTheatreScene, linkFrame: CGRect) {
        let flightDuration = 0.62
        let burstDuration = 0.62
        let launch = CGPoint(
            x: linkFrame.maxX - linkFrame.width * 0.20,
            y: linkFrame.minY + linkFrame.height * 0.40
        )
        for (index, arrow) in scene.clickArrows.enumerated() {
            let age = scene.time - arrow.start
            guard age >= 0, age < flightDuration + burstDuration else { continue }
            let seed = (index + 31) % 997
            if age < flightDuration {
                let progress = CGFloat(age / flightDuration)
                drawEnergyArrow(in: context, from: launch, to: arrow.target, progress: progress, seed: seed, color: MenuBarTheme.emerald)
            } else {
                let progress = CGFloat((age - flightDuration) / burstDuration)
                drawBurst(in: context, at: arrow.target, progress: progress, seed: seed, color: MenuBarTheme.emerald)
            }
        }
    }

    private static func drawEnergyArrow(
        in context: GraphicsContext,
        from start: CGPoint,
        to target: CGPoint,
        progress: CGFloat,
        seed: Int,
        color: Color
    ) {
        let p = max(0, min(1, progress))
        func point(_ t: CGFloat) -> CGPoint {
            let baseX = start.x + (target.x - start.x) * t
            let baseY = start.y + (target.y - start.y) * t
            let arc = -CGFloat(sin(Double(t) * .pi)) * 18
            return CGPoint(x: baseX, y: baseY + arc)
        }
        let head = point(p)
        let direction = CGVector(dx: target.x - start.x, dy: target.y - start.y)
        let length = max(1, hypot(direction.dx, direction.dy))
        let unit = CGVector(dx: direction.dx / length, dy: direction.dy / length)

        if p > 0.01 {
            for index in 0..<7 {
                let t0 = max(0, p - CGFloat(index + 1) * 0.042)
                let t1 = max(0, p - CGFloat(index) * 0.042)
                guard t1 > t0 else { continue }
                let alpha = (1 - CGFloat(index) / 7) * 0.72
                var segment = Path()
                segment.move(to: point(t0))
                segment.addLine(to: point(t1))
                context.stroke(segment, with: .color(color.opacity(Double(alpha) * 0.35)), lineWidth: 8 * (1 - CGFloat(index) * 0.1))
                context.stroke(segment, with: .color(color.opacity(Double(alpha))), lineWidth: 3.4 * (1 - CGFloat(index) * 0.1))
            }
        }

        for index in 0..<5 {
            let t = max(0, p - CGFloat(index) * 0.07 - 0.02)
            let base = point(t)
            let offsetX = (noise(seed + index * 17) - 0.5) * 18
            let offsetY = (noise(seed + index * 29) - 0.5) * 14
            let radius = 1.6 + noise(seed + index * 13) * 2.2
            let alpha = max(0, 1 - p) * 0.7 * (1 - CGFloat(index) / 6)
            context.fill(
                Path(ellipseIn: CGRect(x: base.x + offsetX - radius, y: base.y + offsetY - radius, width: radius * 2, height: radius * 2)),
                with: .color(color.opacity(Double(alpha)))
            )
        }

        let glow = 13.0
        context.fill(
            Path(ellipseIn: CGRect(x: head.x - glow, y: head.y - glow, width: glow * 2, height: glow * 2)),
            with: .color(color.opacity(0.18))
        )
        let headRadius: CGFloat = 7
        let perp = CGVector(dx: -unit.dy, dy: unit.dx)
        var arrowhead = Path()
        arrowhead.move(to: CGPoint(x: head.x + unit.dx * headRadius * 1.25, y: head.y + unit.dy * headRadius * 1.25))
        arrowhead.addLine(to: CGPoint(x: head.x - unit.dx * headRadius + perp.dx * headRadius * 0.62, y: head.y - unit.dy * headRadius + perp.dy * headRadius * 0.62))
        arrowhead.addLine(to: CGPoint(x: head.x - unit.dx * headRadius * 0.45, y: head.y - unit.dy * headRadius * 0.45))
        arrowhead.addLine(to: CGPoint(x: head.x - unit.dx * headRadius - perp.dx * headRadius * 0.62, y: head.y - unit.dy * headRadius - perp.dy * headRadius * 0.62))
        arrowhead.closeSubpath()
        context.fill(arrowhead, with: .color(Color.white.opacity(0.96)))
        context.stroke(arrowhead, with: .color(color.opacity(0.9)), lineWidth: 1.2)

        let core = 3.2
        context.fill(
            Path(ellipseIn: CGRect(x: head.x - core, y: head.y - core, width: core * 2, height: core * 2)),
            with: .color(Color.white.opacity(0.95))
        )
    }

    private static func drawBurst(
        in context: GraphicsContext,
        at point: CGPoint,
        progress: CGFloat,
        seed: Int,
        color: Color
    ) {
        let p = max(0, min(1, progress))
        guard p > 0 else { return }
        let eased = CGFloat(1 - pow(1 - Double(p), 3))
        let fade = 1 - p
        let ringRadius = 5 + eased * 34
        let ringRect = CGRect(x: point.x - ringRadius, y: point.y - ringRadius, width: ringRadius * 2, height: ringRadius * 2)
        context.stroke(Path(ellipseIn: ringRect), with: .color(color.opacity(Double(fade) * 0.75)), lineWidth: 2.2)
        let innerRadius = ringRadius * 0.55
        let innerRect = CGRect(x: point.x - innerRadius, y: point.y - innerRadius, width: innerRadius * 2, height: innerRadius * 2)
        context.stroke(Path(ellipseIn: innerRect), with: .color(Color.white.opacity(Double(fade) * 0.5)), lineWidth: 1)

        for index in 0..<14 {
            let angle = Double(index) / 14.0 * 2.0 * .pi + Double(noise(seed + index)) * 0.7
            let distance = 5 + eased * (18 + 28 * noise(seed + index * 5 + 3))
            let particleX = point.x + CGFloat(cos(angle)) * distance
            let particleY = point.y + CGFloat(sin(angle)) * distance
            let radius = (1.1 + 2.2 * noise(seed + index * 7)) * fade
            let rect = CGRect(x: particleX - radius, y: particleY - radius, width: radius * 2, height: radius * 2)
            let particleColor = index % 3 == 0 ? Color.white : color
            context.fill(Path(ellipseIn: rect), with: .color(particleColor.opacity(Double(fade))))
        }

        let core = max(0, 8 * (1 - p))
        if core > 0.1 {
            context.fill(
                Path(ellipseIn: CGRect(x: point.x - core, y: point.y - core, width: core * 2, height: core * 2)),
                with: .color(Color.white.opacity(Double(fade)))
            )
        }
    }

    // MARK: Deterministic noise

    private static func noise(_ value: Int) -> CGFloat {
        let x = sin(Double(value) * 12.9898 + 4.1414) * 43758.5453
        return CGFloat(x - floor(x))
    }
}
