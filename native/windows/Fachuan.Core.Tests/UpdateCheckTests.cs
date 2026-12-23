using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class UpdateCheckTests
{
    private const string ValidSha = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    private const string ManifestUrl = "https://updates.example.com/latest.json";
    private const string AssetUrl = "https://updates.example.com/FachuanCopilot-1.2.0-x64-portable.zip";

    private static UpdateManifest Manifest(string version = "1.2.0", string? sha = ValidSha) => new()
    {
        Version = version,
        Notes = "修复若干问题",
        Assets = new Dictionary<string, UpdateAsset>
        {
            ["win-x64"] = new() { Url = AssetUrl, Sha256 = sha ?? "" },
        },
    };

    [Fact]
    public void Check_UnconfiguredOrUnsafeManifestUrl()
    {
        var r1 = UpdateChecker.Check(null, Manifest(), "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.NotConfigured, r1.Status);
        var r2 = UpdateChecker.Check("file:///c:/latest.json", Manifest(), "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.NotConfigured, r2.Status);
        var r3 = UpdateChecker.Check("https://user:pw@updates.example.com/latest.json", Manifest(), "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.NotConfigured, r3.Status);
    }

    [Fact]
    public void Check_UpToDateAndUpdateAvailable()
    {
        var same = UpdateChecker.Check(ManifestUrl, Manifest("1.1.0"), "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.UpToDate, same.Status);
        var older = UpdateChecker.Check(ManifestUrl, Manifest("1.0.9"), "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.UpToDate, older.Status);
        var newer = UpdateChecker.Check(ManifestUrl, Manifest("1.2.0-rc.1"), "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.UpdateAvailable, newer.Status);
        Assert.Equal("1.2.0-rc.1", newer.LatestVersion);
        Assert.Equal(AssetUrl, newer.DownloadUrl);
        Assert.Equal(ValidSha, newer.Sha256);
        // Prerelease does not beat the same release version.
        var preCurrent = UpdateChecker.Check(ManifestUrl, Manifest("1.2.0"), "1.2.0-rc.1", "win-x64");
        Assert.Equal(UpdateCheckStatus.UpdateAvailable, preCurrent.Status);
    }

    [Fact]
    public void Check_MissingRidOrBadManifest()
    {
        var noAsset = UpdateChecker.Check(ManifestUrl, Manifest(), "1.1.0", "win-arm64");
        Assert.Equal(UpdateCheckStatus.NoAssetForRid, noAsset.Status);
        var badVersion = UpdateChecker.Check(ManifestUrl, Manifest(version: "not-a-version"), "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.Failed, badVersion.Status);
        var badSha = UpdateChecker.Check(ManifestUrl, Manifest(sha: "xyz"), "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.Failed, badSha.Status);
        var badAssetUrl = Manifest();
        badAssetUrl.Assets["win-x64"].Url = "javascript:alert(1)";
        Assert.Equal(UpdateCheckStatus.Failed,
            UpdateChecker.Check(ManifestUrl, badAssetUrl, "1.1.0", "win-x64").Status);
    }

    [Fact]
    public async Task CheckAsync_ParsesManifestAndHandlesHttpErrors()
    {
        var json = """
        {"version":"1.2.0","notes":"ok","assets":{"win-x64":{"url":"https://updates.example.com/a.zip","sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}}}
        """;
        using var okHttp = new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(200, json)));
        var ok = await UpdateChecker.CheckAsync("https://updates.example.com/latest.json", "1.1.0", "win-x64", okHttp);
        Assert.Equal(UpdateCheckStatus.UpdateAvailable, ok.Status);
        Assert.Equal("https://updates.example.com/a.zip", ok.DownloadUrl);

        using var errHttp = new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(500, "{}")));
        var err = await UpdateChecker.CheckAsync("https://updates.example.com/latest.json", "1.1.0", "win-x64", errHttp);
        Assert.Equal(UpdateCheckStatus.Failed, err.Status);
        Assert.Contains("500", err.Error);

        using var badJson = new HttpClient(new FakeHttp((_, _) => FakeHttp.Json(200, "not json")));
        var bad = await UpdateChecker.CheckAsync("https://updates.example.com/latest.json", "1.1.0", "win-x64", badJson);
        Assert.Equal(UpdateCheckStatus.Failed, bad.Status);
    }

    [Fact]
    public async Task CheckAsync_StalledBody_IsBoundedByTimeout()
    {
        // Headers arrive immediately, body never completes: the linked CTS (8s) must abort the read
        // and return Failed("timeout") instead of hanging (HttpClient.Timeout only covers headers
        // with ResponseHeadersRead).
        var handler = new StalledBodyHandler();
        using var http = new HttpClient(handler) { Timeout = TimeSpan.FromMinutes(5) };
        var sw = System.Diagnostics.Stopwatch.StartNew();
        var r = await UpdateChecker.CheckAsync("https://updates.example.com/latest.json", "1.1.0", "win-x64", http,
            timeout: TimeSpan.FromMilliseconds(300));
        sw.Stop();
        Assert.Equal(UpdateCheckStatus.Failed, r.Status);
        Assert.Equal("timeout", r.Error);
        Assert.True(sw.Elapsed < TimeSpan.FromSeconds(3), $"elapsed={sw.Elapsed}");
    }

    private sealed class StalledBodyHandler : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken ct)
        {
            var content = new StreamContent(new NeverEndingStream());
            return Task.FromResult(new HttpResponseMessage(System.Net.HttpStatusCode.OK) { Content = content });
        }
    }

    private sealed class NeverEndingStream : Stream
    {
        public override bool CanRead => true;
        public override bool CanSeek => false;
        public override bool CanWrite => false;
        public override long Length => throw new NotSupportedException();
        public override long Position { get => 0; set => throw new NotSupportedException(); }
        public override void Flush() { }
        public override int Read(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override long Seek(long offset, SeekOrigin origin) => throw new NotSupportedException();
        public override void SetLength(long value) => throw new NotSupportedException();
        public override void Write(byte[] buffer, int offset, int count) => throw new NotSupportedException();
        public override async ValueTask<int> ReadAsync(Memory<byte> buffer, CancellationToken ct = default)
        {
            await Task.Delay(Timeout.Infinite, ct);
            return 0;
        }
    }

    [Fact]
    public void Check_SanitizesControlAndBidiCharsInNotes()
    {
        var m = Manifest();
        m.Notes = "line1\n\u202Eevil\u0007\u2066";
        var r = UpdateChecker.Check(ManifestUrl, m, "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.UpdateAvailable, r.Status);
        // Ordinal comparisons: culture-sensitive string search treats bidi controls as ignorable.
        Assert.DoesNotContain("\u202E", r.Notes, StringComparison.Ordinal);
        Assert.DoesNotContain("\u0007", r.Notes, StringComparison.Ordinal);
        Assert.DoesNotContain("\u2066", r.Notes, StringComparison.Ordinal);
        Assert.Contains("line1", r.Notes);
        Assert.Contains("\n", r.Notes, StringComparison.Ordinal);
        m.Notes = "a\u200Eb\u200Fc\u061Cd\uFEFFe";
        var r2 = UpdateChecker.Check(ManifestUrl, m, "1.1.0", "win-x64");
        Assert.Equal("abcde", r2.Notes);
    }

    [Fact]
    public void Check_AssetsNullAndCaseInsensitiveRidAndUpToDateFirst()
    {
        var nullAssets = new UpdateManifest { Version = "1.2.0", Assets = null! };
        Assert.Equal(UpdateCheckStatus.Failed,
            UpdateChecker.Check(ManifestUrl, nullAssets, "1.1.0", "win-x64").Status);

        var upper = new UpdateManifest
        {
            Version = "1.2.0",
            Assets = new Dictionary<string, UpdateAsset> { ["WIN-X64"] = new() { Url = AssetUrl, Sha256 = ValidSha } },
        };
        Assert.Equal(UpdateCheckStatus.UpdateAvailable,
            UpdateChecker.Check(ManifestUrl, upper, "1.1.0", "win-x64").Status);

        // Same/older manifest without an asset block must still be UpToDate.
        var sameNoAsset = new UpdateManifest { Version = "1.1.0" };
        Assert.Equal(UpdateCheckStatus.UpToDate,
            UpdateChecker.Check(ManifestUrl, sameNoAsset, "1.1.0", "win-x64").Status);
        var olderNoAsset = new UpdateManifest { Version = "1.0.0" };
        Assert.Equal(UpdateCheckStatus.UpToDate,
            UpdateChecker.Check(ManifestUrl, olderNoAsset, "1.1.0", "win-x64").Status);
    }

    private sealed class UnknownLengthContent : HttpContent
    {
        private readonly byte[] _data;
        public UnknownLengthContent(byte[] data) { _data = data; }
        protected override Task SerializeToStreamAsync(Stream stream, System.Net.TransportContext? context) =>
            stream.WriteAsync(_data, 0, _data.Length);
        protected override bool TryComputeLength(out long length) { length = 0; return false; }
    }

    [Fact]
    public async Task Check_CapsNullManifestNotesTruncationShaCaseAndSizeLimits()
    {
        Assert.Equal(UpdateCheckStatus.Failed,
            UpdateChecker.Check(ManifestUrl, null, "1.1.0", "win-x64").Status);
        Assert.Equal(UpdateCheckStatus.Failed,
            UpdateChecker.Check(ManifestUrl, Manifest(), "garbage", "win-x64").Status);
        Assert.False(UpdateChecker.IsSafeHttpUrl("ftp://x"));
        Assert.False(UpdateChecker.IsSafeHttpUrl("relative"));
        Assert.False(UpdateChecker.IsSafeHttpUrl(" "));

        var notesManifest = Manifest();
        notesManifest.Notes = new string('x', 600);
        notesManifest.Assets["win-x64"].Sha256 = ValidSha.ToUpperInvariant();
        var result = UpdateChecker.Check(ManifestUrl, notesManifest, "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.UpdateAvailable, result.Status);
        Assert.Equal(500, result.Notes.Length);
        Assert.Equal(ValidSha, result.Sha256);

        // Content-Length > 64 KiB is rejected before reading.
        var big = new byte[70 * 1024];
        using (var client = new HttpClient(new FakeHttp((_, _) =>
               {
                   var resp = new HttpResponseMessage(System.Net.HttpStatusCode.OK)
                   {
                       Content = new ByteArrayContent(big),
                   };
                   return resp;
               })))
        {
            var over = await UpdateChecker.CheckAsync(ManifestUrl, "1.1.0", "win-x64", client);
            Assert.Equal(UpdateCheckStatus.Failed, over.Status);
            Assert.Equal("更新清单过大", over.Error);
        }
        // Unknown length body over the cap is rejected while streaming. (Note: HttpClient buffers
        // this custom HttpContent before the read loop; the case exercises the 64KiB read-loop
        // guard, not production ResponseHeadersRead behavior.)
        using (var client2 = new HttpClient(new FakeHttp((_, _) => new HttpResponseMessage(System.Net.HttpStatusCode.OK)
               {
                   Content = new UnknownLengthContent(big),
               })))
        {
            var over2 = await UpdateChecker.CheckAsync(ManifestUrl, "1.1.0", "win-x64", client2);
            Assert.Equal(UpdateCheckStatus.Failed, over2.Status);
            Assert.Equal("更新清单过大", over2.Error);
        }
    }

    [Fact]
    public void Notes_StripFormatAndSeparators_KeepNewlines()
    {
        var m = Manifest("1.2.0");
        m.Notes = "a\u200Bb\u200Cc\u200Dd\u2060e\u00ADf\u2028g\u2029h\nline2";
        var r = UpdateChecker.Check("https://example.test/u.json", m, "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.UpdateAvailable, r.Status);
        Assert.Equal("abcdefgh\nline2", r.Notes);
    }

    [Fact]
    public void Notes_Truncation_NeverSplitsSurrogatePair()
    {
        var m = Manifest("1.2.0");
        // 499 ASCII + an emoji (2 UTF-16 units) straddling the 500 boundary.
        m.Notes = new string('x', 499) + "\U0001F600" + "tail";
        var r = UpdateChecker.Check("https://example.test/u.json", m, "1.1.0", "win-x64");
        Assert.Equal(UpdateCheckStatus.UpdateAvailable, r.Status);
        Assert.True(r.Notes.Length <= 500);
        Assert.False(char.IsHighSurrogate(r.Notes[^1]));
        Assert.Equal(499, r.Notes.Length);
    }
}
