// 输入框上方的「后台还有 N 个在跑」胶囊：清单为空时整块不渲染。
//
// 律师看到的是「主会话已经空闲」，而后台可能还跑着断线续跑的轮次、子任务或任务式
// 会话——这一行就是那些活的唯一呈现。已跑时长是判断「是不是卡死了」的依据，所以
// `startedAt` 解析不出来时宁可不显示秒数，也不编一个 0.0s（对齐 Web BackgroundRuns）。
import SwiftUI
import FachuanKit

public struct BackgroundRunsBar: View {
    public let background: BackgroundOut?

    @State private var expanded = false

    public init(background: BackgroundOut?) {
        self.background = background
    }

    private var items: [BackgroundItem] {
        background?.items ?? []
    }

    /// 状态词：后端透传 `running` / `queued`；不认识的宁可原样显示，不替它编一句。
    public static func statusText(_ status: String) -> String {
        switch status {
        case "running": return "运行中"
        case "queued": return "排队中"
        default: return status
        }
    }

    /// 工作类型：只按 `BackgroundOut.items[].kind` 既有取值区分，未知值原样显示。
    public static func kindText(_ kind: String) -> String {
        switch TaskCenterEntryKind.backgroundKind(kind) {
        case .chatRun: return "在线聊天"
        case .sessionSubtask: return "会话内子任务"
        case .standaloneTask: return "独立任务"
        case .followUpJob: return "后续综合"
        case .other: return kind.isEmpty ? "后台工作" : kind
        case .approval, .question: return kind
        }
    }

    public var body: some View {
        if !items.isEmpty {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Button {
                    expanded.toggle()
                } label: {
                    HStack(spacing: FachuanSpacing.xs) {
                        Circle()
                            .fill(FachuanColor.mutedForeground)
                            .frame(width: 6, height: 6)
                        Text("后台还有 \(items.count) 个在跑")
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.foreground)
                        Image(systemName: expanded ? "chevron.up" : "chevron.down")
                            .font(.system(size: 9, weight: .semibold))
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    .padding(.horizontal, FachuanSpacing.sm)
                    .padding(.vertical, 3)
                    .background(FachuanColor.card, in: Capsule())
                    .overlay(Capsule().stroke(FachuanColor.border, lineWidth: 1))
                }
                .buttonStyle(.plain)
                .accessibilityLabel("后台还有 \(items.count) 个在跑")
                .accessibilityHint(expanded ? "收起后台运行清单" : "展开后台运行清单")

                if expanded {
                    panel
                }
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, FachuanSpacing.xs)
        }
    }

    private var panel: some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                ForEach(Array(items.enumerated()), id: \.offset) { _, item in
                    HStack(spacing: FachuanSpacing.sm) {
                        Text(Self.kindText(item.kind))
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .padding(.horizontal, 5)
                            .padding(.vertical, 1)
                            .background(FachuanColor.muted, in: Capsule())
                            .fixedSize()
                        Text(item.label.isEmpty ? item.id : item.label)
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                        Spacer(minLength: 0)
                        Text(Self.statusText(item.status))
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.mutedForeground)
                        if let started = FachuanTime.parse(item.startedAt) {
                            Text(FachuanTime.elapsed(context.date.timeIntervalSince(started)))
                                .font(FachuanType.meta)
                                .foregroundStyle(FachuanColor.mutedForeground.opacity(0.7))
                                .monospacedDigit()
                        }
                    }
                }
            }
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, FachuanSpacing.xs)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(
                FachuanColor.secondary.opacity(0.4),
                in: RoundedRectangle(cornerRadius: FachuanRadius.card)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.card)
                    .stroke(FachuanColor.border, lineWidth: 1)
            )
        }
        .accessibilityLabel("后台运行清单")
    }
}

#Preview("Background runs") {
    BackgroundRunsBar(
        background: BackgroundOut(
            sessionId: "s-1",
            items: [
                BackgroundItem(kind: "task", id: "t-1", label: "后台整理材料", status: "running", agent: "pi", startedAt: "2026-12-20T09:00:00+08:00"),
                BackgroundItem(kind: "task", id: "t-2", label: "案例检索", status: "queued", agent: "pi", startedAt: ""),
            ],
            running: 1
        )
    )
    .frame(width: 380)
    .background(FachuanColor.background)
}
