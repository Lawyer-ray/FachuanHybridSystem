using System.Text.Json.Serialization;

namespace Fachuan.Core;

// MARK: - Background work / task mode

/// <summary>
/// One piece of work still running behind a session (<c>GET /agent/sessions/{id}/background</c>).
/// <see cref="Kind"/> is <c>turn</c> / <c>subtask</c> / <c>task</c>; the field set is the union of
/// the three (the backend deliberately keeps one schema, see session_schemas.BackgroundItemOut).
/// </summary>
public sealed class BackgroundItem
{
    [JsonPropertyName("kind")] public string Kind { get; set; } = "";
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("label")] public string Label { get; set; } = "";
    [JsonPropertyName("status")] public string Status { get; set; } = "";
    [JsonPropertyName("agent")] public string Agent { get; set; } = "";
    [JsonPropertyName("started_at")] public string StartedAt { get; set; } = "";
}

public sealed class BackgroundOut
{
    [JsonPropertyName("session_id")] public string SessionId { get; set; } = "";
    [JsonPropertyName("items")] public List<BackgroundItem> Items { get; set; } = new();
    [JsonPropertyName("running")] public int Running { get; set; }
}

/// <summary>
/// Backend <c>TaskOut</c>: receipt of <c>POST /agent/tasks</c> and status of
/// <c>GET /agent/tasks/{session_id}</c>. <see cref="TaskState"/> is one of
/// <c>queued</c> / <c>running</c> / <c>succeeded</c> / <c>failed</c> / <c>cancelled</c>.
/// </summary>
public sealed class AgentTaskReceipt
{
    [JsonPropertyName("session_id")] public string SessionId { get; set; } = "";
    [JsonPropertyName("task_id")] public string TaskId { get; set; } = "";
    [JsonPropertyName("task_state")] public string TaskState { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
}

/// <summary>
/// Receipt of <c>DELETE /agent/tasks/{session_id}</c>. The endpoint answers 200 with
/// <c>success=false</c> when the task already reached a terminal state, so callers must read
/// <see cref="Success"/> instead of treating 200 as "cancelled".
/// </summary>
public sealed class TaskCancelReceipt
{
    [JsonPropertyName("success")] public bool Success { get; set; }
    [JsonPropertyName("task_state")] public string TaskState { get; set; } = "";
    [JsonPropertyName("message")] public string Message { get; set; } = "";
}

// MARK: - In-flight run control

/// <summary>
/// Receipt of <c>POST /agent/sessions/{id}/steer</c> and <c>.../follow-up</c>.
/// <see cref="Disposition"/> is <c>queued</c> / <c>handled</c> / <c>dropped</c> / <c>queue_full</c>;
/// the last two carry <c>success=false</c>.
/// </summary>
public sealed class SteerReceipt
{
    [JsonPropertyName("success")] public bool Success { get; set; }
    [JsonPropertyName("disposition")] public string Disposition { get; set; } = "";
}

/// <summary>Receipt of <c>DELETE /agent/sessions/{id}/queue</c>: the dropped queued messages.</summary>
public sealed class ClearQueueReceipt
{
    [JsonPropertyName("success")] public bool Success { get; set; }
    [JsonPropertyName("messages")] public List<string> Messages { get; set; } = new();
}

/// <summary>
/// Receipt of <c>POST /agent/sessions/{id}/tools/{tool_call_id}/cancel</c>. <c>ok=false</c> is not
/// an error (the tool may have finished already); show <see cref="Reason"/> in place.
/// </summary>
public sealed class ToolCancelReceipt
{
    [JsonPropertyName("ok")] public bool Ok { get; set; }
    [JsonPropertyName("reason")] public string Reason { get; set; } = "";
    [JsonPropertyName("tool_call_id")] public string ToolCallId { get; set; } = "";
}

// MARK: - Usage

/// <summary>
/// Backend <c>UsageOut</c> (<c>GET /agent/usage</c>). Rates are fractions (0.05 = 5%);
/// <see cref="TotalTokens"/> excludes cache reads, <see cref="AvgDurationMs"/> is an integer on
/// the wire.
/// </summary>
public sealed class UsageSummary
{
    [JsonPropertyName("runs")] public long Runs { get; set; }
    [JsonPropertyName("ok_runs")] public long OkRuns { get; set; }
    [JsonPropertyName("error_runs")] public long ErrorRuns { get; set; }
    [JsonPropertyName("cancelled_runs")] public long CancelledRuns { get; set; }
    [JsonPropertyName("input_tokens")] public long InputTokens { get; set; }
    [JsonPropertyName("output_tokens")] public long OutputTokens { get; set; }
    [JsonPropertyName("total_tokens")] public long TotalTokens { get; set; }
    [JsonPropertyName("cache_read_tokens")] public long CacheReadTokens { get; set; }
    [JsonPropertyName("cache_write_tokens")] public long CacheWriteTokens { get; set; }
    [JsonPropertyName("cache_hit_rate")] public double CacheHitRate { get; set; }
    [JsonPropertyName("tool_calls")] public long ToolCalls { get; set; }
    [JsonPropertyName("avg_duration_ms")] public long AvgDurationMs { get; set; }
    [JsonPropertyName("error_rate")] public double ErrorRate { get; set; }
    [JsonPropertyName("month_tokens")] public long MonthTokens { get; set; }
    [JsonPropertyName("budget_tokens")] public long BudgetTokens { get; set; }
    [JsonPropertyName("budget_warn")] public bool BudgetWarn { get; set; }
}

// MARK: - Bound folder browsing / file download

/// <summary>Subfolder row of <c>GET /contracts/{id}/folder-entries</c> (also the case route).</summary>
public sealed class FolderEntry
{
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("subpath")] public string Subpath { get; set; } = "";
    [JsonPropertyName("file_count")] public int FileCount { get; set; }
}

public sealed class FolderFileEntry
{
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("subpath")] public string Subpath { get; set; } = "";
    [JsonPropertyName("size")] public long Size { get; set; }
    [JsonPropertyName("modified_at")] public string ModifiedAt { get; set; } = "";
}

/// <summary>
/// One directory listing of a bound contract/case folder. A non-browsable binding is not an
/// error: the backend answers <c>browsable=false</c> plus a <see cref="Message"/> to render.
/// </summary>
public sealed class FolderEntries
{
    [JsonPropertyName("browsable")] public bool Browsable { get; set; }
    [JsonPropertyName("message")] public string? Message { get; set; }
    [JsonPropertyName("path_display")] public string PathDisplay { get; set; } = "";
    [JsonPropertyName("subpath")] public string Subpath { get; set; } = "";
    [JsonPropertyName("parent_subpath")] public string ParentSubpath { get; set; } = "";
    [JsonPropertyName("folders")] public List<FolderEntry> Folders { get; set; } = new();
    [JsonPropertyName("files")] public List<FolderFileEntry> Files { get; set; } = new();
}

/// <summary>
/// A downloaded original file plus the inline-preview verdict. <see cref="Mime"/> is replaced by
/// <c>application/octet-stream</c> and <see cref="IsDangerousInline"/> set when the payload could
/// execute script inside the viewer (html/svg/xml/js families, mirroring the macOS client).
/// </summary>
public sealed class DownloadedFolderFile
{
    [JsonPropertyName("filename")] public string Filename { get; set; } = "";
    [JsonPropertyName("mime")] public string Mime { get; set; } = "application/octet-stream";
    [JsonPropertyName("last_modified")] public string? LastModified { get; set; }
    [JsonPropertyName("is_dangerous_inline")] public bool IsDangerousInline { get; set; }
    [JsonIgnore] public byte[] Data { get; set; } = Array.Empty<byte>();

    private static readonly string[] DangerousExtensions =
        { "html", "htm", "svg", "xhtml", "xml", "js", "mjs", "xsl", "xslt" };

    /// <summary>
    /// Builds the preview-safe view of a raw download. The dangerous-format verdict lives here (not
    /// in <see cref="ApiClient"/>) so the transport stays free of preview policy.
    /// </summary>
    public static DownloadedFolderFile FromRaw(RawResponse raw, string filename)
    {
        var name = string.IsNullOrWhiteSpace(filename) ? "file" : filename;
        var mime = string.IsNullOrWhiteSpace(raw.Mime)
            ? "application/octet-stream"
            : raw.Mime.Trim().ToLowerInvariant();
        var dot = name.LastIndexOf('.');
        var ext = dot >= 0 && dot < name.Length - 1 ? name[(dot + 1)..].ToLowerInvariant() : "";
        var dangerous = Array.IndexOf(DangerousExtensions, ext) >= 0
            || mime.StartsWith("text/html", StringComparison.Ordinal)
            || mime.Contains("svg", StringComparison.Ordinal);
        return new DownloadedFolderFile
        {
            Data = raw.Body,
            Filename = name,
            Mime = dangerous ? "application/octet-stream" : mime,
            LastModified = raw.LastModified,
            IsDangerousInline = dangerous,
        };
    }
}

// MARK: - Global search

/// <summary>One hit of <c>GET /search</c>. <see cref="Side"/> is <c>ours</c> / <c>opposing</c> / "".</summary>
public sealed class SearchResultItem
{
    [JsonPropertyName("id")] public long Id { get; set; }
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("subtitle")] public string Subtitle { get; set; } = "";
    [JsonPropertyName("side")] public string Side { get; set; } = "";
    [JsonPropertyName("case_type")] public string CaseType { get; set; } = "";
    [JsonPropertyName("contract_id")] public long? ContractId { get; set; }
    [JsonPropertyName("contract_name")] public string ContractName { get; set; } = "";
}

/// <summary>
/// <c>GET /search</c> answer: one bucket per category. A single category failing degrades to an
/// empty list on the server, so a missing bucket must not be read as "everything broke".
/// </summary>
public sealed class GlobalSearchResult
{
    [JsonPropertyName("clients")] public List<SearchResultItem> Clients { get; set; } = new();
    [JsonPropertyName("cases")] public List<SearchResultItem> Cases { get; set; } = new();
    [JsonPropertyName("contracts")] public List<SearchResultItem> Contracts { get; set; } = new();
    [JsonPropertyName("inbox")] public List<SearchResultItem> Inbox { get; set; } = new();
    [JsonPropertyName("court_sms")] public List<SearchResultItem> CourtSms { get; set; } = new();
    [JsonPropertyName("contacts")] public List<SearchResultItem> Contacts { get; set; } = new();
}

// MARK: - WeChat intake ledger

/// <summary>One row of <c>GET /wechat-intake/records</c> (admin-only ledger of filed messages).</summary>
public sealed class WeChatIntakeRecord
{
    [JsonPropertyName("id")] public long Id { get; set; }
    [JsonPropertyName("message_key")] public string MessageKey { get; set; } = "";
    [JsonPropertyName("username")] public string Username { get; set; } = "";
    [JsonPropertyName("local_id")] public long LocalId { get; set; }
    [JsonPropertyName("file_title")] public string FileTitle { get; set; } = "";
    [JsonPropertyName("file_path")] public string FilePath { get; set; } = "";
    [JsonPropertyName("file_ext")] public string FileExt { get; set; } = "";
    [JsonPropertyName("message_timestamp")] public long MessageTimestamp { get; set; }
    [JsonPropertyName("status")] public string Status { get; set; } = "";
    [JsonPropertyName("client_id")] public long? ClientId { get; set; }
    [JsonPropertyName("client_name")] public string ClientName { get; set; } = "";
    [JsonPropertyName("contract_id")] public long? ContractId { get; set; }
    [JsonPropertyName("contract_name")] public string ContractName { get; set; } = "";
    [JsonPropertyName("contract_log_id")] public long? ContractLogId { get; set; }
    [JsonPropertyName("review_task_id")] public string? ReviewTaskId { get; set; }
    [JsonPropertyName("folder_subpath")] public string FolderSubpath { get; set; } = "";
    [JsonPropertyName("error_message")] public string ErrorMessage { get; set; } = "";
    [JsonPropertyName("created_at")] public string CreatedAt { get; set; } = "";
}

public sealed class WeChatIntakeRecordsPage
{
    [JsonPropertyName("total")] public int Total { get; set; }
    [JsonPropertyName("items")] public List<WeChatIntakeRecord> Items { get; set; } = new();
}

// MARK: - Bots

/// <summary>
/// Backend <c>BotOut</c> (<c>GET /agent/bots</c>). <see cref="ScopeOrigin"/> is
/// <c>global</c> / <c>contract</c> / <c>case</c>; <see cref="ApprovalTier"/> is
/// <c>ask_all</c> / <c>ask_risky</c> / <c>observe_only</c>.
/// </summary>
public sealed class AgentBotSummary
{
    [JsonPropertyName("bot_id")] public string BotId { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("agent_kind")] public string AgentKind { get; set; } = "";
    [JsonPropertyName("model")] public string Model { get; set; } = "";
    [JsonPropertyName("scope_origin")] public string ScopeOrigin { get; set; } = "";
    [JsonPropertyName("scope_ref_id")] public long? ScopeRefId { get; set; }
    [JsonPropertyName("scope_title")] public string ScopeTitle { get; set; } = "";
    [JsonPropertyName("approval_tier")] public string ApprovalTier { get; set; } = "";
    [JsonPropertyName("skills")] public List<string> Skills { get; set; } = new();
    [JsonPropertyName("instructions")] public string Instructions { get; set; } = "";
    [JsonPropertyName("is_builtin")] public bool IsBuiltin { get; set; }
    [JsonPropertyName("owner_id")] public long? OwnerId { get; set; }
    [JsonPropertyName("created_at")] public string CreatedAt { get; set; } = "";
    [JsonPropertyName("updated_at")] public string UpdatedAt { get; set; } = "";
}

// MARK: - Folder reference receipt

/// <summary>
/// Receipt of <c>POST /agent/sessions/{id}/folder-refs</c> (backend <c>AttachmentOut</c>): the
/// reference trio (<see cref="RefOwnerKind"/> / <see cref="RefContractId"/> /
/// <see cref="RefSubpath"/>) is non-null for a folder reference and all null for an upload.
/// </summary>
public sealed class FolderRefReceipt
{
    [JsonPropertyName("attachment_id")] public string AttachmentId { get; set; } = "";
    [JsonPropertyName("filename")] public string Filename { get; set; } = "";
    [JsonPropertyName("size")] public long Size { get; set; }
    [JsonPropertyName("mime")] public string Mime { get; set; } = "";
    [JsonPropertyName("ref_owner_kind")] public string? RefOwnerKind { get; set; }
    [JsonPropertyName("ref_contract_id")] public long? RefContractId { get; set; }
    [JsonPropertyName("ref_subpath")] public string? RefSubpath { get; set; }
}
