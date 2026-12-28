using System.Text.Json;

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

    /// <summary>
    /// Per-account local session prefs (pin / archive / read marks) as stored JSON; empty when no
    /// account is bound. Snapshot only — the live value lives in <see cref="SessionLocalState"/>.
    /// </summary>
    public string LocalStateJson { get; init; } = "";

    /// <summary>Active sidebar quick filter (<see cref="SessionQuickFilter"/>); empty = 最近.</summary>
    public string QuickFilter { get; init; } = "";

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
        nameof(SessionSidebarState.LocalStateJson),
        nameof(SessionSidebarState.QuickFilter),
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
            || state.ScopeOptions.Count > 0
            || state.LocalStateJson.Length > 0
            || state.QuickFilter.Length > 0;
    }

    /// <summary>
    /// Whether the sidebar still needs a reset before showing the login gate / entering main for
    /// another account: true when the store was swapped or any per-account field is non-empty.
    /// </summary>
    public static bool NeedsClear(SessionSidebarState? state, bool storeSwapped) =>
        storeSwapped || HasResidualData(state);
}

/// <summary>
/// The single on-disk envelope for <see cref="SessionLocalState"/> (pin / archive / read marks).
/// One file (<see cref="FileName"/>) holds one entry per account under
/// <see cref="SessionLocalState.StorageKey"/> so switching accounts on the same machine can never
/// read the previous account's pins/archives. Pure string in / string out: the Shell only does the
/// File IO (audit R1 T1 pattern, same split as <see cref="SidebarResetPolicy"/>).
/// </summary>
public static class SessionLocalStateFile
{
    /// <summary>File name inside <see cref="AppPaths.DataDirectory"/>.</summary>
    public const string FileName = "session-local.json";

    /// <summary>
    /// Reads one account's entry. A missing / corrupt envelope, a missing account key or a bad
    /// entry all fall back to <see cref="SessionLocalState.Empty"/> — never to another account's
    /// entry, and never throwing.
    /// </summary>
    public static SessionLocalState LoadForAccount(string? fileJson, string? accountKey)
    {
        var key = SessionLocalState.StorageKey(accountKey);
        try
        {
            if (string.IsNullOrWhiteSpace(fileJson)) return SessionLocalState.Empty;
            using var document = JsonDocument.Parse(fileJson);
            if (document.RootElement.ValueKind != JsonValueKind.Object) return SessionLocalState.Empty;
            if (!document.RootElement.TryGetProperty(key, out var entry)) return SessionLocalState.Empty;
            if (entry.ValueKind == JsonValueKind.String) return SessionLocalState.Load(entry.GetString());
            return entry.ValueKind == JsonValueKind.Object ? SessionLocalState.Load(entry.GetRawText()) : SessionLocalState.Empty;
        }
        catch (JsonException)
        {
            return SessionLocalState.Empty;
        }
    }

    /// <summary>
    /// Writes one account's entry into the envelope, leaving every other account's entry byte-
    /// identical. A corrupt envelope is replaced by one holding only this account.
    /// </summary>
    public static string SaveForAccount(string? fileJson, string? accountKey, SessionLocalState state)
    {
        var key = SessionLocalState.StorageKey(accountKey);
        var entries = ReadEntries(fileJson);
        entries[key] = (state ?? SessionLocalState.Empty).Serialize();
        using var stream = new MemoryStream();
        using (var writer = new Utf8JsonWriter(stream))
        {
            writer.WriteStartObject();
            foreach (var pair in entries.OrderBy(p => p.Key, StringComparer.Ordinal))
            {
                // An unparsable sibling entry must not sink the whole file: drop just that one.
                JsonDocument parsed;
                try
                {
                    parsed = JsonDocument.Parse(pair.Value);
                }
                catch (JsonException)
                {
                    continue;
                }
                using (parsed)
                {
                    writer.WritePropertyName(pair.Key);
                    parsed.RootElement.WriteTo(writer);
                }
            }
            writer.WriteEndObject();
        }
        return System.Text.Encoding.UTF8.GetString(stream.ToArray());
    }

    private static Dictionary<string, string> ReadEntries(string? fileJson)
    {
        var entries = new Dictionary<string, string>(StringComparer.Ordinal);
        if (string.IsNullOrWhiteSpace(fileJson)) return entries;
        try
        {
            using var document = JsonDocument.Parse(fileJson);
            if (document.RootElement.ValueKind != JsonValueKind.Object) return entries;
            foreach (var property in document.RootElement.EnumerateObject())
            {
                var raw = property.Value.ValueKind switch
                {
                    JsonValueKind.Object => property.Value.GetRawText(),
                    JsonValueKind.String => property.Value.GetString() ?? "",
                    _ => "",
                };
                if (raw.Trim().Length > 0) entries[property.Name] = raw;
            }
        }
        catch (JsonException)
        {
            entries.Clear();
        }
        return entries;
    }
}
