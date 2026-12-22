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
}
