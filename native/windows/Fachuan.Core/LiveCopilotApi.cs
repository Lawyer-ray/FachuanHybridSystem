using System.Net.Http.Headers;
using System.Runtime.CompilerServices;
using System.Text;
using System.Text.Json;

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

    public async Task<AgentSession> CreateSessionAsync(string? title, string? agentKind, SessionScope scope, CancellationToken ct = default)
    {
        var body = new Dictionary<string, object?>
        {
            ["title"] = title ?? "",
            ["origin"] = scope.Origin,
        };
        if (scope.Kind == ScopeKind.Case && scope.RefId is { } caseId) body["case_id"] = caseId;
        if (scope.Kind == ScopeKind.Contract && scope.RefId is { } contractId) body["contract_id"] = contractId;
        if (!string.IsNullOrEmpty(agentKind)) body["agent_kind"] = agentKind;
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
