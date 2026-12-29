// 来源卡片：角标 `[Kn]` 点开后的「来源」弹窗（种类 / 来源名 / 定位 / 原文 + 关键词高亮）。
//
// 措辞（「第 N 段（按解析分段）」vs「第 N 页」）全部走 `CitationView`，这里不自己拼页号文案。
import SwiftUI
import FachuanKit

public struct CitationPopover: View {
    public let citation: Citation
    @Environment(\.attachmentDownloadHandler) private var attachmentDownloadHandler

    public init(citation: Citation) {
        self.citation = citation
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            HStack(spacing: FachuanSpacing.xs) {
                Text("K\(citation.citeNo)")
                    .fachuanFont(.micro, weight: .medium)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .monospacedDigit()
                    .padding(.horizontal, 5)
                    .padding(.vertical, 1)
                    .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.tag))
                Text(CitationView.kindLabel(kind: citation.kind))
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.statusBlueFg)
                    .padding(.horizontal, FachuanSpacing.xs)
                    .padding(.vertical, 1)
                    .background(FachuanColor.statusBlueBg, in: Capsule())
                Text(CitationView.locationNote(page: citation.page, clause: citation.clause, kind: citation.kind))
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Spacer(minLength: 0)
            }

            Text(citation.name)
                .fachuanFont(.lead)
                .foregroundStyle(FachuanColor.foreground)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)

            Rectangle()
                .fill(FachuanColor.border.opacity(0.7))
                .frame(height: 1)

            if let text = citation.text?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty {
                ScrollView {
                    Text(highlighted(text))
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.foreground)
                        .lineSpacing(4)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .frame(maxHeight: 220)
            } else {
                Text("原文未随本轮保存")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
            }

            if let attId = citation.attachmentId, !attId.isEmpty, let handler = attachmentDownloadHandler {
                HStack {
                    Button {
                        handler.handle(SentAttachmentRef(attachmentId: attId, name: citation.name))
                    } label: {
                        Label("预览 / 下载原件", systemImage: "paperclip")
                            .fachuanFont(.micro, weight: .medium)
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.small)
                    Spacer(minLength: 0)
                }
            }
        }
        .padding(FachuanSpacing.md)
        .frame(width: 320, alignment: .leading)
        .background(FachuanColor.card)
    }

    /// 原文按命中关键词涂黄底（关键词由后端检索词给出；缺失时整段不高亮）。
    private func highlighted(_ text: String) -> AttributedString {
        let ranges = CitationView.highlightNSRanges(text, keywords: citation.keywords ?? [])
        guard !ranges.isEmpty else { return AttributedString(text) }
        let ns = text as NSString
        var result = AttributedString()
        var cursor = 0
        for range in ranges {
            guard range.location >= cursor, range.location + range.length <= ns.length else { continue }
            if range.location > cursor {
                result += AttributedString(
                    ns.substring(with: NSRange(location: cursor, length: range.location - cursor))
                )
            }
            var hit = AttributedString(ns.substring(with: range))
            hit.backgroundColor = FachuanColor.statusYellowBg
            hit.foregroundColor = FachuanColor.statusYellowFg
            result += hit
            cursor = range.location + range.length
        }
        if cursor < ns.length {
            result += AttributedString(ns.substring(from: cursor))
        }
        return result
    }
}

#Preview("Citation popover") {
    VStack(spacing: FachuanSpacing.md) {
        ForEach(sampleCitations(), id: \.citeNo) { citation in
            CitationPopover(citation: citation)
        }
    }
    .padding()
    .background(FachuanColor.background)
}

private func sampleCitations() -> [Citation] {
    let json = #"[{"citeNo":1,"kind":"contract","refId":1,"name":"示例采购合同.pdf","page":12,"text":"第十二条 乙方逾期交付的，每日按合同总额的千分之三向甲方支付违约金。","keywords":["违约金","逾期交付"]},{"citeNo":2,"kind":"contract","refId":2,"name":"示例采购合同.pdf"}]"#
    return (try? JSONDecoder().decode([Citation].self, from: Data(json.utf8))) ?? []
}
