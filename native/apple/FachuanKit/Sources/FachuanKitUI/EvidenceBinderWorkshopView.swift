import CoreGraphics
import Foundation
import SwiftUI
import UniformTypeIdentifiers
import FachuanKit
#if os(macOS)
import AppKit
import PDFKit
#endif

// MARK: - 合成入口（强制注入 PdfTextRepair，目录/页码 CMap 不留康熙部首）

public enum EvidenceBinderComposer {
    public static func compose(
        evidence: [BinderEvidenceItem],
        config: BinderConfig = BinderConfig(),
        fileNameProvider: BinderFileNameProvider? = nil
    ) throws -> BinderComposeResult {
        try EvidenceBinderEngine.compose(
            evidence: evidence, config: config, fileNameProvider: fileNameProvider,
            textRepair: { data in PdfTextRepair.repair(data) }
        )
    }
}

// MARK: - 证据册合成与场控打印工作台

public struct EvidenceBinderWorkshopView: View {
    public let onExport: @MainActor (BinderComposeResult) -> Void
    public let onPrint: @MainActor (Data) -> Void
    public let onClose: (() -> Void)?

    @State private var items: [BinderEvidenceItem]
    @State private var config: BinderConfig
    @State private var composed: BinderComposeResult?
    @State private var statusMessage: String?
    @State private var draggingID: UUID?
    @Environment(\.dismiss) private var dismiss

    public init(
        initialEvidence: [BinderEvidenceItem],
        config: BinderConfig = BinderConfig(),
        onExport: @escaping @MainActor (BinderComposeResult) -> Void,
        onPrint: @escaping @MainActor (Data) -> Void,
        onClose: (() -> Void)? = nil
    ) {
        self.onExport = onExport
        self.onPrint = onPrint
        self.onClose = onClose
        _items = State(initialValue: initialEvidence)
        _config = State(initialValue: config)
    }

    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.lg) {
            header
            evidenceList
            configSection
            resultSection
            footer
        }
        .padding(FachuanSpacing.lg)
        .background(FachuanColor.background)
        .frame(minWidth: 660, minHeight: 560)
        .accessibilityIdentifier("evidence.binder.workshop")
        .onChange(of: config) { _, _ in composed = nil }
    }

    // MARK: Derived

    private var targetMegabytes: Int { max(1, config.targetMaxBytes / (1024 * 1024)) }

    private var targetMegabytesBinding: Binding<Int> {
        Binding(
            get: { targetMegabytes },
            set: { config.targetMaxBytes = min(49, max(1, $0)) * 1024 * 1024 }
        )
    }

    // MARK: Sections

    private var header: some View {
        HStack(alignment: .top, spacing: FachuanSpacing.sm) {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text("证据册合成与场控打印").fachuanFont(.title).foregroundStyle(FachuanColor.foreground)
                Text("拖拽调整证据顺序；双面打印强制每份证据从正面（奇数物理页）起印；目录与页码在落盘前执行中文字形修复。")
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .fixedSize(horizontal: false, vertical: true)
            }
            Spacer(minLength: 0)
            Button("添加证据") { addEvidence() }
                .buttonStyle(.bordered)
                .controlSize(.small)
            Button("关闭") { close() }
                .buttonStyle(.bordered)
                .controlSize(.small)
        }
    }

    private var evidenceList: some View {
        ScrollView {
            LazyVStack(spacing: FachuanSpacing.sm) {
                if items.isEmpty {
                    Text("尚未添加证据。点击「添加证据」开始编排。")
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.mutedForeground)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(FachuanSpacing.md)
                        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
                }
                ForEach($items) { $item in
                    evidenceRow(item: $item)
                }
            }
        }
        .frame(minHeight: 180)
    }

    private func evidenceRow(item: Binding<BinderEvidenceItem>) -> some View {
        let current = item.wrappedValue
        let index = items.firstIndex(where: { $0.id == current.id }) ?? 0
        return VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
            HStack(spacing: FachuanSpacing.sm) {
                Image(systemName: "line.3.horizontal")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.mutedForeground)
                    .accessibilityHidden(true)
                Text("证据 \(String(format: "%02d", index + 1))")
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Text("\(current.pages.count) 页")
                    .fachuanFont(.micro)
                    .foregroundStyle(FachuanColor.mutedForeground)
                Spacer(minLength: 0)
                Button {
                    items.removeAll { $0.id == current.id }
                    composed = nil
                } label: {
                    Image(systemName: "trash")
                        .fachuanFont(.small)
                        .foregroundStyle(FachuanColor.destructive)
                        .accessibilityHidden(true)
                }
                .buttonStyle(.borderless)
                .accessibilityLabel("移除证据 \(String(format: "%02d", index + 1))")
            }
            TextField("证据名称", text: item.title)
                .textFieldStyle(.roundedBorder)
                .fachuanFont(.body)
            TextField("证明目的", text: item.purpose)
                .textFieldStyle(.roundedBorder)
                .fachuanFont(.small)
            HStack(spacing: FachuanSpacing.sm) {
                TextField("证据来源", text: item.source)
                    .textFieldStyle(.roundedBorder)
                    .fachuanFont(.small)
                Toggle("原件（未勾选为复印件）", isOn: item.isOriginal)
                    .fachuanFont(.small)
                    .fixedSize()
            }
        }
        .padding(FachuanSpacing.md)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(
            RoundedRectangle(cornerRadius: FachuanRadius.card)
                .strokeBorder(draggingID == current.id ? FachuanColor.borderStrong : FachuanColor.border, lineWidth: draggingID == current.id ? 1.5 : 1)
        )
        .onDrag {
            draggingID = current.id
            return NSItemProvider(object: current.id.uuidString as NSString)
        }
        .onDrop(
            of: [UTType.text],
            delegate: BinderEvidenceDropDelegate(item: current, items: $items, draggingID: $draggingID, onChange: { composed = nil })
        )
    }

    private var configSection: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            Toggle("双面打印：每份证据强制从奇数页（正面）起印，自动补空白背面", isOn: $config.enforceOddPageStartForDuplex)
                .fachuanFont(.small)
            Toggle("每页右上角烙印半透白底等宽页码（证据 03 · 第 015 / 218 页）", isOn: $config.stampPageNumbers)
                .fachuanFont(.small)
            Toggle("空白背面打印极浅提示「此页背面空白 · 下接证据 04」", isOn: $config.insertBlankBackLabel)
                .fachuanFont(.small)
            Stepper(value: targetMegabytesBinding, in: 1...49) {
                Text("单卷体积上限：\(targetMegabytes) MB（法院网上立案建议 ≤ 48 MB）")
                    .fachuanFont(.small)
                    .foregroundStyle(FachuanColor.foreground)
            }
        }
        .padding(FachuanSpacing.md)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).strokeBorder(FachuanColor.border, lineWidth: 1))
    }

    @ViewBuilder
    private var resultSection: some View {
        if let composed {
            VStack(alignment: .leading, spacing: FachuanSpacing.xs) {
                Text("合成结果")
                    .fachuanFont(.lead)
                    .foregroundStyle(FachuanColor.foreground)
                Text("物理页 \(composed.pagePlan.totalPhysicalPages) · 插入空白背面 \(composed.pagePlan.insertedBlankBackCount) 页 · 合并体积 \(formattedBytes(composed.mergedData.count))")
                    .fachuanFont(.meta)
                    .foregroundStyle(FachuanColor.mutedForeground)
                ForEach(Array(composed.pagePlan.evidenceSpans.enumerated()), id: \.offset) { _, span in
                    Text(spanSummary(span))
                        .fachuanFont(.meta)
                        .foregroundStyle(FachuanColor.foreground)
                }
                ForEach(Array(composed.splitVolumes.enumerated()), id: \.offset) { _, volume in
                    Text("\(volume.fileName)（\(formattedBytes(volume.data.count))）")
                        .fachuanFont(.micro)
                        .foregroundStyle(FachuanColor.mutedForeground)
                }
            }
            .padding(FachuanSpacing.md)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(FachuanColor.muted, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        }
        if let statusMessage {
            Text(statusMessage)
                .fachuanFont(.small)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
    }

    private var footer: some View {
        HStack(spacing: FachuanSpacing.sm) {
            Button("合成预览") { _ = composeNow() }
                .buttonStyle(.bordered)
                .controlSize(.small)
            Button("导出分卷…") {
                if let result = ensureComposed() { onExport(result) }
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.small)
            .disabled(items.isEmpty)
            Button("打印…") {
                if let result = ensureComposed() { onPrint(result.mergedData) }
            }
            .buttonStyle(.bordered)
            .controlSize(.small)
            .disabled(items.isEmpty)
            Spacer(minLength: 0)
            Text("纯本机合成，不上传云端")
                .fachuanFont(.micro)
                .foregroundStyle(FachuanColor.mutedForeground)
        }
    }

    // MARK: Actions

    private func addEvidence() {
        let imported = EvidenceBinderFileImporter.pickEvidenceItems()
        if !imported.isEmpty {
            items.append(contentsOf: imported)
            composed = nil
            statusMessage = "已导入 \(imported.count) 份证据材料"
        }
    }

    private func addBlankPlaceholder() {
        items.append(BinderEvidenceItem(title: "空白分隔证据 \(items.count + 1)", pages: [.blank]))
        composed = nil
    }

    private func ensureComposed() -> BinderComposeResult? {
        if let composed { return composed }
        return composeNow()
    }

    @discardableResult
    private func composeNow() -> BinderComposeResult? {
        do {
            let result = try EvidenceBinderComposer.compose(evidence: items, config: config)
            composed = result
            statusMessage = "已合成 \(result.pagePlan.totalPhysicalPages) 页，分 \(result.splitVolumes.count) 卷"
            return result
        } catch {
            composed = nil
            statusMessage = "合成失败：\(error.localizedDescription)"
            return nil
        }
    }

    private func close() {
        if let onClose { onClose() } else { dismiss() }
    }

    private func formattedBytes(_ count: Int) -> String {
        ByteCountFormatter.string(fromByteCount: Int64(count), countStyle: .file)
    }

    private func spanSummary(_ span: BinderLayoutPlan.EvidenceSpan) -> String {
        let number = String(format: "%02d", span.evidenceNumber)
        guard let physical = span.physicalPages else { return "证据 \(number)：无页面" }
        let blank = span.insertedBlankBack ? "（后接空白背面）" : ""
        return "证据 \(number)：逻辑第 \(span.logicalPages?.lowerBound ?? 0)–\(span.logicalPages?.upperBound ?? 0) 页 · 物理第 \(physical.lowerBound)–\(physical.upperBound) 页\(blank)"
    }
}

private struct BinderEvidenceDropDelegate: DropDelegate {
    let item: BinderEvidenceItem
    @Binding var items: [BinderEvidenceItem]
    @Binding var draggingID: UUID?
    let onChange: () -> Void

    func dropUpdated(info: DropInfo) -> DropProposal? { DropProposal(operation: .move) }

    func performDrop(info: DropInfo) -> Bool {
        draggingID = nil
        onChange()
        return true
    }

    func dropEntered(info: DropInfo) {
        guard let draggingID,
            let from = items.firstIndex(where: { $0.id == draggingID }),
            let to = items.firstIndex(where: { $0.id == item.id }),
            from != to
        else { return }
        FachuanMotion.run(reduceMotion: false, animation: .easeInOut(duration: 0.15)) {
            items.move(fromOffsets: IndexSet(integer: from), toOffset: to > from ? to + 1 : to)
        }
    }
}

// MARK: - macOS 场控打印（预设双面长边翻转 PMDuplexing；直接走系统打印面板）

#if os(macOS)
@MainActor
public enum EvidenceBinderPrinter {
    public static func makePrintOperation(for pdfData: Data, duplex: Bool = true) -> NSPrintOperation? {
        guard let document = PDFDocument(data: pdfData) else { return nil }
        let printView = PDFView(frame: NSRect(x: 0, y: 0, width: 595, height: 842))
        printView.document = document
        printView.autoScales = true
        printView.displaysPageBreaks = true
        let info = NSPrintInfo.shared.copy() as? NSPrintInfo ?? NSPrintInfo()
        info.horizontalPagination = .fit
        info.verticalPagination = .automatic
        info.isHorizontallyCentered = true
        info.isVerticallyCentered = false
        if duplex {
            // kPMDuplexNoTumble = 2：双面长边翻转。
            info.printSettings["com_apple_print_PrintSettings_PMDuplexing"] = NSNumber(value: 2)
        }
        let operation = NSPrintOperation(view: printView, printInfo: info)
        operation.showsPrintPanel = true
        operation.showsProgressPanel = true
        return operation
    }

    @discardableResult
    public static func printPDF(_ pdfData: Data, jobTitle: String, duplex: Bool = true) -> Bool {
        guard let operation = makePrintOperation(for: pdfData, duplex: duplex) else { return false }
        operation.jobTitle = jobTitle
        return operation.run()
    }
}
#endif

// MARK: - MAC-18 双屏导演纯值模型
// 放 FachuanKitUI 供 Apps/macOS/CourtroomPresenterController.swift 与 SwiftPM FachuanKitTests 共享；
// 外屏舞台窗只持有 PresenterStageState，不持有任何业务 Store/模型引用。

public struct PresenterScreenDescriptor: Equatable, Sendable {
    public let displayID: UInt32
    public let frame: CGRect
    public let isMain: Bool
    public init(displayID: UInt32, frame: CGRect, isMain: Bool) {
        self.displayID = displayID
        self.frame = frame
        self.isMain = isMain
    }
}

public enum PresenterSlide: Equatable, Sendable {
    case evidence(page: Int, spotlightRect: CGRect?)
    case timeline
    case relations
    case blank
}

public struct PresenterStageState: Equatable, Sendable {
    public var currentSlide: PresenterSlide
    public var evidenceDocumentData: Data?
    public var timelineLines: [String]
    public var relationLines: [String]
    public var standbyTitle: String

    public init(
        currentSlide: PresenterSlide = .blank,
        evidenceDocumentData: Data? = nil,
        timelineLines: [String] = [],
        relationLines: [String] = [],
        standbyTitle: String = "投屏待机确认页"
    ) {
        self.currentSlide = currentSlide
        self.evidenceDocumentData = evidenceDocumentData
        self.timelineLines = timelineLines
        self.relationLines = relationLines
        self.standbyTitle = standbyTitle
    }

    public static let blackout = PresenterStageState()
    public var isBlank: Bool {
        if case .blank = currentSlide { return true }
        return false
    }
}

public enum PresenterScreenMode: Equatable, Sendable {
    case unavailable
    case singleScreenPreview(displayID: UInt32)
    case externalFullScreen(targetDisplayID: UInt32, mainDisplayID: UInt32)
}

public enum PresenterDisconnectAction: Equatable, Sendable {
    case keepStage
    case orderOutAndDestroyStage
}

public enum CourtroomPresenterPlanner {
    public static let spotlightDimOpacity: Double = 0.55
    public static let spotlightZoomScale: CGFloat = 1.8
    public static let minimumSpotlightSide: CGFloat = 0.02

    /// 双屏才启用外屏全屏；单屏降级为主屏窗口化预览；无屏不可用。
    public static func mode(for screens: [PresenterScreenDescriptor]) -> PresenterScreenMode {
        guard !screens.isEmpty else { return .unavailable }
        let main = screens.first(where: \.isMain) ?? screens[0]
        if let target = screens.first(where: { !$0.isMain }) {
            return .externalFullScreen(targetDisplayID: target.displayID, mainDisplayID: main.displayID)
        }
        return .singleScreenPreview(displayID: main.displayID)
    }

    public static func canEnableDualScreen(_ screens: [PresenterScreenDescriptor]) -> Bool {
        if case .externalFullScreen = mode(for: screens) { return true }
        return false
    }

    public static func targetDisplayID(preferred: UInt32?, screens: [PresenterScreenDescriptor]) -> UInt32? {
        switch mode(for: screens) {
        case .unavailable:
            return nil
        case .singleScreenPreview(let displayID):
            return displayID
        case .externalFullScreen(let target, _):
            if let preferred, screens.contains(where: { $0.displayID == preferred && !$0.isMain }) {
                return preferred
            }
            return target
        }
    }

    /// 目标外屏离线 → 同一 RunLoop 立即 orderOut 并销毁舞台窗。
    public static func disconnectAction(activeTargetDisplayID: UInt32?, onlineDisplayIDs: [UInt32]) -> PresenterDisconnectAction {
        guard let activeTargetDisplayID else { return .keepStage }
        return onlineDisplayIDs.contains(activeTargetDisplayID) ? .keepStage : .orderOutAndDestroyStage
    }

    public static func shouldOrderOutStage(activeTargetDisplayID: UInt32?, onlineDisplayIDs: [UInt32], privacyShielded: Bool) -> Bool {
        privacyShielded || disconnectAction(activeTargetDisplayID: activeTargetDisplayID, onlineDisplayIDs: onlineDisplayIDs) == .orderOutAndDestroyStage
    }

    /// 重连显示器后默认停在黑场待机确认页，绝不沿用断线前的证据页。
    public static func stateAfterReconnect() -> PresenterStageState { .blackout }

    public static func initialState(privacyShielded: Bool) -> PresenterStageState { .blackout }

    /// 框选聚光灯矩形 clamp 到页面边界；完全越界或过小返回 nil（不做聚光灯）。
    public static func clampedSpotlightRect(_ rect: CGRect, within pageBounds: CGRect) -> CGRect? {
        guard pageBounds.width > 0, pageBounds.height > 0, !rect.isNull, !rect.isInfinite else { return nil }
        let clipped = rect.standardized.intersection(pageBounds)
        guard !clipped.isNull, !clipped.isEmpty,
            clipped.width >= pageBounds.width * minimumSpotlightSide,
            clipped.height >= pageBounds.height * minimumSpotlightSide
        else { return nil }
        return clipped
    }

    /// 双屏：整块目标外屏 frame；单屏：主屏内向内缩 12% 的窗口化预览框。
    public static func stageFrame(for screen: PresenterScreenDescriptor, screens: [PresenterScreenDescriptor]) -> CGRect {
        if case .externalFullScreen(let target, _) = mode(for: screens), target == screen.displayID {
            return screen.frame
        }
        let inset = screen.frame.insetBy(dx: screen.frame.width * 0.12, dy: screen.frame.height * 0.12)
        return inset.width > 0 && inset.height > 0 ? inset : screen.frame
    }
}
