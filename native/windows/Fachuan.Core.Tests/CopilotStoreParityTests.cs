using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Mac-parity store wiring: control-frame receipts (ui_action / ui_snapshot_request /
/// device_tool_call), run control (follow-up / clear-queue / tool cancel / replay), the task
/// centre, skills / MCP / approval mode / usage / bots / search / folders, multi-lane specs and
/// the stats refresh hook. All data is fabricated; no test touches the network.
/// </summary>
public class CopilotStoreParityTests
{
    /// <summary>Runs Posted callbacks inline on the posting thread, preserving Raise() order.</summary>
    private sealed class InlineSyncContext : SynchronizationContext
    {
        public override void Post(SendOrPostCallback d, object? state) => d(state);
        public override void Send(SendOrPostCallback d, object? state) => d(state);
    }

    private static (CopilotStore Store, FakeCopilotApi Api, List<StoreEvent> Events) Make()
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

    private static int CountOf(List<StoreEvent> events, StoreEvent evt)
    {
        lock (events) return events.Count(e => e == evt);
    }

    private static List<StoreEvent> Snapshot(List<StoreEvent> events)
    {
        lock (events) return events.ToList();
    }

    private static JsonElement Json(string raw) => JsonDocument.Parse(raw).RootElement.Clone();

    private static async Task<(CopilotStore Store, FakeCopilotApi Api, List<StoreEvent> Events)> SelectedAsync(
        params string[] sessionIds)
    {
        var made = Make();
        foreach (var id in sessionIds)
        {
            made.Api.Sessions.Add(new AgentSession { SessionId = id, Title = id });
        }
        await made.Store.SelectSessionAsync(sessionIds[0]);
        await WaitUntil(() => !made.Store.IsLoadingHistory);
        return made;
    }

    // MARK: - Control-frame receipts

    [Fact]
    public async Task UiAction_UiCopilotOpenAnswersOk_OtherActionsAnswerUnsupported()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        api.Stream.Add(Frame("ui_action", e => { e.CallId = "c-open"; e.Action = "ui_copilot_open"; }));
        api.Stream.Add(Frame("ui_action", e => { e.CallId = "c-nav"; e.Action = "ui_navigate"; }));
        api.Stream.Add(Frame("done", e => { e.MessageId = 1; e.FinishReason = "ok"; }));
        Assert.True(await store.SendAsync("打开案件"));
        await WaitUntil(() => !store.IsStreaming && api.UiActionResults.Count == 2);

        var opened = Assert.Single(api.UiActionResults, r => r.CallId == "c-open");
        Assert.Equal("ok", opened.Outcome);
        Assert.Equal("", opened.Code);
        Assert.Equal("", opened.Detail);
        Assert.Equal("native", opened.ObservedLocation);

        var unsupported = Assert.Single(api.UiActionResults, r => r.CallId == "c-nav");
        Assert.Equal("aborted", unsupported.Outcome);
        Assert.Equal("unsupported", unsupported.Code);
        Assert.Contains("Web", unsupported.Detail);
        Assert.Equal("native", unsupported.ObservedLocation);
        Assert.Null(store.LastError);
        store.Dispose();
    }

    [Fact]
    public async Task UiAction_DuplicateCallIdInSameTurnAnsweredOnce_NewTurnAnswersAgain()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        api.Stream.Add(Frame("ui_action", e => { e.CallId = "c-1"; e.Action = "ui_copilot_open"; }));
        api.Stream.Add(Frame("ui_action", e => { e.CallId = "c-1"; e.Action = "ui_copilot_open"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        Assert.True(await store.SendAsync("一"));
        await WaitUntil(() => !store.IsStreaming);
        await WaitUntil(() => api.UiActionResults.Count == 1);
        await Task.Delay(50);
        Assert.Single(api.UiActionResults);

        // The dedupe set is per turn: a new turn may legitimately reuse the call id.
        api.Stream.Clear();
        api.Stream.Add(Frame("ui_action", e => { e.CallId = "c-1"; e.Action = "ui_copilot_open"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 2));
        Assert.True(await store.SendAsync("二"));
        await WaitUntil(() => !store.IsStreaming && api.UiActionResults.Count == 2);
        store.Dispose();
    }

    [Fact]
    public async Task UiAction_ReceiptFailureIsSilentAndDoesNotBreakTheStream()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        var faults = new List<Exception>();
        store.PumpFaulted += e => faults.Add(e);
        api.UiActionResultError = FachuanException.Network("receipt boom");
        api.Stream.Add(Frame("ui_action", e => { e.CallId = "c-1"; e.Action = "ui_copilot_open"; }));
        api.Stream.Add(Frame("delta", e => e.Content = "答复"));
        api.Stream.Add(Frame("done", e => { e.MessageId = 3; e.FinishReason = "ok"; }));
        Assert.True(await store.SendAsync("问"));
        await WaitUntil(() => !store.IsStreaming && faults.Count == 1);

        Assert.Equal("done", store.LastTurnOutcome);
        Assert.Null(store.LastError);
        var assistant = Assert.Single(store.GetMessagesSnapshot(), m => m.Role == MessageRole.Assistant);
        Assert.Equal("答复", assistant.Content);
        Assert.False(assistant.Failed);
        store.Dispose();
    }

    [Fact]
    public async Task UiSnapshotRequest_AnswersNativeEmptyState_AndDedupesPerTurn()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        api.Stream.Add(Frame("ui_snapshot_request", e => { e.RequestId = "r-1"; e.Route = "/cases"; }));
        api.Stream.Add(Frame("ui_snapshot_request", e => { e.RequestId = "r-1"; e.Route = "/cases"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        Assert.True(await store.SendAsync("快照"));
        await WaitUntil(() => !store.IsStreaming);
        await WaitUntil(() => api.UiSnapshots.Count == 1);
        await Task.Delay(50);

        var snapshot = Assert.Single(api.UiSnapshots);
        Assert.Equal("r-1", snapshot.RequestId);
        Assert.Equal("native", snapshot.Route);
        Assert.Equal("原生端无页面状态", snapshot.Note);
        Assert.NotNull(api.LastSnapshotArgs);
        Assert.Equal("{}", api.LastSnapshotArgs!.Value.State);
        Assert.Equal("{}", api.LastSnapshotArgs.Value.PrivateState);
        Assert.Empty(api.LastSnapshotArgs.Value.Available);
        Assert.Empty(api.LastSnapshotArgs.Value.Blocked);
        store.Dispose();
    }

    [Fact]
    public async Task UiSnapshotRequest_FailureIsSilent()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        var faults = new List<Exception>();
        store.PumpFaulted += e => faults.Add(e);
        api.UiSnapshotError = FachuanException.Network("snapshot boom");
        api.Stream.Add(Frame("ui_snapshot_request", e => e.RequestId = "r-2"));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        Assert.True(await store.SendAsync("快照"));
        await WaitUntil(() => !store.IsStreaming && faults.Count == 1);

        Assert.Equal("done", store.LastTurnOutcome);
        Assert.Null(store.LastError);
        Assert.Single(api.UiSnapshots);
        store.Dispose();
    }

    [Fact]
    public async Task DeviceToolCall_EntersPendingList_Deduped_AndRespondPostsResult()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        api.Stream.Add(Frame("device_tool_call", e =>
        {
            e.CallId = "d-1";
            e.ToolName = "read_local_file";
            e.ToolArgs = Json("""{"path":"/授权目录/合同.pdf"}""");
            e.RequiresApproval = false;
        }));
        api.Stream.Add(Frame("device_tool_call", e => { e.CallId = "d-1"; e.ToolName = "read_local_file"; }));
        api.Stream.Add(Frame("device_tool_call", e => { e.CallId = "d-2"; e.ToolName = "list_dir"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        Assert.True(await store.SendAsync("读本地文件"));
        await WaitUntil(() => !store.IsStreaming && store.GetPendingDeviceToolsSnapshot().Count == 2);

        var first = Assert.Single(store.GetPendingDeviceToolsSnapshot(), t => t.CallId == "d-1");
        Assert.Equal("read_local_file", first.ToolName);
        Assert.False(first.RequiresApproval); // explicit false is honoured
        Assert.Equal("/授权目录/合同.pdf", first.ToolArgs!.Value.GetProperty("path").GetString());
        Assert.Equal("s-1", first.SessionId);

        // Missing requires_approval defaults to true: confirmation must never be skipped.
        var second = Assert.Single(store.GetPendingDeviceToolsSnapshot(), t => t.CallId == "d-2");
        Assert.True(second.RequiresApproval);
        Assert.True(CountOf(events, StoreEvent.DeviceTools) >= 1);

        var receipt = await store.RespondDeviceToolAsync("d-1", "ok", Json("""{"chars":42}"""), 12);
        Assert.NotNull(receipt);
        Assert.True(receipt!.Accepted);
        var posted = Assert.Single(api.DeviceToolResults);
        Assert.Equal(("d-1", "read_local_file", "ok"), posted);
        Assert.Equal(12, api.LastDeviceToolArgs!.Value.DurationMs);
        Assert.Equal("""{"chars":42}""", api.LastDeviceToolArgs.Value.Output!.Value.GetRawText());
        Assert.Equal("d-2", Assert.Single(store.GetPendingDeviceToolsSnapshot()).CallId);

        // Already answered: no second request.
        Assert.Null(await store.RespondDeviceToolAsync("d-1", "ok"));
        Assert.Single(api.DeviceToolResults);
        store.Dispose();
    }

    [Fact]
    public async Task DeviceToolCall_TransportFailure_KeepsPendingRowAndSurfacesError()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        api.Stream.Add(Frame("device_tool_call", e => { e.CallId = "d-9"; e.ToolName = "list_dir"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        Assert.True(await store.SendAsync("列目录"));
        await WaitUntil(() => !store.IsStreaming && store.GetPendingDeviceToolsSnapshot().Count == 1);

        api.DeviceToolResultError = FachuanException.Network("回执失败");
        Assert.Null(await store.RespondDeviceToolAsync("d-9", "ok"));
        Assert.Single(store.GetPendingDeviceToolsSnapshot());
        Assert.False(string.IsNullOrEmpty(store.LastError));
        Assert.Single(api.DeviceToolResults); // the attempt is recorded by the fake, no receipt returned
        store.Dispose();
    }

    // MARK: - Run control

    [Fact]
    public async Task FollowUpAndClearQueue_ForwardToApi_WithNormalizedText()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        var (success, disposition) = await store.FollowUpAsync("  第二问\r\n补充 ");
        Assert.True(success);
        Assert.Equal("queued", disposition);
        var call = Assert.Single(api.FollowUpCalls);
        Assert.Equal("s-1", call.SessionId);
        Assert.Equal("第二问\n补充", call.Message);

        var receipt = await store.ClearQueueAsync();
        Assert.NotNull(receipt);
        Assert.True(receipt!.Success);
        Assert.Equal("s-1", Assert.Single(api.ClearQueueCalls));
        store.Dispose();
    }

    [Fact]
    public async Task CancelTool_Ok_MarksRunningToolRowStopped()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.Stream.Add(Frame("tool_call", e => { e.ToolCallId = "tc-1"; e.Name = "read_case"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        api.FrameHook = async (frame, _) =>
        {
            if (frame.Event.EventType == "done") await release.Task;
        };
        Assert.True(await store.SendAsync("跑工具"));
        await WaitUntil(() => store.GetMessagesSnapshot().Any(m => m.Role == MessageRole.Tool && m.ToolCallId == "tc-1"));

        var receipt = await store.CancelToolAsync("tc-1");
        Assert.NotNull(receipt);
        Assert.True(receipt!.Ok);
        Assert.Equal(("s-1", "tc-1"), Assert.Single(api.CancelToolCalls));
        var tool = Assert.Single(store.GetMessagesSnapshot(), m => m.Role == MessageRole.Tool);
        Assert.Equal(ToolState.Stopped, tool.ToolState);
        Assert.NotNull(tool.ToolEndedAt);

        release.SetResult();
        await WaitUntil(() => !store.IsStreaming);
        store.Dispose();
    }

    [Fact]
    public async Task CancelTool_NotOk_SurfacesReasonWithoutStoppingRow()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.Stream.Add(Frame("tool_call", e => { e.ToolCallId = "tc-2"; e.Name = "read_case"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        api.FrameHook = async (frame, _) =>
        {
            if (frame.Event.EventType == "done") await release.Task;
        };
        api.CancelToolReceiptOverride = new ToolCancelReceipt { Ok = false, Reason = "工具已完成", ToolCallId = "tc-2" };
        Assert.True(await store.SendAsync("跑工具"));
        await WaitUntil(() => store.GetMessagesSnapshot().Any(m => m.Role == MessageRole.Tool && m.ToolCallId == "tc-2"));

        var receipt = await store.CancelToolAsync("tc-2");
        Assert.NotNull(receipt);
        Assert.False(receipt!.Ok);
        Assert.Equal("工具已完成", store.LastError);
        var tool = Assert.Single(store.GetMessagesSnapshot(), m => m.Role == MessageRole.Tool);
        Assert.Equal(ToolState.Running, tool.ToolState);
        Assert.Null(tool.ToolEndedAt);

        release.SetResult();
        await WaitUntil(() => !store.IsStreaming);
        store.Dispose();
    }

    [Fact]
    public async Task ReplayEvents_MergesOnlyApprovalAndQuestionControlFrames()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        api.ReplayResult.Add(Frame("delta", e => e.Content = "不应重放").Event);
        api.ReplayResult.Add(Frame("approval_request", e => { e.ApprovalId = "ap-1"; e.SessionId = "s-1"; e.ToolName = "write"; }).Event);
        api.ReplayResult.Add(Frame("approval_request", e => { e.ApprovalId = "ap-1"; e.SessionId = "s-1"; e.ToolName = "write"; }).Event);
        api.ReplayResult.Add(Frame("question_request", e =>
        {
            e.QuestionId = "q-1";
            e.SessionId = "s-1";
            e.Questions = new List<QuestionSpec> { new() { Question = "是否继续？" } };
        }).Event);
        api.ReplayResult.Add(Frame("done", e => e.MessageId = 99).Event);

        var control = await store.ReplayEventsAsync(42);
        Assert.Equal(("s-1", 42L), Assert.Single(api.ReplayCalls));
        Assert.Equal(3, control.Count); // 2 approval + 1 question; delta / done never replayed
        Assert.Equal("ap-1", Assert.Single(store.GetApprovalsSnapshot()).ApprovalId);
        Assert.Equal("q-1", Assert.Single(store.GetQuestionsSnapshot()).QuestionId);
        Assert.Empty(store.GetMessagesSnapshot()); // deltas never touch the transcript
        Assert.True(CountOf(events, StoreEvent.Approvals) >= 1);

        // Replaying the same window again must not duplicate the cards.
        await store.ReplayEventsAsync(42);
        Assert.Single(store.GetApprovalsSnapshot());
        Assert.Single(store.GetQuestionsSnapshot());
        store.Dispose();
    }

    // MARK: - Background work / task centre

    [Fact]
    public async Task FetchBackground_SetsState_AndStaleSessionAnswerDoesNotLeak()
    {
        var (store, api, events) = await SelectedAsync("s-1", "s-2");
        api.BackgroundItems.Add(new BackgroundItem { Kind = "subtask", Id = "t-1", Label = "检索", Status = "running" });
        api.BackgroundRunning = 1;

        var background = await store.FetchBackgroundAsync("s-1");
        Assert.NotNull(background);
        Assert.Equal("s-1", store.GetBackgroundSnapshot()!.SessionId);
        Assert.Equal(1, store.GetBackgroundSnapshot()!.Running);
        Assert.Equal("检索", Assert.Single(store.GetBackgroundSnapshot()!.Items).Label);
        Assert.Equal("s-1", Assert.Single(api.BackgroundCalls));
        Assert.True(CountOf(events, StoreEvent.Tasks) >= 1);

        // The user already switched to s-2: the answer for the old session must not land.
        await store.SelectSessionAsync("s-2");
        await WaitUntil(() => store.ActiveSessionId == "s-2");
        Assert.Null(store.GetBackgroundSnapshot());
        await store.FetchBackgroundAsync("s-1");
        Assert.Null(store.GetBackgroundSnapshot());
        store.Dispose();
    }

    [Fact]
    public async Task SubmitTask_RecordsReceipt_RequestsTasks_AndRefreshesSessions()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        var listBefore = api.ListSessionsCalls;
        var receipt = await store.SubmitTaskAsync("整理证据目录", "证据目录", SessionScope.Chat(), "bot-7");
        Assert.NotNull(receipt);
        var call = Assert.Single(api.SubmitTaskCalls);
        Assert.Equal(("整理证据目录", "证据目录", "chat", "bot-7"), call);
        Assert.Equal("s-task", store.GetTaskReceiptSnapshot()!.SessionId);
        Assert.Equal("queued", store.GetTaskReceiptSnapshot()!.TaskState);
        Assert.True(CountOf(events, StoreEvent.Tasks) >= 1);
        Assert.True(api.ListSessionsCalls > listBefore, "task receipt must refresh the session list");
        store.Dispose();
    }

    [Fact]
    public async Task SubmitTask_EmptyReceipt_IsFailureNotSilentSuccess()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        api.SubmitTaskReceipt = new AgentTaskReceipt(); // session_id / task_id empty
        Assert.Null(await store.SubmitTaskAsync("整理证据目录", "证据目录"));
        Assert.Null(store.GetTaskReceiptSnapshot());
        Assert.False(string.IsNullOrEmpty(store.LastError));
        store.Dispose();
    }

    [Fact]
    public async Task CancelTask_OnlyAcceptsActiveTaskSessions()
    {
        var (store, api, events) = await SelectedAsync("c-chat");
        api.Sessions.Add(new AgentSession { SessionId = "t-run", Origin = "task", TaskState = "queued" });
        api.Sessions.Add(new AgentSession { SessionId = "t-done", Origin = "task", TaskState = "succeeded" });
        await store.LoadSessionsAsync();

        // A chat session (the active one) and a finished task never reach the task endpoint.
        Assert.Null(await store.CancelTaskAsync("c-chat"));
        Assert.False(string.IsNullOrEmpty(store.LastError));
        Assert.Null(await store.CancelTaskAsync("t-done"));
        Assert.Empty(api.CancelTaskCalls);

        var receipt = await store.CancelTaskAsync("t-run");
        Assert.NotNull(receipt);
        Assert.True(receipt!.Success);
        Assert.Equal("t-run", Assert.Single(api.CancelTaskCalls));
        Assert.Equal("cancelled", Assert.Single(store.GetSessionsSnapshot(), s => s.SessionId == "t-run").TaskState);
        Assert.True(CountOf(events, StoreEvent.Tasks) >= 1);
        store.Dispose();
    }

    [Fact]
    public async Task LoadTaskStatus_OnlyCallsApiForVerifiedTaskOrigin()
    {
        var (store, api, events) = await SelectedAsync("c-chat");
        api.Sessions.Add(new AgentSession { SessionId = "t-1", Origin = "task", TaskState = "queued" });
        await store.LoadSessionsAsync();

        Assert.Null(await store.LoadTaskStatusAsync("c-chat"));
        Assert.Null(await store.LoadTaskStatusAsync("missing"));
        Assert.Empty(api.TaskStatusCalls);

        var receipt = await store.LoadTaskStatusAsync("t-1");
        Assert.NotNull(receipt);
        Assert.Equal("t-1", Assert.Single(api.TaskStatusCalls));
        Assert.Equal("t-1", store.GetTaskReceiptSnapshot()!.SessionId);
        Assert.Equal("running", Assert.Single(store.GetSessionsSnapshot(), s => s.SessionId == "t-1").TaskState);
        Assert.True(CountOf(events, StoreEvent.Tasks) >= 1);
        store.Dispose();
    }

    // MARK: - Skills / MCP / approval mode / usage / bots / search / folders

    [Fact]
    public async Task Skills_LoadToggleCreateDelete_UpdateStateAndRaiseEvent()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        api.SkillsResult.Skills.Add(new SkillOut { Key = "builtin:web", Title = "检索", Enabled = true });

        await store.LoadSkillsAsync();
        Assert.Equal("检索", Assert.Single(store.GetSkillsSnapshot()).Title);
        Assert.True(CountOf(events, StoreEvent.Skills) >= 1);

        Assert.True(await store.ToggleSkillAsync("builtin:web", false));
        Assert.Equal(("builtin:web", false), Assert.Single(api.ToggleSkillCalls));
        Assert.False(Assert.Single(store.GetSkillsSnapshot()).Enabled);
        Assert.True(CountOf(events, StoreEvent.Skills) >= 2);

        var fetchBefore = api.FetchSkillsCalls.Count;
        var created = await store.CreateSkillAsync(new SkillCreateRequest { Title = "新技能", Body = "步骤" });
        Assert.NotNull(created);
        Assert.Single(api.CreateSkillCalls);
        Assert.True(api.FetchSkillsCalls.Count > fetchBefore, "create must reload the list");
        foreach (var scope in api.FetchSkillsCalls) Assert.True(scope == null);

        api.SkillsResult.Skills.Clear(); // server-side state after the delete, read back by the reload
        Assert.True(await store.DeleteSkillAsync("builtin:web"));
        Assert.Equal("builtin:web", Assert.Single(api.DeleteSkillCalls));
        Assert.Empty(store.GetSkillsSnapshot());
        store.Dispose();
    }

    [Fact]
    public async Task Skills_FailureIsSilent_NoLastErrorOrErrorEvent()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        api.SkillsError = FachuanException.Network("技能不可用");
        api.ToggleSkillError = FachuanException.Network("开关失败");
        api.CreateSkillError = FachuanException.Network("创建失败");
        api.DeleteSkillError = FachuanException.Network("删除失败");

        await store.LoadSkillsAsync();
        Assert.False(await store.ToggleSkillAsync("builtin:web", true));
        Assert.Null(await store.CreateSkillAsync(new SkillCreateRequest { Title = "x" }));
        Assert.False(await store.DeleteSkillAsync("builtin:web"));
        Assert.Null(store.LastError);
        Assert.Empty(store.GetSkillsSnapshot());
        Assert.Equal(0, CountOf(events, StoreEvent.Error));
        store.Dispose();
    }

    [Fact]
    public async Task McpServers_LoadCreateUpdateToggleProbeDelete_MirrorRows()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        api.McpResult.ExternalServers.Add(new ExternalMcpServerOut { Id = "ext-1", Title = "原有服务", Enabled = true });
        api.McpResult.CanManageFirm = true;

        await store.LoadMcpServersAsync();
        var loaded = store.GetMcpServersSnapshot();
        Assert.True(loaded.CanManageFirm);
        Assert.Equal("原有服务", Assert.Single(loaded.ExternalServers).Title);
        Assert.True(CountOf(events, StoreEvent.McpServers) >= 1);

        var created = await store.CreateMcpServerAsync(new McpServerCreateIn { Title = "新服务" });
        Assert.NotNull(created);
        Assert.Single(api.CreateMcpServerCalls);
        Assert.True(api.FetchMcpServersCalls >= 2, "create must reload the overview");

        var toggled = await store.ToggleMcpServerAsync("ext-1", false);
        Assert.NotNull(toggled);
        Assert.False(Assert.Single(store.GetMcpServersSnapshot().ExternalServers).Enabled);

        var updated = await store.UpdateMcpServerAsync("ext-1", new McpServerUpdateIn { Title = "改名" });
        Assert.NotNull(updated);
        Assert.Equal("改名", Assert.Single(store.GetMcpServersSnapshot().ExternalServers).Title);

        api.ProbeResultOverride = new McpServerProbeOut
        {
            Ok = true,
            ToolCount = 3,
            Server = new ExternalMcpServerOut { Id = "ext-1", Title = "改名", ToolCount = 3 },
        };
        var probe = await store.ProbeMcpServerAsync("ext-1");
        Assert.NotNull(probe);
        Assert.Equal(3, Assert.Single(store.GetMcpServersSnapshot().ExternalServers).ToolCount);

        Assert.True(await store.DeleteMcpServerAsync("ext-1"));
        Assert.Empty(store.GetMcpServersSnapshot().ExternalServers);

        api.McpMutationError = FachuanException.Network("管理权限不足");
        api.McpProbeError = FachuanException.Network("探测失败");
        Assert.Null(await store.ToggleMcpServerAsync("ext-1", true));
        Assert.Null(await store.UpdateMcpServerAsync("ext-1", new McpServerUpdateIn { Title = "x" }));
        Assert.Null(await store.ProbeMcpServerAsync("ext-1"));
        Assert.False(await store.DeleteMcpServerAsync("ext-1"));
        Assert.Null(await store.CreateMcpServerAsync(new McpServerCreateIn { Title = "x" }));
        Assert.Empty(store.GetMcpServersSnapshot().ExternalServers);
        Assert.Null(store.LastError);
        store.Dispose();
    }

    [Fact]
    public async Task ApprovalMode_LoadAndSet_KeepStatusOnly_NoAutoApproval()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        api.ApprovalModeResult = new GlobalApprovalModeOut { Mode = "allow_all", CriticalProtected = true };

        await store.LoadApprovalModeAsync();
        Assert.Equal(GlobalApprovalMode.AllowAll, store.GlobalApprovalMode);
        Assert.True(store.CriticalProtected);
        Assert.True(CountOf(events, StoreEvent.Status) >= 1);

        // Conservative: allow_all is enforced by the backend, the client never decides a card itself.
        api.Stream.Add(Frame("approval_request", e => { e.ApprovalId = "ap-1"; e.SessionId = "s-1"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        Assert.True(await store.SendAsync("危险操作"));
        await WaitUntil(() => !store.IsStreaming);
        Assert.Single(store.GetApprovalsSnapshot());
        Assert.Equal(0, api.DecideApprovalCalls);

        api.ApprovalModeError = FachuanException.Network("模式切换失败");
        Assert.False(await store.SetApprovalModeAsync(GlobalApprovalMode.Ask));
        Assert.Equal(GlobalApprovalMode.AllowAll, store.GlobalApprovalMode); // failed switch keeps the old value
        Assert.Null(store.LastError);

        api.ApprovalModeError = null;
        Assert.True(await store.SetApprovalModeAsync(GlobalApprovalMode.Ask));
        Assert.Equal(GlobalApprovalMode.Ask, store.GlobalApprovalMode);
        Assert.Contains(GlobalApprovalMode.Ask, api.SetGlobalApprovalModeCalls);
        store.Dispose();
    }

    [Fact]
    public async Task UsageBotsSearch_LoadIntoStateAndRaiseEvents()
    {
        var (store, api, events) = await SelectedAsync("s-1");

        api.UsageResult = new UsageSummary { Runs = 7, TotalTokens = 4200, CacheHitRate = 0.5 };
        await store.LoadUsageAsync(14);
        Assert.Equal(14, Assert.Single(api.UsageCalls));
        Assert.Equal(7, store.GetUsageSnapshot()!.Runs);
        Assert.True(CountOf(events, StoreEvent.Usage) >= 1);

        api.BotsResult.Add(new AgentBotSummary { BotId = "bot-1", Name = "合同助手", AgentKind = "pi" });
        await store.LoadBotsAsync();
        Assert.Equal("合同助手", Assert.Single(store.GetBotsSnapshot()).Name);
        Assert.True(CountOf(events, StoreEvent.Bots) >= 1);

        api.SearchResult.Cases.Add(new SearchResultItem { Id = 1, Title = "张三诉李四" });
        var result = await store.GlobalSearchAsync("  合同 ", 5);
        Assert.NotNull(result);
        Assert.Equal(("合同", 5), Assert.Single(api.GlobalSearchCalls));
        Assert.Equal("张三诉李四", Assert.Single(store.GetSearchResultsSnapshot()!.Cases).Title);
        Assert.True(CountOf(events, StoreEvent.Search) >= 1);

        // Blank query never hits the server; a failed search is silent and keeps the last result.
        Assert.Null(await store.GlobalSearchAsync("   "));
        Assert.Single(api.GlobalSearchCalls);
        api.GlobalSearchError = FachuanException.Network("搜索不可用");
        Assert.Null(await store.GlobalSearchAsync("起诉"));
        Assert.Single(store.GetSearchResultsSnapshot()!.Cases);
        Assert.Null(store.LastError);

        api.UsageError = FachuanException.Network("用量不可用");
        api.BotsError = FachuanException.Network("bots 不可用");
        await store.LoadUsageAsync(30);
        await store.LoadBotsAsync();
        Assert.Equal(7, store.GetUsageSnapshot()!.Runs); // previous snapshot kept
        Assert.Single(store.GetBotsSnapshot());
        Assert.Null(store.LastError);
        store.Dispose();
    }

    [Fact]
    public async Task Folders_EntriesRowsCacheFileAndRef()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        var scope = new SessionScope { Kind = ScopeKind.Contract, RefId = 12, Title = "合同" };

        // Chat scope has no bound folder and must not issue a request.
        Assert.Null(await store.LoadFolderEntriesAsync(SessionScope.Chat(), ""));
        Assert.Empty(api.FolderEntriesCalls);

        api.FolderEntriesResult = new FolderEntries
        {
            Browsable = true,
            Subpath = "诉讼材料",
            PathDisplay = "/合同/诉讼材料",
            Files = new List<FolderFileEntry> { new() { Name = "起诉状.pdf", Subpath = "诉讼材料/起诉状.pdf", Size = 10 } },
        };
        var entries = await store.LoadFolderEntriesAsync(scope, "诉讼材料");
        Assert.NotNull(entries);
        Assert.Equal((ScopeKind.Contract, (long?)12, "诉讼材料"), Assert.Single(api.FolderEntriesCalls));
        Assert.Equal("/合同/诉讼材料", store.GetFolderListingSnapshot()!.PathDisplay);
        Assert.True(CountOf(events, StoreEvent.Folder) >= 1);

        // Scope folder rows: root + the first six subfolders, then cached per scope.
        api.FolderEntriesCalls.Clear();
        api.FolderEntriesResult = new FolderEntries
        {
            Browsable = true,
            Folders = Enumerable.Range(1, 7)
                .Select(i => new FolderEntry { Name = $"目录{i}", Subpath = $"d{i}" })
                .ToList(),
            Files = new List<FolderFileEntry> { new() { Name = "根文件.pdf", Subpath = "根文件.pdf" } },
        };
        var rows = await store.LoadScopeFolderRowsAsync(scope);
        Assert.Equal(7, api.FolderEntriesCalls.Count); // root + 6 subfolders (7th skipped)
        Assert.Equal(7, rows.Count); // root file + 6 children (each returning the same file)
        Assert.Equal("", api.FolderEntriesCalls[0].Subpath);
        Assert.Equal(
            new[] { "d1", "d2", "d3", "d4", "d5", "d6" },
            api.FolderEntriesCalls.Skip(1).Select(c => c.Subpath).ToArray());
        await store.LoadScopeFolderRowsAsync(scope);
        Assert.Equal(7, api.FolderEntriesCalls.Count); // cache hit: no extra requests

        var file = await store.FetchFolderFileAsync("contract", 12, "诉讼材料/起诉状.pdf");
        Assert.NotNull(file);
        Assert.Equal(("contract", 12L, "诉讼材料/起诉状.pdf"), Assert.Single(api.FolderFileCalls));

        var receipt = await store.CreateFolderRefAsync("s-1", "contract", 12, "诉讼材料");
        Assert.NotNull(receipt);
        Assert.True(receipt!.IsFolderReference);
        Assert.Equal(("s-1", "contract", 12L, "诉讼材料"), Assert.Single(api.FolderRefCalls));

        api.FolderEntriesError = FachuanException.Network("目录不可读");
        api.FolderFileError = FachuanException.Network("文件不可读");
        api.FolderRefError = FachuanException.Network("引用失败");
        Assert.Null(await store.LoadFolderEntriesAsync(scope, "x"));
        Assert.Null(await store.FetchFolderFileAsync("contract", 12, "x.pdf"));
        Assert.Null(await store.CreateFolderRefAsync("s-1", "contract", 12, "x"));
        Assert.Null(store.LastError);
        store.Dispose();
    }

    [Fact]
    public async Task WeChatIntake_LoadsRecordsAndTotal()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        api.IntakePage.Total = 2;
        api.IntakePage.Items.Add(new WeChatIntakeRecord { Id = 1, FileTitle = "合同扫描件" });
        await store.LoadWeChatIntakeRecordsAsync(10, "filed");
        Assert.Equal((10, "filed"), Assert.Single(api.WeChatIntakeCalls));
        Assert.Equal("合同扫描件", Assert.Single(store.GetWeChatIntakeRecordsSnapshot()).FileTitle);
        Assert.Equal(2, store.WeChatIntakeTotal);
        Assert.True(CountOf(events, StoreEvent.Status) >= 1);

        api.WeChatIntakeError = FachuanException.Network("台账不可用");
        await store.LoadWeChatIntakeRecordsAsync(10, "filed");
        Assert.Equal(2, store.WeChatIntakeTotal); // previous snapshot kept, failure silent
        Assert.Null(store.LastError);
        store.Dispose();
    }

    // MARK: - Multi-lane preparation / stats hook

    [Fact]
    public async Task BuildAgentSpecs_MultiLaneSelection_WithSingleLaneFallback()
    {
        var (store, api, events) = await SelectedAsync("s-1");
        await store.LoadBackendsAsync();
        store.SelectModel("glm53");
        store.SelectThinkingLevel("xhigh");

        // No explicit lanes: the legacy single spec is returned unchanged.
        var single = store.BuildAgentSpecs();
        Assert.Single(single!);
        Assert.Equal("pi", single![0].Kind);
        Assert.Equal("glm53", single[0].Model);
        Assert.Equal("xhigh", single[0].ThinkingLevel);

        var source = new List<AgentSpec>
        {
            new() { Kind = "pi", Model = "kimi-2.6" },
            new() { Kind = "dsh", Model = "m2", ThinkingLevel = "high" },
        };
        store.SetSelectedAgents(source);
        source.Clear(); // caller mutation must not touch the store copy
        var lanes = store.BuildAgentSpecs();
        Assert.Equal(2, lanes!.Count);
        Assert.Equal("pi", lanes[0].Kind);
        Assert.Equal("dsh", lanes[1].Kind);
        Assert.Equal("high", lanes[1].ThinkingLevel);
        Assert.True(CountOf(events, StoreEvent.Backends) >= 1);

        // SendAsync carries the multi-lane specs through to the API.
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        Assert.True(await store.SendAsync("双栏回答?", lanes));
        await WaitUntil(() => !store.IsStreaming);
        Assert.Equal(2, api.LastAgents!.Count);

        store.SetSelectedAgents(null);
        var fallback = store.BuildAgentSpecs();
        Assert.Single(fallback!);
        Assert.Equal("glm53", fallback![0].Model);
        store.Dispose();
    }

    [Fact]
    public async Task RefreshStats_RunsBestEffortAfterSelectAndAfterDone()
    {
        var (store, api, _) = await SelectedAsync("s-1");
        await WaitUntil(() => api.SessionStatsCalls.Contains("s-1"));
        await WaitUntil(() => store.Stats != null);
        Assert.Equal(10, store.Stats!.OutputTokens);

        lock (api.SessionStatsCalls) api.SessionStatsCalls.Clear();
        api.Stream.Add(Frame("delta", e => e.Content = "完成"));
        api.Stream.Add(Frame("done", e => { e.MessageId = 1; e.FinishReason = "ok"; }));
        Assert.True(await store.SendAsync("问"));
        await WaitUntil(() => !store.IsStreaming);
        await WaitUntil(() => api.SessionStatsCalls.Contains("s-1"));

        // A stats failure stays silent (best-effort) and never disturbs the finished turn.
        lock (api.SessionStatsCalls) api.SessionStatsCalls.Clear();
        api.SessionStatsError = FachuanException.Network("stats boom");
        api.Stream.Clear();
        api.Stream.Add(Frame("done", e => e.MessageId = 2));
        Assert.True(await store.SendAsync("再问"));
        await WaitUntil(() => !store.IsStreaming);
        await WaitUntil(() => api.SessionStatsCalls.Contains("s-1"));
        await Task.Delay(30);
        Assert.Null(store.LastError);
        Assert.Equal("done", store.LastTurnOutcome);
        store.Dispose();
    }

    [Fact]
    public async Task SessionSwitch_DropsPendingDeviceTools_SoRepliesNeverCrossSessions()
    {
        var (store, api, _) = await SelectedAsync("s-1", "s-2");
        api.Stream.Add(Frame("device_tool_call", e => { e.CallId = "d-old"; e.ToolName = "list_dir"; }));
        api.Stream.Add(Frame("done", e => e.MessageId = 1));
        Assert.True(await store.SendAsync("旧会话工具"));
        await WaitUntil(() => !store.IsStreaming && store.GetPendingDeviceToolsSnapshot().Count == 1);

        await store.SelectSessionAsync("s-2");
        Assert.Empty(store.GetPendingDeviceToolsSnapshot());
        Assert.Null(await store.RespondDeviceToolAsync("d-old", "ok"));
        Assert.Empty(api.DeviceToolResults);
        store.Dispose();
    }
}
