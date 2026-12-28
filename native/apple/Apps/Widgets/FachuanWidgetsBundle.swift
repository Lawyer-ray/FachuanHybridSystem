#if os(iOS)
import ActivityKit
#endif
import SwiftUI
import WidgetKit

/// iOS WidgetKit + 灵动岛实时活动扩展。
@main
struct FachuanWidgetsBundle: WidgetBundle {
    var body: some Widget {
        FachuanQuickAskWidget()
        #if os(iOS)
        FachuanTaskLiveActivity()
        #endif
    }
}

// MARK: - 主屏快捷入口小组件

struct QuickAskEntry: TimelineEntry {
    let date: Date
}

struct QuickAskProvider: TimelineProvider {
    func placeholder(in context: Context) -> QuickAskEntry {
        QuickAskEntry(date: Date())
    }

    func getSnapshot(in context: Context, completion: @escaping (QuickAskEntry) -> Void) {
        completion(QuickAskEntry(date: Date()))
    }

    func getTimeline(in context: Context, completion: @escaping (Timeline<QuickAskEntry>) -> Void) {
        let entry = QuickAskEntry(date: Date())
        completion(Timeline(entries: [entry], policy: .never))
    }
}

struct FachuanQuickAskWidget: Widget {
    let kind = "FachuanQuickAskWidget"

    var body: some WidgetConfiguration {
        StaticConfiguration(kind: kind, provider: QuickAskProvider()) { _ in
            VStack(alignment: .leading, spacing: 8) {
                HStack(spacing: 6) {
                    Image(systemName: "sparkles")
                        .font(.subheadline.weight(.semibold))
                        .foregroundStyle(.purple)
                    Text("法穿SI Copilot")
                        .font(.caption.weight(.semibold))
                    Spacer()
                }
                Text("快速审合同、查类案或处理待批任务")
                    .font(.caption2)
                    .foregroundStyle(.secondary)
                    .lineLimit(2)
                Spacer(minLength: 0)
                HStack(spacing: 8) {
                    Link(destination: URL(string: "fachuan://task-center")!) {
                        Label("任务中心", systemImage: "checklist")
                            .font(.caption2.weight(.medium))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5)
                            .background(.thinMaterial, in: Capsule())
                    }
                    Link(destination: URL(string: "fachuan://new-chat")!) {
                        Label("新对话", systemImage: "plus.bubble")
                            .font(.caption2.weight(.medium))
                            .padding(.horizontal, 8)
                            .padding(.vertical, 5)
                            .background(.purple.opacity(0.16), in: Capsule())
                    }
                }
            }
            .padding(12)
            .containerBackground(.fill.tertiary, for: .widget)
        }
        .configurationDisplayName(Text("法穿快捷办案"))
        .description(Text("一键进入任务中心或发起新对话。"))
        .supportedFamilies([.systemSmall, .systemMedium])
    }
}

// MARK: - 灵动岛与锁屏实时活动

#if os(iOS)
struct FachuanTaskLiveActivity: Widget {
    var body: some WidgetConfiguration {
        ActivityConfiguration(for: FachuanTaskActivityAttributes.self) { context in
            // 锁屏 / 通知横幅
            HStack(spacing: 12) {
                Image(systemName: context.state.pendingApprovals > 0
                      ? "exclamationmark.bubble.fill"
                      : "sparkles")
                    .font(.title3)
                    .foregroundStyle(context.state.pendingApprovals > 0 ? .orange : .purple)
                VStack(alignment: .leading, spacing: 2) {
                    Text("法穿SI Copilot")
                        .font(.caption.weight(.semibold))
                    Text(context.state.statusLabel)
                        .font(.subheadline.weight(.medium))
                }
                Spacer()
                Link("查看", destination: URL(string: "fachuan://task-center")!)
                    .font(.caption.weight(.semibold))
                    .padding(.horizontal, 10)
                    .padding(.vertical, 6)
                    .background(.purple.opacity(0.18), in: Capsule())
            }
            .padding(14)
        } dynamicIsland: { context in
            DynamicIsland {
                DynamicIslandExpandedRegion(.leading) {
                    Label("法穿", systemImage: "sparkles")
                        .font(.caption.weight(.semibold))
                }
                DynamicIslandExpandedRegion(.trailing) {
                    if context.state.pendingApprovals > 0 {
                        Text("\(context.state.pendingApprovals) 待批")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.orange)
                    } else {
                        Text("\(context.state.runningCount) 运行")
                            .font(.caption.weight(.semibold))
                            .foregroundStyle(.blue)
                    }
                }
                DynamicIslandExpandedRegion(.bottom) {
                    HStack {
                        Text(context.state.statusLabel)
                            .font(.subheadline)
                        Spacer()
                        Link("打开任务中心", destination: URL(string: "fachuan://task-center")!)
                            .font(.caption.weight(.semibold))
                    }
                }
            } compactLeading: {
                Image(systemName: "sparkles")
                    .foregroundStyle(.purple)
            } compactTrailing: {
                Text("\(max(context.state.pendingApprovals, context.state.runningCount))")
                    .font(.caption2.monospacedDigit().weight(.semibold))
            } minimal: {
                Image(systemName: "sparkles")
                    .foregroundStyle(.purple)
            }
            .widgetURL(URL(string: "fachuan://task-center"))
        }
    }
}
#endif
