using System.Reflection;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class CopilotStoreTests
{
    private static (CopilotStore Store, FakeCopilotApi Api, AuthManager Auth) Make()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(), new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var store = new CopilotStore(api, auth);
        return (store, api, auth);
    }

    private static SseFrame Frame(string type, Action<AgentStreamEvent>? configure = null)
    {
        var evt = new AgentStreamEvent { EventType = type };
        configure?.Invoke(evt);
        return new SseFrame { Event = evt };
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

    /// <summary>Runs Posted callbacks inline on the posting thread, preserving Raise() order deterministically.</summary>
    private sealed class InlineSyncContext : SynchronizationContext
    {
        public override void Post(SendOrPostCallback d, object? state) => d(state);
        public override void Send(SendOrPostCallback d, object? state) => d(state);
    }

    private static (CopilotStore Store, FakeCopilotApi Api, List<StoreEvent> Events) MakeWithSync()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var events = new List<StoreEvent>();
        var prev = SynchronizationContext.Current;
        SynchronizationContext.SetSynchronizationContext(new InlineSyncContext());
        CopilotStore store;
        try
        {
            store = new CopilotStore(api, auth);
            store.Changed += e => { lock (events) events.Add(e); };
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(prev);
        }
        return (store, api, events);
    }

    private static int CountOf(List<StoreEvent> events, StoreEvent evt)
    {
        lock (events) return events.Count(e => e == evt);
    }

    private static List<StoreEvent> Snapshot(List<StoreEvent> events)
    {
        lock (events) return events.ToList();
    }

    [Fact]
    public async Task LoadSessionsPopulatesList()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "会话一" });
        await store.LoadSessionsAsync();
        Assert.Single(store.Sessions);
        Assert.Equal("会话一", store.Sessions[0].Title);
    }

    [Fact]
    public async Task QuietRefresh_Failure_DoesNotSwallowInFlightLoad()
    {
        var (store, api, _) = Make();
        var loadGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var quietGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.ListSessionsGates.Enqueue(loadGate);
        api.ListSessionsGates.Enqueue(quietGate);

        var load = store.LoadSessionsAsync();
        await WaitUntil(() => api.ListSessionsCalls == 1);
        var quiet = store.RefreshSessionsQuietAsync();
        await WaitUntil(() => api.ListSessionsCalls == 2);

        api.ListSessionsError = FachuanException.Http(500, "quiet list failed");
        quietGate.TrySetResult();
        await quiet;
        Assert.Null(store.LastError);
        Assert.Empty(store.Sessions);

        api.ListSessionsError = null;
        api.Sessions.Add(new AgentSession { SessionId = "s-load", Title = "已加载" });
        loadGate.TrySetResult();
        await load;
        Assert.Equal("已加载", Assert.Single(store.Sessions).Title);
    }

    [Fact]
    public async Task QuietRefresh_Success_DoesNotSwallowInFlightLoad()
    {
        var (store, api, _) = Make();
        var loadGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var quietGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.ListSessionsGates.Enqueue(loadGate);
        api.ListSessionsGates.Enqueue(quietGate);

        var load = store.LoadSessionsAsync();
        await WaitUntil(() => api.ListSessionsCalls == 1);
        var quiet = store.RefreshSessionsQuietAsync();
        await WaitUntil(() => api.ListSessionsCalls == 2);

        api.Sessions.Add(new AgentSession { SessionId = "s-quiet", Title = "quiet" });
        quietGate.TrySetResult();
        await quiet;
        Assert.Equal("quiet", Assert.Single(store.Sessions).Title);

        api.Sessions.Clear();
        api.Sessions.Add(new AgentSession { SessionId = "s-load", Title = "load" });
        loadGate.TrySetResult();
        await load;
        Assert.Equal("load", Assert.Single(store.Sessions).Title);
    }

    [Fact]
    public async Task Rename_WhileQuietInFlight_StaleSnapshotDoesNotOverwrite()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "旧标题" });
        await store.LoadSessionsAsync();

        var quietGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.ListSessionsGates.Enqueue(quietGate);
        api.ListSessionsResultOverride = new List<AgentSession>
        {
            new() { SessionId = "s-1", Title = "旧快照" },
        };
        var quiet = store.RefreshSessionsQuietAsync();
        await WaitUntil(() => api.ListSessionsCalls == 2);

        await store.RenameSessionAsync("s-1", "新标题");
        Assert.Equal("新标题", Assert.Single(store.Sessions).Title);

        quietGate.TrySetResult();
        await quiet;
        Assert.Equal("新标题", Assert.Single(store.Sessions).Title);
    }

    [Fact]
    public async Task Load_WhileRenameInFlight_StaleSnapshotDoesNotOverwrite()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "旧标题" });
        await store.LoadSessionsAsync();

        var loadGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.ListSessionsGates.Enqueue(loadGate);
        api.ListSessionsResultOverride = new List<AgentSession>
        {
            new() { SessionId = "s-1", Title = "旧快照" },
        };
        var load = store.LoadSessionsAsync();
        await WaitUntil(() => api.ListSessionsCalls == 2);

        await store.RenameSessionAsync("s-1", "新标题");
        Assert.Equal("新标题", Assert.Single(store.Sessions).Title);

        loadGate.TrySetResult();
        await load;
        Assert.Equal("新标题", Assert.Single(store.Sessions).Title);
    }

    [Fact]
    public async Task Delete_WhileQuietInFlight_StaleSnapshotDoesNotResurrect()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        await store.LoadSessionsAsync();

        var quietGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.ListSessionsGates.Enqueue(quietGate);
        api.ListSessionsResultOverride = new List<AgentSession>
        {
            new() { SessionId = "s-1" },
            new() { SessionId = "s-2" },
        };
        var quiet = store.RefreshSessionsQuietAsync();
        await WaitUntil(() => api.ListSessionsCalls == 2);

        await store.DeleteSessionAsync("s-1");
        Assert.Equal("s-2", Assert.Single(store.Sessions).SessionId);

        quietGate.TrySetResult();
        await quiet;
        Assert.Equal("s-2", Assert.Single(store.Sessions).SessionId);
    }

    [Fact]
    public async Task SelectSessionLoadsHistoryAsBubbles()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "会话一" });
        api.History.Add(new AgentHistoryMessage { MessageId = 1, Role = "user", Content = "问题" });
        api.History.Add(new AgentHistoryMessage { MessageId = 2, Role = "assistant", Content = "回答" });
        await store.LoadSessionsAsync();
        await store.SelectSessionAsync("s-1");
        Assert.Equal("s-1", store.ActiveSessionId);
        Assert.Equal(2, store.Messages.Count);
        Assert.Equal(MessageRole.User, store.Messages[0].Role);
        Assert.Equal(MessageRole.Assistant, store.Messages[1].Role);
        Assert.Equal("回答", store.Messages[1].Content);
    }

    [Fact]
    public async Task SendStreamsDeltasIntoAssistantBubbleAndCloses()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "会话一" });
        api.Stream.Add(Frame("delta", e => e.Content = "你"));
        api.Stream.Add(Frame("delta", e => e.Content = "好"));
        api.Stream.Add(Frame("usage", e => { e.OutputTokens = 5; e.InputTokens = 10; }));
        api.Stream.Add(Frame("done", e => { e.MessageId = 77; e.FinishReason = "ok"; e.ContextUsedTokens = 12; e.ContextTotalTokens = 100; }));

        await store.SelectSessionAsync("s-1");
        var sent = await store.SendAsync("问一下");
        Assert.True(sent);
        await WaitUntil(() => !store.IsStreaming && store.Messages.Any(m => m.ServerId == 77));

        var user = store.Messages.First(m => m.Role == MessageRole.User);
        var assistant = store.Messages.Last(m => m.Role == MessageRole.Assistant);
        Assert.Equal("问一下", user.Content);
        Assert.Equal("你好", assistant.Content);
        Assert.Equal(77, assistant.ServerId);
        Assert.Equal("ok", assistant.FinishReason);
        Assert.Equal(12, store.ContextUsedTokens);
        Assert.Equal(100, store.ContextTotalTokens);
        Assert.Equal(5, store.TurnUsage.Output);
        Assert.Equal(10, store.TurnUsage.Input);
        Assert.Equal("问一下", api.LastSentMessage);
        Assert.NotNull(api.LastIdempotencyKey);
    }

    [Fact]
    public async Task SendCreatesSessionWhenNoneActive()
    {
        var (store, api, _) = Make();
        api.Stream.Add(Frame("done", e => e.MessageId = 5));
        var sent = await store.SendAsync("你好");
        Assert.True(sent);
        Assert.True(api.CreateSessionCalled);
        Assert.Equal("s-new", store.ActiveSessionId);
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task ApprovalRequestRaisesPendingCardAndApproveClearsIt()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("approval_request", e =>
        {
            e.ApprovalId = "ap-1";
            e.SessionId = "s-1";
            e.ToolName = "rewrite";
            e.RiskLevel = "high";
        }));
        api.Stream.Add(Frame("done", e => e.MessageId = 9));
        await store.SelectSessionAsync("s-1");
        await store.SendAsync("写回");
        await WaitUntil(() => store.Approvals.Count == 1);
        Assert.Equal("ap-1", store.Approvals[0].ApprovalId);

        await store.ApproveAsync("ap-1", true, null);
        Assert.Empty(store.Approvals);
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task StopRequestsServerAbortAndCancelsStream()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.StreamGate = new TaskCompletionSource();
        await store.SelectSessionAsync("s-1");
        await store.SendAsync("long");
        await Task.Delay(50);
        await store.StopAsync();
        Assert.True(api.AbortCalled);
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task StreamErrorSetsLastError()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.StreamError = FachuanException.Http(500);
        await store.SelectSessionAsync("s-1");
        await store.SendAsync("x");
        await WaitUntil(() => !store.IsStreaming && store.LastError != null);
        Assert.Contains("500", store.LastError);
        Assert.DoesNotContain("secret", store.LastError);
    }

    [Fact]
    public async Task EmptySendIsIgnored()
    {
        var (store, _, _) = Make();
        Assert.False(await store.SendAsync("   "));
    }

    [Fact]
    public async Task DeleteLastSessionClearsComposerDraft()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "唯一" });
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-draft-{Guid.NewGuid():N}.json");
        using var store = new CopilotStore(api, auth, new DraftStorage(path));
        await store.LoadSessionsAsync();
        await store.SelectSessionAsync("s-1");
        store.SetDraftText("已删会话的草稿");
        store.FlushDraft();
        await store.DeleteSessionAsync("s-1");
        Assert.Null(store.ActiveSessionId);
        Assert.Equal("", store.DraftText);
        Assert.False(File.Exists(path) && new DraftStorage(path).Get("s-1").Length > 0);
        if (File.Exists(path)) File.Delete(path);
    }

    [Fact]
    public async Task CreateSessionMigratesNewSessionDraft()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-draft-{Guid.NewGuid():N}.json");
        using var store = new CopilotStore(api, auth, new DraftStorage(path));
        store.SetDraftText("未发送的新会话草稿");
        store.FlushDraft();
        var created = await store.CreateSessionAsync("新会话");
        Assert.NotNull(created);
        Assert.Equal("s-new", store.ActiveSessionId);
        Assert.Equal("未发送的新会话草稿", store.DraftText);
        Assert.Equal("", store.GetDraftForSession(null));
        if (File.Exists(path)) File.Delete(path);
    }

    [Fact]
    public async Task SendFromNewSessionClearsNewSessionDraft()
    {
        var api = new FakeCopilotApi();
        api.Stream.Add(Frame("done"));
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-draft-{Guid.NewGuid():N}.json");
        using var store = new CopilotStore(api, auth, new DraftStorage(path));
        store.SetDraftText("要发送的内容");
        store.FlushDraft();
        Assert.True(await store.SendAsync("要发送的内容"));
        Assert.Equal("", store.GetDraftForSession(null));
        await WaitUntil(() => !store.IsStreaming);
        if (File.Exists(path)) File.Delete(path);
    }

    [Fact]
    public async Task DeleteSessionRemovesItAndSwitchesActive()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "一" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2", Title = "二" });
        await store.LoadSessionsAsync();
        await store.SelectSessionAsync("s-1");
        await store.DeleteSessionAsync("s-1");
        Assert.Single(store.Sessions);
        Assert.Equal("s-2", store.ActiveSessionId);
    }

    [Fact]
    public async Task RateUpdatesMessageRating()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.History.Add(new AgentHistoryMessage { MessageId = 5, Role = "assistant", Content = "答" });
        await store.SelectSessionAsync("s-1");
        await store.RateAsync(5, "up");
        Assert.Equal("up", store.Messages[0].Rating);
    }

    [Fact]
    public async Task Regenerate_RegenerateMode_KeepsPromptAndReplacesOldAnswer()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "t" });
        api.History.Add(new AgentHistoryMessage { MessageId = 1, Role = "user", Content = "原问题" });
        api.History.Add(new AgentHistoryMessage { MessageId = 2, Role = "assistant", Content = "旧回答" });
        api.RegenerateStream.Add(Frame("delta", e => e.Content = "新回答"));
        api.RegenerateStream.Add(Frame("done", e => e.MessageId = 22));
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.RegenerateAsync(2, "regenerate"));
        var immediate = store.GetMessagesSnapshot();
        Assert.Equal(2, immediate.Count);
        Assert.Equal(MessageRole.User, immediate[0].Role);
        Assert.Equal("原问题", immediate[0].Content);
        Assert.Equal(MessageRole.Assistant, immediate[1].Role);
        await WaitUntil(() => !store.IsStreaming);
        var after = store.GetMessagesSnapshot();
        Assert.Equal(2, after.Count);
        Assert.Equal("原问题", after[0].Content);
        Assert.Equal("新回答", after[1].Content);
        Assert.Equal(22, after[1].ServerId);
        Assert.Equal(new[] { (2L, "regenerate") }, api.RegenerateCalls);
    }

    [Fact]
    public async Task Send_EmptyCreatedSessionId_ResetsIsSubmittingAndAllowsRetry()
    {
        var (store, api, _) = Make();
        api.CreateSessionIdOverride = "";
        Assert.False(await store.SendAsync("你好"));
        Assert.False(store.IsSubmitting);
        Assert.False(store.IsStreaming);
        api.CreateSessionIdOverride = "s-new";
        api.Stream.Add(Frame("done"));
        Assert.True(await store.SendAsync("你好"));
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task Send_CancelledCreateSession_ResetsIsSubmitting()
    {
        var (store, api, _) = Make();
        api.CreateSessionError = new OperationCanceledException();
        Assert.False(await store.SendAsync("你好"));
        Assert.False(store.IsSubmitting);
        api.CreateSessionError = null;
        api.Stream.Add(Frame("done"));
        Assert.True(await store.SendAsync("你好"));
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task AnswerAndApprove_FailureKeepsCardAndSetsError()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("question_request", e =>
        {
            e.QuestionId = "qq-1";
            e.Questions = new List<QuestionSpec> { new() { Id = "q1", Question = "选哪个？", Options = new List<QuestionOption> { new() { Label = "A" } } } };
        }));
        api.Stream.Add(Frame("done"));
        await store.SelectSessionAsync("s-1");
        await store.SendAsync("开始");
        await WaitUntil(() => store.GetQuestionsSnapshot().Count == 1 && !store.IsStreaming);
        api.AnswerResultOverride = new QuestionAnswerReceipt { Success = false, Error = "已超时" };
        await store.AnswerAsync("qq-1", new List<QuestionAnswerItem> { new() { Id = "q1", Selections = { "A" } } }, false);
        Assert.Single(store.Questions);
        Assert.Equal("已超时", store.LastError);
        api.AnswerResultOverride = null;
        await store.AnswerAsync("qq-1", new List<QuestionAnswerItem> { new() { Id = "q1", Selections = { "A" } } }, false);
        Assert.Empty(store.Questions);
        Assert.Equal("A", api.LastAnswerItem?.Selections.FirstOrDefault());

        api.PendingApprovals.Add(new PendingApproval { ApprovalId = "ap-1", ToolName = "read_case" });
        await store.LoadPendingAsync();
        Assert.Single(store.Approvals);
        api.DecideResultOverride = new ApprovalDecideResult { Success = false, Error = "审批失败" };
        await store.ApproveAsync("ap-1", true, null);
        Assert.Single(store.Approvals);
        Assert.Equal("审批失败", store.LastError);
        api.DecideResultOverride = null;
        await store.ApproveAsync("ap-1", false, "no");
        Assert.Empty(store.Approvals);
    }

    [Fact]
    public async Task SelectSession_StaleHistoryAndError_DoNotOverwriteNewerSession()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-1"] = gate;
        api.HistoryBySession["s-1"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 9, Role = "user", Content = "A1" },
        };
        api.HistoryBySession["s-2"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 1, Role = "user", Content = "B1" },
        };
        var s1 = store.SelectSessionAsync("s-1");
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Contains("s-1"); });
        await store.SelectSessionAsync("s-2");
        gate.SetResult();
        await s1;
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Equal("B1", Assert.Single(store.Messages).Content);
        Assert.False(store.IsLoadingHistory);
        Assert.Null(store.LastError);

        // A superseded failure from the abandoned session must not surface on the newer one.
        var errorGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-3"] = errorGate;
        api.HistoryErrors["s-3"] = FachuanException.Http(500, "boom");
        api.Sessions.Add(new AgentSession { SessionId = "s-3" });
        var s3 = store.SelectSessionAsync("s-3");
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Contains("s-3"); });
        await store.SelectSessionAsync("s-2");
        errorGate.SetResult();
        await s3;
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Equal("B1", Assert.Single(store.Messages).Content);
        Assert.False(store.IsLoadingHistory);
        Assert.Null(store.LastError);

        // A current-session failure surfaces, and switching clears LastError.
        api.HistoryErrors["s-4"] = FachuanException.Http(500, "boom");
        api.Sessions.Add(new AgentSession { SessionId = "s-4" });
        await store.SelectSessionAsync("s-4");
        Assert.NotNull(store.LastError);
        Assert.NotNull(store.ErrorMessage);
        await store.SelectSessionAsync("s-2");
        Assert.Null(store.LastError);
        Assert.Null(store.ErrorMessage);
    }

    [Fact]
    public async Task SelectSession_SameSessionReload_WhileStreaming_DoesNotDestroyLiveTurn()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.StreamGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("hello"));
        Assert.True(store.IsStreaming);
        await Task.Delay(30);
        // Reloading the same session mid-stream must be deferred (not clear Messages / orphan pump).
        await store.SelectSessionAsync("s-1");
        Assert.True(store.IsStreaming);
        Assert.NotEmpty(store.Messages);
        api.Stream.Add(Frame("delta", e => e.Content = "答案"));
        api.Stream.Add(Frame("done", e => { e.MessageId = 5; e.FinishReason = "ok"; }));
        api.StreamGate.TrySetResult();
        await WaitUntil(() => !store.IsStreaming);
        Assert.Contains(store.Messages, m => m.Content == "答案");
        Assert.Equal("done", store.LastTurnOutcome);
    }

    [Fact]
    public async Task SelectSession_LateHistory_KeepsOptimisticBubbles()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.HistoryBySession["s-1"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 1, Role = "user", Content = "old-Q" },
            new() { MessageId = 2, Role = "assistant", Content = "old-A" },
        };
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-1"] = gate;
        api.StreamGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var select = store.SelectSessionAsync("s-1");
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Contains("s-1"); });
        // History is still in flight; the user sends a message (optimistic bubbles appended).
        var send = store.SendAsync("new-Q");
        await Task.Delay(30);
        gate.SetResult();
        await select;
        await WaitUntil(() => store.Messages.Any(m => m.Content == "new-Q"));
        Assert.Contains(store.Messages, m => m.Content == "old-Q");
        Assert.Contains(store.Messages, m => m.Content == "new-Q");
        api.StreamGate.TrySetResult();
        await send;
        api.Stream.Add(Frame("done", e => { e.MessageId = 9; e.FinishReason = "ok"; }));
        await WaitUntil(() => !store.IsStreaming);
        api.HistoryGates.Remove("s-1");
    }

    [Fact]
    public async Task Send_CreateSessionAwait_UserSwitchesSession_SendsNothing()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.CreateSessionGate = gate;
        api.CreateSessionIdOverride = "s-new";
        var send = store.SendAsync("hello");
        await Task.Delay(20);
        await store.SelectSessionAsync("s-1");
        gate.SetResult();
        Assert.False(await send);
        Assert.Equal("s-1", store.ActiveSessionId);
        Assert.DoesNotContain(store.Messages, m => m.Content == "hello");
        Assert.False(store.IsSubmitting);
        Assert.False(store.IsStreaming);
    }

    [Fact]
    public async Task StreamErrorAfterDone_DoesNotFlipTerminalOutcome()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("delta", e => e.Content = "ok"));
        api.Stream.Add(Frame("done", e => { e.MessageId = 3; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("hi"));
        await WaitUntil(() => !store.IsStreaming);
        Assert.Equal("done", store.LastTurnOutcome);
        Assert.Null(store.LastError);
    }

    [Fact]
    public async Task Delete_ActiveStreamingSession_FencesPumpAndLoadsNext()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.StreamGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await store.LoadSessionsAsync();
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("hello"));
        Assert.True(store.IsStreaming);
        await store.DeleteSessionAsync("s-1");
        Assert.False(store.IsStreaming);
        Assert.Equal("s-2", store.ActiveSessionId);
        api.Sessions.RemoveAll(s => s.SessionId == "s-1");
        api.StreamGate.TrySetResult();
        await store.SelectSessionAsync("s-2");
        Assert.Equal("s-2", store.ActiveSessionId);
    }

    [Fact]
    public async Task AnswerAsync_DoubleSubmit_SendsOneRequest()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.PendingQuestions.Add(new PendingQuestion
        {
            QuestionId = "q-1",
            SessionId = "s-1",
            Questions = new List<QuestionSpec> { new() { Question = "Q?", Options = new List<QuestionOption>() } },
        });
        await store.SelectSessionAsync("s-1");
        await store.LoadPendingAsync();
        Assert.Single(store.Questions);
        await store.AnswerAsync("q-1", new List<QuestionAnswerItem>(), false);
        await store.AnswerAsync("q-1", new List<QuestionAnswerItem>(), true);
        Assert.Equal(1, api.AnswerQuestionCalls);
        Assert.Empty(store.Questions);
    }

    [Fact]
    public async Task ApproveAsync_DoubleSubmit_SendsOneRequest()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.PendingApprovals.Add(new PendingApproval { ApprovalId = "ap-1", SessionId = "s-1", ToolName = "t" });
        await store.SelectSessionAsync("s-1");
        await store.LoadPendingAsync();
        Assert.Single(store.Approvals);
        await store.ApproveAsync("ap-1", true, null);
        // Second (sequential) submit of the already-removed id is ignored before any API call.
        await store.ApproveAsync("ap-1", false, "no");
        Assert.Equal(1, api.DecideApprovalCalls);
        Assert.Empty(store.Approvals);
    }

    [Fact]
    public async Task Compact_DuringStreaming_IsRejected()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.StreamGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("hello"));
        Assert.False(await store.CompactAsync());
        api.StreamGate.TrySetResult();
        api.Stream.Add(Frame("done", e => { e.MessageId = 1; e.FinishReason = "ok"; }));
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task ApproveAsync_ConcurrentDoubleSubmit_SecondIsIgnored()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.PendingApprovals.Add(new PendingApproval { ApprovalId = "ap-1", SessionId = "s-1", ToolName = "t" });
        await store.SelectSessionAsync("s-1");
        await store.LoadPendingAsync();
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.DecideApprovalGate = gate;
        var first = store.ApproveAsync("ap-1", true, null);
        await Task.Delay(20);
        var second = store.ApproveAsync("ap-1", false, "no");
        gate.SetResult();
        await Task.WhenAll(first, second);
        Assert.Equal(1, api.DecideApprovalCalls);
        Assert.Empty(store.Approvals);
    }

    [Fact]
    public async Task SelectSession_SameSessionReload_KeepsDirtyDraft()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-draft-{Guid.NewGuid():N}.json");
        using var store = new CopilotStore(api, new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}")))), new DraftStorage(path));
        await store.LoadSessionsAsync();
        await store.SelectSessionAsync("s-1");
        store.SetDraftText("正在输入");
        await store.SelectSessionAsync("s-1");
        Assert.Equal("正在输入", store.DraftText);
        Assert.Equal("正在输入", new DraftStorage(path).Get("s-1"));
        Assert.Equal("", store.GetDraftForSession(null));
        if (File.Exists(path)) File.Delete(path);
    }

    [Fact]
    public async Task Delete_BackgroundSession_ClearsItsDraftFromDisk()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-draft-{Guid.NewGuid():N}.json");
        using var store = new CopilotStore(api, new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}")))), new DraftStorage(path));
        await store.LoadSessionsAsync();
        await store.SelectSessionAsync("s-1");
        store.SetDraftText("草稿A");
        store.FlushDraft();
        await store.SelectSessionAsync("s-2");
        store.SetDraftText("草稿B");
        store.FlushDraft();
        await store.DeleteSessionAsync("s-1");
        Assert.Equal("", new DraftStorage(path).Get("s-1"));
        Assert.Equal("草稿B", new DraftStorage(path).Get("s-2"));
        Assert.Equal("草稿B", store.DraftText);
        Assert.Equal("s-2", store.ActiveSessionId);
        if (File.Exists(path)) File.Delete(path);
    }

    [Fact]
    public async Task UploadAttachment_EmptyData_CrossSession_AndConcurrentCounting()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        await store.SelectSessionAsync("s-1");
        Assert.Null(await store.UploadAttachmentAsync("e.pdf", "application/pdf", Array.Empty<byte>()));
        lock (api.UploadGates) Assert.Empty(api.UploadCalls);
        Assert.False(store.IsUploadingAttachment);

        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.UploadGate = gate;
        var upload = store.UploadAttachmentAsync("a.pdf", "application/pdf", new byte[] { 1 });
        await WaitUntil(() => { lock (api.UploadGates) return api.UploadCalls.Count == 1; });
        Assert.True(store.IsUploadingAttachment);
        await store.SelectSessionAsync("s-2");
        gate.SetResult();
        Assert.Null(await upload);
        Assert.Empty(store.GetAttachmentsSnapshot());
        Assert.False(store.IsUploadingAttachment);

        // Two concurrent uploads: the flag stays true until both finish.
        api.UploadGate = null;
        var g1 = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var g2 = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        int callsBefore;
        lock (api.UploadGates)
        {
            api.UploadGates.Enqueue(g1);
            api.UploadGates.Enqueue(g2);
            callsBefore = api.UploadCalls.Count;
        }
        var u1 = store.UploadAttachmentAsync("b1.pdf", "application/pdf", new byte[] { 1 });
        var u2 = store.UploadAttachmentAsync("b2.pdf", "application/pdf", new byte[] { 2 });
        await WaitUntil(() => { lock (api.UploadGates) return api.UploadCalls.Count == callsBefore + 2; });
        Assert.True(store.IsUploadingAttachment);
        g1.SetResult();
        Assert.NotNull(await u1);
        Assert.True(store.IsUploadingAttachment); // second still pending
        g2.SetResult();
        Assert.NotNull(await u2);
        Assert.False(store.IsUploadingAttachment);
        Assert.Equal(new[] { "b1.pdf", "b2.pdf" }, store.GetAttachmentsSnapshot().Select(a => a.Filename));
    }

    [Fact]
    public async Task Send_AttachmentOnly_WireFormatAndUserBubble()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("done"));
        await store.SelectSessionAsync("s-1");
        await store.UploadAttachmentAsync("起诉状.pdf", "application/pdf", new byte[] { 1 });
        await store.UploadAttachmentAsync("证据.docx", "application/octet-stream", new byte[] { 2 });
        Assert.True(await store.SendAsync("   ", null));
        await WaitUntil(() => !store.IsStreaming);
        Assert.Equal("[已上传附件：起诉状.pdf (attachment_id=att-1)]\n[已上传附件：证据.docx (attachment_id=att-2)]", api.LastSentMessage);
        var user = store.Messages.First(m => m.Role == MessageRole.User);
        Assert.Equal("", user.Content);
        Assert.Equal(new[] { "起诉状.pdf", "证据.docx" }, user.AttachmentNames);
        Assert.Empty(store.GetAttachmentsSnapshot());
        var roundTrip = Transcript.UserBubble("wire", api.LastSentMessage!);
        Assert.Equal("", roundTrip.Content);
        Assert.Equal(new[] { "起诉状.pdf", "证据.docx" }, roundTrip.AttachmentNames);
    }

    [Fact]
    public async Task UploadAttachment_Failure_SetsErrorAndClearsUploadingFlag()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        await store.SelectSessionAsync("s-1");
        api.UploadError = FachuanException.Http(500, "upload failed");
        Assert.Null(await store.UploadAttachmentAsync("fail.pdf", "application/pdf", new byte[] { 1 }));
        Assert.False(store.IsUploadingAttachment);
        Assert.Empty(store.GetAttachmentsSnapshot());
        Assert.Contains("500", store.LastError);
    }

    [Fact]
    public async Task LoadOlderHistory_StalePageAfterSwitch_DoesNotTouchNewSession()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        // HasMoreHistory is rows.Count >= 200; seed a full page so load-older is allowed.
        api.HistoryBySession["s-1"] = Enumerable.Range(1, 200)
            .Select(i => new AgentHistoryMessage { MessageId = i, Role = "user", Content = $"m{i}" })
            .ToList();
        api.HistoryBySession["s-2"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 1, Role = "user", Content = "B1" },
        };
        await store.SelectSessionAsync("s-1");
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-1"] = gate;
        api.HistoryErrors["s-1"] = FachuanException.Http(500, "older failed");
        // s-1 is still active: start a load-older (needs HasMoreHistory + a server id).
        Assert.True(store.HasMoreHistory);
        var callsBefore = 0;
        lock (api.HistoryCalls) callsBefore = api.HistoryCalls.Count(c => c == "s-1");
        var loadOlder = store.LoadOlderHistoryAsync();
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Count(c => c == "s-1") > callsBefore; });
        // Hold s-2's own history load open too so the finally guard is what keeps IsLoadingHistory
        // true: without the `request == _historyRequest` check, the stale s-1 page would clear s-2's spinner.
        var gate2 = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-2"] = gate2;
        var select2 = store.SelectSessionAsync("s-2");
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Contains("s-2"); });
        gate.SetResult();
        await loadOlder;
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.True(store.IsLoadingHistory); // s-2 is still loading and owns the flag
        Assert.Null(store.LastError);        // stale s-1 error must not leak into s-2
        Assert.Empty(store.Messages);        // s-2's page hasn't arrived yet
        gate2.SetResult();
        await select2;
        Assert.Equal("B1", Assert.Single(store.Messages).Content);
        Assert.False(store.IsLoadingHistory);
        api.HistoryGates.Remove("s-1");
        api.HistoryGates.Remove("s-2");
    }

    [Fact]
    public async Task SelectSession_WhileStreaming_CancelsOrphanedStreamCts()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.StreamGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("hello"));
        Assert.True(store.IsStreaming);
        await Task.Delay(50);
        await store.SelectSessionAsync("s-2");
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.False(store.IsStreaming);
        // Letting the old gate complete must not resurrect the old pump or touch s-2's messages:
        // the orphaned CTS was already cancelled on switch.
        api.StreamGate.TrySetResult();
        await Task.Delay(50);
        Assert.False(store.IsStreaming);
        Assert.Empty(store.Messages);
        Assert.Null(store.LastError);
        // A new stream in s-2 still works (the orphan cleanup didn't disturb the shared CTS field).
        api.StreamGate = null;
        api.Stream.Add(Frame("done", e => { e.MessageId = 88; e.FinishReason = "ok"; }));
        Assert.True(await store.SendAsync("again"));
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task LoadOlderHistory_SameSessionReentry_StalePageDoesNotLeak()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.HistoryBySession["s-1"] = Enumerable.Range(1, 200)
            .Select(i => new AgentHistoryMessage { MessageId = i, Role = "user", Content = $"m{i}" })
            .ToList();
        api.HistoryBySession["s-2"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 1, Role = "user", Content = "B1" },
        };
        await store.SelectSessionAsync("s-1");
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-1"] = gate;
        int callsBefore;
        lock (api.HistoryCalls) callsBefore = api.HistoryCalls.Count(c => c == "s-1");
        var loadOlder = store.LoadOlderHistoryAsync();
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Count(c => c == "s-1") > callsBefore; });
        // Same-session reentry: switch away and back (SelectSessionAsync bumps _historyRequest).
        api.HistoryGates.Remove("s-1");
        await store.SelectSessionAsync("s-2");
        await store.SelectSessionAsync("s-1");
        // The stale pending page now fails: it must not surface on the refreshed s-1.
        api.HistoryErrors["s-1"] = FachuanException.Http(500, "stale older failed");
        gate.SetResult();
        await loadOlder;
        Assert.Equal("s-1", store.ActiveSessionId);
        Assert.Null(store.LastError);
        Assert.Equal(200, store.Messages.Count);
    }

    [Fact]
    public async Task Send_CreateSessionAwait_UserSwitches_AbandonsSendAndKeepsUserSession()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.HistoryBySession["s-1"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 1, Role = "user", Content = "S1历史" },
        };
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-draft-{Guid.NewGuid():N}.json");
        using var store = new CopilotStore(api, auth, new DraftStorage(path));
        await store.LoadSessionsAsync();
        store.SetDraftText("待发内容");
        store.FlushDraft();
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.CreateSessionGate = gate;
        var send = store.SendAsync("待发内容");
        await WaitUntil(() => api.CreateSessionCalled);
        Assert.True(store.IsSubmitting);
        // User picks an existing session while CreateSession is still awaiting.
        await store.SelectSessionAsync("s-1");
        gate.SetResult();
        Assert.False(await send);
        Assert.Equal("s-1", store.ActiveSessionId);
        Assert.False(store.IsStreaming);
        Assert.False(store.IsSubmitting);
        Assert.Equal("S1历史", Assert.Single(store.Messages).Content);
        Assert.DoesNotContain(store.Messages, m => m.Content.Contains("待发内容"));
        Assert.Null(api.LastSentMessage);
        Assert.Equal("待发内容", new DraftStorage(path).Get(null));
        if (File.Exists(path)) File.Delete(path);
    }

    [Fact]
    public async Task Upload_CreateSessionAwait_UserSwitches_KeepsSelectionAndDropsAttachment()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.CreateSessionGate = gate;
        var upload = store.UploadAttachmentAsync("a.pdf", "application/pdf", new byte[] { 1 });
        await WaitUntil(() => api.CreateSessionCalled);
        await store.SelectSessionAsync("s-1");
        gate.SetResult();
        Assert.Null(await upload);
        Assert.Equal("s-1", store.ActiveSessionId);
        Assert.False(store.IsUploadingAttachment);
        Assert.Empty(store.GetAttachmentsSnapshot());
        lock (api.UploadGates) Assert.Empty(api.UploadCalls);
    }

    [Fact]
    public async Task Send_WhileUploadInFlight_ReturnsFalseAndKeepsDraft()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        await store.SelectSessionAsync("s-1");
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.UploadGate = gate;
        var upload = store.UploadAttachmentAsync("a.pdf", "application/pdf", new byte[] { 1 });
        await WaitUntil(() => { lock (api.UploadGates) return api.UploadCalls.Count == 1; });
        store.SetDraftText("hello");
        Assert.False(await store.SendAsync("hello"));
        Assert.True(store.IsUploadingAttachment);
        Assert.Equal("hello", store.DraftText);
        Assert.Null(api.LastSentMessage);
        gate.SetResult();
        Assert.NotNull(await upload);
        Assert.Single(store.GetAttachmentsSnapshot());
    }

    [Fact]
    public async Task Send_ConcurrentCallers_OnlyOneEntersGate()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.StreamGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.Stream.Add(Frame("done", e => { e.MessageId = 1; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");
        using var start = new ManualResetEventSlim(false);
        var tasks = Enumerable.Range(0, 8).Select(i => Task.Run(async () =>
        {
            start.Wait();
            return await store.SendAsync("msg-" + i);
        })).ToArray();
        start.Set();
        var results = await Task.WhenAll(tasks);
        Assert.Equal(1, results.Count(x => x));
        Assert.True(store.IsStreaming);
        api.StreamGate.TrySetResult();
        await WaitUntil(() => !store.IsStreaming);
        Assert.Equal(2, store.Messages.Count); // one accepted turn only (user + assistant)
    }

    [Fact]
    public async Task Regenerate_ConcurrentCallers_OnlyOneEntersGate()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.History.Add(new AgentHistoryMessage { MessageId = 1, Role = "user", Content = "原问题" });
        api.History.Add(new AgentHistoryMessage { MessageId = 2, Role = "assistant", Content = "旧回答" });
        api.RegenerateStream.Add(Frame("done", e => { e.MessageId = 3; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");
        using var start = new ManualResetEventSlim(false);
        var tasks = Enumerable.Range(0, 8).Select(_ => Task.Run(async () =>
        {
            start.Wait();
            return await store.RegenerateAsync(2);
        })).ToArray();
        start.Set();
        var results = await Task.WhenAll(tasks);
        Assert.Equal(1, results.Count(x => x));
        await WaitUntil(() => !store.IsStreaming);
        Assert.Single(api.RegenerateCalls);
    }

    [Fact]
    public async Task Compact_ConcurrentCallers_OnlyOneEntersGate()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        await store.SelectSessionAsync("s-1");
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.CompactGate = gate;
        using var start = new ManualResetEventSlim(false);
        var tasks = Enumerable.Range(0, 8).Select(_ => Task.Run(async () =>
        {
            start.Wait();
            return await store.CompactAsync();
        })).ToArray();
        start.Set();
        await WaitUntil(() => store.IsCompacting);
        Assert.False(await store.CompactAsync());
        gate.SetResult();
        var results = await Task.WhenAll(tasks);
        Assert.Equal(1, results.Count(x => x));
        Assert.False(store.IsCompacting);
    }

    [Fact]
    public async Task ApplyFrame_StaleGeneration_DoesNotMutateNewerStream()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.HistoryBySession["s-2"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 2, Role = "user", Content = "B1" },
        };
        api.StreamGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("old-Q"));
        var oldGen = (long)typeof(CopilotStore).GetField("_streamGeneration", BindingFlags.NonPublic | BindingFlags.Instance)!.GetValue(store)!;
        var oldBubble = store.Messages.Last().Id;
        await store.SelectSessionAsync("s-2");
        Assert.False(store.IsStreaming);
        var newGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.StreamGate = newGate;
        api.Stream.Clear();
        Assert.True(await store.SendAsync("new-Q"));
        Assert.True(store.IsStreaming);
        // Invoke ApplyFrame directly with the superseded generation + old session id: it must
        // re-check under the lock and drop the frame instead of writing into s-2's live turn.
        var staleDone = Frame("done", e => { e.FinishReason = "ok"; e.ContextUsedTokens = 999; e.ContextTotalTokens = 1000; });
        var apply = typeof(CopilotStore).GetMethod("ApplyFrame", BindingFlags.NonPublic | BindingFlags.Instance)!;
        apply.Invoke(store, new object[] { staleDone, "s-1", oldBubble, oldGen });
        Assert.True(store.IsStreaming);
        Assert.Equal("", store.LastTurnOutcome);
        Assert.Null(store.ContextUsedTokens);
        Assert.Null(store.ContextTotalTokens);
        newGate.SetResult();
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task PumpFinally_StaleSessionId_DoesNotClearNewerStream()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.HistoryBySession["s-2"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 2, Role = "user", Content = "B1" },
        };
        await store.SelectSessionAsync("s-2");
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.StreamGate = gate;
        api.Stream.Clear();
        Assert.True(await store.SendAsync("new-Q"));
        // Wait until the real pump is parked on the gate before clearing it for the stale pump.
        await WaitUntil(() => api.LastSentMessage == "new-Q");
        await Task.Delay(30);
        var gen = (long)typeof(CopilotStore).GetField("_streamGeneration", BindingFlags.NonPublic | BindingFlags.Instance)!.GetValue(store)!;
        var ctsField = typeof(CopilotStore).GetField("_streamCts", BindingFlags.NonPublic | BindingFlags.Instance)!;
        var currentCts = (CancellationTokenSource)ctsField.GetValue(store)!;
        api.StreamGate = null;
        var pump = typeof(CopilotStore).GetMethod("PumpStreamAsync", BindingFlags.NonPublic | BindingFlags.Instance)!;
        var staleCts = CancellationTokenSource.CreateLinkedTokenSource(CancellationToken.None);
        var task = (Task)pump.Invoke(store, new object?[] { "s-1", "old", null, "k", Guid.NewGuid().ToString(), gen, staleCts })!;
        await task;
        // Same generation value but a non-active session must not clear the newer stream's flags.
        Assert.True(store.IsStreaming);
        Assert.Same(currentCts, ctsField.GetValue(store));
        Assert.Equal("", store.LastTurnOutcome);
        gate.SetResult();
        await WaitUntil(() => !store.IsStreaming);
    }

    [Fact]
    public async Task Delete_ActiveStreamingSession_FencesOldPumpAndSelectsNext()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.HistoryBySession["s-2"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 3, Role = "user", Content = "B1" },
        };
        await store.LoadSessionsAsync();
        await store.SelectSessionAsync("s-1");
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.StreamGate = gate;
        Assert.True(await store.SendAsync("hello"));
        Assert.True(store.IsStreaming);
        await store.DeleteSessionAsync("s-1");
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.False(store.IsStreaming);
        Assert.Equal("B1", Assert.Single(store.Messages).Content);
        gate.TrySetResult();
        await Task.Delay(30);
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Equal("B1", Assert.Single(store.Messages).Content);
        Assert.False(store.IsStreaming);
    }

    [Fact]
    public async Task Dispose_WhileCreateSessionPending_DoesNotStartPumpOrTouchDraft()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-draft-{Guid.NewGuid():N}.json");
        var store = new CopilotStore(api, auth, new DraftStorage(path));
        store.SetDraftText("草稿");
        store.FlushDraft();
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.CreateSessionGate = gate;
        var send = store.SendAsync("hello");
        await WaitUntil(() => api.CreateSessionCalled);
        store.Dispose();
        gate.SetResult();
        Assert.False(await send);
        Assert.Null(store.ActiveSessionId);
        Assert.False(store.IsStreaming);
        Assert.False(store.IsSubmitting);
        Assert.Null(api.LastSentMessage);
        Assert.Equal("草稿", new DraftStorage(path).Get(null));
        if (File.Exists(path)) File.Delete(path);
    }

    [Fact]
    public async Task Dispose_DuringHistoryLoad_DoesNotApplyHistory()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.HistoryBySession["s-1"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 1, Role = "user", Content = "A1" },
        };
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-1"] = gate;
        var select = store.SelectSessionAsync("s-1");
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Contains("s-1"); });
        store.Dispose();
        gate.SetResult();
        await select;
        Assert.Empty(store.Messages);
    }

    [Fact]
    public void Dispose_IgnoresLaterDraftWritesFromOldStore()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-draft-{Guid.NewGuid():N}.json");
        var store = new CopilotStore(api, auth, new DraftStorage(path));
        store.SetDraftText("before");
        store.FlushDraft();
        store.Dispose();
        store.SetDraftText("after");
        store.FlushDraft();
        Assert.Equal("before", new DraftStorage(path).Get(null));
        if (File.Exists(path)) File.Delete(path);
    }

    [Fact]
    public async Task Stress_SwitchingSessionWhileStreaming_DoesNotLeakOldTurnState()
    {
        var (store, api, _) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.HistoryBySession["s-1"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 1, Role = "user", Content = "A1" },
        };
        api.HistoryBySession["s-2"] = new List<AgentHistoryMessage>
        {
            new() { MessageId = 2, Role = "user", Content = "B1" },
        };
        for (var i = 0; i < 40; i++)
        {
            api.Stream.Clear();
            api.Stream.Add(Frame("delta", e => e.Content = "X"));
            api.Stream.Add(Frame("done", e =>
            {
                e.FinishReason = "ok";
                e.ContextUsedTokens = 999;
                e.ContextTotalTokens = 1000;
            }));
            await store.SelectSessionAsync("s-1");
            Assert.True(await store.SendAsync("q" + i));
            var switchTask = Task.Run(() => store.SelectSessionAsync("s-2"));
            await switchTask;
            await WaitUntil(() => !store.IsStreaming && store.ActiveSessionId == "s-2");
            await Task.Delay(5);
            Assert.Equal("s-2", store.ActiveSessionId);
            Assert.Equal("B1", Assert.Single(store.Messages).Content);
            Assert.Null(store.ContextUsedTokens);
            Assert.Null(store.ContextTotalTokens);
        }
    }

    [Fact]
    public async Task ToolBurstCoalescesMessagesIntoAtMostThreeEvents()
    {
        var (store, api, events) = MakeWithSync();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "工具" });
        for (var i = 0; i < 10; i++)
        {
            var callId = $"tc-{i}";
            api.Stream.Add(Frame("tool_call", e => { e.ToolCallId = callId; e.Name = "read_case"; }));
            api.Stream.Add(Frame("tool_result", e => { e.ToolCallId = callId; e.Result = "ok-" + i; }));
            api.Stream.Add(Frame("delta", e => e.Content = "x"));
            if (i == 0)
            {
                api.Stream.Add(Frame("approval_request", e =>
                {
                    e.ApprovalId = "ap-1";
                    e.SessionId = "s-1";
                    e.ToolName = "rewrite";
                }));
            }
        }
        api.Stream.Add(Frame("done", e => { e.MessageId = 77; e.FinishReason = "ok"; }));
        await store.SelectSessionAsync("s-1");
        lock (events) events.Clear();

        Assert.True(await store.SendAsync("查十个工具"));
        await WaitUntil(() => !store.IsStreaming && store.Messages.Any(m => m.ServerId == 77));
        await Task.Delay(80); // let any trailing 33ms timer tick fire: it must not raise a 4th Messages

        Assert.InRange(CountOf(events, StoreEvent.Messages), 2, 3); // Send commit + <=1 coalesced tick + done
        Assert.Equal(1, CountOf(events, StoreEvent.Approvals)); // approvals stay immediate, never coalesced
        Assert.Single(store.Approvals);
        var snapshot = store.GetMessagesSnapshot();
        Assert.Equal(12, snapshot.Count); // user + assistant + 10 tool rows
        var tools = snapshot.Where(m => m.Role == MessageRole.Tool).ToList();
        Assert.Equal(10, tools.Count);
        for (var i = 0; i < 10; i++)
        {
            var tool = Assert.Single(tools, t => t.ToolCallId == $"tc-{i}");
            Assert.Equal("read_case", tool.ToolName);
            Assert.Equal("ok-" + i, tool.Content);
            Assert.Equal(ToolState.Ok, tool.ToolState);
        }
        store.Dispose();
    }

    [Fact]
    public async Task PureToolStreamWithoutDeltaFlushesMessagesOnTick()
    {
        var (store, api, events) = MakeWithSync();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.Stream.Add(Frame("tool_call", e => { e.ToolCallId = "tc-1"; e.Name = "read_case"; }));
        api.Stream.Add(Frame("tool_result", e => { e.ToolCallId = "tc-1"; e.Result = "ok"; }));
        api.Stream.Add(Frame("done", e => { e.MessageId = 5; e.FinishReason = "ok"; }));
        // Park the stream right before done: no delta frame ever arrives, so only the 33ms tick
        // can deliver the tool row to the UI.
        api.FrameHook = async (frame, _) =>
        {
            if (frame.Event.EventType == "done") await release.Task;
        };
        await store.SelectSessionAsync("s-1");
        lock (events) events.Clear();

        Assert.True(await store.SendAsync("先调工具"));
        await WaitUntil(() => CountOf(events, StoreEvent.Messages) >= 2);
        Assert.True(store.IsStreaming);
        Assert.Contains(store.GetMessagesSnapshot(), m => m.Role == MessageRole.Tool && m.ToolCallId == "tc-1");
        release.SetResult();
        await WaitUntil(() => !store.IsStreaming);
        await Task.Delay(80);

        Assert.InRange(CountOf(events, StoreEvent.Messages), 2, 3);
        var tool = Assert.Single(store.GetMessagesSnapshot(), m => m.Role == MessageRole.Tool);
        Assert.Equal("ok", tool.Content);
        Assert.Equal(ToolState.Ok, tool.ToolState);
        store.Dispose();
    }

    [Fact]
    public async Task StopWithPendingToolRowsFlushesOnceAndTrailingTimerIsHarmless()
    {
        var (store, api, events) = MakeWithSync();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("tool_call", e => { e.ToolCallId = "tc-9"; e.Name = "read_case"; }));
        api.Stream.Add(Frame("tool_result", e => { e.ToolCallId = "tc-9"; e.Result = "cancelled-ok"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 9));
        api.FrameHook = async (frame, ct) =>
        {
            if (frame.Event.EventType == "done") await Task.Delay(Timeout.InfiniteTimeSpan, ct);
        };
        await store.SelectSessionAsync("s-1");
        lock (events) events.Clear();

        Assert.True(await store.SendAsync("x"));
        await WaitUntil(() => store.GetMessagesSnapshot().Any(m => m.Role == MessageRole.Tool && m.Content == "cancelled-ok"));
        await store.StopAsync();
        await WaitUntil(() => !store.IsStreaming);
        await Task.Delay(80); // the still-armed timer may fire StreamTick, never a second Messages

        var seq = Snapshot(events);
        Assert.Equal(2, seq.Count(e => e == StoreEvent.Messages)); // Send commit + exactly one final flush
        Assert.Contains(StoreEvent.StreamFinished, seq);
        var tool = Assert.Single(store.GetMessagesSnapshot(), m => m.Role == MessageRole.Tool);
        Assert.Equal(ToolState.Ok, tool.ToolState);
        Assert.False(tool.Streaming);
        store.Dispose();
    }

    [Fact]
    public async Task DisposeWithPendingToolTickRaisesNothingAfterDispose()
    {
        var (store, api, events) = MakeWithSync();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.Stream.Add(Frame("tool_call", e => { e.ToolCallId = "d1"; e.Name = "read"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        api.FrameHook = async (frame, _) =>
        {
            if (frame.Event.EventType == "done") await release.Task;
        };
        await store.SelectSessionAsync("s-1");
        lock (events) events.Clear();

        Assert.True(await store.SendAsync("x"));
        await WaitUntil(() => store.GetMessagesSnapshot().Any(m => m.Role == MessageRole.Tool));
        store.Dispose();
        var atDispose = Snapshot(events).Count;
        release.SetResult();
        await Task.Delay(80);

        Assert.Equal(atDispose, Snapshot(events).Count);
    }

    [Fact]
    public async Task ErrorFrameWithPendingToolRowsFlushesMessagesBeforeError()
    {
        var (store, api, events) = MakeWithSync();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Stream.Add(Frame("tool_call", e => { e.ToolCallId = "tc-e"; e.Name = "read_case"; }));
        api.Stream.Add(Frame("tool_result", e => { e.ToolCallId = "tc-e"; e.Result = "partial"; }));
        api.Stream.Add(Frame("error"));
        await store.SelectSessionAsync("s-1");
        lock (events) events.Clear();

        Assert.True(await store.SendAsync("x"));
        await WaitUntil(() => !store.IsStreaming);
        await Task.Delay(80);

        var seq = Snapshot(events);
        Assert.Equal(2, seq.Count(e => e == StoreEvent.Messages)); // Send commit + error-frame row flush
        Assert.Contains(StoreEvent.Error, seq);
        Assert.True(seq.IndexOf(StoreEvent.Error) > seq.IndexOf(StoreEvent.Messages));
        Assert.Contains(StoreEvent.StreamFinished, seq);
        var tool = Assert.Single(store.GetMessagesSnapshot(), m => m.Role == MessageRole.Tool);
        Assert.Equal("partial", tool.Content);
        var assistant = Assert.Single(store.GetMessagesSnapshot(), m => m.Role == MessageRole.Assistant);
        Assert.True(assistant.Failed);
        // Terminal paths (error frame without done -> FinishStream) must collapse the thinking header.
        Assert.True(assistant.ThinkingDone);
        store.Dispose();
    }
}
