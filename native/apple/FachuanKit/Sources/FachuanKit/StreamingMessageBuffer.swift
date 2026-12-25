import Foundation
import Observation

/// 单条流式助手消息的叶子级文本缓冲：
/// - `content` / `thinking` / `thinkingDone` / `revision` 仅由正在流式输出的那个 `MessageRow` 叶子订阅，
///   使 `CopilotScreen` / `BotChatView` / `NavigationSplitView` / `ScrollView` / `LazyVStack` 在流式输出期间保持 0Hz 刷新；
/// - `rawContent` / `rawThinking` / `rawThinkingDone` 为 `@ObservationIgnored` 同步影子值：
///   `CopilotStore.messages` 快照、单测、导出、复制可随时读到最新文本，且不会把外层大视图树订阅到高频增量；
/// - 用户正在触控板/滚轮滑动时，`publishToUI == false` 仅累积影子值，停止滑动后 `publishPendingIfNeeded()` 一帧同步补齐，
///   彻底避免滚动中修改 `LazyVStack` 文档高度引发的掉帧。
@MainActor
@Observable
public final class StreamingMessageBuffer {
    public private(set) var content: String
    public private(set) var thinking: String
    public private(set) var thinkingDone: Bool
    public private(set) var revision: UInt64 = 0

    @ObservationIgnored public private(set) var rawContent: String
    @ObservationIgnored public private(set) var rawThinking: String
    @ObservationIgnored public private(set) var rawThinkingDone: Bool
    @ObservationIgnored public private(set) var hasPendingUIUpdate = false

    public init(content: String = "", thinking: String = "", thinkingDone: Bool = false) {
        self.content = content
        self.thinking = thinking
        self.thinkingDone = thinkingDone
        self.rawContent = content
        self.rawThinking = thinking
        self.rawThinkingDone = thinkingDone
    }

    public func append(thinking thinkingChunk: String?, delta deltaChunk: String?, publishToUI: Bool) {
        var mutated = false
        if let thinkingChunk, !thinkingChunk.isEmpty {
            rawThinking += thinkingChunk
            rawThinkingDone = false
            mutated = true
        }
        if let deltaChunk, !deltaChunk.isEmpty {
            rawContent += deltaChunk
            rawThinkingDone = true
            mutated = true
        }
        guard mutated else { return }
        if publishToUI {
            publishNow()
        } else {
            hasPendingUIUpdate = true
        }
    }

    public func publishPendingIfNeeded() {
        guard hasPendingUIUpdate else { return }
        publishNow()
    }

    private func publishNow() {
        hasPendingUIUpdate = false
        if thinking != rawThinking { thinking = rawThinking }
        if content != rawContent { content = rawContent }
        if thinkingDone != rawThinkingDone { thinkingDone = rawThinkingDone }
        revision &+= 1
    }
}
