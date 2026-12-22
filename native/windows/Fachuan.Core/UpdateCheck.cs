using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace Fachuan.Core;

public enum UpdateCheckStatus
{
    NotConfigured,
    UpToDate,
    UpdateAvailable,
    NoAssetForRid,
    Failed,
}

public sealed record UpdateCheckResult(
    UpdateCheckStatus Status, string CurrentVersion, string LatestVersion = "",
    string DownloadUrl = "", string Sha256 = "", string Notes = "", string Error = "");

public sealed class UpdateAsset
{
    [JsonPropertyName("url")] public string Url { get; set; } = "";
    [JsonPropertyName("sha256")] public string Sha256 { get; set; } = "";
}

public sealed class UpdateManifest
{
    [JsonPropertyName("version")] public string Version { get; set; } = "";
    [JsonPropertyName("notes")] public string Notes { get; set; } = "";
    [JsonPropertyName("assets")] public Dictionary<string, UpdateAsset> Assets { get; set; } = new(StringComparer.OrdinalIgnoreCase);
}

/// <summary>
/// Manual "check for updates" against a static JSON manifest (no auto-download, no polling).
/// Pure Core so URL/version/asset validation is cross-platform unit-testable.
/// </summary>
public static class UpdateChecker
{
    private static readonly JsonSerializerOptions JsonOpts = new()
    {
        PropertyNameCaseInsensitive = true,
        ReadCommentHandling = JsonCommentHandling.Skip,
    };

    /// <summary>Current architecture's asset key ("win-x64" / "win-arm64").</summary>
    public static string CurrentRid()
    {
        try
        {
            return RuntimeInformation.ProcessArchitecture switch
            {
                Architecture.Arm64 => "win-arm64",
                Architecture.X64 => "win-x64",
                _ => "win-" + RuntimeInformation.ProcessArchitecture.ToString().ToLowerInvariant(),
            };
        }
        catch (Exception)
        {
            return "win-x64";
        }
    }

    public static bool IsSafeHttpUrl(string? url)
    {
        if (string.IsNullOrWhiteSpace(url)) return false;
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri)) return false;
        if (!string.IsNullOrEmpty(uri.UserInfo)) return false;
        return uri.Scheme == Uri.UriSchemeHttp || uri.Scheme == Uri.UriSchemeHttps;
    }

    public static UpdateCheckResult Check(
        string? manifestUrl, UpdateManifest? manifest, string currentVersion, string rid)
    {
        if (!IsSafeHttpUrl(manifestUrl))
        {
            return new UpdateCheckResult(UpdateCheckStatus.NotConfigured, currentVersion);
        }
        if (manifest == null)
        {
            return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion, Error: "无效的更新清单");
        }
        if (!AppVersion.TryParse(manifest.Version, out var latest))
        {
            return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion, Error: "更新清单版本号无效");
        }
        if (!AppVersion.TryParse(currentVersion, out var current))
        {
            return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion, Error: "当前版本号无效");
        }
        if (!manifest.Assets.TryGetValue(rid, out var asset) || asset == null)
        {
            return new UpdateCheckResult(UpdateCheckStatus.NoAssetForRid, currentVersion,
                LatestVersion: latest.ToNormalizedString());
        }
        if (!IsSafeHttpUrl(asset.Url))
        {
            return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion,
                LatestVersion: latest.ToNormalizedString(), Error: "更新下载地址无效");
        }
        if (asset.Sha256 is not { Length: 64 } sha || !sha.All(Uri.IsHexDigit))
        {
            return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion,
                LatestVersion: latest.ToNormalizedString(), Error: "更新清单缺少有效 SHA256");
        }
        var notes = (manifest.Notes ?? "");
        if (notes.Length > 500) notes = notes[..500];
        if (latest.CompareTo(current) <= 0)
        {
            return new UpdateCheckResult(UpdateCheckStatus.UpToDate, current.ToNormalizedString(),
                LatestVersion: latest.ToNormalizedString());
        }
        return new UpdateCheckResult(UpdateCheckStatus.UpdateAvailable, current.ToNormalizedString(),
            LatestVersion: latest.ToNormalizedString(), DownloadUrl: asset.Url,
            Sha256: sha.ToLowerInvariant(), Notes: notes);
    }

    /// <summary>Fetches the manifest (64 KiB cap, 8s timeout) and evaluates it. Never throws.</summary>
    public static async Task<UpdateCheckResult> CheckAsync(
        string? manifestUrl, string currentVersion, string rid, HttpClient? http = null,
        CancellationToken ct = default)
    {
        if (!IsSafeHttpUrl(manifestUrl))
        {
            return new UpdateCheckResult(UpdateCheckStatus.NotConfigured, currentVersion);
        }
        var ownsClient = http == null;
        var client = http ?? FachuanHttp.CreateClient(TimeSpan.FromSeconds(8));
        try
        {
            using var resp = await client.GetAsync(manifestUrl, HttpCompletionOption.ResponseHeadersRead, ct);
            if (!resp.IsSuccessStatusCode)
            {
                return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion,
                    Error: $"HTTP {(int)resp.StatusCode}");
            }
            var bytes = await resp.Content.ReadAsByteArrayAsync(ct);
            if (bytes.Length > 64 * 1024)
            {
                return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion, Error: "更新清单过大");
            }
            var manifest = JsonSerializer.Deserialize<UpdateManifest>(bytes, JsonOpts);
            return Check(manifestUrl, manifest, currentVersion, rid);
        }
        catch (Exception ex)
        {
            return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion, Error: ex.GetType().Name);
        }
        finally
        {
            if (ownsClient) client.Dispose();
        }
    }
}
