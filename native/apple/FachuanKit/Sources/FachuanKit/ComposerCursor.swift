import Foundation

/// 输入法的 UTF-16 选区与合成态快照。`location`/`length` 与 `NSRange` 同口径。
public struct ComposerSelection: Equatable, Sendable {
    public var location: Int
    public var length: Int
    public var isMarked: Bool

    public init(location: Int, length: Int = 0, isMarked: Bool = false) {
        self.location = location
        self.length = length
        self.isMarked = isMarked
    }

    public init(range: NSRange, isMarked: Bool = false) {
        self.init(location: range.location, length: range.length, isMarked: isMarked)
    }

    public var range: NSRange { NSRange(location: location, length: length) }
    public var isCollapsed: Bool { length == 0 }
    /// 光标位置：有选区时取选区右端（与原生编辑器 `selectedRange` 的焦点端一致）。
    public var caretUTF16: Int { length == 0 ? location : location + length }
    public static let zero = ComposerSelection(location: 0, length: 0)
}

/// 一次纯文本替换的结果：新正文与新选区，调用方据此同步原生编辑器。
public struct ComposerEdit: Equatable, Sendable {
    public let text: String
    public let selection: ComposerSelection

    public init(text: String, selection: ComposerSelection) {
        self.text = text
        self.selection = selection
    }
}

/// 原生按键的抽象；IME 合成态优先级高于所有菜单/提交快捷键（PIT-006）。
public enum ComposerKey: Equatable, Sendable {
    case returnKey
    case shiftReturn
    case commandReturn
    case upArrow
    case downArrow
    case escape
    case other
}

/// 键盘裁决结果：只有 `.submit` 走统一提交；`.insertNewline` / `.pass` 交还原生编辑器。
public enum ComposerKeyRoute: Equatable, Sendable {
    case submit
    case menuUp
    case menuDown
    case menuPick
    case menuDismiss
    case insertNewline
    case pass
}

/// 基于 UTF-16 的光标/选区运算（纯函数，不依赖 AppKit/UIKit）。
public enum ComposerCursor {
    /// 把任意选区限制到正文长度内。
    public static func clampedRange(_ range: NSRange, utf16Length: Int) -> NSRange {
        let length = max(0, utf16Length)
        let start = min(max(0, range.location), length)
        let end = min(max(start, range.location + max(0, range.length)), length)
        return NSRange(location: start, length: end - start)
    }

    /// 向前取完整的组合字符边界（落在 emoji 代理对/组合序列内部时回到该字符起点）。
    public static func graphemeBoundaryBefore(_ offset: Int, in text: String) -> Int {
        let ns = text as NSString
        let length = ns.length
        guard offset > 0 else { return 0 }
        guard offset < length else { return length }
        let range = ns.rangeOfComposedCharacterSequence(at: offset)
        return range.location < offset ? range.location : offset
    }

    /// 向后取完整的组合字符边界（落在 emoji 代理对/组合序列内部时前进到该字符终点）。
    public static func graphemeBoundaryAfter(_ offset: Int, in text: String) -> Int {
        let ns = text as NSString
        let length = ns.length
        guard offset > 0 else { return 0 }
        guard offset < length else { return length }
        let range = ns.rangeOfComposedCharacterSequence(at: offset)
        return range.location < offset ? range.location + range.length : offset
    }

    /// 把选区对齐到组合字符边界，避免替换半个 emoji 或拆开代理对。
    public static func normalizedSelection(_ range: NSRange, in text: String) -> NSRange {
        let ns = text as NSString
        let clamped = clampedRange(range, utf16Length: ns.length)
        if clamped.length == 0 {
            let location = graphemeBoundaryBefore(clamped.location, in: text)
            return NSRange(location: location, length: 0)
        }
        let start = graphemeBoundaryBefore(clamped.location, in: text)
        let end = graphemeBoundaryAfter(clamped.location + clamped.length, in: text)
        return NSRange(location: start, length: max(0, end - start))
    }

    /// 组词态只镜像原生选区，不拿旧 binding 归一化（marked 文本可能超出 binding 长度，如 `{5,0}` vs "你好"）；
    /// 非组词态才对齐到组合字符边界。
    public static func mirroredSelection(_ selection: ComposerSelection, in text: String) -> ComposerSelection {
        let range = selection.isMarked
            ? selection.range
            : normalizedSelection(selection.range, in: text)
        return ComposerSelection(range: range, isMarked: selection.isMarked)
    }

    /// 发送意图的纯函数闸门（PIT-006）：IME 组词态（`isMarked`）一律不可发送/插话/追问，
    /// 也不可预览提交；UI 据此禁用按钮，`submit()` 另用桥接实时 `isComposing` 兜底。
    public static func canSend(
        isEnabled: Bool,
        isStreaming: Bool,
        text: String,
        isSteering: Bool,
        isMarked: Bool
    ) -> Bool {
        isEnabled
            && !isStreaming
            && !isSteering
            && !isMarked
            && !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    /// 流式期间的「插话 / 追问」闸门：与 `canSend` 同口径，组词态一律不可提交。
    public static func canSteerNow(
        isEnabled: Bool,
        isStreaming: Bool,
        canSteer: Bool,
        text: String,
        isSteering: Bool,
        isMarked: Bool
    ) -> Bool {
        isEnabled
            && isStreaming
            && canSteer
            && !isSteering
            && !isMarked
            && !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    /// 用 `insertion` 替换选区；只替换选区本身，绝不吞掉其后的正文。
    public static func replace(text: String, selection: NSRange, with insertion: String) -> ComposerEdit {
        let ns = text as NSString
        let normalized = normalizedSelection(selection, in: text)
        let head = ns.substring(to: normalized.location)
        let tail = ns.substring(from: normalized.location + normalized.length)
        let next = head + insertion + tail
        let caret = (head as NSString).length + (insertion as NSString).length
        return ComposerEdit(text: next, selection: ComposerSelection(location: caret, length: 0))
    }

    /// 在当前选区（或光标处）插入文字；空选区即普通插入。
    public static func insert(_ insertion: String, text: String, selection: NSRange) -> ComposerEdit {
        replace(text: text, selection: selection, with: insertion)
    }

    /// 只有折叠选区、未处于 IME 合成态时才识别光标前的 `@` / `/` token。
    public static func token(text: String, selection: ComposerSelection) -> MentionToken? {
        guard !selection.isMarked, selection.isCollapsed else { return nil }
        let ns = text as NSString
        let caret = min(max(0, selection.location), ns.length)
        return Mention.detectToken(text: text, caretUTF16: caret)
    }

    /// 只替换 token 自身范围；之后的内容原样保留。
    public static func replaceToken(
        text: String,
        selection: ComposerSelection,
        token: MentionToken,
        with insertion: String
    ) -> ComposerEdit? {
        guard !selection.isMarked, selection.isCollapsed,
              selection.location == token.end,
              token.start >= 0, token.start <= token.end,
              token.end <= (text as NSString).length else { return nil }
        return replace(
            text: text,
            selection: NSRange(location: token.start, length: token.end - token.start),
            with: insertion
        )
    }

    /// Esc 只关掉「同一 token」：起点或查询词变化后菜单可以重新打开。
    public static func tokenSignature(_ token: MentionToken?) -> String? {
        guard let token else { return nil }
        return "\(token.start):\(token.query)"
    }

    /// PIT-006 键盘裁决：
    /// 1. 合成态（markedText）期间全部交还输入法，Enter 只确认候选、绝不发送；
    /// 2. 菜单打开时上下键移动、Enter 选中、Esc 先关菜单；
    /// 3. Shift/Option+Enter 换行；
    /// 4. 普通 Enter 与 ⌘↩ 均提交发送；Esc 在没有菜单时不触发停止。
    public static func routeKey(_ key: ComposerKey, isMarkedText: Bool, menuOpen: Bool) -> ComposerKeyRoute {
        if isMarkedText { return .pass }
        if key == .commandReturn { return .submit }
        if key == .shiftReturn { return .insertNewline }
        if menuOpen {
            switch key {
            case .upArrow: return .menuUp
            case .downArrow: return .menuDown
            case .returnKey: return .menuPick
            case .escape: return .menuDismiss
            case .commandReturn: return .submit
            case .shiftReturn: return .insertNewline
            case .other: return .pass
            }
        }
        switch key {
        case .returnKey, .commandReturn: return .submit
        case .shiftReturn: return .insertNewline
        case .escape: return .pass
        case .upArrow, .downArrow, .other: return .pass
        }
    }
}

/// 程序化聚焦闸门（纯状态，可在单测里钉住）：同一个 focus token 只消费一次；
/// 禁用态、IME 组词态不抢焦点，令牌留给之后的重试。
public struct ComposerFocusGate: Equatable, Sendable {
    /// 聚焦重试预算：25 次尝试 / 24×60ms ≈ 1.44s。旧版 8 次尝试（7×60ms = 420ms）在冷启动窗口变 key、
    /// 后台激活、关闭 sheet 的退场动画下不够，首屏光标会静默丢失。
    public static let retryAttemptLimit = 25
    public static let retryIntervalMilliseconds = 60

    public private(set) var lastHandledToken: UUID?

    public init() {}

    public func wantsFocus(token: UUID?, isEnabled: Bool, hasMarkedText: Bool) -> Bool {
        guard isEnabled, !hasMarkedText, let token else { return false }
        return token != lastHandledToken
    }

    public mutating func markHandled(_ token: UUID?) {
        guard let token else { return }
        lastHandledToken = token
    }

    /// 重试预算耗尽后的令牌去留：只有「窗口已就绪但 makeFirstResponder/becomeFirstResponder 始终失败」
    /// 才消费令牌（避免迟到抢焦点）；窗口一直没 key/可见（冷启动、后台、sheet 未关）或 IME 组词中
    /// 保留令牌，等窗口变 key / 下次视图更新再重试。
    public mutating func finishRetryBudget(token: UUID?, windowWasReady: Bool, hasMarkedText: Bool) {
        guard windowWasReady, !hasMarkedText else { return }
        markHandled(token)
    }
}
