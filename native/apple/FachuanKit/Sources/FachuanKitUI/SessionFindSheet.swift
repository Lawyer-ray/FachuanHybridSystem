// 会话内查找（⌘F）：只查当前已加载消息并明确标注范围，不冒充服务端全文搜索。
import Foundation
import SwiftUI
import FachuanKit

/// 查找命中索引的纯步进逻辑：边界钳制，空列表恒为 0（按钮与 ⌘G / ⇧⌘G 共用）。
public enum SessionFindNavigation {
    public static func stepped(index: Int, delta: Int, count: Int) -> Int {
        guard count > 0 else { return 0 }
        return min(max(index + delta, 0), count - 1)
    }
}

public struct SessionFindSheet: View {
    public let messages: [CopilotMessage]
    @Binding public var query: String
    @Binding public var index: Int
    public let onJumpToMessage: ((String) -> Void)?
    @Environment(\.dismiss) private var dismiss
    @FocusState private var queryFocused: Bool

    public init(
        messages: [CopilotMessage],
        query: Binding<String>,
        index: Binding<Int>,
        onJumpToMessage: ((String) -> Void)? = nil
    ) {
        self.messages = messages
        self._query = query
        self._index = index
        self.onJumpToMessage = onJumpToMessage
    }

    private var hits: [(id: String, snippet: String)] {
        let keyword = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !keyword.isEmpty else { return [] }
        var out: [(id: String, snippet: String)] = []
        for message in messages {
            let body = message.content
            guard let range = body.range(of: keyword, options: [.caseInsensitive]) else { continue }
            let start = body.index(range.lowerBound, offsetBy: -24, limitedBy: body.startIndex) ?? body.startIndex
            let end = body.index(range.upperBound, offsetBy: 36, limitedBy: body.endIndex) ?? body.endIndex
            out.append((message.id, String(body[start..<end]).replacingOccurrences(of: "\n", with: " ")))
        }
        return out
    }

    public var body: some View {
        let list = hits
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.sm) {
                Image(systemName: "magnifyingglass")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                TextField("在当前会话已加载消息中查找", text: $query)
                    .textFieldStyle(.plain)
                    .font(FachuanType.body)
                    .focused($queryFocused)
                Text("已加载 \(messages.count) 条 · 仅当前会话")
                    .font(FachuanType.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize()
            }
            if list.isEmpty {
                Text(query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "输入关键词开始查找" : "当前已加载内容中没有找到匹配")
                    .font(FachuanType.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            } else {
                HStack(spacing: FachuanSpacing.sm) {
                    Text("找到 \(list.count) 处")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    Button("上一个") {
                        index = SessionFindNavigation.stepped(index: index, delta: -1, count: list.count)
                        if list.indices.contains(index) { onJumpToMessage?(list[index].id) }
                    }
                    .keyboardShortcut("g", modifiers: [.command, .shift])
                    .disabled(index <= 0)
                    Button("下一个") {
                        index = SessionFindNavigation.stepped(index: index, delta: 1, count: list.count)
                        if list.indices.contains(index) { onJumpToMessage?(list[index].id) }
                    }
                    .keyboardShortcut("g", modifiers: .command)
                    .disabled(index >= list.count - 1)
                }
                ScrollView {
                    VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                        ForEach(Array(list.enumerated()), id: \.offset) { offset, hit in
                            Button {
                                index = offset
                                onJumpToMessage?(hit.id)
                                dismiss()
                            } label: {
                                Text((offset == index ? "▸ " : "  ") + hit.snippet)
                                    .font(FachuanType.meta)
                                    .foregroundStyle(offset == index ? FachuanColor.foreground : FachuanColor.mutedForeground)
                                    .lineLimit(2)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                    .padding(.horizontal, FachuanSpacing.sm)
                                    .padding(.vertical, 4)
                                    .background(offset == index ? FachuanColor.muted : Color.clear,
                                                in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                        }
                    }
                }
            }
            HStack { Spacer(); Button("关闭") { dismiss() } }
        }
        .padding(FachuanSpacing.md)
        #if os(macOS)
        .frame(minWidth: 420, minHeight: 220)
        #else
        .presentationDetents([.medium])
        #endif
        .onChange(of: query) { _, _ in index = 0 }
        .onAppear {
            // sheet 首帧可能尚未挂好第一响应者，延后一个 runloop 再置焦点。
            Task { @MainActor in queryFocused = true }
        }
        #if os(macOS)
        .onExitCommand { dismiss() }
        #endif
    }
}
