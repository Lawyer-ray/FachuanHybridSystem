// 行级修订视图：`rewrite_folder_file` 的原文 / 改写差异（+ 绿 / - 红 / 等号灰）。
//
// diff 计算走 `DiffModel.lines`（LCS）；本视图只负责排版，最多显示前 maxLines 行，
// 超出时明确提示还有多少行未显示，不静默截断。
import SwiftUI
import FachuanKit

public struct DiffView: View {
    public let filename: String?
    public let lines: [DiffLine]
    public let maxLines: Int

    public init(original: String, replacement: String, filename: String? = nil, maxLines: Int = 400) {
        self.filename = filename
        self.lines = DiffModel.lines(original: original, replacement: replacement)
        self.maxLines = max(maxLines, 1)
    }

    public init(lines: [DiffLine], filename: String? = nil, maxLines: Int = 400) {
        self.filename = filename
        self.lines = lines
        self.maxLines = max(maxLines, 1)
    }

    private var changed: Bool {
        lines.contains { $0.kind != .equal }
    }

    private var visibleLines: [DiffLine] {
        Array(lines.prefix(maxLines))
    }

    private var hiddenCount: Int {
        max(0, lines.count - maxLines)
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(filename.map { "修订 · \($0)" } ?? "修订内容")
                .font(FachuanType.meta)
                .foregroundStyle(FachuanColor.mutedForeground)
                .lineLimit(1)
                .padding(.horizontal, FachuanSpacing.sm)
                .padding(.vertical, FachuanSpacing.xs)
            Rectangle()
                .fill(FachuanColor.border.opacity(0.7))
                .frame(height: 1)
            if !changed {
                Text("改写内容与原文一致，未检测到改动。")
                    .font(FachuanType.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .padding(FachuanSpacing.sm)
            } else {
                ScrollView([.horizontal, .vertical]) {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(visibleLines.enumerated()), id: \.offset) { _, line in
                            diffRow(line)
                        }
                    }
                }
                .frame(maxHeight: 320)
                if hiddenCount > 0 {
                    Rectangle()
                        .fill(FachuanColor.border.opacity(0.7))
                        .frame(height: 1)
                    Text("另有 \(hiddenCount) 行未显示（仅显示前 \(maxLines) 行）")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .padding(.horizontal, FachuanSpacing.sm)
                        .padding(.vertical, FachuanSpacing.xs)
                }
            }
        }
        .background(FachuanColor.card.opacity(0.6), in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .stroke(FachuanColor.border.opacity(0.7), lineWidth: 1)
        )
    }

    private func diffRow(_ line: DiffLine) -> some View {
        let sign: String
        let foreground: Color
        let background: Color
        switch line.kind {
        case .insert:
            sign = "+"
            foreground = FachuanColor.statusGreenFg
            background = FachuanColor.statusGreenBg
        case .delete:
            sign = "-"
            foreground = FachuanColor.statusRedFg
            background = FachuanColor.statusRedBg
        case .equal:
            sign = " "
            foreground = FachuanColor.mutedForeground
            background = Color.clear
        }
        return HStack(alignment: .top, spacing: FachuanSpacing.xs) {
            Text(sign)
                .font(FachuanType.meta.monospaced())
                .foregroundStyle(foreground)
                .frame(width: 8, alignment: .leading)
            Text(line.text.isEmpty ? " " : line.text)
                .font(FachuanType.meta.monospaced())
                .foregroundStyle(foreground)
                .textSelection(.enabled)
                .fixedSize(horizontal: true, vertical: false)
        }
        .padding(.horizontal, FachuanSpacing.sm)
        .padding(.vertical, 1)
        .background(background)
    }
}

#Preview("Rewrite diff") {
    ScrollView {
        DiffView(
            original: "第一条 甲方应于合同签订后 5 日内支付预付款。\n第二条 乙方逾期交付的，每日按千分之一支付违约金。\n第三条 争议由合同签订地法院管辖。",
            replacement: "第一条 甲方应于合同签订后 5 日内支付预付款。\n第二条 乙方逾期交付的，每日按千分之三支付违约金。\n第三条 争议由合同签订地法院管辖。",
            filename: "示例采购合同.docx"
        )
        .padding()
    }
    .background(FachuanColor.background)
}
