// 全局搜索（`GET /search?q=&limit=`）结果的分组视图模型（纯函数）。
//
// 六组顺序固定：客户 → 案件 → 合同 → 收件箱 → 法院短信 → 联系人；空组丢掉（侧栏不摆空标题）。
// 过滤与权限由服务端负责（后端 search_service 已按 user / org_access 做行级过滤），这里只做
// 三件本机可算的事：**分组顺序、组内排序、命中高亮**。所以本模型不因为「标题里没有查询词」
// 就丢掉任何一条——拼音、编号、证件号命中都只有服务端知道。

namespace Fachuan.Core;

/// <summary>一条命中 + 标题/副标题的高亮区间（大小写不敏感子串；未命中时 Start 为 -1）。</summary>
public sealed record GlobalSearchHit(
    SearchResultItem Item,
    int TitleMatchStart,
    int TitleMatchLength,
    int SubtitleMatchStart,
    int SubtitleMatchLength)
{
    public bool HasTitleMatch => TitleMatchStart >= 0 && TitleMatchLength > 0;

    public bool HasSubtitleMatch => SubtitleMatchStart >= 0 && SubtitleMatchLength > 0;
}

/// <summary>一个非空结果组：<see cref="Key"/> 是线缆桶名（<c>cases</c> 等），<see cref="Title"/> 是中文标题。</summary>
public sealed record GlobalSearchGroup(string Key, string Title, IReadOnlyList<GlobalSearchHit> Items);

public static class GlobalSearchModel
{
    /// <summary>查询长度上限（按 UTF-16 code unit 截断）：本机只做高亮/排序，超长查询没有额外价值。</summary>
    public const int MaxQueryLength = 100;

    /// <summary>每组条数的下限 / 上限；上限与后端 <c>limit = min(limit, 10)</c> 一致。</summary>
    public const int MinLimit = 1;
    public const int MaxLimit = 10;
    public const int DefaultLimit = 5;

    /// <summary>六组固定顺序（键 + 中文标题）。顺序变了侧栏分区就变了，所以只有这一处。</summary>
    private static readonly IReadOnlyList<(string Key, string Title)> GroupOrder = new[]
    {
        ("clients", "客户"),
        ("cases", "案件"),
        ("contracts", "合同"),
        ("inbox", "收件箱"),
        ("court_sms", "法院短信"),
        ("contacts", "联系人"),
    };

    /// <summary>去首尾空白并把查询截到 <see cref="MaxQueryLength"/>；空查询返回空串。</summary>
    public static string NormalizeQuery(string? query)
    {
        var trimmed = (query ?? "").Trim();
        if (trimmed.Length <= MaxQueryLength) return trimmed;
        var end = MaxQueryLength;
        // 不把代理对切成半个：截断点落在低位代理前时退一格。
        if (end > 0 && char.IsHighSurrogate(trimmed[end - 1])) end--;
        return trimmed[..end];
    }

    /// <summary>夹取每组的条数上限（后端也只认到 10，且不接受 0）。</summary>
    public static int ClampLimit(int limit) => Math.Clamp(limit, MinLimit, MaxLimit);

    /// <summary>
    /// 分组结果：固定六组顺序、丢空组、组内按命中强度排序、每组最多 <paramref name="limit"/> 条。
    /// 空查询（或空结果）返回空表——不把整个库摊在菜单里。
    /// </summary>
    public static IReadOnlyList<GlobalSearchGroup> Groups(GlobalSearchResult? result, string? query, int limit = DefaultLimit)
    {
        var q = NormalizeQuery(query);
        if (result is null || q.Length == 0) return Array.Empty<GlobalSearchGroup>();
        var cap = ClampLimit(limit);
        var groups = new List<GlobalSearchGroup>();
        foreach (var (key, title) in GroupOrder)
        {
            var items = Bucket(result, key);
            if (items.Count == 0) continue;
            var hits = new List<(GlobalSearchHit Hit, int Score, int Index)>(items.Count);
            for (var i = 0; i < items.Count; i++)
            {
                var item = items[i];
                if (item is null) continue;
                var hit = Highlight(item, q);
                hits.Add((hit, Score(hit, q), i));
            }
            if (hits.Count == 0) continue;
            // 命中强度降序；同分保持服务端给的原始顺序（OrderBy 稳定），截断才可预测。
            var ordered = hits
                .OrderByDescending(entry => entry.Score)
                .ThenBy(entry => entry.Index)
                .Take(cap)
                .Select(entry => entry.Hit)
                .ToList();
            groups.Add(new GlobalSearchGroup(key, title, ordered));
        }
        return groups;
    }

    private static IReadOnlyList<SearchResultItem> Bucket(GlobalSearchResult result, string key) => key switch
    {
        "clients" => result.Clients ?? new List<SearchResultItem>(),
        "cases" => result.Cases ?? new List<SearchResultItem>(),
        "contracts" => result.Contracts ?? new List<SearchResultItem>(),
        "inbox" => result.Inbox ?? new List<SearchResultItem>(),
        "court_sms" => result.CourtSms ?? new List<SearchResultItem>(),
        "contacts" => result.Contacts ?? new List<SearchResultItem>(),
        _ => Array.Empty<SearchResultItem>(),
    };

    /// <summary>标题 / 副标题各取第一处大小写不敏感子串作为高亮区间。</summary>
    private static GlobalSearchHit Highlight(SearchResultItem item, string query)
    {
        var title = item.Title ?? "";
        var subtitle = item.Subtitle ?? "";
        var titleAt = title.IndexOf(query, StringComparison.OrdinalIgnoreCase);
        var subtitleAt = subtitle.IndexOf(query, StringComparison.OrdinalIgnoreCase);
        return new GlobalSearchHit(
            item,
            titleAt,
            titleAt < 0 ? 0 : query.Length,
            subtitleAt,
            subtitleAt < 0 ? 0 : query.Length);
    }

    /// <summary>
    /// 命中强度（只用于排序，不做过滤）：标题完全相同 &gt; 标题前缀 &gt; 标题子串 &gt; 副标题命中
    /// &gt; 未命中（服务端命中的其他字段，如编号/拼音）。
    /// </summary>
    private static int Score(GlobalSearchHit hit, string query)
    {
        if (hit.HasTitleMatch)
        {
            var title = hit.Item.Title ?? "";
            if (title.Length == query.Length) return 100;
            return hit.TitleMatchStart == 0 ? 80 : 60;
        }
        return hit.HasSubtitleMatch ? 30 : 0;
    }
}
