namespace Fachuan.Core;

/// <summary>Outcome of a Web bridge tokenUpdate after the candidate tokens were verified.</summary>
public enum WebTokenUpdateAction
{
    /// <summary>Do not persist the candidate tokens (bad identity, inactive account, logged out).</summary>
    Reject,
    /// <summary>Verified identity matches the native account: save tokens and push cookies only.</summary>
    SameAccount,
    /// <summary>Verified identity differs: rebuild native clients / clear old account state, then use the new pair.</summary>
    SwitchAccount,
}

/// <summary>
/// Pure account-identity rules shared by the Windows shell (Web tokenUpdate, launch/notification
/// session activation). Kept in Core so the decisions are cross-platform unit-testable.
/// </summary>
public static class AccountIdentity
{
    /// <summary>
    /// True when two profiles denote the same account. Positive ids are authoritative; usernames
    /// are only a fallback when one side has no numeric id (never treat two empty usernames as equal).
    /// </summary>
    public static bool SameAccount(LawyerUser? current, LawyerUser? incoming)
    {
        if (current == null || incoming == null) return false;
        if (current.Id is > 0 && incoming.Id is > 0) return current.Id == incoming.Id;
        var a = (current.Username ?? "").Trim();
        var b = (incoming.Username ?? "").Trim();
        return a.Length > 0 && string.Equals(a, b, StringComparison.OrdinalIgnoreCase);
    }

    /// <summary>
    /// Decide what a verified Web tokenUpdate means for the signed-in native shell.
    /// A logged-out shell or a disabled account must never be switched into implicitly.
    /// </summary>
    public static WebTokenUpdateAction DecideWebTokenUpdate(LawyerUser? current, LawyerUser? verifiedIncoming)
    {
        if (current == null || verifiedIncoming == null) return WebTokenUpdateAction.Reject;
        if (verifiedIncoming.IsActive == false) return WebTokenUpdateAction.Reject;
        return SameAccount(current, verifiedIncoming)
            ? WebTokenUpdateAction.SameAccount
            : WebTokenUpdateAction.SwitchAccount;
    }

    /// <summary>
    /// A session id from a notification/launch payload may only be selected when it is a strict
    /// UUID AND exists in the current account's loaded session list. Prevents both path traversal
    /// (C-17) and cross-account jumps via forged/stale toast payloads.
    /// </summary>
    public static bool IsSelectableSession(string? sessionId, IEnumerable<AgentSession>? knownSessions)
    {
        if (!LaunchArguments.IsValidSessionId(sessionId) || knownSessions == null) return false;
        foreach (var session in knownSessions)
        {
            if (string.Equals(session.SessionId, sessionId, StringComparison.Ordinal)) return true;
        }
        return false;
    }
}
