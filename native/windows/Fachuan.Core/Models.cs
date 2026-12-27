using System.Text.Json;
using System.Text.Json.Serialization;

namespace Fachuan.Core;

// MARK: - Auth

public sealed class TokenPair
{
    [JsonPropertyName("access")] public string Access { get; set; } = "";
    [JsonPropertyName("refresh")] public string Refresh { get; set; } = "";
}

public sealed class LawyerUser
{
    [JsonPropertyName("id")] public long? Id { get; set; }
    [JsonPropertyName("username")] public string Username { get; set; } = "";
    [JsonPropertyName("real_name")] public string? RealName { get; set; }
    [JsonPropertyName("phone")] public string? Phone { get; set; }
    [JsonPropertyName("is_admin")] public bool? IsAdmin { get; set; }
    [JsonPropertyName("is_active")] public bool? IsActive { get; set; }
    [JsonPropertyName("avatar_url")] public string? AvatarUrl { get; set; }
}

// MARK: - Sessions / messages

public enum ScopeKind
{
    Chat,
    Contract,
    Case,
}

public sealed class SessionScope
{
    public ScopeKind Kind { get; set; } = ScopeKind.Chat;
    public long? RefId { get; set; }
    public string Title { get; set; } = "";

    public string Origin => Kind switch
    {
        ScopeKind.Case => "case",
        ScopeKind.Contract => "contract",
        _ => "chat",
    };

    public static SessionScope Chat() => new() { Kind = ScopeKind.Chat };
}

public sealed class AgentSession
{
    [JsonPropertyName("session_id")] public string SessionId { get; set; } = "";
    [JsonPropertyName("title")] public string Title { get; set; } = "";
    [JsonPropertyName("status")] public string Status { get; set; } = "";
    [JsonPropertyName("llm_model")] public string LlmModel { get; set; } = "";
    [JsonPropertyName("agent_kind")] public string AgentKind { get; set; } = "";
    [JsonPropertyName("bot_id")] public string? BotId { get; set; }
    [JsonPropertyName("origin")] public string? Origin { get; set; }
    [JsonPropertyName("case_id")] public long? CaseId { get; set; }
    [JsonPropertyName("contract_id")] public long? ContractId { get; set; }
    [JsonPropertyName("scope_name")] public string? ScopeName { get; set; }
    [JsonPropertyName("task_state")] public string? TaskState { get; set; }
    [JsonPropertyName("task_id")] public string? TaskId { get; set; }
    [JsonPropertyName("task_finished_at")] public string? TaskFinishedAt { get; set; }
    [JsonPropertyName("task_error")] public string? TaskError { get; set; }
    [JsonPropertyName("created_at")] public string CreatedAt { get; set; } = "";
    [JsonPropertyName("updated_at")] public string UpdatedAt { get; set; } = "";
}

public sealed class AgentHistoryMessage
{
    [JsonPropertyName("message_id")] public long MessageId { get; set; }
    [JsonPropertyName("role")] public string Role { get; set; } = "";
    [JsonPropertyName("content")] public string Content { get; set; } = "";
    [JsonPropertyName("tool_name")] public string ToolName { get; set; } = "";
    [JsonPropertyName("agent_kind")] public string? AgentKind { get; set; }
    [JsonPropertyName("rating")] public string? Rating { get; set; }
    [JsonPropertyName("created_at")] public string CreatedAt { get; set; } = "";
    [JsonPropertyName("metadata")] public JsonElement? Metadata { get; set; }
}

public sealed class AgentSpec
{
    [JsonPropertyName("kind")] public string Kind { get; set; } = "";
    [JsonPropertyName("model")] public string? Model { get; set; }
    [JsonPropertyName("thinking_level")] public string? ThinkingLevel { get; set; }
}

public sealed class BackendOption
{
    [JsonPropertyName("kind")] public string Kind { get; set; } = "";
    [JsonPropertyName("label")] public string Label { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("available")] public bool Available { get; set; }
    [JsonPropertyName("reason")] public string Reason { get; set; } = "";
    [JsonPropertyName("models")] public List<string> Models { get; set; } = new();
    [JsonPropertyName("default_model")] public string? DefaultModel { get; set; }
    [JsonPropertyName("thinking_levels")] public List<string> ThinkingLevels { get; set; } = new();
    [JsonPropertyName("action")] public string? Action { get; set; }
    [JsonPropertyName("action_label")] public string? ActionLabel { get; set; }
}

public sealed class ScopeOption
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("kind")] public string Kind { get; set; } = "";
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("contract_id")] public long? ContractId { get; set; }
    [JsonPropertyName("status")] public string? Status { get; set; }
}

public sealed class PendingApproval
{
    [JsonPropertyName("approval_id")] public string ApprovalId { get; set; } = "";
    [JsonPropertyName("session_id")] public string? SessionId { get; set; }
    [JsonPropertyName("tool_name")] public string ToolName { get; set; } = "";
    [JsonPropertyName("tool_args")] public JsonElement ToolArgs { get; set; }
    [JsonPropertyName("message")] public string Message { get; set; } = "";
    [JsonPropertyName("risk_level")] public string? RiskLevel { get; set; }
    [JsonPropertyName("needs_second_confirmation")] public bool NeedsSecondConfirmation { get; set; }
    [JsonPropertyName("agent")] public string? Agent { get; set; }
    [JsonPropertyName("waiter_dead")] public bool WaiterDead { get; set; }
    [JsonPropertyName("created_at")] public string? CreatedAt { get; set; }
}

public sealed class PendingQuestion
{
    [JsonPropertyName("question_id")] public string QuestionId { get; set; } = "";
    [JsonPropertyName("session_id")] public string SessionId { get; set; } = "";
    [JsonPropertyName("questions")] public List<QuestionSpec> Questions { get; set; } = new();
    [JsonPropertyName("timeout_seconds")] public double? TimeoutSeconds { get; set; }
    [JsonPropertyName("agent_kind")] public string? AgentKind { get; set; }
    [JsonPropertyName("submitted")] public string? Submitted { get; set; }
    [JsonPropertyName("created_at")] public string? CreatedAt { get; set; }
}

public sealed class QuestionOption
{
    [JsonPropertyName("label")] public string Label { get; set; } = "";
    [JsonPropertyName("description")] public string? Description { get; set; }
}

public sealed class QuestionSpec
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("question")] public string Question { get; set; } = "";
    [JsonPropertyName("context")] public string? Context { get; set; }
    [JsonPropertyName("options")] public List<QuestionOption> Options { get; set; } = new();
    [JsonPropertyName("allow_freeform")] public bool AllowFreeform { get; set; }
    [JsonPropertyName("allow_multiple")] public bool AllowMultiple { get; set; }
    [JsonPropertyName("allow_comment")] public bool AllowComment { get; set; }
}

public sealed class QuestionAnswerItem
{
    [JsonPropertyName("id")] public string Id { get; set; } = "";
    [JsonPropertyName("selections")] public List<string> Selections { get; set; } = new();
    [JsonPropertyName("text")] public string Text { get; set; } = "";
    [JsonPropertyName("comment")] public string Comment { get; set; } = "";
}

public sealed class QuestionAnswerReceipt
{
    [JsonPropertyName("success")] public bool Success { get; set; }
    [JsonPropertyName("accepted")] public bool? Accepted { get; set; }
    [JsonPropertyName("note")] public string? Note { get; set; }
    [JsonPropertyName("error")] public string? Error { get; set; }
}

public sealed class ApprovalDecideResult
{
    [JsonPropertyName("success")] public bool Success { get; set; }
    [JsonPropertyName("approved")] public bool Approved { get; set; }
    [JsonPropertyName("error")] public string? Error { get; set; }
}

public sealed class AbortReceipt
{
    [JsonPropertyName("success")] public bool Success { get; set; }
    [JsonPropertyName("disposition")] public string Disposition { get; set; } = "";
}

public sealed class SessionStats
{
    [JsonPropertyName("output_tokens")] public long OutputTokens { get; set; }
    [JsonPropertyName("input_tokens")] public long InputTokens { get; set; }
    [JsonPropertyName("cache_read_tokens")] public long CacheReadTokens { get; set; }
    [JsonPropertyName("cache_write_tokens")] public long CacheWriteTokens { get; set; }
    [JsonPropertyName("context_used_tokens")] public long? ContextUsedTokens { get; set; }
    [JsonPropertyName("context_total_tokens")] public long? ContextTotalTokens { get; set; }
    [JsonPropertyName("context_percent")] public double? ContextPercent { get; set; }
}

public sealed class CompactReceipt
{
    [JsonPropertyName("compacted")] public bool Compacted { get; set; }
    [JsonPropertyName("context_used_tokens")] public long? ContextUsedTokens { get; set; }
    [JsonPropertyName("context_total_tokens")] public long? ContextTotalTokens { get; set; }
}

public sealed class AttachmentReceipt
{
    [JsonPropertyName("attachment_id")] public string AttachmentId { get; set; } = "";
    [JsonPropertyName("filename")] public string Filename { get; set; } = "";
    [JsonPropertyName("size")] public long Size { get; set; }
    [JsonPropertyName("mime")] public string Mime { get; set; } = "";
}

public sealed class DeleteSessionReceipt
{
    [JsonPropertyName("deleted")] public long Deleted { get; set; }
}

// MARK: - Citations / transcript helpers

public sealed class Citation
{
    [JsonPropertyName("cite_no")] public int CiteNo { get; set; }
    [JsonPropertyName("kind")] public string Kind { get; set; } = "";
    [JsonPropertyName("ref_id")] public long? RefId { get; set; }
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("page")] public int? Page { get; set; }
    [JsonPropertyName("clause")] public string? Clause { get; set; }
    [JsonPropertyName("chunk_id")] public long? ChunkId { get; set; }
    [JsonPropertyName("text")] public string? Text { get; set; }
    [JsonPropertyName("keywords")] public List<string>? Keywords { get; set; }
}

public sealed class SentRefMeta
{
    public string Kind { get; set; } = "";
    public long OwnerId { get; set; }
    public string Subpath { get; set; } = "";
    public string Name { get; set; } = "";
    public bool IsFolder { get; set; }
}

public sealed class SelectionQuote
{
    public string Kind { get; set; } = "";
    public long OwnerId { get; set; }
    public string Subpath { get; set; } = "";
    public string Name { get; set; } = "";
    public string Text { get; set; } = "";
}

public sealed class BizHint
{
    public string Kind { get; set; } = "";
    public string Title { get; set; } = "";
    public long RefId { get; set; }
}

// MARK: - Transcript messages

public enum MessageRole
{
    User,
    Assistant,
    Tool,
}

public enum ToolState
{
    Preparing,
    Running,
    Paused,
    Ok,
    Error,
    Stopped,
}

public sealed class PendingAttachment
{
    public string AttachmentId { get; set; } = "";
    public string Filename { get; set; } = "";
    public long Size { get; set; }
    public string Mime { get; set; } = "";
}

public sealed class CopilotMessage
{
    // Streaming deltas append into a StringBuilder instead of `Content += chunk`: each `+=` on a
    // long answer reallocated the whole string (O(n^2), ~29k LOH allocations for 100k @2 chars).
    // The getter snapshots lazily and keeps returning the same string reference until the next
    // append, which is what the UI's ReferenceEquals-based row diffing relies on. The store
    // thread appends under its own lock while the UI thread reads the snapshot outside that
    // lock, so the lazy materialization is guarded by a per-message lock (a string reference
    // read is atomic; only the null -> ToString() path locks).
    private readonly object _textLock = new();
    private System.Text.StringBuilder? _contentBuf;
    private volatile string? _contentSnapshot;
    private System.Text.StringBuilder? _thinkingBuf;
    private volatile string? _thinkingSnapshot;

    public string Id { get; set; } = Guid.NewGuid().ToString();
    public long? ServerId { get; set; }
    public MessageRole Role { get; set; } = MessageRole.User;
    public string Content
    {
        get
        {
            var snap = _contentSnapshot;
            if (snap != null) return snap;
            lock (_textLock) return _contentSnapshot ??= _contentBuf?.ToString() ?? "";
        }
        set
        {
            lock (_textLock)
            {
                _contentSnapshot = value ?? "";
                _contentBuf = null;
            }
        }
    }
    public DateTime? CreatedAt { get; set; }
    public bool Streaming { get; set; }
    public bool Failed { get; set; }
    /// <summary>
    /// Exact outbound wire text of a live user bubble (reference/quote/hint/attachment blocks
    /// included). History rows leave it null; R1 F-05 retry prefers it so re-sending a failed turn
    /// reproduces the same blocks instead of losing them to the displayed-body split.
    /// </summary>
    public string? OutboundText { get; set; }
    public bool Truncated { get; set; }
    public string Thinking
    {
        get
        {
            var snap = _thinkingSnapshot;
            if (snap != null) return snap;
            lock (_textLock) return _thinkingSnapshot ??= _thinkingBuf?.ToString() ?? "";
        }
        set
        {
            lock (_textLock)
            {
                _thinkingSnapshot = value ?? "";
                _thinkingBuf = null;
            }
        }
    }
    public bool ThinkingDone { get; set; }

    /// <summary>Appends a streaming answer delta (see <see cref="Content"/> for why this exists).</summary>
    public void AppendContent(string? chunk)
    {
        if (string.IsNullOrEmpty(chunk)) return;
        lock (_textLock)
        {
            // Seed the buffer from an earlier setter/snapshot so a later append continues the
            // existing text instead of silently dropping it.
            _contentBuf ??= new System.Text.StringBuilder(_contentSnapshot ?? "");
            _contentBuf.Append(chunk);
            _contentSnapshot = null;
        }
    }

    /// <summary>Appends a streaming thinking delta (see <see cref="Thinking"/>).</summary>
    public void AppendThinking(string? chunk)
    {
        if (string.IsNullOrEmpty(chunk)) return;
        lock (_textLock)
        {
            _thinkingBuf ??= new System.Text.StringBuilder(_thinkingSnapshot ?? "");
            _thinkingBuf.Append(chunk);
            _thinkingSnapshot = null;
        }
    }

    /// <summary>Materializes the final strings and releases the streaming buffers (done/stop).</summary>
    public void SealStreamingText()
    {
        lock (_textLock)
        {
            // Append* nulls the snapshot, so a non-null snapshot is already the exact current text:
            // reuse it instead of allocating a fresh (possibly LOH-sized) copy on every seal.
            if (_contentBuf != null)
            {
                _contentSnapshot ??= _contentBuf.ToString();
                _contentBuf = null;
            }
            if (_thinkingBuf != null)
            {
                _thinkingSnapshot ??= _thinkingBuf.ToString();
                _thinkingBuf = null;
            }
        }
    }
    public string? AgentKind { get; set; }
    public string? Model { get; set; }
    public string? ToolName { get; set; }
    public string? ToolCallId { get; set; }
    public ToolState? ToolState { get; set; }
    public JsonElement? ToolArgs { get; set; }
    public List<Citation> Citations { get; set; } = new();
    public string? FinishReason { get; set; }
    public long? ContextUsedTokens { get; set; }
    public long? ContextTotalTokens { get; set; }
    public string? Rating { get; set; }
    public List<SentRefMeta> Refs { get; set; } = new();
    public SelectionQuote? Quote { get; set; }
    public string? PageHint { get; set; }
    public BizHint? BizHint { get; set; }
    public List<string> AttachmentNames { get; set; } = new();
    public DateTime? ToolStartedAt { get; set; }
    public DateTime? ToolEndedAt { get; set; }
    public string? LocalTurn { get; set; }
    public bool IsLocalCopy { get; set; }
}

// MARK: - SSE events

public sealed class SseFrame
{
    public long? Id { get; set; }
    public AgentStreamEvent Event { get; set; } = new();
}

/// <summary>
/// One SSE <c>data:</c> JSON payload. Every field is optional so unknown
/// server fields are ignored and dispatch only needs <see cref="EventType"/>.
/// </summary>
public sealed class AgentStreamEvent
{
    public string EventType { get; set; } = "unknown";
    public string? RunId { get; set; }
    public string? Agent { get; set; }
    public string? ParentRunId { get; set; }
    public string? SessionId { get; set; }
    public List<string> Agents { get; set; } = new();
    public string? Content { get; set; }
    public string? Status { get; set; }
    public string? ToolCallId { get; set; }
    public string? Name { get; set; }
    public JsonElement? Arguments { get; set; }
    public string? Result { get; set; }
    public bool? IsError { get; set; }
    public string? ApprovalId { get; set; }
    public string? ToolName { get; set; }
    public JsonElement? ToolArgs { get; set; }
    public string? Message { get; set; }
    public string? RiskLevel { get; set; }
    public bool? NeedsSecondConfirmation { get; set; }
    public string? QuestionId { get; set; }
    public List<QuestionSpec> Questions { get; set; } = new();
    public double? TimeoutSeconds { get; set; }
    public string? CallId { get; set; }
    public string? RequestId { get; set; }
    public string? Action { get; set; }
    public string? Phase { get; set; }
    public List<Citation> Citations { get; set; } = new();
    public string? Code { get; set; }
    public string? Scope { get; set; }
    public long? MessageId { get; set; }
    public string? FinishReason { get; set; }
    public long? ContextUsedTokens { get; set; }
    public long? ContextTotalTokens { get; set; }
    public long? OutputTokens { get; set; }
    public long? InputTokens { get; set; }
    public long? CacheReadTokens { get; set; }
    public long? CacheWriteTokens { get; set; }
    public JsonElement? Detail { get; set; }

    /// <summary>
    /// Parse one SSE <c>data:</c> payload. Unknown fields are ignored; a
    /// missing or non-string <c>type</c> becomes <c>"unknown"</c>.
    /// </summary>
    public static AgentStreamEvent Parse(string data)
    {
        JsonDocument doc;
        try
        {
            doc = JsonDocument.Parse(data);
        }
        catch (JsonException)
        {
            throw FachuanException.InvalidResponse("SSE 帧不是合法 JSON");
        }

        using (doc)
        {
            if (doc.RootElement.ValueKind != JsonValueKind.Object)
            {
                throw FachuanException.InvalidResponse("SSE 帧不是 JSON 对象");
            }

            var root = doc.RootElement;
            var evt = new AgentStreamEvent
            {
                EventType = StrField(root, "type") ?? "unknown",
                RunId = StrField(root, "run_id"),
                Agent = StrField(root, "agent"),
                ParentRunId = StrField(root, "parent_run_id"),
                SessionId = StrField(root, "session_id"),
                Agents = StrArray(root, "agents"),
                Content = StrField(root, "content"),
                Status = StrField(root, "status"),
                ToolCallId = StrField(root, "tool_call_id"),
                Name = StrField(root, "name"),
                Arguments = ValueField(root, "arguments"),
                Result = StrField(root, "result"),
                IsError = BoolField(root, "is_error"),
                ApprovalId = StrField(root, "approval_id"),
                ToolName = StrField(root, "tool_name"),
                ToolArgs = ValueField(root, "tool_args"),
                Message = StrField(root, "message"),
                RiskLevel = StrField(root, "risk_level"),
                NeedsSecondConfirmation = BoolField(root, "needs_second_confirmation"),
                QuestionId = StrField(root, "question_id"),
                Questions = ParseArray<QuestionSpec>(root, "questions"),
                TimeoutSeconds = DoubleField(root, "timeout_seconds"),
                CallId = StrField(root, "call_id"),
                RequestId = StrField(root, "request_id"),
                Action = StrField(root, "action"),
                Phase = StrField(root, "phase"),
                Citations = ParseArray<Citation>(root, "citations"),
                Code = StrField(root, "code"),
                Scope = StrField(root, "scope"),
                MessageId = LongField(root, "message_id"),
                FinishReason = StrField(root, "finish_reason"),
                ContextUsedTokens = LongField(root, "context_used_tokens"),
                ContextTotalTokens = LongField(root, "context_total_tokens"),
                OutputTokens = LongField(root, "output_tokens"),
                InputTokens = LongField(root, "input_tokens"),
                CacheReadTokens = LongField(root, "cache_read_tokens"),
                CacheWriteTokens = LongField(root, "cache_write_tokens"),
                Detail = ValueField(root, "detail"),
            };
            return evt;
        }
    }

    private static string? StrField(JsonElement root, string name) =>
        root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

    private static long? LongField(JsonElement root, string name) =>
        root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt64(out var n)
            ? n
            : null;

    private static double? DoubleField(JsonElement root, string name) =>
        root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetDouble(out var n)
            ? n
            : null;

    private static bool? BoolField(JsonElement root, string name)
    {
        if (!root.TryGetProperty(name, out var v)) return null;
        return v.ValueKind switch
        {
            JsonValueKind.True => true,
            JsonValueKind.False => false,
            _ => null,
        };
    }

    private static JsonElement? ValueField(JsonElement root, string name)
    {
        if (!root.TryGetProperty(name, out var v) || v.ValueKind == JsonValueKind.Null) return null;
        return v.Clone();
    }

    private static List<string> StrArray(JsonElement root, string name)
    {
        var result = new List<string>();
        if (!root.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.Array) return result;
        foreach (var item in v.EnumerateArray())
        {
            if (item.ValueKind == JsonValueKind.String)
            {
                var s = item.GetString();
                if (!string.IsNullOrEmpty(s)) result.Add(s);
            }
        }
        return result;
    }

    private static List<T> ParseArray<T>(JsonElement root, string name) where T : class
    {
        var result = new List<T>();
        if (!root.TryGetProperty(name, out var v) || v.ValueKind != JsonValueKind.Array) return result;
        foreach (var item in v.EnumerateArray())
        {
            try
            {
                var parsed = JsonSerializer.Deserialize<T>(item.GetRawText(), FachuanJson.Options);
                if (parsed != null) result.Add(parsed);
            }
            catch (JsonException)
            {
                // Malformed entries are skipped, mirroring serde's filter_map.
            }
        }
        return result;
    }
}

public static class FachuanJson
{
    public static readonly JsonSerializerOptions Options = new()
    {
        PropertyNameCaseInsensitive = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
        ReadCommentHandling = JsonCommentHandling.Skip,
        AllowTrailingCommas = true,
    };
}
