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
    public const string ChatGroup = "chat";
    public const string ApprovalGroup = "approvals";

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

/// <summary>
/// C-24: fixed generic notification copy shared by the Shell. Never interpolate tool names,
/// session titles, case names, file paths, error details or any other user/agent metadata
/// into system notifications (aligned with Android NotifyPolicy and Apple AppNoticeCopy).
/// </summary>
public static class ToastCopy
{
    public const string ApprovalTitle = "需要你的审批";
    public const string ApprovalBody = "有一项操作等待你确认，打开法穿查看。";
    public const string ChatTitle = "法穿SI Copilot";
    public const string ChatCompletedBody = "本轮回答已生成完成。";
    public const string ChatFailedBody = "本轮回答未完成。";
    public const string ChatInterruptedBody = "本轮回答已中断。";
}
