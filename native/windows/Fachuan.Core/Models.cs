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

/// <summary>
/// What one agent backend can actually do (<c>BackendOptionOut.capabilities</c>, flattened from
/// backend <c>backends.base.BackendCapabilities</c>). The flags are a factual statement, not a
/// wish: <c>steer=false</c> means the follow-up box must be disabled rather than silently
/// dropping input, and <c>manual_compaction=false</c> means the "compress now" entry must be
/// hidden instead of always failing. Every flag is nullable so a backend that omits the key stays
/// distinguishable from an explicit <c>false</c>. <see cref="SkillDelivery"/> is a tier name
/// (<c>tool_only</c> / <c>prompt</c> / <c>native</c>), not a flag.
/// </summary>
public sealed class BackendCapabilities
{
    [JsonPropertyName("streaming")] public bool? Streaming { get; set; }
    [JsonPropertyName("tool_calls")] public bool? ToolCalls { get; set; }
    [JsonPropertyName("approval")] public bool? Approval { get; set; }
    [JsonPropertyName("compaction")] public bool? Compaction { get; set; }
    [JsonPropertyName("manual_compaction")] public bool? ManualCompaction { get; set; }
    [JsonPropertyName("steer")] public bool? Steer { get; set; }
    [JsonPropertyName("concurrent_in_session")] public bool? ConcurrentInSession { get; set; }
    [JsonPropertyName("skill_delivery")] public string? SkillDelivery { get; set; }
}

public sealed class BackendOption
{
    [JsonPropertyName("kind")] public string Kind { get; set; } = "";
    [JsonPropertyName("label")] public string Label { get; set; } = "";
    [JsonPropertyName("description")] public string Description { get; set; } = "";
    [JsonPropertyName("available")] public bool Available { get; set; }
    [JsonPropertyName("reason")] public string Reason { get; set; } = "";
    [JsonPropertyName("capabilities")] public BackendCapabilities? Capabilities { get; set; }
    [JsonPropertyName("models")] public List<string> Models { get; set; } = new();
    [JsonPropertyName("default_model")] public string? DefaultModel { get; set; }
    [JsonPropertyName("thinking_levels")] public List<string> ThinkingLevels { get; set; } = new();
    [JsonPropertyName("models_age_seconds")] public double? ModelsAgeSeconds { get; set; }
    [JsonPropertyName("models_stale")] public bool? ModelsStale { get; set; }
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

/// <summary>
/// Backend <c>AttachmentOut</c>: receipt of an attachment upload
/// (<c>POST /agent/sessions/{id}/attachments</c>) and of a bound-folder reference
/// (<c>POST /agent/sessions/{id}/folder-refs</c>). The reference trio is non-null for a folder
/// reference and <b>all null</b> for an upload — the server warns about the default-value trap in
/// the schema, so "is this a reference" must be read from the trio, never from <c>size</c> or
/// <c>mime</c>.
/// </summary>
public sealed class AttachmentReceipt
{
    [JsonPropertyName("attachment_id")] public string AttachmentId { get; set; } = "";
    [JsonPropertyName("filename")] public string Filename { get; set; } = "";
    [JsonPropertyName("size")] public long Size { get; set; }
    [JsonPropertyName("mime")] public string Mime { get; set; } = "";
    [JsonPropertyName("ref_owner_kind")] public string? RefOwnerKind { get; set; }
    [JsonPropertyName("ref_contract_id")] public long? RefContractId { get; set; }
    [JsonPropertyName("ref_subpath")] public string? RefSubpath { get; set; }

    /// <summary>True when any member of the reference trio is present (folder reference, not upload).</summary>
    [JsonIgnore] public bool IsFolderReference => RefOwnerKind != null || RefContractId != null || RefSubpath != null;
}

/// <summary>
/// One page action that exists but cannot run right now, plus the reason the model must be told
/// (<c>UiSnapshotIn.blocked_actions</c>, a list of <c>{name, reason}</c>). Both keys are required by
/// the server: a blocked entry without a reason reads to the model as "never allowed", so it must
/// carry one.
/// </summary>
public sealed class UiBlockedAction
{
    [JsonPropertyName("name")] public string Name { get; set; } = "";
    [JsonPropertyName("reason")] public string Reason { get; set; } = "";
}

/// <summary>
/// Receipt of <c>POST /agent/device-tool-results/{call_id}</c>. The endpoint always answers 200:
/// <see cref="Accepted"/> = false means the call could not be attributed to this account (unknown
/// or expired call id) and is not a transport error, while <see cref="Success"/> = false with
/// <see cref="Accepted"/> = true only means the waiting run already timed out — the result was
/// still recorded and must not be retried.
/// </summary>
public sealed class DeviceToolResultReceipt
{
    [JsonPropertyName("accepted")] public bool Accepted { get; set; }
    [JsonPropertyName("success")] public bool Success { get; set; }
    [JsonPropertyName("error")] public string? Error { get; set; }
    [JsonPropertyName("note")] public string? Note { get; set; }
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
    /// <summary>
    /// Appended last so the existing members keep their numeric values. The history endpoint does
    /// return <c>system</c> rows; <see cref="Transcript"/> still maps them to <c>Assistant</c> for
    /// rendering (a system row has no bubble of its own), so this member exists for callers that
    /// need to recognise the role without re-parsing the raw string.
    /// </summary>
    System,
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
    // O(1) length/version mirrors of the content buffer (audit R1 T4): the UI streaming tick
    // must be able to ask "did the text grow?" and "how long is it?" without materializing the
    // whole string via Content (a 100k answer snapshotted at 30Hz was ~39 MiB of allocations).
    private int _contentLength;
    private long _contentVersion;
    private long _contentResets;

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
                Volatile.Write(ref _contentLength, _contentSnapshot.Length);
                Interlocked.Increment(ref _contentVersion);
                Interlocked.Increment(ref _contentResets);
            }
        }
    }

    /// <summary>
    /// Current <see cref="Content"/> length in UTF-16 code units, updated under the text lock on
    /// every set/append. O(1) and allocation-free: use this (with <see cref="ContentVersion"/>)
    /// to detect streaming growth instead of materializing <see cref="Content"/> each tick.
    /// </summary>
    public int ContentLength => Volatile.Read(ref _contentLength);

    /// <summary>
    /// Monotonic counter bumped on every <see cref="Content"/> set or <see cref="AppendContent"/>.
    /// Callers can pass it to <see cref="MarkdownBlockCache.Parse(string, bool, long)"/> to skip
    /// re-parsing/comparing when the snapshot has not changed since the previous tick.
    /// </summary>
    public long ContentVersion => Volatile.Read(ref _contentVersion);

    /// <summary>
    /// Number of whole-text rewrites (<see cref="Content"/> setter). Only <see cref="AppendContent"/>
    /// leaves it unchanged, which lets a snapshot consumer (e.g. <see cref="MarkdownBlockCache"/>)
    /// trust that the text only grew at the end since the last parse without re-reading the whole
    /// buffer to verify the prefix.
    /// </summary>
    public long ContentResets => Volatile.Read(ref _contentResets);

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
            Volatile.Write(ref _contentLength, _contentBuf.Length);
            Interlocked.Increment(ref _contentVersion);
        }
    }

    /// <summary>
    /// Returns at most <paramref name="maxLength"/> leading UTF-16 units of <see cref="Content"/>
    /// without materializing the whole buffer: when the request covers the whole text the lazy
    /// full snapshot is reused/cached as usual; a shorter request slices only that prefix
    /// (<c>StringBuilder.ToString(0, maxLength)</c>) and never poisons the cached snapshot.
    /// </summary>
    public string SnapshotPrefix(int maxLength)
    {
        if (maxLength <= 0) return "";
        var snap = _contentSnapshot;
        if (snap != null) return maxLength >= snap.Length ? snap : snap[..maxLength];
        lock (_textLock)
        {
            var current = _contentSnapshot;
            if (current != null) return maxLength >= current.Length ? current : current[..maxLength];
            var buf = _contentBuf;
            if (buf == null) return "";
            if (maxLength >= buf.Length)
            {
                _contentSnapshot = buf.ToString();
                return _contentSnapshot;
            }
            return buf.ToString(0, maxLength);
        }
    }

    /// <summary>
    /// Compares <paramref name="prefix"/> against the start of <see cref="Content"/> without
    /// materializing the string (walks the <see cref="System.Text.StringBuilder"/> directly).
    /// This is the prefix-invariant check the streaming patch did with
    /// <c>full.StartsWith(shown)</c> after allocating the full text every tick.
    /// </summary>
    public bool ContentStartsWith(string? prefix)
    {
        if (string.IsNullOrEmpty(prefix)) return true;
        if (prefix.Length > ContentLength) return false;
        var snap = _contentSnapshot;
        if (snap != null) return snap.StartsWith(prefix, StringComparison.Ordinal);
        lock (_textLock)
        {
            var current = _contentSnapshot;
            if (current != null) return current.StartsWith(prefix, StringComparison.Ordinal);
            var buf = _contentBuf;
            if (buf == null || prefix.Length > buf.Length) return false;
            for (var i = 0; i < prefix.Length; i++)
            {
                if (buf[i] != prefix[i]) return false;
            }
            return true;
        }
    }

    /// <summary>
    /// Char at <paramref name="index"/> without materializing the string. Returns '\0' when the
    /// index is out of range: the UI thread reads concurrently with the appending store thread,
    /// so scanners must never throw on a length that moved between two calls.
    /// </summary>
    public char ContentCharAt(int index)
    {
        if (index < 0) return '\0';
        var snap = _contentSnapshot;
        if (snap != null) return index < snap.Length ? snap[index] : '\0';
        lock (_textLock)
        {
            var current = _contentSnapshot;
            if (current != null) return index < current.Length ? current[index] : '\0';
            var buf = _contentBuf;
            return buf != null && index < buf.Length ? buf[index] : '\0';
        }
    }

    /// <summary>Test/diagnostic seam: true once the full string snapshot has been materialized.</summary>
    internal bool HasMaterializedContent => _contentSnapshot != null;

    /// <summary>True when <paramref name="value"/> occurs anywhere in the content (allocation-free scan).</summary>
    public bool ContentContains(char value)
    {
        var snap = _contentSnapshot;
        if (snap != null) return snap.IndexOf(value) >= 0;
        lock (_textLock)
        {
            var current = _contentSnapshot;
            if (current != null) return current.IndexOf(value) >= 0;
            var buf = _contentBuf;
            if (buf == null) return false;
            for (var i = 0; i < buf.Length; i++)
            {
                if (buf[i] == value) return true;
            }
            return false;
        }
    }

    /// <summary>Last index of <paramref name="value"/> at or before <paramref name="startIndex"/>, or -1.</summary>
    public int ContentLastIndexOf(char value, int startIndex)
    {
        var snap = _contentSnapshot;
        if (snap != null)
        {
            if (snap.Length == 0) return -1;
            return snap.LastIndexOf(value, Math.Min(startIndex, snap.Length - 1));
        }
        lock (_textLock)
        {
            var current = _contentSnapshot;
            if (current != null)
            {
                if (current.Length == 0) return -1;
                return current.LastIndexOf(value, Math.Min(startIndex, current.Length - 1));
            }
            var buf = _contentBuf;
            if (buf == null || buf.Length == 0) return -1;
            var from = Math.Min(startIndex, buf.Length - 1);
            for (var i = from; i >= 0; i--)
            {
                if (buf[i] == value) return i;
            }
            return -1;
        }
    }

    /// <summary>First index of <paramref name="value"/> at or after <paramref name="startIndex"/>, or -1.</summary>
    public int ContentIndexOf(char value, int startIndex)
    {
        if (startIndex < 0) startIndex = 0;
        var snap = _contentSnapshot;
        if (snap != null) return startIndex >= snap.Length ? -1 : snap.IndexOf(value, startIndex);
        lock (_textLock)
        {
            var current = _contentSnapshot;
            if (current != null) return startIndex >= current.Length ? -1 : current.IndexOf(value, startIndex);
            var buf = _contentBuf;
            if (buf == null) return -1;
            for (var i = startIndex; i < buf.Length; i++)
            {
                if (buf[i] == value) return i;
            }
            return -1;
        }
    }

    /// <summary>
    /// Returns up to <paramref name="maxLength"/> chars starting at <paramref name="start"/>
    /// without materializing the whole text (clamped to the live buffer, never throws). Used by
    /// incremental parsers that only re-read the trailing block instead of the full answer.
    /// </summary>
    public string ContentSlice(int start, int maxLength)
    {
        if (start < 0 || maxLength <= 0) return "";
        var snap = _contentSnapshot;
        if (snap != null)
        {
            if (start >= snap.Length) return "";
            return snap.Substring(start, Math.Min(maxLength, snap.Length - start));
        }
        lock (_textLock)
        {
            var current = _contentSnapshot;
            if (current != null)
            {
                if (start >= current.Length) return "";
                return current.Substring(start, Math.Min(maxLength, current.Length - start));
            }
            var buf = _contentBuf;
            if (buf == null || start >= buf.Length) return "";
            return buf.ToString(start, Math.Min(maxLength, buf.Length - start));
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
    /// <summary>
    /// Expected page route of a <c>ui_action</c> (<c>null</c> = any page); the same key carries the
    /// requested page on <c>ui_snapshot_request</c>.
    /// </summary>
    public string? Route { get; set; }
    /// <summary>
    /// <c>device_tool_call</c> confirmation flag (defaults to true on the server). A <c>false</c>
    /// must never let a client skip the local confirmation bar.
    /// </summary>
    public bool? RequiresApproval { get; set; }
    /// <summary>Human-readable cause: <c>activity.status=degraded</c> and <c>tool_cancelled</c>.</summary>
    public string? Reason { get; set; }
    /// <summary>Queue position of <c>activity.status=queued</c> (how many runs are ahead).</summary>
    public int? Position { get; set; }
    /// <summary>Raw passthrough payload of the <c>unknown</c> event (unrecognised upstream event).</summary>
    public JsonElement? Raw { get; set; }
    /// <summary>Monotonic per-session action counter of <c>ui_action</c>; gaps are visible on purpose.</summary>
    public int? Sequence { get; set; }
    /// <summary>Batch id of a <c>ui_action_batch</c> frame; <c>null</c> for a single-step action.</summary>
    public string? BatchId { get; set; }
    /// <summary>Zero-based index of this frame inside <see cref="BatchId"/>; 0 for a single-step action.</summary>
    public int? BatchIndex { get; set; }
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
                Route = StrField(root, "route"),
                RequiresApproval = BoolField(root, "requires_approval"),
                Reason = StrField(root, "reason"),
                Position = IntField(root, "position"),
                Raw = ValueField(root, "raw"),
                Sequence = IntField(root, "sequence"),
                BatchId = StrField(root, "batch_id"),
                BatchIndex = IntField(root, "batch_index"),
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

    private static int? IntField(JsonElement root, string name) =>
        root.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out var n)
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
