using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class BestPracticesCoreTests
{
    [Theory]
    [InlineData("http://127.0.0.1:8002/api/v1", true)]
    [InlineData("http://localhost:5090/", true)]
    [InlineData("http://192.168.100.109:8002/api/v1", true)]
    [InlineData("http://10.0.0.5:8002/api/v1", true)]
    [InlineData("http://172.16.1.2:8002/api/v1", true)]
    [InlineData("http://server.local/api/v1", true)]
    [InlineData("https://app.xlaw.top/api/v1", false)]
    [InlineData("https://172.32.0.1/api/v1", false)]
    public void SmartProxyBypassesLoopbackAndPrivateNetworksOnly(string url, bool expectedBypass)
    {
        Assert.Equal(expectedBypass, FachuanHttp.ShouldBypassProxy(new Uri(url)));
    }

    [Fact]
    public void DraftStoragePersistsAndClearsPerSession()
    {
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-drafts-{Guid.NewGuid():N}.json");
        try
        {
            var storage1 = new DraftStorage(path);
            storage1.Set("s-1", "草稿一");
            storage1.Set(null, "新会话草稿");
            Assert.Equal("草稿一", storage1.Get("s-1"));
            Assert.Equal("新会话草稿", storage1.Get(null));

            // Reload from disk in a fresh instance
            var storage2 = new DraftStorage(path);
            Assert.Equal("草稿一", storage2.Get("s-1"));
            Assert.Equal("新会话草稿", storage2.Get(null));

            storage2.Clear("s-1");
            var storage3 = new DraftStorage(path);
            Assert.Equal("", storage3.Get("s-1"));
            Assert.Equal("新会话草稿", storage3.Get(null));
        }
        finally
        {
            if (File.Exists(path)) File.Delete(path);
        }
    }

    [Fact]
    public void DraftStorage_CorruptJsonStartsEmpty_EvictsOverCap_AndClearsWhitespace()
    {
        var path = Path.Combine(Path.GetTempPath(), $"fachuan-drafts-{Guid.NewGuid():N}.json");
        try
        {
            File.WriteAllText(path, "{not valid json");
            var corrupt = new DraftStorage(path);
            Assert.Equal("", corrupt.Get("s-1"));
            // Writing after a corrupt load rewrites a valid file.
            corrupt.Set("s-1", "恢复");
            Assert.Equal("恢复", new DraftStorage(path).Get("s-1"));

            var storage = new DraftStorage(path);
            for (var i = 0; i < 101; i++) storage.Set($"s-{i}", $"d{i}");
            Assert.Equal("d100", storage.Get("s-100"));
            // MaxEntries=100: the oldest entry (the "恢复" seeded before the loop) is evicted.
            Assert.Equal("", storage.Get("s-1"));
            // Whitespace clears the entry.
            storage.Set("s-100", "   ");
            Assert.Equal("", storage.Get("s-100"));
            Assert.Equal("", new DraftStorage(path).Get("s-100"));
        }
        finally
        {
            if (File.Exists(path)) File.Delete(path);
        }
    }

    [Fact]
    public void InlineMarkdownPreservesSnakeCaseAndCitationsInsideBold()
    {
        var spans = MarkdownInline.Parse("调用 foo_bar_baz 和 **重点见[K2]** 以及 _斜体_ 词", new HashSet<int> { 2 });
        Assert.Contains(spans, s => s.Text.Contains("foo_bar_baz") && s.Style == InlineStyle.Normal);
        Assert.Contains(spans, s => s is { Style: InlineStyle.Citation, CiteNo: 2 });
        Assert.Contains(spans, s => s is { Text: "斜体", Style: InlineStyle.Italic });
    }

    [Fact]
    public void MarkdownParserSupportsNestedListsAndTaskCheckboxes()
    {
        var md = "- [x] 已核查\n  - [ ] 待补材料\n- 普通项";
        var blocks = MarkdownParser.Parse(md);
        var bullet = Assert.IsType<MarkdownBlock.Bullet>(Assert.Single(blocks));
        Assert.NotNull(bullet.RichItems);
        Assert.Equal(3, bullet.RichItems!.Count);
        Assert.Equal(true, bullet.RichItems[0].Checked);
        Assert.Equal(0, bullet.RichItems[0].Indent);
        Assert.Equal(false, bullet.RichItems[1].Checked);
        Assert.Equal(1, bullet.RichItems[1].Indent);
        Assert.Null(bullet.RichItems[2].Checked);
    }

    [Fact]
    public void MarkdownBlockCacheIdentifiesStablePrefixDuringStreaming()
    {
        var cache = new MarkdownBlockCache();
        var prev = cache.Parse("# 标题\n\n第一段完整。\n\n第二段正", streaming: true);
        var next = cache.Parse("# 标题\n\n第一段完整。\n\n第二段正在生成中", streaming: true);
        Assert.Equal(3, prev.Count);
        Assert.Equal(3, next.Count);
        // Heading + Paragraph 1 are identical; only Paragraph 2 changed.
        Assert.Equal(2, MarkdownBlockCache.StablePrefixCount(prev, next));
    }

    [Theory]
    [InlineData("python", "def foo(x):\n    # note\n    return \"hi\" + str(123)")]
    [InlineData("csharp", "public sealed class A { // c\n    int n = 42; string s = \"ok\"; }")]
    [InlineData("json", "{\"key\": \"value\", \"count\": 3, \"ok\": true}")]
    [InlineData("sql", "SELECT id FROM cases WHERE status = 'open' -- active")]
    public void CodeHighlighterRoundTripsLosslesslyWithTokenKinds(string lang, string source)
    {
        var tokens = CodeHighlighter.Tokenize(source, lang);
        Assert.Equal(source, string.Concat(tokens.Select(t => t.Text)));
        Assert.Contains(tokens, t => t.Kind == CodeTokenKind.Keyword || t.Kind == CodeTokenKind.TypeName);
        Assert.Contains(tokens, t => t.Kind == CodeTokenKind.String);
    }

    [Fact]
    public async Task StoreRaisesBackendsEventWithoutRebuildingSessionsAndRendersToolsLive()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "测试" });
        api.Backends.Add(new BackendOption
        {
            Kind = "pi",
            Label = "Pi",
            Available = true,
            Models = new List<string> { "m1", "m2" },
            DefaultModel = "m1",
        });
        api.Stream.Add(new SseFrame
        {
            Event = new AgentStreamEvent
            {
                EventType = "tool_call",
                ToolCallId = "tc-1",
                Name = "read_case",
            },
        });
        api.Stream.Add(new SseFrame
        {
            Event = new AgentStreamEvent
            {
                EventType = "tool_result",
                ToolCallId = "tc-1",
                Result = "ok",
            },
        });
        api.Stream.Add(new SseFrame
        {
            Event = new AgentStreamEvent { EventType = "done", MessageId = 10 },
        });

        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(), new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var draftPath = Path.Combine(Path.GetTempPath(), $"fachuan-store-draft-{Guid.NewGuid():N}.json");
        using var store = new CopilotStore(api, auth, new DraftStorage(draftPath));

        var events = new List<StoreEvent>();
        store.Changed += e => events.Add(e);

        await store.LoadBackendsAsync();
        events.Clear();
        store.SelectModel("m2");
        Assert.Contains(StoreEvent.Backends, events);
        Assert.DoesNotContain(StoreEvent.Sessions, events);

        await store.SelectSessionAsync("s-1");
        events.Clear();
        await store.SendAsync("查一下");

        var deadline = DateTime.UtcNow.AddSeconds(3);
        while (DateTime.UtcNow < deadline && (store.IsStreaming || !store.GetMessagesSnapshot().Any(m => m.Role == MessageRole.Tool)))
        {
            await Task.Delay(10);
        }
        // Send commit + done each raise Messages; tool_call/tool_result coalesce into the 33ms
        // tick (w29 M3) so a pure tool burst yields 2 Messages events instead of one per event.
        Assert.True(events.Count(e => e == StoreEvent.Messages) >= 2);
        Assert.Contains(store.GetMessagesSnapshot(), m => m.Role == MessageRole.Tool && m.ToolName == "read_case");
        if (File.Exists(draftPath)) File.Delete(draftPath);
    }

    [Fact]
    public async Task StoreAttachesUploadedFilesToOutboundMessageAndPreservesHistoryCreatedAt()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "合同" });
        api.History.Add(new AgentHistoryMessage
        {
            MessageId = 1,
            Role = "user",
            Content = "历史问题",
            CreatedAt = "2026-12-20T09:15:00+08:00",
        });
        api.Stream.Add(new SseFrame { Event = new AgentStreamEvent { EventType = "done", MessageId = 2 } });

        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(), new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        using var store = new CopilotStore(api, auth, new DraftStorage(Path.Combine(Path.GetTempPath(), $"fachuan-att-{Guid.NewGuid():N}.json")));

        await store.SelectSessionAsync("s-1");
        var hist = store.GetMessagesSnapshot();
        Assert.Single(hist);
        Assert.NotNull(hist[0].CreatedAt);
        Assert.Equal(2026, hist[0].CreatedAt!.Value.Year);

        var uploaded = await store.UploadAttachmentAsync("起诉状.pdf", "application/pdf", new byte[] { 1, 2, 3 });
        Assert.NotNull(uploaded);
        Assert.Single(store.GetAttachmentsSnapshot());

        await store.SendAsync("请审查");
        var deadline = DateTime.UtcNow.AddSeconds(3);
        while (DateTime.UtcNow < deadline && store.IsStreaming) await Task.Delay(10);

        Assert.Empty(store.GetAttachmentsSnapshot());
        Assert.Contains("[已上传附件：起诉状.pdf (attachment_id=", api.LastSentMessage);
    }

    [Fact]
    public async Task StopAsyncIgnores409AndReportsOtherHttpErrors()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(), new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        using var store = new CopilotStore(api, auth, new DraftStorage(Path.Combine(Path.GetTempPath(), $"fachuan-stop-{Guid.NewGuid():N}.json")));
        await store.SelectSessionAsync("s-1");

        api.AbortError = FachuanException.Http(409);
        await store.StopAsync();
        Assert.Null(store.LastError);

        api.AbortError = FachuanException.Http(500);
        await store.StopAsync();
        Assert.NotNull(store.LastError);
        Assert.Contains("500", store.LastError);
    }
}
