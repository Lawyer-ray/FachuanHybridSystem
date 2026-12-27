// 案件事实时间轴 / 法律主体关系图原生卡片（MAC-08）：识别 ```fachuan-timeline 与 ```fachuan-relations
// 结构化 JSON，用 SwiftUI Canvas 渲染可缩放时间轴（点节点回调跳 [Kn]）与多层关系拓扑，
// 支持导出矢量 PDF / 高清透明底 PNG（ImageRenderer；双端编译）。
import Foundation
import CoreGraphics
import SwiftUI
import FachuanKit
#if os(macOS)
import AppKit
#elseif os(iOS)
import UIKit
#endif

// MARK: - 值模型
public struct LegalTimelineEvent: Equatable, Sendable, Identifiable {
    public var id: String; public var date: String; public var title: String; public var detail: String?; public var citations: [Int]
    public var primaryCiteNo: Int? { citations.first }
    public init(id: String, date: String, title: String, detail: String? = nil, citations: [Int] = []) {
        self.id = id; self.date = date; self.title = title; self.detail = detail; self.citations = citations
    }
}
public struct LegalTimeline: Equatable, Sendable {
    public enum Orientation: String, Equatable, Sendable { case vertical, horizontal }
    public var title: String?; public var orientation: Orientation; public var events: [LegalTimelineEvent]
    public init(title: String? = nil, orientation: Orientation = .vertical, events: [LegalTimelineEvent]) {
        self.title = title; self.orientation = orientation; self.events = events
    }
}
public struct LegalRelationNode: Equatable, Sendable, Identifiable {
    public var id: String; public var name: String; public var kind: String?; public var level: Int?; public var note: String?
    public init(id: String, name: String, kind: String? = nil, level: Int? = nil, note: String? = nil) {
        self.id = id; self.name = name; self.kind = kind; self.level = level; self.note = note
    }
}
public struct LegalRelationEdge: Equatable, Sendable {
    public var from: String; public var to: String; public var label: String?; public var kind: String?
    public init(from: String, to: String, label: String? = nil, kind: String? = nil) {
        self.from = from; self.to = to; self.label = label; self.kind = kind
    }
}
public struct LegalRelationGraph: Equatable, Sendable {
    public var title: String?; public var nodes: [LegalRelationNode]; public var edges: [LegalRelationEdge]
    public init(title: String? = nil, nodes: [LegalRelationNode], edges: [LegalRelationEdge]) {
        self.title = title; self.nodes = nodes; self.edges = edges
    }
}
public enum LegalDiagramKind: Equatable, Sendable {
    case timeline(LegalTimeline)
    case relations(LegalRelationGraph)
    public var displayTitle: String {
        switch self {
        case .timeline(let timeline): return timeline.title ?? "案件事实时间轴"
        case .relations(let graph): return graph.title ?? "主体关系图"
        }
    }
    var exportBaseName: String {
        switch self {
        case .timeline(let timeline): return timeline.title.map { "\($0)-时间轴" } ?? "案件事实时间轴"
        case .relations(let graph): return graph.title.map { "\($0)-关系图" } ?? "主体关系图"
        }
    }
}
// MARK: - 弹性 JSON 解析（纯值，可单测）
private struct LegalDiagramKey: CodingKey {
    var stringValue: String; var intValue: Int?
    init?(stringValue: String) { self.stringValue = stringValue }
    init?(intValue: Int) { self.stringValue = String(intValue); self.intValue = intValue }
}
private enum LegalDiagramJSON {
    static func string(_ c: KeyedDecodingContainer<LegalDiagramKey>, _ keys: [String]) -> String? {
        for key in keys {
            guard let k = LegalDiagramKey(stringValue: key) else { continue }
            if let v = try? c.decodeIfPresent(String.self, forKey: k) { return v }
            if let v = try? c.decodeIfPresent(Int.self, forKey: k) { return String(v) }
            if let v = try? c.decodeIfPresent(Double.self, forKey: k) { return String(v) }
        }; return nil
    }
    static func int(_ c: KeyedDecodingContainer<LegalDiagramKey>, _ keys: [String]) -> Int? {
        for key in keys {
            guard let k = LegalDiagramKey(stringValue: key) else { continue }
            if let v = try? c.decodeIfPresent(Int.self, forKey: k) { return v }
            if let text = try? c.decodeIfPresent(String.self, forKey: k), let v = Int(text.trimmingCharacters(in: .whitespaces)) { return v }
        }; return nil
    }
    static func list<T: Decodable>(_ c: KeyedDecodingContainer<LegalDiagramKey>, _ keys: [String]) -> [T]? {
        for key in keys {
            guard let k = LegalDiagramKey(stringValue: key) else { continue }
            if let values = try? c.decodeIfPresent([T].self, forKey: k) { return values }
        }; return nil
    }
    static func cites(_ c: KeyedDecodingContainer<LegalDiagramKey>) -> [Int] {
        var values: [Int] = []
        for key in ["citeNo", "cite", "citation", "kn", "cite_no"] {
            guard let k = LegalDiagramKey(stringValue: key) else { continue }
            if let v = try? c.decodeIfPresent(Int.self, forKey: k) { values.append(v) }
            else if let text = try? c.decodeIfPresent(String.self, forKey: k), let n = digits(from: text) { values.append(n) }
        }
        for key in ["cites", "citations", "kn", "ks"] {
            guard let k = LegalDiagramKey(stringValue: key) else { continue }
            if let ints = try? c.decodeIfPresent([Int].self, forKey: k) { values.append(contentsOf: ints) }
            else if let texts = try? c.decodeIfPresent([String].self, forKey: k) { values.append(contentsOf: texts.compactMap(digits(from:))) }
        }; return Array(Set(values.filter { $0 > 0 })).sorted()
    }
    static func digits(from text: String) -> Int? {
        var digits = ""; var started = false
        for character in text { if character.isNumber { digits.append(character); started = true } else if started { break } }
        return Int(digits)
    }
    static func nonEmpty(_ text: String?) -> String? { text.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }.flatMap { $0.isEmpty ? nil : $0 } }
    static func truncate(_ text: String, _ limit: Int) -> String { text.count <= limit ? text : String(text.prefix(max(limit - 1, 1))) + "…" }
}
extension LegalTimelineEvent: Decodable {
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: LegalDiagramKey.self)
        self.init(id: LegalDiagramJSON.string(c, ["id", "key"]) ?? "",
                  date: LegalDiagramJSON.string(c, ["date", "time", "at", "when"]) ?? "",
                  title: LegalDiagramJSON.string(c, ["title", "label", "event", "summary", "name"]) ?? "",
                  detail: LegalDiagramJSON.string(c, ["detail", "description", "note", "content"]),
                  citations: LegalDiagramJSON.cites(c))
    }
}
private struct LegalTimelineDocument: Decodable {
    let title: String?; let orientationRaw: String?; let events: [LegalTimelineEvent]?
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: LegalDiagramKey.self)
        title = LegalDiagramJSON.string(c, ["title", "name"])
        orientationRaw = LegalDiagramJSON.string(c, ["orientation", "direction", "layout"])
        events = LegalDiagramJSON.list(c, ["events", "items", "steps", "nodes"])
    }
}
extension LegalRelationNode: Decodable {
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: LegalDiagramKey.self)
        let rawName = LegalDiagramJSON.string(c, ["name", "label", "title"]) ?? ""
        let rawID = LegalDiagramJSON.string(c, ["id", "key", "code"]) ?? rawName
        self.init(id: rawID, name: rawName, kind: LegalDiagramJSON.string(c, ["kind", "type", "role", "category"]),
                  level: LegalDiagramJSON.int(c, ["level", "depth", "layer", "tier"]),
                  note: LegalDiagramJSON.string(c, ["note", "detail", "description"]))
    }
}
extension LegalRelationEdge: Decodable {
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: LegalDiagramKey.self)
        self.init(from: LegalDiagramJSON.string(c, ["from", "source", "src"]) ?? "",
                  to: LegalDiagramJSON.string(c, ["to", "target", "dst"]) ?? "",
                  label: LegalDiagramJSON.string(c, ["label", "relation", "title", "name"]),
                  kind: LegalDiagramJSON.string(c, ["kind", "type"]))
    }
}
private struct LegalRelationDocument: Decodable {
    let title: String?; let nodes: [LegalRelationNode]?; let edges: [LegalRelationEdge]?
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: LegalDiagramKey.self)
        title = LegalDiagramJSON.string(c, ["title", "name"])
        nodes = LegalDiagramJSON.list(c, ["nodes", "entities", "parties"])
        edges = LegalDiagramJSON.list(c, ["edges", "links", "relations"])
    }
}
public enum LegalDiagramParser {
    /// 解析 ` ```fachuan-timeline `：支持顶层数组或 `{title, orientation, events}`；非法 JSON 返回 nil。
    public static func parseTimeline(_ raw: String) -> LegalTimeline? {
        guard let data = normalizedData(raw) else { return nil }
        let decoder = JSONDecoder()
        if let events = try? decoder.decode([LegalTimelineEvent].self, from: data) { return LegalTimeline(title: nil, orientation: .vertical, events: normalizeEvents(events)) }
        guard let document = try? decoder.decode(LegalTimelineDocument.self, from: data) else { return nil }
        let rawOrientation = (document.orientationRaw ?? "").lowercased()
        let orientation: LegalTimeline.Orientation = rawOrientation.hasPrefix("h") || rawOrientation.contains("横") ? .horizontal : .vertical
        return LegalTimeline(title: LegalDiagramJSON.nonEmpty(document.title), orientation: orientation, events: normalizeEvents(document.events ?? []))
    }
    /// 解析 ` ```fachuan-relations `：丢弃空节点与指向不存在节点/自环的边；非法 JSON 返回 nil。
    public static func parseRelations(_ raw: String) -> LegalRelationGraph? {
        guard let data = normalizedData(raw), let document = try? JSONDecoder().decode(LegalRelationDocument.self, from: data) else { return nil }
        var seen: Set<String> = []; var nodes: [LegalRelationNode] = []
        for rawNode in document.nodes ?? [] {
            let rawID = rawNode.id.trimmingCharacters(in: .whitespacesAndNewlines); let rawName = rawNode.name.trimmingCharacters(in: .whitespacesAndNewlines)
            let id = rawID.isEmpty ? rawName : rawID; let name = rawName.isEmpty ? id : rawName
            guard !id.isEmpty, seen.insert(id).inserted else { continue }
            nodes.append(LegalRelationNode(id: id, name: name, kind: LegalDiagramJSON.nonEmpty(rawNode.kind), level: rawNode.level.map { max(0, $0) }, note: LegalDiagramJSON.nonEmpty(rawNode.note)))
        }
        let ids = Set(nodes.map(\.id)); var edges: [LegalRelationEdge] = []
        for edge in document.edges ?? [] {
            let from = edge.from.trimmingCharacters(in: .whitespacesAndNewlines); let to = edge.to.trimmingCharacters(in: .whitespacesAndNewlines)
            guard from != to, ids.contains(from), ids.contains(to) else { continue }
            edges.append(LegalRelationEdge(from: from, to: to, label: LegalDiagramJSON.nonEmpty(edge.label), kind: LegalDiagramJSON.nonEmpty(edge.kind)))
        }
        return LegalRelationGraph(title: LegalDiagramJSON.nonEmpty(document.title), nodes: nodes, edges: edges)
    }
    private static func normalizedData(_ raw: String) -> Data? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines); return trimmed.isEmpty ? nil : trimmed.data(using: .utf8)
    }
    private static func normalizeEvents(_ events: [LegalTimelineEvent]) -> [LegalTimelineEvent] {
        var result: [LegalTimelineEvent] = []
        for (index, event) in events.enumerated() {
            let date = event.date.trimmingCharacters(in: .whitespacesAndNewlines); let title = event.title.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !(date.isEmpty && title.isEmpty) else { continue }
            let id = event.id.trimmingCharacters(in: .whitespacesAndNewlines)
            result.append(LegalTimelineEvent(id: id.isEmpty ? "event-\(index)" : id, date: date, title: title, detail: LegalDiagramJSON.nonEmpty(event.detail), citations: event.citations))
        }
        return result
    }
}
// MARK: - 纯值布局
struct LegalTimelineLayout {
    struct Item {
        let event: LegalTimelineEvent; let anchor: CGPoint; let datePoint: CGPoint
        let titlePoint: CGPoint; let detailLines: [String]; let hitRect: CGRect
    }
    let items: [Item]; let size: CGSize; let lineStart: CGPoint; let lineEnd: CGPoint
    let orientation: LegalTimeline.Orientation
    init(timeline: LegalTimeline) {
        orientation = timeline.orientation
        var built: [Item] = []; var firstAnchor = CGPoint.zero; var lastAnchor = CGPoint.zero; var cursor: CGFloat = 16
        for (index, event) in timeline.events.enumerated() {
            let lines = Self.wrap(LegalDiagramJSON.nonEmpty(event.detail) ?? "", limit: 44, maxLines: 2)
            if timeline.orientation == .horizontal {
                let left = 16 + CGFloat(index) * 208; let anchor = CGPoint(x: left + 10, y: 30)
                built.append(Item(event: event, anchor: anchor, datePoint: CGPoint(x: left, y: 48), titlePoint: CGPoint(x: left, y: 68), detailLines: lines, hitRect: CGRect(x: left - 6, y: 18, width: 200, height: 150)))
                if index == 0 { firstAnchor = anchor }; lastAnchor = anchor
            } else {
                let top = cursor; let anchor = CGPoint(x: 22, y: top + 16)
                built.append(Item(event: event, anchor: anchor, datePoint: CGPoint(x: 44, y: top), titlePoint: CGPoint(x: 44, y: top + 18), detailLines: lines, hitRect: CGRect(x: 0, y: top - 4, width: 560, height: 58 + CGFloat(lines.count) * 16)))
                if index == 0 { firstAnchor = anchor }; lastAnchor = anchor; cursor += 62 + CGFloat(lines.count) * 16
            }
        }
        items = built; lineStart = firstAnchor; lineEnd = lastAnchor
        size = timeline.orientation == .horizontal
            ? CGSize(width: max(CGFloat(timeline.events.count) * 208 + 24, 320), height: 168)
            : CGSize(width: 560, height: max(cursor + 8, 60))
    }
    func event(at point: CGPoint) -> LegalTimelineEvent? { items.first { $0.hitRect.contains(point) }?.event }
    static func wrap(_ text: String, limit: Int, maxLines: Int) -> [String] {
        guard !text.isEmpty else { return [] }
        var lines: [String] = []; var current = ""; var width = 0
        for character in text {
            let characterWidth = character.unicodeScalars.first.map { isWide($0) ? 2 : 1 } ?? 1
            if width + characterWidth > limit { lines.append(current); current = ""; width = 0; if lines.count == maxLines { break } }
            current.append(character); width += characterWidth
        }
        if lines.count < maxLines, !current.isEmpty { lines.append(current) }
        return lines
    }
    static func isWide(_ scalar: Unicode.Scalar) -> Bool {
        let value = scalar.value
        return (0x1100...0x115F).contains(value) || (0x2E80...0xA4CF).contains(value) || (0xAC00...0xD7A3).contains(value)
            || (0xF900...0xFAFF).contains(value) || (0xFE30...0xFE4F).contains(value) || (0xFF00...0xFF60).contains(value) || (0xFFE0...0xFFE6).contains(value)
    }
}
struct LegalRelationLayout {
    struct Placed { let node: LegalRelationNode; let frame: CGRect }
    static let nodeWidth: CGFloat = 156
    static let nodeHeight: CGFloat = 54
    let placed: [Placed]; let size: CGSize
    init(graph: LegalRelationGraph) {
        let levels = Self.computeLevels(nodes: graph.nodes, edges: graph.edges)
        let grouped = Dictionary(grouping: graph.nodes) { levels[$0.id] ?? 0 }
        let maxLevel = grouped.keys.max() ?? 0; let maxCount = grouped.values.map(\.count).max() ?? 1
        let gapX: CGFloat = 28; let gapY: CGFloat = 66; let padding: CGFloat = 20
        let width = max(CGFloat(maxCount) * (Self.nodeWidth + gapX) - gapX + padding * 2, 320); let height = CGFloat(maxLevel + 1) * (Self.nodeHeight + gapY) - gapY + padding * 2
        var built: [Placed] = []
        for level in 0...maxLevel {
            let row = (grouped[level] ?? []).sorted { $0.id < $1.id }
            let rowWidth = CGFloat(row.count) * (Self.nodeWidth + gapX) - gapX; let startX = (width - rowWidth) / 2
            for (index, node) in row.enumerated() {
                let rect = CGRect(x: startX + CGFloat(index) * (Self.nodeWidth + gapX),
                                  y: padding + CGFloat(level) * (Self.nodeHeight + gapY), width: Self.nodeWidth, height: Self.nodeHeight)
                built.append(Placed(node: node, frame: rect))
            }
        }
        placed = built; size = CGSize(width: width, height: max(height, 120))
    }
    func node(at point: CGPoint) -> String? { placed.first { $0.frame.contains(point) }?.node.id }
    static func computeLevels(nodes: [LegalRelationNode], edges: [LegalRelationEdge]) -> [String: Int] {
        var levels: [String: Int] = [:]
        for node in nodes where node.level != nil { levels[node.id] = max(0, node.level ?? 0) }
        var incoming: [String: Int] = [:]; var outgoing: [String: [String]] = [:]
        for edge in edges { outgoing[edge.from, default: []].append(edge.to); incoming[edge.to, default: 0] += 1 }
        var frontier: [String] = []
        for node in nodes where incoming[node.id, default: 0] == 0 { if levels[node.id] == nil { levels[node.id] = 0 }; frontier.append(node.id) }
        var visited: Set<String> = []
        while !frontier.isEmpty {
            var next: [String] = []
            for id in frontier {
                guard visited.insert(id).inserted else { continue }
                let base = levels[id] ?? 0
                for child in outgoing[id] ?? [] where levels[child] == nil { levels[child] = base + 1; next.append(child) }
            }
            frontier = next
        }
        for node in nodes where levels[node.id] == nil { levels[node.id] = 0 }
        return levels
    }
}
// MARK: - Canvas 渲染
struct LegalTimelineCanvas: View {
    let timeline: LegalTimeline
    let zoomScale: CGFloat
    let onCitationTap: ((Int) -> Void)?
    @Environment(\.fachuanTextScale) private var textScale
    var body: some View {
        let layout = LegalTimelineLayout(timeline: timeline)
        Group {
            if timeline.events.isEmpty {
                Text("暂无可展示的时间轴节点").fachuanFont(.small).foregroundStyle(FachuanColor.mutedForeground).padding(FachuanSpacing.md)
            } else {
                Canvas { context, _ in draw(layout: layout, context: context) }
                    .frame(width: layout.size.width, height: layout.size.height)
                    .scaleEffect(zoomScale, anchor: .topLeading)
                    .frame(width: layout.size.width * zoomScale, height: layout.size.height * zoomScale, alignment: .topLeading)
                    .contentShape(Rectangle())
                    .onTapGesture(count: 1, coordinateSpace: .local) { location in
                        let point = CGPoint(x: location.x / max(zoomScale, 0.01), y: location.y / max(zoomScale, 0.01))
                        if let citeNo = layout.event(at: point)?.primaryCiteNo { onCitationTap?(citeNo) }
                    }
            }
        }
    }
    private func draw(layout: LegalTimelineLayout, context: GraphicsContext) {
        var line = Path(); line.move(to: layout.lineStart); line.addLine(to: layout.lineEnd)
        context.stroke(line, with: .color(FachuanColor.border), style: StrokeStyle(lineWidth: 2, lineCap: .round))
        for item in layout.items {
            let dot = CGRect(x: item.anchor.x - 5, y: item.anchor.y - 5, width: 10, height: 10)
            context.fill(Path(ellipseIn: dot), with: .color(FachuanColor.statusBlue))
            context.stroke(Path(ellipseIn: dot.insetBy(dx: -3, dy: -3)), with: .color(FachuanColor.statusBlueBg), style: StrokeStyle(lineWidth: 2))
            if !item.event.date.isEmpty {
                context.draw(Text(item.event.date).font(FachuanType.font(.micro, textScale: textScale)).foregroundStyle(FachuanColor.mutedForeground),
                             at: item.datePoint, anchor: .topLeading)
            }
            let title = item.event.primaryCiteNo.map { "\(LegalDiagramJSON.truncate(item.event.title, 26)) [K\($0)]" } ?? LegalDiagramJSON.truncate(item.event.title, 30)
            context.draw(Text(title).font(FachuanType.font(.small, weight: .semibold, textScale: textScale)).foregroundStyle(FachuanColor.foreground),
                         at: item.titlePoint, anchor: .topLeading)
            for (index, lineText) in item.detailLines.enumerated() {
                context.draw(Text(lineText).font(FachuanType.font(.meta, textScale: textScale)).foregroundStyle(FachuanColor.mutedForeground),
                             at: CGPoint(x: item.titlePoint.x, y: item.titlePoint.y + 20 + CGFloat(index) * 15), anchor: .topLeading)
            }
        }
    }
}
struct LegalRelationCanvas: View {
    let graph: LegalRelationGraph
    let zoomScale: CGFloat
    let selectedNodeID: String?
    let onNodeTap: ((String) -> Void)?
    @Environment(\.fachuanTextScale) private var textScale
    var body: some View {
        let layout = LegalRelationLayout(graph: graph)
        Group {
            if graph.nodes.isEmpty {
                Text("暂无可展示的主体关系节点").fachuanFont(.small).foregroundStyle(FachuanColor.mutedForeground).padding(FachuanSpacing.md)
            } else {
                Canvas { context, _ in draw(layout: layout, context: context) }
                    .frame(width: layout.size.width, height: layout.size.height)
                    .scaleEffect(zoomScale, anchor: .topLeading)
                    .frame(width: layout.size.width * zoomScale, height: layout.size.height * zoomScale, alignment: .topLeading)
                    .contentShape(Rectangle())
                    .onTapGesture(count: 1, coordinateSpace: .local) { location in
                        let point = CGPoint(x: location.x / max(zoomScale, 0.01), y: location.y / max(zoomScale, 0.01))
                        if let id = layout.node(at: point) { onNodeTap?(id) }
                    }
            }
        }
    }
    private func draw(layout: LegalRelationLayout, context: GraphicsContext) {
        let frames = Dictionary(layout.placed.map { ($0.node.id, $0.frame) }, uniquingKeysWith: { first, _ in first })
        for edge in graph.edges {
            guard let from = frames[edge.from], let to = frames[edge.to] else { continue }
            let start = CGPoint(x: from.midX, y: from.midY); let end = CGPoint(x: to.midX, y: to.midY); let color = Self.edgeColor(edge)
            var path = Path(); path.move(to: start); path.addLine(to: end)
            context.stroke(path, with: .color(color), style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
            let dx = end.x - start.x; let dy = end.y - start.y; let length = max(sqrt(dx * dx + dy * dy), 1)
            let ux = dx / length; let uy = dy / length; let tip = CGPoint(x: end.x - ux * 30, y: end.y - uy * 30)
            var arrow = Path(); arrow.move(to: tip); arrow.addLine(to: CGPoint(x: tip.x - ux * 8 - uy * 4, y: tip.y - uy * 8 + ux * 4))
            arrow.addLine(to: CGPoint(x: tip.x - ux * 8 + uy * 4, y: tip.y - uy * 8 - ux * 4)); arrow.closeSubpath()
            context.fill(arrow, with: .color(color))
            if let label = LegalDiagramJSON.nonEmpty(edge.label) ?? LegalDiagramJSON.nonEmpty(edge.kind) {
                let mid = CGPoint(x: (from.midX + to.midX) / 2, y: (from.midY + to.midY) / 2 - 10)
                context.draw(Text(LegalDiagramJSON.truncate(label, 14)).font(FachuanType.font(.micro, textScale: textScale)).foregroundStyle(FachuanColor.mutedForeground), at: mid, anchor: .center)
            }
        }
        for placed in layout.placed {
            let rect = placed.frame; let path = Path(roundedRect: rect, cornerRadius: FachuanRadius.card); context.fill(path, with: .color(FachuanColor.card))
            let selected = selectedNodeID == placed.node.id
            context.stroke(path, with: .color(selected ? FachuanColor.statusBlue : FachuanColor.border), style: StrokeStyle(lineWidth: selected ? 2 : 1))
            context.draw(Text(LegalDiagramJSON.truncate(placed.node.name, 12)).font(FachuanType.font(.small, weight: .semibold, textScale: textScale)).foregroundStyle(FachuanColor.foreground), at: CGPoint(x: rect.midX, y: rect.midY - 8), anchor: .center)
            if let subtitle = Self.nodeSubtitle(placed.node) {
                context.draw(Text(subtitle).font(FachuanType.font(.micro, textScale: textScale)).foregroundStyle(FachuanColor.mutedForeground), at: CGPoint(x: rect.midX, y: rect.midY + 10), anchor: .center)
            }
        }
    }
    static func nodeSubtitle(_ node: LegalRelationNode) -> String? {
        if let note = LegalDiagramJSON.nonEmpty(node.note) { return LegalDiagramJSON.truncate(note, 14) }
        guard let kind = LegalDiagramJSON.nonEmpty(node.kind) else { return nil }
        let labels = ["company": "公司主体", "公司": "公司主体", "corporation": "公司主体", "person": "自然人", "自然人": "自然人",
                      "shareholder": "股东", "股东": "股东", "creditor": "债权人", "债权人": "债权人", "debtor": "债务人", "债务人": "债务人"]
        return labels[kind.lowercased()] ?? kind
    }
    static func edgeColor(_ edge: LegalRelationEdge) -> Color {
        let text = (edge.kind ?? "") + (edge.label ?? ""); let lower = text.lowercased()
        if text.contains("债") || lower.contains("debt") || text.contains("借") { return FachuanColor.statusYellow }
        if text.contains("担保") || lower.contains("guarantee") || text.contains("保证") { return FachuanColor.statusPurple }
        if text.contains("控制") || lower.contains("control") { return FachuanColor.statusGreen }
        return FachuanColor.statusBlue
    }
}
// MARK: - 矢量 PDF / 高清透明底 PNG 导出
public struct LegalDiagramExport: Equatable, Sendable {
    public enum Format: String, Equatable, Sendable { case pdf, png }
    public let data: Data; public let format: Format; public let suggestedName: String
    public init(data: Data, format: Format, suggestedName: String) { self.data = data; self.format = format; self.suggestedName = suggestedName }
}
struct LegalDiagramExportContent: View {
    let kind: LegalDiagramKind
    let includesBackground: Bool
    @ViewBuilder
    var body: some View {
        let content = Group {
            switch kind {
            case .timeline(let timeline): LegalTimelineCanvas(timeline: timeline, zoomScale: 1, onCitationTap: nil)
            case .relations(let graph): LegalRelationCanvas(graph: graph, zoomScale: 1, selectedNodeID: nil, onNodeTap: nil)
            }
        }.padding(FachuanSpacing.lg).frame(maxWidth: .infinity, alignment: .topLeading)
        if includesBackground { content.background(FachuanColor.card) } else { content }
    }
}
@MainActor
public enum LegalDiagramExporter {
    /// 导出矢量 PDF（内容按 3x 页面比例渲染，等效 300DPI 打印）或透明底 PNG（`scale = 3`）。
    public static func render(kind: LegalDiagramKind, format: LegalDiagramExport.Format) -> LegalDiagramExport? {
        let width: CGFloat = 760
        let renderer = ImageRenderer(content: LegalDiagramExportContent(kind: kind, includesBackground: format == .pdf).frame(width: width, alignment: .topLeading))
        renderer.proposedSize = ProposedViewSize(width: width, height: nil); let baseName = kind.exportBaseName
        switch format {
        case .pdf:
            let mutable = NSMutableData(); var rendered = false
            renderer.render { size, draw in
                var box = CGRect(origin: .zero, size: size)
                guard let consumer = CGDataConsumer(data: mutable as CFMutableData), let context = CGContext(consumer: consumer, mediaBox: &box, nil) else { return }
                context.beginPDFPage(nil); draw(context); context.endPDFPage(); context.closePDF(); rendered = true
            }
            return rendered ? LegalDiagramExport(data: mutable as Data, format: .pdf, suggestedName: "\(baseName).pdf") : nil
        case .png:
            renderer.scale = 3
            #if os(iOS)
            guard let image = renderer.uiImage, let png = image.pngData() else { return nil }
            return LegalDiagramExport(data: png, format: .png, suggestedName: "\(baseName).png")
            #elseif os(macOS)
            guard let image = renderer.nsImage, let tiff = image.tiffRepresentation, let rep = NSBitmapImageRep(data: tiff),
                  let png = rep.representation(using: .png, properties: [:]) else { return nil }
            return LegalDiagramExport(data: png, format: .png, suggestedName: "\(baseName).png")
            #else
            return nil
            #endif
        }
    }
}
// MARK: - 卡片视图
public struct LegalDiagramCardView: View {
    public let kind: LegalDiagramKind
    public let onCitationTap: ((Int) -> Void)?
    public let onExport: ((LegalDiagramExport) -> Void)?
    @State private var zoomScale: CGFloat = 1
    @State private var selectedNodeID: String?
    public init(kind: LegalDiagramKind, onCitationTap: ((Int) -> Void)? = nil, onExport: ((LegalDiagramExport) -> Void)? = nil) {
        self.kind = kind; self.onCitationTap = onCitationTap; self.onExport = onExport
    }
    public var body: some View {
        VStack(alignment: .leading, spacing: FachuanSpacing.sm) {
            header
            ScrollView([.horizontal, .vertical]) {
                switch kind {
                case .timeline(let timeline): LegalTimelineCanvas(timeline: timeline, zoomScale: zoomScale, onCitationTap: onCitationTap)
                case .relations(let graph):
                    LegalRelationCanvas(graph: graph, zoomScale: zoomScale, selectedNodeID: selectedNodeID) { selectedNodeID = selectedNodeID == $0 ? nil : $0 }
                }
            }
            .frame(maxHeight: 420).background(FachuanColor.background, in: RoundedRectangle(cornerRadius: FachuanRadius.ctl))
            .overlay(RoundedRectangle(cornerRadius: FachuanRadius.ctl).stroke(FachuanColor.border, lineWidth: 1))
        }
        .padding(FachuanSpacing.md)
        .background(FachuanColor.card, in: RoundedRectangle(cornerRadius: FachuanRadius.card))
        .overlay(RoundedRectangle(cornerRadius: FachuanRadius.card).stroke(FachuanColor.border, lineWidth: 1))
        .accessibilityIdentifier("legal.diagram.card")
    }
    private var header: some View {
        HStack(spacing: FachuanSpacing.xs) {
            Text(kind.displayTitle).fachuanFont(.lead, weight: .semibold).foregroundStyle(FachuanColor.foreground)
            Spacer(minLength: 0)
            Button("缩小") { zoomScale = max(zoomScale - 0.2, 0.6) }.buttonStyle(.plain).fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
            Text("\(Int((zoomScale * 100).rounded()))%").fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground).monospacedDigit()
            Button("放大") { zoomScale = min(zoomScale + 0.2, 2.0) }.buttonStyle(.plain).fachuanFont(.micro).foregroundStyle(FachuanColor.mutedForeground)
            Button("导出 PDF") { exportDiagram(.pdf) }.buttonStyle(.plain).fachuanFont(.micro).foregroundStyle(FachuanColor.statusBlueFg)
            Button("导出 PNG") { exportDiagram(.png) }.buttonStyle(.plain).fachuanFont(.micro).foregroundStyle(FachuanColor.statusBlueFg)
        }
    }
    @MainActor
    private func exportDiagram(_ format: LegalDiagramExport.Format) {
        guard let payload = LegalDiagramExporter.render(kind: kind, format: format) else { return }
        if let onExport { onExport(payload) } else { fachuanSaveData(payload.data, suggestedName: payload.suggestedName) }
    }
}
