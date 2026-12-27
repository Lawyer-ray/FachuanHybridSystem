// 提问弹窗：按 QuestionSpec 渲染单选/多选/自由文本/comment，收集 QuestionAnswerItem。
import Foundation
import SwiftUI
import FachuanKit

public struct QuestionSheet: View {
    public let question: PendingQuestion
    public let scopeText: String?
    public let isActionable: Bool?
    public let ownershipNote: String?
    public let peerHandled: Bool
    public let submitState: QuestionSubmitState
    public let queuedCount: Int
    public let queueIndex: Int
    public let onSelectPrevious: (() -> Void)?
    public let onSelectNext: (() -> Void)?
    public let onAnswer: ([QuestionAnswerItem], Bool) -> Void

    @State private var selections: [String: Set<String>] = [:]
    @State private var freeTexts: [String: String] = [:]
    @State private var comments: [String: String] = [:]
    /// 收到时刻：`createdAt` 解析不出来时当倒计时起点
    @State private var receivedAt = Date()
    @Environment(\.dismiss) private var dismiss

    public init(
        question: PendingQuestion,
        scopeText: String? = nil,
        isActionable: Bool? = nil,
        ownershipNote: String? = nil,
        peerHandled: Bool = false,
        submitState: QuestionSubmitState = .idle,
        queuedCount: Int = 1,
        queueIndex: Int = 0,
        onSelectPrevious: (() -> Void)? = nil,
        onSelectNext: (() -> Void)? = nil,
        onAnswer: @escaping ([QuestionAnswerItem], Bool) -> Void
    ) {
        let normalizedCount = max(1, queuedCount)
        self.question = question
        self.scopeText = scopeText
        self.isActionable = isActionable
        self.ownershipNote = ownershipNote
        self.peerHandled = peerHandled
        self.submitState = submitState
        self.queuedCount = normalizedCount
        self.queueIndex = min(max(queueIndex, 0), normalizedCount - 1)
        self.onSelectPrevious = onSelectPrevious
        self.onSelectNext = onSelectNext
        self.onAnswer = onAnswer
    }

    private var model: QuestionCardModel {
        QuestionCardModel(
            question: question,
            scopeText: scopeText,
            isActionable: isActionable,
            ownershipNote: ownershipNote,
            peerHandled: peerHandled
        )
    }

    private var canInteract: Bool {
        let model = self.model
        return model.canSubmit && !submitState.blocksActions
    }

    /// 是否已有答案/选项（与 `buildAnswers()` 同口径）：Enter 只在已有答案时提交，零答案不靠回车误走「跳过」。
    private var hasAnswer: Bool {
        question.questions.contains { spec in
            let selectedLabels = (spec.options ?? [])
                .map(\.label)
                .filter { selections[spec.id]?.contains($0) ?? false }
            let text = (spec.allowFreeform ?? true)
                ? (freeTexts[spec.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                : ""
            return !selectedLabels.isEmpty || !text.isEmpty
        }
    }

    /// 提交按钮的 Return 快捷：仅非提交中、可提交且已有答案时启用；组词态由 action 内实时守卫二次拦截。
    private var submitDefaultShortcut: KeyboardShortcut? {
        guard hasAnswer, canInteract else { return nil }
        return .defaultAction
    }

    private func submitAnswerFromButton() {
        let answers = buildAnswers()
        // 零答案按 skipped 提交（与前端 store/question.ts 同口径）
        if answers.isEmpty {
            onAnswer([], true)
        } else {
            onAnswer(answers, false)
        }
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

    public var body: some View {
        let model = self.model
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
                    header(model)
                    if let note = model.peerHandledNote {
                        notice(note, color: FachuanColor.statusYellowFg)
                    } else if let note = model.actionabilityNote {
                        notice(note, color: FachuanColor.statusYellowFg)
                    }
                    if let message = submitState.message {
                        let colors = submitToneColor(submitState.tone)
                        Text(message)
                            .font(FachuanType.meta)
                            .foregroundStyle(colors.fg)
                            .padding(FachuanSpacing.sm)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .background(colors.bg, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                            .accessibilityIdentifier("question.submitState")
                    }
                    ForEach(question.questions, id: \.id) { spec in
                        specCard(spec)
                    }
                    .disabled(!canInteract)
                }
                .padding(FachuanSpacing.lg)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            Divider().overlay(FachuanColor.border)
            footer
        }
        .background(FachuanColor.background)
        .onChange(of: question.questionId) { _, _ in
            // 队列切换后上一题的草稿不能串到下一题。
            selections = [:]
            freeTexts = [:]
            comments = [:]
            receivedAt = Date()
        }
    }

    /// 多条待答提问的队列切换条：与 InlineApprovalBar 的 i/n 导航同口径。
    private var queueNavigation: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Button {
                onSelectPrevious?()
            } label: {
                HStack(spacing: 2) {
                    Image(systemName: "chevron.left")
                        .accessibilityHidden(true)
                    Text("上一条")
                }
                .font(FachuanType.meta.weight(.medium))
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(queueIndex <= 0 || onSelectPrevious == nil)
            .accessibilityLabel("上一条待答提问")
            .accessibilityIdentifier("question.queue.previous")

            Text("第 \(min(queueIndex + 1, queuedCount))/\(queuedCount) 条")
                .font(FachuanType.meta.weight(.medium))
                .foregroundStyle(FachuanColor.accentPillFg)
                .monospacedDigit()
                .padding(.horizontal, 8)
                .padding(.vertical, 2)
                .background(FachuanColor.accentPillBg, in: Capsule())
                .accessibilityLabel("第 \(queueIndex + 1) 条，共 \(queuedCount) 条待答提问")
                .accessibilityIdentifier("question.queue.position")

            Button {
                onSelectNext?()
            } label: {
                HStack(spacing: 2) {
                    Text("下一条")
                    Image(systemName: "chevron.right")
                        .accessibilityHidden(true)
                }
                .font(FachuanType.meta.weight(.medium))
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(queueIndex >= queuedCount - 1 || onSelectNext == nil)
            .accessibilityLabel("下一条待答提问")
            .accessibilityIdentifier("question.queue.next")

            Spacer(minLength: 0)
        }
    }

    private func notice(_ text: String, color: Color) -> some View {
        Text(text)
            .font(FachuanType.meta)
            .foregroundStyle(color)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func header(_ model: QuestionCardModel) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            if queuedCount > 1 {
                queueNavigation
            }
            Text("请回答问题")
                .font(FachuanType.title)
                .foregroundStyle(FachuanColor.foreground)
            HStack(spacing: FachuanSpacing.xs) {
                Text("范围")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(model.scopeText)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.foreground)
            }
            if let timeout = model.timeoutSeconds {
                questionCountdown(timeout, model: model)
                Text(model.windowBasisText)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text(model.timeoutExplanation)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                Text(model.windowBasisText)
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
    }

    /// 提问超时不是「失效」而是「本轮按假设继续，仍可补答」——文案必须说清楚，
    /// 否则律师会以为自己错过了、答案送不到（对齐 Web `QuestionCountdown`）。
    private func questionCountdown(_ timeout: Int, model: QuestionCardModel) -> some View {
        TimelineView(.periodic(from: .now, by: 1)) { context in
            let remaining = model.remainingSeconds(at: context.date, receivedAt: receivedAt) ?? 0
            HStack(spacing: 3) {
                Image(systemName: "clock")
                    .font(FachuanType.meta)
                if remaining > 0 {
                    Text("\(FachuanTime.countdown(remaining)) 后按假设继续")
                        .monospacedDigit()
                } else {
                    Text("已超时，仍可补答")
                }
            }
            .font(FachuanType.meta)
            .foregroundStyle(remaining > 0 ? FachuanColor.mutedForeground : FachuanColor.statusYellowFg)
            .accessibilityLabel(remaining > 0 ? "剩余 \(FachuanTime.countdown(remaining))" : "已超时，仍可补答")
        }
    }

    private func specCard(_ spec: QuestionSpec) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Text(spec.question)
                .font(FachuanType.lead)
                .foregroundStyle(FachuanColor.foreground)

            if let context = spec.context, !context.isEmpty {
                Text(context)
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }

            if let options = spec.options, !options.isEmpty {
                if spec.allowMultiple == true {
                    VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                        ForEach(options, id: \.label) { option in
                            Toggle(isOn: multipleBinding(specId: spec.id, label: option.label)) {
                                optionLabel(option)
                            }
                            .toggleStyle(.switch)
                        }
                    }
                } else {
                    VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                        ForEach(options, id: \.label) { option in
                            singleOptionRow(specId: spec.id, option: option)
                        }
                    }
                }
            }

            if spec.allowFreeform ?? true {
                styledField(
                    placeholder: "输入回答…",
                    text: Binding(
                        get: { freeTexts[spec.id] ?? "" },
                        set: { value in
                            freeTexts[spec.id] = value
                            // 单选：自由文本与选项互斥；多选：文本与选择共存（与前端 question.ts 一致）
                            if spec.allowMultiple != true,
                               !value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                                selections[spec.id] = []
                            }
                        }
                    )
                )
            }

            if spec.allowComment == true {
                styledField(
                    placeholder: "补充说明（可选）",
                    text: Binding(
                        get: { comments[spec.id] ?? "" },
                        set: { comments[spec.id] = $0 }
                    )
                )
            }
        }
        .padding(FachuanSpacing.md)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(
            FachuanColor.card,
            in: RoundedRectangle(cornerRadius: FachuanRadius.card)
        )
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }

    private func optionLabel(_ option: QuestionOption) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(option.label)
                .font(FachuanType.body)
                .foregroundStyle(FachuanColor.foreground)
            if let description = option.description, !description.isEmpty {
                Text(description)
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }
        }
    }

    private func singleOptionRow(specId: String, option: QuestionOption) -> some View {
        let selected = selections[specId]?.contains(option.label) ?? false
        return Button {
            if selected {
                selections[specId] = []          // 再点已选项取消
            } else {
                selections[specId] = [option.label]
                freeTexts[specId] = ""            // 单选与自由文本互斥
            }
        } label: {
            HStack(alignment: .top, spacing: FachuanSpacing.sm) {
                Image(systemName: selected ? "largecircle.fill.circle" : "circle")
                    .font(FachuanType.body)
                    .foregroundStyle(selected ? FachuanColor.primary : FachuanColor.mutedForeground)
                optionLabel(option)
                Spacer(minLength: 0)
            }
            .padding(FachuanSpacing.sm)
            .background(
                selected ? FachuanColor.muted : Color.clear,
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
            )
        }
        .buttonStyle(.plain)
    }

    private func multipleBinding(specId: String, label: String) -> Binding<Bool> {
        Binding(
            get: { selections[specId]?.contains(label) ?? false },
            set: { isOn in
                var set = selections[specId] ?? []
                if isOn {
                    set.insert(label)
                } else {
                    set.remove(label)
                }
                selections[specId] = set
            }
        )
    }

    private func styledField(placeholder: String, text: Binding<String>) -> some View {
        TextField(placeholder, text: text)
            .font(FachuanType.body)
            .foregroundStyle(FachuanColor.foreground)
            .textFieldStyle(.plain)
            .padding(.horizontal, FachuanSpacing.sm)
            .padding(.vertical, FachuanSpacing.xs)
            .background(
                FachuanColor.background,
                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl)
            )
            .overlay(
                RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                    .stroke(FachuanColor.border, lineWidth: 1)
            )
    }

    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Button("关闭") {
                dismiss()
            }
            .buttonStyle(.bordered)
            .keyboardShortcut(.cancelAction)
            .help("关闭提问（Esc）")
            .accessibilityIdentifier("question.close")

            Button("跳过") {
                onAnswer([], true)
            }
            .buttonStyle(.bordered)
            .disabled(!canInteract)
            Spacer()
            Button("提交") {
                // IME 组词中（自由文本/补充说明有未上屏候选）回车不得提交。
                guard !FachuanKeyboardComposing.isComposing() else { return }
                submitAnswerFromButton()
            }
            .buttonStyle(.borderedProminent)
            .tint(FachuanColor.primary)
            .keyboardShortcut(submitDefaultShortcut)
            .disabled(!canInteract)
            .help(hasAnswer ? "提交回答（Enter）" : "先选择选项或填写回答后可按 Enter 提交")
        }
        .padding(.horizontal, FachuanSpacing.lg)
        .padding(.vertical, FachuanSpacing.md)
        .background(FachuanColor.background)
    }

    private func buildAnswers() -> [QuestionAnswerItem] {
        question.questions.compactMap { spec in
            let selectedLabels = (spec.options ?? [])
                .map(\.label)
                .filter { selections[spec.id]?.contains($0) ?? false }
            let text = (spec.allowFreeform ?? true)
                ? (freeTexts[spec.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                : ""
            let comment = (spec.allowComment ?? false)
                ? (comments[spec.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                : ""
            // 未作答的题不回传（后端会把空答案标成 answered 而非 unanswered）
            guard !selectedLabels.isEmpty || !text.isEmpty else { return nil }
            return QuestionAnswerItem(
                id: spec.id,
                selections: selectedLabels,
                text: text,
                comment: comment
            )
        }
    }
}

private func previewQuestion() -> PendingQuestion {
    let json = #"""
    [
      {
        "id": "scope",
        "question": "需要审查合同的哪些范围？",
        "context": "可多选，也可补充其他范围。",
        "options": [
          { "label": "全文", "description": "逐条审查全部条款" },
          { "label": "仅违约责任", "description": "聚焦违约金与赔偿" }
        ],
        "allowMultiple": true,
        "allowFreeform": true,
        "allowComment": true
      }
    ]
    """#
    let specs = (try? JSONDecoder().decode([QuestionSpec].self, from: Data(json.utf8))) ?? []
    return PendingQuestion(
        questionId: "q-1",
        sessionId: "s-1",
        questions: specs,
        timeoutSeconds: 120
    )
}

#Preview("Question") {
    QuestionSheet(question: previewQuestion(), onAnswer: { _, _ in })
}
