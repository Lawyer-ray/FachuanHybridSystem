using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class CrlfStoreTests
{
    private static (CopilotStore Store, FakeCopilotApi Api) Make()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "会话一" });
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

    [Fact]
    public async Task Repro_F4_SendAsync_NormalizesCrlfAndBareCrBeforeWire()
    {
        var (store, api) = Make();
        api.Stream.Add(new SseFrame { Event = new AgentStreamEvent { EventType = "done" } });
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("第一行\r\n第二行\r第三行"));
        await WaitUntil(() => !store.IsStreaming && api.LastSentMessage != null);
        Assert.Equal("第一行\n第二行\n第三行", api.LastSentMessage);
        var user = store.Messages.First(m => m.Role == MessageRole.User);
        Assert.Equal("第一行\n第二行\n第三行", user.Content);
        store.Dispose();
    }

    [Fact]
    public async Task Repro_F4_SendAsync_WithAttachment_RoundTripsCrlfBody()
    {
        var (store, api) = Make();
        api.Stream.Add(new SseFrame { Event = new AgentStreamEvent { EventType = "done" } });
        await store.SelectSessionAsync("s-1");
        await store.UploadAttachmentAsync("a.txt", "text/plain", new byte[] { 1 });
        Assert.True(await store.SendAsync("第一行\r第二行"));
        await WaitUntil(() => !store.IsStreaming && api.LastSentMessage != null);
        Assert.Equal("第一行\n第二行\n\n[已上传附件：a.txt (attachment_id=att-1)]", api.LastSentMessage);
        var user = store.Messages.First(m => m.Role == MessageRole.User);
        Assert.Equal("第一行\n第二行", user.Content);
        Assert.Equal(new[] { "a.txt" }, user.AttachmentNames);
        store.Dispose();
    }

    [Fact]
    public async Task Repro_F4_SteerAsync_NormalizesCrlf()
    {
        var (store, api) = Make();
        await store.SelectSessionAsync("s-1");
        var (ok, _) = await store.SteerAsync("插话\r\n第二行");
        Assert.True(ok);
        Assert.Equal("插话\n第二行", Assert.Single(api.SteerCalls));
        store.Dispose();
    }
}
