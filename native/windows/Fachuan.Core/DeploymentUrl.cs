namespace Fachuan.Core;

/// <summary>Result of resolving the effective API base URL at startup.</summary>
/// <param name="Url">Always a validated URL: invalid overrides are never used.</param>
/// <param name="FromEnv">True when the effective URL came from a valid <c>FACHUAN_API_BASE_URL</c>.</param>
/// <param name="Issue">User-facing reason when an env/stored override was rejected (null when clean).</param>
public readonly record struct ApiBaseUrlResolution(string Url, bool FromEnv, string? Issue);

/// <summary>Result of resolving the Web entry URL at startup.</summary>
/// <param name="Url">Validated Web URL; null means fail-closed (no WebView, no token injection).</param>
/// <param name="FromEnv">True when the effective URL came from a valid <c>FACHUAN_WEB_URL</c>.</param>
/// <param name="Issue">User-facing reason when the env override was rejected (null when clean).</param>
public readonly record struct WebUrlResolution(string? Url, bool FromEnv, string? Issue);

/// <summary>
/// Shared deployment URL validator and defaults (C-03 / C-05). Mirrors the Apple
/// <c>DeploymentURLValidator</c> rules so Windows / Linux / Apple / Android enforce the same
/// policy:
/// - only http / https schemes;
/// - no userinfo, query or fragment;
/// - non-loopback hosts must use https (plaintext http only for 127.0.0.1 / localhost / ::1);
/// - Release defaults to the production HTTPS deployment; the local dev stack is opt-in via
///   <c>FACHUAN_DEBUG_LOCAL=1</c> (or a Debug build).
/// </summary>
public static class DeploymentUrl
{
    public const string ProductionApiBaseUrl = "https://app.xlaw.top/api/v1";
    public const string ProductionWebUrl = "https://app.xlaw.top";
    public const string LocalApiBaseUrl = "http://127.0.0.1:8002/api/v1";
    public const string LocalWebUrl = "http://127.0.0.1:5090";

    /// <summary>True for explicit local-dev opt-in (FACHUAN_DEBUG_LOCAL=1) or a Debug build.</summary>
    public static bool DebugLocalEnabled(string? envFlag, bool debugBuild) =>
        debugBuild || string.Equals(envFlag?.Trim(), "1", StringComparison.Ordinal);

    /// <summary>
    /// Validates and normalizes a deployment URL. Returns false for any value that could leak
    /// credentials/tokens: wrong scheme, userinfo, query/fragment, missing host, invalid port,
    /// or plaintext http to a non-loopback host.
    /// </summary>
    public static bool TryValidate(string? raw, out string normalized, out string error)
    {
        normalized = "";
        error = "";
        var trimmed = (raw ?? "").Trim();
        if (trimmed.Length == 0)
        {
            error = "地址不能为空";
            return false;
        }
        if (trimmed.IndexOfAny([' ', '\t', '\r', '\n']) >= 0
            || !Uri.TryCreate(trimmed, UriKind.Absolute, out var uri))
        {
            error = "地址格式不正确，示例：https://app.xlaw.top/api/v1";
            return false;
        }
        var scheme = uri.Scheme.ToLowerInvariant();
        if (scheme != Uri.UriSchemeHttp && scheme != Uri.UriSchemeHttps)
        {
            error = $"只支持 http / https，当前是 {(scheme.Length == 0 ? "空 scheme" : scheme + "://")}";
            return false;
        }
        if (!string.IsNullOrEmpty(uri.UserInfo))
        {
            error = "地址里不能包含用户名或密码";
            return false;
        }
        if (trimmed.Contains('?') || trimmed.Contains('#') || uri.Query.Length > 0 || uri.Fragment.Length > 0)
        {
            error = "地址里不能包含 ? 查询参数或 # 锚点";
            return false;
        }
        if (string.IsNullOrEmpty(uri.Host))
        {
            error = "缺少主机名";
            return false;
        }
        if (!uri.IsDefaultPort && (uri.Port < 1 || uri.Port > 65535))
        {
            error = "端口无效（需在 1–65535 之间）";
            return false;
        }
        if (scheme == Uri.UriSchemeHttp && !OriginPolicy.IsLoopbackHost(uri.Host))
        {
            error = "非本机地址必须使用 https；本机联调仅允许 127.0.0.1 / localhost / ::1";
            return false;
        }
        // Normalize scheme/host case so the same server always maps to the same credential file
        // (FileCredentialStore.AccountFor compares the URL string exactly).
        var builder = new UriBuilder(uri)
        {
            Scheme = scheme,
            Host = uri.Host.ToLowerInvariant(),
        };
        normalized = builder.Uri.GetLeftPart(UriPartial.Path).TrimEnd('/');
        return true;
    }

    public static bool IsValid(string? raw) => TryValidate(raw, out _, out _);

    public static string? ValidatedUrl(string? raw) =>
        TryValidate(raw, out var normalized, out _) ? normalized : null;

    /// <summary>True for an explicit plain-http loopback URL (local development stack).</summary>
    public static bool IsLoopbackHttp(string? raw)
    {
        if (!TryValidate(raw, out var normalized, out _)) return false;
        var uri = new Uri(normalized);
        return uri.Scheme == Uri.UriSchemeHttp && OriginPolicy.IsLoopbackHost(uri.Host);
    }

    /// <summary>
    /// Effective API base URL for startup: valid FACHUAN_API_BASE_URL wins, then a valid saved
    /// LastServerUrl, then the production HTTPS default (or the local dev stack in debug-local
    /// mode). Invalid overrides are dropped (fail-closed) and reported via <c>Issue</c>.
    /// </summary>
    public static ApiBaseUrlResolution ResolveApiBaseUrl(string? envApi, string? lastServerUrl, bool debugLocal)
    {
        string? issue = null;
        if (!string.IsNullOrWhiteSpace(envApi))
        {
            if (TryValidate(envApi, out var envNorm, out var envErr))
            {
                return new ApiBaseUrlResolution(envNorm, true, null);
            }
            issue = $"FACHUAN_API_BASE_URL 无效（已忽略）：{envErr}";
        }
        if (!string.IsNullOrWhiteSpace(lastServerUrl))
        {
            if (TryValidate(lastServerUrl, out var storedNorm, out var storedErr))
            {
                return new ApiBaseUrlResolution(storedNorm, false, issue);
            }
            issue ??= $"已保存的服务器地址无效（已忽略）：{storedErr}";
        }
        return new ApiBaseUrlResolution(debugLocal ? LocalApiBaseUrl : ProductionApiBaseUrl, false, issue);
    }

    /// <summary>
    /// Effective Web entry URL for startup. A non-empty but invalid FACHUAN_WEB_URL fails closed
    /// (returns null: no WebView, no token cookie) instead of falling back to another origin.
    /// </summary>
    public static WebUrlResolution ResolveWebUrl(string? envWeb, bool debugLocal)
    {
        if (!string.IsNullOrWhiteSpace(envWeb))
        {
            if (TryValidate(envWeb, out var envNorm, out var envErr))
            {
                return new WebUrlResolution(envNorm, true, null);
            }
            return new WebUrlResolution(null, false, $"FACHUAN_WEB_URL 无效：{envErr}");
        }
        return new WebUrlResolution(debugLocal ? LocalWebUrl : ProductionWebUrl, false, null);
    }
}
