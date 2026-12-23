using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class MessageReplayTests
{
    private static CopilotMessage User(long id, string content = "问") => new()
    {
        Id = $"db-{id}",
        ServerId = id,
        Role = MessageRole.User,
        Content = content,
    };

    private static CopilotMessage Assistant(long id, string? lane = "pi", string content = "答", string? finish = "ok") => new()
    {
        Id = $"db-{id}",
        ServerId = id,
        Role = MessageRole.Assistant,
        Content = content,
        AgentKind = lane,
        FinishReason = finish,
    };

    private static CopilotMessage Tool(long id, string? lane = "pi") => new()
    {
        Id = $"db-{id}",
        ServerId = id,
        Role = MessageRole.Tool,
        Content = "结果",
        AgentKind = lane,
    };

    [Fact]
    public void ModeParsing_OnlyKnownModes()
    {
        Assert.True(MessageReplay.TryParseMode("regenerate", out var r) && r == ReplayMode.Regenerate);
        Assert.True(MessageReplay.TryParseMode(" CONTINUE ", out var c) && c == ReplayMode.Continue);
        Assert.False(MessageReplay.TryParseMode("delete", out _));
        Assert.False(MessageReplay.TryParseMode(null, out _));
    }

    [Fact]
    public void CanStart_LastTurnSingleLane_AllowedForItsMode()
    {
        var ok = new[] { User(1), Assistant(2, "pi", "答", "ok") };
        Assert.True(MessageReplay.CanStart(ok, 1, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(ok, 1, ReplayMode.Continue));

        var cancelled = new[] { User(1), Assistant(2, "pi", "半截", "cancelled") };
        Assert.False(MessageReplay.CanStart(cancelled, 1, ReplayMode.Regenerate));
        Assert.True(MessageReplay.CanStart(cancelled, 1, ReplayMode.Continue));

        var degraded = new[] { User(1), Assistant(2, "pi", "降级", "degraded") };
        Assert.True(MessageReplay.CanStart(degraded, 1, ReplayMode.Regenerate));
    }

    [Fact]
    public void CanStart_OldTurnAndNonAssistantOrUnknownId_Rejected()
    {
        var msgs = new[] { User(1), Assistant(2), User(3), Assistant(4), Tool(5) };
        Assert.False(MessageReplay.CanStart(msgs, 1, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(msgs, 2, ReplayMode.Regenerate));
        Assert.True(MessageReplay.CanStart(msgs, 3, ReplayMode.Regenerate));

        // By-id lookup only accepts the assistant row, never a user/tool row or unknown id.
        Assert.True(MessageReplay.CanStart(msgs, 4L, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(msgs, 1L, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(msgs, 5L, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(msgs, 99L, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(msgs, -1, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(msgs, msgs.Length, ReplayMode.Regenerate));
    }

    [Fact]
    public void CanStart_MultiLaneSameTurn_RejectedForBothLanes()
    {
        var msgs = new[] { User(1), Assistant(2, "pi"), Assistant(3, "dsh") };
        Assert.False(MessageReplay.CanStart(msgs, 1, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(msgs, 2, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(msgs, 1, ReplayMode.Continue));
    }

    [Fact]
    public void CanStart_TrailingToolRows_LaneCompatibility()
    {
        // Same lane after the assistant: superseded together with it on the server.
        var sameLane = new[] { User(1), Assistant(2, "pi"), Tool(3, "pi") };
        Assert.True(MessageReplay.CanStart(sameLane, 1, ReplayMode.Regenerate));

        // Other named lane would stay visible on the server while the client truncates it.
        var otherLane = new[] { User(1), Assistant(2, "pi"), Tool(3, "dsh") };
        Assert.False(MessageReplay.CanStart(otherLane, 1, ReplayMode.Regenerate));

        // An unlabelled tool row (context_compaction / legacy) in a named-lane turn is NOT
        // superseded by the backend (it filters by exact agent_kind) and would reappear after a
        // reload, so the gate must reject it.
        var anonymous = new[] { User(1), Assistant(2, "pi"), Tool(3, null) };
        Assert.False(MessageReplay.CanStart(anonymous, 1, ReplayMode.Regenerate));

        // Target itself has no lane: backend matches agent_kind="" and supersedes empty-lane rows.
        var allEmpty = new[] { User(1), Assistant(2, null), Tool(3, null) };
        Assert.True(MessageReplay.CanStart(allEmpty, 1, ReplayMode.Regenerate));

        // Live bubble: placeholder has no AgentKind yet, tool row is tagged with the backend kind.
        var live = new[] { User(1), Assistant(2, null), Tool(3, "pi") };
        Assert.True(MessageReplay.CanStart(live, 1, ReplayMode.Regenerate));

        // Two different named lanes around an unlabelled placeholder = ambiguous multi-lane turn.
        var ambiguous = new[] { User(1), Assistant(2, null), Tool(3, "pi"), Tool(4, "dsh") };
        Assert.False(MessageReplay.CanStart(ambiguous, 1, ReplayMode.Regenerate));

        // Mixed empty + named tool rows around an unlabelled target: ambiguous regardless of the
        // row order (legacy/compaction rows vs a live bubble that persists with the named lane).
        var emptyFirst = new[] { User(1), Assistant(2, null), Tool(3, null), Tool(4, "pi") };
        Assert.False(MessageReplay.CanStart(emptyFirst, 1, ReplayMode.Regenerate));
        var namedFirst = new[] { User(1), Assistant(2, null), Tool(3, "pi"), Tool(4, null) };
        Assert.False(MessageReplay.CanStart(namedFirst, 1, ReplayMode.Regenerate));
        // Leading-scan order (from index-1 backwards) must reach the same verdict.
        var leadingEmptyFirst = new[] { User(1), Tool(2, null), Tool(3, "pi"), Assistant(4, null) };
        Assert.False(MessageReplay.CanStart(leadingEmptyFirst, 3, ReplayMode.Regenerate));
        var leadingNamedFirst = new[] { User(1), Tool(2, "pi"), Tool(3, null), Assistant(4, null) };
        Assert.False(MessageReplay.CanStart(leadingNamedFirst, 3, ReplayMode.Regenerate));
    }

    [Fact]
    public void CanStart_SameTurnLeadingToolRows_LaneCompatibility()
    {
        var otherLane = new[] { User(1), Tool(2, "dsh"), Assistant(3, "pi") };
        Assert.False(MessageReplay.CanStart(otherLane, 2, ReplayMode.Regenerate));

        var sameLane = new[] { User(1), Tool(2, "pi"), Assistant(3, "pi") };
        Assert.True(MessageReplay.CanStart(sameLane, 2, ReplayMode.Regenerate));

        var compaction = new[] { User(1), Tool(2, null), Assistant(3, "pi") };
        Assert.False(MessageReplay.CanStart(compaction, 2, ReplayMode.Regenerate));
    }

    [Fact]
    public void CanStart_RejectsSynthesisSummaryRow()
    {
        // Backend regenerate.py answers regenerate_synthesis for the synthesis row; the button
        // should not be offered at all.
        var synth = new[] { User(1), Assistant(2, "synthesis") };
        Assert.False(MessageReplay.CanStart(synth, 1, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(synth, 1, ReplayMode.Continue));
        var pi = new[] { User(1), Assistant(2, "pi") };
        Assert.True(MessageReplay.CanStart(pi, 1, ReplayMode.Regenerate));
    }

    [Fact]
    public void CanStart_RequiresPersistedNonStreamingAssistantAndState()
    {
        var streaming = new[] { User(1), new CopilotMessage { ServerId = 2, Role = MessageRole.Assistant, Streaming = true } };
        Assert.False(MessageReplay.CanStart(streaming, 1, ReplayMode.Regenerate));

        var unsaved = new[] { User(1), new CopilotMessage { ServerId = null, Role = MessageRole.Assistant, FinishReason = "ok" } };
        Assert.False(MessageReplay.CanStart(unsaved, 1, ReplayMode.Regenerate));

        var errored = new[] { User(1), Assistant(2, "pi", "x", "error") };
        Assert.False(MessageReplay.CanStart(errored, 1, ReplayMode.Regenerate));
        Assert.True(MessageReplay.CanStart(errored, 1, ReplayMode.Continue));

        var emptyContinue = new[] { User(1), Assistant(2, "pi", "   ", "cancelled") };
        Assert.False(MessageReplay.CanStart(emptyContinue, 1, ReplayMode.Continue));

        var nullMessages = Array.Empty<CopilotMessage>();
        Assert.False(MessageReplay.CanStart(nullMessages, 0, ReplayMode.Regenerate));
    }
}
