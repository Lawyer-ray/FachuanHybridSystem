using System.Text;
using System.Text.Json.Serialization;

namespace Fachuan.Core;

// MARK: - External / builtin MCP servers

/// <summary>One tool of a probed external MCP server (<c>cached_tools</c> element).</summary>
public sealed class McpToolPreviewOut
{
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("read_only")] public bool? ReadOnly { get; set; }
}

/// <summary>
/// A server shipped with the product (<c>builtin:fachuan</c>, and <c>builtin:yuandian</c> only when
/// its credentials are configured).
/// </summary>
public sealed class BuiltinMcpServerOut
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("transport")] public string Transport { get; set; } = "";
    [JsonPropertyName("enabled")] public bool Enabled { get; set; }
    [JsonPropertyName("lazy_load")] public bool LazyLoad { get; set; }
    [JsonPropertyName("direct_tool_count")] public int DirectToolCount { get; set; }
    [JsonPropertyName("approval_summary")] public string ApprovalSummary { get; set; } = "";
}

/// <summary>
/// A lawyer-configured external MCP server (<c>GET /agent/mcp-servers</c> → <c>external_servers</c>).
///
/// <see cref="Enabled"/> is "service switch AND my own preference", while
/// <see cref="ServerEnabled"/> is the real service switch: an ordinary member toggling the server
/// only moves their own preference, so the two legitimately differ.
/// <see cref="SecretHint"/> is the masked form only — the secret itself never comes back.
/// </summary>
public sealed class ExternalMcpServerOut
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("scope")] public string Scope { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("runtime_key")] public string RuntimeKey { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("transport")] public string Transport { get; set; } = "";
    [JsonPropertyName("url")] public string Url { get; set; } = "";
    [JsonPropertyName("auth_type")] public string AuthType { get; set; } = "";
    [JsonPropertyName("auth_header_name")] public string AuthHeaderName { get; set; } = "";
    [JsonPropertyName("has_secret")] public bool HasSecret { get; set; }
    [JsonPropertyName("secret_hint")] public string SecretHint { get; set; } = "";
    [JsonPropertyName("extra_header_names")] public List<string> ExtraHeaderNames { get; set; } = new();
    [JsonPropertyName("enabled")] public bool Enabled { get; set; }
    [JsonPropertyName("server_enabled")] public bool ServerEnabled { get; set; }
    [JsonPropertyName("lazy_load")] public bool LazyLoad { get; set; }
    [JsonPropertyName("approval_mode")] public string ApprovalMode { get; set; } = "";
    [JsonPropertyName("last_probe_status")] public string LastProbeStatus { get; set; } = "";
    [JsonPropertyName("last_probe_error")] public string LastProbeError { get; set; } = "";
    [JsonPropertyName("last_probed_at")] public string? LastProbedAt { get; set; }
    [JsonPropertyName("tool_count")] public int ToolCount { get; set; }
    [JsonPropertyName("cached_tools")] public List<McpToolPreviewOut> CachedTools { get; set; } = new();
    [JsonPropertyName("can_edit")] public bool CanEdit { get; set; }
    [JsonPropertyName("can_delete")] public bool CanDelete { get; set; }
}

public sealed class McpServerListOut
{
    [JsonPropertyName("builtin_servers")] public List<BuiltinMcpServerOut> BuiltinServers { get; set; } = new();
    [JsonPropertyName("external_servers")] public List<ExternalMcpServerOut> ExternalServers { get; set; } = new();
    [JsonPropertyName("can_manage_firm")] public bool CanManageFirm { get; set; }
}

/// <summary>
/// <c>POST /agent/mcp-servers</c> body. The endpoint answers 200 with an
/// <see cref="ExternalMcpServerOut"/> (not 201). <see cref="Secret"/> is write-only.
/// </summary>
public sealed class McpServerCreateIn
{
    [JsonPropertyName("scope")] public string Scope { get; set; } = "lawyer";
    [JsonPropertyName("name")] public string? Name { get; set; }
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("transport")] public string Transport { get; set; } = "streamable_http";
    [JsonPropertyName("url")] public string Url { get; set; } = "";
    [JsonPropertyName("auth_type")] public string AuthType { get; set; } = "none";
    [JsonPropertyName("auth_header_name")] public string AuthHeaderName { get; set; } = "";
    [JsonPropertyName("secret")] public string? Secret { get; set; }
    [JsonPropertyName("extra_headers")] public Dictionary<string, string>? ExtraHeaders { get; set; }
    [JsonPropertyName("enabled")] public bool Enabled { get; set; } = true;
    [JsonPropertyName("lazy_load")] public bool LazyLoad { get; set; } = true;
    [JsonPropertyName("approval_mode")] public string ApprovalMode { get; set; } = "confirm_writes";
}

/// <summary>
/// <c>PATCH /agent/mcp-servers/{id}</c> body: every field is optional. Omitting
/// <see cref="Secret"/> keeps the stored one; <see cref="ClearSecret"/>=true wipes it.
/// </summary>
public sealed class McpServerUpdateIn
{
    [JsonPropertyName("title")] public string? Title { get; set; }
    [JsonPropertyName("description")] public string? Description { get; set; }
    [JsonPropertyName("transport")] public string? Transport { get; set; }
    [JsonPropertyName("url")] public string? Url { get; set; }
    [JsonPropertyName("auth_type")] public string? AuthType { get; set; }
    [JsonPropertyName("auth_header_name")] public string? AuthHeaderName { get; set; }
    [JsonPropertyName("secret")] public string? Secret { get; set; }
    [JsonPropertyName("clear_secret")] public bool? ClearSecret { get; set; }
    [JsonPropertyName("extra_headers")] public Dictionary<string, string>? ExtraHeaders { get; set; }
    [JsonPropertyName("enabled")] public bool? Enabled { get; set; }
    [JsonPropertyName("lazy_load")] public bool? LazyLoad { get; set; }
    [JsonPropertyName("approval_mode")] public string? ApprovalMode { get; set; }
}

/// <summary><c>POST /agent/mcp-servers/{id}/toggle</c> body; answers the updated server.</summary>
public sealed class McpServerToggleIn
{
    [JsonPropertyName("enabled")] public bool Enabled { get; set; }
}

/// <summary><c>DELETE /agent/mcp-servers/{id}</c> answers 200 with this body (not 204).</summary>
public sealed class McpServerDeleteOut
{
    [JsonPropertyName("deleted")] public bool Deleted { get; set; }
}

/// <summary>
/// <c>POST /agent/mcp-servers/{id}/probe</c> receipt: a failed probe still answers 200 with
/// <see cref="Ok"/>=false and a redacted <see cref="Error"/>.
/// </summary>
public sealed class McpServerProbeOut
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("tool_count")] public int ToolCount { get; set; }
    [JsonPropertyName("error")] public string Error { get; set; } = "";
    [JsonPropertyName("server")] public ExternalMcpServerOut? Server { get; set; }
}

// MARK: - Global approval mode

/// <summary>
/// Account-wide tool approval mode (<c>GET|PUT /agent/approval/mode</c>). <c>allow_all</c> lifts
/// approval for HIGH-risk tools only: critical operations keep their second confirmation, which
/// the server reports as an always-true <c>critical_protected</c>.
/// </summary>
public enum GlobalApprovalMode
{
    Ask,
    AllowAll,
}

/// <summary>Wire spellings of <see cref="GlobalApprovalMode"/> and the tolerant parser.</summary>
public static class GlobalApprovalModeValues
{
    public const string Ask = "ask";
    public const string AllowAll = "allow_all";

    public static string ToWire(GlobalApprovalMode mode) =>
        mode == GlobalApprovalMode.AllowAll ? AllowAll : Ask;

    /// <summary>Any unknown or empty value falls back to <c>ask</c> (the safe default).</summary>
    public static GlobalApprovalMode Parse(string? raw) =>
        string.Equals((raw ?? "").Trim(), AllowAll, StringComparison.OrdinalIgnoreCase)
            ? GlobalApprovalMode.AllowAll
            : GlobalApprovalMode.Ask;
}

public sealed class GlobalApprovalModeOut
{
    [JsonPropertyName("mode")] public string Mode { get; set; } = "";
    [JsonPropertyName("critical_protected")] public bool CriticalProtected { get; set; } = true;

    public GlobalApprovalMode ResolvedMode => GlobalApprovalModeValues.Parse(Mode);
}

/// <summary><c>PUT /agent/approval/mode</c> body; anything but ask/allow_all is rejected with 422.</summary>
public sealed class GlobalApprovalModeIn
{
    [JsonPropertyName("mode")] public string Mode { get; set; } = GlobalApprovalModeValues.Ask;
}

// MARK: - Slug helper

/// <summary>
/// Normalises a user-typed server name into the slug the backend accepts
/// (<c>services/mcp_servers/validation.normalize_slug</c>: lowercase, letters/digits/'_' and '-'
/// only, 2–48 chars). Pure and side-effect free so the form can normalise while typing.
/// </summary>
public static class McpServerSlug
{
    public const int MaxLength = 48;

    /// <summary>
    /// Lowercases, keeps <c>a-z 0-9 _</c>, collapses any other run into a single <c>-</c>, caps at
    /// 48 chars and drops a trailing <c>-</c>. Returns "" when nothing usable is left (blank or
    /// all-Chinese input) — the caller must ask for a name rather than submit an empty slug.
    /// </summary>
    public static string Sanitize(string? raw)
    {
        if (string.IsNullOrWhiteSpace(raw)) return "";
        var sb = new StringBuilder(MaxLength);
        var lastWasDash = false;
        foreach (var ch in raw.Trim().ToLowerInvariant())
        {
            if ((ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || ch == '_')
            {
                sb.Append(ch);
                lastWasDash = false;
            }
            else if (sb.Length > 0 && !lastWasDash)
            {
                sb.Append('-');
                lastWasDash = true;
            }
        }
        var slug = sb.ToString().TrimEnd('-');
        if (slug.Length > MaxLength) slug = slug[..MaxLength].TrimEnd('-');
        return slug;
    }
}
