namespace Fachuan.Core;

/// <summary>
/// Deterministic toast Tag values per session/approval. Windows caps AppNotification.Tag at
/// 16 characters; a fixed tag makes a second session's completion replace the first toast in the
/// notification center, so hash the id into a short stable tag under a kind prefix. Groups stay
/// fixed ("chat"/"approvals") so "clear on focus" can still remove everything with
/// RemoveByGroupAsync.
/// </summary>
public static class ToastIdentity
{
    public const int MaxTagLength = 16;

    public static string ChatTag(string? sessionId) => Derive("c-", sessionId, "chat-done");
    public static string ApprovalTag(string? approvalId) => Derive("a-", approvalId, "approval");
    public static string ChatGroup => "chat";
    public static string ApprovalGroup => "approvals";

    private static string Derive(string prefix, string? id, string fallback)
    {
        var key = (id ?? "").Trim();
        if (key.Length == 0) return fallback;
        // FNV-1a 32-bit (deterministic across processes; string.GetHashCode is randomized).
        uint hash = 2166136261;
        foreach (var ch in key)
        {
            hash ^= ch;
            hash *= 16777619;
        }
        var tag = prefix + hash.ToString("x8");
        return tag.Length <= MaxTagLength ? tag : tag[..MaxTagLength];
    }
}
