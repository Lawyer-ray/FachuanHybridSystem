using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class SessionSearchTests
{
    private static AgentSession S(string id, string title, string? scope = null, string? updated = null, string? state = null) => new()
    {
        SessionId = id,
        Title = title,
        ScopeName = scope,
        UpdatedAt = updated ?? "",
        TaskState = state,
    };

    private static readonly DateTime Now = new(2026, 12, 22, 12, 0, 0, DateTimeKind.Local);

    [Fact]
    public void Rank_EmptyQuery_ReturnsAllInOriginalOrder()
    {
        var sessions = new[] { S("a", "Alpha"), S("b", "Beta"), S("c", "Gamma") };
        var hits = SessionSearch.Rank(sessions, "  ", Now);
        Assert.Equal(new[] { "a", "b", "c" }, hits.Select(h => h.Session.SessionId).ToArray());
        Assert.All(hits, h => Assert.Equal(-1, h.TitleMatchStart));
    }

    [Fact]
    public void Rank_ExactTitleBeatsPrefixBeatsSubstring()
    {
        var sessions = new[]
        {
            S("sub", "我的测试会话"),
            S("pre", "测试会话一"),
            S("exact", "测试"),
        };
        var hits = SessionSearch.Rank(sessions, "测试", Now);
        Assert.Equal("exact", hits[0].Session.SessionId);
        Assert.Equal("pre", hits[1].Session.SessionId);
        Assert.Equal("sub", hits[2].Session.SessionId);
    }

    [Fact]
    public void Rank_MultiToken_RequiresAllTokens()
    {
        var sessions = new[]
        {
            S("both", "合同审查 二审"),
            S("one", "合同起草"),
        };
        var hits = SessionSearch.Rank(sessions, "合同 二审", Now);
        Assert.Single(hits);
        Assert.Equal("both", hits[0].Session.SessionId);
    }

    [Fact]
    public void Rank_ScopeNameMatches()
    {
        var sessions = new[]
        {
            S("a", "未命名会话", scope: "张三诉李四合同纠纷"),
            S("b", "其他"),
        };
        var hits = SessionSearch.Rank(sessions, "合同纠纷", Now);
        Assert.Single(hits);
        Assert.Equal("a", hits[0].Session.SessionId);
        Assert.Equal(-1, hits[0].TitleMatchStart);
    }

    [Fact]
    public void Rank_AcronymMatchesWordInitials()
    {
        var sessions = new[]
        {
            S("a", "Fachuan Bot 维护"),
            S("b", "完全无关"),
        };
        var hits = SessionSearch.Rank(sessions, "fb", Now);
        Assert.Single(hits);
        Assert.Equal("a", hits[0].Session.SessionId);
        Assert.True(hits[0].TitleMatchStart >= 0);
    }

    [Fact]
    public void Rank_MatchSpanPointsAtMatchedSubstring()
    {
        var sessions = new[] { S("a", "民法典合同编解释") };
        var hits = SessionSearch.Rank(sessions, "合同", Now);
        Assert.Single(hits);
        Assert.Equal(3, hits[0].TitleMatchStart);
        Assert.Equal(2, hits[0].TitleMatchLength);
        Assert.Equal("合同", hits[0].Session.Title.Substring(hits[0].TitleMatchStart, hits[0].TitleMatchLength));
    }

    [Fact]
    public void Rank_RecencyAndRunningBonusBreakTies()
    {
        var sessions = new[]
        {
            S("old", "案件", updated: "2026-10-01T00:00:00+08:00"),
            S("new", "案件", updated: "2026-12-22T09:00:00+08:00"),
            S("run", "案件", updated: "2026-10-01T00:00:00+08:00", state: "running"),
        };
        var hits = SessionSearch.Rank(sessions, "案件", Now);
        Assert.Equal("new", hits[0].Session.SessionId);
        // running bonus (4) beats a stale session, but recency (10) beats running.
        Assert.Equal("run", hits[1].Session.SessionId);
        Assert.Equal("old", hits[2].Session.SessionId);
    }

    [Fact]
    public void Rank_QueuedCountsAsActive_WhilePendingGetsNoBonus()
    {
        var sessions = new[]
        {
            S("plain", "案件", updated: "2026-10-01T00:00:00+08:00"),
            S("queued", "案件", updated: "2026-10-01T00:00:00+08:00", state: "queued"),
            S("pending", "案件", updated: "2026-10-01T00:00:00+08:00", state: "pending"),
        };
        var hits = SessionSearch.Rank(sessions, "案件", Now);
        // queued carries the running bonus; pending (not in the backend enum) does not.
        Assert.Equal("queued", hits[0].Session.SessionId);
        Assert.Equal(new[] { "plain", "pending" }, hits.Skip(1).Select(h => h.Session.SessionId).ToArray());
    }

    [Theory]
    [InlineData("queued", true)]
    [InlineData("running", true)]
    [InlineData("pending", false)]
    [InlineData("succeeded", false)]
    [InlineData("failed", false)]
    [InlineData("cancelled", false)]
    [InlineData("", false)]
    [InlineData(null, false)]
    public void AgentTaskState_IsActive_MatchesBackendEnum(string? state, bool expected)
    {
        Assert.Equal(expected, AgentTaskState.IsActive(state));
    }

    [Fact]
    public void Rank_NoMatches_ReturnsEmpty()
    {
        var sessions = new[] { S("a", "合同审查"), S("b", "起诉状") };
        Assert.Empty(SessionSearch.Rank(sessions, "不存在的关键词", Now));
    }

    [Fact]
    public void Rank_CaseInsensitiveAndCjk()
    {
        var sessions = new[] { S("a", "Contract Review 合同"), S("b", "合同起草") };
        var hits = SessionSearch.Rank(sessions, "contract", Now);
        Assert.Single(hits);
        Assert.Equal("a", hits[0].Session.SessionId);
        var cjk = SessionSearch.Rank(sessions, "起草", Now);
        Assert.Single(cjk);
        Assert.Equal("b", cjk[0].Session.SessionId);
    }

    [Fact]
    public void Rank_WordBoundaryScoresHigherThanMidWord()
    {
        var sessions = new[]
        {
            S("mid", "Xrevisedcontract"),
            S("boundary", "draft contract review"),
        };
        var hits = SessionSearch.Rank(sessions, "contract", Now);
        Assert.Equal("boundary", hits[0].Session.SessionId);
    }
}
