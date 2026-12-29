import PDFKit
import FachuanKit

extension Array where Element == VisionHighlightBox {
    /// 结果按页有序。无命中时返回该页的插入位置，便于乱序收页或替换整页。
    func pageRange(_ page: Int) -> Range<Int> {
        var lower = startIndex
        var upper = endIndex
        while lower < upper {
            let middle = lower + (upper - lower) / 2
            if self[middle].pageIndex < page { lower = middle + 1 } else { upper = middle }
        }
        while upper < endIndex && self[upper].pageIndex == page { upper += 1 }
        return lower..<upper
    }
}

/// 每个 PDFView 只管理自己挂载的批注，保留原稿中的批注（包括作者同名的批注）。
@MainActor
final class PDFVisionAnnotationSync {
    private weak var document: PDFDocument?
    private weak var model: PDFVisionOverlayModel?
    private var revision = -1
    private var active: VisionHighlightBox?
    private struct MountedPage {
        let boxes: [VisionHighlightBox]
        let activeID: String?
        var annotations: [PDFAnnotation] = []

        func remove() {
            for item in annotations { item.page?.removeAnnotation(item) }
        }
    }

    private var mounted: [Int: MountedPage] = [:]

    @discardableResult
    func clear() -> Bool {
        let hadAnnotations = !mounted.isEmpty
        for page in mounted.values { page.remove() }
        mounted.removeAll()
        document = nil
        model = nil
        revision = -1
        active = nil
        return hadAnnotations
    }

    func update(model: PDFVisionOverlayModel?, document: PDFDocument) -> Bool {
        guard let model, !model.isPrivacyShielded, !FachuanFilePreviewAccess.isPrivacyShielded(),
              !model.highlights.isEmpty else { return clear() }
        if self.document !== document || self.model !== model {
            clear()
            self.document = document
            self.model = model
        }
        let current = model.activeHighlight
        guard revision != model.highlightRevision || active?.id != current?.id else { return false }

        var pages = Set<Int>()
        if revision != model.highlightRevision {
            if revision + 1 == model.highlightRevision, let changed = model.changedPage {
                pages.insert(changed)
            } else {
                // 初次挂载、换词或 SwiftUI 合并了多次更新，仅核对新旧命中页。
                pages.formUnion(mounted.keys)
                pages.formUnion(model.highlights.lazy.map(\.pageIndex))
            }
        }
        if active?.id != current?.id {
            if let active { pages.insert(active.pageIndex) }
            if let current { pages.insert(current.pageIndex) }
        }
        active = current
        revision = model.highlightRevision
        var updated = false
        for index in pages where (0..<document.pageCount).contains(index) {
            let boxes = model.highlights(onPage: index)
            let activeID = model.activeHighlightID(onPage: index)
            if let existing = mounted[index], existing.activeID == activeID, existing.boxes == boxes { continue }
            mounted.removeValue(forKey: index)?.remove()
            updated = true
            guard !boxes.isEmpty, let page = document.page(at: index) else { continue }
            let geometry = PDFVisionRecognizer.pageGeometry(for: page)
            var entry = MountedPage(boxes: boxes, activeID: activeID)
            for box in boxes {
                guard let item = PDFVisionAnnotationBuilder.annotation(
                    for: box, pageGeometry: geometry, isActive: box.id == activeID
                ) else { continue }
                page.addAnnotation(item)
                entry.annotations.append(item)
            }
            mounted[index] = entry
        }
        return updated
    }
}
