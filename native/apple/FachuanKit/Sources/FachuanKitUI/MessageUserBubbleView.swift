// 用户消息气泡与上下文芯片（业务归属 / 页面 / 选段 / @ 引用 / 上传附件）。
import Foundation
import SwiftUI
import FachuanKit

struct MessageUserBubbleView: View {
    let message: CopilotMessage
    var isScrolling: (() -> Bool)? = nil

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
                        .font(FachuanType.body)
                        .foregroundStyle(FachuanColor.foreground)
                        .textSelection(.enabled)
                        .multilineTextAlignment(.leading)
                        .padding(.horizontal, FachuanSpacing.md)
                        .padding(.vertical, 9)
                        .background(FachuanColor.userBubble, in: bubbleShape)
                        .overlay(
                            bubbleShape.strokeBorder(FachuanColor.border.opacity(0.55), lineWidth: 0.5)
                        )
                        .fixedSize(horizontal: false, vertical: true)
                }
                if let createdAt = message.createdAt {
                    Text(fachuanClock(createdAt))
                        .font(FachuanType.micro)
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
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .accessibilityHidden(true)
                    Text(quote.text)
                        .font(FachuanType.meta)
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
            ForEach(Array(message.attachmentNames.enumerated()), id: \.offset) { _, name in
                chip(icon: "paperclip", text: name, trailing: nil)
            }
        }
    }

    private func chip(icon: String, text: String, trailing: String?) -> some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: icon)
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.foreground)
                .accessibilityHidden(true)
            Text(text)
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
            if let trailing {
                Text(trailing)
                    .font(FachuanType.meta)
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
