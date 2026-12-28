using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// R1 F-05: a failed turn showed only the 「本轮未完成 / 生成失败」 badge with no recovery action and
/// no error message. These tests pin the retry gates, the error-frame → LastError surfacing that
/// feeds the existing ErrorClassifier action bar, and the store-level retry round trip.
/// </summary>
public class ErrorActionTests
{
    private static SseFrame Frame(string type, Action<AgentStreamEvent>? configure = null) =>
        new() { Event = Configure(type, configure) };

    private static AgentStreamEvent Configure(string type, Action<AgentStreamEvent>? configure)
    {
        var evt = new AgentStreamEvent { EventType = type };
        configure?.Invoke(evt);
        return evt;
    }

    private static (CopilotStore Store, FakeCopilotApi Api) Make()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        return (new CopilotStore(api, auth), api);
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
    /// Waits for the stream pump to fully exit (StoreEvent.StreamFinished is raised in its finally
    /// block). Needed before touching FakeCopilotApi.Stream again: IsStreaming flips false on the
    /// terminal frame while the pump may still be inside its foreach over that list, so Clear()
    /// there would throw InvalidOperationException on the next MoveNext.
    /// </summary>
    private static async Task WaitPumpFinished(CopilotStore store, Func<int> finishedCount)
    {
        await WaitUntil(() => finishedCount() > 0 && !store.IsStreaming && !store.IsSubmitting);
    }

    private static CopilotMessage Assistant(bool streaming = false, bool failed = false, string? finish = null) =>
        new() { Role = MessageRole.Assistant, Streaming = streaming, Failed = failed, FinishReason = finish };

    private static CopilotMessage User(string text, string? outbound = null) =>
        new() { Role = MessageRole.User, Content = text, OutboundText = outbound };

    [Fact]
    public void CanRetry_OnlyForFinishedFailedAssistantBubbles()
    {
        Assert.True(MessageActions.CanRetry(Assistant(failed: true)));
        Assert.True(MessageActions.CanRetry(Assistant(finish: "error")));
        Assert.True(MessageActions.CanRetry(Assistant(failed: true, finish: "error")));
        Assert.True(MessageActions.CanRetry(Assistant(finish: "ERROR"))); // case-insensitive terminal
        // Not retryable: still streaming, healthy answer, cancelled, truncated-only, or a user row.
        Assert.False(MessageActions.CanRetry(Assistant(streaming: true, failed: true)));
        Assert.False(MessageActions.CanRetry(Assistant(finish: "ok")));
        Assert.False(MessageActions.CanRetry(Assistant(finish: "degraded")));
        Assert.False(MessageActions.CanRetry(Assistant(finish: "cancelled")));
        Assert.False(MessageActions.CanRetry(new CopilotMessage { Role = MessageRole.Assistant, Truncated = true }));
        Assert.False(MessageActions.CanRetry(User("hi")));
        Assert.False(MessageActions.CanRetry(new CopilotMessage { Role = MessageRole.Tool }));
    }

    [Fact]
    public void RetryPrompt_FindsNearestEarlierUserRowAndPrefersOutboundText()
    {
        var rows = new List<CopilotMessage>
        {
            User("第一轮", "[引用] 第一轮"),
            Assistant(finish: "ok"),
            User("显示正文", "完整出站正文\n\n[已上传附件：a.pdf (attachment_id=att-1)]"),
            Assistant(failed: true, finish: "error"),
            new() { Role = MessageRole.Tool, Content = "tool out" },
            Assistant(failed: true),
        };
        Assert.Equal("完整出站正文\n\n[已上传附件：a.pdf (attachment_id=att-1)]", MessageActions.RetryPrompt(rows, 3));
        // History rows have no OutboundText: fall back to the displayed body.
        Assert.Equal("第一轮", MessageActions.RetryPrompt(
            new List<CopilotMessage> { User("第一轮"), Assistant(failed: true) }, 1));
        // Nearest previous user row wins even with tool rows in between.
        Assert.Equal("完整出站正文\n\n[已上传附件：a.pdf (attachment_id=att-1)]", MessageActions.RetryPrompt(rows, 5));
        // No prompting user row / blank prompt / non-retryable target / bad index → null.
        Assert.Null(MessageActions.RetryPrompt(new List<CopilotMessage> { Assistant(failed: true) }, 0));
        Assert.Null(MessageActions.RetryPrompt(new List<CopilotMessage> { User("   "), Assistant(failed: true) }, 1));
        Assert.Null(MessageActions.RetryPrompt(rows, 1)); // healthy answer is not retryable
        Assert.Null(MessageActions.RetryPrompt(rows, -1));
        Assert.Null(MessageActions.RetryPrompt(rows, 99));
        Assert.Null(MessageActions.RetryPrompt(null, 0));
    }

    [Fact]
    public async Task ErrorFrame_SurfacesMessageIntoLastErrorAndClassifierActionBar()
    {
        var (store, api) = Make();
        api.Stream.Add(Frame("error", e => e.Message = "Agent 运行时不可用，请联系管理员（详见服务端日志）"));
        api.Stream.Add(Frame("done", e => e.FinishReason = "error"));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("x"));
        await WaitUntil(() => !store.IsStreaming);

        Assert.Equal("Agent 运行时不可用，请联系管理员（详见服务端日志）", store.LastError);
        Assert.Equal(ErrorCategory.Unknown, ErrorClassifier.Classify(store.LastError).Category);
        Assert.True(store.GetMessagesSnapshot().Single(m => m.Role == MessageRole.Assistant).Failed);

        // Once LastError is populated, the existing classifier action bar maps context overflow
        // and auth failures to their recovery actions instead of leaving a dead-end banner.
        Assert.Equal(ErrorCategory.ContextOverflow,
            ErrorClassifier.Classify("上下文已超出模型窗口，请先压缩上下文或新开会话").Category);
        Assert.Equal(ErrorCategory.Auth,
            ErrorClassifier.Classify("无法为当前用户签发工具访问凭证，请联系管理员").Category);
    }

    [Fact]
    public async Task ErrorFrame_EmptyMessage_DoesNotOverwriteLastError()
    {
        var (store, api) = Make();
        api.Stream.Add(Frame("error")); // old backend: no message field
        api.Stream.Add(Frame("done", e => e.FinishReason = "error"));
        await store.SelectSessionAsync("s-1");

        Assert.True(await store.SendAsync("x"));
        await WaitUntil(() => !store.IsStreaming);

        Assert.Null(store.LastError);
        Assert.True(store.GetMessagesSnapshot().Single(m => m.Role == MessageRole.Assistant).Failed);
    }

    [Fact]
    public async Task RetryFailedAsync_ResendsPromptingUserTextAsFreshTurn()
    {
        var (store, api) = Make();
        var finished = 0;
        store.Changed += e => { if (e == StoreEvent.StreamFinished) Interlocked.Increment(ref finished); };
        api.Stream.Add(Frame("error", e => e.Message = "模型网关限流，请稍后重试"));
        api.Stream.Add(Frame("done", e => e.FinishReason = "error"));
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("第一问"));
        await WaitPumpFinished(store, () => Volatile.Read(ref finished));

        var failed = store.GetMessagesSnapshot().Single(m => m.Role == MessageRole.Assistant);
        Assert.True(failed.Failed);
        var firstKey = api.LastIdempotencyKey;

        // Second attempt streams a normal answer.
        var before = Volatile.Read(ref finished);
        api.Stream.Clear();
        api.Stream.Add(Frame("delta", e => e.Content = "收到"));
        api.Stream.Add(Frame("done", e => { e.FinishReason = "ok"; e.MessageId = 7; }));
        Assert.True(await store.RetryFailedAsync(failed.Id));
        await WaitUntil(() => Volatile.Read(ref finished) > before && !store.IsStreaming);

        // Same prompting text, fresh idempotency key, new user+assistant pair appended.
        Assert.Equal("第一问", api.LastSentMessage);
        Assert.NotEqual(firstKey, api.LastIdempotencyKey);
        var msgs = store.GetMessagesSnapshot();
        Assert.Equal(2, msgs.Count(m => m.Role == MessageRole.User));
        Assert.Equal(2, msgs.Count(m => m.Role == MessageRole.Assistant));
        Assert.False(msgs[^1].Failed);
        Assert.Null(store.LastError); // SendAsync clears the previous banner

        // Retrying a healthy bubble (or unknown id) is rejected without sending.
        api.Stream.Clear();
        Assert.False(await store.RetryFailedAsync(msgs[^1].Id));
        Assert.False(await store.RetryFailedAsync("no-such-id"));
        Assert.False(await store.RetryFailedAsync(""));
    }

    [Fact]
    public async Task RetryFailedAsync_ReusesOutboundTextIncludingReferenceBlocks()
    {
        var (store, api) = Make();
        var finished = 0;
        store.Changed += e => { if (e == StoreEvent.StreamFinished) Interlocked.Increment(ref finished); };
        api.Stream.Add(Frame("error", e => e.Message = "连接超时"));
        api.Stream.Add(Frame("done", e => e.FinishReason = "error"));
        await store.SelectSessionAsync("s-1");

        const string wire = "请核对这份合同\n\n[已上传附件：合同.docx (attachment_id=att-9)]";
        Assert.True(await store.SendAsync(wire));
        await WaitPumpFinished(store, () => Volatile.Read(ref finished));
        var failed = store.GetMessagesSnapshot().Single(m => m.Role == MessageRole.Assistant);
        Assert.True(failed.Failed);
        var before = Volatile.Read(ref finished);
        api.Stream.Clear();
        api.Stream.Add(Frame("done", e => e.FinishReason = "ok"));
        Assert.True(await store.RetryFailedAsync(failed.Id));
        await WaitUntil(() => Volatile.Read(ref finished) > before && !store.IsStreaming);
        Assert.Equal(wire, api.LastSentMessage);
    }
}
