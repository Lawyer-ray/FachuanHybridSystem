namespace Fachuan.Core;

/// <summary>
/// Snapshot of the per-account UI state held by the session sidebar (sessions, active selection,
/// search box text/query, filtered-empty announce latch, user badge, scope menu options).
/// Pure data so "what must be wiped on logout / account switch" is unit-testable on Linux
/// (audit R1 T1).
/// </summary>
public sealed record SessionSidebarState
{
    public IReadOnlyList<AgentSession> Sessions { get; init; } = Array.Empty<AgentSession>();
    public string? ActiveSessionId { get; init; }
    public string SearchQuery { get; init; } = "";
    public string SearchBoxText { get; init; } = "";
    public bool AnnouncedFilteredEmpty { get; init; }
    public string UserName { get; init; } = "";
    public string UserInitial { get; init; } = "";
    public IReadOnlyList<ScopeOption> ScopeOptions { get; init; } = Array.Empty<ScopeOption>();

    /// <summary>Fresh, empty sidebar state (no sessions, no query, blank badge, no scope menu).</summary>
    public static SessionSidebarState Empty => new();
}

/// <summary>
/// The single place that defines which sidebar fields are wiped on logout / account switch
/// (audit R1 T1). <c>SessionSidebarView.ResetForAccountSwitch()</c> applies the returned state and
/// <c>SidebarResetPolicyTests</c> asserts every field of <see cref="SessionSidebarState"/> is cleared
/// (a field added later without a reset entry fails that test instead of leaking into the next
/// account's first frame).
/// </summary>
public static class SidebarResetPolicy
{
    /// <summary>Every sidebar field that must be empty after logout / account switch.</summary>
    public static readonly IReadOnlyList<string> ClearedSidebarFields = new[]
    {
        nameof(SessionSidebarState.Sessions),
        nameof(SessionSidebarState.ActiveSessionId),
        nameof(SessionSidebarState.SearchQuery),
        nameof(SessionSidebarState.SearchBoxText),
        nameof(SessionSidebarState.AnnouncedFilteredEmpty),
        nameof(SessionSidebarState.UserName),
        nameof(SessionSidebarState.UserInitial),
        nameof(SessionSidebarState.ScopeOptions),
    };

    /// <summary>Empty-list hint shown immediately after the reset (no query → plain "暂无会话").</summary>
    public const string EmptyHintAfterReset = "暂无会话";

    /// <summary>
    /// Returns the wiped sidebar state. Rebuilt from <see cref="SessionSidebarState.Empty"/> rather
    /// than mutating the input so a field added later cannot silently keep the old account's value.
    /// </summary>
    public static SessionSidebarState ResetForAccountSwitch(SessionSidebarState? current) =>
        SessionSidebarState.Empty;

    /// <summary>True when any per-account sidebar field still carries data (a visible leak).</summary>
    public static bool HasResidualData(SessionSidebarState? state)
    {
        if (state is null) return false;
        return state.Sessions.Count > 0
            || state.ActiveSessionId != null
            || state.SearchQuery.Length > 0
            || state.SearchBoxText.Length > 0
            || state.AnnouncedFilteredEmpty
            || state.UserName.Length > 0
            || state.UserInitial.Length > 0
            || state.ScopeOptions.Count > 0;
    }

    /// <summary>
    /// Whether the sidebar still needs a reset before showing the login gate / entering main for
    /// another account: true when the store was swapped or any per-account field is non-empty.
    /// </summary>
    public static bool NeedsClear(SessionSidebarState? state, bool storeSwapped) =>
        storeSwapped || HasResidualData(state);
}
