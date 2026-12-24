using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class BackendSelectionTests
{
    private static (CopilotStore Store, FakeCopilotApi Api) Make()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        return (new CopilotStore(api, auth), api);
    }

    private static BackendOption Backend(string kind, params string[] models) => new()
    {
        Kind = kind,
        Label = kind.ToUpperInvariant(),
        Available = true,
        Models = models.ToList(),
        DefaultModel = models.FirstOrDefault(),
        ThinkingLevels = new List<string> { "off", "low", "high", "xhigh", "max" },
    };

    [Fact]
    public async Task LoadBackends_SeedsDefaultBackendAndModel()
    {
        var (store, api) = Make();
        api.Backends.Clear(); api.Backends.Add(Backend("pi", "kimi-2.6", "glm53"));
        await store.LoadBackendsAsync();
        Assert.Equal("pi", store.SelectedBackend);
        Assert.Equal("kimi-2.6", store.SelectedModel);
    }

    [Fact]
    public async Task SelectBackend_ResetsModelToThatBackendsDefault()
    {
        var (store, api) = Make();
        api.Backends.Clear(); api.Backends.AddRange(new[] { Backend("pi", "kimi-2.6", "glm53"), Backend("dsh", "m2") });
        await store.LoadBackendsAsync();
        store.SelectModel("glm53");
        store.SelectBackend("dsh");
        Assert.Equal("dsh", store.SelectedBackend);
        Assert.Equal("m2", store.SelectedModel);
    }

    [Fact]
    public async Task SelectBackend_DropsUnsupportedThinkingLevel()
    {
        var (store, api) = Make();
        var a = Backend("pi");
        var b = Backend("dsh");
        b.ThinkingLevels = new List<string> { "off", "high" };
        api.Backends.Clear(); api.Backends.AddRange(new[] { a, b });
        await store.LoadBackendsAsync();
        store.SelectThinkingLevel("max");
        store.SelectBackend("dsh");
        Assert.Equal("", store.SelectedThinkingLevel);
    }

    [Fact]
    public async Task SelectThinkingLevel_IgnoresUnsupportedLevel()
    {
        var (store, api) = Make();
        api.Backends.Clear(); api.Backends.Add(Backend("pi"));
        await store.LoadBackendsAsync();
        store.SelectThinkingLevel("medium"); // not in pi's whitelist
        Assert.Equal("", store.SelectedThinkingLevel);
        store.SelectThinkingLevel("high");
        Assert.Equal("high", store.SelectedThinkingLevel);
    }

    [Fact]
    public async Task BuildAgentSpecs_IncludesKindModelAndThinking()
    {
        var (store, api) = Make();
        api.Backends.Clear(); api.Backends.Add(Backend("pi", "kimi-2.6", "glm53"));
        await store.LoadBackendsAsync();
        store.SelectModel("glm53");
        store.SelectThinkingLevel("xhigh");
        var specs = store.BuildAgentSpecs();
        Assert.NotNull(specs);
        Assert.Single(specs!);
        Assert.Equal("pi", specs[0].Kind);
        Assert.Equal("glm53", specs[0].Model);
        Assert.Equal("xhigh", specs[0].ThinkingLevel);
    }

    [Fact]
    public void BuildAgentSpecs_NullWhenNoBackend()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var store = new CopilotStore(api, auth);
        Assert.Null(store.BuildAgentSpecs());
    }

    [Fact]
    public async Task ApplySavedPreferences_RestoresKnownBackendModelAndThinking()
    {
        var (store, api) = Make();
        api.Backends.Clear(); api.Backends.AddRange(new[] { Backend("pi", "kimi-2.6", "glm53"), Backend("dsh", "m2") });
        await store.LoadBackendsAsync();
        store.ApplySavedPreferences("dsh", "m2", "high");
        Assert.Equal("dsh", store.SelectedBackend);
        Assert.Equal("m2", store.SelectedModel);
        Assert.Equal("high", store.SelectedThinkingLevel);
    }

    [Fact]
    public async Task ApplySavedPreferences_UnknownValuesFallBackToDefaults()
    {
        var (store, api) = Make();
        api.Backends.Clear(); api.Backends.Add(Backend("pi", "kimi-2.6", "glm53"));
        await store.LoadBackendsAsync();
        store.ApplySavedPreferences("removed-gateway", "gone-model", "xhigh");
        // Unknown backend keeps the seeded default untouched.
        Assert.Equal("pi", store.SelectedBackend);
        Assert.Equal("kimi-2.6", store.SelectedModel);
        Assert.Equal("", store.SelectedThinkingLevel);
    }

    [Fact]
    public async Task ApplySavedPreferences_DropsUnknownModelAndThinkingOnKnownBackend()
    {
        var (store, api) = Make();
        api.Backends.Clear(); api.Backends.Add(Backend("pi", "kimi-2.6", "glm53"));
        await store.LoadBackendsAsync();
        store.ApplySavedPreferences("pi", "not-served", "turbo");
        Assert.Equal("pi", store.SelectedBackend);
        Assert.Equal("kimi-2.6", store.SelectedModel);
        Assert.Equal("", store.SelectedThinkingLevel);
        // An empty model string means backend default, not an error.
        store.ApplySavedPreferences("pi", "", "max");
        Assert.Equal("kimi-2.6", store.SelectedModel);
        Assert.Equal("max", store.SelectedThinkingLevel);
    }

    [Fact]
    public async Task SendAsync_TransmitsSelectedModelAndThinking()
    {
        var api = new FakeCopilotApi();
        api.Sessions.Add(new AgentSession { SessionId = "s-1", Title = "t" });
        api.Stream.Add(new SseFrame { Event = new AgentStreamEvent { EventType = "done" } });
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var store = new CopilotStore(api, auth);
        await store.LoadBackendsAsync();
        store.SelectModel("glm53");
        store.SelectThinkingLevel("high");
        await store.SelectSessionAsync("s-1");
        Assert.True(await store.SendAsync("hi", store.BuildAgentSpecs()));
        var deadline = DateTime.UtcNow.AddSeconds(3);
        while (api.LastAgents == null && DateTime.UtcNow < deadline) await Task.Delay(10);
        Assert.NotNull(api.LastAgents);
        Assert.Equal("pi", api.LastAgents![0].Kind);
        Assert.Equal("glm53", api.LastAgents[0].Model);
        Assert.Equal("high", api.LastAgents[0].ThinkingLevel);
    }
}
