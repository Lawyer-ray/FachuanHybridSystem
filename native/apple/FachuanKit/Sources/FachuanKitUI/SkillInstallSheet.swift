// 技能安装 / 新建表单弹窗（支持从本地 SKILL.md 预填或空白新建）。
import SwiftUI
import FachuanKit

struct SkillInstallSheet: View {
    let initialDraft: ParsedSkillDraft
    let onPickAnotherFile: (() -> Void)?
    let onInstall: (SkillCreateRequest) async throws -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var title: String
    @State private var name: String
    @State private var description: String
    @State private var bodyText: String
    @State private var isSubmitting = false
    @State private var errorMessage: String?

    init(
        initialDraft: ParsedSkillDraft,
        onPickAnotherFile: (() -> Void)?,
        onInstall: @escaping (SkillCreateRequest) async throws -> Void
    ) {
        self.initialDraft = initialDraft
        self.onPickAnotherFile = onPickAnotherFile
        self.onInstall = onInstall
        _title = State(initialValue: initialDraft.title)
        _name = State(initialValue: initialDraft.name)
        _description = State(initialValue: initialDraft.description)
        _bodyText = State(initialValue: initialDraft.body)
    }

    private var sanitizedSlug: String {
        SkillMarkdownParser.sanitizeSlug(name)
    }

    private var canSubmit: Bool {
        !isSubmitting
            && !title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !sanitizedSlug.isEmpty
            && !description.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && !bodyText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .center) {
                VStack(alignment: .leading, spacing: 3) {
                    Text(initialDraft.sourceFilename == nil ? "新建个人技能" : "安装本地技能")
                        .fachuanFont(.title, weight: .semibold)
                        .foregroundStyle(FachuanColor.foreground)
                    if let source = initialDraft.sourceFilename {
                        Text("已从「\(source)」解析，确认信息后即可安装启用")
                            .fachuanFont(.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    } else {
                        Text("填写技能名称、触发说明与 Markdown 操作规程，安装后即可在对话中调用")
                            .fachuanFont(.small)
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                }
                Spacer()
                if let onPickAnotherFile {
                    Button("从本地加载…") {
                        dismiss()
                        onPickAnotherFile()
                    }
                    .controlSize(.small)
                }
            }
            .padding(.horizontal, 24)
            .padding(.top, 22)
            .padding(.bottom, 16)

            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)

            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if let errorMessage {
                        HStack(spacing: 8) {
                            Image(systemName: "exclamationmark.triangle.fill")
                                .font(.system(size: 12))
                                .foregroundStyle(FachuanColor.statusRedFg)
                                .accessibilityHidden(true)
                            Text(errorMessage)
                                .fachuanFont(.small)
                                .foregroundStyle(FachuanColor.statusRedFg)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(FachuanColor.statusRedBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                    }

                    HStack(alignment: .top, spacing: 14) {
                        fieldBlock(label: "显示名称", hint: "律师界面展示的中文名称") {
                            TextField("例如：并购尽调清单审查", text: $title)
                                .textFieldStyle(.plain)
                                .fachuanFont(.body)
                                .padding(.horizontal, 10)
                                .frame(height: 32)
                                .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                        .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                                )
                        }

                        fieldBlock(
                            label: "命令标识",
                            hint: sanitizedSlug.isEmpty ? "小写字母、数字和连字符" : "调用命令：/skill:\(sanitizedSlug)"
                        ) {
                            TextField("例如：ma-dd-review", text: $name)
                                .textFieldStyle(.plain)
                                .font(.system(size: 12.5, design: .monospaced))
                                .padding(.horizontal, 10)
                                .frame(height: 32)
                                .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                                .overlay(
                                    RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                        .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                                )
                        }
                    }

                    fieldBlock(label: "触发说明（单行）", hint: "决定 AI 在什么场景自动启用该技能") {
                        TextField("例如：审查并购交易尽调清单与风险披露事项时使用", text: $description)
                            .textFieldStyle(.plain)
                            .fachuanFont(.body)
                            .padding(.horizontal, 10)
                            .frame(height: 32)
                            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: FachuanRadius.ctl, style: .continuous)
                                    .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                            )
                    }

                    fieldBlock(label: "技能正文（Markdown）", hint: "写清审查步骤、输出结构与注意事项") {
                        TextEditor(text: $bodyText)
                            .font(.system(size: 12.5, design: .monospaced))
                            .scrollContentBackground(.hidden)
                            .padding(8)
                            .frame(minHeight: 200, maxHeight: 280)
                            .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous))
                            .overlay(
                                RoundedRectangle(cornerRadius: FachuanRadius.card, style: .continuous)
                                    .strokeBorder(FachuanColor.border, lineWidth: 0.75)
                            )
                    }
                }
                .padding(24)
            }

            Rectangle()
                .fill(FachuanColor.borderLight)
                .frame(height: 0.75)

            HStack {
                Spacer()
                Button("取消") { dismiss() }
                    .keyboardShortcut(.cancelAction)
                    .disabled(isSubmitting)

                Button {
                    submit()
                } label: {
                    HStack(spacing: 6) {
                        if isSubmitting {
                            ProgressView().controlSize(.mini)
                        }
                        Text(isSubmitting ? "安装中…" : "安装并启用")
                    }
                }
                .buttonStyle(.borderedProminent)
                .disabled(!canSubmit)
            }
            .padding(.horizontal, 24)
            .padding(.vertical, 14)
        }
        .background(FachuanColor.background)
        #if os(macOS)
        .frame(width: 600, height: 540)
        #endif
    }

    private func fieldBlock<Content: View>(
        label: String,
        hint: String,
        @ViewBuilder content: () -> Content
    ) -> some View {
        VStack(alignment: .leading, spacing: 5) {
            HStack(alignment: .firstTextBaseline) {
                Text(label)
                    .fachuanFont(.small, weight: .medium)
                    .foregroundStyle(FachuanColor.foreground)
                Spacer()
                Text(hint)
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .lineLimit(1)
            }
            content()
        }
    }

    private func submit() {
        guard canSubmit else { return }
        errorMessage = nil
        isSubmitting = true
        let cleanDesc = description
            .replacingOccurrences(of: "\r\n", with: " ")
            .replacingOccurrences(of: "\n", with: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let payload = SkillCreateRequest(
            name: sanitizedSlug,
            title: title.trimmingCharacters(in: .whitespacesAndNewlines),
            description: cleanDesc,
            body: bodyText.trimmingCharacters(in: .whitespacesAndNewlines),
            scope: "lawyer"
        )
        Task {
            do {
                try await onInstall(payload)
                dismiss()
            } catch {
                errorMessage = error.localizedDescription
                isSubmitting = false
            }
        }
    }
}
