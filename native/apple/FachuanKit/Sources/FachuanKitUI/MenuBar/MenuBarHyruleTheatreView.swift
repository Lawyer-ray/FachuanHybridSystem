import Foundation
import SwiftUI
import FachuanKit

// macOS 菜单栏休憩剧场：688×528 圆角舞台，默认 2.5D 空岛（肯·伯恩斯天空 + 昼夜 Canvas 动态），
// 可切左纳乌光箭自动/点击射击或本地循环实机视频。未激活/减弱动态效果时全部时间线暂停。

// MARK: - 布局与模式

enum MenuBarTheatreLayout {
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

struct MenuBarTheatreClickArrow: Equatable, Identifiable {
    let id = UUID()
    let start: TimeInterval
    let target: CGPoint

    static func == (lhs: MenuBarTheatreClickArrow, rhs: MenuBarTheatreClickArrow) -> Bool {
        lhs.id == rhs.id
    }
}

// MARK: - 主视图

@MainActor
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
        // 624KB 1280×960 JPG 在 30fps Ken Burns 下每帧重采样：`.low` 避免 `.high` 的高成本插值，
        // 视觉上仍是 1.06–1.09× 轻微缩放背景（`linkLayer` 静止小图保留 `.high`）。
        return Image(theme.skyAssetName(for: colorScheme), bundle: .module)
            .resizable()
            .interpolation(.low)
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
