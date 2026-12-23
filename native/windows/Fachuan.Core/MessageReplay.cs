namespace Fachuan.Core;

/// <summary>Replay actions exposed by backend regenerate.py (regenerate / continue).</summary>
public enum ReplayMode { Regenerate, Continue }

/// <summary>
/// Pure gate for the Windows regenerate/continue action. Mirrors the backend contract in
/// backend/apps/agent/services/chat/regenerate.py: mark_superseded() only flags rows of the
/// target's (turn_no, lane), later turns and sibling lanes stay visible, and the new answer is
/// appended at the end. The Windows client truncates locally from the prompting user row
/// (CopilotStore.RegenerateAsync), so only the final single-lane assistant of the final turn is
/// safe to replay without the two sides diverging on reload.
/// </summary>
public static class MessageReplay
{
    public static bool TryParseMode(string? mode, out ReplayMode value)
    {
        switch ((mode ?? "").Trim().ToLowerInvariant())
        {
            case "continue":
                value = ReplayMode.Continue;
                return true;
            case "regenerate":
                value = ReplayMode.Regenerate;
                return true;
            default:
                value = ReplayMode.Regenerate;
                return false;
        }
    }

    /// <summary>Finds the persisted assistant message by id and checks the replay gate.</summary>
    public static bool CanStart(IReadOnlyList<CopilotMessage> messages, long fromMessageId, ReplayMode mode)
    {
        if (messages is null) return false;
        for (var i = 0; i < messages.Count; i++)
        {
            if (messages[i].ServerId == fromMessageId)
            {
                return CanStart(messages, i, mode);
            }
        }
        return false;
    }

    /// <summary>
    /// True only when replaying <paramref name="index"/> cannot make the local transcript disagree
    /// with the server after a reload: persisted non-streaming assistant, state allows the mode,
    /// no user/assistant rows after it (old turn or sibling lane), no sibling assistant before it
    /// in the same turn, and no other-lane tool rows in the same turn.
    /// </summary>
    public static bool CanStart(IReadOnlyList<CopilotMessage> messages, int index, ReplayMode mode)
    {
        if (messages is null || index < 0 || index >= messages.Count) return false;
        var target = messages[index];
        if (target.Role != MessageRole.Assistant || target.ServerId == null || target.Streaming) return false;
        // Backend regenerate.py rejects the synthesis summary row with regenerate_synthesis; hide
        // the action up front instead of letting the click fail with a server-side hint.
        if (string.Equals(target.AgentKind, "synthesis", StringComparison.Ordinal)) return false;
        if (mode == ReplayMode.Regenerate)
        {
            if (!MessageActions.CanRegenerate(target)) return false;
        }
        else
        {
            if (!MessageActions.CanContinue(target)) return false;
            // Backend resolve_target rejects continue on an empty prefix ("续写需要一条已有正文的回答").
            if (string.IsNullOrWhiteSpace(target.Content)) return false;
        }

        var targetLane = target.AgentKind ?? "";
        // A live streaming bubble has no AgentKind yet (StreamAccumulator only learns it from the
        // done frame), while its tool rows are tagged with the backend kind. When the target has no
        // lane, all named tool rows in this turn must agree on one lane (single-lane turn); two
        // different named lanes mean a multi-lane turn we cannot safely truncate.
        var inferredLane = "";
        var sawEmptyLane = false;

        bool LaneCompatible(string rowLane)
        {
            if (rowLane.Length == 0)
            {
                // Backend _mark_superseded_sync filters by exact agent_kind when the lane is
                // non-empty, so an unlabelled tool row (context_compaction / legacy) in the same
                // turn is NOT superseded and would reappear after a reload once the client
                // truncated it locally. Only allow empty-lane tool rows when the target itself
                // has no lane (the backend then matches agent_kind="").
                if (targetLane.Length > 0 || inferredLane.Length > 0) return false;
                sawEmptyLane = true;
                return true;
            }
            if (targetLane.Length > 0) return rowLane == targetLane;
            // A target without a lane plus both empty and named tool rows in the same turn is
            // ambiguous regardless of order: the persisted target may be legacy (lane "") or a
            // live bubble that will persist with the named lane. Either way the backend's exact
            // (turn_no, agent_kind) filter leaves one of the two groups visible after reload.
            if (sawEmptyLane) return false;
            if (inferredLane.Length == 0)
            {
                inferredLane = rowLane;
                return true;
            }
            return rowLane == inferredLane;
        }

        // Anything that is not a tool row after the target belongs to a later turn or a sibling
        // lane. mark_superseded matches turn_no + lane exactly, so the server keeps it visible.
        for (var i = index + 1; i < messages.Count; i++)
        {
            var row = messages[i];
            if (row.Role != MessageRole.Tool) return false;
            if (!LaneCompatible(row.AgentKind ?? "")) return false;
        }
        // In the same turn, only the target may be an assistant; another assistant is a multi-lane
        // sibling that the backend leaves visible while the client would truncate it. Tool rows
        // before the assistant (history order) must belong to the same lane too.
        for (var i = index - 1; i >= 0; i--)
        {
            var row = messages[i];
            if (row.Role == MessageRole.User) break;
            if (row.Role == MessageRole.Assistant) return false;
            if (row.Role != MessageRole.Tool) return false;
            if (!LaneCompatible(row.AgentKind ?? "")) return false;
        }
        return true;
    }
}
