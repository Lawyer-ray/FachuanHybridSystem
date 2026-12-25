import AVFoundation
import Foundation
import Observation
import SwiftUI
#if os(macOS)
import AppKit
import QuartzCore
#else
import UIKit
#endif

// 菜单栏休憩剧场 · 本地循环实机视频控制器与双端 AVPlayerLayer 宿主。

@MainActor
@Observable
final class MenuBarTheatreVideoController {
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
struct MenuBarTheatrePlayerLayerView: NSViewRepresentable {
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

final class MenuBarTheatrePlayerHostView: NSView {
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
struct MenuBarTheatrePlayerLayerView: UIViewRepresentable {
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

final class MenuBarTheatrePlayerHostView: UIView {
    override class var layerClass: AnyClass { AVPlayerLayer.self }
    var playerLayer: AVPlayerLayer { layer as! AVPlayerLayer }
}
#endif
