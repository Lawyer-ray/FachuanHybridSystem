// `@` 引用候选浮层：按种类（案件 → 合同 → 文书 → 文件夹）分组，上下键 + Enter 选择。
//
// 排序/过滤/分组是纯函数（`MentionMenuModel`）：ComposerView 的高亮下标与这里的分组
// `index` 同源——都指「重排后的扁平清单」的下标，两处各算一套就会点错行。
import SwiftUI
import FachuanKit

/// 分组里的一条候选（`index` 是扁平清单下标）。
public struct MentionMenuEntry: Identifiable, Equatable, Sendable {
    public let index: Int
    public let candidate: MentionCandidate

    public var id: Int { index }

    public init(index: Int, candidate: MentionCandidate) {
        self.index = index
        self.candidate = candidate
    }
}

/// 引用候选的一种分组。
public struct MentionGroup: Identifiable, Equatable, Sendable {
    public let kind: String
    public let title: String
    public let entries: [MentionMenuEntry]

    public var id: String { kind }

    public init(kind: String, title: String, entries: [MentionMenuEntry]) {
        self.kind = kind
        self.title = title
        self.entries = entries
    }
}

/// 候选的排序 / 过滤 / 分组（纯函数，无 UI 依赖）。
public enum MentionMenuModel {
    /// 分组固定次序：案件 → 合同 → 文书 → 文件夹（对齐 Web `MentionMenu`）。
    private static let kindOrder = ["case", "contract", "document", "folder"]
    private static let kindTitles: [String: String] = [
        "case": "案件",
        "contract": "合同",
        "document": "文书",
        "folder": "文件夹",
    ]

    public static func kindTitle(_ kind: String) -> String {
        kindTitles[kind] ?? kind
    }

    public static func kindIcon(_ kind: String) -> String {
        switch kind {
        case "case": return "scalemass"
        case "contract": return "doc.text"
        case "document": return "scroll"
        case "folder": return "folder"
        default: return "doc.text"
        }
    }

    /// 按 kind 固定次序重排；同 kind 保持传入次序（稳定），未知 kind 排在最后。
    public static func ordered(_ items: [MentionCandidate]) -> [MentionCandidate] {
        items.enumerated()
            .sorted { lhs, rhs in
                let leftRank = rank(lhs.element.kind)
                let rightRank = rank(rhs.element.kind)
                return leftRank == rightRank ? lhs.offset < rhs.offset : leftRank < rightRank
            }
            .map(\.element)
    }

    /// 按 label / sublabel / subpath 子串过滤（大小写不敏感）；空 query 返回全部（仍分组排序）。
    public static func filter(_ items: [MentionCandidate], query: String) -> [MentionCandidate] {
        let keyword = query.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !keyword.isEmpty else { return ordered(items) }
        let matched = items.filter { item in
            item.label.lowercased().contains(keyword)
                || (item.sublabel?.lowercased().contains(keyword) ?? false)
                || (item.subpath?.lowercased().contains(keyword) ?? false)
        }
        return ordered(matched)
    }

    /// 把**已重排**的扁平清单切成组；`entries[].index` 就是该候选在扁平清单里的下标。
    public static func groups(_ flat: [MentionCandidate]) -> [MentionGroup] {
        var result: [MentionGroup] = []
        for (index, candidate) in flat.enumerated() {
            let entry = MentionMenuEntry(index: index, candidate: candidate)
            if let position = result.firstIndex(where: { $0.kind == candidate.kind }) {
                let existing = result[position]
                result[position] = MentionGroup(
                    kind: existing.kind,
                    title: existing.title,
                    entries: existing.entries + [entry]
                )
            } else {
                result.append(MentionGroup(
                    kind: candidate.kind,
                    title: kindTitle(candidate.kind),
                    entries: [entry]
                ))
            }
        }
        return result
    }

    private static func rank(_ kind: String) -> Int {
        kindOrder.firstIndex(of: kind) ?? kindOrder.count
    }
}

public struct MentionMenuView: View {
    /// 已按 `MentionMenuModel.filter` 排过序的候选清单。
    public let items: [MentionCandidate]
    public let selectedIndex: Int
    public let onHover: (Int) -> Void
    public let onPick: (Int) -> Void

    public init(
        items: [MentionCandidate],
        selectedIndex: Int,
        onHover: @escaping (Int) -> Void,
        onPick: @escaping (Int) -> Void
    ) {
        self.items = items
        self.selectedIndex = selectedIndex
        self.onHover = onHover
        self.onPick = onPick
    }

    public var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if items.isEmpty {
                    Text("没有匹配的引用对象 · 打两个字搜案件/合同（文书与文件夹来自当前案件/合同绑定的目录）")
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.md)
                        .padding(.vertical, FachuanSpacing.sm)
                } else {
                    ForEach(MentionMenuModel.groups(items)) { group in
                        Text(group.title)
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .padding(.horizontal, FachuanSpacing.md)
                            .padding(.top, 4)
                            .padding(.bottom, 2)
                        ForEach(group.entries) { entry in
                            row(entry)
                        }
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .frame(maxHeight: 240)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border, lineWidth: 1)
        )
        .shadow(color: Color.black.opacity(0.08), radius: 6, x: 0, y: 2)
        .accessibilityLabel("引用候选")
    }

    private func row(_ entry: MentionMenuEntry) -> some View {
        let active = entry.index == selectedIndex
        return Button {
            onPick(entry.index)
        } label: {
            HStack(alignment: .top, spacing: FachuanSpacing.sm) {
                Image(systemName: MentionMenuModel.kindIcon(entry.candidate.kind))
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .frame(width: 16, height: 16)
                VStack(alignment: .leading, spacing: 1) {
                    Text(candidateTitle(entry.candidate))
                        .font(FachuanType.small)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineLimit(1)
                    if let sublabel = entry.candidate.sublabel, !sublabel.isEmpty {
                        Text(sublabel)
                            .font(FachuanType.meta)
                            .foregroundStyle(FachuanColor.mutedForeground)
                            .lineLimit(1)
                    }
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
        .onHover { hovering in
            if hovering && !active { onHover(entry.index) }
        }
    }

    /// 目录候选补一个 `/` 尾巴，和 `@目录` 的读法一致（对齐 Web `MentionChip`）。
    private func candidateTitle(_ candidate: MentionCandidate) -> String {
        candidate.kind == "folder" ? "\(candidate.label)/" : candidate.label
    }
}

#Preview("Mention menu") {
    MentionMenuView(
        items: [
            MentionCandidate(kind: "case", refId: 1, label: "示例买卖合同纠纷", sublabel: "示例客户", ownerKind: "case", ownerId: 1),
            MentionCandidate(kind: "contract", refId: 2, label: "示例采购合同", sublabel: "示例项目", ownerKind: "contract", ownerId: 2),
            MentionCandidate(kind: "document", label: "示例证据清单.docx", sublabel: "证据材料/示例证据清单.docx", subpath: "证据材料/示例证据清单.docx", ownerKind: "contract", ownerId: 2),
            MentionCandidate(kind: "folder", label: "证据材料", sublabel: "证据材料", subpath: "证据材料", ownerKind: "contract", ownerId: 2),
        ],
        selectedIndex: 1,
        onHover: { _ in },
        onPick: { _ in }
    )
    .padding()
    .frame(width: 380)
    .background(FachuanColor.background)
}
