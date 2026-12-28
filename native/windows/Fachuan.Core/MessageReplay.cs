namespace Fachuan.Core;

/// <summary>Replay actions exposed by backend regenerate.py (regenerate / continue).</summary>
public enum ReplayMode { Regenerate, Continue }

/// <summary>
/// Pure gate for the Windows regenerate/continue action. Mirrors the backend contract in
/// backend/apps/agent/services/chat/regenerate.py: mark_superseded() only flags rows of the
/// target's (turn_no, lane), later turns and sibling lanes stay visible, and the new answer is
/// appended at the end. <see cref="CanStart(IReadOnlyList{CopilotMessage}, int, ReplayMode)"/> is
/// the conservative single-lane gate the Shell switches consult;
/// <see cref="CanStartLane(IReadOnlyList{CopilotMessage}, int, ReplayMode, out string)"/> is what
/// <see cref="CopilotStore.RegenerateAsync"/> uses, because the store truncates only the replayed
/// lane's rows and sends that lane on the wire.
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
    /// in the same turn, and no other-lane tool rows in the same turn. This is the conservative
    /// single-lane gate the Shell switches use; the store replays through
    /// <see cref="CanStartLane"/>, which additionally allows one lane of a final multi-lane turn.
    /// </summary>
    public static bool CanStart(IReadOnlyList<CopilotMessage> messages, int index, ReplayMode mode)
    {
        if (!CanStartTarget(messages, index, mode)) return false;
        var targetLane = messages[index].AgentKind ?? "";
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

    /// <summary>
    /// Lane-aware replay gate for <see cref="CopilotStore.RegenerateAsync"/>: the backend
    /// mark_superseded matches (turn_no, agent_kind) exactly, and the store now drops only the
    /// target lane's rows locally, so a final multi-lane turn can be replayed one lane at a time.
    /// Still rejected: an older turn (any user row after the target), a synthesis row anywhere in
    /// the turn, a target whose lane cannot be determined, and unlabelled tool rows (legacy /
    /// compaction) mixed into a named-lane turn. <paramref name="laneAgent"/> is the lane to scope
    /// the replay to (empty = the legacy unlabelled lane).
    /// </summary>
    public static bool CanStartLane(IReadOnlyList<CopilotMessage> messages, int index, ReplayMode mode, out string laneAgent)
    {
        laneAgent = "";
        if (!CanStartTarget(messages, index, mode)) return false;
        // A user row after the target means an older turn: the server would leave the newer turn
        // visible while the client already dropped it.
        for (var i = index + 1; i < messages.Count; i++)
        {
            if (messages[i].Role == MessageRole.User) return false;
        }
        var turnStart = index;
        while (turnStart > 0 && messages[turnStart - 1].Role != MessageRole.User) turnStart--;
        var targetLane = (messages[index].AgentKind ?? "").Trim();
        if (string.Equals(targetLane, "synthesis", StringComparison.Ordinal)) return false;
        for (var i = turnStart; i < messages.Count; i++)
        {
            var row = messages[i];
            if (row.Role == MessageRole.User || i == index) continue;
            var lane = (row.AgentKind ?? "").Trim();
            // Backend regenerate.py rejects the synthesis summary row; a synthesis row anywhere in
            // the turn means the turn's answers are summarised, so no lane of it may be replayed.
            if (row.Role == MessageRole.Assistant && string.Equals(lane, "synthesis", StringComparison.Ordinal)) return false;
            if (row.Role == MessageRole.Assistant)
            {
                // Sibling lanes stay on both sides, but only when they are labelled and distinct
                // from the target: an unlabelled or duplicate sibling makes the lane ambiguous.
                if (lane.Length == 0 || lane == targetLane) return false;
                continue;
            }
            if (row.Role != MessageRole.Tool) return false;
            // Unlabelled tool rows are never superseded by the backend's exact lane filter, so a
            // named-lane replay must not have them in the same turn; an unlabelled target may not
            // share its turn with named rows either (its own lane would be unknown).
            if (lane.Length == 0 ? targetLane.Length > 0 : targetLane.Length == 0) return false;
        }
        laneAgent = targetLane;
        return true;
    }

    /// <summary>
    /// Shared target checks: persisted, non-streaming assistant that allows the requested mode and
    /// is neither the synthesis summary nor an empty continue prefix.
    /// </summary>
    private static bool CanStartTarget(IReadOnlyList<CopilotMessage> messages, int index, ReplayMode mode)
    {
        if (messages is null || index < 0 || index >= messages.Count) return false;
        var target = messages[index];
        if (target.Role != MessageRole.Assistant || target.ServerId == null || target.Streaming) return false;
        // Backend regenerate.py rejects the synthesis summary row with regenerate_synthesis; hide
        // the action up front instead of letting the click fail with a server-side hint.
        if (string.Equals(target.AgentKind, "synthesis", StringComparison.Ordinal)) return false;
        if (mode == ReplayMode.Regenerate) return MessageActions.CanRegenerate(target);
        if (!MessageActions.CanContinue(target)) return false;
        // Backend resolve_target rejects continue on an empty prefix ("续写需要一条已有正文的回答").
        return !string.IsNullOrWhiteSpace(target.Content);
    }
}
