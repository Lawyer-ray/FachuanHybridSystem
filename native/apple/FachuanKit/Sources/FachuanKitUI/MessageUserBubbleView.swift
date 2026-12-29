// 用户消息气泡与上下文芯片（业务归属 / 页面 / 选段 / @ 引用 / 上传附件）。
import Foundation
import SwiftUI
import FachuanKit

/// 历史附件下载入口：由 `BotChatView` 顶层注入环境，把当前会话 id 与「下载→预览」
/// 动作绑在一起；`MessageUserBubbleView` 只读环境，不改 `MessageRow` 签名。
/// 默认 nil = 不提供下载（预览、单测与未接线宿主保持静态只读 chip 外观）。
public struct AttachmentDownloadHandler: @unchecked Sendable {
    public let handle: (SentAttachmentRef) -> Void

    public init(handle: @escaping (SentAttachmentRef) -> Void) {
        self.handle = handle
    }
}

private struct AttachmentDownloadHandlerKey: EnvironmentKey {
    static let defaultValue: AttachmentDownloadHandler? = nil
}

public extension EnvironmentValues {
    var attachmentDownloadHandler: AttachmentDownloadHandler? {
        get { self[AttachmentDownloadHandlerKey.self] }
        set { self[AttachmentDownloadHandlerKey.self] = newValue }
    }
}

struct MessageUserBubbleView: View {
    let message: CopilotMessage
    var isScrolling: (() -> Bool)? = nil
    var onEditAndResend: ((CopilotMessage) -> Void)? = nil
    var onCopyToNewSession: ((String) -> Void)? = nil
    @Environment(\.attachmentDownloadHandler) private var attachmentDownloadHandler
    @Environment(\.fachuanTextScale) private var textScale

    #if os(macOS)
    @State private var hoverBox = RowHoverBox()
    #endif

    var body: some View {
        let bubbleShape = RoundedRectangle(cornerRadius: FachuanRadius.panel, style: .continuous)
        HStack(alignment: .bottom, spacing: FachuanSpacing.sm) {
            Spacer(minLength: 48)
            VStack(alignment: .trailing, spacing: FachuanSpacing.xs) {
                contextChips
                let trimmed = message.content.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty {
                    Text(message.content)
                        .fachuanFont(.body)
                        .foregroundStyle(FachuanColor.foreground)
                        .textSelection(.enabled)
                        .multilineTextAlignment(.leading)
                        .padding(.horizontal, FachuanSpacing.md * FachuanGeometryScale.resolved(textScale))
                        .padding(.vertical, 9 * FachuanGeometryScale.resolved(textScale))
                        .background(FachuanColor.userBubble, in: bubbleShape)
                        .overlay(
                            bubbleShape.strokeBorder(FachuanColor.border.opacity(0.55), lineWidth: 0.5)
                        )
                        .fixedSize(horizontal: false, vertical: true)
                        // MAC-01：用户提问气泡右键（复制提问正文 / 复制引用材料清单 / 取回编辑重发 / 多模型对比）。
                        .fachuanContextMenu(
                            items: ContextMenuPlanner.userBubble(
                                hasText: !trimmed.isEmpty,
                                hasAttachments: !message.attachmentNames.isEmpty,
                                hasRefs: !message.refs.isEmpty,
                                hasQuote: !(message.quote?.text.isEmpty ?? true),
                                capabilities: ContextMenuCapabilities(
                                    isLoggedIn: true,
                                    isPrivacyShielded: FachuanFilePreviewAccess.isPrivacyShielded()
                                )
                            )
                        ) { action in
                            switch action {
                            case "user.copyText":
                                fachuanCopy(message.content)
                            case "user.copyMaterials":
                                var parts: [String] = []
                                if !message.attachmentNames.isEmpty {
                                    parts.append("附件：" + message.attachmentNames.joined(separator: "、"))
                                }
                                if !message.refs.isEmpty {
                                    parts.append("引用：" + message.refs.map(\.name).joined(separator: "、"))
                                }
                                if let q = message.quote, !q.text.isEmpty {
                                    parts.append("引文：\(q.text)")
                                }
                                if !parts.isEmpty { fachuanCopy(parts.joined(separator: "\n")) }
                            case "user.editAndResend":
                                onEditAndResend?(message)
                            case "user.newMultiLaneSession":
                                onCopyToNewSession?(message.content)
                            default:
                                break
                            }
                        }
                }
                if let createdAt = message.createdAt {
                    Text(fachuanClock(createdAt))
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .monospacedDigit()
                        #if os(macOS)
                        .modifier(RowHoverOpacityModifier(hoverBox: hoverBox, alwaysVisible: false, restingOpacity: 0))
                        #endif
                }
            }
        }
        #if os(macOS)
        .onHover { hovered in
            if hovered && (isScrolling?() == true) { return }
            if hoverBox.isHovered != hovered { hoverBox.isHovered = hovered }
        }
        #endif
    }

    @ViewBuilder
    private var contextChips: some View {
        VStack(alignment: .trailing, spacing: FachuanSpacing.xs) {
            if let biz = message.bizHint {
                chip(
                    icon: "briefcase",
                    text: "\(biz.kind == "case" ? "本案" : "本委托") · \(biz.title)",
                    trailing: "#\(biz.refId)"
                )
            }
            if let page = message.pageHint, !page.isEmpty {
                chip(icon: "mappin", text: page, trailing: nil)
            }
            if let quote = message.quote, !quote.text.isEmpty {
                HStack(spacing: FachuanSpacing.xs) {
                    Image(systemName: "quote.opening")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                    Text(quote.text)
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(2)
                }
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.vertical, FachuanSpacing.xs)
                .frame(maxWidth: 320, alignment: .leading)
                .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                .overlay(
                    RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                        .stroke(FachuanColor.border, lineWidth: 1)
                )
            }
            ForEach(Array(message.refs.enumerated()), id: \.offset) { _, ref in
                chip(icon: ref.isFolder ? "folder" : "doc.text", text: ref.name, trailing: nil)
            }
            // 历史附件 chip：有下载入口且带 attachment_id 时可点（下载→预览）；
            // 否则保持原静态只读 chip（仅 attachmentNames 的旧构造同外观）。
            if message.attachmentRefs.isEmpty {
                ForEach(Array(message.attachmentNames.enumerated()), id: \.offset) { _, name in
                    chip(icon: "paperclip", text: name, trailing: nil)
                }
            } else {
                ForEach(Array(message.attachmentRefs.enumerated()), id: \.offset) { _, ref in
                    if let attachmentDownloadHandler, !ref.attachmentId.isEmpty {
                        Button {
                            attachmentDownloadHandler.handle(ref)
                        } label: {
                            attachmentChip(ref: ref, downloadable: true)
                        }
                        .buttonStyle(.plain)
                        .accessibilityLabel("下载并预览 \(ref.name)")
                        .accessibilityHint("下载当前会话的历史附件并打开预览")
                        .accessibilityIdentifier("bot.attachment.download.\(ref.attachmentId)")
                    } else {
                        attachmentChip(ref: ref, downloadable: false)
                    }
                }
            }
        }
    }

    /// 附件 chip：`downloadable` 时尾部加小图标提示可点，不可点时与普通 chip 外观一致。
    private func attachmentChip(ref: SentAttachmentRef, downloadable: Bool) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "paperclip")
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.foreground)
                .accessibilityHidden(true)
            Text(ref.name)
                .fachuanFont(.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            if downloadable {
                Image(systemName: "arrow.down.circle")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.foreground)
                    .accessibilityHidden(true)
            }
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, 3)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .contentShape(Rectangle())
    }

    private func chip(icon: String, text: String, trailing: String?) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: icon)
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.foreground)
                .accessibilityHidden(true)
            Text(text)
                .fachuanFont(.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            if let trailing {
                Text(trailing)
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.foreground)
                    .monospacedDigit()
            }
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, 3)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.ctl)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
    }
}
