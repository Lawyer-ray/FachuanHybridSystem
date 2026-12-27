// 悬浮横向内联审批门禁条：停靠在输入框上方，复用 ApprovalCardModel 全部 fail-closed 安全不变量。
import Foundation
import SwiftUI
import FachuanKit

/// 待审批 / 待提问队列的选中态纯模型（按 item id 记忆，不依赖数组下标）。
/// 规则：
/// - 首次同步或队列空后重新到达：选中第一条；
/// - 当前选中项仍在且没有新项到达：保持当前选中（处理其它条目后不跳走）；
/// - 当前选中项消失，或有新项到达：回退到第一条；
/// - 上一条/下一条按队列顺序步进并夹在 `0...(count-1)`。
public struct PendingQueueSelection: Equatable, Sendable {
    public private(set) var selectedID: String?
    private var knownIDs: [String]

    public init(selectedID: String? = nil, knownIDs: [String] = []) {
        self.selectedID = selectedID
        self.knownIDs = knownIDs
    }

    /// 用当前队列 id 同步状态。新项到达或选中项消失时回退到第一条。
    public mutating func sync(ids: [String]) {
        let previous = Set(knownIDs)
        let arrivedNew = ids.contains { !previous.contains($0) }
        knownIDs = ids
        guard let first = ids.first else {
            selectedID = nil
            return
        }
        if arrivedNew {
            selectedID = first
            return
        }
        if let selectedID, ids.contains(selectedID) { return }
        selectedID = first
    }

    /// 选中指定 id；不在当前队列中则忽略。
    public mutating func select(_ id: String, in ids: [String]) {
        guard ids.contains(id) else { return }
        selectedID = id
        knownIDs = ids
    }

    /// 上一条（-1）/ 下一条（+1），越界夹在首尾。
    public mutating func step(_ delta: Int, in ids: [String]) {
        guard !ids.isEmpty else {
            selectedID = nil
            knownIDs = []
            return
        }
        let current = index(in: ids) ?? 0
        let next = min(max(current + delta, 0), ids.count - 1)
        selectedID = ids[next]
        knownIDs = ids
    }

    /// 当前选中 id；选中项缺失时回退为第一条。
    public func selectedID(in ids: [String]) -> String? {
        guard !ids.isEmpty else { return nil }
        if let selectedID, ids.contains(selectedID) { return selectedID }
        return ids.first
    }

    /// 当前选中项在队列中的下标（0 基）；选中项缺失时回退为第一条的下标。
    public func index(in ids: [String]) -> Int? {
        guard let id = selectedID(in: ids) else { return nil }
        return ids.firstIndex(of: id)
    }
}

/// 待办队列稳定排序：优先本地到达序号 `arrivedSeq`，其次 `createdAt`，最后保持输入顺序。
public enum PendingQueueOrdering {
    public static func approvals(
        _ rows: [PendingApproval],
        entries: [String: PendingEntry] = [:]
    ) -> [PendingApproval] {
        let indexed = Array(rows.enumerated())
        return indexed.sorted { lhs, rhs in
            if let order = compare(
                lhsSeq: entries[lhs.element.approvalId]?.arrivedSeq,
                rhsSeq: entries[rhs.element.approvalId]?.arrivedSeq,
                lhsDate: FachuanTime.parse(lhs.element.createdAt),
                rhsDate: FachuanTime.parse(rhs.element.createdAt)
            ) {
                return order
            }
            return lhs.offset < rhs.offset
        }.map(\.element)
    }

    public static func questions(
        _ rows: [PendingQuestion],
        entries: [String: PendingEntry] = [:]
    ) -> [PendingQuestion] {
        let indexed = Array(rows.enumerated())
        return indexed.sorted { lhs, rhs in
            if let order = compare(
                lhsSeq: entries[lhs.element.questionId]?.arrivedSeq,
                rhsSeq: entries[rhs.element.questionId]?.arrivedSeq,
                lhsDate: FachuanTime.parse(lhs.element.createdAt),
                rhsDate: FachuanTime.parse(rhs.element.createdAt)
            ) {
                return order
            }
            return lhs.offset < rhs.offset
        }.map(\.element)
    }

    /// 从任务中心待办行 id（`pending|<sessionID>|<kind>|<itemID>`）取回原始 itemID（可含 `|`）。
    public static func taskCenterPendingItemID(from entryID: String) -> String? {
        guard entryID.hasPrefix("pending|") else { return nil }
        let rest = String(entryID.dropFirst("pending|".count))
        let parts = rest.split(separator: "|", maxSplits: 2, omittingEmptySubsequences: false)
        guard parts.count == 3, !parts[2].isEmpty else { return nil }
        return String(parts[2])
    }

    /// 返回 true 表示 lhs 应排在 rhs 前；nil 表示两者不可比，交给稳定兜底。
    private static func compare(
        lhsSeq: UInt64?,
        rhsSeq: UInt64?,
        lhsDate: Date?,
        rhsDate: Date?
    ) -> Bool? {
        if let lhsSeq, let rhsSeq, lhsSeq != rhsSeq { return lhsSeq < rhsSeq }
        if lhsSeq != nil, rhsSeq == nil { return true }
        if lhsSeq == nil, rhsSeq != nil { return false }
        if let lhsDate, let rhsDate, lhsDate != rhsDate { return lhsDate < rhsDate }
        if lhsDate != nil, rhsDate == nil { return true }
        if lhsDate == nil, rhsDate != nil { return false }
        return nil
    }
}

/// 任务中心行点击「审批 / 回答」后，等待目标会话待办列表就绪再选中该条目的请求。
public struct PendingQueueRequest: Equatable, Sendable {
    public var kind: PendingKind
    public var itemID: String
    public var sessionID: String?

    public init(kind: PendingKind, itemID: String, sessionID: String?) {
        self.kind = kind
        self.itemID = itemID
        self.sessionID = sessionID
    }
}

public struct InlineApprovalBar: View {
    public let approval: PendingApproval
    public let entry: PendingEntry?
    public let isActionable: Bool?
    public let ownershipNote: String?
    public let peerHandled: Bool
    public let submitState: ApprovalSubmitState
    public let queuedCount: Int
    public let queueIndex: Int
    public let onSelectPrevious: (() -> Void)?
    public let onSelectNext: (() -> Void)?
    public let onOpenDetail: () -> Void
    public let onDecide: (Bool, String) -> Void

    /// 收到时刻：`createdAt` 解析不出来时作为超时窗口起点（与 ApprovalSheet 同源）。
    @State private var receivedAt = Date()
    #if os(macOS)
    /// 仅当用户用 Tab 把焦点移到审批条本身时才响应 Enter/Escape；不抢 Composer 的 Enter。
    @FocusState private var isKeyboardFocused: Bool
    #endif

    public init(
        approval: PendingApproval,
        entry: PendingEntry? = nil,
        isActionable: Bool? = nil,
        ownershipNote: String? = nil,
        peerHandled: Bool = false,
        submitState: ApprovalSubmitState = .idle,
        queuedCount: Int = 1,
        queueIndex: Int = 0,
        onSelectPrevious: (() -> Void)? = nil,
        onSelectNext: (() -> Void)? = nil,
        onOpenDetail: @escaping () -> Void,
        onDecide: @escaping (Bool, String) -> Void
    ) {
        let normalizedCount = max(1, queuedCount)
        self.approval = approval
        self.entry = entry
        self.isActionable = isActionable
        self.ownershipNote = ownershipNote
        self.peerHandled = peerHandled
        self.submitState = submitState
        self.queuedCount = normalizedCount
        self.queueIndex = min(max(queueIndex, 0), normalizedCount - 1)
        self.onSelectPrevious = onSelectPrevious
        self.onSelectNext = onSelectNext
        self.onOpenDetail = onOpenDetail
        self.onDecide = onDecide
    }

    private var model: ApprovalCardModel {
        ApprovalCardModel(
            approval: approval,
            entry: entry,
            isActionable: isActionable,
            ownershipNote: ownershipNote,
            peerHandled: peerHandled
        )
    }

    private var riskKind: String {
        (approval.riskLevel ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    private var isElevatedRisk: Bool {
        riskKind == "critical" || riskKind == "high"
            || model.impact == .delete || model.impact == .external
            || model.waiterDead
    }

    private var isMediumRisk: Bool {
        riskKind == "medium"
    }

    private var accentRimColor: Color {
        if isElevatedRisk { return FachuanColor.statusRed.opacity(0.55) }
        if isMediumRisk { return FachuanColor.statusYellow.opacity(0.6) }
        return FachuanColor.statusPurple.opacity(0.45)
    }

    private var iconStyle: (symbol: String, bg: Color, fg: Color) {
        if isElevatedRisk {
            return ("exclamationmark.shield", FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        }
        if isMediumRisk {
            return ("exclamationmark.shield", FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        }
        return ("wrench.and.screwdriver", FachuanColor.statusPurpleBg, FachuanColor.statusPurpleFg)
    }

    private var secondaryWarningText: (text: String, color: Color)? {
        if model.waiterDead {
            return ("等待进程已失效，该审批可能已超时", FachuanColor.statusRedFg)
        }
        if let note = model.actionabilityNote {
            return (note, FachuanColor.statusYellowFg)
        }
        if let blocked = model.approveBlockedReason {
            return ("\(blocked)点击同意将打开详情核对参数。", FachuanColor.statusYellowFg)
        }
        if model.needsSecondConfirmation {
            return ("高风险操作，点击同意将打开详情进行二次确认", FachuanColor.statusYellowFg)
        }
        return nil
    }

    public var body: some View {
        let model = self.model
        let icon = iconStyle

        TimelineView(.periodic(from: .now, by: 1)) { context in
            let remaining = model.remainingSeconds(at: context.date, receivedAt: receivedAt)
            let timedOut = model.isTimedOut(at: context.date, receivedAt: receivedAt)
            let locked = submitState.blocksActions || timedOut

            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                HStack(alignment: .center, spacing: FachuanSpacing.sm) {
                    // 左侧 28x28 图标徽章
                    Image(systemName: icon.symbol)
                        .font(FachuanType.small.weight(.medium))
                        .foregroundStyle(icon.fg)
                        .frame(width: 28, height: 28)
                        .background(
                            icon.bg,
                            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                        )
                        .accessibilityHidden(true)

                    // 中间简洁摘要 + 倒计时 + 队列数
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(spacing: 6) {
                            Text(model.actionText)
                                .fachuanFont(.small, weight: .semibold)
                                .foregroundStyle(FachuanColor.foreground)
                                .lineLimit(1)

                            Text("· \(model.objectText ?? "待核对对象")")
                                .fachuanFont(.small)
                                .foregroundStyle(model.objectText == nil ? FachuanColor.statusYellowFg : FachuanColor.mutedForeground)
                                .lineLimit(1)
                                .truncationMode(.middle)

                            countdownPill(remaining: remaining)

                            if queuedCount > 1 {
                                HStack(spacing: 2) {
                                    Button {
                                        onSelectPrevious?()
                                    } label: {
                                        Image(systemName: "chevron.left")
                                            .font(FachuanType.micro.weight(.semibold))
                                            .frame(width: 16, height: 18)
                                            .accessibilityHidden(true)
                                    }
                                    .buttonStyle(.plain)
                                    .disabled(queueIndex <= 0 || onSelectPrevious == nil)
                                    .accessibilityLabel("上一条待审批")
                                    .accessibilityIdentifier("bot.approval.inline.previous")

                                    Text("\(min(queueIndex + 1, queuedCount))/\(queuedCount)")
                                        .font(FachuanType.micro.weight(.medium))
                                        .foregroundStyle(FachuanColor.accentPillFg)
                                        .monospacedDigit()
                                        .accessibilityLabel("第 \(queueIndex + 1) 条，共 \(queuedCount) 条待审批")
                                        .accessibilityIdentifier("bot.approval.inline.position")

                                    Button {
                                        onSelectNext?()
                                    } label: {
                                        Image(systemName: "chevron.right")
                                            .font(FachuanType.micro.weight(.semibold))
                                            .frame(width: 16, height: 18)
                                            .accessibilityHidden(true)
                                    }
                                    .buttonStyle(.plain)
                                    .disabled(queueIndex >= queuedCount - 1 || onSelectNext == nil)
                                    .accessibilityLabel("下一条待审批")
                                    .accessibilityIdentifier("bot.approval.inline.next")
                                }
                                .padding(.horizontal, 4)
                                .background(FachuanColor.accentPillBg, in: Capsule())
                            }
                        }

                        if let warning = secondaryWarningText {
                            Text(warning.text)
                                .font(FachuanType.micro)
                                .foregroundStyle(warning.color)
                                .lineLimit(1)
                        }
                    }
                    .frame(minWidth: 0, maxWidth: .infinity, alignment: .leading)

                    // 右侧动作区：详情 / 拒绝 / 同意
                    HStack(spacing: FachuanSpacing.xs) {
                        Button("详情", action: onOpenDetail)
                            .font(FachuanType.meta.weight(.medium))
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .padding(.horizontal, 9)
                            .padding(.vertical, 5)
                            .contentShape(Rectangle())
                            .buttonStyle(.plain)
                            .help("查看完整参数、风险评估与拒绝理由")
                            .accessibilityLabel("查看审批详情")
                            .accessibilityIdentifier("bot.approval.inline.detail")

                        Button {
                            onDecide(false, "")
                        } label: {
                            Text("拒绝")
                                .font(FachuanType.meta.weight(.medium))
                                .foregroundStyle(
                                    (!model.canReject || locked)
                                        ? FachuanColor.mutedForeground
                                        : FachuanColor.foreground
                                )
                                .padding(.horizontal, 10)
                                .padding(.vertical, 5)
                                .background(
                                    FachuanColor.card,
                                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                )
                                .overlay(
                                    RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                        .strokeBorder(FachuanColor.border, lineWidth: 1)
                                )
                        }
                        .buttonStyle(.plain)
                        .disabled(!model.canReject || locked)
                        .accessibilityLabel("拒绝\(model.actionText)")
                        .accessibilityIdentifier("bot.approval.inline.reject")

                        Button {
                            if model.needsSecondConfirmation || !model.canApprove {
                                onOpenDetail()
                            } else {
                                onDecide(true, "")
                            }
                        } label: {
                            Text("同意")
                                .font(FachuanType.meta.weight(.semibold))
                                .foregroundStyle(FachuanColor.primaryForeground)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 5)
                                .background(
                                    FachuanColor.primary,
                                    in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                )
                                .opacity((!model.actionable || locked) ? 0.45 : 1)
                        }
                        .buttonStyle(.plain)
                        .disabled(!model.actionable || locked)
                        .help(
                            model.needsSecondConfirmation || !model.canApprove
                                ? "将在详情弹窗中核对完整参数并确认"
                                : "允许执行该工具操作"
                        )
                        .accessibilityLabel(
                            model.needsSecondConfirmation || !model.canApprove
                                ? "打开详情核对并同意\(model.actionText)"
                                : "同意\(model.actionText)"
                        )
                        .accessibilityIdentifier("bot.approval.inline.approve")
                    }
                }

                if let message = submitState.message {
                    let colors = submitToneColor(submitState.tone)
                    Text(message)
                        .font(FachuanType.micro)
                        .foregroundStyle(colors.fg)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, 4)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(colors.bg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                        .accessibilityIdentifier("approval.submitState")
                }
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, 10)
            .fachuanFloatingCard(
                cornerRadius: FachuanRadius.panel,
                isFocused: keyboardFocusHighlight,
                accentBorder: accentRimColor
            )
        }
        .onChange(of: approval.approvalId) { _, _ in
            receivedAt = Date()
            #if os(macOS)
            // 队列切到下一条审批时收回键盘焦点，避免焦点残留导致误触下一条。
            isKeyboardFocused = false
            #endif
        }
        #if os(macOS)
        // 只有审批条自身获得焦点（Tab 聚焦）才会收到 onKeyPress；
        // Composer 的 NSTextView 保持第一响应者时 Enter 仍归 Composer 发送。
        .focusable()
        .focused($isKeyboardFocused)
        .onKeyPress(.return) { handleKeyPress(.return) }
        .onKeyPress(.escape) { handleKeyPress(.escape) }
        .help(approvalKeyboardHelp)
        #endif
    }

    private var keyboardFocusHighlight: Bool {
        #if os(macOS)
        isKeyboardFocused
        #else
        false
        #endif
    }

    #if os(macOS)
    private var approvalKeyboardHelp: String {
        let model = self.model
        if model.needsSecondConfirmation {
            return "Tab 聚焦后：高风险操作需在详情中二次确认；Esc 不触发拒绝"
        }
        return "Tab 聚焦后：Enter 同意，Esc 拒绝"
    }

    private func handleKeyPress(_ key: ApprovalKeyboardKey) -> KeyPress.Result {
        let model = self.model
        let composing = FachuanKeyboardComposing.isComposing()
        if composing { return .ignored }
        let timedOut = model.isTimedOut(at: Date(), receivedAt: receivedAt)
        let locked = submitState.blocksActions || timedOut
        let action = ApprovalKeyboardDecision.decide(
            key: key,
            isComposing: composing,
            canApprove: model.canApprove,
            canDeny: model.canReject,
            requiresSecondConfirmation: model.needsSecondConfirmation,
            confirmedSecondStep: false,
            isSubmitting: locked,
            allowsEscapeDeny: !model.needsSecondConfirmation
        )
        switch action {
        case .approve:
            onDecide(true, "")
            return .handled
        case .deny:
            onDecide(false, "")
            return .handled
        case .openDetail:
            onOpenDetail()
            return .handled
        case .none:
            // 尤其包含 critical/needsSecondConfirmation 的 Enter：不批准、不吞键。
            return .ignored
        }
    }
    #endif

    private func countdownPill(remaining: Int) -> some View {
        HStack(spacing: 3) {
            Image(systemName: "clock")
                .font(FachuanType.micro)
                .accessibilityHidden(true)
            if remaining > 0 {
                Text(FachuanTime.countdown(remaining))
                    .monospacedDigit()
            } else {
                Text("已超时")
            }
        }
        .font(FachuanType.micro)
        .foregroundStyle(remaining > 0 ? FachuanColor.mutedForeground : FachuanColor.statusRedFg)
        .padding(.horizontal, 6)
        .padding(.vertical, 1)
        .background(
            remaining > 0 ? FachuanColor.muted : FachuanColor.statusRedBg,
            in: Capsule()
        )
        .accessibilityLabel(remaining > 0 ? "剩余 \(FachuanTime.countdown(remaining))" : "已超时，按拒绝处理")
    }

    private func submitToneColor(_ tone: TaskCenterStatusTone) -> (bg: Color, fg: Color) {
        switch tone {
        case .pending: return (FachuanColor.statusYellowBg, FachuanColor.statusYellowFg)
        case .running: return (FachuanColor.statusBlueBg, FachuanColor.statusBlueFg)
        case .success: return (FachuanColor.statusGreenBg, FachuanColor.statusGreenFg)
        case .failure: return (FachuanColor.statusRedBg, FachuanColor.statusRedFg)
        case .muted: return (FachuanColor.muted, FachuanColor.mutedForeground)
        }
    }
}
