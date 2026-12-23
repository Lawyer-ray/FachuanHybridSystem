using System.Reflection;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class CoreP2ReproTests
{
    private static (CopilotStore Store, FakeCopilotApi Api) Make()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var prev = SynchronizationContext.Current;
        SynchronizationContext.SetSynchronizationContext(null);
        try { return (new CopilotStore(api, auth), api); }
        finally { SynchronizationContext.SetSynchronizationContext(prev); }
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

    /// <summary>
    /// P2-2: LoadPendingAsync read ActiveSessionId outside _lock. Select(s-2) queues on _lock,
    /// LoadPending reads active=s-1 then queues behind it; Select resets to s-2 and clears cards;
    /// LoadPending then merges the fetched s-1 approval into s-2 (active snapshot was stale).
    /// </summary>
    [Fact]
    public async Task Repro_LoadPending_StaleActive_MergesOldSessionCardAfterSwitch()
    {
        var (store, api) = Make();
        await store.SelectSessionAsync("s-1");
        Assert.Equal("s-1", store.ActiveSessionId);
        api.PendingApprovals.Add(new PendingApproval { ApprovalId = "ap-old", SessionId = "s-1", ToolName = "t" });

        var gate2 = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-2"] = gate2;
        var lockObj = typeof(CopilotStore).GetField("_lock", BindingFlags.NonPublic | BindingFlags.Instance)!.GetValue(store)!;

        Task sel, load;
        lock (lockObj)
        {
            sel = Task.Run(() => store.SelectSessionAsync("s-2"));
            Thread.Sleep(60); // Select(s-2) queued on _lock (suspends on gate2 after reset)
            load = Task.Run(() => store.LoadPendingAsync()); // old: reads active=s-1 outside lock, then queues
            Thread.Sleep(60);
        }
        await WaitUntil(() => store.ActiveSessionId == "s-2"); // Select's reset ran first
        await load;
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Empty(store.Approvals); // baseline: ap-old leaked into s-2

        gate2.SetResult();
        await sel;
        Assert.Equal("s-2", store.ActiveSessionId);
    }

    /// <summary>P2-3 StopAsync had no _disposed guard: after Dispose it still called AbortAsync and
    /// wrote LastError from the failure path.</summary>
    [Fact]
    public async Task Repro_StopAsync_AfterDispose_DoesNotAbortOrSetError()
    {
        var (store, api) = Make();
        await store.SelectSessionAsync("s-1");
        store.Dispose();
        api.AbortError = FachuanException.Http(500, "abort boom");
        await store.StopAsync();
        Assert.False(api.AbortCalled);
        Assert.Null(store.LastError);
    }

    /// <summary>P2-3 ApproveAsync failure paths (result.Success=false and exception) set LastError
    /// without checking whether the session switched while the API call was in flight.</summary>
    [Fact]
    public async Task Repro_Approve_FailureAfterSwitch_DoesNotSetErrorOnNewSession()
    {
        var (store, api) = Make();
        api.PendingApprovals.Add(new PendingApproval { ApprovalId = "ap-1", SessionId = "s-1", ToolName = "t" });
        await store.SelectSessionAsync("s-1");
        await store.LoadPendingAsync();
        Assert.Single(store.Approvals);

        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.DecideApprovalGate = gate;
        api.DecideResultOverride = new ApprovalDecideResult { Success = false, Error = "审批失败" };
        var approve = store.ApproveAsync("ap-1", true, null);
        await WaitUntil(() => api.DecideApprovalCalls == 1);
        await store.SelectSessionAsync("s-2");
        Assert.Null(store.LastError);
        gate.SetResult();
        await approve;
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Null(store.LastError); // baseline: "审批失败"

        // Exception branch: reload a card on s-2, then switch away while Decide is in flight.
        api.PendingApprovals.Clear();
        api.PendingApprovals.Add(new PendingApproval { ApprovalId = "ap-2", SessionId = "s-2", ToolName = "t" });
        await store.LoadPendingAsync();
        var gate2 = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.DecideApprovalGate = gate2;
        var approve2 = store.ApproveAsync("ap-2", true, null);
        await WaitUntil(() => api.DecideApprovalCalls == 2);
        await store.SelectSessionAsync("s-1");
        gate2.SetException(FachuanException.Http(500, "approve boom"));
        await approve2;
        Assert.Null(store.LastError); // baseline: "approve boom"
    }

    /// <summary>P2-3 AnswerAsync failure result after a session switch must not set the new session's error.</summary>
    [Fact]
    public async Task Repro_Answer_FailureAfterSwitch_DoesNotSetErrorOnNewSession()
    {
        var (store, api) = Make();
        api.PendingQuestions.Add(new PendingQuestion
        {
            QuestionId = "q-1",
            SessionId = "s-1",
            Questions = new List<QuestionSpec> { new() { Question = "Q?", Options = new List<QuestionOption>() } },
        });
        await store.SelectSessionAsync("s-1");
        await store.LoadPendingAsync();
        Assert.Single(store.Questions);

        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.AnswerGate = gate;
        api.AnswerResultOverride = new QuestionAnswerReceipt { Success = false, Error = "已超时" };
        var answer = store.AnswerAsync("q-1", new List<QuestionAnswerItem>(), false);
        await WaitUntil(() => api.AnswerQuestionCalls == 1);
        await store.SelectSessionAsync("s-2");
        gate.SetResult();
        await answer;
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Null(store.LastError); // baseline: "已超时"
    }

    /// <summary>P2-3 CompactAsync catch only checked _disposed, not whether the session switched.</summary>
    [Fact]
    public async Task Repro_Compact_FailureAfterSwitch_DoesNotSetErrorOnNewSession()
    {
        var (store, api) = Make();
        await store.SelectSessionAsync("s-1");
        var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.CompactGate = gate;
        var compact = store.CompactAsync();
        await WaitUntil(() => store.IsCompacting);
        await store.SelectSessionAsync("s-2");
        Assert.Null(store.LastError);
        gate.SetException(FachuanException.Http(500, "compact boom"));
        Assert.False(await compact);
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Null(store.LastError); // baseline: "compact boom"
        Assert.False(store.IsCompacting);
    }
}
