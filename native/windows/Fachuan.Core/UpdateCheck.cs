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

    /// <summary>
    /// Strips C0/C1 control characters and bidi overrides from manifest notes (they can visually
    /// reorder text or confuse screen readers); newlines are kept for display.
    /// </summary>
    private static string SanitizeNotes(string raw)
    {
        var sb = new System.Text.StringBuilder(raw.Length);
        foreach (var c in raw)
        {
            if (c == '\n' || c == '\r') { sb.Append(c); continue; }
            if (char.IsControl(c)) continue;
            // Every Unicode Format character (bidi overrides, zero-width joiners/spaces, soft
            // hyphen, BOM...) plus the line/paragraph separators: invisible characters that can
            // reorder text or hide words from sighted readers while screen readers still read them.
            var category = System.Globalization.CharUnicodeInfo.GetUnicodeCategory(c);
            if (category is System.Globalization.UnicodeCategory.Format
                or System.Globalization.UnicodeCategory.LineSeparator
                or System.Globalization.UnicodeCategory.ParagraphSeparator) continue;
            sb.Append(c);
        }
        return sb.ToString();
    }

    private static UpdateAsset? FindAsset(UpdateManifest manifest, string rid)
    {
        if (manifest.Assets == null) return null;
        foreach (var kv in manifest.Assets)
        {
            if (string.Equals(kv.Key, rid, StringComparison.OrdinalIgnoreCase)) return kv.Value;
        }
        return null;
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
        var notes = SanitizeNotes(manifest.Notes ?? "");
        if (notes.Length > 500)
        {
            // Never cut a surrogate pair in half: a lone high surrogate would render as a
            // replacement glyph in the update dialog.
            var cut = 500;
            if (char.IsHighSurrogate(notes[cut - 1]) && cut < notes.Length && char.IsLowSurrogate(notes[cut])) cut--;
            notes = notes[..cut];
        }
        // Version precedence comes first: an older/same manifest must report UpToDate even if its
        // asset block is incomplete. Manual checks deliberately include pre-releases.
        if (latest.CompareTo(current) <= 0)
        {
            return new UpdateCheckResult(UpdateCheckStatus.UpToDate, current.ToNormalizedString(),
                LatestVersion: latest.ToNormalizedString());
        }
        if (manifest.Assets == null)
        {
            return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion,
                LatestVersion: latest.ToNormalizedString(), Error: "无效的更新清单");
        }
        var asset = FindAsset(manifest, rid);
        if (asset == null)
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
        return new UpdateCheckResult(UpdateCheckStatus.UpdateAvailable, current.ToNormalizedString(),
            LatestVersion: latest.ToNormalizedString(), DownloadUrl: asset.Url,
            Sha256: sha.ToLowerInvariant(), Notes: notes);
    }

    /// <summary>Fetches the manifest (64 KiB cap, 8s timeout) and evaluates it. Never throws.</summary>
    public static async Task<UpdateCheckResult> CheckAsync(
        string? manifestUrl, string currentVersion, string rid, HttpClient? http = null,
        CancellationToken ct = default, TimeSpan? timeout = null)
    {
        var limit = timeout ?? TimeSpan.FromSeconds(8);
        if (!IsSafeHttpUrl(manifestUrl))
        {
            return new UpdateCheckResult(UpdateCheckStatus.NotConfigured, currentVersion);
        }
        var ownsClient = http == null;
        var client = http ?? FachuanHttp.CreateClient(limit);
        // HttpClient.Timeout with ResponseHeadersRead only covers headers; a linked CTS bounds the
        // 64 KiB streaming body read as well so a stalled manifest download cannot hang the check.
        using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeoutCts.CancelAfter(limit);
        var token = timeoutCts.Token;
        try
        {
            using var resp = await client.GetAsync(manifestUrl, HttpCompletionOption.ResponseHeadersRead, token);
            if (!resp.IsSuccessStatusCode)
            {
                return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion,
                    Error: $"HTTP {(int)resp.StatusCode}");
            }
            if (resp.Content.Headers.ContentLength is > 64 * 1024)
            {
                return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion, Error: "更新清单过大");
            }
            // Enforce the cap while reading (never buffer an unbounded response body).
            await using var stream = await resp.Content.ReadAsStreamAsync(token);
            var buf = new byte[64 * 1024 + 1];
            var total = 0;
            int n;
            while (total < buf.Length && (n = await stream.ReadAsync(buf.AsMemory(total), token)) > 0)
            {
                total += n;
            }
            if (total > 64 * 1024)
            {
                return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion, Error: "更新清单过大");
            }
            var manifest = JsonSerializer.Deserialize<UpdateManifest>(buf.AsSpan(0, total), JsonOpts);
            return Check(manifestUrl, manifest, currentVersion, rid);
        }
        catch (OperationCanceledException) when (!ct.IsCancellationRequested)
        {
            // Covers both the linked CTS firing and HttpClient.Timeout racing it (same 8s bound).
            return new UpdateCheckResult(UpdateCheckStatus.Failed, currentVersion, Error: "timeout");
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
