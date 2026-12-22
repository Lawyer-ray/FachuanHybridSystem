import SwiftUI
import FachuanKit

/// 不占用下一稿的编辑区；窄屏把操作放到第二行，附件较多时局部横向滚动。
struct RunStatusView: View {
    let status: RunStatus
    let input: BotComposerInput
    let sessionTitles: [String: String]
    let select: (String) -> Void
    @State private var confirmCreation = false

    init(
        status: RunStatus,
        input: BotComposerInput,
        sessionTitles: [String: String] = [:],
        select: @escaping (String) -> Void
    ) {
        self.status = status
        self.input = input
        self.sessionTitles = sessionTitles
        self.select = select
    }

    var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            ViewThatFits(in: .horizontal) {
                HStack(spacing: FachuanSpacing.sm) {
                    Text(status.title).fixedSize()
                    Spacer(minLength: 0)
                    actions.fixedSize()
                }
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    Text(status.title)
                    actions
                }
            }
            if !status.files.isEmpty {
                ScrollView(.horizontal) {
                    HStack(spacing: FachuanSpacing.md) {
                        ForEach(status.files) { item in
                            Label("\(item.filename) · \(item.state.rawValue)", systemImage: icon(item.state))
                                .foregroundStyle(item.state == .failed ? FachuanColor.statusRedFg : FachuanColor.foreground)
                        }
                    }
                }
            }
        }
        .font(FachuanType.meta)
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.xs)
        .confirmationDialog("已核对会话列表？", isPresented: $confirmCreation, titleVisibility: .visible) {
            Button("仍需新建，返回编辑") { input.acknowledgeCreation(status.id) }
        } message: {
            Text("上次创建可能已成功。确认后不自动发送；下次发送将新建会话。")
        }
    }

    private var actions: some View {
        HStack(spacing: FachuanSpacing.sm) {
            if status.otherSessionIDs.count > 1 {
                Menu("切换运行中会话 (\(status.otherSessionIDs.count))") {
                    ForEach(status.otherSessionIDs, id: \.self) { sid in
                        let title = sessionTitles[sid]?.trimmingCharacters(in: .whitespacesAndNewlines)
                        Button(title?.isEmpty == false ? title! : "会话 \(sid.prefix(8))") {
                            select(sid)
                        }
                    }
                }
            } else if let other = status.otherSessionID {
                Button("返回会话") { select(other) }
            }
            if status.canSync {
                Button("检查状态") { input.synchronize(status.id) }
                    .accessibilityIdentifier("bot.run.sync")
            }
            if status.needsCreationDecision {
                Button("已核对") { confirmCreation = true }
            }
            if status.canRetry {
                if let deadline = status.retryAfter {
                    TimelineView(.periodic(from: .now, by: 1)) { context in
                        let remaining = deadline.timeIntervalSince(context.date)
                        if remaining > 0 { Text("\(Int(ceil(remaining))) 秒后可重试").monospacedDigit() }
                        else { retry }
                    }
                } else { retry }
            }
        }
        .buttonStyle(.bordered)
        .controlSize(.small)
    }

    private var retry: some View {
        Button("重试同次发送") { input.retry(status.id) }
            .accessibilityIdentifier("bot.run.retry")
            .help("保留原问题、材料和模型；不会发送输入框里的新稿")
    }

    private func icon(_ state: UploadProgress.State) -> String {
        switch state {
        case .waiting: "clock"
        case .uploading: "arrow.up.circle"
        case .uploaded: "checkmark.circle"
        case .failed: "exclamationmark.triangle"
        }
    }
}
