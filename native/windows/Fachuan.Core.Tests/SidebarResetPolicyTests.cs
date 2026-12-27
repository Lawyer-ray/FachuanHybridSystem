using System.Reflection;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Audit R1 T1: logging out / switching accounts must wipe every piece of per-account sidebar
/// state so the next account's first frame can never flash the previous account's session titles,
/// search query or user badge. Pure Core policy: SessionSidebarView.ResetForAccountSwitch()
/// applies this state on the Shell side.
/// </summary>
public class SidebarResetPolicyTests
{
    private static SessionSidebarState DirtyState() => new()
    {
        Sessions = new[]
        {
            new AgentSession { SessionId = "s-1", Title = "示例甲公司合同审查" },
            new AgentSession { SessionId = "s-2", Title = "(2026)示例民初1号" },
        },
        ActiveSessionId = "s-1",
        SearchQuery = "示例",
        SearchBoxText = "示例 ",
        AnnouncedFilteredEmpty = true,
        UserName = "示例自然人",
        UserInitial = "示",
        ScopeOptions = new[]
        {
            new ScopeOption { Id = "case:1", Kind = "case", Name = "示例案件" },
            new ScopeOption { Id = "contract:2", Kind = "contract", Name = "示例合同" },
        },
    };

    [Fact]
    public void Reset_ClearsEveryPerAccountField()
    {
        var dirty = DirtyState();
        Assert.True(SidebarResetPolicy.HasResidualData(dirty));

        var clean = SidebarResetPolicy.ResetForAccountSwitch(dirty);
        Assert.Empty(clean.Sessions);
        Assert.Null(clean.ActiveSessionId);
        Assert.Equal("", clean.SearchQuery);
        Assert.Equal("", clean.SearchBoxText);
        Assert.False(clean.AnnouncedFilteredEmpty);
        Assert.Equal("", clean.UserName);
        Assert.Equal("", clean.UserInitial);
        Assert.Empty(clean.ScopeOptions);
        Assert.False(SidebarResetPolicy.HasResidualData(clean));
    }

    [Fact]
    public void Reset_DoesNotAliasOrMutateThePreviousState()
    {
        var dirty = DirtyState();
        var snapshot = dirty with { Sessions = dirty.Sessions.ToArray(), ScopeOptions = dirty.ScopeOptions.ToArray() };

        var clean = SidebarResetPolicy.ResetForAccountSwitch(dirty);
        // The old object is untouched (it may still be referenced by a queued UI callback).
        Assert.Equal(2, dirty.Sessions.Count);
        Assert.Equal("示例", dirty.SearchQuery);
        Assert.Equal("示例自然人", dirty.UserName);
        Assert.Equal(2, dirty.ScopeOptions.Count);
        Assert.NotSame(dirty.Sessions, clean.Sessions);
        Assert.Equal(snapshot.Sessions.Select(s => s.SessionId), dirty.Sessions.Select(s => s.SessionId));
    }

    [Fact]
    public void EveryStateField_IsCoveredByTheResetPolicy()
    {
        // Guard for future fields: adding a property to SessionSidebarState without listing it in
        // ClearedSidebarFields (and clearing it in ResetForAccountSwitch) fails here instead of
        // silently leaking into the next account's sidebar.
        var props = typeof(SessionSidebarState)
            .GetProperties(BindingFlags.Public | BindingFlags.Instance)
            .Select(p => p.Name)
            .OrderBy(n => n, StringComparer.Ordinal)
            .ToList();
        Assert.Equal(
            props,
            SidebarResetPolicy.ClearedSidebarFields.OrderBy(n => n, StringComparer.Ordinal).ToList());
        Assert.Equal(props.Count, SidebarResetPolicy.ClearedSidebarFields.Distinct().Count());

        // Every listed field must actually be empty on the reset state (value semantics).
        var clean = SidebarResetPolicy.ResetForAccountSwitch(DirtyState());
        foreach (var name in SidebarResetPolicy.ClearedSidebarFields)
        {
            var value = typeof(SessionSidebarState).GetProperty(name)!.GetValue(clean);
            switch (value)
            {
                case null:
                    break;
                case string s:
                    Assert.Equal("", s);
                    break;
                case bool b:
                    Assert.False(b);
                    break;
                case System.Collections.ICollection c:
                    Assert.True(c.Count == 0, $"{name} should be empty after reset, has {c.Count} items");
                    break;
                default:
                    Assert.Fail($"{name} reset value has unexpected type {value.GetType().Name}");
                    break;
            }
        }
    }

    [Fact]
    public void NeedsClear_TrueWhenStoreSwappedOrResidualData()
    {
        Assert.False(SidebarResetPolicy.NeedsClear(null, storeSwapped: false));
        Assert.False(SidebarResetPolicy.NeedsClear(SessionSidebarState.Empty, storeSwapped: false));
        Assert.True(SidebarResetPolicy.NeedsClear(SessionSidebarState.Empty, storeSwapped: true));
        Assert.True(SidebarResetPolicy.NeedsClear(DirtyState(), storeSwapped: false));
    }

    [Fact]
    public void EmptyHint_MatchesTheQuerylessEmptyState()
    {
        // After reset there is no query, so the sidebar shows the plain "暂无会话" hint (never
        // the previous account's "没有匹配“…”的会话" text, which would leak the search term).
        Assert.Equal("暂无会话", SidebarResetPolicy.EmptyHintAfterReset);
        Assert.Equal("", SessionSidebarState.Empty.SearchQuery);
    }

    [Fact]
    public void Shell_LogoutAndShowLogin_ResetTheSidebar()
    {
        // Source guard (same pattern as ArchitectureBoundaryTests): both the log-out finally
        // path and ShowLogin must call the single reset entry point, and the sidebar must
        // implement it via the Core policy.
        var root = RepoRoot();
        var mainCs = File.ReadAllText(Path.Combine(root, "native", "windows", "Fachuan.Shell", "MainWindow.xaml.cs"));
        var sidebarCs = File.ReadAllText(Path.Combine(root, "native", "windows", "Fachuan.Shell", "Views", "SessionSidebarView.xaml.cs"));

        var showLogin = MethodBody(mainCs, "private void ShowLogin()");
        Assert.Contains("SidebarView.ResetForAccountSwitch()", showLogin);

        var logout = MethodBody(mainCs, "private async Task LogoutAsync()");
        Assert.Contains("SidebarView.ResetForAccountSwitch()", logout);
        // Must run even when the rebuild fails, so it lives in the finally block.
        var finallyIdx = logout.IndexOf("finally", StringComparison.Ordinal);
        Assert.True(finallyIdx >= 0, "LogoutAsync lost its finally block");
        Assert.Contains("SidebarView.ResetForAccountSwitch()", logout[finallyIdx..]);

        var switchFromWeb = MethodBody(mainCs, "private bool SwitchAccountFromWeb(");
        Assert.Contains("SidebarView.ResetForAccountSwitch()", switchFromWeb);

        var resetBody = MethodBody(sidebarCs, "public void ResetForAccountSwitch()");
        Assert.Contains("SidebarResetPolicy.ResetForAccountSwitch", resetBody);
        foreach (var expected in new[] { "_allSessions", "_activeSessionId", "_searchQuery", "SearchBox.Text", "_announcedFilteredEmpty", "SetUser", "UpdateScopeOptions", "ApplyFilter" })
        {
            Assert.Contains(expected, resetBody);
        }
    }

    private static string MethodBody(string source, string signature)
    {
        var idx = source.IndexOf(signature, StringComparison.Ordinal);
        Assert.True(idx >= 0, $"method not found in source: {signature}");
        var next = source.IndexOf("\n    private ", idx + signature.Length, StringComparison.Ordinal);
        var nextPublic = source.IndexOf("\n    public ", idx + signature.Length, StringComparison.Ordinal);
        var end = (next >= 0 && (nextPublic < 0 || next < nextPublic)) ? next : nextPublic;
        return end > idx ? source[idx..end] : source[idx..];
    }

    private static string RepoRoot()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir != null)
        {
            if (File.Exists(Path.Combine(dir.FullName, "native", "windows", "Fachuan.sln")))
            {
                return dir.FullName;
            }
            dir = dir.Parent;
        }
        return "/home/huangsong/Downloads/Coding/AI/FachuanHybridSystem";
    }
}
