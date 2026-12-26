import SwiftUI
import FachuanKit

/// 应用层把每个动作绑定到呈现时的 owner；视图不自行存储或组装待发材料。
@MainActor
public struct BotComposerInput {
    let owner: DraftOwner?
    let isCurrent: () -> Bool
    let draft: ComposerDraft
    let text: Binding<String>
    let background: Binding<Bool>
    let scopeConfirmed: Bool
    let memoryOnly: Bool
    let submitting: Bool
    let creating: Bool
    let localDrafts: [ComposerDraft]
    let recoverable: [SendSnapshot]
    let status: RunStatus?
    let retry: (UUID) -> Void
    let synchronize: (UUID) -> Void
    let acknowledgeCreation: (UUID) -> Void
    let submit: (SendMode) -> Void
    let preview: () -> SendSnapshot?
    let confirm: (SendSnapshot) -> Void
    let recover: (UUID) -> Void
    let selectLocal: (DraftKey) -> Void
    let quickPrompt: (String) -> Void
    let addAttachments: ([OutgoingAttachment]) -> Void
    let removeAttachment: (String) -> Void
    let pickMention: (MentionCandidate) -> Bool
    let removeMention: (Int) -> Void
    let removeQuote: () -> Void

    public init(
        owner: DraftOwner?, isCurrent: @escaping () -> Bool, draft: ComposerDraft, text: Binding<String>, background: Binding<Bool>,
        scopeConfirmed: Bool, memoryOnly: Bool, submitting: Bool, creating: Bool,
        localDrafts: [ComposerDraft], recoverable: [SendSnapshot],
        status: RunStatus? = nil, retry: @escaping (UUID) -> Void = { _ in },
        synchronize: @escaping (UUID) -> Void = { _ in }, acknowledgeCreation: @escaping (UUID) -> Void = { _ in },
        submit: @escaping (SendMode) -> Void, preview: @escaping () -> SendSnapshot?,
        confirm: @escaping (SendSnapshot) -> Void, recover: @escaping (UUID) -> Void,
        selectLocal: @escaping (DraftKey) -> Void, quickPrompt: @escaping (String) -> Void,
        addAttachments: @escaping ([OutgoingAttachment]) -> Void, removeAttachment: @escaping (String) -> Void,
        pickMention: @escaping (MentionCandidate) -> Bool, removeMention: @escaping (Int) -> Void,
        removeQuote: @escaping () -> Void
    ) {
        self.owner = owner
        self.isCurrent = isCurrent
        self.draft = draft
        self.text = text
        self.background = background
        self.scopeConfirmed = scopeConfirmed
        self.memoryOnly = memoryOnly
        self.submitting = submitting
        self.creating = creating
        self.localDrafts = localDrafts
        self.recoverable = recoverable
        self.status = status
        self.retry = retry
        self.synchronize = synchronize
        self.acknowledgeCreation = acknowledgeCreation
        self.submit = submit
        self.preview = preview
        self.confirm = confirm
        self.recover = recover
        self.selectLocal = selectLocal
        self.quickPrompt = quickPrompt
        self.addAttachments = addAttachments
        self.removeAttachment = removeAttachment
        self.pickMention = pickMention
        self.removeMention = removeMention
        self.removeQuote = removeQuote
    }
}

/// 空态快捷卡的动作：空白稿走统一提交；已有内容/后台模式只插入预填，不清空草稿。
public enum QuickPromptAction: Equatable, Sendable {
    case submit
    case prefill
}

extension BotComposerInput {
    /// README:75 承诺的降级文案：身份或存储保护不可用（或副窗口内存隔离）时，草稿仅本次可用。
    public static let memoryOnlyNoticeText = "身份或存储保护不可用，草稿仅本次可用"

    /// `memoryOnly == false` 时为 nil（不显示提示）。
    public var memoryOnlyNotice: String? {
        memoryOnly ? Self.memoryOnlyNoticeText : nil
    }

    public static func quickPromptAction(hasExistingContent: Bool, background: Bool) -> QuickPromptAction {
        hasExistingContent || background ? .prefill : .submit
    }

    /// 以当前绑定与快照判断，避免界面承诺与 `CopilotStore.quickPrompt` 的实际行为不一致。
    public var quickPromptAction: QuickPromptAction {
        let currentText = text.wrappedValue.trimmingCharacters(in: .whitespacesAndNewlines)
        return Self.quickPromptAction(
            hasExistingContent: !draft.isEmpty || !currentText.isEmpty,
            background: background.wrappedValue
        )
    }

    public var quickPromptHint: String? {
        quickPromptAction == .prefill ? "已有草稿：点击只插入建议，不会清空或自动发送" : nil
    }
}

private struct DraftStorageMemoryOnlyKey: EnvironmentKey {
    static let defaultValue = false
}

public extension EnvironmentValues {
    /// 草稿存储降级为仅内存（身份或存储保护不可用 / 副窗口隔离）。
    /// App 根（`BotTabView`）按 `store.draftsInMemoryOnly` 注入；`ComposerView` 读取后展示提示。
    var draftStorageMemoryOnly: Bool {
        get { self[DraftStorageMemoryOnlyKey.self] }
        set { self[DraftStorageMemoryOnlyKey.self] = newValue }
    }
}

/// 两种查看方式共用同一快照。待核实的旧消息只能取回编辑，不在这里再次发送。
struct SendReview: View {
    let snapshot: SendSnapshot
    let recovering: Bool
    let canRecover: Bool
    let action: () -> Void
    @Environment(\.dismiss) private var dismiss

    private var mode: String {
        switch snapshot.intent.mode {
        case .message: "普通发送"
        case .background: "后台任务"
        case .steer: "插话"
        case .followUp: "结束后追问"
        }
    }

    var body: some View {
        NavigationStack {
            List {
                Section("发送范围") {
                    LabeledContent("方式", value: mode)
                    LabeledContent("归属", value: snapshot.scope.kind == .chat ? "通用对话" : snapshot.scope.title)
                    if snapshot.intent.mode == .message {
                        ForEach(Array(snapshot.agents.enumerated()), id: \.offset) { _, agent in
                            LabeledContent(agent.kind, value: [agent.model, agent.thinkingLevel].compactMap { $0 }.joined(separator: " · "))
                        }
                    }
                }
                Section("正文") { Text(snapshot.text).textSelection(.enabled) }
                if let quote = snapshot.draft.quote {
                    Section("选段 · \(quote.subpath)") {
                        Text(recovering ? quote.text : Transcript.outgoingQuoteText(quote)).textSelection(.enabled)
                    }
                }
                if snapshot.draft.hasMaterials {
                    Section("材料") {
                        ForEach(Array(snapshot.draft.mentions.enumerated()), id: \.offset) { _, ref in
                            Label(ref.subpath == "." ? ref.label : ref.subpath ?? ref.label, systemImage: "at")
                        }
                        ForEach(snapshot.draft.attachments) { file in
                            Label(file.filename + (file.needsReselection ? " · 需重新选择" : ""), systemImage: "paperclip")
                        }
                    }
                }
                if recovering {
                    Text(canRecover ? "上一轮可能已送达，请先核对。取回只还原草稿；编辑后另发是新操作，可能重复执行。" : "输入框已有新稿，请先处理新稿，或复制上面的内容。")
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle(recovering ? "查看待发送内容" : "预览发送")
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("关闭") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button(recovering ? "取回编辑" : "确认发送") { action(); dismiss() }
                        .disabled(recovering && !canRecover)
                }
            }
        }
        #if os(macOS)
        .frame(minWidth: 450, minHeight: 380)
        #endif
    }
}
