// 聊天滚动位置模型：纯值类型 + 纯函数，不依赖 SwiftUI。
//
// 语义锚点 = 消息稳定 ID + 该行顶部相对视口顶部的偏移。转录高度会变（流式增量、
// 展开工具行、loadOlderHistory 在顶上插一整页），所以不记像素 scrollTop，只记
// 「读到哪里」。动作由调用方（SwiftUI 层）翻译成 ScrollViewProxy 调用：
// - `.followBottom(animated:)`：贴底跟随；
// - `.keepAnchor(id:offset:)`：把指定消息行对齐回原偏移；
// - `.showNewContentBadge(_:)`：上翻阅读时提示有新内容。
import Foundation

public struct ChatScrollAnchor: Equatable, Sendable {
    public var id: String
    /// 锚点行顶部相对滚动容器顶部的偏移（负数 = 行的上半截被切在视口外）。
    public var offset: Double

    public init(id: String, offset: Double) {
        self.id = id
        self.offset = offset
    }
}

public struct ChatScrollPosition: Equatable, Sendable {
    public var anchor: ChatScrollAnchor?
    /// 保存时锚点行在列表中的序号：消息被删除/替代、原 ID 找不到时用它选最近有效锚。
    public var anchorIndex: Int
    public var atBottom: Bool

    public init(anchor: ChatScrollAnchor? = nil, anchorIndex: Int = 0, atBottom: Bool = true) {
        self.anchor = anchor
        self.anchorIndex = anchorIndex
        self.atBottom = atBottom
    }
}

public enum ChatScrollAction: Equatable, Sendable {
    case followBottom(animated: Bool)
    case keepAnchor(id: String, offset: Double)
    case showNewContentBadge(Bool)
}

public struct ChatScrollState: Equatable, Sendable {
    public var sessionID: String?
    public var atBottom: Bool
    public var anchor: ChatScrollAnchor?
    public var anchorIndex: Int
    public var showsNewContentBadge: Bool

    public init(
        sessionID: String? = nil,
        atBottom: Bool = true,
        anchor: ChatScrollAnchor? = nil,
        anchorIndex: Int = 0,
        showsNewContentBadge: Bool = false
    ) {
        self.sessionID = sessionID
        self.atBottom = atBottom
        self.anchor = anchor
        self.anchorIndex = anchorIndex
        self.showsNewContentBadge = showsNewContentBadge
    }
}

public struct ChatScrollModel: Equatable, Sendable {
    public private(set) var state: ChatScrollState
    /// per-session 位置表（内存生命周期；退登/删除会话时 release）。
    private var positions: [String: ChatScrollPosition]

    public init() {
        self.state = ChatScrollState()
        self.positions = [:]
    }

    public func savedPosition(for sessionID: String) -> ChatScrollPosition? {
        positions[sessionID]
    }

    /// 初次载入或切回会话。
    /// - 首次进入：贴底（`followBottom(animated: false)`）。
    /// - 上次停在底部：贴底。
    /// - 上次停在中间：按锚点恢复；原消息已不存在时选最近的有效锚。
    public mutating func open(sessionID: String, availableIDs: [String]) -> [ChatScrollAction] {
        saveCurrentPosition()
        let saved = positions[sessionID]
        state = ChatScrollState(sessionID: sessionID)

        guard let saved else {
            state.atBottom = true
            return [.followBottom(animated: false)]
        }

        state.atBottom = saved.atBottom
        if saved.atBottom {
            state.anchor = saved.anchor
            state.anchorIndex = saved.anchorIndex
            return [.followBottom(animated: false)]
        }

        guard let anchor = saved.anchor,
              let resolved = Self.resolve(anchor, savedIndex: saved.anchorIndex, in: availableIDs) else {
            return []
        }
        state.anchor = resolved
        state.anchorIndex = availableIDs.firstIndex(of: resolved.id) ?? saved.anchorIndex
        positions[sessionID] = ChatScrollPosition(
            anchor: resolved,
            anchorIndex: state.anchorIndex,
            atBottom: false
        )
        return [.keepAnchor(id: resolved.id, offset: resolved.offset)]
    }

    /// 主动发送：回到最底部并清掉新内容提示。
    public mutating func send() -> [ChatScrollAction] {
        var actions: [ChatScrollAction] = [.followBottom(animated: true)]
        if state.showsNewContentBadge {
            state.showsNewContentBadge = false
            actions.append(.showNewContentBadge(false))
        }
        state.atBottom = true
        state.anchor = nil
        saveCurrentPosition()
        return actions
    }

    /// 用户滚动：上翻只记录语义锚点，绝不触发贴底；回到底部时收起新内容提示。
    public mutating func userScrolled(
        atBottom: Bool,
        anchor: ChatScrollAnchor?,
        availableIDs: [String]
    ) -> [ChatScrollAction] {
        state.atBottom = atBottom
        if atBottom {
            state.anchor = nil
            state.anchorIndex = max(availableIDs.count - 1, 0)
            var actions: [ChatScrollAction] = []
            if state.showsNewContentBadge {
                state.showsNewContentBadge = false
                actions.append(.showNewContentBadge(false))
            }
            saveCurrentPosition()
            return actions
        }
        state.anchor = anchor
        if let anchor, let index = availableIDs.firstIndex(of: anchor.id) {
            state.anchorIndex = index
        }
        saveCurrentPosition()
        return []
    }

    /// 转录内容变化（流式增量 / 新消息）：贴底时跟随；用户上翻时只弹新内容提示，不跳底。
    public mutating func contentDidChange(availableIDs: [String]) -> [ChatScrollAction] {
        if state.atBottom {
            return [.followBottom(animated: false)]
        }
        if let anchor = state.anchor, let index = availableIDs.firstIndex(of: anchor.id) {
            state.anchorIndex = index
        }
        if !state.showsNewContentBadge {
            state.showsNewContentBadge = true
            return [.showNewContentBadge(true)]
        }
        return []
    }

    /// loadOlderHistory 头插一页：保持用户正在读的那一行和视口偏移不变（不跳底）。
    public mutating func loadOlderHistory(
        availableIDs: [String],
        anchor: ChatScrollAnchor
    ) -> [ChatScrollAction] {
        guard let resolved = Self.resolve(anchor, savedIndex: state.anchorIndex, in: availableIDs) else {
            return []
        }
        state.atBottom = false
        state.anchor = resolved
        state.anchorIndex = availableIDs.firstIndex(of: resolved.id) ?? state.anchorIndex
        saveCurrentPosition()
        return [.keepAnchor(id: resolved.id, offset: resolved.offset)]
    }

    /// 用户点「回到底部」：贴底并收起提示。
    public mutating func scrollToBottom() -> [ChatScrollAction] {
        var actions: [ChatScrollAction] = [.followBottom(animated: true)]
        if state.showsNewContentBadge {
            state.showsNewContentBadge = false
            actions.append(.showNewContentBadge(false))
        }
        state.atBottom = true
        state.anchor = nil
        saveCurrentPosition()
        return actions
    }

    /// 删除会话 / 退登时释放该会话记录。
    public mutating func release(sessionID: String) {
        positions.removeValue(forKey: sessionID)
        if state.sessionID == sessionID {
            state = ChatScrollState()
        }
    }

    public static func nearestAnchorIndex(for index: Int, count: Int) -> Int? {
        guard count > 0 else { return nil }
        return min(max(index, 0), count - 1)
    }

    public static func nearestAnchorID(for index: Int, in availableIDs: [String]) -> String? {
        guard let resolved = nearestAnchorIndex(for: index, count: availableIDs.count) else { return nil }
        return availableIDs[resolved]
    }

    private static func resolve(
        _ anchor: ChatScrollAnchor,
        savedIndex: Int,
        in availableIDs: [String]
    ) -> ChatScrollAnchor? {
        if availableIDs.isEmpty { return nil }
        if availableIDs.contains(anchor.id) { return anchor }
        guard let nearest = nearestAnchorID(for: savedIndex, in: availableIDs) else { return nil }
        return ChatScrollAnchor(id: nearest, offset: anchor.offset)
    }

    private mutating func saveCurrentPosition() {
        guard let sessionID = state.sessionID else { return }
        positions[sessionID] = ChatScrollPosition(
            anchor: state.anchor,
            anchorIndex: state.anchorIndex,
            atBottom: state.atBottom
        )
    }
}
