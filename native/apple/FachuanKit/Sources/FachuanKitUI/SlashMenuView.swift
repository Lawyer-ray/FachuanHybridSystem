// `/` 命令菜单浮层：内置命令 + 技能补全（上下键 + Enter 选择）。
//
// 技能项的主文案是 `title`（中文显示名），副文案以 `/skill:名字 · 描述` 收尾——
// 律师记得住中文名，但真正要敲的是 `name`，两样都得看得见（对齐 Web `SlashMenu`）。
import SwiftUI
import FachuanKit

public struct SlashMenuView: View {
    public let items: [SlashItem]
    public let selectedIndex: Int
    public let onHover: (Int) -> Void
    public let onPick: (Int) -> Void

    public init(
        items: [SlashItem],
        selectedIndex: Int,
        onHover: @escaping (Int) -> Void,
        onPick: @escaping (Int) -> Void
    ) {
        self.items = items
        self.selectedIndex = selectedIndex
        self.onHover = onHover
        self.onPick = onPick
    }

    /// 主文案：技能用中文名；命令没有中文名，仍按 `/命令` 展示。
    public static func primaryText(_ item: SlashItem) -> String {
        if item.kind == "command" { return "/\(item.id)" }
        if let title = item.title, !title.isEmpty { return title }
        return "/skill:\(item.label)"
    }

    /// 副文案：禁用项给原因；技能把必须敲的命令名露出来；命令项已在主文案里。
    public static func secondaryText(_ item: SlashItem) -> String {
        if item.disabled, let hint = item.disabledHint, !hint.isEmpty { return hint }
        if item.kind == "command" { return item.description }
        if let title = item.title, !title.isEmpty {
            return "/skill:\(item.label) · \(item.description)"
        }
        return item.description
    }

    public var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if items.isEmpty {
                    Text("无匹配命令")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.md)
                        .padding(.vertical, FachuanSpacing.sm)
                } else {
                    ForEach(Array(items.enumerated()), id: \.offset) { index, item in
                        row(index: index, item: item)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(maxHeight: 260)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .shadow(color: Color.black.opacity(0.08), radius: 6, x: 0, y: 2)
        .accessibilityLabel("命令菜单")
    }

    private func row(index: Int, item: SlashItem) -> some View {
        let active = index == selectedIndex && !item.disabled
        return Button {
            onPick(index)
        } label: {
            HStack(alignment: .top, spacing: FachuanSpacing.sm) {
                Image(systemName: item.kind == "command" ? "archivebox" : "sparkles")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 16, height: 16)
                VStack(alignment: .leading, spacing: 1) {
                    HStack(spacing: FachuanSpacing.xs) {
                        Text(Self.primaryText(item))
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.foreground)
                            .lineLimit(1)
                        if let badge = item.badge, !badge.isEmpty {
                            Text(badge)
                                .font(FachuanType.micro)
                                .foregroundStyle(FachuanColor.mutedForeground)
                                .padding(.horizontal, 4)
                                .padding(.vertical, 1)
                                .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
                        }
                    }
                    Text(Self.secondaryText(item))
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                }
                Spacer(minLength: 0)
            }
            .padding(.horizontal, FachuanSpacing.md)
            .padding(.vertical, 5)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(active ? FachuanColor.muted : Color.clear)
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .disabled(item.disabled)
        .opacity(item.disabled ? 0.45 : 1)
        .onHover { hovering in
            if hovering && !item.disabled && !active { onHover(index) }
        }
    }
}

#Preview("Slash menu") {
    SlashMenuView(
        items: [
            SlashItem(kind: "command", id: "compact", label: "压缩上下文", description: "总结当前会话历史，释放上下文空间"),
            SlashItem(kind: "command", id: "manage-skills", label: "管理技能", description: "查看、新建、编辑与提审技能"),
            SlashItem(kind: "skill", id: "contract-review", label: "contract-review", title: "合同审查", description: "逐条审查合同条款并给出风险提示", badge: "我的"),
        ],
        selectedIndex: 0,
        onHover: { _ in },
        onPick: { _ in }
    )
    .padding()
    .frame(width: 380)
    .background(FachuanColor.background)
}
