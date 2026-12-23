using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class CoreRaceReproTests
{
    private static (CopilotStore Store, FakeCopilotApi Api) Make()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        // Capture no SynchronizationContext so Raise() invokes Changed handlers inline on the
        // calling thread (lets the repro pause Select between its lock reset and _historyRequest++).
        var prev = SynchronizationContext.Current;
        SynchronizationContext.SetSynchronizationContext(null);
        try { return (new CopilotStore(api, auth), api); }
        finally { SynchronizationContext.SetSynchronizationContext(prev); }
    }

    private static List<AgentHistoryMessage> Rows(int count, string prefix, int startId = 1)
    {
        var rows = new List<AgentHistoryMessage>();
        for (var i = 0; i < count; i++)
        {
            rows.Add(new AgentHistoryMessage { MessageId = startId + i, Role = "user", Content = prefix + (startId + i) });
        }
        return rows;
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
    /// Repro 1 (SelectSessionAsync history fencing): a blocking Changed handler pauses Select(s-1)
    /// between its state reset and Interlocked.Increment(_historyRequest). Select(s-2) then takes
    /// request#1, s-1 takes request#2 and commits its history onto the active session s-2; s-2's
    /// own response is dropped as stale → permanent cross-session transcript mix.
    /// </summary>
    [Fact]
    public async Task Repro_SelectStaleHistory_CrossSessionMix()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.HistoryBySession["s-1"] = new List<AgentHistoryMessage> { new() { MessageId = 11, Role = "user", Content = "S1-OLD" } };
        api.HistoryBySession["s-2"] = new List<AgentHistoryMessage> { new() { MessageId = 21, Role = "user", Content = "S2-NEW" } };

        var entered = new ManualResetEventSlim(false);
        var release = new ManualResetEventSlim(false);
        var blockNext = 0;
        store.Changed += evt =>
        {
            if (evt != StoreEvent.Messages) return;
            if (Interlocked.CompareExchange(ref blockNext, 1, 0) != 0) return;
            entered.Set();
            release.Wait(3000);
        };

        blockNext = 0; // block the first Messages raise (from Select(s-1), after its lock reset)
        var t1 = Task.Run(() => store.SelectSessionAsync("s-1"));
        Assert.True(entered.Wait(3000), "Select(s-1) should have blocked inside Raise(Messages)");

        var gate2 = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-2"] = gate2;
        var t2 = store.SelectSessionAsync("s-2"); // runs lock reset + request=1 then waits gate2
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Contains("s-2"); });

        release.Set(); // t1 resumes: request=2, fetches s-1 history and commits it (no lock re-check)
        await t1;
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Empty(store.Messages);

        gate2.SetResult();
        await t2;
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Equal("S2-NEW", Assert.Single(store.Messages).Content);
    }

    /// <summary>
    /// Repro 2 (same-session reload + in-flight LoadOlder): because Select bumps _historyRequest
    /// only after the reset lock + raises, the older-page continuation still sees request==current
    /// and ActiveSessionId==s-1 and commits its page into the freshly cleared transcript, also
    /// clearing IsLoadingHistory while the reload fetch is still in flight.
    /// </summary>
    [Fact]
    public async Task Repro_SameSessionReload_StaleOlderPageCommits()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.HistoryBySession["s-1"] = Rows(200, "m");
        await store.SelectSessionAsync("s-1");
        Assert.Equal(200, store.Messages.Count);
        Assert.True(store.HasMoreHistory);

        var olderGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-1"] = olderGate;
        var older = store.LoadOlderHistoryAsync();
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Count(x => x == "s-1") == 2; });
        Assert.True(store.IsLoadingHistory);

        var entered = new ManualResetEventSlim(false);
        var release = new ManualResetEventSlim(false);
        var blockNext = 0;
        store.Changed += evt =>
        {
            if (evt != StoreEvent.Messages) return;
            if (Interlocked.CompareExchange(ref blockNext, 1, 0) != 0) return;
            entered.Set();
            release.Wait(3000);
        };
        var reload = Task.Run(() => store.SelectSessionAsync("s-1"));
        Assert.True(entered.Wait(3000), "reload should have blocked inside Raise(Messages) before bumping _historyRequest");

        // Older page completes while the reload has cleared Messages but not yet bumped the request.
        olderGate.SetResult();
        await older;
        Assert.Empty(store.Messages);
        Assert.True(store.IsLoadingHistory);

        api.HistoryGates.Remove("s-1");
        api.HistoryErrors["s-1"] = FachuanException.Http(500, "reload boom");
        release.Set();
        await reload;
        Assert.Equal("s-1", store.ActiveSessionId);
        Assert.NotNull(store.LastError);
        Assert.Empty(store.Messages);
    }

    /// <summary>
    /// Repro 3 (DraftStorage.SaveLocked): when the existing file cannot be read (transient
    /// IOException/sharing violation), the best-effort corrupt backup fails too, yet SaveLocked
    /// still sets _loaded=true and overwrites drafts.json with the single in-memory key,
    /// destroying every other session's draft with no backup.
    /// </summary>
    [Fact]
    public void Repro_DraftStorage_ReadFailure_OverwritesWithoutBackup()
    {
        if (OperatingSystem.IsWindows() || Environment.IsPrivilegedProcess || Environment.UserName == "root") return;
        var dir = Path.Combine(Path.GetTempPath(), "w34draft-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        var path = Path.Combine(dir, "drafts.json");
        File.WriteAllText(path, "{\"a\":\"甲\",\"b\":\"乙\"}");
        try
        {
            File.SetUnixFileMode(path, UnixFileMode.None);
            var store = new DraftStorage(path);
            store.Set("c", "丙");
            File.SetUnixFileMode(path, UnixFileMode.UserRead | UnixFileMode.UserWrite);
            var text = File.ReadAllText(path);
            Assert.Contains("甲", text);
            Assert.Contains("乙", text);
            Assert.DoesNotContain("丙", text);
        }
        finally
        {
            try { File.SetUnixFileMode(path, UnixFileMode.UserRead | UnixFileMode.UserWrite); } catch { }
            try { Directory.Delete(dir, true); } catch { }
        }
    }
}

public class W34ReproLoadOlderTests
{
    private static (CopilotStore Store, FakeCopilotApi Api) Make()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var prev = SynchronizationContext.Current;
        SynchronizationContext.SetSynchronizationContext(null);
        try { return (new CopilotStore(api, auth), api); }
        finally { SynchronizationContext.SetSynchronizationContext(prev); }
    }

    private static List<AgentHistoryMessage> Rows(int count, string prefix, int startId = 1)
    {
        var rows = new List<AgentHistoryMessage>();
        for (var i = 0; i < count; i++)
            rows.Add(new AgentHistoryMessage { MessageId = startId + i, Role = "user", Content = prefix + (startId + i) });
        return rows;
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
    /// Repro 4 (LoadOlderHistoryAsync commit lock has no re-check): the stale older page passes
    /// the pre-lock check while s-1 is still active, blocks on _lock behind Select(s-2)'s reset,
    /// then merges s-1's older page into s-2's freshly cleared Messages after Select switched.
    /// </summary>
    [Fact]
    public async Task Repro_LoadOlder_StalePageCommitsAfterSessionSwitch()
    {
        var (store, api) = Make();
        api.Sessions.Add(new AgentSession { SessionId = "s-1" });
        api.Sessions.Add(new AgentSession { SessionId = "s-2" });
        api.HistoryBySession["s-1"] = Rows(200, "m");
        api.HistoryBySession["s-2"] = new List<AgentHistoryMessage> { new() { MessageId = 9001, Role = "user", Content = "S2-ROW" } };
        await store.SelectSessionAsync("s-1");
        Assert.True(store.HasMoreHistory);

        var olderGate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-1"] = olderGate;
        var older = store.LoadOlderHistoryAsync();
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Count(x => x == "s-1") == 2; });

        var gate2 = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        api.HistoryGates["s-2"] = gate2;
        var lockObj = typeof(CopilotStore).GetField("_lock", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance)!.GetValue(store)!;

        Task tSelect;
        lock (lockObj)
        {
            tSelect = Task.Run(() => store.SelectSessionAsync("s-2"));
            Thread.Sleep(50); // Select(s-2) is now queued on _lock
            olderGate.SetResult(); // older continuation passes its pre-lock check, then queues on _lock
            Thread.Sleep(50);
        }
        // Select(s-2) acquires _lock first (reset, ActiveSessionId=s-2, request+1); the older
        // continuation acquires next and commits s-1's older page into s-2 without re-checking.
        await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Contains("s-2"); });
        await older;
        Assert.Equal("s-2", store.ActiveSessionId);
        Assert.Empty(store.Messages); // stale s-1 page must not be merged into s-2
        Assert.True(store.IsLoadingHistory);

        api.HistoryErrors["s-2"] = FachuanException.Http(500, "s2 history failed");
        gate2.SetResult();
        await tSelect;
        Assert.Empty(store.Messages);
        Assert.NotNull(store.LastError);
    }
}

public class W36DeleteAndCorruptDraftTests
{
    private static (CopilotStore Store, FakeCopilotApi Api) Make()
    {
        var api = new FakeCopilotApi();
        var auth = new AuthManager("http://x/api/v1", new MemoryCredentialStore(),
            new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(404, "{}"))));
        var prev = SynchronizationContext.Current;
        SynchronizationContext.SetSynchronizationContext(null);
        try { return (new CopilotStore(api, auth), api); }
        finally { SynchronizationContext.SetSynchronizationContext(prev); }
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
    /// w36-review P2-1: deleting the last active session while Select is in flight must clear the
    /// loading flags and drop the stale continuation (success AND failure paths).
    /// </summary>
    [Fact]
    public async Task Delete_LastActiveSession_WhileSelectInFlight_ClearsLoadingAndDropsStale()
    {
        foreach (var failLate in new[] { false, true })
        {
            var (store, api) = Make();
            api.Sessions.Add(new AgentSession { SessionId = "s-1" });
            var gate = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
            api.HistoryGates["s-1"] = gate;
            api.HistoryBySession["s-1"] = new List<AgentHistoryMessage>
            {
                new() { MessageId = 1, Role = "user", Content = "旧会话" },
            };
            await store.LoadSessionsAsync();

            var select = store.SelectSessionAsync("s-1");
            await WaitUntil(() => { lock (api.HistoryCalls) return api.HistoryCalls.Contains("s-1"); });
            await store.DeleteSessionAsync("s-1");

            Assert.Null(store.ActiveSessionId);
            Assert.False(store.IsLoadingHistory);
            Assert.True(store.HasMoreHistory);
            Assert.Empty(store.GetMessagesSnapshot());

            if (failLate) api.HistoryErrors["s-1"] = FachuanException.Http(500, "boom");
            gate.TrySetResult();
            await select;

            Assert.Null(store.ActiveSessionId);
            Assert.False(store.IsLoadingHistory);
            Assert.Empty(store.GetMessagesSnapshot());
            Assert.Null(store.LastError); // stale failure must not pop an error bar
            store.Dispose();
        }
    }

    /// <summary>
    /// w36-review P2-1: corrupt JSON + backup failure (read-only directory) must not overwrite the
    /// un-backed-up file; after the directory is writable again the backup is retried and succeeds.
    /// </summary>
    [Fact]
    public void DraftStorage_CorruptBackupFailure_DoesNotOverwrite_ThenRecovers()
    {
        if (OperatingSystem.IsWindows() || Environment.IsPrivilegedProcess || Environment.UserName == "root") return;
        var dir = Path.Combine(Path.GetTempPath(), "w36draft-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        var path = Path.Combine(dir, "drafts.json");
        File.WriteAllText(path, "{bad");
        try
        {
            File.SetUnixFileMode(dir, UnixFileMode.UserRead | UnixFileMode.UserExecute);
            var store = new DraftStorage(path);
            Assert.Equal("", store.Get("a"));
            store.Set("c", "丙");
            Assert.Equal("{bad", File.ReadAllText(path));
            Assert.Single(Directory.GetFiles(dir)); // no backup, no tmp

            File.SetUnixFileMode(dir, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute);
            store.Set("d", "丁");
            var backups = Directory.GetFiles(dir, "*.corrupt-*");
            Assert.Single(backups);
            Assert.Equal("{bad", File.ReadAllText(backups[0]));
            // JsonSerializer escapes non-ASCII (\u4E01), so verify through a fresh reader instead
            // of grepping the raw file for 丁.
            var reread = new DraftStorage(path);
            Assert.Equal("丁", reread.Get("d"));
            Assert.Equal("丙", reread.Get("c"));
        }
        finally
        {
            try { File.SetUnixFileMode(dir, UnixFileMode.UserRead | UnixFileMode.UserWrite | UnixFileMode.UserExecute); } catch { }
            try { Directory.Delete(dir, true); } catch { }
        }
    }
}
