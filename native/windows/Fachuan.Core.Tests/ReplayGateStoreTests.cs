using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class ReplayGateStoreTests
{
    private static (CopilotStore Store, FakeCopilotApi Api) Make()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(), new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        return (new CopilotStore(api, auth), api);
    }

    private static AgentHistoryMessage Row(long id, string role, string content, string? agentKind = null, string? finish = null)
    {
        var row = new AgentHistoryMessage { MessageId = id, Role = role, Content = content, AgentKind = agentKind };
        if (finish != null)
        {
            row.Metadata = System.Text.Json.JsonSerializer.SerializeToElement(new Dictionary<string, object> { ["finish_reason"] = finish });
        }
        return row;
    }

    private static SseFrame Frame(string type, Action<AgentStreamEvent>? configure = null)
    {
        var evt = new AgentStreamEvent { EventType = type };
        configure?.Invoke(evt);
        return new SseFrame { Event = evt };
    }

    [Fact]
    public async Task Regenerate_OldTurn_RejectedWithoutMutationOrApiCall()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.History.Add(Row(1, "user", "问题一"));
        api.History.Add(Row(2, "assistant", "答一", "pi", "ok"));
        api.History.Add(Row(3, "user", "问题二"));
        api.History.Add(Row(4, "assistant", "答二", "pi", "ok"));
        await store.SelectSessionAsync("s-1");

        Assert.False(await store.RegenerateAsync(2, "regenerate"));
        Assert.Empty(api.RegenerateCalls);
        Assert.Equal(4, store.GetMessagesSnapshot().Count);
        Assert.False(store.IsStreaming);
        Assert.False(store.IsSubmitting);
    }

    [Fact]
    public async Task Continue_OldTurn_Rejected()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.History.Add(Row(1, "user", "问题一"));
        api.History.Add(Row(2, "assistant", "答一", "pi", "cancelled"));
        api.History.Add(Row(3, "user", "问题二"));
        api.History.Add(Row(4, "assistant", "答二", "pi", "ok"));
        await store.SelectSessionAsync("s-1");

        Assert.False(await store.RegenerateAsync(2, "continue"));
        Assert.Empty(api.RegenerateCalls);
        Assert.Equal(4, store.GetMessagesSnapshot().Count);
        Assert.False(store.IsSubmitting);
    }

    [Fact]
    public async Task Regenerate_MultiLaneFinalTurn_ReplaysOneLaneAndKeepsSibling()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.History.Add(Row(1, "user", "问题"));
        api.History.Add(Row(2, "assistant", "答A", "pi", "ok"));
        api.History.Add(Row(3, "assistant", "答B", "dsh", "ok"));
        api.RegenerateStream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "新A"; }));
        api.RegenerateStream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 9; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.RegenerateAsync(2, "regenerate"));
        // Only the replayed lane is dropped locally: the backend supersedes exactly
        // (turn_no, agent_kind), so the sibling lane's row must survive the truncation.
        var immediate = store.GetMessagesSnapshot();
        Assert.Equal(3, immediate.Count);
        Assert.Equal("答B", immediate[1].Content);
        Assert.Equal("dsh", immediate[1].AgentKind);
        Assert.Equal("pi", immediate[2].AgentKind);
        Assert.Empty(store.ActiveLaneAgents);
        await WaitUntil(() => !store.IsStreaming);
        var after = store.GetMessagesSnapshot();
        Assert.Equal(3, after.Count);
        Assert.Equal("新A", after[2].Content);
        Assert.Equal(9, after[2].ServerId);
        Assert.Equal(new[] { (2L, "regenerate") }, api.RegenerateCalls);
    }

    [Fact]
    public async Task Regenerate_MultiLaneTurnWithSynthesisRow_Rejected()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.History.Add(Row(1, "user", "问题"));
        api.History.Add(Row(2, "assistant", "答A", "pi", "ok"));
        api.History.Add(Row(3, "assistant", "答B", "dsh", "ok"));
        api.History.Add(Row(4, "assistant", "汇总", "synthesis", "ok"));
        await store.SelectSessionAsync("s-1");

        Assert.False(await store.RegenerateAsync(2, "regenerate"));
        Assert.False(await store.RegenerateAsync(3, "regenerate"));
        Assert.Empty(api.RegenerateCalls);
        Assert.Equal(4, store.GetMessagesSnapshot().Count);
        Assert.False(store.IsSubmitting);
    }

    [Fact]
    public async Task Regenerate_LastAssistantWithTrailingSameLaneTools_Allowed()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.History.Add(Row(1, "user", "问题"));
        api.History.Add(Row(2, "assistant", "答", "pi", "ok"));
        api.History.Add(Row(3, "tool", "结果", "pi"));
        api.RegenerateStream.Add(Frame("done", e => { e.MessageId = 9; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.RegenerateAsync(2, "regenerate"));
        await WaitUntil(() => !store.IsStreaming);
        Assert.Single(api.RegenerateCalls);
        Assert.Equal((2L, "regenerate"), api.RegenerateCalls[0]);
    }

    [Fact]
    public async Task Regenerate_AfterLiveSendWithToolFrames_Allowed()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("tool_call", e => { e.Agent = "pi"; e.ToolCallId = "c1"; e.Name = "read"; }));
        api.Stream.Add(Frame("tool_result", e => { e.Agent = "pi"; e.ToolCallId = "c1"; e.Name = "read"; e.Result = "ok"; }));
        api.Stream.Add(Frame("delta", e => { e.Agent = "pi"; e.Content = "答"; }));
        api.Stream.Add(Frame("done", e => { e.Agent = "pi"; e.MessageId = 9; e.FinishReason = "ok"; }));
        api.RegenerateStream.Add(Frame("done", e => { e.MessageId = 10; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("问题"));
        await WaitUntil(() => !store.IsStreaming);
        var live = store.GetMessagesSnapshot();
        var assistant = live.Single(m => m.Role == MessageRole.Assistant);
        Assert.Equal(9, assistant.ServerId);
        // done frame carries the backend kind; the live bubble must mirror the persisted row so
        // MessageReplay sees one lane instead of "placeholder lane vs named tool lane".
        Assert.Equal("pi", assistant.AgentKind);

        Assert.True(await store.RegenerateAsync(9, "regenerate"));
        await WaitUntil(() => !store.IsStreaming);
        Assert.Single(api.RegenerateCalls);
    }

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
}
