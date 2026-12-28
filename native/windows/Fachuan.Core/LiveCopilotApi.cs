using System.Net.Http.Headers;
using System.Runtime.CompilerServices;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Fachuan.Core;

/// <summary>Contract for the live backend (mockable in tests).</summary>
public interface ICopilotApi
{
    Task<List<AgentSession>> ListSessionsAsync(string? origin = null, CancellationToken ct = default);
    Task<AgentSession> CreateSessionAsync(string? title, string? agentKind, SessionScope scope, CancellationToken ct = default);
    Task<AgentSession> RenameSessionAsync(string sessionId, string title, CancellationToken ct = default);
    Task<long> DeleteSessionAsync(string sessionId, CancellationToken ct = default);
    Task<List<AgentHistoryMessage>> FetchHistoryAsync(string sessionId, int limit = 200, long? beforeId = null, CancellationToken ct = default);
    Task<List<BackendOption>> FetchBackendsAsync(CancellationToken ct = default);
    IAsyncEnumerable<SseFrame> SendMessageAsync(string sessionId, string message, IReadOnlyList<AgentSpec>? agents, string? idempotencyKey, CancellationToken ct = default);
    Task<AbortReceipt> AbortAsync(string sessionId, CancellationToken ct = default);
    Task<ApprovalDecideResult> DecideApprovalAsync(string approvalId, bool approved, string? reason, CancellationToken ct = default);
    Task<List<PendingApproval>> PendingApprovalsAsync(CancellationToken ct = default);
    Task<QuestionAnswerReceipt> AnswerQuestionAsync(string questionId, IReadOnlyList<QuestionAnswerItem> answers, bool skipped, CancellationToken ct = default);
    Task<List<PendingQuestion>> PendingQuestionsAsync(CancellationToken ct = default);
    Task RateMessageAsync(long messageId, string rating, CancellationToken ct = default);
    Task<AttachmentReceipt> UploadAttachmentAsync(string sessionId, string filename, string mime, byte[] data, CancellationToken ct = default);
    Task<SessionStats> SessionStatsAsync(string sessionId, CancellationToken ct = default);
    Task<CompactReceipt> CompactAsync(string sessionId, CancellationToken ct = default);
    IAsyncEnumerable<SseFrame> RegenerateAsync(string sessionId, long fromMessageId, string mode, string? agent, CancellationToken ct = default);
    Task<AbortReceipt> SteerAsync(string sessionId, string message, CancellationToken ct = default);
    Task<List<ScopeOption>> FetchScopeOptionsAsync(CancellationToken ct = default) => Task.FromResult(new List<ScopeOption>());

    // MARK: - Mac-parity surface
    //
    // Every member below carries a default implementation: the test double and any other
    // implementer keeps compiling, and only <see cref="LiveCopilotApi"/> talks to the backend for
    // real. The defaults return empty receipts/lists rather than throwing, so a caller that runs
    // against a stub never has to special-case "this endpoint is not stubbed".

    /// <summary>Filters a session list by bound case/contract (<c>case_id</c>/<c>contract_id</c>).</summary>
    Task<List<AgentSession>> ListSessionsAsync(string? origin, long? caseId, long? contractId, CancellationToken ct = default) =>
        ListSessionsAsync(origin, ct);

    /// <summary>
    /// Creates a session bound to a bot (<c>SessionIn.bot_id</c>). When the bot exists the server
    /// takes the bot's <c>agent_kind</c>/<c>model</c>; a missing bot answers 404 instead of
    /// silently falling back. An empty bot id means "no bot" and must not be sent as a key.
    /// </summary>
    Task<AgentSession> CreateSessionAsync(string? title, string? agentKind, SessionScope scope, string? botId, CancellationToken ct = default) =>
        CreateSessionAsync(title, agentKind, scope, ct);

    /// <summary>Queues a follow-up message instead of steering it into the running turn.</summary>
    Task<SteerReceipt> FollowUpAsync(string sessionId, string message, CancellationToken ct = default) =>
        Task.FromResult(new SteerReceipt());

    /// <summary>Drops every steer/follow-up still waiting in the session queue.</summary>
    Task<ClearQueueReceipt> ClearQueueAsync(string sessionId, CancellationToken ct = default) =>
        Task.FromResult(new ClearQueueReceipt());

    /// <summary>Asks the server to stop one tool at its next checkpoint (<c>ok=false</c> is not an error).</summary>
    Task<ToolCancelReceipt> CancelToolAsync(string sessionId, string toolCallId, CancellationToken ct = default) =>
        Task.FromResult(new ToolCancelReceipt());

    /// <summary>Replays the events after <paramref name="lastEventId"/> to resume a dropped stream.</summary>
    Task<List<AgentStreamEvent>> ReplayEventsAsync(string sessionId, long lastEventId, CancellationToken ct = default) =>
        Task.FromResult(new List<AgentStreamEvent>());

    /// <summary>What is still running behind a session (turns, subtasks, background tasks).</summary>
    Task<BackgroundOut> FetchBackgroundAsync(string sessionId, CancellationToken ct = default) =>
        Task.FromResult(new BackgroundOut());

    /// <summary>Submits a background task; task runs have no SSE connection.</summary>
    Task<AgentTaskReceipt> SubmitTaskAsync(string message, string title, SessionScope scope, CancellationToken ct = default, string? botId = null) =>
        Task.FromResult(new AgentTaskReceipt());

    /// <summary>Cancels a task: 200 with <c>success=false</c> means it had already ended.</summary>
    Task<TaskCancelReceipt> CancelTaskAsync(string sessionId, CancellationToken ct = default) =>
        Task.FromResult(new TaskCancelReceipt());

    /// <summary>Polls one task; the endpoint does not check <c>origin=task</c>, so callers must pass a verified task session.</summary>
    Task<AgentTaskReceipt> TaskStatusAsync(string sessionId, CancellationToken ct = default) =>
        Task.FromResult(new AgentTaskReceipt());

    Task<SkillListOut> FetchSkillsAsync(string? scope = null, CancellationToken ct = default) => Task.FromResult(new SkillListOut());
    Task<SkillToggleReceipt> ToggleSkillAsync(string key, bool enabled, CancellationToken ct = default) =>
        Task.FromResult(new SkillToggleReceipt { Key = key, Enabled = enabled });
    Task<SkillDetailOut> CreateSkillAsync(SkillCreateRequest request, CancellationToken ct = default) => Task.FromResult(new SkillDetailOut());
    Task DeleteSkillAsync(string key, CancellationToken ct = default) => Task.CompletedTask;
    Task<SkillDetailOut> GetSkillAsync(string key, CancellationToken ct = default) => Task.FromResult(new SkillDetailOut());

    Task<McpServerListOut> FetchMcpServersAsync(CancellationToken ct = default) => Task.FromResult(new McpServerListOut());
    Task<ExternalMcpServerOut> CreateMcpServerAsync(McpServerCreateIn request, CancellationToken ct = default) => Task.FromResult(new ExternalMcpServerOut());
    Task<ExternalMcpServerOut> UpdateMcpServerAsync(string id, McpServerUpdateIn request, CancellationToken ct = default) => Task.FromResult(new ExternalMcpServerOut());
    Task<ExternalMcpServerOut> ToggleMcpServerAsync(string id, bool enabled, CancellationToken ct = default) => Task.FromResult(new ExternalMcpServerOut());
    Task<McpServerProbeOut> ProbeMcpServerAsync(string id, CancellationToken ct = default) => Task.FromResult(new McpServerProbeOut());
    Task DeleteMcpServerAsync(string id, CancellationToken ct = default) => Task.CompletedTask;

    Task<GlobalApprovalModeOut> FetchGlobalApprovalModeAsync(CancellationToken ct = default) => Task.FromResult(new GlobalApprovalModeOut());
    Task<GlobalApprovalModeOut> SetGlobalApprovalModeAsync(GlobalApprovalMode mode, CancellationToken ct = default) =>
        Task.FromResult(new GlobalApprovalModeOut { Mode = GlobalApprovalModeValues.ToWire(mode) });

    Task<UsageSummary> FetchUsageAsync(int days, CancellationToken ct = default) => Task.FromResult(new UsageSummary());

    Task<FolderEntries> FetchFolderEntriesAsync(SessionScope scope, string subpath, CancellationToken ct = default) => Task.FromResult(new FolderEntries());
    Task<DownloadedFolderFile> FetchFolderFileAsync(string ownerKind, long ownerId, string subpath, CancellationToken ct = default) => Task.FromResult(new DownloadedFolderFile());
    Task<AttachmentReceipt> CreateFolderRefAsync(string sessionId, string kind, long ownerId, string subpath, CancellationToken ct = default) =>
        Task.FromResult(new AttachmentReceipt());
    Task<DownloadedFolderFile> DownloadAttachmentAsync(string sessionId, string attachmentId, CancellationToken ct = default) =>
        Task.FromResult(new DownloadedFolderFile());

    Task<GlobalSearchResult> GlobalSearchAsync(string query, int limit = 5, CancellationToken ct = default) => Task.FromResult(new GlobalSearchResult());
    Task<WeChatIntakeRecordsPage> FetchWeChatIntakeRecordsAsync(int limit = 20, string? status = null, CancellationToken ct = default) =>
        Task.FromResult(new WeChatIntakeRecordsPage());
    Task<List<AgentBotSummary>> FetchBotsAsync(CancellationToken ct = default) => Task.FromResult(new List<AgentBotSummary>());

    /// <summary>Answers a <c>ui_action</c> control frame; without it the server-side waiter times out.</summary>
    Task SubmitUiActionResultAsync(string callId, string outcome, string code, string detail, string observedLocation, CancellationToken ct = default) =>
        Task.CompletedTask;

    /// <summary>Answers a <c>ui_snapshot_request</c> control frame with the page state the model may see.</summary>
    Task SubmitUiSnapshotAsync(string requestId, JsonElement state, string route, string? note, IReadOnlyList<string> availableActions,
        IReadOnlyList<UiBlockedAction> blockedActions, JsonElement privateState, CancellationToken ct = default) => Task.CompletedTask;

    /// <summary>Posts the result of a local whitelisted device tool (always 200; read <c>Accepted</c>).</summary>
    Task<DeviceToolResultReceipt> SubmitDeviceToolResultAsync(string callId, string toolName, string status, JsonElement? output,
        long durationMs, CancellationToken ct = default) => Task.FromResult(new DeviceToolResultReceipt());
}

public sealed class LiveCopilotApi : ICopilotApi, IDisposable
{
    /// <summary>Default max gap between SSE reads/headers before the stream is aborted.</summary>
    public static readonly TimeSpan DefaultIdleTimeout = TimeSpan.FromSeconds(120);

    /// <summary>Fixed diagnostic detail carried in <see cref="FachuanException.Body"/> on idle timeout.</summary>
    public const string IdleTimeoutDetail = "流式响应超时";

    private readonly ApiClient _client;
    private readonly TimeSpan _idleTimeout;

    public LiveCopilotApi(string baseUrl, AuthManager auth, HttpClient? http = null, TimeSpan? idleTimeout = null)
    {
        _client = new ApiClient(baseUrl, auth, http);
        _idleTimeout = idleTimeout ?? DefaultIdleTimeout;
    }

    /// <summary>Effective idle timeout (null-ish/infinite values disable the watchdog).</summary>
    public TimeSpan IdleTimeout => _idleTimeout;

    private bool HasIdleTimeout => _idleTimeout > TimeSpan.Zero && _idleTimeout != Timeout.InfiniteTimeSpan;

    private CancellationTokenSource CreateIdleCts(CancellationToken ct)
    {
        var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        if (HasIdleTimeout) cts.CancelAfter(_idleTimeout);
        return cts;
    }

    private void ResetIdle(CancellationTokenSource idleCts)
    {
        if (!HasIdleTimeout) return;
        try
        {
            idleCts.CancelAfter(_idleTimeout);
        }
        catch (ObjectDisposedException)
        {
            // Stream already finished/disposed.
        }
    }

    public void Dispose() => _client.Dispose();

    public Task<List<ScopeOption>> FetchScopeOptionsAsync(CancellationToken ct = default) =>
        ScopeOptionsApi.FetchAsync(_client, ct);

    private static Dictionary<string, string> Query(params (string Key, string? Value)[] pairs)
    {
        var dict = new Dictionary<string, string>();
        foreach (var (key, value) in pairs)
        {
            if (!string.IsNullOrEmpty(value)) dict[key] = value!;
        }
        return dict;
    }

    public async Task<List<AgentSession>> ListSessionsAsync(string? origin = null, CancellationToken ct = default)
    {
        var query = Query(("limit", "200"), ("origin", origin));
        return await _client.GetAsync<List<AgentSession>>("agent/sessions", query, ct) ?? new List<AgentSession>();
    }

    public async Task<List<AgentSession>> ListSessionsAsync(string? origin, long? caseId, long? contractId, CancellationToken ct = default)
    {
        var query = Query(("limit", "200"), ("origin", origin),
            ("case_id", caseId?.ToString()), ("contract_id", contractId?.ToString()));
        return await _client.GetAsync<List<AgentSession>>("agent/sessions", query, ct) ?? new List<AgentSession>();
    }

    public Task<AgentSession> CreateSessionAsync(string? title, string? agentKind, SessionScope scope, CancellationToken ct = default) =>
        CreateSessionCoreAsync(title, agentKind, scope, null, ct);

    public Task<AgentSession> CreateSessionAsync(string? title, string? agentKind, SessionScope scope, string? botId, CancellationToken ct = default) =>
        CreateSessionCoreAsync(title, agentKind, scope, botId, ct);

    private async Task<AgentSession> CreateSessionCoreAsync(string? title, string? agentKind, SessionScope scope, string? botId, CancellationToken ct)
    {
        // An empty bot id is not a valid bot_id: the wire uses "" for a bare session, so the key
        // is dropped instead of sent (FachuanJson drops nulls).
        var bot = botId?.Trim();
        var body = new CreateSessionIn
        {
            Title = title ?? "",
            Origin = scope.Origin,
            CaseId = scope.Kind == ScopeKind.Case ? scope.RefId : null,
            ContractId = scope.Kind == ScopeKind.Contract ? scope.RefId : null,
            AgentKind = string.IsNullOrEmpty(agentKind) ? null : agentKind,
            BotId = string.IsNullOrEmpty(bot) ? null : bot,
        };
        var result = await _client.PostAsync<AgentSession>("agent/sessions", body, ct);
        return result ?? throw FachuanException.InvalidResponse("create session 响应为空");
    }

    public async Task<AgentSession> RenameSessionAsync(string sessionId, string title, CancellationToken ct = default)
    {
        var result = await _client.PatchAsync<AgentSession>($"agent/sessions/{sessionId}", new { title }, ct);
        return result ?? throw FachuanException.InvalidResponse("rename session 响应为空");
    }

    public async Task<long> DeleteSessionAsync(string sessionId, CancellationToken ct = default)
    {
        var receipt = await _client.DeleteAsync<DeleteSessionReceipt>($"agent/sessions/{sessionId}", ct);
        return receipt?.Deleted ?? 0;
    }

    public async Task<List<AgentHistoryMessage>> FetchHistoryAsync(string sessionId, int limit = 200, long? beforeId = null, CancellationToken ct = default)
    {
        var query = Query(("limit", limit.ToString()), ("before_id", beforeId?.ToString()));
        return await _client.GetAsync<List<AgentHistoryMessage>>($"agent/sessions/{sessionId}/messages", query, ct)
               ?? new List<AgentHistoryMessage>();
    }

    public async Task<List<BackendOption>> FetchBackendsAsync(CancellationToken ct = default) =>
        await _client.GetAsync<List<BackendOption>>("agent/backends", null, ct) ?? new List<BackendOption>();

    public async Task<AbortReceipt> AbortAsync(string sessionId, CancellationToken ct = default) =>
        await _client.PostEmptyAsync<AbortReceipt>($"agent/sessions/{sessionId}/abort", ct)
        ?? throw FachuanException.InvalidResponse("abort 响应为空");

    public async Task<ApprovalDecideResult> DecideApprovalAsync(string approvalId, bool approved, string? reason, CancellationToken ct = default)
    {
        var body = new Dictionary<string, object?> { ["approved"] = approved };
        if (!string.IsNullOrEmpty(reason)) body["reason"] = reason;
        return await _client.PostAsync<ApprovalDecideResult>($"agent/approval/{approvalId}/decide", body, ct)
               ?? throw FachuanException.InvalidResponse("decide 响应为空");
    }

    public async Task<List<PendingApproval>> PendingApprovalsAsync(CancellationToken ct = default) =>
        await _client.GetAsync<List<PendingApproval>>("agent/approvals/pending", null, ct) ?? new List<PendingApproval>();

    public async Task<QuestionAnswerReceipt> AnswerQuestionAsync(string questionId, IReadOnlyList<QuestionAnswerItem> answers, bool skipped, CancellationToken ct = default)
    {
        var body = new { answers, skipped };
        return await _client.PostAsync<QuestionAnswerReceipt>($"agent/question/{questionId}/answer", body, ct)
               ?? throw FachuanException.InvalidResponse("answer 响应为空");
    }

    public async Task<List<PendingQuestion>> PendingQuestionsAsync(CancellationToken ct = default) =>
        await _client.GetAsync<List<PendingQuestion>>("agent/questions/pending", null, ct) ?? new List<PendingQuestion>();

    private sealed class EmptyResponse { }

    public async Task RateMessageAsync(long messageId, string rating, CancellationToken ct = default)
    {
        await _client.PostAsync<EmptyResponse>($"agent/messages/{messageId}/rating", new { rating }, ct);
    }

    public async Task<AttachmentReceipt> UploadAttachmentAsync(string sessionId, string filename, string mime, byte[] data, CancellationToken ct = default)
    {
        return await _client.UploadAsync<AttachmentReceipt>($"agent/sessions/{sessionId}/attachments", filename, mime, data, ct)
               ?? throw FachuanException.InvalidResponse("upload 响应为空");
    }

    public async Task<SessionStats> SessionStatsAsync(string sessionId, CancellationToken ct = default) =>
        await _client.GetAsync<SessionStats>($"agent/sessions/{sessionId}/stats", null, ct)
        ?? throw FachuanException.InvalidResponse("stats 响应为空");

    public async Task<CompactReceipt> CompactAsync(string sessionId, CancellationToken ct = default) =>
        await _client.PostEmptyAsync<CompactReceipt>($"agent/sessions/{sessionId}/compact", ct)
        ?? throw FachuanException.InvalidResponse("compact 响应为空");

    public async Task<AbortReceipt> SteerAsync(string sessionId, string message, CancellationToken ct = default)
    {
        var body = new Dictionary<string, object?> { ["message"] = message };
        return await _client.PostAsync<AbortReceipt>($"agent/sessions/{sessionId}/steer", body, ct)
               ?? throw FachuanException.InvalidResponse("steer 响应为空");
    }

    // MARK: - Run control / tasks

    public async Task<SteerReceipt> FollowUpAsync(string sessionId, string message, CancellationToken ct = default)
    {
        var body = new SteerIn { Message = message };
        return await _client.PostAsync<SteerReceipt>($"agent/sessions/{sessionId}/follow-up", body, ct)
               ?? throw FachuanException.InvalidResponse("follow-up 响应为空");
    }

    public async Task<ClearQueueReceipt> ClearQueueAsync(string sessionId, CancellationToken ct = default) =>
        await _client.DeleteAsync<ClearQueueReceipt>($"agent/sessions/{sessionId}/queue", ct)
        ?? throw FachuanException.InvalidResponse("clear queue 响应为空");

    public async Task<ToolCancelReceipt> CancelToolAsync(string sessionId, string toolCallId, CancellationToken ct = default) =>
        await _client.PostEmptyAsync<ToolCancelReceipt>($"agent/sessions/{sessionId}/tools/{toolCallId}/cancel", ct)
        ?? throw FachuanException.InvalidResponse("tool cancel 响应为空");

    public async Task<List<AgentStreamEvent>> ReplayEventsAsync(string sessionId, long lastEventId, CancellationToken ct = default)
    {
        var query = Query(("last_event_id", lastEventId.ToString()));
        var frames = await _client.GetAsync<List<JsonElement>>($"agent/sessions/{sessionId}/events/replay", query, ct)
                     ?? new List<JsonElement>();
        var events = new List<AgentStreamEvent>(frames.Count);
        foreach (var frame in frames)
        {
            try
            {
                events.Add(AgentStreamEvent.Parse(frame.GetRawText()));
            }
            catch (FachuanException)
            {
                // One unparsable frame must not drop the rest of the replay.
            }
        }
        return events;
    }

    public async Task<BackgroundOut> FetchBackgroundAsync(string sessionId, CancellationToken ct = default) =>
        await _client.GetAsync<BackgroundOut>($"agent/sessions/{sessionId}/background", null, ct)
        ?? throw FachuanException.InvalidResponse("background 响应为空");

    public async Task<AgentTaskReceipt> SubmitTaskAsync(string message, string title, SessionScope scope, CancellationToken ct = default, string? botId = null)
    {
        // TaskIn only carries case_id/contract_id (origin is fixed to task); the attribution
        // follows createSession: a chat scope sends neither key. Empty bot_id is not sent.
        var bot = botId?.Trim();
        var body = new SubmitTaskIn
        {
            Message = message,
            Title = title,
            CaseId = scope.Kind == ScopeKind.Case ? scope.RefId : null,
            ContractId = scope.Kind == ScopeKind.Contract ? scope.RefId : null,
            BotId = string.IsNullOrEmpty(bot) ? null : bot,
        };
        return await _client.PostAsync<AgentTaskReceipt>("agent/tasks", body, ct)
               ?? throw FachuanException.InvalidResponse("submit task 响应为空");
    }

    public async Task<TaskCancelReceipt> CancelTaskAsync(string sessionId, CancellationToken ct = default) =>
        await _client.DeleteAsync<TaskCancelReceipt>($"agent/tasks/{sessionId}", ct)
        ?? throw FachuanException.InvalidResponse("cancel task 响应为空");

    public async Task<AgentTaskReceipt> TaskStatusAsync(string sessionId, CancellationToken ct = default) =>
        await _client.GetAsync<AgentTaskReceipt>($"agent/tasks/{sessionId}", null, ct)
        ?? throw FachuanException.InvalidResponse("task status 响应为空");

    // MARK: - Skills

    public async Task<SkillListOut> FetchSkillsAsync(string? scope = null, CancellationToken ct = default)
    {
        var query = Query(("scope", scope));
        return await _client.GetAsync<SkillListOut>("agent/skills", query, ct)
               ?? throw FachuanException.InvalidResponse("skills 响应为空");
    }

    public async Task<SkillToggleReceipt> ToggleSkillAsync(string key, bool enabled, CancellationToken ct = default)
    {
        var path = CopilotApiPaths.SkillKeyPath(key);
        return await _client.PatchAsync<SkillToggleReceipt>(path, new SkillToggleRequest { Enabled = enabled }, ct)
               ?? throw FachuanException.InvalidResponse("skill toggle 响应为空");
    }

    public async Task<SkillDetailOut> CreateSkillAsync(SkillCreateRequest request, CancellationToken ct = default) =>
        await _client.PostAsync<SkillDetailOut>("agent/skills", request, ct)
        ?? throw FachuanException.InvalidResponse("create skill 响应为空");

    public Task DeleteSkillAsync(string key, CancellationToken ct = default) =>
        _client.DeleteVoidAsync(CopilotApiPaths.SkillKeyPath(key), ct);

    public async Task<SkillDetailOut> GetSkillAsync(string key, CancellationToken ct = default) =>
        await _client.GetAsync<SkillDetailOut>(CopilotApiPaths.SkillKeyPath(key), null, ct)
        ?? throw FachuanException.InvalidResponse("skill 响应为空");

    // MARK: - External MCP servers

    public async Task<McpServerListOut> FetchMcpServersAsync(CancellationToken ct = default) =>
        await _client.GetAsync<McpServerListOut>("agent/mcp-servers", null, ct)
        ?? throw FachuanException.InvalidResponse("mcp-servers 响应为空");

    public async Task<ExternalMcpServerOut> CreateMcpServerAsync(McpServerCreateIn request, CancellationToken ct = default) =>
        await _client.PostAsync<ExternalMcpServerOut>("agent/mcp-servers", request, ct)
        ?? throw FachuanException.InvalidResponse("create mcp server 响应为空");

    public async Task<ExternalMcpServerOut> UpdateMcpServerAsync(string id, McpServerUpdateIn request, CancellationToken ct = default) =>
        await _client.PatchAsync<ExternalMcpServerOut>($"agent/mcp-servers/{id}", request, ct)
        ?? throw FachuanException.InvalidResponse("update mcp server 响应为空");

    public async Task<ExternalMcpServerOut> ToggleMcpServerAsync(string id, bool enabled, CancellationToken ct = default) =>
        await _client.PostAsync<ExternalMcpServerOut>($"agent/mcp-servers/{id}/toggle", new McpServerToggleIn { Enabled = enabled }, ct)
        ?? throw FachuanException.InvalidResponse("toggle mcp server 响应为空");

    public async Task<McpServerProbeOut> ProbeMcpServerAsync(string id, CancellationToken ct = default) =>
        await _client.PostEmptyAsync<McpServerProbeOut>($"agent/mcp-servers/{id}/probe", ct)
        ?? throw FachuanException.InvalidResponse("probe mcp server 响应为空");

    public Task DeleteMcpServerAsync(string id, CancellationToken ct = default) =>
        _client.DeleteVoidAsync($"agent/mcp-servers/{id}", ct);

    // MARK: - Approval mode / usage

    public async Task<GlobalApprovalModeOut> FetchGlobalApprovalModeAsync(CancellationToken ct = default) =>
        await _client.GetAsync<GlobalApprovalModeOut>("agent/approval/mode", null, ct)
        ?? throw FachuanException.InvalidResponse("approval mode 响应为空");

    public async Task<GlobalApprovalModeOut> SetGlobalApprovalModeAsync(GlobalApprovalMode mode, CancellationToken ct = default) =>
        await _client.PutAsync<GlobalApprovalModeOut>("agent/approval/mode",
            new GlobalApprovalModeIn { Mode = GlobalApprovalModeValues.ToWire(mode) }, ct)
        ?? throw FachuanException.InvalidResponse("approval mode 响应为空");

    public async Task<UsageSummary> FetchUsageAsync(int days, CancellationToken ct = default) =>
        await _client.GetAsync<UsageSummary>("agent/usage", Query(("days", days.ToString())), ct)
        ?? throw FachuanException.InvalidResponse("usage 响应为空");

    // MARK: - Bound folders / attachment download

    public async Task<FolderEntries> FetchFolderEntriesAsync(SessionScope scope, string subpath, CancellationToken ct = default)
    {
        // A chat session has no bound folder. The backend's own "not browsable + one reason"
        // shape is what the panel renders, so it is answered here without a request.
        if (scope.Kind == ScopeKind.Chat)
        {
            return new FolderEntries { Browsable = false, Message = "该会话没有绑定文件夹" };
        }
        if (scope.RefId is not { } ownerId)
        {
            return new FolderEntries
            {
                Browsable = false,
                Message = scope.Kind == ScopeKind.Contract ? "未指定合同" : "未指定案件",
            };
        }
        var path = scope.Kind == ScopeKind.Contract
            ? $"contracts/{ownerId}/folder-entries"
            : $"cases/{ownerId}/folder-entries";
        return await _client.GetAsync<FolderEntries>(path, Query(("subpath", subpath)), ct)
               ?? throw FachuanException.InvalidResponse("folder-entries 响应为空");
    }

    public async Task<DownloadedFolderFile> FetchFolderFileAsync(string ownerKind, long ownerId, string subpath, CancellationToken ct = default)
    {
        var kind = ownerKind.Trim().ToLowerInvariant();
        var path = kind switch
        {
            "case" => $"cases/{ownerId}/folder-file",
            "contract" => $"contracts/{ownerId}/folder-file",
            _ => throw FachuanException.Network("不支持的文件归属类型"),
        };
        // The subpath must survive the guard byte-for-byte: anything that could change the
        // request target (.., absolute path, control characters, an already-encoded separator)
        // is refused before a request is built.
        var trusted = CopilotApiPaths.TrustedSubpath(subpath);
        if (ownerId <= 0 || trusted == null || trusted != subpath)
        {
            throw FachuanException.Network("文件路径不可信，已阻止打开");
        }
        var raw = await _client.GetRawAsync(path, new Dictionary<string, string> { ["subpath"] = trusted }, ct);
        return DownloadedFolderFile.FromRaw(raw, CopilotApiPaths.FileNameOf(trusted));
    }

    public async Task<DownloadedFolderFile> DownloadAttachmentAsync(string sessionId, string attachmentId, CancellationToken ct = default)
    {
        var safeSession = CopilotApiPaths.SafeAttachmentIdentifier(sessionId);
        var safeAttachment = CopilotApiPaths.SafeAttachmentIdentifier(attachmentId);
        if (safeSession == null || safeAttachment == null)
        {
            throw FachuanException.Network("附件标识无效");
        }
        var raw = await _client.GetRawAsync($"agent/sessions/{safeSession}/attachments/{safeAttachment}/download", null, ct);
        // RawResponse carries no Content-Disposition, so the fallback name is used; the server's
        // own filename is never trusted as a local path anyway.
        return DownloadedFolderFile.FromRaw(raw, $"attachment-{safeAttachment}");
    }

    public async Task<AttachmentReceipt> CreateFolderRefAsync(string sessionId, string kind, long ownerId, string subpath, CancellationToken ct = default)
    {
        var body = new FolderRefIn { Kind = kind, OwnerId = ownerId, Subpath = subpath };
        return await _client.PostAsync<AttachmentReceipt>($"agent/sessions/{sessionId}/folder-refs", body, ct)
               ?? throw FachuanException.InvalidResponse("folder-ref 响应为空");
    }

    // MARK: - Search / WeChat intake / bots

    public async Task<GlobalSearchResult> GlobalSearchAsync(string query, int limit = 5, CancellationToken ct = default)
    {
        // The server clamps limit to 10 as well; clamping here keeps the request honest and stops
        // a caller from asking for 0.
        var clamped = Math.Clamp(limit, 1, 10);
        return await _client.GetAsync<GlobalSearchResult>("search",
            Query(("q", query), ("limit", clamped.ToString())), ct)
            ?? throw FachuanException.InvalidResponse("search 响应为空");
    }

    public async Task<WeChatIntakeRecordsPage> FetchWeChatIntakeRecordsAsync(int limit = 20, string? status = null, CancellationToken ct = default)
    {
        var clamped = Math.Clamp(limit, 1, 100);
        return await _client.GetAsync<WeChatIntakeRecordsPage>("wechat-intake/records",
            Query(("limit", clamped.ToString()), ("status", status)), ct)
            ?? throw FachuanException.InvalidResponse("wechat-intake 响应为空");
    }

    public async Task<List<AgentBotSummary>> FetchBotsAsync(CancellationToken ct = default) =>
        await _client.GetAsync<List<AgentBotSummary>>("agent/bots", null, ct) ?? new List<AgentBotSummary>();

    // MARK: - Control-frame receipts

    public async Task SubmitUiActionResultAsync(string callId, string outcome, string code, string detail, string observedLocation, CancellationToken ct = default)
    {
        var body = new UiActionResultIn
        {
            CallId = callId,
            Outcome = outcome,
            Code = code,
            Detail = detail,
            ObservedLocation = observedLocation,
        };
        // The receipt only matters to the waiting side; the caller does not keep it.
        await _client.PostAsync<EmptyResponse>("agent/ui-action-results", body, ct);
    }

    public async Task SubmitUiSnapshotAsync(string requestId, JsonElement state, string route, string? note,
        IReadOnlyList<string> availableActions, IReadOnlyList<UiBlockedAction> blockedActions, JsonElement privateState, CancellationToken ct = default)
    {
        var body = new UiSnapshotIn
        {
            // An undefined element cannot be serialized; omitting the key means the server's own
            // empty-object default, which is the same statement.
            State = state.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null ? null : state,
            Route = route,
            Note = note,
            AvailableActions = availableActions.ToList(),
            BlockedActions = blockedActions.ToList(),
            PrivateState = privateState.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null ? null : privateState,
        };
        await _client.PostAsync<EmptyResponse>($"agent/ui-snapshots/{requestId}", body, ct);
    }

    public async Task<DeviceToolResultReceipt> SubmitDeviceToolResultAsync(string callId, string toolName, string status, JsonElement? output,
        long durationMs, CancellationToken ct = default)
    {
        // A null / undefined element cannot be serialized; omitting the key means `output: null`
        // on the server (the field is optional there).
        JsonElement? safeOutput = null;
        if (output is { } element && element.ValueKind != JsonValueKind.Null && element.ValueKind != JsonValueKind.Undefined)
        {
            safeOutput = element;
        }
        var body = new DeviceToolResultIn
        {
            CallId = callId,
            ToolName = toolName,
            Status = status,
            Output = safeOutput,
            DurationMs = Math.Clamp(durationMs, 0, 86_400_000),
        };
        // The endpoint answers 200 even when ownership cannot be verified (accepted=false), so a
        // rejection is read from the receipt instead of from an exception.
        return await _client.PostAsync<DeviceToolResultReceipt>($"agent/device-tool-results/{callId}", body, ct)
               ?? throw FachuanException.InvalidResponse("device tool result 响应为空");
    }

    public async IAsyncEnumerable<SseFrame> RegenerateAsync(
        string sessionId, long fromMessageId, string mode, string? agent,
        [EnumeratorCancellation] CancellationToken ct = default)
    {
        var body = new Dictionary<string, object?>
        {
            ["from_message_id"] = fromMessageId,
            ["mode"] = mode,
        };
        if (!string.IsNullOrEmpty(agent)) body["agents"] = new[] { agent };
        var json = JsonSerializer.Serialize(body, FachuanJson.Options);
        var url = _client.BuildUrl($"agent/sessions/{sessionId}/regenerate");
        var access = await _client.TokenStore.AccessTokenAsync(ct);
        using var idleCts = CreateIdleCts(ct);
        HttpResponseMessage response;
        try
        {
            response = await OpenStreamAsync(url, json, access, idleCts.Token);
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested && idleCts.IsCancellationRequested)
        {
            throw FachuanException.Network(IdleTimeoutDetail);
        }
        using var _response = response;
        var stream = await ReadBodyStreamAsync(response, idleCts, ct);
        var decoder = new SseDecoder();
        var buffer = new byte[8192];
        while (true)
        {
            int read;
            try
            {
                read = await stream.ReadAsync(buffer, idleCts.Token);
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                throw;
            }
            catch (OperationCanceledException) when (idleCts.IsCancellationRequested)
            {
                throw FachuanException.Network(IdleTimeoutDetail);
            }
            catch (Exception e) when (e is IOException or HttpRequestException)
            {
                throw FachuanException.Network(e.Message);
            }
            if (read == 0) break;
            ResetIdle(idleCts);
            var chunk = new byte[read];
            Buffer.BlockCopy(buffer, 0, chunk, 0, read);
            foreach (var frame in decoder.Push(chunk)) yield return frame;
        }
        foreach (var frame in decoder.Finish()) yield return frame;
    }

    // MARK: - SSE

    public async IAsyncEnumerable<SseFrame> SendMessageAsync(
        string sessionId,
        string message,
        IReadOnlyList<AgentSpec>? agents,
        string? idempotencyKey,
        [EnumeratorCancellation] CancellationToken ct = default)
    {
        var body = new Dictionary<string, object?> { ["message"] = message };
        if (agents != null && agents.Count > 0) body["agents"] = agents;
        if (!string.IsNullOrEmpty(idempotencyKey)) body["idempotency_key"] = idempotencyKey;
        var json = JsonSerializer.Serialize(body, FachuanJson.Options);
        var url = _client.BuildUrl($"agent/sessions/{sessionId}/messages");

        var access = await _client.TokenStore.AccessTokenAsync(ct);
        using var idleCts = CreateIdleCts(ct);
        HttpResponseMessage response;
        try
        {
            response = await OpenStreamAsync(url, json, access, idleCts.Token);
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested && idleCts.IsCancellationRequested)
        {
            throw FachuanException.Network(IdleTimeoutDetail);
        }
        using var _response = response;
        var stream = await ReadBodyStreamAsync(response, idleCts, ct);

        var decoder = new SseDecoder();
        var buffer = new byte[8192];
        while (true)
        {
            int read;
            try
            {
                read = await stream.ReadAsync(buffer, idleCts.Token);
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                throw;
            }
            catch (OperationCanceledException) when (idleCts.IsCancellationRequested)
            {
                throw FachuanException.Network(IdleTimeoutDetail);
            }
            catch (Exception e) when (e is IOException or HttpRequestException)
            {
                throw FachuanException.Network(e.Message);
            }
            if (read == 0) break;
            ResetIdle(idleCts);
            var chunk = new byte[read];
            Buffer.BlockCopy(buffer, 0, chunk, 0, read);
            foreach (var frame in decoder.Push(chunk)) yield return frame;
        }
        foreach (var frame in decoder.Finish()) yield return frame;
    }

    private static async Task<Stream> ReadBodyStreamAsync(HttpResponseMessage response, CancellationTokenSource idleCts, CancellationToken callerCt)
    {
        try
        {
            return await response.Content.ReadAsStreamAsync(idleCts.Token);
        }
        catch (OperationCanceledException) when (!callerCt.IsCancellationRequested && idleCts.IsCancellationRequested)
        {
            throw FachuanException.Network(IdleTimeoutDetail);
        }
    }

    private async Task<HttpResponseMessage> OpenStreamAsync(Uri url, string json, string? access, CancellationToken ct)
    {
        for (var attempt = 0; attempt < 2; attempt++)
        {
            using var req = new HttpRequestMessage(HttpMethod.Post, url)
            {
                Content = new StringContent(json, Encoding.UTF8, "application/json"),
            };
            req.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("text/event-stream"));
            if (!string.IsNullOrEmpty(access))
            {
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", access);
            }
            HttpResponseMessage resp;
            try
            {
                resp = await _client.Http.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, ct);
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                throw;
            }
            catch (Exception e) when (e is HttpRequestException or TaskCanceledException)
            {
                throw FachuanException.Network(e.Message);
            }
            if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
            {
                resp.Dispose();
                if (attempt == 0)
                {
                    var refreshed = await _client.TokenStore.RefreshTokensAsync(ct);
                    access = refreshed.Access;
                    continue;
                }
                throw FachuanException.Unauthorized();
            }
            if (!resp.IsSuccessStatusCode)
            {
                var status = (int)resp.StatusCode;
                resp.Dispose();
                throw FachuanException.Http(status);
            }
            return resp;
        }
        throw FachuanException.Unauthorized();
    }
}

/// <summary>Scope options (contracts + cases) for the session sidebar scope picker.</summary>
public sealed class ScopeOptionsApi
{
    private sealed class ContractListPage
    {
        [System.Text.Json.Serialization.JsonPropertyName("items")]
        public List<ContractItem> Items { get; set; } = new();
    }

    private sealed class ContractItem
    {
        [System.Text.Json.Serialization.JsonPropertyName("id")] public long? Id { get; set; }
        [System.Text.Json.Serialization.JsonPropertyName("name")] public string Name { get; set; } = "";
        [System.Text.Json.Serialization.JsonPropertyName("status")] public string? Status { get; set; }
    }

    private sealed class CaseItem
    {
        [System.Text.Json.Serialization.JsonPropertyName("id")] public long? Id { get; set; }
        [System.Text.Json.Serialization.JsonPropertyName("name")] public string Name { get; set; } = "";
        [System.Text.Json.Serialization.JsonPropertyName("status")] public string? Status { get; set; }
        [System.Text.Json.Serialization.JsonPropertyName("contract_id")] public long? ContractId { get; set; }
    }

    public static async Task<List<ScopeOption>> FetchAsync(ApiClient client, CancellationToken ct = default)
    {
        // The two endpoints are independent: run them in parallel (one RTT instead of two). Order of
        // the merged result stays contracts-then-cases, and a FachuanException on one endpoint does
        // not block the other (cancellation still propagates).
        var contractsTask = FetchContractsAsync(client, ct);
        var casesTask = FetchCasesAsync(client, ct);
        await Task.WhenAll(contractsTask, casesTask);
        var options = new List<ScopeOption>(contractsTask.Result);
        options.AddRange(casesTask.Result);
        return options;
    }

    private static async Task<List<ScopeOption>> FetchContractsAsync(ApiClient client, CancellationToken ct)
    {
        var options = new List<ScopeOption>();
        try
        {
            var page = await client.GetAsync<ContractListPage>("contracts/contracts",
                new Dictionary<string, string>
                {
                    ["page_size"] = "200",
                    ["slim"] = "true",
                    ["include_facets"] = "false",
                }, ct);
            foreach (var item in page?.Items ?? new List<ContractItem>())
            {
                if (item.Id is not { } id) continue;
                options.Add(new ScopeOption
                {
                    Id = $"contract:{id}",
                    Kind = "contract",
                    Name = item.Name,
                    ContractId = id,
                    Status = item.Status,
                });
            }
        }
        catch (FachuanException)
        {
            // Failure of one endpoint must not block the other.
        }
        return options;
    }

    private static async Task<List<ScopeOption>> FetchCasesAsync(ApiClient client, CancellationToken ct)
    {
        var options = new List<ScopeOption>();
        try
        {
            var cases = await client.GetAsync<List<CaseItem>>("cases/cases",
                new Dictionary<string, string> { ["slim"] = "true", ["limit"] = "200" }, ct);
            foreach (var item in cases ?? new List<CaseItem>())
            {
                if (item.Id is not { } id) continue;
                options.Add(new ScopeOption
                {
                    Id = $"case:{id}",
                    Kind = "case",
                    Name = item.Name,
                    ContractId = item.ContractId,
                    Status = item.Status,
                });
            }
        }
        catch (FachuanException)
        {
            // ignore
        }
        return options;
    }
}

/// <summary>
/// Pure path/identifier guards shared by the endpoints whose path is built from a server- or
/// user-supplied value. They live here (not in the transport) so the rules are testable on their
/// own and every caller applies the same one.
/// </summary>
public static class CopilotApiPaths
{
    /// <summary>
    /// Builds the <c>agent/skills/{key}</c> path. Skill keys look like <c>builtin:web-research</c> or
    /// <c>skill:&lt;uuid&gt;</c>: <c>:</c> is a legal path character and must stay raw — sending an
    /// already-encoded <c>%3A</c> would be encoded a second time into <c>%253A</c> and the server
    /// would look up a key nobody has. Everything that could change the request target
    /// (<c>/ ? # %</c>), spaces and non-ASCII are escaped exactly once.
    /// </summary>
    public static string SkillKeyPath(string key)
    {
        var sb = new StringBuilder("agent/skills/");
        foreach (var ch in key)
        {
            if (IsRawPathChar(ch))
            {
                sb.Append(ch);
            }
            else
            {
                sb.Append(Uri.EscapeDataString(ch.ToString()));
            }
        }
        return sb.ToString();
    }

    private static bool IsRawPathChar(char ch) =>
        (ch >= 'a' && ch <= 'z') || (ch >= 'A' && ch <= 'Z') || (ch >= '0' && ch <= '9')
        || ch == '-' || ch == '_' || ch == '.' || ch == '~' || ch == ':';

    /// <summary>
    /// Accepts a relative subpath of a bound folder or returns <c>null</c>. The value is used as a
    /// query parameter and as a display filename, so it must be exactly the caller's input (any
    /// leading/trailing whitespace means the caller built it from a bad source), must not be
    /// absolute (<c>/</c> or <c>~</c>), must carry no backslash, control character, quote or
    /// already-encoded separator (<c>%2f</c>/<c>%5c</c>), and must not contain an empty,
    /// <c>.</c> or <c>..</c> component — including its percent-encoded spelling (<c>%2e%2e</c>),
    /// which a second decoding pass on the server side would turn back into a traversal.
    /// </summary>
    public static string? TrustedSubpath(string? raw)
    {
        if (raw == null) return null;
        var value = raw.Trim();
        if (value.Length == 0 || value != raw) return null;
        if (value.StartsWith('/') || value.StartsWith('~')) return null;
        if (value.Contains('\\') || value.Contains('\0')) return null;
        if (value.Contains("%2e", StringComparison.OrdinalIgnoreCase)
            || value.Contains("%2f", StringComparison.OrdinalIgnoreCase)
            || value.Contains("%5c", StringComparison.OrdinalIgnoreCase)) return null;
        foreach (var ch in value)
        {
            if (ch < 0x20 || ch == 0x7F) return null;
        }
        if (value.IndexOfAny(new[] { '"', '[', ']' }) >= 0) return null;
        foreach (var component in value.Split('/'))
        {
            if (component.Length == 0 || component == "." || component == "..") return null;
        }
        return value;
    }

    /// <summary>Last path component of a trusted subpath, used as the download's display name.</summary>
    public static string FileNameOf(string subpath)
    {
        var index = subpath.LastIndexOf('/');
        var name = index >= 0 ? subpath[(index + 1)..] : subpath;
        return name.Length == 0 ? "file" : name;
    }

    /// <summary>
    /// Whitelist for identifiers spliced into a download path (session id / attachment id):
    /// 1–128 characters of letters, digits, <c>_</c> or <c>-</c> (the same shape as the transcript's
    /// attachment block). Anything else — <c>/</c>, <c>..</c>, <c>?</c>, <c>#</c>, <c>%</c> — could
    /// change the request target, so it is refused rather than escaped. Returns the trimmed value
    /// or <c>null</c>.
    /// </summary>
    public static string? SafeAttachmentIdentifier(string? raw)
    {
        if (raw == null) return null;
        var value = raw.Trim();
        if (value.Length == 0 || value.Length > 128) return null;
        foreach (var ch in value)
        {
            if (ch == '-' || ch == '_' || char.IsLetterOrDigit(ch)) continue;
            return null;
        }
        return value;
    }
}

// MARK: - Request bodies
//
// FachuanJson.Options has no naming policy, so every multi-word field is spelled out with
// [JsonPropertyName]. Null members are dropped (DefaultIgnoreCondition = WhenWritingNull), which
// is how "do not send this key at all" (bot_id, agent_kind, case_id, secret) is expressed.

internal sealed class CreateSessionIn
{
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("origin")] public string Origin { get; set; } = "chat";
    [JsonPropertyName("case_id")] public long? CaseId { get; set; }
    [JsonPropertyName("contract_id")] public long? ContractId { get; set; }
    [JsonPropertyName("agent_kind")] public string? AgentKind { get; set; }
    [JsonPropertyName("bot_id")] public string? BotId { get; set; }
}

internal sealed class SteerIn
{
    [JsonPropertyName("message")] public string Message { get; set; } = "";
}

internal sealed class SubmitTaskIn
{
    [JsonPropertyName("message")] public string Message { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("case_id")] public long? CaseId { get; set; }
    [JsonPropertyName("contract_id")] public long? ContractId { get; set; }
    [JsonPropertyName("bot_id")] public string? BotId { get; set; }
}

internal sealed class FolderRefIn
{
    [JsonPropertyName("kind")] public string Kind { get; set; } = "contract";
    [JsonPropertyName("owner_id")] public long OwnerId { get; set; }
    [JsonPropertyName("subpath")] public string Subpath { get; set; } = "";
}

internal sealed class UiActionResultIn
{
    [JsonPropertyName("call_id")] public string CallId { get; set; } = "";
    [JsonPropertyName("outcome")] public string Outcome { get; set; } = "";
    [JsonPropertyName("code")] public string Code { get; set; } = "";
    [JsonPropertyName("detail")] public string Detail { get; set; } = "";
    [JsonPropertyName("observed_location")] public string ObservedLocation { get; set; } = "";
}

internal sealed class UiSnapshotIn
{
    [JsonPropertyName("state")] public JsonElement? State { get; set; }
    [JsonPropertyName("route")] public string Route { get; set; } = "";
    [JsonPropertyName("note")] public string? Note { get; set; }
    [JsonPropertyName("available_actions")] public List<string> AvailableActions { get; set; } = new();
    [JsonPropertyName("blocked_actions")] public List<UiBlockedAction> BlockedActions { get; set; } = new();
    [JsonPropertyName("private_state")] public JsonElement? PrivateState { get; set; }
}

internal sealed class DeviceToolResultIn
{
    [JsonPropertyName("call_id")] public string CallId { get; set; } = "";
    [JsonPropertyName("tool_name")] public string ToolName { get; set; } = "";
    [JsonPropertyName("status")] public string Status { get; set; } = "";
    [JsonPropertyName("output")] public JsonElement? Output { get; set; }
    [JsonPropertyName("duration_ms")] public long DurationMs { get; set; }
}
