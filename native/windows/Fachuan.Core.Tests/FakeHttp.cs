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
}
