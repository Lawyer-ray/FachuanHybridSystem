using System.Runtime.CompilerServices;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Multi-lane send semantics of <see cref="CopilotStore"/>: one streaming placeholder per lane,
/// per-lane routing of the SSE frames by agent kind, per-lane terminal handling and the lane-aware
/// replay gate. Frame routing mirrors macOS <c>CopilotStore+Events.accept</c>.
/// </summary>
public class MultiLaneSendTests
{
    private static (CopilotStore Store, FakeCopilotApi Api) Make()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        return (new CopilotStore(api, auth), api);
    }

    /// <summary>Store whose Raise() posts run inline, so the event order is deterministic.</summary>
    private static (CopilotStore Store, FakeCopilotApi Api, List<StoreEvent> Events) MakeWithSync()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var events = new List<StoreEvent>();
        var previous = SynchronizationContext.Current;
        SynchronizationContext.SetSynchronizationContext(new InlineSyncContext());
        CopilotStore store;
        try
        {
            store = new CopilotStore(api, auth);
            store.Changed += e => { lock (events) events.Add(e); };
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(previous);
        }
        return (store, api, events);
    }

    private sealed class InlineSyncContext : SynchronizationContext
    {
        public override void Post(SendOrPostCallback d, object? state) => d(state);
        public override void Send(SendOrPostCallback d, object? state) => d(state);
    }

    private static int CountOf(List<StoreEvent> events, StoreEvent evt)
    {
        lock (events) return events.Count(e => e == evt);
    }

    private static SseFrame Frame(string type, Action<AgentStreamEvent>? configure = null)
    {
        var evt = new AgentStreamEvent { EventType = type };
        configure?.Invoke(evt);
        return new SseFrame { Event = evt };
    }

    private static AgentSpec Lane(string kind, string? model = null) => new() { Kind = kind, Model = model };

    private static List<CopilotMessage> Assistants(CopilotStore store) =>
        store.GetMessagesSnapshot().Where(m => m.Role == MessageRole.Assistant).ToList();

    private static CopilotMessage Bubble(CopilotStore store, string agentKind) =>
        Assistants(store).Single(m => m.AgentKind == agentKind);

    private static async Task WaitUntil(Func<bool> condition, int timeoutMs = 3000)
    {
        var deadline = DateTime.UtcNow.AddMilliseconds(timeoutMs);
        while (DateTime.UtcNow < deadline)
        {
            if (condition()) return;
            await Task.Delay(10);
        }
        Assert.True(condition(), "condition not met in time");
    }

    // MARK: - Single lane (regression: unchanged behaviour)

    [Fact]
    public async Task SingleLane_SendKeepsOneUntaggedBubbleAndUntouchedWire()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("delta", e => e.Content = "答"));
        api.Stream.Add(Frame("done", e => { e.MessageId = 7; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问"));
        await WaitUntil(() => !store.IsStreaming && store.Messages.Any(m => m.ServerId == 7));

        var messages = store.GetMessagesSnapshot();
        Assert.Equal(2, messages.Count);
        Assert.Equal(MessageRole.User, messages[0].Role);
        Assert.Equal(MessageRole.Assistant, messages[1].Role);
        Assert.Null(messages[1].AgentKind);
        Assert.Null(messages[1].Model);
        Assert.Empty(store.ActiveLaneAgents);
        // Byte-identical wire body: no agents array was invented for the single-lane send.
        Assert.Null(api.LastAgents);
    }

    [Fact]
    public async Task SingleSelectedAgent_KeepsSingleLaneWire()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("done", e => { e.MessageId = 7; e.FinishReason = "ok"; }));
        store.SetSelectedAgents(new[] { Lane("pi") });
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问"));
        await WaitUntil(() => !store.IsStreaming && store.Messages.Any(m => m.ServerId == 7));

        Assert.Empty(store.ActiveLaneAgents);
        Assert.Single(Assistants(store));
        Assert.Null(api.LastAgents);
    }

    // MARK: - Two lanes

    [Fact]
    public async Task TwoLanes_CreatesOneStreamingPlaceholderPerLane()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.StreamGate = new TaskCompletionSource();
        api.Stream.Add(Frame("done", e => e.MessageId = 7));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi", "kimi-2.6"), Lane("gpt") }));

        var messages = store.GetMessagesSnapshot();
        Assert.Equal(3, messages.Count);
        Assert.Equal(MessageRole.User, messages[0].Role);
        Assert.Equal("pi", messages[1].AgentKind);
        Assert.Equal("kimi-2.6", messages[1].Model);
        Assert.Equal("gpt", messages[2].AgentKind);
        Assert.Null(messages[2].Model);
        Assert.All(messages.Skip(1), m => Assert.True(m.Streaming));
        Assert.Equal(new[] { "pi", "gpt" }, store.ActiveLaneAgents);
        // SendAsync returns as soon as the pump task starts; the wire call (and LastAgents) is
        // recorded on the pump thread, so wait for it instead of racing the thread pool.
        await WaitUntil(() => api.LastAgents != null);
        Assert.Equal(new[] { "pi", "gpt" }, api.LastAgents!.Select(a => a.Kind));

        api.StreamGate.TrySetResult();
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task TwoLanes_DeltasRouteByAgent_AndTurnEndsOnlyAfterEveryLane()
    {
        var (store, api, events) = MakeWithSync();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "甲"; }));
        api.Stream.Add(Frame("delta", e => { e.Agent = "gpt"; e.Content = "乙"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 11; e.FinishReason = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "gpt"; e.MessageId = 12; e.FinishReason = "ok"; }));
        var park = new TaskCompletionSource();
        var parked = 0;
        api.FrameHook = async (frame, ct) =>
        {
            if (frame.Event.EventType == "done" && frame.Event.Agent == "gpt")
            {
                Interlocked.Increment(ref parked);
                await park.Task.WaitAsync(ct);
            }
        };
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => Volatile.Read(ref parked) == 1);

        // First lane finished on its own: the other lane is still streaming and the turn is not over.
        var pi = Bubble(store, "pi");
        Assert.Equal("甲", pi.Content);
        Assert.Equal(11, pi.ServerId);
        Assert.Equal("ok", pi.FinishReason);
        Assert.False(pi.Streaming);
        var gpt = Bubble(store, "gpt");
        Assert.Equal("乙", gpt.Content);
        Assert.True(gpt.Streaming);
        Assert.Null(gpt.ServerId);
        Assert.True(store.IsStreaming);
        Assert.Equal(0, CountOf(events, StoreEvent.StreamFinished));

        park.TrySetResult();
        await WaitUntil(() => !store.IsStreaming && CountOf(events, StoreEvent.StreamFinished) == 1);

        // Streams end exactly once, after the last lane; each delta went to its own bubble only.
        Assert.Equal(1, CountOf(events, StoreEvent.StreamFinished));
        Assert.Equal("done", store.LastTurnOutcome);
        Assert.Equal("甲", Bubble(store, "pi").Content);
        Assert.Equal("乙", Bubble(store, "gpt").Content);
        Assert.Equal(12, Bubble(store, "gpt").ServerId);
        Assert.Equal(3, store.GetMessagesSnapshot().Count);
    }

    [Fact]
    public async Task TwoLanes_LaneLessDeltaIsDropped_InsteadOfGuessingALane()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("delta", e => e.Content = "无主"));
        api.Stream.Add(Frame("thinking", e => e.Content = "无主思考"));
        api.Stream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "甲"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 11; e.FinishReason = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "gpt"; e.MessageId = 12; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => !store.IsStreaming);

        Assert.Equal("甲", Bubble(store, "pi").Content);
        Assert.Equal("", Bubble(store, "gpt").Content);
        Assert.Equal("", Bubble(store, "gpt").Thinking);
    }

    [Fact]
    public async Task TwoLanes_UnknownAgentFramesAreDropped()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        // The synthesis summary row is not a lane of this turn: nothing of it may reach a bubble.
        api.Stream.Add(Frame("delta", e => { e.Agent = "synthesis"; e.Content = "汇总"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "synthesis"; e.MessageId = 99; e.FinishReason = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 11; e.FinishReason = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "gpt"; e.MessageId = 12; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => !store.IsStreaming);

        var assistants = Assistants(store);
        Assert.Equal(2, assistants.Count);
        Assert.DoesNotContain(assistants, m => m.ServerId == 99);
        Assert.All(assistants, m => Assert.Equal("", m.Content));
        Assert.Equal("done", store.LastTurnOutcome);
    }

    [Fact]
    public async Task TwoLanes_LaneLessDoneClosesEveryOpenLane()
    {
        var (store, api, events) = MakeWithSync();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "甲"; }));
        api.Stream.Add(Frame("delta", e => { e.Agent = "gpt"; e.Content = "乙"; }));
        api.Stream.Add(Frame("done", e =>
        {
            e.FinishReason = "ok";
            e.ContextUsedTokens = 30;
            e.ContextTotalTokens = 100;
        }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => !store.IsStreaming && CountOf(events, StoreEvent.StreamFinished) == 1);

        foreach (var bubble in Assistants(store))
        {
            Assert.False(bubble.Streaming);
            Assert.True(bubble.ThinkingDone);
            Assert.Equal("ok", bubble.FinishReason);
            Assert.Equal(30, bubble.ContextUsedTokens);
        }
        Assert.Equal("done", store.LastTurnOutcome);
        Assert.Equal(30, store.ContextUsedTokens);
        Assert.Equal(1, CountOf(events, StoreEvent.StreamFinished));
    }

    // MARK: - Errors

    [Fact]
    public async Task TwoLanes_ErrorWithAgentMarksOnlyThatLaneFailed()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "甲"; }));
        api.Stream.Add(Frame("delta", e => { e.Agent = "gpt"; e.Content = "乙"; }));
        api.Stream.Add(Frame("error", e => { e.Agent = "pi"; e.Message = "pi 后端超时"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.FinishReason = "error"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "gpt"; e.MessageId = 12; e.FinishReason = "ok"; }));
        var park = new TaskCompletionSource();
        var parked = 0;
        api.FrameHook = async (frame, ct) =>
        {
            if (frame.Event.EventType == "done" && frame.Event.Agent == "pi")
            {
                Interlocked.Increment(ref parked);
                await park.Task.WaitAsync(ct);
            }
        };
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => Volatile.Read(ref parked) == 1);

        // Only the failing lane is marked: the other lane keeps streaming and the turn stays live.
        Assert.True(Bubble(store, "pi").Failed);
        Assert.False(Bubble(store, "gpt").Failed);
        Assert.True(Bubble(store, "gpt").Streaming);
        Assert.True(store.IsStreaming);
        Assert.Equal("pi 后端超时", store.LastError);

        park.TrySetResult();
        await WaitUntil(() => !store.IsStreaming);

        // One failed lane makes the whole turn a failed turn (macOS run.phase = failed).
        Assert.Equal("error", store.LastTurnOutcome);
        Assert.True(Bubble(store, "pi").Failed);
        Assert.False(Bubble(store, "gpt").Failed);
        Assert.Equal("ok", Bubble(store, "gpt").FinishReason);
        Assert.Equal(12, Bubble(store, "gpt").ServerId);
    }

    [Fact]
    public async Task TwoLanes_ErrorWithAgentFollowedByOkDone_KeepsTheTurnFailed()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "甲"; }));
        api.Stream.Add(Frame("error", e => { e.Agent = "pi"; e.Message = "pi 后端超时"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.FinishReason = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "gpt"; e.MessageId = 12; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => !store.IsStreaming);

        // A lane that already failed keeps the turn failed even when its done says ok.
        Assert.Equal("error", store.LastTurnOutcome);
        Assert.True(Bubble(store, "pi").Failed);
        Assert.False(Bubble(store, "gpt").Failed);
    }

    [Fact]
    public async Task TwoLanes_LaneLessErrorFailsEveryOpenLane()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "甲"; }));
        api.Stream.Add(Frame("delta", e => { e.Agent = "gpt"; e.Content = "乙"; }));
        api.Stream.Add(Frame("error", e => e.Message = "服务不可用"));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => !store.IsStreaming);

        Assert.Equal("服务不可用", store.LastError);
        Assert.Equal("error", store.LastTurnOutcome);
        Assert.All(Assistants(store), bubble =>
        {
            Assert.True(bubble.Failed);
            Assert.False(bubble.Streaming);
        });
    }

    // MARK: - Tool rows and turn-level cards

    [Fact]
    public async Task TwoLanes_ToolRowsAreTaggedWithTheirLaneAndRouteByToolCallId()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("tool_call", e => { e.Agent = "pi"; e.ToolCallId = "c1"; e.Name = "read"; }));
        // The result frame carries no agent: it still lands on the lane row created by tool_call.
        api.Stream.Add(Frame("tool_result", e => { e.ToolCallId = "c1"; e.Result = "R1"; }));
        api.Stream.Add(Frame("tool_call", e => { e.Agent = "gpt"; e.ToolCallId = "c2"; e.Name = "write"; }));
        api.Stream.Add(Frame("tool_result", e => { e.Agent = "gpt"; e.ToolCallId = "c2"; e.Result = "R2"; }));
        api.Stream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "甲"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 11; e.FinishReason = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "gpt"; e.MessageId = 12; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => !store.IsStreaming);

        var tools = store.GetMessagesSnapshot().Where(m => m.Role == MessageRole.Tool).ToList();
        Assert.Equal(2, tools.Count);
        Assert.Equal("pi", tools[0].AgentKind);
        Assert.Equal("c1", tools[0].ToolCallId);
        Assert.Equal("R1", tools[0].Content);
        Assert.Equal(ToolState.Ok, tools[0].ToolState);
        Assert.Equal("gpt", tools[1].AgentKind);
        Assert.Equal("c2", tools[1].ToolCallId);
        Assert.Equal("R2", tools[1].Content);
        Assert.Equal("甲", Bubble(store, "pi").Content);
    }

    [Fact]
    public async Task TwoLanes_LaneLessApprovalRequestStillSurfacesAsCard()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("approval_request", e =>
        {
            e.ApprovalId = "ap-1";
            e.SessionId = "s-1";
            e.ToolName = "rewrite";
            e.RiskLevel = "high";
        }));
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 11; e.FinishReason = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "gpt"; e.MessageId = 12; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => !store.IsStreaming);

        Assert.Equal("ap-1", Assert.Single(store.Approvals).ApprovalId);
        Assert.Equal(2, Assistants(store).Count);
    }

    // MARK: - Lane source and reset

    [Fact]
    public async Task NullAgents_FallsBackToSelectedAgentsLanes()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 11; e.FinishReason = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "gpt"; e.MessageId = 12; e.FinishReason = "ok"; }));
        store.SetSelectedAgents(new[] { Lane("pi"), Lane("gpt") });
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问"));
        await WaitUntil(() => !store.IsStreaming);

        Assert.Equal(new[] { "pi", "gpt" }, api.LastAgents!.Select(a => a.Kind));
        Assert.Equal(new[] { "pi", "gpt" }, store.ActiveLaneAgents);
        Assert.Equal(2, Assistants(store).Count);
    }

    [Fact]
    public async Task SingleLanePicker_ClearsMultiLanePicks_AndSetSelectedAgentsKeepsSingleLaneState()
    {
        var (store, api) = Make();
        await store.LoadBackendsAsync();
        store.SelectBackend("pi");
        store.SelectModel("glm53");
        store.SelectThinkingLevel("high");

        // Multi-lane picks never rewrite the single-lane picker state.
        store.SetSelectedAgents(new[] { Lane("pi"), Lane("gpt") });
        Assert.Equal(2, store.GetSelectedAgentsSnapshot().Count);
        Assert.Equal(2, store.BuildAgentSpecs()!.Count);
        Assert.Equal("pi", store.SelectedBackend);

        store.SelectBackend("pi");
        Assert.Empty(store.GetSelectedAgentsSnapshot());
        Assert.Single(store.BuildAgentSpecs()!);

        store.SetSelectedAgents(new[] { Lane("pi"), Lane("gpt") });
        store.SelectModel("kimi-2.6");
        Assert.Empty(store.GetSelectedAgentsSnapshot());

        store.SetSelectedAgents(new[] { Lane("pi"), Lane("gpt") });
        store.SelectThinkingLevel("low");
        Assert.Empty(store.GetSelectedAgentsSnapshot());
        // Clearing the multi-lane picks returns to the preserved single-lane picks.
        Assert.Equal("kimi-2.6", store.SelectedModel);
        Assert.Equal("low", store.SelectedThinkingLevel);
        _ = api;
    }

    [Fact]
    public async Task SelectSession_ClearsLaneMap_AndStalePumpCannotWriteIntoNewSession()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.Stream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "旧栏"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 11; e.FinishReason = "ok"; }));
        var park = new TaskCompletionSource();
        var reached = 0;
        api.FrameHook = async (frame, ct) =>
        {
            if (frame.Event.EventType == "delta")
            {
                Interlocked.Increment(ref reached);
                await park.Task.WaitAsync(ct);
            }
        };
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => Volatile.Read(ref reached) == 1);

        await store.SelectSessionAsync("s-2");
        Assert.Empty(store.ActiveLaneAgents);
        Assert.Empty(store.GetMessagesSnapshot());

        park.TrySetResult();
        await Task.Delay(60);
        // The old pump's generation is gone: neither its frames nor its lane map reach s-2.
        Assert.Empty(store.GetMessagesSnapshot());
        Assert.False(store.IsStreaming);
        Assert.Empty(store.ActiveLaneAgents);
    }

    [Fact]
    public async Task SecondSend_ClearsThePreviousLanesMap()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 11; e.FinishReason = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "gpt"; e.MessageId = 12; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("问", new[] { Lane("pi"), Lane("gpt") }));
        await WaitUntil(() => !store.IsStreaming);
        Assert.Equal(2, store.ActiveLaneAgents.Count);

        api.Stream.Clear();
        api.Stream.Add(Frame("delta", e => e.Content = "单栏答"));
        api.Stream.Add(Frame("done", e => { e.MessageId = 21; e.FinishReason = "ok"; }));
        Assert.True(await store.SendAsync("再问", new[] { Lane("pi") }));
        await WaitUntil(() => !store.IsStreaming && store.Messages.Any(m => m.ServerId == 21));

        Assert.Empty(store.ActiveLaneAgents);
        var last = Assistants(store).Last();
        Assert.Equal("单栏答", last.Content);
        Assert.Null(last.AgentKind);
    }

    // MARK: - Regenerate sends the replayed lane on the wire

    [Fact]
    public async Task Regenerate_MultiLaneFinalTurn_SendsTargetLaneOnTheWire()
    {
        var api = new RegenerateSpyApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.History.Add(new AgentHistoryMessage { MessageId = 1, Role = "user", Content = "问题" });
        api.History.Add(new AgentHistoryMessage { MessageId = 2, Role = "assistant", Content = "答A", AgentKind = "pi" });
        api.History.Add(new AgentHistoryMessage { MessageId = 3, Role = "assistant", Content = "答B", AgentKind = "dsh" });
        api.RegenerateStream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "新A"; }));
        api.RegenerateStream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 9; e.FinishReason = "ok"; }));
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var store = new CopilotStore(api, auth);
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.RegenerateAsync(2, "regenerate"));
        await WaitUntil(() => !store.IsStreaming);

        var call = Assert.Single(api.RegenerateCalls);
        Assert.Equal((2L, "regenerate", "pi"), call);
        var messages = store.GetMessagesSnapshot();
        Assert.Equal(3, messages.Count);
        Assert.Equal("答B", messages[1].Content);
        Assert.Equal("新A", messages[2].Content);
        Assert.Equal("pi", messages[2].AgentKind);
        Assert.Empty(store.ActiveLaneAgents);
    }

    [Fact]
    public async Task Regenerate_UnlabelledLane_OmitsTheAgentOnTheWire()
    {
        var api = new RegenerateSpyApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.History.Add(new AgentHistoryMessage { MessageId = 1, Role = "user", Content = "问题" });
        api.History.Add(new AgentHistoryMessage { MessageId = 2, Role = "assistant", Content = "答" });
        api.RegenerateStream.Add(Frame("done", e => { e.MessageId = 9; e.FinishReason = "ok"; }));
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var store = new CopilotStore(api, auth);
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.RegenerateAsync(2, "regenerate"));
        await WaitUntil(() => !store.IsStreaming);

        var call = Assert.Single(api.RegenerateCalls);
        Assert.Equal((2L, "regenerate"), (call.FromMessageId, call.Mode));
        Assert.Null(call.Agent);
    }

    /// <summary>
    /// Minimal <see cref="ICopilotApi"/> double that records the regenerate agent; the shared
    /// <c>FakeCopilotApi</c> lives in FakeHttp.cs, which this lane does not own.
    /// </summary>
    private sealed class RegenerateSpyApi : ICopilotApi
    {
        public List<AgentSession> Sessions { get; } = new();
        public List<AgentHistoryMessage> History { get; } = new();
        public List<SseFrame> RegenerateStream { get; } = new();
        public List<(long FromMessageId, string Mode, string? Agent)> RegenerateCalls { get; } = new();

        public Task<List<AgentSession>> ListSessionsAsync(string? origin = null, CancellationToken ct = default) =>
            Task.FromResult(Sessions.ToList());

        public Task<AgentSession> CreateSessionAsync(string? title, string? agentKind, SessionScope scope, CancellationToken ct = default) =>
            Task.FromResult(new AgentSession());

        public Task<AgentSession> RenameSessionAsync(string sessionId, string title, CancellationToken ct = default) =>
            Task.FromResult(new AgentSession());

        public Task<long> DeleteSessionAsync(string sessionId, CancellationToken ct = default) => Task.FromResult(0L);

        public Task<List<AgentHistoryMessage>> FetchHistoryAsync(string sessionId, int limit = 200, long? beforeId = null,
            CancellationToken ct = default) => Task.FromResult(History.ToList());

        public Task<List<BackendOption>> FetchBackendsAsync(CancellationToken ct = default) =>
            Task.FromResult(new List<BackendOption>());

        public async IAsyncEnumerable<SseFrame> SendMessageAsync(string sessionId, string message,
            IReadOnlyList<AgentSpec>? agents, string? idempotencyKey,
            [EnumeratorCancellation] CancellationToken ct = default)
        {
            await Task.CompletedTask;
            yield break;
        }

        public Task<AbortReceipt> AbortAsync(string sessionId, CancellationToken ct = default) =>
            Task.FromResult(new AbortReceipt());

        public Task<ApprovalDecideResult> DecideApprovalAsync(string approvalId, bool approved, string? reason,
            CancellationToken ct = default) => Task.FromResult(new ApprovalDecideResult { Success = true });

        public Task<List<PendingApproval>> PendingApprovalsAsync(CancellationToken ct = default) =>
            Task.FromResult(new List<PendingApproval>());

        public Task<QuestionAnswerReceipt> AnswerQuestionAsync(string questionId, IReadOnlyList<QuestionAnswerItem> answers,
            bool skipped, CancellationToken ct = default) => Task.FromResult(new QuestionAnswerReceipt());

        public Task<List<PendingQuestion>> PendingQuestionsAsync(CancellationToken ct = default) =>
            Task.FromResult(new List<PendingQuestion>());

        public Task RateMessageAsync(long messageId, string rating, CancellationToken ct = default) => Task.CompletedTask;

        public Task<AttachmentReceipt> UploadAttachmentAsync(string sessionId, string filename, string mime, byte[] data,
            CancellationToken ct = default) => Task.FromResult(new AttachmentReceipt());

        public Task<SessionStats> SessionStatsAsync(string sessionId, CancellationToken ct = default) =>
            Task.FromResult(new SessionStats());

        public Task<CompactReceipt> CompactAsync(string sessionId, CancellationToken ct = default) =>
            Task.FromResult(new CompactReceipt());

        public async IAsyncEnumerable<SseFrame> RegenerateAsync(string sessionId, long fromMessageId, string mode,
            string? agent, [EnumeratorCancellation] CancellationToken ct = default)
        {
            RegenerateCalls.Add((fromMessageId, mode, agent));
            foreach (var frame in RegenerateStream)
            {
                ct.ThrowIfCancellationRequested();
                yield return frame;
                await Task.Yield();
            }
        }

        public Task<AbortReceipt> SteerAsync(string sessionId, string message, CancellationToken ct = default) =>
            Task.FromResult(new AbortReceipt());
    }
}

/// <summary>
/// Lane-aware replay gate (<see cref="MessageReplay.CanStartLane"/>). The conservative three-argument
/// <see cref="MessageReplay.CanStart"/> stays as it was — the Shell switches still use it.
/// </summary>
public class MultiLaneReplayGateTests
{
    private static CopilotMessage User(long id) => new()
    {
        Id = $"db-{id}",
        ServerId = id,
        Role = MessageRole.User,
        Content = "问",
    };

    private static CopilotMessage Assistant(long id, string? lane = "pi", string content = "答", string finish = "ok") => new()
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
    public void CanStartLane_MultiLaneFinalTurn_AllowsEachLaneAndReportsItsAgent()
    {
        var msgs = new[] { User(1), Assistant(2, "pi"), Assistant(3, "dsh") };
        Assert.True(MessageReplay.CanStartLane(msgs, 1, ReplayMode.Regenerate, out var first));
        Assert.Equal("pi", first);
        Assert.True(MessageReplay.CanStartLane(msgs, 2, ReplayMode.Regenerate, out var second));
        Assert.Equal("dsh", second);
        // The conservative gate the Shell switches call is unchanged (single-lane only).
        Assert.False(MessageReplay.CanStart(msgs, 1, ReplayMode.Regenerate));
        Assert.False(MessageReplay.CanStart(msgs, 2, ReplayMode.Regenerate));
    }

    [Fact]
    public void CanStartLane_OldTurn_Rejected()
    {
        var msgs = new[] { User(1), Assistant(2, "pi"), User(3), Assistant(4, "pi") };
        Assert.False(MessageReplay.CanStartLane(msgs, 1, ReplayMode.Regenerate, out _));
        Assert.True(MessageReplay.CanStartLane(msgs, 3, ReplayMode.Regenerate, out var lane));
        Assert.Equal("pi", lane);
    }

    [Fact]
    public void CanStartLane_SynthesisRowInTheTurn_Rejected()
    {
        var msgs = new[] { User(1), Assistant(2, "pi"), Assistant(3, "dsh"), Assistant(4, "synthesis") };
        Assert.False(MessageReplay.CanStartLane(msgs, 1, ReplayMode.Regenerate, out _));
        Assert.False(MessageReplay.CanStartLane(msgs, 2, ReplayMode.Regenerate, out _));
        Assert.False(MessageReplay.CanStartLane(msgs, 3, ReplayMode.Regenerate, out _));
    }

    [Fact]
    public void CanStartLane_SingleLaneAndSiblingToolRows_Allowed()
    {
        var single = new[] { User(1), Assistant(2, "pi"), Tool(3, "pi") };
        Assert.True(MessageReplay.CanStartLane(single, 1, ReplayMode.Regenerate, out var lane));
        Assert.Equal("pi", lane);

        // A sibling lane's tool row stays on both sides (only the replayed lane is superseded).
        var siblingTools = new[] { User(1), Assistant(2, "pi"), Tool(3, "dsh"), Assistant(4, "dsh") };
        Assert.True(MessageReplay.CanStartLane(siblingTools, 1, ReplayMode.Regenerate, out var pi));
        Assert.Equal("pi", pi);
        Assert.True(MessageReplay.CanStartLane(siblingTools, 3, ReplayMode.Regenerate, out var dsh));
        Assert.Equal("dsh", dsh);
    }

    [Fact]
    public void CanStartLane_UnlabelledToolRowOrSibling_Rejected()
    {
        // Legacy/compaction tool rows are never superseded by the backend's exact lane filter.
        var mixed = new[] { User(1), Assistant(2, "pi"), Tool(3, null) };
        Assert.False(MessageReplay.CanStartLane(mixed, 1, ReplayMode.Regenerate, out _));

        // A target without a lane cannot share its turn with a named lane row.
        var namedAroundUnlabelled = new[] { User(1), Assistant(2, null), Tool(3, "pi") };
        Assert.False(MessageReplay.CanStartLane(namedAroundUnlabelled, 1, ReplayMode.Regenerate, out _));

        // An unlabelled sibling makes the lanes indistinguishable.
        var unlabelledSibling = new[] { User(1), Assistant(2, "pi"), Assistant(3, null) };
        Assert.False(MessageReplay.CanStartLane(unlabelledSibling, 1, ReplayMode.Regenerate, out _));

        // A duplicate lane is not a sibling, so the target is ambiguous.
        var duplicateLane = new[] { User(1), Assistant(2, "pi"), Assistant(3, "pi") };
        Assert.False(MessageReplay.CanStartLane(duplicateLane, 1, ReplayMode.Regenerate, out _));
    }

    [Fact]
    public void CanStartLane_UnlabelledSingleLaneTurn_AllowedWithEmptyLane()
    {
        var legacy = new[] { User(1), Assistant(2, null), Tool(3, null) };
        Assert.True(MessageReplay.CanStartLane(legacy, 1, ReplayMode.Regenerate, out var lane));
        Assert.Equal("", lane);

        // Continue keeps the whole transcript but still reports the lane to replay.
        var continuable = new[] { User(1), Assistant(2, "pi", "半截", "cancelled"), Assistant(3, "dsh") };
        Assert.True(MessageReplay.CanStartLane(continuable, 1, ReplayMode.Continue, out var continued));
        Assert.Equal("pi", continued);
    }
}
