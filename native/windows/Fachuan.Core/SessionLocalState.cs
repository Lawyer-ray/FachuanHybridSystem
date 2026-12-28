// 会话置顶 / 归档 / 已读（**仅本机**）与侧边栏四快筛的纯函数。
//
// 端口自 native/apple/FachuanKit/Sources/FachuanKit/SessionFilter.swift。这些偏好没有服务端
// 同步契约：换设备不同步，也不改写会话本身的归属——过滤只按会话 ID 做视图裁剪。
//
// 存储键必须按账号隔离（<see cref="StorageKey"/>），否则同一台机器上换个账号登录就会看到
// 上一个账号的置顶/归档。JSON 只落这三个字段的 snake_case 镜像；读取走
// <see cref="Load"/> 的宽容解析：字段缺失、类型不对、整包损坏都退化成空表，**绝不整包丢**，
// 也不能因为新版本加字段就把老版本存下的置顶/归档清掉。

using System.Text.Json;

namespace Fachuan.Core;

/// <summary>
/// 侧边栏顶部快捷筛选（Mac <c>SessionQuickFilter</c> 的四项）：最近 / 置顶 / 待处理 / 运行中。
/// <see cref="Recent"/> 就是「全部未归档」——本机已归档的会话在四项里都不出现，
/// 它归入独立的 <see cref="SessionLocalState.Archived"/> 分区。
/// </summary>
public enum SessionQuickFilter
{
    Recent,
    Pinned,
    Pending,
    Running,
}

/// <summary>会话的进行中状态（行内状态点 / 快捷筛选共用）；终态不在这里。</summary>
public enum SessionRowStatus
{
    Pending,
    Running,
}

/// <summary>分组内折叠结果：可见会话、被收起的条数、该组是否超过默认上限。</summary>
public sealed record SessionGroupFold(
    IReadOnlyList<AgentSession> Visible,
    int HiddenCount,
    bool IsOverflowing);

public static class SessionQuickFilterText
{
    public static string Title(SessionQuickFilter filter) => filter switch
    {
        SessionQuickFilter.Recent => "最近",
        SessionQuickFilter.Pinned => "置顶",
        SessionQuickFilter.Pending => "待处理",
        SessionQuickFilter.Running => "运行中",
        _ => "最近",
    };

    public static string Label(SessionRowStatus status) =>
        status == SessionRowStatus.Pending ? "待处理" : "运行中";
}

/// <summary>
/// 本机会话偏好：置顶 ID、归档 ID、会话 ID → 最近一次已读时的 <c>updated_at</c>。
/// 不可变：所有改动都返回新实例，调用方拿到新状态后自行落盘。
/// </summary>
public sealed class SessionLocalState
{
    /// <summary>存储键前缀；后面接账号键。</summary>
    public const string StorageKeyPrefix = "fachuan.sessionLocal.v1.";

    /// <summary>账号键为空白时的兜底命名空间。</summary>
    public const string AnonymousAccount = "anonymous";

    /// <summary>算「待处理」的任务状态（排队 / 等待用户输入 / 等待审批）。</summary>
    public static readonly IReadOnlySet<string> PendingTaskStates = new HashSet<string>(StringComparer.Ordinal)
    {
        "queued", "pending", "waiting", "waiting_input", "awaiting_approval", "awaiting_input",
    };

    /// <summary>算「运行中」的任务状态。</summary>
    public static readonly IReadOnlySet<string> RunningTaskStates = new HashSet<string>(StringComparer.Ordinal)
    {
        "running",
    };

    private readonly HashSet<string> _pinnedIds;
    private readonly HashSet<string> _archivedIds;
    private readonly Dictionary<string, string> _lastReadUpdatedAt;

    public SessionLocalState(
        IEnumerable<string>? pinnedIds = null,
        IEnumerable<string>? archivedIds = null,
        IEnumerable<KeyValuePair<string, string>>? lastReadUpdatedAt = null)
    {
        _pinnedIds = new HashSet<string>(StringComparer.Ordinal);
        _archivedIds = new HashSet<string>(StringComparer.Ordinal);
        _lastReadUpdatedAt = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var id in pinnedIds ?? Array.Empty<string>()) AddIfPresent(_pinnedIds, id);
        foreach (var id in archivedIds ?? Array.Empty<string>()) AddIfPresent(_archivedIds, id);
        foreach (var pair in lastReadUpdatedAt ?? Array.Empty<KeyValuePair<string, string>>())
        {
            var key = (pair.Key ?? "").Trim();
            var value = (pair.Value ?? "").Trim();
            if (key.Length > 0 && value.Length > 0) _lastReadUpdatedAt[key] = value;
        }
    }

    /// <summary>空状态（不置顶、不归档、无已读记录）。</summary>
    public static SessionLocalState Empty { get; } = new();

    public IReadOnlyCollection<string> PinnedIds => _pinnedIds;

    public IReadOnlyCollection<string> ArchivedIds => _archivedIds;

    public IReadOnlyDictionary<string, string> LastReadUpdatedAt => _lastReadUpdatedAt;

    public bool IsPinned(string? sessionId) => sessionId is not null && _pinnedIds.Contains(sessionId);

    public bool IsArchived(string? sessionId) => sessionId is not null && _archivedIds.Contains(sessionId);

    /// <summary>已读时间戳；没有记录返回空串。</summary>
    public string LastReadFor(string? sessionId) =>
        sessionId is not null && _lastReadUpdatedAt.TryGetValue(sessionId, out var seen) ? seen : "";

    // MARK: - 置顶 / 归档

    /// <summary>切换置顶（空白 id 原样返回当前状态）。</summary>
    public SessionLocalState TogglingPinned(string? sessionId)
    {
        var id = (sessionId ?? "").Trim();
        if (id.Length == 0) return this;
        var next = new HashSet<string>(_pinnedIds, StringComparer.Ordinal);
        if (!next.Remove(id)) next.Add(id);
        return new SessionLocalState(next, _archivedIds, _lastReadUpdatedAt);
    }

    /// <summary>切换归档（不改写会话本身，只是本机视图裁剪）。</summary>
    public SessionLocalState TogglingArchived(string? sessionId)
    {
        var id = (sessionId ?? "").Trim();
        if (id.Length == 0) return this;
        var next = new HashSet<string>(_archivedIds, StringComparer.Ordinal);
        if (!next.Remove(id)) next.Add(id);
        return new SessionLocalState(_pinnedIds, next, _lastReadUpdatedAt);
    }

    // MARK: - 已读 / 未读（会话级时间戳，不计数）

    /// <summary>
    /// 是否未读：只比较会话 <c>updated_at</c> 与本机已读时间戳。**没有已读记录时不标未读**，
    /// 因此轮询重复调用是幂等的（与 Mac 同口径）。
    /// </summary>
    public bool IsUnread(AgentSession? session)
    {
        if (session is null) return false;
        var seen = LastReadFor(session.SessionId).Trim();
        if (seen.Length == 0) return false;
        var current = (session.UpdatedAt ?? "").Trim();
        if (current.Length == 0 || seen == current) return false;
        var currentDate = TimeText.ParseIso(current);
        var seenDate = TimeText.ParseIso(seen);
        if (currentDate is { } now && seenDate is { } before) return now > before;
        return true;
    }

    /// <summary>
    /// 记录某会话已读到 <paramref name="session"/>.updated_at：同一时间戳重复调用不改变状态，
    /// 时间戳回退（乱序响应）也不覆盖，不累计次数。
    /// </summary>
    public SessionLocalState MarkingRead(AgentSession? session)
    {
        if (session is null) return this;
        var id = (session.SessionId ?? "").Trim();
        var current = (session.UpdatedAt ?? "").Trim();
        if (id.Length == 0 || current.Length == 0) return this;
        var existing = LastReadFor(id).Trim();
        if (existing == current) return this;
        if (existing.Length > 0
            && TimeText.ParseIso(existing) is { } existingDate
            && TimeText.ParseIso(current) is { } currentDate
            && currentDate < existingDate)
        {
            return this;
        }
        var next = new Dictionary<string, string>(_lastReadUpdatedAt, StringComparer.Ordinal) { [id] = current };
        return new SessionLocalState(_pinnedIds, _archivedIds, next);
    }

    // MARK: - 进行中状态（待处理 > 运行中）

    /// <summary>
    /// 进行中状态优先级：**待处理 &gt; 运行中**；都不命中返回 <c>null</c>（终态不在这里判）。
    /// 为什么待处理优先：等待审批/提问时本轮流仍然活跃，两个集合会同时命中；此时必须先让用户
    /// 看见「待处理」（与 Mac <c>SessionFilter.rowStatus</c> 同口径）。
    /// </summary>
    public static SessionRowStatus? RowStatus(
        AgentSession? session,
        IReadOnlySet<string>? pendingSessionIds = null,
        IReadOnlySet<string>? runningSessionIds = null)
    {
        if (session is null) return null;
        var id = session.SessionId ?? "";
        var state = (session.TaskState ?? "").Trim().ToLowerInvariant();
        if (pendingSessionIds?.Contains(id) == true || PendingTaskStates.Contains(state)) return SessionRowStatus.Pending;
        if (runningSessionIds?.Contains(id) == true || RunningTaskStates.Contains(state)) return SessionRowStatus.Running;
        return null;
    }

    // MARK: - 筛选 / 计数 / 排序 / 分组

    /// <summary>
    /// 快捷筛选：返回原 <see cref="AgentSession"/> 值（不复制、不改归属），并先排除本机已归档会话。
    /// </summary>
    public static IReadOnlyList<AgentSession> Filter(
        IReadOnlyList<AgentSession>? sessions,
        SessionQuickFilter filter,
        SessionLocalState? state = null,
        IReadOnlySet<string>? pendingSessionIds = null,
        IReadOnlySet<string>? runningSessionIds = null)
    {
        var local = state ?? Empty;
        var result = new List<AgentSession>();
        foreach (var session in sessions ?? Array.Empty<AgentSession>())
        {
            if (session is null || local.IsArchived(session.SessionId)) continue;
            var keep = filter switch
            {
                SessionQuickFilter.Recent => true,
                SessionQuickFilter.Pinned => local.IsPinned(session.SessionId),
                SessionQuickFilter.Pending => RowStatus(session, pendingSessionIds, runningSessionIds) == SessionRowStatus.Pending,
                SessionQuickFilter.Running => RowStatus(session, pendingSessionIds, runningSessionIds) == SessionRowStatus.Running,
                _ => false,
            };
            if (keep) result.Add(session);
        }
        return result;
    }

    /// <summary>
    /// 四项快筛各有多少条：一次遍历算完，口径与 <see cref="Filter"/> 完全一致（先排除本机归档）。
    /// 侧栏筛选条的计数用它，避免对四个筛选各跑一遍全量过滤。
    /// </summary>
    public static IReadOnlyDictionary<SessionQuickFilter, int> QuickFilterCounts(
        IReadOnlyList<AgentSession>? sessions,
        SessionLocalState? state = null,
        IReadOnlySet<string>? pendingSessionIds = null,
        IReadOnlySet<string>? runningSessionIds = null)
    {
        var local = state ?? Empty;
        var counts = new Dictionary<SessionQuickFilter, int>
        {
            [SessionQuickFilter.Recent] = 0,
            [SessionQuickFilter.Pinned] = 0,
            [SessionQuickFilter.Pending] = 0,
            [SessionQuickFilter.Running] = 0,
        };
        foreach (var session in sessions ?? Array.Empty<AgentSession>())
        {
            if (session is null || local.IsArchived(session.SessionId)) continue;
            counts[SessionQuickFilter.Recent]++;
            if (local.IsPinned(session.SessionId)) counts[SessionQuickFilter.Pinned]++;
            switch (RowStatus(session, pendingSessionIds, runningSessionIds))
            {
                case SessionRowStatus.Pending:
                    counts[SessionQuickFilter.Pending]++;
                    break;
                case SessionRowStatus.Running:
                    counts[SessionQuickFilter.Running]++;
                    break;
            }
        }
        return counts;
    }

    /// <summary>
    /// 本机已归档会话（可折叠分区内容）：按更新时间倒序，不删除会话；查询只匹配标题与业务名。
    /// </summary>
    public static IReadOnlyList<AgentSession> Archived(
        IReadOnlyList<AgentSession>? sessions,
        SessionLocalState? state = null,
        string? query = null)
    {
        var local = state ?? Empty;
        var q = (query ?? "").Trim();
        var rows = new List<AgentSession>();
        foreach (var session in sessions ?? Array.Empty<AgentSession>())
        {
            if (session is null || !local.IsArchived(session.SessionId)) continue;
            if (q.Length > 0 && !Matches(session, q)) continue;
            rows.Add(session);
        }
        return SortedByUpdatedAtDesc(rows);
    }

    /// <summary>
    /// 更新时间倒序：能解析成时间的按时间，解析不了排在能解析的后面，两条都解析不了时退回
    /// 字符串倒序，最后按 <c>session_id</c> 升序保证顺序稳定。
    /// </summary>
    public static IReadOnlyList<AgentSession> SortedByUpdatedAtDesc(IReadOnlyList<AgentSession>? sessions)
    {
        var indexed = (sessions ?? Array.Empty<AgentSession>())
            .Where(session => session is not null)
            .Select(session => (Session: session, Date: TimeText.ParseIso(session.UpdatedAt)))
            .ToList();
        indexed.Sort((lhs, rhs) =>
        {
            if (lhs.Date is { } left && rhs.Date is { } right && left != right) return right.CompareTo(left);
            if (lhs.Date is not null && rhs.Date is null) return -1;
            if (lhs.Date is null && rhs.Date is not null) return 1;
            var byText = string.CompareOrdinal(rhs.Session.UpdatedAt ?? "", lhs.Session.UpdatedAt ?? "");
            if (byText != 0) return byText;
            return string.CompareOrdinal(lhs.Session.SessionId ?? "", rhs.Session.SessionId ?? "");
        });
        return indexed.Select(pair => pair.Session).ToList();
    }

    /// <summary>
    /// 分组折叠：未超上限全显示；展开或搜索时全显示；否则只显示前 <paramref name="limit"/> 条。
    /// 搜索态只影响本次渲染，不改写调用方持有的 <c>expanded</c>，清空搜索后自动回到原折叠态。
    /// </summary>
    public static SessionGroupFold FoldingGroup(
        IReadOnlyList<AgentSession>? sessions,
        bool expanded,
        bool isSearching = false,
        int limit = 8)
    {
        var rows = (sessions ?? Array.Empty<AgentSession>()).Where(s => s is not null).ToList();
        if (limit <= 0 || rows.Count <= limit) return new SessionGroupFold(rows, 0, false);
        if (expanded || isSearching) return new SessionGroupFold(rows, 0, true);
        return new SessionGroupFold(rows.GetRange(0, limit), rows.Count - limit, true);
    }

    // MARK: - 本机存储（key 由调用方按账号取）

    /// <summary>
    /// 账号隔离的存储键：账号键去空白后拼接；空白账号落 <see cref="AnonymousAccount"/> 命名空间，
    /// 避免「未登录时写的状态」被下一个登录账号读到。
    /// </summary>
    public static string StorageKey(string? accountKey)
    {
        var key = (accountKey ?? "").Trim();
        return StorageKeyPrefix + (key.Length == 0 ? AnonymousAccount : key);
    }

    /// <summary>
    /// 宽容解析本机 JSON：整包损坏 / 根不是对象 → 空状态；缺字段、类型不对、空值 → 只丢该字段。
    /// 老版本存的 JSON 因此不会因为缺新字段而整包失效。
    /// </summary>
    public static SessionLocalState Load(string? json)
    {
        if (string.IsNullOrWhiteSpace(json)) return Empty;
        try
        {
            using var document = JsonDocument.Parse(json);
            if (document.RootElement.ValueKind != JsonValueKind.Object) return Empty;
            return new SessionLocalState(
                ReadStringSet(document.RootElement, "pinned_ids"),
                ReadStringSet(document.RootElement, "archived_ids"),
                ReadStringMap(document.RootElement, "last_read_updated_at"));
        }
        catch (JsonException)
        {
            return Empty;
        }
    }

    /// <summary>落盘用的 JSON（snake_case，与 <see cref="Load"/> 互逆）。</summary>
    public string Serialize()
    {
        using var stream = new MemoryStream();
        using (var writer = new Utf8JsonWriter(stream))
        {
            writer.WriteStartObject();
            WriteStringArray(writer, "pinned_ids", _pinnedIds);
            WriteStringArray(writer, "archived_ids", _archivedIds);
            writer.WriteStartObject("last_read_updated_at");
            foreach (var pair in _lastReadUpdatedAt.OrderBy(p => p.Key, StringComparer.Ordinal))
            {
                writer.WriteString(pair.Key, pair.Value);
            }
            writer.WriteEndObject();
            writer.WriteEndObject();
        }
        return System.Text.Encoding.UTF8.GetString(stream.ToArray());
    }

    private static void WriteStringArray(Utf8JsonWriter writer, string name, IEnumerable<string> values)
    {
        writer.WriteStartArray(name);
        foreach (var value in values.OrderBy(v => v, StringComparer.Ordinal)) writer.WriteStringValue(value);
        writer.WriteEndArray();
    }

    private static List<string> ReadStringSet(JsonElement root, string name)
    {
        var result = new List<string>();
        if (!root.TryGetProperty(name, out var value) || value.ValueKind != JsonValueKind.Array) return result;
        foreach (var item in value.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.String) continue;
            var raw = item.GetString();
            if (!string.IsNullOrWhiteSpace(raw)) result.Add(raw!);
        }
        return result;
    }

    private static List<KeyValuePair<string, string>> ReadStringMap(JsonElement root, string name)
    {
        var result = new List<KeyValuePair<string, string>>();
        if (!root.TryGetProperty(name, out var value) || value.ValueKind != JsonValueKind.Object) return result;
        foreach (var property in value.EnumerateObject())
        {
            if (property.Value.ValueKind != JsonValueKind.String) continue;
            var text = property.Value.GetString();
            if (string.IsNullOrWhiteSpace(text)) continue;
            result.Add(new KeyValuePair<string, string>(property.Name, text!));
        }
        return result;
    }

    private static void AddIfPresent(HashSet<string> target, string? value)
    {
        var trimmed = (value ?? "").Trim();
        if (trimmed.Length > 0) target.Add(trimmed);
    }

    /// <summary>归档分区里的查询：标题或业务名包含查询（不区分大小写）。</summary>
    private static bool Matches(AgentSession session, string query)
    {
        var title = session.Title ?? "";
        var scope = session.ScopeName ?? "";
        return title.Contains(query, StringComparison.OrdinalIgnoreCase)
            || scope.Contains(query, StringComparison.OrdinalIgnoreCase);
    }
}
