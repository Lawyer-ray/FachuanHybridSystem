import SwiftUI
import FachuanKit

/// C6 版本时间线面板：只展示服务端返回的快照元数据（不冒充正文），
/// 选中后可拉段落级对照；「恢复至此版」必须独立确认，且仅在服务端有并发保护时可用。
public struct SnapshotTimelineView: View {
    public let state: SnapshotTimelineState
    public let onRefresh: (() -> Void)?
    public let onSelect: ((Int?) -> Void)?
    public let onCompare: ((Int) -> Void)?
    public let onRestore: ((Int) -> Void)?
    public let onOpenInWeb: (() -> Void)?

    @State private var pendingRestore: SnapshotMetadata?

    public init(
        state: SnapshotTimelineState,
        onRefresh: (() -> Void)? = nil,
        onSelect: ((Int?) -> Void)? = nil,
        onCompare: ((Int) -> Void)? = nil,
        onRestore: ((Int) -> Void)? = nil,
        onOpenInWeb: (() -> Void)? = nil
    ) {
        self.state = state
        self.onRefresh = onRefresh
        self.onSelect = onSelect
        self.onCompare = onCompare
        self.onRestore = onRestore
        self.onOpenInWeb = onOpenInWeb
    }

    private var timeline: SnapshotTimelineModel { state.timeline }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            header
            if let error = state.errorMessage, !error.isEmpty {
                Text(error)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.statusRedFg)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("snapshot.error")
            }
            if let notice = state.notice, !notice.isEmpty {
                Text(notice)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("snapshot.notice")
            }
            if state.isLoading && timeline.snapshots.isEmpty {
                ProgressView("正在读取版本时间线…")
                    .font(FachuanType.small)
            } else if timeline.snapshots.isEmpty {
                Text("还没有可恢复的版本快照。写回或编辑器保存前系统会自动留底。")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
            } else {
                Text("仅显示版本元数据（时间线不返回历史正文）；「恢复至此版」会先给当前稿留底，可再恢复撤销。")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
                if let recovery = timeline.recoverySeq, recovery > 0 {
                    HStack(spacing: FachuanSpacing.xs) {
                        Text("上一版已留底为 v\(recovery)")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.statusBlueFg)
                        Spacer(minLength: 0)
                        Button("撤销本次恢复") { pendingRestore = timeline.snapshot(for: recovery) ?? SnapshotMetadata(seq: recovery, sha256: "") }
                            .buttonStyle(.bordered)
                            .controlSize(.mini)
                            .disabled(!timeline.recoveryRestorePlan(concurrencyProtected: state.concurrencyProtected).canRestore
                                      || state.restoringSeq != nil)
                            .accessibilityIdentifier("snapshot.undoRestore")
                    }
                }
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    ForEach(timeline.snapshots) { snapshot in
                        // 每分钟重算相对时间（行本身无内部 @State，销毁重建不丢状态）。
                        TimelineView(.everyMinute) { context in
                            row(snapshot, now: context.date)
                                .fachuanContextMenu(
                                    items: ContextMenuPlanner.snapshotTimelineRow(
                                        seq: snapshot.seq,
                                        isCurrent: timeline.currentSeq == snapshot.seq,
                                        canCompare: onCompare != nil,
                                        canRestore: onRestore != nil,
                                        concurrencyProtected: state.concurrencyProtected,
                                        isLoadingCompare: state.isLoadingCompare,
                                        isRestoring: state.restoringSeq != nil,
                                        hasSummary: !snapshot.summaryText.isEmpty,
                                        capabilities: ContextMenuCapabilities(
                                            isLoggedIn: true,
                                            isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded()
                                        )
                                    )
                                ) { action in
                                    switch action {
                                    case "snapshot.compare":
                                        onSelect?(snapshot.seq)
                                        onCompare?(snapshot.seq)
                                    case "snapshot.restore":
                                        pendingRestore = snapshot
                                    case "snapshot.copySummary":
                                        fachuanCopy("v\(snapshot.seq)：\(snapshot.summaryText)")
                                    default:
                                        break
                                    }
                                }
                        }
                    }
                }
            }
        }
        .padding(FachuanSpacing.md)
        .background(FachuanColor.card.opacity(0.6), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border.opacity(0.7), lineWidth: 1)
        )
        .accessibilityIdentifier("snapshot.timeline")
        .confirmationDialog(
            "确认恢复至 v\(pendingRestore?.seq ?? 0)？",
            isPresented: Binding(get: { pendingRestore != nil }, set: { if !$0 { pendingRestore = nil } }),
            titleVisibility: .visible
        ) {
            if let target = pendingRestore {
                Button("恢复至此版（会覆盖当前文件）") {
                    onRestore?(target.seq)
                    pendingRestore = nil
                }
                .accessibilityIdentifier("snapshot.confirmRestore")
                Button("取消", role: .cancel) { pendingRestore = nil }
            }
        } message: {
            Text("恢复是一次写文件操作：会先把当前内容留底为上一版（可在时间线里再恢复回来），再写回所选版本。")
        }
    }

    private var header: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Image(systemName: "clock.arrow.circlepath")
                .font(FachuanType.meta)
                .accessibilityHidden(true)
                .foregroundStyle(FachuanColor.mutedForeground)
            Text("版本时间线")
                .font(FachuanType.meta.weight(.semibold))
                .foregroundStyle(FachuanColor.foreground)
            if let current = timeline.currentSeq {
                Text("当前 v\(current)")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(.horizontal, FachuanSpacing.xs)
                    .padding(.vertical, 1)
                    .background(FachuanColor.muted, in: Capsule())
            }
            Spacer(minLength: 0)
            if let onOpenInWeb {
                Button("在 Web 时间线") { onOpenInWeb() }
                    .buttonStyle(.borderless)
                    .controlSize(.mini)
                    .font(FachuanType.micro)
            }
            Button(state.isLoading ? "刷新中…" : "刷新") { onRefresh?() }
                .buttonStyle(.bordered)
                .controlSize(.mini)
                .disabled(state.isLoading || onRefresh == nil)
                .accessibilityIdentifier("snapshot.refresh")
        }
    }

    private func row(_ snapshot: SnapshotMetadata, now: Date) -> some View {
        let selected = timeline.selectedSeq == snapshot.seq
        let plan = timeline.restorePlan(for: snapshot.seq, concurrencyProtected: state.concurrencyProtected)
        let isCurrent = timeline.currentSeq == snapshot.seq
        return VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(alignment: .firstTextBaseline, spacing: FachuanSpacing.xs) {
                Text("v\(snapshot.seq)")
                    .font(FachuanType.small.weight(.semibold))
                    .foregroundStyle(FachuanColor.foreground)
                if isCurrent {
                    Text("当前")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.statusGreenFg)
                        .padding(.horizontal, 5)
                        .padding(.vertical, 1)
                        .background(FachuanColor.statusGreenBg, in: Capsule())
                }
                Spacer(minLength: 0)
                if !snapshot.createdAt.isEmpty {
                    Text(fachuanRelativeDate(snapshot.createdAt, now: now))
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                        .lineLimit(1)
                        .help(fachuanAbsoluteDate(snapshot.createdAt))
                        .accessibilityIdentifier("snapshot.createdAt.\(snapshot.seq)")
                }
            }
            Text(snapshot.summaryText)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(2)
                .fixedSize(horizontal: false, vertical: true)
            HStack(spacing: FachuanSpacing.sm) {
                Button(selected ? "收起对照" : "段落对照") {
                    if selected {
                        onSelect?(nil)
                    } else {
                        onSelect?(snapshot.seq)
                        onCompare?(snapshot.seq)
                    }
                }
                .buttonStyle(.bordered)
                .controlSize(.mini)
                .disabled(onCompare == nil || state.isLoadingCompare)
                .accessibilityIdentifier("snapshot.compare.\(snapshot.seq)")
                Button(state.restoringSeq == snapshot.seq ? "恢复中…" : "恢复至此版…") {
                    pendingRestore = snapshot
                }
                .buttonStyle(.bordered)
                .controlSize(.mini)
                .disabled(!plan.canRestore || state.restoringSeq != nil || onRestore == nil)
                .help(plan.message)
                .accessibilityIdentifier("snapshot.restore.\(snapshot.seq)")
                Spacer(minLength: 0)
            }
            if selected, let compare = timeline.compare {
                Text(compare.summaryText)
                    .font(FachuanType.micro)
                    .foregroundStyle(compare.found ? FachuanColor.foreground : FachuanColor.statusYellowFg)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityIdentifier("snapshot.compareResult")
                if compare.found, compare.changedParagraphs > 0 {
                    Text("改动段落：\(compare.changedIndices.map { "第 \($0 + 1) 段" }.joined(separator: "、"))")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .fixedSize(horizontal: false, vertical: true)
                }
            } else if selected && state.isLoadingCompare {
                ProgressView().controlSize(.mini)
            }
        }
        .padding(FachuanSpacing.sm)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            selected ? FachuanColor.statusBlueBg.opacity(0.35) : FachuanColor.background.opacity(0.7),
            in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                .stroke(selected ? FachuanColor.statusBlueFg.opacity(0.5) : FachuanColor.border.opacity(0.7), lineWidth: 1)
        )
    }
}
