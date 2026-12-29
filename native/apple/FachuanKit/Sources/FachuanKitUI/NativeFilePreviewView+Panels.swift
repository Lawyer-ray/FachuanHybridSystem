// NativeFilePreviewView 状态栏、PDF 翻页缩放栏、文本层/OCR 与可抽取文档面板。
import Foundation
import SwiftUI
import FachuanKit

extension NativeFilePreviewView {
    var effectiveSearchQuery: String? {
        let user = userSearchQuery.trimmingCharacters(in: .whitespacesAndNewlines)
        return user.isEmpty ? searchQuery : user
    }

    var searchSeed: String {
        String(
            effectiveSearchQuery?
                .trimmingCharacters(in: .whitespacesAndNewlines)
                .split(whereSeparator: { $0.isWhitespace })
                .prefix(8)
                .joined(separator: " ")
                .prefix(48) ?? ""
        )
    }

    var cleanedSearchSeed: String {
        let normalized = effectiveSearchQuery?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let raw = normalized.isEmpty ? (activeAnchor?.excerptText ?? "") : normalized
        return PDFSearchSeed.cleaned(raw)
    }

    var pdfInteractiveSearchBar: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "magnifyingglass")
                .font(FachuanType.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
                .accessibilityHidden(true)
            TextField(
                pdfLayer?.usesVisionTextLayer == true ? "在扫描件中检索文字…" : "在 PDF 中检索关键词…",
                text: $userSearchQuery
            )
            .textFieldStyle(.plain)
            .font(FachuanType.micro)
            .onSubmit {
                if pdfLayer?.usesVisionTextLayer == true {
                    visionModel.nextMatch()
                } else if matchCount > 0 {
                    activeMatchIndex = PDFFindMatchNavigator.nextIndex(from: activeMatchIndex, count: matchCount)
                }
            }
            if !userSearchQuery.isEmpty {
                Button {
                    userSearchQuery = ""
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
                .buttonStyle(.plain)
                .accessibilityLabel("清空 PDF 检索")
            }
        }
        .padding(.horizontal, FachuanSpacing.xs)
        .padding(.vertical, 4)
        .background(FachuanColor.muted.opacity(0.45), in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.ctl).stroke(FachuanColor.border.opacity(0.6), lineWidth: 0.75))
    }

    var zoomRange: PDFZoomRange { .preview }

    var pdfSearchStatusBar: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Image(systemName: "magnifyingglass")
                .font(FachuanType.micro)
                .accessibilityHidden(true)
            if isSearching {
                ProgressView()
                    .controlSize(.mini)
                Text(matchCount > 0 ? "正在查找… \(activeMatchIndex + 1)/\(matchCount)" : "正在查找…")
                    .font(FachuanType.micro)
                    .monospacedDigit()
            } else if matchCount > 0 {
                Text("节选命中 \(activeMatchIndex + 1)/\(matchCount)")
                    .font(FachuanType.micro)
                    .monospacedDigit()
            } else {
                Text("未找到节选关键词")
                    .font(FachuanType.micro)
            }
            Spacer(minLength: 0)
            if matchCount > 0 {
                Button("上一处") {
                    activeMatchIndex = PDFFindMatchNavigator.previousIndex(from: activeMatchIndex, count: matchCount)
                }
                .buttonStyle(.borderless)
                Button("下一处") {
                    activeMatchIndex = PDFFindMatchNavigator.nextIndex(from: activeMatchIndex, count: matchCount)
                }
                .buttonStyle(.borderless)
            }
        }
        .font(FachuanType.micro)
        .foregroundStyle(FachuanColor.mutedForeground)
    }

    var pdfPageZoomBar: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Button { send(.previousPage) } label: {
                Image(systemName: "chevron.left")
                    .accessibilityHidden(true)
            }
            .buttonStyle(.borderless)
            .disabled(currentPageIndex <= 0)
            .accessibilityLabel("上一页")
            .pdfPreviewHelp("上一页")

            Button { showingGoToPage = true } label: {
                Text("第 \(currentPageIndex + 1) / \(pageCount) 页")
                    .font(FachuanType.micro)
                    .monospacedDigit()
            }
            .buttonStyle(.borderless)
            .accessibilityLabel("第 \(currentPageIndex + 1) 页，共 \(pageCount) 页，点击跳页")
            .pdfPreviewHelp("点击跳页")

            Button { send(.nextPage) } label: {
                Image(systemName: "chevron.right")
                    .accessibilityHidden(true)
            }
            .buttonStyle(.borderless)
            .disabled(currentPageIndex >= pageCount - 1)
            .accessibilityLabel("下一页")
            .pdfPreviewHelp("下一页")

            Spacer(minLength: 0)

            Button { send(.zoomOut) } label: {
                Image(systemName: "minus.magnifyingglass")
                    .accessibilityHidden(true)
            }
            .buttonStyle(.borderless)
            .disabled(!zoomRange.canStepOut(from: zoomScale))
            .accessibilityLabel("缩小")
            .pdfPreviewHelp("缩小")

            Text(zoomRange.percentText(for: zoomScale))
                .font(FachuanType.micro)
                .monospacedDigit()
                .frame(minWidth: 34, alignment: .center)

            Button { send(.zoomIn) } label: {
                Image(systemName: "plus.magnifyingglass")
                    .accessibilityHidden(true)
            }
            .buttonStyle(.borderless)
            .disabled(!zoomRange.canStepIn(from: zoomScale))
            .accessibilityLabel("放大")
            .pdfPreviewHelp("放大")

            Button("适合宽度") { send(.fitWidth) }
                .buttonStyle(.borderless)
                .accessibilityLabel("适合宽度")
                .pdfPreviewHelp("适合宽度")

            Button("100%") { send(.actualSize) }
                .buttonStyle(.borderless)
                .accessibilityLabel("实际大小")
                .pdfPreviewHelp("实际大小")
        }
        .font(FachuanType.micro)
        .foregroundStyle(FachuanColor.mutedForeground)
        .padding(.horizontal, FachuanSpacing.xs)
    }

    var extractedMatchCount: Int {
        guard let extractedText else { return 0 }
        return DocumentTextExtractor.matchRanges(of: searchSeed, in: extractedText).count
    }

    var highlightedExtractedText: AttributedString {
        guard let extractedText else { return AttributedString() }
        var attributed = AttributedString(extractedText)
        for range in DocumentTextExtractor.matchRanges(of: searchSeed, in: extractedText) {
            guard let lower = AttributedString.Index(range.lowerBound, within: attributed),
                  let upper = AttributedString.Index(range.upperBound, within: attributed) else { continue }
            attributed[lower..<upper].backgroundColor = FachuanColor.statusYellowBg
        }
        return attributed
    }

    func noticeBanner(_ message: String, systemImage: String) -> some View {
        Label(message, systemImage: systemImage)
            .font(FachuanType.small)
            .foregroundStyle(FachuanColor.statusYellowFg)
            .padding(FachuanSpacing.sm)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.statusYellowBg, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
    }

    @ViewBuilder
    var pdfLayerNotice: some View {
        if let pdfLayer {
            switch pdfLayer {
            case .none:
                noticeBanner("该 PDF 无文本层（扫描件），无法按文本检索。", systemImage: "text.viewfinder")
            case .locked:
                noticeBanner("该 PDF 已加密，无法检索或识别文字。", systemImage: "lock")
            case .unreadable:
                noticeBanner("该 PDF 无法打开（可能已损坏）。", systemImage: "exclamationmark.triangle")
            case .present:
                EmptyView()
            }
        }
    }

    @ViewBuilder
    var pdfOCRPanel: some View {
        if pdfLayer == PDFTextLayerStatus.none {
            if let ocrText {
                VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                    HStack(spacing: FachuanSpacing.xs) {
                        Text("OCR 结果（仅供参考，不作为引用依据）")
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.mutedForeground)
                        Spacer(minLength: 0)
                        Button("清除") {
                            self.ocrText = nil
                            ocrFailure = nil
                        }
                        .buttonStyle(.borderless)
                    }
                    ScrollView {
                        Text(ocrText)
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.foreground)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(FachuanSpacing.sm)
                    }
                    .frame(maxHeight: 180)
                    .background(FachuanColor.background, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
                }
            } else if isRecognizing {
                HStack(spacing: FachuanSpacing.xs) {
                    ProgressView().controlSize(.mini)
                    Text("正在本机识别第 1 页文字…")
                        .font(FachuanType.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                    Spacer(minLength: 0)
                    Button("取消") { cancelOCR() }
                        .buttonStyle(.borderless)
                }
            } else {
                HStack(spacing: FachuanSpacing.xs) {
                    Button {
                        startOCR()
                    } label: {
                        Label("识别第 1 页文字（本地）", systemImage: "text.viewfinder")
                    }
                    .buttonStyle(.bordered)
                    .controlSize(.mini)
                    if let ocrFailure {
                        Text(ocrFailure)
                            .font(FachuanType.micro)
                            .foregroundStyle(FachuanColor.statusYellowFg)
                    }
                }
            }
        }
    }

    @ViewBuilder
    var extractablePreview: some View {
        if extractedText != nil {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                HStack(spacing: FachuanSpacing.xs) {
                    Text(showTextMode ? "文本预览（仅供检索，版式以版式预览为准）" : file.filename)
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Picker("预览方式", selection: $showTextMode) {
                        Text("文本").tag(true)
                        Text("版式").tag(false)
                    }
                    .pickerStyle(.segmented)
                    .labelsHidden()
                    .controlSize(.mini)
                    .frame(width: 110)
                }
                if showTextMode {
                    if extractedMatchCount > 0 {
                        Text("节选命中 \(extractedMatchCount) 处")
                            .font(FachuanType.micro)
                            .monospacedDigit()
                            .foregroundStyle(FachuanColor.mutedForeground)
                    }
                    ScrollView {
                        Text(highlightedExtractedText)
                            .font(FachuanType.small)
                            .foregroundStyle(FachuanColor.foreground)
                            .textSelection(.enabled)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(FachuanSpacing.sm)
                    }
                    .frame(minHeight: 240, maxHeight: .infinity)
                    .background(FachuanColor.background, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                    .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
                } else if let tempURL {
                    quickLookPreview(url: tempURL)
                } else {
                    ProgressView("正在准备版式预览…")
                        .frame(maxWidth: .infinity, minHeight: 160)
                }
            }
        } else if let extractFailure {
            noticeBanner("文本抽取失败：\(extractFailure)；已回落到版式预览。", systemImage: "exclamationmark.triangle")
            if let tempURL {
                quickLookPreview(url: tempURL)
            } else {
                ProgressView("正在准备原生预览…")
                    .frame(maxWidth: .infinity, minHeight: 160)
            }
        } else {
            ProgressView("正在抽取文档文本…")
                .frame(maxWidth: .infinity, minHeight: 160)
        }
    }

    @ViewBuilder
    func quickLookPreview(url tempURL: URL) -> some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            #if os(macOS)
            if showsFileActionBar {
                HStack {
                    Text(file.filename)
                        .font(FachuanType.meta)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .lineLimit(1)
                    Spacer(minLength: 0)
                    Button("保存副本…") { saveCopy() }
                        .buttonStyle(.bordered)
                        .controlSize(.mini)
                }
            }
            NativeQuickLookView(
                url: tempURL,
                onRetire: { url in PreviewTempDirectory.remove(containing: url) }
            )
            .id(file.loadID)   // 换文件必须重建宿主：QLPreviewView.close() 之后不可复用
            .frame(minHeight: 320, maxHeight: .infinity)
            .clipShape(RoundedRectangle(cornerRadius: FachuanRadius.card))
            .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
            #else
            NativeQuickLookView(url: tempURL)
                .frame(minHeight: 320, maxHeight: .infinity)
            #endif
        }
    }
}
