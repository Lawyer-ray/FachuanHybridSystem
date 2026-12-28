using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// 会话本地状态（置顶 / 归档 / 已读 + 四快筛）与全局搜索分组视图模型。
/// 全部虚构数据；隐私相关的断言写成反向断言（账号隔离、未读不得凭空出现）。
/// </summary>
public class SessionLocalStateAndSearchTests
{
    private static AgentSession Session(
        string id,
        string title = "示例会话",
        string? taskState = null,
        string updatedAt = "2026-01-02T03:04:05Z",
        string? scopeName = "示例案卷") => new()
    {
        SessionId = id,
        Title = title,
        TaskState = taskState,
        UpdatedAt = updatedAt,
        ScopeName = scopeName,
    };

    private static SearchResultItem Item(
        long id,
        string title,
        string subtitle = "",
        string side = "") => new()
    {
        Id = id,
        Title = title,
        Subtitle = subtitle,
        Side = side,
    };

    // MARK: - 置顶 / 归档

    [Fact]
    public void TogglingPinnedAndArchived_IsPureAndReversible()
    {
        var empty = SessionLocalState.Empty;
        var pinned = empty.TogglingPinned("session-a");
        Assert.True(pinned.IsPinned("session-a"));
        Assert.False(pinned.IsPinned("session-b"));
        // 纯操作：原状态没被改写。
        Assert.False(empty.IsPinned("session-a"));
        Assert.Empty(empty.PinnedIds);

        var unpinned = pinned.TogglingPinned("session-a");
        Assert.False(unpinned.IsPinned("session-a"));

        var archived = pinned.TogglingArchived("session-a");
        Assert.True(archived.IsArchived("session-a"));
        Assert.True(archived.IsPinned("session-a"));
        Assert.False(archived.TogglingArchived("session-a").IsArchived("session-a"));

        // 空白 id 不落进集合（否则任何空 id 会话都会被一起置顶）。
        Assert.Empty(empty.TogglingPinned("  ").PinnedIds);
        Assert.Empty(empty.TogglingArchived(null).ArchivedIds);
    }

    // MARK: - 已读 / 未读

    [Fact]
    public void IsUnread_RequiresAnExistingReadRecord()
    {
        var state = SessionLocalState.Empty;
        var session = Session("session-a", updatedAt: "2026-01-02T03:04:05Z");
        // 反向断言：没有已读记录时不标未读（轮询重复调用必须幂等）。
        Assert.False(state.IsUnread(session));

        var afterRead = state.MarkingRead(session);
        Assert.False(afterRead.IsUnread(session));
        Assert.Equal("2026-01-02T03:04:05Z", afterRead.LastReadFor("session-a"));

        // 同一时间戳重复标记不改变状态（返回同一个实例）。
        Assert.Same(afterRead, afterRead.MarkingRead(session));
        // 会话刷新后才有未读。
        Assert.True(afterRead.IsUnread(Session("session-a", updatedAt: "2026-01-02T03:05:05Z")));
        // 乱序的旧时间戳不覆盖已读记录。
        Assert.Same(afterRead, afterRead.MarkingRead(Session("session-a", updatedAt: "2026-01-01T00:00:00Z")));
        // 空 updated_at 的会话不写记录、也不算未读。
        Assert.Same(state, state.MarkingRead(Session("session-a", updatedAt: " ")));
        Assert.False(afterRead.IsUnread(Session("session-a", updatedAt: "")));
    }

    // MARK: - 四快筛

    [Fact]
    public void Filter_ExcludesArchivedAndHonoursPinnedRunningPending()
    {
        var sessions = new[]
        {
            Session("session-a", taskState: "running"),
            Session("session-b", taskState: "queued"),
            Session("session-c"),
            Session("session-d", taskState: "running"),
        };
        var state = SessionLocalState.Empty
            .TogglingPinned("session-c")
            .TogglingArchived("session-d");

        Assert.Equal(new[] { "session-a", "session-b", "session-c" }, Ids(SessionLocalState.Filter(sessions, SessionQuickFilter.Recent, state)));
        Assert.Equal(new[] { "session-c" }, Ids(SessionLocalState.Filter(sessions, SessionQuickFilter.Pinned, state)));
        Assert.Equal(new[] { "session-b" }, Ids(SessionLocalState.Filter(sessions, SessionQuickFilter.Pending, state)));
        // 已归档的 session-d 即使还在跑，也不出现在任何快筛里。
        Assert.Equal(new[] { "session-a" }, Ids(SessionLocalState.Filter(sessions, SessionQuickFilter.Running, state)));
        Assert.DoesNotContain("session-d", Ids(SessionLocalState.Filter(sessions, SessionQuickFilter.Recent, state)));
    }

    [Fact]
    public void RowStatus_PrefersPendingWhenBothSetsHit()
    {
        var session = Session("session-a", taskState: "running");
        var pendingIds = new HashSet<string> { "session-a" };
        var runningIds = new HashSet<string> { "session-a" };
        // 审批/提问等待时两个集合会同时命中：必须先让用户看见「待处理」。
        Assert.Equal(SessionRowStatus.Pending, SessionLocalState.RowStatus(session, pendingIds, runningIds));
        Assert.Equal(SessionRowStatus.Running, SessionLocalState.RowStatus(session, null, runningIds));
        Assert.Null(SessionLocalState.RowStatus(Session("session-b", taskState: "succeeded")));
        Assert.Equal("待处理", SessionQuickFilterText.Label(SessionRowStatus.Pending));
        Assert.Equal("运行中", SessionQuickFilterText.Label(SessionRowStatus.Running));
        Assert.Equal("最近", SessionQuickFilterText.Title(SessionQuickFilter.Recent));
        Assert.Equal("置顶", SessionQuickFilterText.Title(SessionQuickFilter.Pinned));
    }

    [Fact]
    public void QuickFilterCounts_MatchFilterCountsAndNeverCountBothStatuses()
    {
        var sessions = new[]
        {
            Session("session-a", taskState: "running"),
            Session("session-b", taskState: "waiting_input"),
            Session("session-c", taskState: "running"),
            Session("session-d"),
        };
        var state = SessionLocalState.Empty
            .TogglingPinned("session-a")
            .TogglingArchived("session-c");
        var pendingIds = new HashSet<string> { "session-a" };
        var counts = SessionLocalState.QuickFilterCounts(sessions, state, pendingIds);

        Assert.Equal(3, counts[SessionQuickFilter.Recent]);
        Assert.Equal(1, counts[SessionQuickFilter.Pinned]);
        // session-a 同时命中两个集合，但只算一次「待处理」，不再算进「运行中」。
        Assert.Equal(2, counts[SessionQuickFilter.Pending]);
        Assert.Equal(0, counts[SessionQuickFilter.Running]);
        foreach (var filter in new[]
        {
            SessionQuickFilter.Recent,
            SessionQuickFilter.Pinned,
            SessionQuickFilter.Pending,
            SessionQuickFilter.Running,
        })
        {
            Assert.Equal(
                SessionLocalState.Filter(sessions, filter, state, pendingIds).Count,
                counts[filter]);
        }
    }

    [Fact]
    public void Archived_SortsByUpdatedAtDescAndFiltersByTitleOrScope()
    {
        var sessions = new[]
        {
            Session("session-a", title: "示例会话甲", updatedAt: "2026-01-01T00:00:00Z"),
            Session("session-b", title: "示例会话乙", updatedAt: "2026-03-01T00:00:00Z"),
            Session("session-c", title: "示例会话丙", updatedAt: "not-a-time"),
            Session("session-d", title: "示例会话丁", updatedAt: "2026-02-01T00:00:00Z"),
        };
        var state = SessionLocalState.Empty
            .TogglingArchived("session-a")
            .TogglingArchived("session-b")
            .TogglingArchived("session-c");
        // 归档分区按更新时间倒序，解析不了时间的排在能解析的后面。
        Assert.Equal(new[] { "session-b", "session-a", "session-c" }, Ids(SessionLocalState.Archived(sessions, state)));
        Assert.Equal(new[] { "session-b" }, Ids(SessionLocalState.Archived(sessions, state, "会话乙")));
        Assert.Equal(new[] { "session-b", "session-a", "session-c" }, Ids(SessionLocalState.Archived(sessions, state, "示例案卷")));
        Assert.Empty(SessionLocalState.Archived(sessions, state, "没有这个会话"));
    }

    [Fact]
    public void FoldingGroup_KeepsHiddenCountAndNeverDropsSessionsWhenExpandedOrSearching()
    {
        var sessions = Enumerable.Range(1, 10).Select(i => Session($"session-{i}")).ToArray();

        var collapsed = SessionLocalState.FoldingGroup(sessions, expanded: false);
        Assert.Equal(8, collapsed.Visible.Count);
        Assert.Equal(2, collapsed.HiddenCount);
        Assert.True(collapsed.IsOverflowing);

        var expanded = SessionLocalState.FoldingGroup(sessions, expanded: true);
        Assert.Equal(10, expanded.Visible.Count);
        Assert.Equal(0, expanded.HiddenCount);
        Assert.True(expanded.IsOverflowing);

        // 搜索态只影响本次渲染，不改写调用方持有的 expanded。
        var searching = SessionLocalState.FoldingGroup(sessions, expanded: false, isSearching: true);
        Assert.Equal(10, searching.Visible.Count);
        Assert.False(SessionLocalState.FoldingGroup(sessions.Take(8).ToArray(), expanded: false).IsOverflowing);
        Assert.Empty(SessionLocalState.FoldingGroup(null, expanded: false).Visible);
    }

    // MARK: - JSON / 账号隔离

    [Fact]
    public void SerializeAndLoad_RoundTripsAndToleratesOldOrBrokenJson()
    {
        var state = SessionLocalState.Empty
            .TogglingPinned("session-a")
            .TogglingArchived("session-b")
            .MarkingRead(Session("session-c", updatedAt: "2026-01-02T03:04:05Z"));
        var json = state.Serialize();
        Assert.Contains("\"pinned_ids\"", json);
        Assert.Contains("\"archived_ids\"", json);
        Assert.Contains("\"last_read_updated_at\"", json);

        var loaded = SessionLocalState.Load(json);
        Assert.Equal(new[] { "session-a" }, loaded.PinnedIds.OrderBy(id => id).ToArray());
        Assert.Equal(new[] { "session-b" }, loaded.ArchivedIds.ToArray());
        Assert.Equal("2026-01-02T03:04:05Z", loaded.LastReadFor("session-c"));

        // 老版本 JSON 只有置顶字段：不能整包丢，缺的字段退化成空表。
        var legacy = SessionLocalState.Load("{\"pinned_ids\":[\"session-a\"]}");
        Assert.True(legacy.IsPinned("session-a"));
        Assert.Empty(legacy.ArchivedIds);
        Assert.Empty(legacy.LastReadUpdatedAt);

        // 类型不对 / 空值只丢该字段，其它字段照常恢复。
        var messy = SessionLocalState.Load(
            "{\"pinned_ids\":\"oops\",\"archived_ids\":[1,null,\"  \",\"session-b\"],\"last_read_updated_at\":{\"session-c\":5,\"session-d\":\"2026-01-02T03:04:05Z\"}}");
        Assert.Empty(messy.PinnedIds);
        Assert.Equal(new[] { "session-b" }, messy.ArchivedIds.ToArray());
        Assert.Equal("2026-01-02T03:04:05Z", messy.LastReadFor("session-d"));
        Assert.Equal("", messy.LastReadFor("session-c"));

        // 整包损坏 / 根不是对象 / 空串 → 空状态，不抛异常。
        Assert.Empty(SessionLocalState.Load("{ not json").PinnedIds);
        Assert.Empty(SessionLocalState.Load("[1,2,3]").PinnedIds);
        Assert.Empty(SessionLocalState.Load("").ArchivedIds);
        Assert.Empty(SessionLocalState.Load(null).LastReadUpdatedAt);
    }

    [Fact]
    public void StorageKey_IsolatesAccountsAndFallsBackToAnonymous()
    {
        var alice = SessionLocalState.StorageKey("  示例账号甲  ");
        var bob = SessionLocalState.StorageKey("示例账号乙");
        Assert.Equal("fachuan.sessionLocal.v1.示例账号甲", alice);
        Assert.NotEqual(alice, bob);
        Assert.Equal("fachuan.sessionLocal.v1.anonymous", SessionLocalState.StorageKey("   "));
        Assert.Equal("fachuan.sessionLocal.v1.anonymous", SessionLocalState.StorageKey(null));

        // 反向断言：换账号登录读不到上一个账号的置顶/归档。
        var store = new Dictionary<string, string>(StringComparer.Ordinal);
        var aliceState = SessionLocalState.Empty.TogglingPinned("session-a").TogglingArchived("session-b");
        store[alice] = aliceState.Serialize();

        var bobLoaded = SessionLocalState.Load(store.TryGetValue(bob, out var raw) ? raw : null);
        Assert.False(bobLoaded.IsPinned("session-a"));
        Assert.False(bobLoaded.IsArchived("session-b"));
        Assert.Empty(bobLoaded.PinnedIds);
    }

    // MARK: - 全局搜索

    [Fact]
    public void Groups_UsesFixedBucketOrderAndDropsEmptyBuckets()
    {
        var result = new GlobalSearchResult
        {
            Contacts = new List<SearchResultItem> { Item(6, "示例联系人", side: "") },
            Cases = new List<SearchResultItem> { Item(2, "示例案件甲") },
            Clients = new List<SearchResultItem> { Item(1, "示例客户", side: "ours") },
            CourtSms = new List<SearchResultItem> { Item(5, "示例法院短信") },
            Contracts = new List<SearchResultItem> { Item(3, "示例合同") },
            Inbox = new List<SearchResultItem>(),
        };
        var groups = GlobalSearchModel.Groups(result, "示例");
        Assert.Equal(new[] { "clients", "cases", "contracts", "court_sms", "contacts" }, groups.Select(g => g.Key));
        Assert.Equal(new[] { "客户", "案件", "合同", "法院短信", "联系人" }, groups.Select(g => g.Title));
        // 空的 inbox 组不出现（侧栏不摆空标题）。
        Assert.DoesNotContain(groups, group => group.Key == "inbox");
        Assert.Equal(5, groups.Sum(group => group.Items.Count));
        // 未命中查询词的服务端命中也不能被丢掉：只排序不筛选。
        Assert.Equal(1, groups[0].Items[0].Item.Id);
    }

    [Fact]
    public void Groups_ReturnsNothingForEmptyOrBlankQuery()
    {
        var result = new GlobalSearchResult { Cases = new List<SearchResultItem> { Item(2, "示例案件甲") } };
        Assert.Empty(GlobalSearchModel.Groups(result, ""));
        Assert.Empty(GlobalSearchModel.Groups(result, "   "));
        Assert.Empty(GlobalSearchModel.Groups(result, null));
        Assert.Empty(GlobalSearchModel.Groups(null, "示例"));
    }

    [Fact]
    public void Groups_RanksExactPrefixSubstringThenSubtitleHits()
    {
        var result = new GlobalSearchResult
        {
            Cases = new List<SearchResultItem>
            {
                Item(10, "关于示例案件的通知"),      // 标题子串
                Item(11, "示例案件"),               // 标题完全相同
                Item(12, "示例案件台账"),            // 标题前缀
                Item(13, "其他卷宗", "示例案件说明"),  // 只有副标题命中
                Item(14, "没有任何命中的标题"),        // 服务端别的字段命中
            },
        };
        var group = Assert.Single(GlobalSearchModel.Groups(result, "示例案件"));
        Assert.Equal(new long[] { 11, 12, 10, 13, 14 }, group.Items.Select(hit => hit.Item.Id));
    }

    [Fact]
    public void Groups_ComputesCaseInsensitiveHighlightSpans()
    {
        var result = new GlobalSearchResult
        {
            Cases = new List<SearchResultItem> { Item(2, "Alpha 示例Case 卷宗", "副标题 case 命中") },
        };
        var hit = Assert.Single(Assert.Single(GlobalSearchModel.Groups(result, "CASE")).Items);
        Assert.Equal(8, hit.TitleMatchStart);
        Assert.Equal(4, hit.TitleMatchLength);
        Assert.Equal("Case", hit.Item.Title.Substring(hit.TitleMatchStart, hit.TitleMatchLength));
        Assert.Equal(4, hit.SubtitleMatchStart);
        Assert.Equal(4, hit.SubtitleMatchLength);
        Assert.True(hit.HasTitleMatch);
        Assert.True(hit.HasSubtitleMatch);

        // 反向断言：没命中就没有区间（界面据 Start = -1 不画高亮）。
        var noHit = Assert.Single(Assert.Single(GlobalSearchModel.Groups(result, "示例")).Items);
        Assert.Equal(-1, noHit.SubtitleMatchStart);
        Assert.Equal(0, noHit.SubtitleMatchLength);
        Assert.False(noHit.HasSubtitleMatch);
        Assert.Equal(6, noHit.TitleMatchStart);
        Assert.Equal(2, noHit.TitleMatchLength);
    }

    [Fact]
    public void Groups_ClampsLimitAndTruncatesOverlongQuery()
    {
        var items = Enumerable.Range(1, 12).Select(i => Item(i, $"示例案件{i:00}")).ToList();
        var result = new GlobalSearchResult { Cases = items };

        Assert.Equal(GlobalSearchModel.DefaultLimit, Assert.Single(GlobalSearchModel.Groups(result, "示例")).Items.Count);
        Assert.Equal(GlobalSearchModel.MaxLimit, GlobalSearchModel.ClampLimit(99));
        Assert.Equal(GlobalSearchModel.MinLimit, GlobalSearchModel.ClampLimit(0));
        Assert.Equal(GlobalSearchModel.MinLimit, GlobalSearchModel.ClampLimit(-5));
        // 夹取后每组上限 10 条：12 条里只取前 10 条。
        Assert.Equal(10, Assert.Single(GlobalSearchModel.Groups(result, "示例", 99)).Items.Count);
        Assert.Single(Assert.Single(GlobalSearchModel.Groups(result, "示例", 0)).Items);

        var overlong = new string('甲', 120);
        var truncated = GlobalSearchModel.NormalizeQuery(overlong);
        Assert.Equal(GlobalSearchModel.MaxQueryLength, truncated.Length);
        Assert.Equal("", GlobalSearchModel.NormalizeQuery("   "));
        // 超长查询按 MaxQueryLength 截断后参与分组：与把截断结果直接传进去结果一致。
        Assert.Equal(
            GlobalSearchModel.Groups(result, truncated, 10).Sum(group => group.Items.Count),
            GlobalSearchModel.Groups(result, overlong, 10).Sum(group => group.Items.Count));

        // 超长查询的截断点落在代理对前时不切半个 emoji。
        var surrogate = new string('甲', GlobalSearchModel.MaxQueryLength - 1) + "😀尾";
        var normalized = GlobalSearchModel.NormalizeQuery(surrogate);
        Assert.Equal(GlobalSearchModel.MaxQueryLength - 1, normalized.Length);
        Assert.DoesNotContain(normalized, ch => char.IsHighSurrogate(ch));
        Assert.DoesNotContain(normalized, ch => char.IsLowSurrogate(ch));
    }

    private static string[] Ids(IReadOnlyList<AgentSession> sessions) =>
        sessions.Select(session => session.SessionId).ToArray();
}
