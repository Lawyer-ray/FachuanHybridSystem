using Xunit;
using System.Security.Cryptography;
using System.Text;
using Fachuan.Core;

namespace Fachuan.Core.Tests;

public sealed class CredentialGuardTests : IDisposable
{
    private readonly string _dir = Path.Combine(Path.GetTempPath(), "fc-cred-" + Guid.NewGuid().ToString("N"));

    public CredentialGuardTests() => Directory.CreateDirectory(_dir);

    public void Dispose()
    {
        try { Directory.Delete(_dir, recursive: true); } catch (Exception) { }
    }

    private string PathFor(string name = "tokens-test.bin") => Path.Combine(_dir, name);

    private static TokenPair Pair(string a, string r) => new() { Access = a, Refresh = r };

    [Fact]
    public void ClearFailureSentinel_MakesLaterProcessLoadReturnNullAndDeletesLeftover()
    {
        var path = PathFor();
        var store = FileCredentialStore.ForPath("tokens", path);
        store.Save(Pair("a1", "r1"));
        Assert.True(File.Exists(path));

        CredentialClearGuard.WriteSentinel(path);
        Assert.True(File.Exists(CredentialClearGuard.SentinelPath(path)));

        var nextProcess = FileCredentialStore.ForPath("tokens", path);
        Assert.Null(nextProcess.Load());
        Assert.False(File.Exists(path));
        Assert.False(File.Exists(CredentialClearGuard.SentinelPath(path)));
    }

    [Fact]
    public void SaveAfterClearFailure_ReplacesLeftoverAndRemovesSentinel()
    {
        var path = PathFor();
        var store = FileCredentialStore.ForPath("tokens", path);
        store.Save(Pair("a1", "r1"));
        CredentialClearGuard.WriteSentinel(path);

        var fresh = FileCredentialStore.ForPath("tokens", path);
        fresh.Save(Pair("b2", "r2")); // same store re-used after relogin
        Assert.False(File.Exists(CredentialClearGuard.SentinelPath(path)));
        Assert.Equal("b2", FileCredentialStore.ForPath("tokens", path).Load()!.Access);
    }

    [Fact]
    public void StaleSentinelWithDifferentHash_IsIgnoredAndNewCredentialLoads()
    {
        var path = PathFor();
        var store = FileCredentialStore.ForPath("tokens", path);
        store.Save(Pair("new", "rnew"));
        // A leftover sentinel whose recorded hash does not match the current file (e.g. Save could
        // not delete the sentinel): it must not suppress the freshly saved credential.
        File.WriteAllText(CredentialClearGuard.SentinelPath(path), new string('0', 64));
        Assert.Equal("new", FileCredentialStore.ForPath("tokens", path).Load()!.Access);
        Assert.False(File.Exists(CredentialClearGuard.SentinelPath(path)));
    }

    [Fact]
    public void UnknownFingerprint_UsesFileMtimeToDistinguishLeftoverFromNewSave()
    {
        var path = PathFor();
        File.WriteAllText(path, "old");
        CredentialClearGuard.WriteSentinel(path);
        // Simulate the unreadable-at-clear-time case by rewriting the sentinel as "*".
        var sentinel = CredentialClearGuard.SentinelPath(path);
        File.WriteAllText(sentinel, CredentialClearGuard.UnknownFingerprint);
        File.SetLastWriteTimeUtc(sentinel, File.GetLastWriteTimeUtc(path).AddSeconds(5));
        Assert.True(CredentialClearGuard.ShouldDiscard(path));
        Assert.False(File.Exists(path));

        File.WriteAllText(path, "new");
        File.WriteAllText(sentinel, CredentialClearGuard.UnknownFingerprint);
        File.SetLastWriteTimeUtc(sentinel, File.GetLastWriteTimeUtc(path).AddSeconds(-5));
        Assert.False(CredentialClearGuard.ShouldDiscard(path));
        Assert.True(File.Exists(path));
        Assert.False(File.Exists(sentinel));
    }

    [Fact]
    public void MissingAndEmptySentinel_FailClosed()
    {
        var path = PathFor();
        var store = FileCredentialStore.ForPath("tokens", path);
        store.Save(Pair("a", "r"));
        var sentinel = CredentialClearGuard.SentinelPath(path);
        File.WriteAllText(sentinel, CredentialClearGuard.MissingFingerprint);
        Assert.Null(FileCredentialStore.ForPath("tokens", path).Load());
        Assert.False(File.Exists(path));

        store.Save(Pair("b", "r2"));
        File.WriteAllText(sentinel, "");
        Assert.Null(FileCredentialStore.ForPath("tokens", path).Load());
        Assert.False(File.Exists(path));
    }

    [Fact]
    public void MalformedTruncatedSentinel_FailsClosedAndDiscardsLeftover()
    {
        // A partially written / corrupted sentinel (not "missing", not "*", not a 64-hex hash) must
        // fail closed: dropping the sentinel and reading the leftover would silently auto-login.
        foreach (var junk in new[] { "garbage", "*x", "0123456789abcdef" })
        {
            var path = PathFor("tokens-" + (junk.GetHashCode() & 0x7FFFFFFF) + ".bin");
            var store = FileCredentialStore.ForPath("tokens", path);
            store.Save(Pair("a1", "r1"));
            var sentinel = CredentialClearGuard.SentinelPath(path);
            File.WriteAllText(sentinel, junk);

            var nextProcess = FileCredentialStore.ForPath("tokens", path);
            Assert.Null(nextProcess.Load());
            Assert.False(File.Exists(path));
            Assert.False(File.Exists(sentinel));
        }
    }

    [Fact]
    public void Clear_WhenFileMissing_IsNoOpSuccess()
    {
        var path = PathFor("tokens-missing.bin");
        var store = FileCredentialStore.ForPath("tokens", path);
        store.Save(Pair("a1", "r1"));
        File.Delete(path);
        store.Clear(); // must not throw and must not leave a sentinel
        Assert.False(File.Exists(CredentialClearGuard.SentinelPath(path)));
        Assert.Null(store.Load());
    }

    [Fact]
    public void Clear_WhenParentDirectoryMissing_SucceedsWithoutSentinel()
    {
        // File.Delete throws DirectoryNotFoundException when the parent folder is gone (verified
        // on .NET 8): the credential file cannot exist, so Clear must succeed without a sentinel.
        var path = Path.Combine(_dir, "gone", "tokens-x.bin");
        var store = FileCredentialStore.ForPath("tokens", path);
        store.Clear(); // must not throw
        Assert.False(File.Exists(CredentialClearGuard.SentinelPath(path)));
        Assert.Null(store.Load());
    }

    [Fact]
    public void StaleSentinelWithoutFile_DoesNotBlockNextSave()
    {
        var path = PathFor();
        File.WriteAllText(CredentialClearGuard.SentinelPath(path), CredentialClearGuard.MissingFingerprint);
        Assert.False(CredentialClearGuard.ShouldDiscard(path));
        var store = FileCredentialStore.ForPath("tokens", path);
        store.Save(Pair("a", "r"));
        Assert.Equal("a", store.Load()!.Access);
    }
}

public sealed class DraftClearAllTests : IDisposable
{
    private readonly string _path = Path.Combine(Path.GetTempPath(), $"fc-drafts-{Guid.NewGuid():N}.json");

    public void Dispose()
    {
        try { if (File.Exists(_path)) File.Delete(_path); } catch (Exception) { }
    }

    [Fact]
    public void ClearAll_RemovesEveryDraftFromMemoryAndDisk()
    {
        var storage = new DraftStorage(_path);
        storage.Set(null, "新会话残留");
        storage.Set("s-1", "会话A草稿");
        Assert.Equal("会话A草稿", new DraftStorage(_path).Get("s-1"));

        storage.ClearAll();
        Assert.Equal("", storage.Get(null));
        Assert.Equal("", storage.Get("s-1"));
        Assert.Equal("", new DraftStorage(_path).Get("s-1"));
        Assert.Equal("{}", DraftStorage.ReadDecryptedArchive(_path).Trim());
    }

    [Fact]
    public void ClearAll_RemovesCorruptBackupAndTempResidue()
    {
        var dir = Path.Combine(Path.GetTempPath(), "fc-draft-res-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        try
        {
            var path = Path.Combine(dir, "drafts.json");
            var storage = new DraftStorage(path);
            storage.Set("s-1", "旧账号残稿");
            // Residue that may hold the previous account's text: a corrupt backup and an orphaned tmp.
            File.WriteAllText(path + ".corrupt-20260101-000000", "{\"s-1\":\"旧账号残稿\"}");
            File.WriteAllText(path + ".1234." + Guid.NewGuid().ToString("N") + ".tmp", "残留");
            File.WriteAllText(Path.Combine(dir, "unrelated.txt"), "保留");
            storage.ClearAll();
            Assert.Empty(Directory.GetFiles(dir, "drafts.json.corrupt-*"));
            Assert.Empty(Directory.GetFiles(dir, "drafts.json.*.tmp"));
            Assert.True(File.Exists(Path.Combine(dir, "unrelated.txt")));
            Assert.Equal("{}", DraftStorage.ReadDecryptedArchive(path).Trim());
            Assert.Equal("", new DraftStorage(path).Get("s-1"));
        }
        finally
        {
            try { Directory.Delete(dir, true); } catch { }
        }
    }

    [Fact]
    public void ClearAll_FromFreshInstance_StillWipesExistingFile()
    {
        var storage = new DraftStorage(_path);
        storage.Set("s-1", "上一账号残稿");
        // Logout path creates a fresh DraftStorage (never loaded) and calls ClearAll.
        new DraftStorage(_path).ClearAll();
        Assert.Equal("", new DraftStorage(_path).Get("s-1"));
        Assert.Equal("{}", DraftStorage.ReadDecryptedArchive(_path).Trim());
    }
}

public sealed class MessageSearchCachePruneTests
{
    private static CopilotMessage M(string id, MessageRole role, string content) =>
        new() { Id = id, Role = role, Content = content };

    [Fact]
    public void SearchCached_DropsEntriesForMessagesNoLongerInSnapshot()
    {
        var cache = new Dictionary<string, MessageSearchTextCacheEntry>();
        var first = new[] { M("a1", MessageRole.Assistant, "合同一"), M("a2", MessageRole.Assistant, "合同二") };
        Assert.Equal(2, MessageSearch.SearchCached(first, "合同", cache).Hits.Count);
        Assert.Equal(2, cache.Count);

        var afterTruncate = new[] { M("a1", MessageRole.Assistant, "合同一") };
        var result = MessageSearch.SearchCached(afterTruncate, "合同", cache);
        Assert.Single(result.Hits);
        Assert.Equal(new[] { "a1" }, cache.Keys.OrderBy(k => k).ToArray());
    }

    [Fact]
    public void PruneCache_ClearsWhenSnapshotEmptyOrNull()
    {
        var cache = new Dictionary<string, MessageSearchTextCacheEntry>
        {
            ["a1"] = new("x", MessageRole.Assistant, "x", false),
        };
        MessageSearch.PruneCache(cache, Array.Empty<CopilotMessage>());
        Assert.Empty(cache);
        cache["a2"] = new("y", MessageRole.User, "y", false);
        MessageSearch.PruneCache(cache, null);
        Assert.Empty(cache);
        MessageSearch.PruneCache(null, null); // no throw
    }
}
