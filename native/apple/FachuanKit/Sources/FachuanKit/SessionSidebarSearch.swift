import Foundation

/// 侧栏「搜索会话」的防抖窗口与空态语义（W22-02 Top10 #5 的 S 范围）。
/// 视图用 `.task(id: query)` 调 `settledQuery`：新按键会取消旧任务并拿到 `nil`，过期查询绝不回写；
/// 防抖窗口内 `tree` 仍按 `debouncedQuery` 过滤，旧结果保留、不闪「无匹配会话」。
public enum SessionSidebarSearch {
    /// 防抖窗口：250ms（与 W22-02 #5 定稿一致）。
    public static let debounceMilliseconds: Int64 = 250

    /// 是否处于防抖窗口内（已按键但 `debouncedQuery` 尚未追上）：此时保留旧结果并显示 mini 进度。
    public static func isPending(query: String, debouncedQuery: String) -> Bool {
        query != debouncedQuery
    }

    /// 已生效（防抖后）的查询是否构成「搜索中」；纯空白不算。
    public static func isSearching(query: String) -> Bool {
        !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    /// 侧栏空态标题：防抖中显示「搜索中…」，不把拼音半成品闪成「无匹配会话」；
    /// 只有防抖后的查询为空才回落到筛选空态。
    public static func emptyStateTitle(
        query: String,
        debouncedQuery: String,
        quickFilter: SessionQuickFilter
    ) -> String {
        if isPending(query: query, debouncedQuery: debouncedQuery) { return "搜索中…" }
        if isSearching(query: debouncedQuery) { return "无匹配会话" }
        switch quickFilter {
        case .recent: return "暂无会话"
        case .pinned: return "暂无置顶会话"
        case .pending: return "暂无待处理会话"
        case .running: return "暂无运行中会话"
        }
    }

    /// 等满防抖窗口后返回本次查询；任务被取消（后续按键到来）返回 `nil`，调用方不得回写过期值。
    public static func settledQuery(
        _ query: String,
        milliseconds: Int64 = SessionSidebarSearch.debounceMilliseconds
    ) async -> String? {
        do {
            try await Task.sleep(for: .milliseconds(milliseconds))
        } catch {
            return nil
        }
        return Task.isCancelled ? nil : query
    }
}
