using System.Net;
using System.Text;
using Fachuan.Core;

namespace Fachuan.Core.Tests;

internal sealed class FakeHttp : HttpMessageHandler
{
    private readonly Func<HttpRequestMessage, string?, Task<HttpResponseMessage>> _handler;
    public List<(string Method, string Url, string? Body)> Requests { get; } = new();

    public FakeHttp(Func<HttpRequestMessage, string?, HttpResponseMessage> handler)
        => _handler = (req, body) => Task.FromResult(handler(req, body));

    public FakeHttp(Func<HttpRequestMessage, string?, Task<HttpResponseMessage>> handler) => _handler = handler;

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var body = request.Content == null ? null : await request.Content.ReadAsStringAsync(cancellationToken);
        lock (Requests) Requests.Add((request.Method.Method, request.RequestUri!.ToString(), body));
        return await _handler(request, body);
    }

    public static HttpResponseMessage Json(int status, string json) =>
        new((HttpStatusCode)status) { Content = new StringContent(json, Encoding.UTF8, "application/json") };

    public static HttpResponseMessage Sse(string body) =>
        new(HttpStatusCode.OK) { Content = new StringContent(body, Encoding.UTF8, "text/event-stream") };
}

internal sealed class MemoryCredentialStore : ICredentialStore
{
    private TokenPair? _pair;
    public TokenPair? Load() => _pair == null ? null : new TokenPair { Access = _pair.Access, Refresh = _pair.Refresh };
    public void Save(TokenPair tokens) => _pair = new TokenPair { Access = tokens.Access, Refresh = tokens.Refresh };
    public void Clear() => _pair = null;
}

internal sealed class FakeCopilotApi : ICopilotApi
{
    public List<AgentSession> Sessions { get; } = new();
    private int _listSessionsCalls;
    public int ListSessionsCalls => Volatile.Read(ref _listSessionsCalls);
    public Queue<TaskCompletionSource> ListSessionsGates { get; } = new();
    public Exception? ListSessionsError { get; set; }
    public List<AgentSession>? ListSessionsResultOverride { get; set; }
    public List<AgentHistoryMessage> History { get; } = new();
    public List<PendingApproval> PendingApprovals { get; } = new();
    public List<PendingQuestion> PendingQuestions { get; } = new();
    public List<SseFrame> Stream { get; } = new();
    public bool AbortCalled { get; private set; }
    public bool CreateSessionCalled { get; private set; }
    public string? LastSentMessage { get; private set; }
    public IReadOnlyList<AgentSpec>? LastAgents { get; private set; }
    public string? LastIdempotencyKey { get; private set; }
    public TaskCompletionSource? StreamGate { get; set; }
    /// <summary>Optional per-frame async hook (runs before the frame is yielded); used to park a stream mid-turn.</summary>
    public Func<SseFrame, CancellationToken, Task>? FrameHook { get; set; }
    public Exception? StreamError { get; set; }
    public Exception? AbortError { get; set; }

    public async Task<List<AgentSession>> ListSessionsAsync(string? origin = null, CancellationToken ct = default)
    {
        TaskCompletionSource? gate;
        lock (ListSessionsGates)
        {
            Interlocked.Increment(ref _listSessionsCalls);
            gate = ListSessionsGates.Count > 0 ? ListSessionsGates.Dequeue() : null;
        }
        if (gate != null) await gate.Task.WaitAsync(ct);
        if (ListSessionsError != null) throw ListSessionsError;
        return (ListSessionsResultOverride ?? Sessions).ToList();
    }

    /// <summary>When set, CreateSessionAsync returns this SessionId (may be "" to simulate a bad response).</summary>
    public string? CreateSessionIdOverride { get; set; }
    public Exception? CreateSessionError { get; set; }

    public TaskCompletionSource? CreateSessionGate { get; set; }

    public async Task<AgentSession> CreateSessionAsync(string? title, string? agentKind, SessionScope scope, CancellationToken ct = default)
    {
        CreateSessionCalled = true;
        if (CreateSessionGate is { } gate) await gate.Task.WaitAsync(ct);
        if (CreateSessionError != null) throw CreateSessionError;
        var s = new AgentSession
        {
            SessionId = CreateSessionIdOverride ?? "s-new",
            Title = title ?? "",
            Origin = scope.Origin,
        };
        if (s.SessionId.Length > 0) Sessions.Add(s);
        return s;
    }

    public Task<AgentSession> RenameSessionAsync(string sessionId, string title, CancellationToken ct = default)
    {
        var s = Sessions.First(x => x.SessionId == sessionId);
        s.Title = title;
        return Task.FromResult(s);
    }

    public Task<long> DeleteSessionAsync(string sessionId, CancellationToken ct = default)
    {
        Sessions.RemoveAll(x => x.SessionId == sessionId);
        return Task.FromResult(1L);
    }

    /// <summary>Per-session history overrides for stale-response / error tests.</summary>
    public Dictionary<string, TaskCompletionSource> HistoryGates { get; } = new();
    public Dictionary<string, Exception> HistoryErrors { get; } = new();
    public Dictionary<string, List<AgentHistoryMessage>> HistoryBySession { get; } = new();
    public List<string> HistoryCalls { get; } = new();

    public async Task<List<AgentHistoryMessage>> FetchHistoryAsync(string sessionId, int limit = 200, long? beforeId = null, CancellationToken ct = default)
    {
        lock (HistoryCalls) HistoryCalls.Add(sessionId);
        if (HistoryGates.TryGetValue(sessionId, out var gate)) await gate.Task.WaitAsync(ct);
        if (HistoryErrors.TryGetValue(sessionId, out var error)) throw error;
        if (HistoryBySession.TryGetValue(sessionId, out var rows)) return rows.ToList();
        return History.ToList();
    }

    public TaskCompletionSource? UploadGate { get; set; }
    public Queue<TaskCompletionSource> UploadGates { get; } = new();
    public Exception? UploadError { get; set; }
    public List<(string SessionId, string Filename, byte[] Data)> UploadCalls { get; } = new();

    public async Task<AttachmentReceipt> UploadAttachmentAsync(string sessionId, string filename, string mime, byte[] data, CancellationToken ct = default)
    {
        int callIndex;
        TaskCompletionSource? gate;
        lock (UploadGates)
        {
            UploadCalls.Add((sessionId, filename, data));
            callIndex = UploadCalls.Count;
            gate = UploadGates.Count > 0 ? UploadGates.Dequeue() : UploadGate;
        }
        if (gate != null) await gate.Task.WaitAsync(ct);
        if (UploadError != null) throw UploadError;
        return new AttachmentReceipt { AttachmentId = "att-" + callIndex, Filename = filename, Size = data.Length, Mime = mime };
    }

    public List<BackendOption> Backends { get; } = new()
    {
        new() { Kind = "pi", Label = "Pi", Available = true, DefaultModel = "kimi-2.6",
                Models = new List<string> { "kimi-2.6", "glm53" },
                ThinkingLevels = new List<string> { "off", "low", "high", "xhigh", "max" } },
    };

    public Task<List<BackendOption>> FetchBackendsAsync(CancellationToken ct = default) =>
        Task.FromResult(Backends.ToList());

    public async IAsyncEnumerable<SseFrame> SendMessageAsync(string sessionId, string message, IReadOnlyList<AgentSpec>? agents,
        string? idempotencyKey, [System.Runtime.CompilerServices.EnumeratorCancellation] CancellationToken ct = default)
    {
        LastSentMessage = message;
        LastAgents = agents;
        LastIdempotencyKey = idempotencyKey;
        if (StreamGate != null) await StreamGate.Task.WaitAsync(ct);
        if (StreamError != null) throw StreamError;
        foreach (var frame in Stream)
        {
            ct.ThrowIfCancellationRequested();
            if (FrameHook != null) await FrameHook(frame, ct);
            yield return frame;
            await Task.Yield();
        }
    }

    public Task<AbortReceipt> AbortAsync(string sessionId, CancellationToken ct = default)
    {
        AbortCalled = true;
        if (AbortError != null) return Task.FromException<AbortReceipt>(AbortError);
        return Task.FromResult(new AbortReceipt { Success = true, Disposition = "aborted" });
    }

    public ApprovalDecideResult? DecideResultOverride { get; set; }
    public TaskCompletionSource? DecideApprovalGate { get; set; }
    public int DecideApprovalCalls { get; private set; }

    public async Task<ApprovalDecideResult> DecideApprovalAsync(string approvalId, bool approved, string? reason, CancellationToken ct = default)
    {
        DecideApprovalCalls++;
        if (DecideApprovalGate is { } gate) await gate.Task.WaitAsync(ct);
        return DecideResultOverride ?? new ApprovalDecideResult { Success = true, Approved = approved };
    }

    public QuestionAnswerReceipt? AnswerResultOverride { get; set; }
    public QuestionAnswerItem? LastAnswerItem { get; private set; }
    public bool LastAnswerSkipped { get; private set; }

    public Task<List<PendingApproval>> PendingApprovalsAsync(CancellationToken ct = default) => Task.FromResult(PendingApprovals.ToList());

    public int AnswerQuestionCalls { get; private set; }
    public TaskCompletionSource? AnswerGate { get; set; }

    public async Task<QuestionAnswerReceipt> AnswerQuestionAsync(string questionId, IReadOnlyList<QuestionAnswerItem> answers, bool skipped, CancellationToken ct = default)
    {
        AnswerQuestionCalls++;
        if (AnswerGate is { } gate) await gate.Task.WaitAsync(ct);
        LastAnswerItem = answers.FirstOrDefault();
        LastAnswerSkipped = skipped;
        return AnswerResultOverride ?? new QuestionAnswerReceipt { Success = true, Accepted = true };
    }

    public Task<List<PendingQuestion>> PendingQuestionsAsync(CancellationToken ct = default) => Task.FromResult(PendingQuestions.ToList());

    public Task RateMessageAsync(long messageId, string rating, CancellationToken ct = default) => Task.CompletedTask;

    public Task<SessionStats> SessionStatsAsync(string sessionId, CancellationToken ct = default) =>
        Task.FromResult(new SessionStats { OutputTokens = 10, InputTokens = 20 });

    public TaskCompletionSource? CompactGate { get; set; }
    public CompactReceipt? CompactReceiptOverride { get; set; }

    public async Task<CompactReceipt> CompactAsync(string sessionId, CancellationToken ct = default)
    {
        if (CompactGate is { } gate) await gate.Task.WaitAsync(ct);
        return CompactReceiptOverride ?? new CompactReceipt { Compacted = true };
    }

    public async IAsyncEnumerable<SseFrame> RegenerateAsync(string sessionId, long fromMessageId, string mode, string? agent,
        [System.Runtime.CompilerServices.EnumeratorCancellation] CancellationToken ct = default)
    {
        RegenerateCalls.Add((fromMessageId, mode));
        foreach (var frame in RegenerateStream)
        {
            ct.ThrowIfCancellationRequested();
            yield return frame;
            await Task.Yield();
        }
    }

    public List<(long FromMessageId, string Mode)> RegenerateCalls { get; } = new();
    public List<SseFrame> RegenerateStream { get; } = new();

    public Task<AbortReceipt> SteerAsync(string sessionId, string message, CancellationToken ct = default)
    {
        SteerCalls.Add(message);
        return Task.FromResult(new AbortReceipt { Success = true, Disposition = "queued" });
    }

    public List<string> SteerCalls { get; } = new();

    // MARK: - Mac-parity surface
    //
    // Every new ICopilotApi member is overridden here so the interface default implementation is
    // never what a store test exercises; each call is recorded and answers a benign receipt.

    public List<(string? Origin, long? CaseId, long? ContractId)> ListSessionsFilterCalls { get; } = new();

    public async Task<List<AgentSession>> ListSessionsAsync(string? origin, long? caseId, long? contractId, CancellationToken ct = default)
    {
        ListSessionsFilterCalls.Add((origin, caseId, contractId));
        return await ListSessionsAsync(origin, ct);
    }

    public string? LastCreatedBotId { get; private set; }

    public Task<AgentSession> CreateSessionAsync(string? title, string? agentKind, SessionScope scope, string? botId, CancellationToken ct = default)
    {
        LastCreatedBotId = botId;
        return CreateSessionAsync(title, agentKind, scope, ct);
    }

    public List<(string SessionId, string Message)> FollowUpCalls { get; } = new();

    public Task<SteerReceipt> FollowUpAsync(string sessionId, string message, CancellationToken ct = default)
    {
        FollowUpCalls.Add((sessionId, message));
        return Task.FromResult(new SteerReceipt { Success = true, Disposition = "queued" });
    }

    public List<string> ClearQueueCalls { get; } = new();

    public Task<ClearQueueReceipt> ClearQueueAsync(string sessionId, CancellationToken ct = default)
    {
        ClearQueueCalls.Add(sessionId);
        return Task.FromResult(new ClearQueueReceipt { Success = true });
    }

    public List<(string SessionId, string ToolCallId)> CancelToolCalls { get; } = new();

    public Task<ToolCancelReceipt> CancelToolAsync(string sessionId, string toolCallId, CancellationToken ct = default)
    {
        CancelToolCalls.Add((sessionId, toolCallId));
        return Task.FromResult(new ToolCancelReceipt { Ok = true, ToolCallId = toolCallId });
    }

    public List<(string SessionId, long LastEventId)> ReplayCalls { get; } = new();
    public List<AgentStreamEvent> ReplayResult { get; } = new();

    public Task<List<AgentStreamEvent>> ReplayEventsAsync(string sessionId, long lastEventId, CancellationToken ct = default)
    {
        ReplayCalls.Add((sessionId, lastEventId));
        return Task.FromResult(ReplayResult.ToList());
    }

    public List<string> BackgroundCalls { get; } = new();

    public Task<BackgroundOut> FetchBackgroundAsync(string sessionId, CancellationToken ct = default)
    {
        BackgroundCalls.Add(sessionId);
        return Task.FromResult(new BackgroundOut { SessionId = sessionId });
    }

    public List<(string Message, string Title, string Origin, string? BotId)> SubmitTaskCalls { get; } = new();

    public Task<AgentTaskReceipt> SubmitTaskAsync(string message, string title, SessionScope scope, CancellationToken ct = default, string? botId = null)
    {
        SubmitTaskCalls.Add((message, title, scope.Origin, botId));
        return Task.FromResult(new AgentTaskReceipt { SessionId = "s-task", TaskId = "t-1", TaskState = "queued", Title = title });
    }

    public List<string> CancelTaskCalls { get; } = new();

    public Task<TaskCancelReceipt> CancelTaskAsync(string sessionId, CancellationToken ct = default)
    {
        CancelTaskCalls.Add(sessionId);
        return Task.FromResult(new TaskCancelReceipt { Success = true, TaskState = "cancelled" });
    }

    public List<string> TaskStatusCalls { get; } = new();

    public Task<AgentTaskReceipt> TaskStatusAsync(string sessionId, CancellationToken ct = default)
    {
        TaskStatusCalls.Add(sessionId);
        return Task.FromResult(new AgentTaskReceipt { SessionId = sessionId, TaskState = "running" });
    }

    public List<string?> FetchSkillsCalls { get; } = new();
    public SkillListOut SkillsResult { get; } = new();

    public Task<SkillListOut> FetchSkillsAsync(string? scope = null, CancellationToken ct = default)
    {
        FetchSkillsCalls.Add(scope);
        return Task.FromResult(SkillsResult);
    }

    public List<(string Key, bool Enabled)> ToggleSkillCalls { get; } = new();

    public Task<SkillToggleReceipt> ToggleSkillAsync(string key, bool enabled, CancellationToken ct = default)
    {
        ToggleSkillCalls.Add((key, enabled));
        return Task.FromResult(new SkillToggleReceipt { Key = key, Enabled = enabled });
    }

    public List<SkillCreateRequest> CreateSkillCalls { get; } = new();

    public Task<SkillDetailOut> CreateSkillAsync(SkillCreateRequest request, CancellationToken ct = default)
    {
        CreateSkillCalls.Add(request);
        return Task.FromResult(new SkillDetailOut { Key = "skill:new", Title = request.Title });
    }

    public List<string> DeleteSkillCalls { get; } = new();

    public Task DeleteSkillAsync(string key, CancellationToken ct = default)
    {
        DeleteSkillCalls.Add(key);
        return Task.CompletedTask;
    }

    public List<string> GetSkillCalls { get; } = new();

    public Task<SkillDetailOut> GetSkillAsync(string key, CancellationToken ct = default)
    {
        GetSkillCalls.Add(key);
        return Task.FromResult(new SkillDetailOut { Key = key });
    }

    public int FetchMcpServersCalls { get; private set; }

    public Task<McpServerListOut> FetchMcpServersAsync(CancellationToken ct = default)
    {
        FetchMcpServersCalls++;
        return Task.FromResult(new McpServerListOut());
    }

    public List<McpServerCreateIn> CreateMcpServerCalls { get; } = new();

    public Task<ExternalMcpServerOut> CreateMcpServerAsync(McpServerCreateIn request, CancellationToken ct = default)
    {
        CreateMcpServerCalls.Add(request);
        return Task.FromResult(new ExternalMcpServerOut { Id = "ext-new" });
    }

    public List<(string Id, McpServerUpdateIn Body)> UpdateMcpServerCalls { get; } = new();

    public Task<ExternalMcpServerOut> UpdateMcpServerAsync(string id, McpServerUpdateIn request, CancellationToken ct = default)
    {
        UpdateMcpServerCalls.Add((id, request));
        return Task.FromResult(new ExternalMcpServerOut { Id = id });
    }

    public List<(string Id, bool Enabled)> ToggleMcpServerCalls { get; } = new();

    public Task<ExternalMcpServerOut> ToggleMcpServerAsync(string id, bool enabled, CancellationToken ct = default)
    {
        ToggleMcpServerCalls.Add((id, enabled));
        return Task.FromResult(new ExternalMcpServerOut { Id = id, Enabled = enabled });
    }

    public List<string> ProbeMcpServerCalls { get; } = new();

    public Task<McpServerProbeOut> ProbeMcpServerAsync(string id, CancellationToken ct = default)
    {
        ProbeMcpServerCalls.Add(id);
        return Task.FromResult(new McpServerProbeOut { Ok = true });
    }

    public List<string> DeleteMcpServerCalls { get; } = new();

    public Task DeleteMcpServerAsync(string id, CancellationToken ct = default)
    {
        DeleteMcpServerCalls.Add(id);
        return Task.CompletedTask;
    }

    public int FetchGlobalApprovalModeCalls { get; private set; }

    public Task<GlobalApprovalModeOut> FetchGlobalApprovalModeAsync(CancellationToken ct = default)
    {
        FetchGlobalApprovalModeCalls++;
        return Task.FromResult(new GlobalApprovalModeOut { Mode = GlobalApprovalModeValues.Ask });
    }

    public List<GlobalApprovalMode> SetGlobalApprovalModeCalls { get; } = new();

    public Task<GlobalApprovalModeOut> SetGlobalApprovalModeAsync(GlobalApprovalMode mode, CancellationToken ct = default)
    {
        SetGlobalApprovalModeCalls.Add(mode);
        return Task.FromResult(new GlobalApprovalModeOut { Mode = GlobalApprovalModeValues.ToWire(mode) });
    }

    public List<int> UsageCalls { get; } = new();

    public Task<UsageSummary> FetchUsageAsync(int days, CancellationToken ct = default)
    {
        UsageCalls.Add(days);
        return Task.FromResult(new UsageSummary());
    }

    public List<(ScopeKind Kind, long? RefId, string Subpath)> FolderEntriesCalls { get; } = new();

    public Task<FolderEntries> FetchFolderEntriesAsync(SessionScope scope, string subpath, CancellationToken ct = default)
    {
        FolderEntriesCalls.Add((scope.Kind, scope.RefId, subpath));
        return Task.FromResult(new FolderEntries { Browsable = true });
    }

    public List<(string OwnerKind, long OwnerId, string Subpath)> FolderFileCalls { get; } = new();

    public Task<DownloadedFolderFile> FetchFolderFileAsync(string ownerKind, long ownerId, string subpath, CancellationToken ct = default)
    {
        FolderFileCalls.Add((ownerKind, ownerId, subpath));
        return Task.FromResult(new DownloadedFolderFile { Filename = subpath });
    }

    public List<(string SessionId, string Kind, long OwnerId, string Subpath)> FolderRefCalls { get; } = new();

    public Task<AttachmentReceipt> CreateFolderRefAsync(string sessionId, string kind, long ownerId, string subpath, CancellationToken ct = default)
    {
        FolderRefCalls.Add((sessionId, kind, ownerId, subpath));
        return Task.FromResult(new AttachmentReceipt
        {
            AttachmentId = "att-ref", Filename = subpath, RefOwnerKind = kind, RefContractId = ownerId, RefSubpath = subpath,
        });
    }

    public List<(string SessionId, string AttachmentId)> DownloadAttachmentCalls { get; } = new();

    public Task<DownloadedFolderFile> DownloadAttachmentAsync(string sessionId, string attachmentId, CancellationToken ct = default)
    {
        DownloadAttachmentCalls.Add((sessionId, attachmentId));
        return Task.FromResult(new DownloadedFolderFile { Filename = "attachment-" + attachmentId });
    }

    public List<(string Query, int Limit)> GlobalSearchCalls { get; } = new();

    public Task<GlobalSearchResult> GlobalSearchAsync(string query, int limit = 5, CancellationToken ct = default)
    {
        GlobalSearchCalls.Add((query, limit));
        return Task.FromResult(new GlobalSearchResult());
    }

    public List<(int Limit, string? Status)> WeChatIntakeCalls { get; } = new();

    public Task<WeChatIntakeRecordsPage> FetchWeChatIntakeRecordsAsync(int limit = 20, string? status = null, CancellationToken ct = default)
    {
        WeChatIntakeCalls.Add((limit, status));
        return Task.FromResult(new WeChatIntakeRecordsPage());
    }

    public int FetchBotsCalls { get; private set; }

    public Task<List<AgentBotSummary>> FetchBotsAsync(CancellationToken ct = default)
    {
        FetchBotsCalls++;
        return Task.FromResult(new List<AgentBotSummary>());
    }

    public List<(string CallId, string Outcome, string Code, string Detail, string ObservedLocation)> UiActionResults { get; } = new();

    public Task SubmitUiActionResultAsync(string callId, string outcome, string code, string detail, string observedLocation, CancellationToken ct = default)
    {
        UiActionResults.Add((callId, outcome, code, detail, observedLocation));
        return Task.CompletedTask;
    }

    public List<(string RequestId, string Route, string? Note)> UiSnapshots { get; } = new();

    public Task SubmitUiSnapshotAsync(string requestId, System.Text.Json.JsonElement state, string route, string? note,
        IReadOnlyList<string> availableActions, IReadOnlyList<UiBlockedAction> blockedActions, System.Text.Json.JsonElement privateState,
        CancellationToken ct = default)
    {
        UiSnapshots.Add((requestId, route, note));
        return Task.CompletedTask;
    }

    public List<(string CallId, string ToolName, string Status)> DeviceToolResults { get; } = new();

    public Task<DeviceToolResultReceipt> SubmitDeviceToolResultAsync(string callId, string toolName, string status,
        System.Text.Json.JsonElement? output, long durationMs, CancellationToken ct = default)
    {
        DeviceToolResults.Add((callId, toolName, status));
        return Task.FromResult(new DeviceToolResultReceipt { Accepted = true, Success = true });
    }
}
