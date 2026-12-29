import XCTest
import Foundation
@testable import FachuanKit
@testable import FachuanKitUI

/// PR-10 轻量性能基准：只测无宿主纯函数，全部使用合成虚构数据，不读取任何真实案件数据。
///
/// 默认只记录 XCTest metrics、不因耗时失败；
/// 回归门禁只在手动/后续 opt-in 流程中由 `native/apple/scripts/perf-report.py` 对比基线完成：
/// median 与 p90 涨幅均超过 `--max-regression` 且 median 绝对差超过 `--min-abs-delta` 才失败；
/// `--strict` 下基线缺失直接 exit 3，不会静默通过。
///
/// 环境变量：
/// - `FACHUAN_PERF_ITERATIONS`：measure 迭代次数，默认 5（XCTest 还会自动丢弃第 1 次预热迭代）。
final class PerformanceBaselineTests: XCTestCase {
    private var iterations: Int {
        let raw = ProcessInfo.processInfo.environment["FACHUAN_PERF_ITERATIONS"] ?? ""
        return min(max(Int(raw) ?? 5, 1), 20)
    }

    private var measureOptions: XCTMeasureOptions {
        let options = XCTMeasureOptions.default
        options.iterationCount = iterations
        return options
    }

    // MARK: - 合成数据（全部虚构）

    private func syntheticSessions(count: Int = 1000) -> [AgentSession] {
        (0..<count).map { i in
            let origin: String
            if i % 10 == 0 {
                origin = "task"
            } else if i % 7 == 0 {
                origin = "contract"
            } else if i % 3 == 0 {
                origin = "case"
            } else {
                origin = "chat"
            }
            return AgentSession(
                sessionId: "perf-s-\(i)",
                title: "虚构会话标题 \(i) 示例合同",
                origin: origin,
                caseId: origin == "case" ? (i % 40) : nil,
                contractId: (origin == "case" || origin == "contract") ? (i % 12) : nil,
                scopeName: "虚构项目 \(i % 12)",
                updatedAt: "2026-12-\(String(format: "%02d", 1 + i % 28))T10:00:00+08:00"
            )
        }
    }

    private func syntheticScopeOptions() -> [ScopeOption] {
        (0..<12).map { (i: Int) in
            ScopeOption(id: "contract:\(i)", kind: "contract", name: "虚构合同 \(i)", contractId: i)
        } + (0..<40).map { (i: Int) in
            ScopeOption(id: "case:\(i)", kind: "case", name: "虚构案件 \(i)", contractId: i % 12)
        }
    }

    private func syntheticHistory(rows: Int = 200) -> [AgentHistoryMessage] {
        (1...rows).map { i in
            AgentHistoryMessage(
                messageId: i,
                role: i % 2 == 0 ? "assistant" : "user",
                content: "虚构回答内容 \(i)",
                metadata: i % 5 == 0 ? ["truncated": .bool(true)] : nil
            )
        }
    }

    private func syntheticShown(count: Int = 200) -> [CopilotMessage] {
        (1...count).map { i in
            CopilotMessage(
                id: "perf-m-\(i)",
                serverId: i,
                role: i % 2 == 0 ? .assistant : .user,
                content: "虚构回答内容 \(i)"
            )
        }
    }

    private func syntheticMarkdown(lines: Int = 200) -> String {
        (0..<lines).map { i in
            switch i % 4 {
            case 0: return "## 第 \(i) 节 虚构样例"
            case 1: return "这是一段用于性能基准的虚构正文，编号 \(i)。"
            case 2: return "| 项 | 值 |\n|---|---|\n| A | \(i) |"
            default: return "```swift\nlet value = \(i)\n```"
            }
        }.joined(separator: "\n")
    }

    // MARK: - 基准

    /// 首屏侧边栏：快捷筛选 + 会话树构建 + 搜索过滤。
    func testSessionListBuild() {
        let sessions = syntheticSessions()
        let scopeOptions = syntheticScopeOptions()
        measure(metrics: [XCTClockMetric(), XCTMemoryMetric(), XCTCPUMetric()], options: measureOptions) {
            let filtered = SessionFilter.filter(sessions, quickFilter: .recent)
            let tree = SessionTreeBuilder.build(sessions: filtered, scopeOptions: scopeOptions)
            _ = SessionTreeBuilder.filter(tree, query: "示例合同")
        }
    }

    // 冷快照包含搜索、归档和计数路径，不复用派生缓存。
    func testSidebarProjectSnapshot() { measureSidebar(.byProject) }
    func testSidebarTimeSnapshot() { measureSidebar(.byTime) }

    private func measureSidebar(_ mode: SessionGroupingMode) {
        let key = SessionListDerivedKey(
            sessions: syntheticSessions(), scopeOptions: syntheticScopeOptions(),
            quickFilter: .recent, pinnedIDs: [], archivedIDs: [], pendingSessionIds: [],
            runningSessionIds: [], query: "", groupingMode: mode
        )
        measure(metrics: [XCTClockMetric(), XCTCPUMetric()], options: measureOptions) {
            _ = SessionListDerivedSnapshot.compute(key)
        }
    }

    func testManyContractsAndCases() {
        let rows = (0..<2000).map { i in
            AgentSession(sessionId: "perf-\(i)", origin: "case", caseId: i,
                         contractId: i % 250, updatedAt: "2026-12-21T09:00:00+08:00")
        }
        measure(metrics: [XCTClockMetric(), XCTCPUMetric()], options: measureOptions) {
            _ = SessionTreeBuilder.build(sessions: rows)
        }
    }

    /// 首次打开会话时真实执行的 ID 回填与历史合并，包含带时区日期、长正文和 20 条引用。
    func testHistoryFirstPage() {
        let dates = ["2026-12-21T12:01:34.123456+08:00", "2026-12-21T12:01:34+08:00", "2026-12-21T04:01:34.000000Z"]
        let text = String(repeating: "一二三四五六七八九十，案例分析。\n", count: 12)
        let ref = #"[已引用文件：示例合同.docx (contract_id=8, subpath="1-一审/示例合同.docx")]"#
        let rows = syntheticHistory().map { row in
            var item = row
            item.createdAt = dates[row.messageId % dates.count]
            let hasRef = row.role == "user" && row.messageId.isMultiple(of: 5)
            item.content = (hasRef ? ref + "\n" : "") + text + row.content
            return item
        }
        measure(metrics: [XCTClockMetric(), XCTCPUMetric()], options: measureOptions) {
            let shown = TranscriptReconciler.adoptUserServerIDs([], rows: rows)
            _ = TranscriptReconciler.merge(shown, rows: rows)
        }
    }

    /// Transcript 分页合并（去重 + 排序）。
    func testTranscriptMerge() {
        let shown = syntheticShown()
        let rows = syntheticHistory()
        measure(metrics: [XCTClockMetric(), XCTMemoryMetric(), XCTCPUMetric()], options: measureOptions) {
            _ = TranscriptReconciler.merge(shown, rows: rows)
        }
    }

    /// Markdown 首次全量 parse：每次迭代新建 cache + 唯一 stableID，避免命中缓存。
    func testMarkdownFirstParse() {
        let document = syntheticMarkdown()
        measure(metrics: [XCTClockMetric(), XCTMemoryMetric(), XCTCPUMetric()], options: measureOptions) {
            let cache = MarkdownRenderCache(capacity: 8)
            _ = cache.blocks(for: UUID().uuidString, text: document, streaming: false)
        }
    }

    /// Markdown 首次全量 parse 的 signpost 区间（对应 `PerfInterval.markdownParseFirst`）。
    func testMarkdownFirstParseSignpost() {
        let document = syntheticMarkdown()
        let metric = XCTOSSignpostMetric(
            subsystem: FachuanLog.subsystem,
            category: "performance",
            name: "markdown_parse_first"
        )
        measure(metrics: [metric, XCTClockMetric(), XCTCPUMetric()], options: measureOptions) {
            let cache = MarkdownRenderCache(capacity: 8)
            _ = cache.blocks(for: UUID().uuidString, text: document, streaming: false)
        }
    }
}
