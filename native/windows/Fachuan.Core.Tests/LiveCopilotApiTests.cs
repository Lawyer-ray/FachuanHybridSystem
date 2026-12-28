using System.Text;
using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class LiveCopilotApiTests
{
    private static string Jwt(long exp) =>
        "header." + Convert.ToBase64String(Encoding.UTF8.GetBytes($"{{\"exp\":{exp}}}"))
            .TrimEnd('=').Replace('+', '-').Replace('/', '_') + ".sig";

    private static string FreshAccess() => Jwt(DateTimeOffset.UtcNow.ToUnixTimeSeconds() + 3600);

    private static (LiveCopilotApi Api, MemoryCredentialStore Store, AuthManager Auth, HttpClient Client) NewApi(
        FakeHttp handler, string access = "a1", string refresh = "r1", TimeSpan? idleTimeout = null)
    {
        var store = new MemoryCredentialStore();
        store.Save(new TokenPair { Access = access, Refresh = refresh });
        var client = new HttpClient(handler);
        var auth = new AuthManager("http://x/api/v1", store, client);
        var api = new LiveCopilotApi("http://x/api/v1", auth, client, idleTimeout);
        return (api, store, auth, client);
    }

    private static async Task<List<SseFrame>> Collect(IAsyncEnumerable<SseFrame> stream, CancellationToken ct = default)
    {
        var frames = new List<SseFrame>();
        await foreach (var frame in stream.WithCancellation(ct))
        {
            frames.Add(frame);
        }
        return frames;
    }

    [Fact]
    public async Task SendMessage_401RefreshesAndReplaysOnce()
    {
        var fresh = FreshAccess();
        var messageCalls = 0;
        var refreshCalls = 0;
        var authHeaders = new List<string?>();
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/messages")
            {
                messageCalls++;
                authHeaders.Add(req.Headers.Authorization?.ToString());
                if (messageCalls == 1) return FakeHttp.Json(401, "{}");
                return FakeHttp.Sse("data: {\"type\":\"delta\",\"content\":\"你好\"}\n\ndata: {\"type\":\"done\"}\n\n");
            }
            if (req.RequestUri!.AbsolutePath == "/api/v1/token/refresh")
            {
                refreshCalls++;
                return FakeHttp.Json(200, $"{{\"access\":\"{fresh}\",\"refresh\":\"r2\"}}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, store, _, client) = NewApi(http, access: FreshAccess(), refresh: "r1");
        using var apiScope = api;
        using var __ = client;

        var frames = await Collect(api.SendMessageAsync("s1", "问题", null, null));

        Assert.Equal(2, messageCalls);
        Assert.Equal(1, refreshCalls);
        Assert.Equal("Bearer " + FreshAccess(), authHeaders[0]);
        Assert.Equal("Bearer " + fresh, authHeaders[1]);
        Assert.Equal("r2", store.Load()!.Refresh);
        Assert.Equal(2, frames.Count);
        Assert.Equal("delta", frames[0].Event.EventType);
        Assert.Equal("你好", frames[0].Event.Content);
        Assert.Equal("done", frames[1].Event.EventType);
    }

    [Fact]
    public async Task SendMessage_Second401_ThrowsUnauthorized()
    {
        var fresh = FreshAccess();
        var messageCalls = 0;
        var refreshCalls = 0;
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/messages")
            {
                messageCalls++;
                return FakeHttp.Json(401, "{}");
            }
            if (req.RequestUri!.AbsolutePath == "/api/v1/token/refresh")
            {
                refreshCalls++;
                return FakeHttp.Json(200, $"{{\"access\":\"{fresh}\",\"refresh\":\"r2\"}}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;

        var ex = await Assert.ThrowsAsync<FachuanException>(() => Collect(api.SendMessageAsync("s1", "问题", null, null)));

        Assert.Equal(ErrorKind.Unauthorized, ex.Kind);
        Assert.Equal(2, messageCalls);
        Assert.Equal(1, refreshCalls);
    }

    [Fact]
    public async Task SendMessage_Non2xx_ThrowsHttpStatusWithoutRefresh()
    {
        var refreshCalls = 0;
        var messageCalls = 0;
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/messages")
            {
                messageCalls++;
                return FakeHttp.Json(503, "{\"detail\":\"down\"}");
            }
            if (req.RequestUri!.AbsolutePath == "/api/v1/token/refresh")
            {
                refreshCalls++;
                return FakeHttp.Json(200, "{}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;

        var ex = await Assert.ThrowsAsync<FachuanException>(() => Collect(api.SendMessageAsync("s1", "问题", null, null)));

        Assert.Equal(ErrorKind.Http, ex.Kind);
        Assert.Equal(503, ex.Status);
        Assert.Equal(1, messageCalls);
        Assert.Equal(0, refreshCalls);
    }

    [Fact]
    public async Task SendMessage_StreamsChineseAcrossChunksAndFlushesResidualFrameAtEof()
    {
        var payload = Encoding.UTF8.GetBytes(
            "id: 11\ndata: {\"type\":\"delta\",\"content\":\"中文测试\"}\n\n" +
            "id: 12\ndata: {\"type\":\"done\",\"finish_reason\":\"stop\"}");
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/messages")
            {
                var content = new StreamContent(new ChunkedStream(payload, chunkSize: 5, delay: TimeSpan.Zero));
                content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("text/event-stream");
                return new HttpResponseMessage(System.Net.HttpStatusCode.OK) { Content = content };
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;

        var frames = await Collect(api.SendMessageAsync("s1", "问题", null, null));

        Assert.Equal(2, frames.Count);
        Assert.Equal(11, frames[0].Id);
        Assert.Equal("delta", frames[0].Event.EventType);
        Assert.Equal("中文测试", frames[0].Event.Content);
        Assert.Equal(12, frames[1].Id);
        Assert.Equal("done", frames[1].Event.EventType);
        Assert.Equal("stop", frames[1].Event.FinishReason);
    }

    [Fact]
    public async Task SendMessage_CancellationPropagates()
    {
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/messages")
            {
                var content = new StreamContent(new BlockingStream());
                content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("text/event-stream");
                return new HttpResponseMessage(System.Net.HttpStatusCode.OK) { Content = content };
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;
        using var cts = new CancellationTokenSource(TimeSpan.FromMilliseconds(80));

        await Assert.ThrowsAnyAsync<OperationCanceledException>(
            () => Collect(api.SendMessageAsync("s1", "问题", null, null), cts.Token));
    }

    [Fact]
    public async Task SendMessage_SerializesMessageAgentsAndIdempotencyKey()
    {
        string? body = null;
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/messages")
            {
                body = req.Content!.ReadAsStringAsync().GetAwaiter().GetResult();
                return FakeHttp.Sse("data: {\"type\":\"done\"}\n\n");
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;
        var agents = new List<AgentSpec> { new() { Kind = "pi", Model = "kimi-2.6", ThinkingLevel = "high" } };

        await Collect(api.SendMessageAsync("s1", "问题", agents, "idem-1"));

        Assert.NotNull(body);
        using var doc = JsonDocument.Parse(body!);
        Assert.Equal("问题", doc.RootElement.GetProperty("message").GetString());
        Assert.Equal("idem-1", doc.RootElement.GetProperty("idempotency_key").GetString());
        var sent = doc.RootElement.GetProperty("agents")[0];
        Assert.Equal("pi", sent.GetProperty("kind").GetString());
        Assert.Equal("kimi-2.6", sent.GetProperty("model").GetString());
        Assert.Equal("high", sent.GetProperty("thinking_level").GetString());
    }

    [Fact]
    public async Task Regenerate_SerializesBodyAndParsesStream()
    {
        string? body = null;
        var path = "";
        var http = new FakeHttp((req, _) =>
        {
            path = req.RequestUri!.AbsolutePath;
            if (path == "/api/v1/agent/sessions/s1/regenerate")
            {
                body = req.Content!.ReadAsStringAsync().GetAwaiter().GetResult();
                return FakeHttp.Sse("data: {\"type\":\"delta\",\"content\":\"重写\"}\n\ndata: {\"type\":\"done\"}\n\n");
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;

        var frames = await Collect(api.RegenerateAsync("s1", 42, "replace", "pi"));

        Assert.Equal("/api/v1/agent/sessions/s1/regenerate", path);
        using var doc = JsonDocument.Parse(body!);
        Assert.Equal(42, doc.RootElement.GetProperty("from_message_id").GetInt64());
        Assert.Equal("replace", doc.RootElement.GetProperty("mode").GetString());
        Assert.Equal("pi", doc.RootElement.GetProperty("agents")[0].GetString());
        Assert.Equal(2, frames.Count);
        Assert.Equal("重写", frames[0].Event.Content);
    }

    [Fact]
    public async Task Regenerate_OmitsAgentsWhenNull_AndHandles401Replay()
    {
        string? body = null;
        var calls = 0;
        var fresh = FreshAccess();
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/regenerate")
            {
                calls++;
                body = req.Content!.ReadAsStringAsync().GetAwaiter().GetResult();
                if (calls == 1) return FakeHttp.Json(401, "{}");
                return FakeHttp.Sse("data: {\"type\":\"done\"}\n\n");
            }
            if (req.RequestUri!.AbsolutePath == "/api/v1/token/refresh")
            {
                return FakeHttp.Json(200, $"{{\"access\":\"{fresh}\",\"refresh\":\"r2\"}}");
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;

        var frames = await Collect(api.RegenerateAsync("s1", 7, "continue", null));

        Assert.Equal(2, calls);
        Assert.Single(frames);
        using var doc = JsonDocument.Parse(body!);
        Assert.False(doc.RootElement.TryGetProperty("agents", out _));
        Assert.Equal("continue", doc.RootElement.GetProperty("mode").GetString());
    }

    [Fact]
    public async Task SteerAndCompact_PostExpectedShape()
    {
        var requests = new List<(string Path, string? Body)>();
        var http = new FakeHttp((req, _) =>
        {
            var path = req.RequestUri!.AbsolutePath;
            var body = req.Content?.ReadAsStringAsync().GetAwaiter().GetResult();
            requests.Add((path, body));
            if (path == "/api/v1/agent/sessions/s1/steer")
                return FakeHttp.Json(200, "{\"success\":true,\"disposition\":\"queued\"}");
            if (path == "/api/v1/agent/sessions/s1/compact")
                return FakeHttp.Json(200, "{\"compacted\":true,\"context_used_tokens\":10,\"context_total_tokens\":100}");
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;

        var steer = await api.SteerAsync("s1", "改一下");
        var compact = await api.CompactAsync("s1");

        Assert.True(steer.Success);
        Assert.Equal("queued", steer.Disposition);
        Assert.True(compact.Compacted);
        Assert.Equal(10, compact.ContextUsedTokens);
        Assert.Equal(100, compact.ContextTotalTokens);
        Assert.Equal(2, requests.Count);
        using var doc = JsonDocument.Parse(requests[0].Body!);
        Assert.Equal("改一下", doc.RootElement.GetProperty("message").GetString());
        Assert.Equal("POST", http.Requests[1].Method);
    }

    [Fact]
    public async Task ScopeOptions_FetchesBothEndpointsInParallelWithExpectedParams()
    {
        var arrived = 0;
        var bothArrived = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var release = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        var queries = new Dictionary<string, string>();
        var http = new FakeHttp(async (req, _) =>
        {
            var path = req.RequestUri!.AbsolutePath;
            lock (queries) queries[path] = req.RequestUri.Query;
            if (Interlocked.Increment(ref arrived) == 2) bothArrived.TrySetResult();
            await release.Task.WaitAsync(TimeSpan.FromSeconds(5));
            if (path == "/api/v1/contracts/contracts")
            {
                return FakeHttp.Json(200, "{\"items\":[{\"id\":1,\"name\":\"示例合同\",\"status\":\"active\"}]}");
            }
            if (path == "/api/v1/cases/cases")
            {
                return FakeHttp.Json(200, "[{\"id\":2,\"name\":\"示例案件\",\"status\":\"open\",\"contract_id\":1}]");
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;

        var fetch = api.FetchScopeOptionsAsync();
        var first = await Task.WhenAny(bothArrived.Task, Task.Delay(TimeSpan.FromSeconds(2)));
        release.TrySetResult();
        var options = await fetch;

        Assert.Same(bothArrived.Task, first);
        Assert.Equal(2, options.Count);
        Assert.Equal("contract:1", options[0].Id);
        Assert.Equal("contract", options[0].Kind);
        Assert.Equal("示例合同", options[0].Name);
        Assert.Equal(1, options[0].ContractId);
        Assert.Equal("case:2", options[1].Id);
        Assert.Equal("case", options[1].Kind);
        Assert.Equal("示例案件", options[1].Name);
        Assert.Equal(1, options[1].ContractId);
        Assert.Contains("/api/v1/contracts/contracts", queries.Keys);
        Assert.Contains("/api/v1/cases/cases", queries.Keys);
        Assert.Contains("page_size=200", queries["/api/v1/contracts/contracts"]);
        Assert.Contains("slim=true", queries["/api/v1/contracts/contracts"]);
        Assert.Contains("include_facets=false", queries["/api/v1/contracts/contracts"]);
        Assert.Contains("slim=true", queries["/api/v1/cases/cases"]);
        Assert.Contains("limit=200", queries["/api/v1/cases/cases"]);
    }

    [Fact]
    public async Task ScopeOptions_OneEndpointFailureDoesNotBlockTheOther()
    {
        var http = new FakeHttp((req, _) =>
        {
            var path = req.RequestUri!.AbsolutePath;
            if (path == "/api/v1/contracts/contracts") return FakeHttp.Json(500, "{}");
            if (path == "/api/v1/cases/cases") return FakeHttp.Json(200, "[{\"id\":2,\"name\":\"示例案件\"}]");
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;

        var options = await api.FetchScopeOptionsAsync();

        Assert.Single(options);
        Assert.Equal("case:2", options[0].Id);
    }

    [Fact]
    public async Task ScopeOptions_SkipsMissingIdsAndMalformedItems()
    {
        var http = new FakeHttp((req, _) =>
        {
            var path = req.RequestUri!.AbsolutePath;
            if (path == "/api/v1/contracts/contracts")
            {
                return FakeHttp.Json(200, "{\"items\":[{\"name\":\"无编号\"},{\"id\":3,\"name\":\"示例合同二\",\"status\":null}]}");
            }
            if (path == "/api/v1/cases/cases")
            {
                return FakeHttp.Json(200, "[{\"name\":\"无编号案件\"},{\"id\":4,\"name\":\"示例案件二\",\"contract_id\":3}]");
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var __ = client;

        var options = await api.FetchScopeOptionsAsync();

        Assert.Equal(2, options.Count);
        Assert.Equal("contract:3", options[0].Id);
        Assert.Equal("示例合同二", options[0].Name);
        Assert.Equal("case:4", options[1].Id);
        Assert.Equal("示例案件二", options[1].Name);
        Assert.Equal(3, options[1].ContractId);
    }

    [Fact]
    public void DefaultIdleTimeout_IsTwoMinutes()
    {
        var http = new FakeHttp((_, _) => FakeHttp.Json(404, "{}"));
        var (api, _, _, client) = NewApi(http, access: FreshAccess());
        using var apiScope = api;
        using var clientScope = client;
        Assert.Equal(TimeSpan.FromSeconds(120), LiveCopilotApi.DefaultIdleTimeout);
        Assert.Equal(LiveCopilotApi.DefaultIdleTimeout, api.IdleTimeout);
    }

    [Fact]
    public async Task SendMessage_StalledBody_TimesOutAsFachuanNetworkTimeout()
    {
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/messages")
            {
                var content = new StreamContent(new BlockingStream());
                content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("text/event-stream");
                return new HttpResponseMessage(System.Net.HttpStatusCode.OK) { Content = content };
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess(), idleTimeout: TimeSpan.FromMilliseconds(100));
        using var apiScope = api;
        using var clientScope = client;
        var sw = System.Diagnostics.Stopwatch.StartNew();

        var ex = await Assert.ThrowsAsync<FachuanException>(() => Collect(api.SendMessageAsync("s1", "问题", null, null)));

        sw.Stop();
        Assert.Equal(ErrorKind.Network, ex.Kind);
        Assert.Equal("网络错误", ex.Message);
        Assert.Equal(LiveCopilotApi.IdleTimeoutDetail, ex.Body);
        Assert.True(sw.Elapsed < TimeSpan.FromSeconds(3), $"timed out too late: {sw.Elapsed}");
    }

    [Fact]
    public async Task Regenerate_StalledBody_TimesOutAsFachuanNetworkTimeout()
    {
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/regenerate")
            {
                var content = new StreamContent(new BlockingStream());
                content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("text/event-stream");
                return new HttpResponseMessage(System.Net.HttpStatusCode.OK) { Content = content };
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess(), idleTimeout: TimeSpan.FromMilliseconds(100));
        using var apiScope = api;
        using var clientScope = client;

        var ex = await Assert.ThrowsAsync<FachuanException>(() => Collect(api.RegenerateAsync("s1", 1, "replace", null)));

        Assert.Equal(ErrorKind.Network, ex.Kind);
        Assert.Equal("网络错误", ex.Message);
        Assert.Equal(LiveCopilotApi.IdleTimeoutDetail, ex.Body);
    }

    [Fact]
    public async Task SendMessage_IdleTimeoutResetsOnEachChunk()
    {
        var chunks = new[]
        {
            "data: {\"type\":\"delta\",\"content\":\"一\"}\n\n",
            "data: {\"type\":\"delta\",\"content\":\"二\"}\n\n",
            "data: {\"type\":\"delta\",\"content\":\"三\"}\n\n",
            "data: {\"type\":\"done\"}\n\n",
        };
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/messages")
            {
                // Total duration ~4×80ms = 320ms > 200ms idle timeout, but no single gap exceeds it.
                var content = new StreamContent(new TimedChunkStream(chunks.Select(Encoding.UTF8.GetBytes).ToArray(), TimeSpan.FromMilliseconds(80)));
                content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("text/event-stream");
                return new HttpResponseMessage(System.Net.HttpStatusCode.OK) { Content = content };
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess(), idleTimeout: TimeSpan.FromMilliseconds(250));
        using var apiScope = api;
        using var clientScope = client;

        var frames = await Collect(api.SendMessageAsync("s1", "问题", null, null));

        Assert.Equal(4, frames.Count);
        Assert.Equal("一二三", string.Concat(frames.Take(3).Select(f => f.Event.Content)));
        Assert.Equal("done", frames[3].Event.EventType);
    }

    [Fact]
    public async Task SendMessage_CallerCancellationRemainsOperationCanceledNotTimeout()
    {
        var http = new FakeHttp((req, _) =>
        {
            if (req.RequestUri!.AbsolutePath == "/api/v1/agent/sessions/s1/messages")
            {
                var content = new StreamContent(new BlockingStream());
                content.Headers.ContentType = new System.Net.Http.Headers.MediaTypeHeaderValue("text/event-stream");
                return new HttpResponseMessage(System.Net.HttpStatusCode.OK) { Content = content };
            }
            return FakeHttp.Json(404, "{}");
        });
        var (api, _, _, client) = NewApi(http, access: FreshAccess(), idleTimeout: TimeSpan.FromSeconds(30));
        using var apiScope = api;
        using var clientScope = client;
        using var cts = new CancellationTokenSource(TimeSpan.FromMilliseconds(80));

        await Assert.ThrowsAnyAsync<OperationCanceledException>(
            () => Collect(api.SendMessageAsync("s1", "问题", null, null), cts.Token));
    }

    /// <summary>Returns the payload in fixed-size chunks so UTF-8 sequences straddle reads.</summary>
    private sealed class ChunkedStream : Stream
    {
        private readonly byte[] _data;
        private readonly int _chunkSize;
        private readonly TimeSpan _delay;
        private int _pos;

        public ChunkedStream(byte[] data, int chunkSize, TimeSpan delay)
        {
            _data = data;
            _chunkSize = chunkSize;
            _delay = delay;
        }

        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => _data.Length;
        public override long Position { get => _pos; set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override int Read(byte[] buffer, int offset, int count)
        {
            var n = Math.Min(Math.Min(count, _chunkSize), _data.Length - _pos);
            if (n <= 0) return 0;
            Buffer.BlockCopy(_data, _pos, buffer, offset, n);
            _pos += n;
            return n;
        }

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            if (_delay > TimeSpan.Zero) await Task.Delay(_delay, cancellationToken);
            cancellationToken.ThrowIfCancellationRequested();
            var n = Math.Min(Math.Min(buffer.Length, _chunkSize), _data.Length - _pos);
            if (n <= 0) return 0;
            _data.AsMemory(_pos, n).CopyTo(buffer);
            _pos += n;
            return n;
        }
    }

    /// <summary>Emits one payload per read with a fixed delay before each chunk.</summary>
    private sealed class TimedChunkStream : Stream
    {
        private readonly byte[][] _chunks;
        private readonly TimeSpan _delay;
        private int _index;

        public TimedChunkStream(byte[][] chunks, TimeSpan delay)
        {
            _chunks = chunks;
            _delay = delay;
        }

        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => _chunks.Sum(c => (long)c.Length);
        public override long Position { get => 0; set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            if (_index >= _chunks.Length) return 0;
            await Task.Delay(_delay, cancellationToken);
            var chunk = _chunks[_index++];
            chunk.CopyTo(buffer);
            return chunk.Length;
        }
    }

    /// <summary>A response body that never produces data until the read token is cancelled.</summary>
    private sealed class BlockingStream : Stream
    {
        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => 0; set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();

        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken cancellationToken = default)
        {
            await Task.Delay(Timeout.Infinite, cancellationToken);
            return 0;
        }
    }
}
