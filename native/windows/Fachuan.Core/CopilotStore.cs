using System.Text.Json;

namespace Fachuan.Core;

public enum StoreEvent
{
    Sessions,
    Messages,
    Approvals,
    Questions,
    StreamStarted,
    StreamFinished,
    Error,
    /// <summary>Streaming text/silent update for a single bubble: the UI patches just that bubble (33ms coalescing).</summary>
    StreamTick,
    /// <summary>Backend / model / thinking selection or backend list changed.</summary>
    Backends,
    /// <summary>Pending attachments for the composer changed.</summary>
    Attachments,
    /// <summary>Available contract/case scope options changed.</summary>
    ScopeOptions,
    /// <summary>Non-list status changed (loading, compacting, stats, draft).</summary>
    Status,
    /// <summary>Skill list (<see cref="CopilotStore.Skills"/>) or one skill's enabled flag changed.</summary>
    Skills,
    /// <summary>Builtin + external MCP server overview (<see cref="CopilotStore.McpServers"/>) changed.</summary>
    McpServers,
    /// <summary>Account usage summary (<see cref="CopilotStore.Usage"/>) changed.</summary>
    Usage,
    /// <summary>Background work or a task receipt/state (<see cref="CopilotStore.Background"/>,
    /// <see cref="CopilotStore.LastTaskReceipt"/>) changed.</summary>
    Tasks,
    /// <summary>Bot catalogue (<see cref="CopilotStore.Bots"/>) changed.</summary>
    Bots,
    /// <summary>Global search answer (<see cref="CopilotStore.SearchResults"/>) changed.</summary>
    Search,
    /// <summary>Bound folder listing or cached folder rows changed.</summary>
    Folder,
    /// <summary>Pending local device tool calls (<see cref="CopilotStore.PendingDeviceTools"/>) changed.</summary>
    DeviceTools,
}

/// <summary>
/// One <c>device_tool_call</c> control frame waiting for the user's local confirmation.
/// <see cref="RequiresApproval"/> defaults to <c>true</c> when the server omits the flag: a missing
/// flag must never let a client skip the confirmation bar.
/// </summary>
public sealed class PendingDeviceTool
{
    public string CallId { get; init; } = "";
    public string SessionId { get; init; } = "";
    public string ToolName { get; init; } = "";
    public JsonElement? ToolArgs { get; init; }
    public bool RequiresApproval { get; init; } = true;
}

/// <summary>
/// Session / message / send / stop / approval state. UI subscribes to
/// <see cref="Changed"/> and reads the snapshot properties on the UI thread.
/// All mutations happen under <see cref="_lock"/>; async work hops back to the
/// captured synchronization context when present.
/// </summary>
public sealed class CopilotStore : IDisposable
{
    private readonly ICopilotApi _api;
    private readonly AuthManager _auth;
    private readonly DraftStorage _drafts;
    private readonly object _lock = new();
    private readonly SynchronizationContext? _sync;
    private CancellationTokenSource? _streamCts; // Volatile.Read/Write + _lock

    /// <summary>Raised when a stream pump hits an unexpected exception (logged by the Shell).</summary>
    public event Action<Exception>? PumpFaulted;
    private long _streamGeneration;
    // Bit flags drained in one atomic Exchange by the 33ms timer: splitting "StreamTick pending"
    // and "rows dirty" into two ints left a window where a tool event arriving between the two
    // exchanges saw _tickPending==1 (no timer re-arm) while the callback then cleared it, so the
    // row refresh waited for the next event. One word + Or() closes that window.
    private const int TickFlag = 1, RowsFlag = 2;
    private int _tickFlags;
    private System.Threading.Timer? _tickTimer;
    private long _sessionsQuietRequest;
    private long _sessionsEpoch; // explicit Load + local Rename/Delete; guards against stale snapshots
    private long _historyRequest;

    public event Action<StoreEvent>? Changed;

    public CopilotStore(ICopilotApi api, AuthManager auth, DraftStorage? drafts = null)
    {
        _api = api;
        _auth = auth;
        _drafts = drafts ?? new DraftStorage();
        _sync = SynchronizationContext.Current;
        DraftText = _drafts.Get(null);
        _tickTimer = new System.Threading.Timer(_ =>
        {
            if (_disposed) return;
            // Drain both flags in one atomic exchange; a producer that Or()s after this sees 0 and
            // re-arms the timer, so no wakeup can be lost.
            var flags = Interlocked.Exchange(ref _tickFlags, 0);
            if (_disposed) return; // Dispose raced the drain: never raise after dispose
            // Tool rows first (full Messages refresh), then the streaming bubble tick, so the
            // FIFO UI dispatch rebuilds rows before patching the bubble on the same frame.
            if ((flags & RowsFlag) != 0) Raise(StoreEvent.Messages);
            if ((flags & TickFlag) != 0) Raise(StoreEvent.StreamTick);
        }, null, Timeout.Infinite, Timeout.Infinite);
    }

    /// <summary>
    /// Coalesce streaming updates and tool-row refreshes: at most one tick per 33ms (30fps),
    /// matching the macOS RunRegistry 33ms flush. The last delta/tool row always flushes because
    /// the timer fires after it.
    /// </summary>
    private void RaiseStreamTick()
    {
        if (_disposed) return;
        // Arm the timer only when the tick bit was not already set: Or() returns the previous
        // word, which may legitimately carry RowsFlag alone (a tool event just set it).
        if ((Interlocked.Or(ref _tickFlags, TickFlag) & TickFlag) == 0)
        {
            try { _tickTimer?.Change(33, Timeout.Infinite); } catch (ObjectDisposedException) { }
        }
    }

    // MARK: - Snapshot state

    public List<AgentSession> Sessions { get; private set; } = new();
    public List<CopilotMessage> Messages { get; private set; } = new();
    public List<PendingApproval> Approvals { get; private set; } = new();
    public List<PendingQuestion> Questions { get; private set; } = new();
    public List<BackendOption> Backends { get; private set; } = new();
    // Cross-thread scalar state: UI thread, stream pump (thread pool) and the tick timer read/write
    // these without a dispatcher hop, so every field below is backed by Volatile.Read/Write (or an
    // immutable reference swapped atomically) and multi-field state is committed under _lock.
    private string? _activeSessionId;
    public string? ActiveSessionId { get => Volatile.Read(ref _activeSessionId); private set => Volatile.Write(ref _activeSessionId, value); }
    private bool _isStreaming;
    public bool IsStreaming { get => Volatile.Read(ref _isStreaming); private set => Volatile.Write(ref _isStreaming, value); }
    private bool _isLoadingHistory;
    public bool IsLoadingHistory { get => Volatile.Read(ref _isLoadingHistory); private set => Volatile.Write(ref _isLoadingHistory, value); }
    private bool _isSubmitting;
    public bool IsSubmitting { get => Volatile.Read(ref _isSubmitting); private set => Volatile.Write(ref _isSubmitting, value); }
    private string? _lastError;
    public string? LastError { get => Volatile.Read(ref _lastError); private set => Volatile.Write(ref _lastError, value); }
    /// <summary>Alias kept for callers that read the error as a display string (always equals LastError).</summary>
    public string? ErrorMessage => LastError;
    private string _lastTurnOutcome = "";
    /// <summary>How the last streaming turn ended: "done", "error", "cancelled" (empty before any turn).</summary>
    public string LastTurnOutcome { get => Volatile.Read(ref _lastTurnOutcome); private set => Volatile.Write(ref _lastTurnOutcome, value ?? ""); }
    private sealed record ContextUsage(long? Used, long? Total);
    private ContextUsage? _contextUsage;
    public long? ContextUsedTokens => Volatile.Read(ref _contextUsage)?.Used;
    public long? ContextTotalTokens => Volatile.Read(ref _contextUsage)?.Total;
    private string _draftText = "";
    public string DraftText { get => Volatile.Read(ref _draftText); private set => Volatile.Write(ref _draftText, value ?? ""); }
    /// <summary>Currently chosen backend kind (empty = use backend default).</summary>
    public string SelectedBackend { get; private set; } = "";
    /// <summary>Currently chosen model (empty = backend default_model).</summary>
    public string SelectedModel { get; private set; } = "";
    /// <summary>Thinking level (off/low/high/xhigh/max; empty = backend default).</summary>
    public string SelectedThinkingLevel { get; private set; } = "";
    private bool _hasMoreHistory = true;
    public bool HasMoreHistory { get => Volatile.Read(ref _hasMoreHistory); private set => Volatile.Write(ref _hasMoreHistory, value); }
    public List<ScopeOption> ScopeOptions { get; private set; } = new();
    public List<PendingAttachment> PendingAttachments { get; private set; } = new();
    public SessionStats? Stats { get; private set; }

    // MARK: - Mac-parity state (skills / MCP / usage / tasks / bots / search / folder / device tools)
    // Every list/object below is written under _lock and read by the UI through the GetXxxSnapshot
    // helpers, same contract as Sessions/Messages.
    public List<SkillOut> Skills { get; private set; } = new();
    public McpServerListOut McpServers { get; private set; } = new();
    public UsageSummary? Usage { get; private set; }
    public List<AgentBotSummary> Bots { get; private set; } = new();
    public GlobalSearchResult? SearchResults { get; private set; }
    public BackgroundOut? Background { get; private set; }
    public AgentTaskReceipt? LastTaskReceipt { get; private set; }
    public List<WeChatIntakeRecord> WeChatIntakeRecords { get; private set; } = new();
    public int? WeChatIntakeTotal { get; private set; }
    public List<PendingDeviceTool> PendingDeviceTools { get; private set; } = new();
    /// <summary>Last listing returned by <see cref="LoadFolderEntriesAsync"/> (null until loaded).</summary>
    public FolderEntries? FolderListing { get; private set; }
    /// <summary>Lanes picked for the next answer; empty = the single-lane default in <see cref="BuildAgentSpecs"/>.</summary>
    public List<AgentSpec> SelectedAgents { get; private set; } = new();
    // Multi-lane run bookkeeping for the current stream generation: normalized agent kind ->
    // assistant placeholder id (insertion order = spec order) plus each lane's terminal outcome.
    // Empty for single-lane turns, so the single-lane path never consults it.
    private readonly Dictionary<string, string> _laneBubbles = new(StringComparer.Ordinal);
    private readonly List<string> _laneOrder = new();
    private readonly Dictionary<string, string> _laneDone = new(StringComparer.Ordinal);
    private IReadOnlyList<string> _activeLaneAgents = Array.Empty<string>();
    /// <summary>
    /// Agent kinds that took part in this turn's multi-lane answer, in spec order; empty for a
    /// single-lane turn and after a session switch. Kept until the next send so the UI can still
    /// draw the finished lanes' headers.
    /// </summary>
    public IReadOnlyList<string> ActiveLaneAgents => Volatile.Read(ref _activeLaneAgents);
    private sealed record ApprovalModeState(GlobalApprovalMode Mode, bool CriticalProtected);
    private ApprovalModeState _approvalMode = new(GlobalApprovalMode.Ask, true);
    /// <summary>Account-wide approval mode; <c>AllowAll</c> lifts HIGH-risk prompts only (critical stays protected).</summary>
    public GlobalApprovalMode GlobalApprovalMode => Volatile.Read(ref _approvalMode).Mode;
    /// <summary>Server-reported <c>critical_protected</c>: critical operations keep their second confirmation.</summary>
    public bool CriticalProtected => Volatile.Read(ref _approvalMode).CriticalProtected;
    // Per-turn ui_action / ui_snapshot_request / device_tool_call dedupe keys (cleared when a turn starts).
    private readonly HashSet<string> _turnControlIds = new(StringComparer.Ordinal);
    private readonly Dictionary<string, List<FolderFileEntry>> _folderRowsCache = new(StringComparer.Ordinal);
    private bool _isCompacting;
    public bool IsCompacting { get => Volatile.Read(ref _isCompacting); private set => Volatile.Write(ref _isCompacting, value); }
    private int _uploadingCount;
    private volatile bool _disposed;
    private readonly HashSet<string> _inflightDecisions = new(StringComparer.Ordinal);
    private bool _draftDirty;
    public bool IsUploadingAttachment => Volatile.Read(ref _uploadingCount) > 0;
    public string? RegeneratingId { get; private set; }

    private sealed record TurnUsageState(long Output, long Input, long CacheRead, long CacheWrite);
    private TurnUsageState _turnUsage = new(0, 0, 0, 0);
    /// <summary>Latest usage numbers seen this turn (output, input, cache_read, cache_write).</summary>
    public (long Output, long Input, long CacheRead, long CacheWrite) TurnUsage
    {
        get
        {
            var u = Volatile.Read(ref _turnUsage);
            return (u.Output, u.Input, u.CacheRead, u.CacheWrite);
        }
    }

    // Callers hold _lock for the read-modify-write helpers so concurrent updates cannot be lost.
    private void SetContextUsage(long? used, long? total) =>
        Volatile.Write(ref _contextUsage, used is null && total is null ? null : new ContextUsage(used, total));

    private void UpdateContextUsage(long? used, long? total)
    {
        var current = Volatile.Read(ref _contextUsage);
        var nextUsed = used ?? current?.Used;
        var nextTotal = total ?? current?.Total;
        Volatile.Write(ref _contextUsage, nextUsed is null && nextTotal is null ? null : new ContextUsage(nextUsed, nextTotal));
    }

    private void ResetTurnUsage() => Volatile.Write(ref _turnUsage, new TurnUsageState(0, 0, 0, 0));

    private void AddTurnUsage(long output, long input, long cacheRead, long cacheWrite)
    {
        var u = Volatile.Read(ref _turnUsage);
        Volatile.Write(ref _turnUsage, new TurnUsageState(
            u.Output + output, u.Input + input, u.CacheRead + cacheRead, u.CacheWrite + cacheWrite));
    }

    private void ResetSubmitting()
    {
        lock (_lock) IsSubmitting = false;
    }

    // MARK: - Thread-safe snapshots for UI reads

    public IReadOnlyList<AgentSession> GetSessionsSnapshot()
    {
        lock (_lock) return Sessions.ToList();
    }

    public IReadOnlyList<CopilotMessage> GetMessagesSnapshot()
    {
        lock (_lock) return Messages.ToList();
    }

    public IReadOnlyList<PendingApproval> GetApprovalsSnapshot()
    {
        lock (_lock) return Approvals.ToList();
    }

    public IReadOnlyList<PendingQuestion> GetQuestionsSnapshot()
    {
        lock (_lock) return Questions.ToList();
    }

    public IReadOnlyList<PendingAttachment> GetAttachmentsSnapshot()
    {
        lock (_lock) return PendingAttachments.ToList();
    }

    public IReadOnlyList<ScopeOption> GetScopeOptionsSnapshot()
    {
        lock (_lock) return ScopeOptions.ToList();
    }

    public IReadOnlyList<SkillOut> GetSkillsSnapshot()
    {
        lock (_lock) return Skills.ToList();
    }

    /// <summary>Shallow copy so a UI reader never observes a list the store is rebuilding in place.</summary>
    public McpServerListOut GetMcpServersSnapshot()
    {
        lock (_lock)
        {
            return new McpServerListOut
            {
                BuiltinServers = McpServers.BuiltinServers.ToList(),
                ExternalServers = McpServers.ExternalServers.ToList(),
                CanManageFirm = McpServers.CanManageFirm,
            };
        }
    }

    public UsageSummary? GetUsageSnapshot()
    {
        lock (_lock) return Usage;
    }

    public IReadOnlyList<AgentBotSummary> GetBotsSnapshot()
    {
        lock (_lock) return Bots.ToList();
    }

    public GlobalSearchResult? GetSearchResultsSnapshot()
    {
        lock (_lock) return SearchResults;
    }

    public BackgroundOut? GetBackgroundSnapshot()
    {
        lock (_lock) return Background;
    }

    public AgentTaskReceipt? GetTaskReceiptSnapshot()
    {
        lock (_lock) return LastTaskReceipt;
    }

    public IReadOnlyList<WeChatIntakeRecord> GetWeChatIntakeRecordsSnapshot()
    {
        lock (_lock) return WeChatIntakeRecords.ToList();
    }

    public IReadOnlyList<PendingDeviceTool> GetPendingDeviceToolsSnapshot()
    {
        lock (_lock) return PendingDeviceTools.ToList();
    }

    public FolderEntries? GetFolderListingSnapshot()
    {
        lock (_lock) return FolderListing;
    }

    public IReadOnlyList<AgentSpec> GetSelectedAgentsSnapshot()
    {
        lock (_lock) return SelectedAgents.ToList();
    }

    // MARK: - Multi-lane lanes

    /// <summary>Clears the lane map: no lanes left over from a previous turn or session.</summary>
    private void ResetLanesLocked()
    {
        _laneBubbles.Clear();
        _laneOrder.Clear();
        _laneDone.Clear();
        Volatile.Write(ref _activeLaneAgents, Array.Empty<string>());
    }

    /// <summary>
    /// Effective lanes for one send: explicit caller specs win, a null list falls back to the
    /// composer picks (<see cref="BuildAgentSpecs"/>). Only 2+ distinct kinds (whitespace trimmed,
    /// first wins — backend <c>normalize_agents</c> dedupes the same way) run multi-lane; anything
    /// below returns an empty list so the single-lane path and its wire body stay byte-identical.
    /// </summary>
    private List<AgentSpec> ResolveMultiLaneSpecs(IReadOnlyList<AgentSpec>? agents)
    {
        var source = agents ?? BuildAgentSpecs();
        if (source == null || source.Count < 2) return new List<AgentSpec>();
        var specs = new List<AgentSpec>();
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var spec in source)
        {
            var kind = LaneText.Trim(spec.Kind);
            if (kind == null || !seen.Add(kind)) continue;
            specs.Add(new AgentSpec
            {
                Kind = kind,
                Model = LaneText.Trim(spec.Model),
                ThinkingLevel = LaneText.Trim(spec.ThinkingLevel),
            });
        }
        return specs.Count >= 2 ? specs : new List<AgentSpec>();
    }

    /// <summary>
    /// Multi-lane frames that carry no lane and still apply: turn-level control/cards plus the
    /// tool rows, which are keyed by <c>tool_call_id</c> and never by a lane bubble. Every other
    /// lane-less frame (delta / thinking / citations) is dropped instead of guessing a lane.
    /// </summary>
    private static bool AppliesWithoutLane(string eventType) =>
        eventType is "meta" or "activity" or "usage" or "compaction" or "approval_request"
            or "question_request" or "error" or "done" or "tool_call" or "tool_result"
            or "tool_cancelled" or "ui_action" or "ui_snapshot_request" or "device_tool_call";

    /// <summary>Wire finish reason -> turn outcome, same vocabulary as <see cref="LastTurnOutcome"/>.</summary>
    private static string OutcomeOf(string? finishReason) => (finishReason ?? "").ToLowerInvariant() switch
    {
        "cancelled" or "canceled" => "cancelled",
        "error" or "failed" => "error",
        _ => "done",
    };

    /// <summary>
    /// Folds the lanes' outcomes into one turn outcome: any failed lane makes the turn "error",
    /// otherwise any stopped lane makes it "cancelled", otherwise it completed (macOS
    /// <c>run.phase</c> severity: failed / cancelled / completed).
    /// </summary>
    private static string FoldLaneOutcomes(IEnumerable<string> outcomes)
    {
        var folded = "done";
        foreach (var outcome in outcomes)
        {
            if (outcome == "error") return "error";
            if (outcome == "cancelled") folded = "cancelled";
        }
        return folded;
    }

    /// <summary>
    /// One lane's terminal outcome: the done frame's finish reason, upgraded to "error" when the
    /// lane's bubble already carries a failure from an earlier error frame (macOS
    /// <c>run.failed.contains(lane)</c>).
    /// </summary>
    private string LaneOutcomeLocked(string? laneBubbleId, string? finishReason)
    {
        var outcome = OutcomeOf(finishReason);
        if (outcome != "done" || laneBubbleId is null) return outcome;
        var bubble = Messages.FirstOrDefault(m => m.Id == laneBubbleId);
        return bubble?.Failed == true ? "error" : outcome;
    }

    /// <summary>
    /// Closes every lane bubble still streaming when the server ends the turn with a lane-less
    /// <c>done</c>: the authoritative per-lane ids and counts are reloaded from history.
    /// </summary>
    private void CloseRemainingLanesLocked(AgentStreamEvent evt)
    {
        foreach (var bubbleId in _laneBubbles.Values)
        {
            var msg = Messages.FirstOrDefault(m => m.Id == bubbleId);
            if (msg is null || !msg.Streaming) continue;
            msg.Streaming = false;
            msg.ThinkingDone = true;
            msg.SealStreamingText();
            msg.FinishReason ??= evt.FinishReason ?? "ok";
            if (evt.ContextUsedTokens is { } used) msg.ContextUsedTokens = used;
            if (evt.ContextTotalTokens is { } total) msg.ContextTotalTokens = total;
        }
    }

    // MARK: - Sync helpers

    private void Raise(StoreEvent evt)
    {
        // Disposed stores never surface events: closes the window between the timer callback's
        // _disposed check and its Raise call (Dispose can run on another thread in between).
        if (_disposed) return;
        if (_sync != null) _sync.Post(_ => { if (!_disposed) Changed?.Invoke(evt); }, null);
        else Changed?.Invoke(evt);
    }

    private void SetError(string? message, string? code = null)
    {
        // ErrorMessage is a computed alias of LastError so the two can never diverge mid-read.
        LastError = message;
        _ = code;
    }

    public void DismissError() => LastError = null;

    public void SetDraftText(string text)
    {
        if (_disposed) return; // a disposed store's in-flight continuation must not touch the shared draft file
        DraftText = text ?? "";
        // Defer disk writes: the composer calls this on every keystroke. FlushDraft persists the
        // latest text (debounced timer in the shell, plus session switch / send / close / dispose).
        _draftDirty = true;
    }

    /// <summary>Persists the current composer draft if it changed since the last flush.</summary>
    public void FlushDraft()
    {
        if (_disposed || !_draftDirty) return;
        _draftDirty = false;
        _drafts.Set(ActiveSessionId, DraftText);
    }

    public string GetDraftForSession(string? sessionId) => _drafts.Get(sessionId);

    public async Task<PendingAttachment?> UploadAttachmentAsync(string filename, string mime, byte[] data, CancellationToken ct = default)
    {
        if (data.Length == 0 || _disposed) return null;
        lock (_lock)
        {
            // Same lock as SendAsync's gate: upload-in-flight and send are mutually exclusive.
            // Interlocked (not ++): the finally below decrements outside the lock.
            Interlocked.Increment(ref _uploadingCount);
        }
        Raise(StoreEvent.Status);
        try
        {
            var sessionId = ActiveSessionId;
            if (string.IsNullOrEmpty(sessionId))
            {
                var created = await _api.CreateSessionAsync("", null, SessionScope.Chat(), ct);
                if (_disposed) return null;
                sessionId = created.SessionId;
                if (string.IsNullOrEmpty(sessionId)) return null;
                bool switched;
                lock (_lock)
                {
                    if (_disposed) return null;
                    // If the user selected another session while CreateSession was in flight, keep
                    // their selection and abandon this upload (do not overwrite ActiveSessionId).
                    switched = ActiveSessionId != null && ActiveSessionId != sessionId;
                    if (!switched) ActiveSessionId = sessionId;
                }
                if (switched)
                {
                    await LoadSessionsAsync(ct); // keep the created session in the sidebar without selecting it
                    if (!_disposed) Raise(StoreEvent.Sessions);
                    return null;
                }
                await LoadSessionsAsync(ct);
                if (_disposed) return null;
            }
            if (string.IsNullOrEmpty(sessionId)) return null;

            var receipt = await _api.UploadAttachmentAsync(sessionId, filename, mime, data, ct);
            if (_disposed) return null;
            var item = new PendingAttachment
            {
                AttachmentId = receipt.AttachmentId,
                Filename = string.IsNullOrEmpty(receipt.Filename) ? filename : receipt.Filename,
                Size = receipt.Size > 0 ? receipt.Size : data.Length,
                Mime = string.IsNullOrEmpty(receipt.Mime) ? mime : receipt.Mime,
            };
            lock (_lock)
            {
                // Re-check under the same lock that appends: a session switch racing the receipt
                // must never leak an old-session attachment into the new session's composer.
                if (_disposed || sessionId != ActiveSessionId) return null;
                PendingAttachments.Add(item);
            }
            Raise(StoreEvent.Attachments);
            return item;
        }
        catch (FachuanException e)
        {
            if (!_disposed)
            {
                SetError(e.Message);
                Raise(StoreEvent.Error);
            }
            return null;
        }
        finally
        {
            Interlocked.Decrement(ref _uploadingCount);
            if (!_disposed) Raise(StoreEvent.Status);
        }
    }

    public void RemoveAttachment(string attachmentId)
    {
        lock (_lock)
        {
            PendingAttachments = PendingAttachments.Where(a => a.AttachmentId != attachmentId).ToList();
        }
        Raise(StoreEvent.Attachments);
    }

    public void ClearAttachments()
    {
        lock (_lock)
        {
            if (PendingAttachments.Count == 0) return;
            PendingAttachments = new List<PendingAttachment>();
        }
        Raise(StoreEvent.Attachments);
    }

    // MARK: - Sessions

    /// <summary>
    /// Best-effort session list refresh (e.g. to pick up the auto-generated title after the first
    /// turn). Never sets LastError / raises Error: a failed refresh must not disturb a just-finished
    /// answer. Does not bump _sessionsEpoch, so it can never drop an explicit LoadSessionsAsync;
    /// an explicit load or local rename/delete drops an in-flight quiet snapshot instead.
    /// </summary>
    public async Task RefreshSessionsQuietAsync(CancellationToken ct = default)
    {
        long request, epoch;
        lock (_lock)
        {
            request = Interlocked.Increment(ref _sessionsQuietRequest);
            epoch = Interlocked.Read(ref _sessionsEpoch);
        }
        try
        {
            var sessions = await _api.ListSessionsAsync(null, ct);
            if (_disposed) return;
            lock (_lock)
            {
                if (_disposed || request != Interlocked.Read(ref _sessionsQuietRequest) ||
                    epoch != Interlocked.Read(ref _sessionsEpoch)) return;
                Sessions = sessions;
            }
            Raise(StoreEvent.Sessions);
        }
        catch (Exception)
        {
            // Title refresh is an enhancement; stay silent on failure.
        }
    }

    public async Task LoadSessionsAsync(CancellationToken ct = default)
    {
        long epoch;
        lock (_lock)
        {
            epoch = Interlocked.Increment(ref _sessionsEpoch);
        }
        try
        {
            var sessions = await _api.ListSessionsAsync(null, ct);
            if (_disposed) return;
            lock (_lock)
            {
                if (_disposed || epoch != Interlocked.Read(ref _sessionsEpoch)) return;
                Sessions = sessions;
            }
            Raise(StoreEvent.Sessions);
        }
        catch (FachuanException e)
        {
            // A stale load (superseded by a newer load, rename or delete) must not pop an error bar
            // for a list the user already replaced. Re-check under the commit lock so a bump that
            // lands between the await and here is observed.
            lock (_lock)
            {
                if (_disposed || epoch != Interlocked.Read(ref _sessionsEpoch)) return;
                SetError(e.Message);
            }
            Raise(StoreEvent.Error);
        }
    }

    public async Task SelectSessionAsync(string sessionId, CancellationToken ct = default)
    {
        if (string.IsNullOrEmpty(sessionId) || _disposed) return;
        // Always persist any pending draft first: a same-session reload (Reload button / duplicate
        // click) must not overwrite the in-memory dirty draft with the older on-disk copy.
        FlushDraft();
        CancellationTokenSource? orphan = null;
        long request;
        lock (_lock)
        {
            if (_disposed) return;
            var previous = ActiveSessionId;
            if (previous == sessionId && IsStreaming)
            {
                // Reloading the session that is currently streaming would clear Messages and orphan the
                // live bubble (old pump would keep streaming into nothing, then announce completion).
                // Defer the reload until the turn ends instead of destroying the in-flight answer.
                return;
            }
            if (previous != sessionId)
            {
                // Always bump the generation on a real switch (even if the done frame already
                // cleared IsStreaming but the old pump's finally hasn't run yet): otherwise that
                // finally would still match and raise StreamFinished (toast/announcement) for the
                // NEW session. The bump and the ActiveSessionId write share this lock with Send's
                // commit, so a send racing a switch either commits before the switch (and is
                // cancelled/cleared here) or observes the new session id and aborts instead of
                // mixing transcripts. Cancel the local read so the pump, HttpClient response and
                // linked CTS are released promptly; _streamCts is cleared so StopAsync/Dispose
                // never touch a newer stream.
                Interlocked.Increment(ref _streamGeneration);
                orphan = Volatile.Read(ref _streamCts);
                Volatile.Write(ref _streamCts, null);
                IsStreaming = false;
                Interlocked.And(ref _tickFlags, ~RowsFlag);
            }
            // Bump the history request under the SAME lock that resets the transcript: any
            // in-flight history/older-page continuation is invalidated before this method yields
            // or raises, so it can never commit a stale page into the fresh session state.
            request = Interlocked.Increment(ref _historyRequest);
            ActiveSessionId = sessionId;
            Messages = new List<CopilotMessage>();
            Approvals = new List<PendingApproval>();
            Questions = new List<PendingQuestion>();
            PendingAttachments = new List<PendingAttachment>();
            PendingDeviceTools = new List<PendingDeviceTool>();
            _turnControlIds.Clear();
            // Lane ids point at bubbles of the session being left: a stale pump must never find
            // them, and the new session starts single-lane.
            ResetLanesLocked();
            _folderRowsCache.Clear();
            Background = null;
            FolderListing = null;
            SetContextUsage(null, null);
            Stats = null; // stats belong to the previous session
            HasMoreHistory = true;
            IsLoadingHistory = true;
        }
        try { orphan?.Cancel(); } catch (ObjectDisposedException) { }
        SetError(null); // switching sessions must not carry the previous session's error banner
        DraftText = _drafts.Get(sessionId);
        _draftDirty = false;
        Raise(StoreEvent.Messages);
        Raise(StoreEvent.Attachments);
        Raise(StoreEvent.Status);

        try
        {
            var rows = await _api.FetchHistoryAsync(sessionId, 200, null, ct);
            if (_disposed) return;
            lock (_lock)
            {
                // Re-check under the same lock that commits: a newer selection / reload must win
                // even if it ran between the pre-check and acquiring this lock.
                if (request != Interlocked.Read(ref _historyRequest) || ActiveSessionId != sessionId) return;
                var fresh = Transcript.HistoryToMessages(rows);
                // A send started while history was loading already appended bubbles (ServerId == null
                // for pending, non-null once the done frame assigns MessageId): keep every local
                // message whose ServerId is not in the fetched transcript, appended at the tail.
                var fetchedIds = fresh.Where(m => m.ServerId != null).Select(m => m.ServerId!.Value).ToHashSet();
                var local = Messages.Where(m => m.ServerId == null || !fetchedIds.Contains(m.ServerId.Value)).ToList();
                if (local.Count > 0)
                {
                    fresh.AddRange(local);
                }
                Messages = fresh;
                HasMoreHistory = rows.Count >= 200;
                var session = Sessions.FirstOrDefault(x => x.SessionId == sessionId);
                if (session != null)
                {
                    if (string.IsNullOrEmpty(SelectedBackend) && !string.IsNullOrEmpty(session.AgentKind))
                        SelectedBackend = session.AgentKind;
                    if (string.IsNullOrEmpty(SelectedModel) && !string.IsNullOrEmpty(session.LlmModel))
                        SelectedModel = session.LlmModel;
                }
                if (Messages.Count > 0)
                {
                    var last = Messages.LastOrDefault(m => m.Role == MessageRole.Assistant);
                    if (last != null)
                    {
                        SetContextUsage(last.ContextUsedTokens, last.ContextTotalTokens);
                    }
                }
                IsLoadingHistory = false;
            }
            Raise(StoreEvent.Messages);
            Raise(StoreEvent.Backends);
            _ = LoadPendingAsync(ct);
            // Best-effort stats refresh: the status row reads Stats.ContextPercent, which was
            // never populated because nothing called RefreshStatsAsync.
            _ = RefreshStatsAsync(ct);
        }
        catch (FachuanException e)
        {
            if (_disposed || request != Interlocked.Read(ref _historyRequest)) return; // superseded by a newer selection
            lock (_lock)
            {
                if (request != Interlocked.Read(ref _historyRequest) || ActiveSessionId != sessionId) return;
                IsLoadingHistory = false;
            }
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
        catch (OperationCanceledException)
        {
            if (_disposed || request != Interlocked.Read(ref _historyRequest)) return;
            lock (_lock)
            {
                if (request != Interlocked.Read(ref _historyRequest) || ActiveSessionId != sessionId) return;
                IsLoadingHistory = false;
            }
            Raise(StoreEvent.Status); // let the status row leave "加载中…"
        }
        catch (Exception e)
        {
            if (_disposed || request != Interlocked.Read(ref _historyRequest)) return;
            lock (_lock)
            {
                if (request != Interlocked.Read(ref _historyRequest) || ActiveSessionId != sessionId) return;
                IsLoadingHistory = false;
            }
            SetError("内部错误，请重试");
            try { PumpFaulted?.Invoke(e); } catch (Exception) { }
            Raise(StoreEvent.Error);
        }
    }

    public async Task LoadOlderHistoryAsync(CancellationToken ct = default)
    {
        string? sessionId;
        long? firstId;
        long request;
        lock (_lock)
        {
            if (_disposed || IsLoadingHistory) return;
            sessionId = ActiveSessionId;
            if (string.IsNullOrEmpty(sessionId) || !HasMoreHistory) return;
            firstId = Messages.FirstOrDefault(m => m.ServerId != null)?.ServerId;
            if (firstId == null)
            {
                HasMoreHistory = false;
                return;
            }
            IsLoadingHistory = true;
            // Snapshot the history-request generation under the same lock that reads Messages:
            // SelectSessionAsync bumps it under this lock, so a same-session re-select (s1→s2→s1
            // or Ctrl+R) invalidates this page before any await below.
            request = Interlocked.Read(ref _historyRequest);
        }
        // Status-only: RenderStatus reads IsLoadingHistory; raising Messages here would rebuild the
        // whole message list twice per page (start + finally) for no visual change.
        Raise(StoreEvent.Status);
        try
        {
            var rows = await _api.FetchHistoryAsync(sessionId, 200, firstId, ct);
            if (_disposed) return;
            lock (_lock)
            {
                // Re-check under the lock that commits: a session switch / reload running between
                // this page's pre-lock check and here must never see the old page merged in.
                if (request != Interlocked.Read(ref _historyRequest) || ActiveSessionId != sessionId) return;
                var older = Transcript.HistoryToMessages(rows);
                var existingIds = Messages.Where(m => m.ServerId != null).Select(m => m.ServerId!.Value).ToHashSet();
                var merged = older.Where(m => m.ServerId == null || !existingIds.Contains(m.ServerId.Value)).ToList();
                merged.AddRange(Messages);
                Messages = merged;
                HasMoreHistory = rows.Count >= 200;
                IsLoadingHistory = false;
            }
            Raise(StoreEvent.Messages);
        }
        catch (FachuanException e)
        {
            // A stale page (switched session, or same session reloaded meanwhile) must not surface
            // on the newer/refreshed session.
            if (_disposed) return;
            lock (_lock)
            {
                if (request != Interlocked.Read(ref _historyRequest) || ActiveSessionId != sessionId) return;
                IsLoadingHistory = false;
            }
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
        finally
        {
            // Only the still-current load owns the shared loading flag; a stale page finishing
            // after a switch or reload must not clear the new spinner or rebuild its list.
            if (!_disposed)
            {
                bool current;
                lock (_lock) current = request == Interlocked.Read(ref _historyRequest) && ActiveSessionId == sessionId && IsLoadingHistory;
                if (current)
                {
                    lock (_lock) { if (request == Interlocked.Read(ref _historyRequest) && ActiveSessionId == sessionId) IsLoadingHistory = false; }
                    Raise(StoreEvent.Status);
                }
            }
        }
    }

    public async Task<AgentSession?> CreateSessionAsync(string? title = null, string? agentKind = null,
        SessionScope? scope = null, CancellationToken ct = default)
    {
        try
        {
            var wasNewSession = string.IsNullOrEmpty(ActiveSessionId);
            FlushDraft();
            var pendingNewDraft = wasNewSession ? _drafts.Get(null) : "";
            var session = await _api.CreateSessionAsync(title ?? "", agentKind, scope ?? SessionScope.Chat(), ct);
            if (_disposed) return null;
            await LoadSessionsAsync(ct);
            if (_disposed) return null;
            if (!string.IsNullOrEmpty(session.SessionId))
            {
                if (wasNewSession && pendingNewDraft.Length > 0)
                {
                    // Keep what the user already typed: move the no-session draft to the new id.
                    _drafts.Set(session.SessionId, pendingNewDraft);
                    _drafts.Clear(null);
                }
                await SelectSessionAsync(session.SessionId, ct);
            }
            return session;
        }
        catch (FachuanException e)
        {
            if (_disposed) return null;
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return null;
        }
    }

    public async Task RenameSessionAsync(string sessionId, string title, CancellationToken ct = default)
    {
        try
        {
            var updated = await _api.RenameSessionAsync(sessionId, title, ct);
            lock (_lock)
            {
                Interlocked.Increment(ref _sessionsEpoch);
                for (var i = 0; i < Sessions.Count; i++)
                {
                    if (Sessions[i].SessionId == sessionId)
                    {
                        Sessions[i] = updated;
                        break;
                    }
                }
            }
            Raise(StoreEvent.Sessions);
        }
        catch (FachuanException e)
        {
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
    }

    public async Task DeleteSessionAsync(string sessionId, CancellationToken ct = default)
    {
        try
        {
            await _api.DeleteSessionAsync(sessionId, ct);
            if (_disposed) return;
            lock (_lock)
            {
                Interlocked.Increment(ref _sessionsEpoch);
                Sessions = Sessions.Where(s => s.SessionId != sessionId).ToList();
            }
            if (ActiveSessionId == sessionId)
            {
                _draftDirty = false;
                _drafts.Clear(sessionId);
                string? nextId;
                CancellationTokenSource? orphan = null;
                lock (_lock)
                {
                    // Deleting the active session is a session switch: fence the old pump and clear
                    // IsStreaming here instead of leaving it orphaned on the deleted session (a
                    // same-id defer in SelectSessionAsync below would otherwise never run). All
                    // writes share Send/Select's lock so the old pump can never commit afterwards.
                    Interlocked.Increment(ref _streamGeneration);
                    orphan = Volatile.Read(ref _streamCts);
                    Volatile.Write(ref _streamCts, null);
                    IsStreaming = false;
                    Interlocked.And(ref _tickFlags, ~RowsFlag);
                    nextId = Sessions.FirstOrDefault()?.SessionId;
                    // Same lock as ActiveSessionId/Messages: invalidate any in-flight history or
                    // older-page request for the deleted session and clear the loading flags it
                    // would otherwise leave stuck (e.g. deleting the last session left the spinner
                    // true forever).
                    Interlocked.Increment(ref _historyRequest);
                    IsLoadingHistory = false;
                    HasMoreHistory = true;
                    ActiveSessionId = nextId;
                    Messages = new List<CopilotMessage>();
                    Approvals = new List<PendingApproval>();
                    Questions = new List<PendingQuestion>();
                    PendingAttachments = new List<PendingAttachment>();
                    PendingDeviceTools = new List<PendingDeviceTool>();
                    _turnControlIds.Clear();
                    _folderRowsCache.Clear();
                    Background = null;
                    FolderListing = null;
                    SetContextUsage(null, null);
                }
                try { orphan?.Cancel(); } catch (ObjectDisposedException) { }
                if (nextId != null)
                {
                    await SelectSessionAsync(nextId, ct);
                }
                else
                {
                    // No session left: drop the deleted session's text from the composer too.
                    DraftText = "";
                }
                Raise(StoreEvent.Attachments);
                Raise(StoreEvent.Approvals);
                Raise(StoreEvent.Questions);
            }
            else
            {
                // Deleting a background session should not leave its draft behind on disk.
                _drafts.Clear(sessionId);
            }
            Raise(StoreEvent.Sessions);
            Raise(StoreEvent.Messages);
        }
        catch (FachuanException e)
        {
            if (_disposed) return;
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
    }

    public async Task LoadBackendsAsync(CancellationToken ct = default)
    {
        try
        {
            var backends = await _api.FetchBackendsAsync(ct);
            lock (_lock)
            {
                Backends = backends;
                var firstAvailable = backends.FirstOrDefault(b => b.Available);
                if (firstAvailable != null)
                {
                    if (string.IsNullOrEmpty(SelectedBackend)) SelectedBackend = firstAvailable.Kind;
                    if (string.IsNullOrEmpty(SelectedModel)) SelectedModel = firstAvailable.DefaultModel ?? "";
                }
            }
            Raise(StoreEvent.Backends);
        }
        catch (FachuanException)
        {
            // Backend list failure is non-fatal; sending still uses defaults.
        }
    }

    /// <summary>
    /// Re-applies persisted preferences after the backend list has loaded. Unknown/unavailable
    /// backends, models or thinking levels fall back to the existing defaults so a removed
    /// gateway option never breaks sending.
    /// </summary>
    public void ApplySavedPreferences(string? backend, string? model, string? thinking)
    {
        var b = Backends.FirstOrDefault(x => x.Available && x.Kind == backend);
        if (b == null) return;
        SelectedBackend = b.Kind;
        SelectedModel = model is { Length: > 0 } && (model == b.DefaultModel || b.Models.Contains(model))
            ? model
            : (b.DefaultModel ?? "");
        SelectedThinkingLevel = thinking is { Length: > 0 }
            && (b.ThinkingLevels.Count == 0 || b.ThinkingLevels.Contains(thinking))
            ? thinking
            : "";
        Raise(StoreEvent.Backends);
    }

    /// <summary>
    /// Change the backend for the next turn. Mirrors macOS <c>selectBackend</c>:
    /// reset the model to the backend's default and drop a thinking level the new
    /// backend does not support (some gateways reject e.g. <c>medium</c> with 400).
    /// </summary>
    public void SelectBackend(string kind)
    {
        ClearSelectedAgents();
        SelectedBackend = kind ?? "";
        var backend = Backends.FirstOrDefault(b => b.Kind == SelectedBackend);
        if (backend != null)
        {
            SelectedModel = backend.DefaultModel ?? "";
            if (SelectedThinkingLevel.Length > 0
                && backend.ThinkingLevels.Count > 0
                && !backend.ThinkingLevels.Contains(SelectedThinkingLevel))
            {
                SelectedThinkingLevel = "";
            }
        }
        Raise(StoreEvent.Backends);
    }

    /// <summary>Change the model for the next turn. Empty string = backend default.</summary>
    public void SelectModel(string model)
    {
        ClearSelectedAgents();
        SelectedModel = model ?? "";
        Raise(StoreEvent.Backends);
    }

    /// <summary>
    /// The single-lane pickers (<see cref="SelectBackend"/>, <see cref="SelectModel"/>,
    /// <see cref="SelectThinkingLevel"/>) and the multi-lane picks are mutually exclusive: using a
    /// single-lane picker drops <see cref="SelectedAgents"/> so the next send is one lane again.
    /// <see cref="SetSelectedAgents"/> leaves the single-lane picks alone, so clearing the
    /// multi-lane picks returns to the user's previous single-lane choice.
    /// </summary>
    private void ClearSelectedAgents()
    {
        lock (_lock)
        {
            if (SelectedAgents.Count > 0) SelectedAgents = new List<AgentSpec>();
        }
    }

    /// <summary>Change the thinking level; unsupported levels are ignored (macOS parity).</summary>
    public void SelectThinkingLevel(string level)
    {
        ClearSelectedAgents();
        var backend = Backends.FirstOrDefault(b => b.Kind == SelectedBackend);
        if (backend != null && level.Length > 0 && backend.ThinkingLevels.Count > 0
            && !backend.ThinkingLevels.Contains(level))
        {
            SelectedThinkingLevel = "";
            Raise(StoreEvent.Backends);
            return;
        }
        SelectedThinkingLevel = level ?? "";
        Raise(StoreEvent.Backends);
    }

    /// <summary>
    /// Agent specs for the next send, mirroring macOS <c>agentSpecs</c>: explicit multi-lane picks
    /// win; with none selected the existing single-lane (backend / model / thinking) spec is
    /// returned unchanged, so the one-lane wire body stays byte-identical.
    /// </summary>
    public IReadOnlyList<AgentSpec>? BuildAgentSpecs()
    {
        List<AgentSpec> selected;
        lock (_lock) selected = SelectedAgents.ToList();
        if (selected.Count > 0) return selected;
        if (string.IsNullOrEmpty(SelectedBackend)) return null;
        var spec = new AgentSpec { Kind = SelectedBackend };
        if (SelectedModel.Length > 0) spec.Model = SelectedModel;
        if (SelectedThinkingLevel.Length > 0) spec.ThinkingLevel = SelectedThinkingLevel;
        return new[] { spec };
    }

    /// <summary>
    /// Replaces the lanes picked for the next answer (empty/null clears back to the single-lane
    /// default). Specs are copied so a caller editing its own list cannot mutate store state.
    /// The single-lane picks (backend / model / thinking) are left untouched, so clearing the
    /// multi-lane picks returns to the previous single-lane choice.
    /// </summary>
    public void SetSelectedAgents(IReadOnlyList<AgentSpec>? agents)
    {
        lock (_lock)
        {
            SelectedAgents = agents == null
                ? new List<AgentSpec>()
                : agents
                    .Where(a => !string.IsNullOrEmpty(a.Kind))
                    .Select(a => new AgentSpec { Kind = a.Kind, Model = a.Model, ThinkingLevel = a.ThinkingLevel })
                    .ToList();
        }
        Raise(StoreEvent.Backends);
    }

    // MARK: - Pending approvals / questions

    public async Task LoadPendingAsync(CancellationToken ct = default)
    {
        try
        {
            var approvals = await _api.PendingApprovalsAsync(ct);
            var questions = await _api.PendingQuestionsAsync(ct);
            lock (_lock)
            {
                if (_disposed) return; // disposed while the pull was in flight: do not commit state
                // Read active under the lock that commits (Select switches + clears cards here).
                var active = ActiveSessionId;
                // Keep cards delivered by the live SSE stream while this pull was in flight: merge
                // the snapshot with any existing pending ids instead of replacing them.
                var fetchedApprovals = approvals.Where(a => active == null || a.SessionId == null || a.SessionId == active).ToList();
                var fetchedIds = fetchedApprovals.Select(a => a.ApprovalId).ToHashSet(StringComparer.Ordinal);
                fetchedApprovals.AddRange(Approvals.Where(a => !fetchedIds.Contains(a.ApprovalId)));
                Approvals = fetchedApprovals;

                var fetchedQuestions = questions.Where(q => active == null || q.SessionId == active).ToList();
                var fetchedQuestionIds = fetchedQuestions.Select(q => q.QuestionId).ToHashSet(StringComparer.Ordinal);
                fetchedQuestions.AddRange(Questions.Where(q => !fetchedQuestionIds.Contains(q.QuestionId)));
                Questions = fetchedQuestions;
            }
            Raise(StoreEvent.Approvals);
            Raise(StoreEvent.Questions);
        }
        catch (FachuanException)
        {
            // Pending pull is best-effort; the stream still delivers live cards.
        }
        catch (Exception e)
        {
            // Fire-and-forget caller: never let an unexpected failure become an unobserved task.
            try { PumpFaulted?.Invoke(e); } catch (Exception) { }
        }
    }

    public async Task ApproveAsync(string approvalId, bool approved, string? reason, CancellationToken ct = default)
    {
        string? sessionId;
        lock (_lock)
        {
            // A stale card / duplicate click after the approval was already removed must not call
            // the API again; in-flight de-dup handles concurrent double submits.
            if (!Approvals.Any(a => a.ApprovalId == approvalId)) return;
            if (!_inflightDecisions.Add("a:" + approvalId)) return; // double-click / duplicate submit
            sessionId = ActiveSessionId;
        }
        try
        {
            var result = await _api.DecideApprovalAsync(approvalId, approved, reason, ct);
            if (!result.Success)
            {
                if (_disposed || ActiveSessionId != sessionId) return; // stale failure after switch/dispose
                SetError(result.Error ?? "审批失败");
                Raise(StoreEvent.Error);
                return;
            }
            lock (_lock)
            {
                Approvals = Approvals.Where(a => a.ApprovalId != approvalId).ToList();
            }
            Raise(StoreEvent.Approvals);
        }
        catch (FachuanException e)
        {
            if (_disposed || ActiveSessionId != sessionId) return;
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
        finally
        {
            lock (_lock) _inflightDecisions.Remove("a:" + approvalId);
        }
    }

    public async Task AnswerAsync(string questionId, IReadOnlyList<QuestionAnswerItem> answers, bool skipped, CancellationToken ct = default)
    {
        string? sessionId;
        lock (_lock)
        {
            if (!Questions.Any(q => q.QuestionId == questionId)) return;
            if (!_inflightDecisions.Add("q:" + questionId)) return; // double-click / duplicate submit
            sessionId = ActiveSessionId;
        }
        try
        {
            var result = await _api.AnswerQuestionAsync(questionId, answers, skipped, ct);
            if (!result.Success)
            {
                if (_disposed || ActiveSessionId != sessionId) return; // stale failure after switch/dispose
                SetError(result.Error ?? "提交失败");
                Raise(StoreEvent.Error);
                return;
            }
            lock (_lock)
            {
                Questions = Questions.Where(q => q.QuestionId != questionId).ToList();
            }
            Raise(StoreEvent.Questions);
        }
        catch (FachuanException e)
        {
            if (_disposed || ActiveSessionId != sessionId) return;
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
        finally
        {
            lock (_lock) _inflightDecisions.Remove("q:" + questionId);
        }
    }

    public async Task RateAsync(long messageId, string rating, CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (_disposed) return;
        try
        {
            await _api.RateMessageAsync(messageId, rating, ct);
            lock (_lock)
            {
                if (_disposed) return; // disposed while the request was in flight: do not mutate state
                var msg = Messages.FirstOrDefault(m => m.ServerId == messageId);
                if (msg != null) msg.Rating = rating == "none" ? null : rating;
            }
            Raise(StoreEvent.Messages);
        }
        catch (FachuanException e)
        {
            if (_disposed || ActiveSessionId != sessionId) return;
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
    }

    // MARK: - Send / stream / stop

    // Wire format is LF-only; WinUI TextBox.Text separates lines with a bare '\r'.
    private static string NormalizeWireText(string text) =>
        text.Replace("\r\n", "\n").Replace('\r', '\n').Trim();

    public async Task<bool> SendAsync(string text, IReadOnlyList<AgentSpec>? agents = null, CancellationToken ct = default)
    {
        var trimmed = NormalizeWireText(text);
        List<PendingAttachment> attachments;
        lock (_lock)
        {
            if (_disposed) return false;
            attachments = PendingAttachments.ToList();
            if ((trimmed.Length == 0 && attachments.Count == 0) || IsStreaming || IsSubmitting || IsCompacting || IsUploadingAttachment)
                return false;
            // Atomic check-then-set: two callers racing on SendAsync can never both pass the gate.
            IsSubmitting = true;
        }
        SetError(null);
        try
        {
            var sessionId = ActiveSessionId;
            var createdNewSession = false;
            if (string.IsNullOrEmpty(sessionId))
            {
                var created = await _api.CreateSessionAsync("", null, SessionScope.Chat(), ct);
                if (_disposed) { ResetSubmitting(); return false; }
                sessionId = created.SessionId;
                if (string.IsNullOrEmpty(sessionId)) { ResetSubmitting(); return false; }
                bool switched;
                lock (_lock)
                {
                    if (_disposed) { IsSubmitting = false; return false; }
                    // The user selected another session while CreateSession was awaiting: abandon
                    // this send without overwriting ActiveSessionId or touching that transcript.
                    switched = ActiveSessionId != null && ActiveSessionId != sessionId;
                    if (!switched) ActiveSessionId = sessionId;
                }
                if (switched)
                {
                    ResetSubmitting();
                    await LoadSessionsAsync(ct); // keep the created session visible in the sidebar without selecting it
                    if (!_disposed) Raise(StoreEvent.Sessions);
                    return false;
                }
                createdNewSession = true;
                await LoadSessionsAsync(ct);
                if (!_disposed) Raise(StoreEvent.Sessions);
                if (_disposed) { ResetSubmitting(); return false; }
            }
            if (string.IsNullOrEmpty(sessionId))
            {
                // Never leak IsSubmitting=true: a subsequent send would be silently rejected until restart.
                ResetSubmitting();
                return false;
            }

            var wireText = trimmed;
            foreach (var att in attachments)
            {
                wireText = Transcript.AppendAttachmentBlock(wireText, att.Filename, att.AttachmentId);
            }

            var userMessage = Transcript.UserBubble(Guid.NewGuid().ToString(), wireText);
            userMessage.Streaming = false;
            userMessage.OutboundText = wireText;
            // Multi-lane (2+ distinct kinds): one streaming placeholder per lane, each tagged with
            // its agent kind so the UI can render lane headers. A single lane keeps the exact old
            // shape (one untagged placeholder, caller's agents untouched on the wire).
            var lanes = ResolveMultiLaneSpecs(agents);
            var multiLane = lanes.Count >= 2;
            var placeholders = new List<CopilotMessage>();
            if (multiLane)
            {
                foreach (var spec in lanes)
                {
                    placeholders.Add(new CopilotMessage
                    {
                        Id = Guid.NewGuid().ToString(),
                        Role = MessageRole.Assistant,
                        Streaming = true,
                        CreatedAt = DateTime.Now,
                        AgentKind = spec.Kind,
                        Model = spec.Model,
                    });
                }
            }
            else
            {
                placeholders.Add(new CopilotMessage
                {
                    Id = Guid.NewGuid().ToString(),
                    Role = MessageRole.Assistant,
                    Streaming = true,
                    CreatedAt = DateTime.Now,
                });
            }
            var assistantPlaceholder = placeholders[0];
            var wireAgents = multiLane ? lanes : agents;
            var sendSessionId = sessionId;
            long generation;
            CancellationTokenSource cts;
            lock (_lock)
            {
                if (_disposed || ActiveSessionId != sendSessionId)
                {
                    // A session switch or Dispose raced the awaits above: never append to (or start
                    // streaming into) a session that is no longer active.
                    IsSubmitting = false;
                    return false;
                }
                // This send bumps generation, so a still-running previous pump will early-out in
                // FinishStream without sealing its bubble: release any streaming buffers now.
                foreach (var m in Messages)
                {
                    if (!m.Streaming) continue;
                    // Generation is about to move: this bubble can never receive another delta, so
                    // clear Streaming too (otherwise it keeps rendering as a streaming row until
                    // the new turn's FinishStream sweeps all Streaming messages).
                    m.Streaming = false;
                    m.ThinkingDone = true;
                    m.SealStreamingText();
                }
                ResetLanesLocked();
                if (multiLane)
                {
                    for (var i = 0; i < lanes.Count; i++)
                    {
                        _laneBubbles[lanes[i].Kind] = placeholders[i].Id;
                        _laneOrder.Add(lanes[i].Kind);
                    }
                    Volatile.Write(ref _activeLaneAgents, _laneOrder.ToList());
                }
                Messages.Add(userMessage);
                Messages.AddRange(placeholders);
                PendingAttachments = new List<PendingAttachment>();
                IsSubmitting = false;
                IsStreaming = true;
                LastTurnOutcome = "";
                ResetTurnUsage();
                _turnControlIds.Clear(); // control-frame dedupe is per turn
                Interlocked.And(ref _tickFlags, ~RowsFlag);
                generation = Interlocked.Increment(ref _streamGeneration);
                cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
                Volatile.Write(ref _streamCts, cts);
            }
            if (createdNewSession)
            {
                // The message is being sent: drop any leftover no-session draft so it cannot
                // resurface later on a fresh account or empty session list.
                _drafts.Clear(null);
            }
            DraftText = "";
            _draftDirty = false;
            _drafts.Clear(sendSessionId);
            Raise(StoreEvent.Attachments);
            Raise(StoreEvent.Messages);
            Raise(StoreEvent.StreamStarted);

            var idempotencyKey = Guid.NewGuid().ToString();
            var sendCts = cts;
            _ = Task.Run(async () =>
            {
                await PumpStreamAsync(sendSessionId, wireText, wireAgents, idempotencyKey, assistantPlaceholder.Id, generation, sendCts);
            }, CancellationToken.None);
            return true;
        }
        catch (OperationCanceledException)
        {
            ResetSubmitting();
            return false;
        }
        catch (FachuanException e)
        {
            ResetSubmitting();
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return false;
        }
        catch (Exception e)
        {
            // Any unexpected failure must still release the submit lock.
            ResetSubmitting();
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return false;
        }
    }

    /// <summary>Atomically re-check generation+session and set the terminal outcome only once.</summary>
    private bool TrySetTerminalOutcome(long generation, string sessionId, string outcome)
    {
        lock (_lock)
        {
            if (!IsCurrentStreamLocked(generation, sessionId)) return false;
            if (LastTurnOutcome.Length != 0) return false;
            LastTurnOutcome = outcome;
            return true;
        }
    }

    private bool TrySetErrorOutcome(long generation, string sessionId, string message)
    {
        lock (_lock)
        {
            if (!IsCurrentStreamLocked(generation, sessionId)) return false;
            if (LastTurnOutcome.Length != 0) return false;
            LastTurnOutcome = "error";
            SetError(message);
            return true;
        }
    }

    private bool IsCurrentStreamLocked(long generation, string sessionId) =>
        generation == Interlocked.Read(ref _streamGeneration) && ActiveSessionId == sessionId;

    /// <summary>
    /// Commits the end of a pump under the same lock snapshot checks use. A stale pump (session
    /// switched, replaced or store disposed) must not clear the new stream's flags or CTS.
    /// </summary>
    private bool FinishStream(long generation, string sessionId, CancellationTokenSource cts, out bool rowsDirty)
    {
        lock (_lock)
        {
            if (!IsCurrentStreamLocked(generation, sessionId))
            {
                rowsDirty = false;
                return false;
            }
            // Flush (and clear) any tool-row refresh still waiting on the 33ms tick: cancel / EOF
            // without done must not drop the final tool rows or leave a later timer rebuild.
            var flags = Interlocked.Exchange(ref _tickFlags, 0);
            rowsDirty = (flags & RowsFlag) != 0; // also suppress the trailing StreamTick
            // An error frame (Failed=true) without a trailing done leaves LastTurnOutcome empty;
            // don't misreport it as "cancelled".
            if (LastTurnOutcome.Length == 0)
            {
                var hasFailed = Messages.Any(m => m.Role == MessageRole.Assistant && m.Failed && m.Streaming);
                LastTurnOutcome = hasFailed ? "error" : "cancelled";
            }
            foreach (var msg in Messages)
            {
                if (msg.Streaming)
                {
                    msg.Streaming = false;
                    msg.ThinkingDone = true; // terminal: collapse the "正在思考…" header
                    // Release the streaming StringBuilder (cancelled/error streams never see a done
                    // frame, so without this the buffer would live as long as the message).
                    msg.SealStreamingText();
                    // Only the assistant answer bubble carries a terminal badge: never tag tool rows.
                    if (msg.Role == MessageRole.Assistant && LastTurnOutcome is "cancelled" or "error")
                    {
                        msg.FinishReason ??= LastTurnOutcome;
                        if (LastTurnOutcome == "error") msg.Failed = true;
                    }
                }
            }
            IsStreaming = false;
            if (ReferenceEquals(Volatile.Read(ref _streamCts), cts)) Volatile.Write(ref _streamCts, null);
            return true;
        }
    }

    private async Task PumpStreamAsync(string sessionId, string text, IReadOnlyList<AgentSpec>? agents,
        string idempotencyKey, string bubbleId, long generation, CancellationTokenSource cts)
    {
        try
        {
            await foreach (var frame in _api.SendMessageAsync(sessionId, text, agents, idempotencyKey, cts.Token))
            {
                if (!IsCurrentStreamLocked(generation, sessionId)) return;
                ApplyFrame(frame, sessionId, bubbleId, generation);
            }
        }
        catch (OperationCanceledException)
        {
            // User stopped or navigated: settle the bubble without an error. A done frame may have
            // already set the terminal outcome; never flip a completed turn back to cancelled.
            TrySetTerminalOutcome(generation, sessionId, "cancelled");
        }
        catch (FachuanException e) when (e.Kind == ErrorKind.Cancelled)
        {
            TrySetTerminalOutcome(generation, sessionId, "cancelled");
        }
        catch (FachuanException e)
        {
            if (TrySetErrorOutcome(generation, sessionId, e.Message)) Raise(StoreEvent.Error);
        }
        catch (Exception e)
        {
            // Unexpected pump failure: surface as an error turn (instead of an unobserved task that
            // would be misreported as cancellation) and let the Shell log the exception.
            if (TrySetErrorOutcome(generation, sessionId, "内部错误，请重试"))
            {
                try { PumpFaulted?.Invoke(e); } catch (Exception) { }
                Raise(StoreEvent.Error);
            }
        }
        finally
        {
            cts.Dispose();
            // done frame already raised Messages; only raise StreamFinished here to avoid a
            // duplicate full rebuild at the end of every turn. If tool rows were still waiting
            // on the 33ms tick (cancel/EOF without done), flush their Messages now.
            var finished = FinishStream(generation, sessionId, cts, out var rowsDirty);
            if (finished && rowsDirty) Raise(StoreEvent.Messages);
            if (finished) Raise(StoreEvent.StreamFinished);
        }
    }

    /// <summary>
    /// Applies one SSE frame. The generation + ActiveSessionId re-check and every state write
    /// (bubble, approvals/questions, TurnUsage, context usage, terminal outcome, IsStreaming) happen
    /// under the same _lock critical section, so a frame from a superseded pump can never mutate the
    /// session/stream that replaced it after the pump's outer check. Events are raised after unlock.
    /// </summary>
    private void ApplyFrame(SseFrame frame, string sessionId, string bubbleId, long generation)
    {
        var evt = frame.Event;
        var raiseTick = false;
        var raiseRows = false;
        StoreEvent? raise = null;
        var refreshSessionsAfterRaise = false;
        var refreshStatsAfterRaise = false;
        string? uiActionCallId = null, uiActionOutcome = "", uiActionCode = "", uiActionDetail = "";
        string? snapshotRequestId = null;
        var deviceToolsChanged = false;
        lock (_lock)
        {
            if (!IsCurrentStreamLocked(generation, sessionId)) return;
            if (evt.EventType == "usage")
            {
                var usage = StreamAccumulator.UsageFrom(evt);
                if (usage is { } u) AddTurnUsage(u.Output, u.Input, u.CacheRead, u.CacheWrite);
                return;
            }
            // Multi-lane routing: the lane comes from the frame's agent kind (whitespace trimmed).
            // A frame without an agent only applies when it is turn-level (or a tool row keyed by
            // tool_call_id); a frame naming a lane outside this turn (e.g. the synthesis summary
            // row) is dropped — macOS CopilotStore+Events.accept drops exactly these two cases.
            var multiLane = _laneBubbles.Count > 0;
            string? laneKind = null;
            string? laneBubble = null;
            if (multiLane)
            {
                var agent = LaneText.Trim(evt.Agent);
                if (agent is null)
                {
                    if (!AppliesWithoutLane(evt.EventType)) return;
                }
                else if (_laneBubbles.TryGetValue(agent, out var knownBubble))
                {
                    laneKind = agent;
                    laneBubble = knownBubble;
                }
                else
                {
                    return;
                }
            }
            StreamAccumulator.ApplyToBubble(evt, Messages, multiLane ? laneBubble : bubbleId, null, Approvals, Questions);
            var turnSettled = !multiLane;
            if (evt.EventType == "done")
            {
                if (evt.ContextUsedTokens is not null || evt.ContextTotalTokens is not null)
                    UpdateContextUsage(evt.ContextUsedTokens, evt.ContextTotalTokens);
                if (!multiLane)
                {
                    LastTurnOutcome = OutcomeOf(evt.FinishReason);
                    IsStreaming = false;
                }
                else if (laneKind is not null)
                {
                    // Per-lane terminal: the accumulator already closed just that lane's bubble, so
                    // the other lanes keep streaming and the turn only ends once all lanes are done.
                    _laneDone.TryAdd(laneKind, LaneOutcomeLocked(laneBubble, evt.FinishReason));
                    turnSettled = _laneOrder.Count > 0 && _laneOrder.All(_laneDone.ContainsKey);
                    if (turnSettled)
                    {
                        LastTurnOutcome = FoldLaneOutcomes(_laneDone.Values);
                        IsStreaming = false;
                    }
                }
                else
                {
                    // A lane-less done ends the whole turn: every lane still streaming takes it.
                    foreach (var pair in _laneBubbles) _laneDone.TryAdd(pair.Key, LaneOutcomeLocked(pair.Value, evt.FinishReason));
                    CloseRemainingLanesLocked(evt);
                    LastTurnOutcome = FoldLaneOutcomes(_laneDone.Values);
                    IsStreaming = false;
                    turnSettled = true;
                }
            }
            else if (evt.EventType == "error")
            {
                // R1 F-05: the error frame carries the human-readable reason (backend projects every
                // failure through errors.py). Surface it so the banner + ErrorClassifier action bar
                // open; a bare "本轮未完成 / 生成失败" badge is a dead end.
                if (!string.IsNullOrWhiteSpace(evt.Message)) SetError(evt.Message);
                if (multiLane && laneKind is not null)
                {
                    // Per-lane failure: only this lane's bubble (marked Failed by the accumulator)
                    // is sealed; the other lanes keep streaming (macOS parity).
                    foreach (var m in Messages)
                    {
                        if (m.Streaming && m.Id == laneBubble) m.SealStreamingText();
                    }
                }
                else if (multiLane)
                {
                    // Turn-level error: every lane still streaming fails and the turn stops. Set the
                    // terminal outcome here (not only in FinishStream) so a caller that observes
                    // IsStreaming flip immediately reads the failed outcome, and clear Streaming so
                    // the failed bubbles are not left rendering as in-flight rows.
                    foreach (var m in Messages)
                    {
                        if (m.Role != MessageRole.Assistant || !m.Streaming) continue;
                        m.Failed = true;
                        m.Streaming = false;
                        m.ThinkingDone = true;
                        m.FinishReason ??= "error";
                        m.SealStreamingText();
                    }
                    LastTurnOutcome = "error";
                    IsStreaming = false;
                }
                else
                {
                    IsStreaming = false;
                    // The stream is failing: the pump's FinishStream runs soon, but a SendAsync that
                    // slips in before it would bump generation and skip that seal, so seal here too
                    // (the message stays Streaming so a late delta/error still attaches).
                    foreach (var m in Messages)
                    {
                        if (m.Streaming) m.SealStreamingText();
                    }
                }
            }
            switch (evt.EventType)
            {
                case "delta":
                case "thinking":
                case "citations":
                    // Coalesced: the UI patches the affected bubble only, not the whole transcript.
                    raiseTick = true;
                    break;
                case "tool_call":
                case "tool_result":
                case "tool_cancelled":
                    // Tool rows add or update rows outside the assistant text body; coalesce the
                    // full Messages refresh into the 33ms tick so a burst of tool events triggers
                    // one RenderMessages instead of one per event (w28 M3).
                    Interlocked.Or(ref _tickFlags, RowsFlag);
                    raiseTick = true;
                    break;
                case "approval_request":
                    raise = StoreEvent.Approvals;
                    break;
                case "question_request":
                    raise = StoreEvent.Questions;
                    break;
                case "done":
                    // Terminal frame carries the final transcript including every tool row:
                    // absorb any pending coalesced row refresh so a late timer cannot raise a
                    // second full Messages rebuild after done. A multi-lane turn only refreshes
                    // sessions/stats once every lane is done.
                    Interlocked.And(ref _tickFlags, ~RowsFlag);
                    raise = StoreEvent.Messages;
                    refreshSessionsAfterRaise = turnSettled;
                    refreshStatsAfterRaise = turnSettled;
                    break;
                case "error":
                    if ((Interlocked.And(ref _tickFlags, ~RowsFlag) & RowsFlag) != 0) raiseRows = true;
                    raise = StoreEvent.Error;
                    break;
                case "ui_action":
                {
                    // Control frame: without a receipt the server-side waiter blocks until timeout.
                    // Dedupe per turn; only ui_copilot_open is executable natively (macOS parity:
                    // CopilotStore+Events.swift handleUIFrame), everything else answers unsupported.
                    var callId = evt.CallId;
                    if (string.IsNullOrEmpty(callId) || !_turnControlIds.Add("action:" + callId)) break;
                    var opened = string.Equals(evt.Action, "ui_copilot_open", StringComparison.Ordinal);
                    uiActionCallId = callId;
                    uiActionOutcome = opened ? "ok" : "aborted";
                    uiActionCode = opened ? "" : "unsupported";
                    uiActionDetail = opened ? "" : UiActionUnsupportedDetail;
                    break;
                }
                case "ui_snapshot_request":
                {
                    var requestId = evt.RequestId;
                    if (string.IsNullOrEmpty(requestId) || !_turnControlIds.Add("snapshot:" + requestId)) break;
                    snapshotRequestId = requestId;
                    break;
                }
                case "device_tool_call":
                {
                    var callId = evt.CallId ?? "";
                    if (callId.Length == 0 || !_turnControlIds.Add("device:" + callId)) break;
                    PendingDeviceTools.Add(new PendingDeviceTool
                    {
                        CallId = callId,
                        SessionId = evt.SessionId ?? sessionId,
                        ToolName = evt.ToolName ?? "",
                        ToolArgs = evt.ToolArgs,
                        // The server default is true; a missing flag must never skip confirmation.
                        RequiresApproval = evt.RequiresApproval ?? true,
                    });
                    deviceToolsChanged = true;
                    break;
                }
                case "meta":
                case "activity":
                case "compaction":
                case "usage":
                default:
                    break;
            }
        }
        if (raiseRows) Raise(StoreEvent.Messages);
        if (raiseTick) RaiseStreamTick();
        if (raise is { } r) Raise(r);
        if (deviceToolsChanged) Raise(StoreEvent.DeviceTools);
        if (uiActionCallId is { } actionCallId)
            _ = SubmitUiActionResultQuietAsync(actionCallId, uiActionOutcome, uiActionCode, uiActionDetail);
        if (snapshotRequestId is { } snapshotId) _ = SubmitUiSnapshotQuietAsync(snapshotId);
        if (refreshSessionsAfterRaise) _ = RefreshSessionsQuietAsync();
        if (refreshStatsAfterRaise) _ = RefreshStatsAsync();
    }

    /// <summary>Fixed detail sent with an unsupported <c>ui_action</c> receipt (macOS wording).</summary>
    private const string UiActionUnsupportedDetail = "原生端暂不直接执行该页面动作，可切到 Web 标签打开";

    /// <summary>
    /// Answers a <c>ui_action</c> frame. Best-effort: a failed receipt is logged through
    /// <see cref="PumpFaulted"/> and must never break the stream that produced the frame.
    /// </summary>
    private async Task SubmitUiActionResultQuietAsync(string callId, string outcome, string code, string detail)
    {
        try
        {
            await _api.SubmitUiActionResultAsync(callId, outcome, code, detail, "native");
        }
        catch (Exception e)
        {
            try { PumpFaulted?.Invoke(e); } catch (Exception) { }
        }
    }

    /// <summary>
    /// Answers a <c>ui_snapshot_request</c> frame with the native client's empty page state
    /// (route <c>native</c>). Best-effort, same failure contract as the ui_action receipt.
    /// </summary>
    private async Task SubmitUiSnapshotQuietAsync(string requestId)
    {
        try
        {
            using var empty = JsonDocument.Parse("{}");
            await _api.SubmitUiSnapshotAsync(requestId, empty.RootElement.Clone(), "native", UiSnapshotNote,
                Array.Empty<string>(), Array.Empty<UiBlockedAction>(), empty.RootElement.Clone());
        }
        catch (Exception e)
        {
            try { PumpFaulted?.Invoke(e); } catch (Exception) { }
        }
    }

    private const string UiSnapshotNote = "原生端无页面状态";

    // MARK: - Regenerate / continue / steer / compact

    /// <summary>
    /// R1 F-05: retries a failed assistant bubble by re-sending the prompting user message as a
    /// new turn (new idempotency key, same wire text incl. reference/attachment blocks). Returns
    /// false when the bubble is not retryable, no prompting user row exists, or a turn is busy.
    /// </summary>
    public async Task<bool> RetryFailedAsync(string assistantMessageId, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(assistantMessageId)) return false;
        string? retryText = null;
        lock (_lock)
        {
            if (IsStreaming || IsSubmitting || IsCompacting || IsUploadingAttachment) return false;
            var index = Messages.FindIndex(m => string.Equals(m.Id, assistantMessageId, StringComparison.Ordinal));
            if (index < 0) return false;
            retryText = MessageActions.RetryPrompt(Messages, index);
        }
        if (string.IsNullOrEmpty(retryText)) return false;
        return await SendAsync(retryText, BuildAgentSpecs(), ct);
    }

    /// <summary>Regenerate (or continue) from a persisted assistant message. Streams into a fresh placeholder.</summary>
    public Task<bool> RegenerateAsync(long fromMessageId, string mode = "regenerate", CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (string.IsNullOrEmpty(sessionId)) return Task.FromResult(false);
        if (!MessageReplay.TryParseMode(mode, out var replayMode)) return Task.FromResult(false);
        var canonicalMode = replayMode == ReplayMode.Continue ? "continue" : "regenerate";
        lock (_lock)
        {
            if (_disposed || IsStreaming || IsSubmitting || IsCompacting || ActiveSessionId != sessionId)
                return Task.FromResult(false);
            // Atomic check-then-set with SendAsync/CompactAsync.
            IsSubmitting = true;
        }
        SetError(null);
        try
        {
            // Mark the target and anything after it as superseded.
            var placeholder = new CopilotMessage
            {
                Id = Guid.NewGuid().ToString(),
                Role = MessageRole.Assistant,
                Streaming = true,
                CreatedAt = DateTime.Now,
            };
            var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            long generation;
            string laneAgent;
            lock (_lock)
            {
                if (_disposed || ActiveSessionId != sessionId)
                {
                    IsSubmitting = false;
                    cts.Dispose();
                    return Task.FromResult(false);
                }
                var index = Messages.FindIndex(m => m.ServerId == fromMessageId);
                // Lane-aware gate: the backend supersedes exactly (turn_no, agent_kind), so a
                // final multi-lane turn may be replayed one lane at a time as long as the local
                // truncation drops only that lane's rows (below) and the same lane goes on the
                // wire. Old turns, synthesis rows and an undeterminable lane stay rejected.
                if (index < 0 || !MessageReplay.CanStartLane(Messages, index, replayMode, out laneAgent))
                {
                    IsSubmitting = false;
                    cts.Dispose();
                    return Task.FromResult(false);
                }
                // For regenerate keep the transcript up to the user message before it;
                // for continue keep everything (append a new bubble after the target).
                // Bumping generation below makes any previous pump skip FinishStream; seal its
                // streaming text first (also covers the rows dropped by the regenerate truncation).
                foreach (var m in Messages)
                {
                    if (!m.Streaming) continue;
                    m.Streaming = false;
                    m.ThinkingDone = true;
                    m.SealStreamingText();
                }
                if (replayMode == ReplayMode.Regenerate)
                {
                    // Keep everything up to and including the user message that prompted the
                    // target assistant bubble, plus the sibling lanes' rows of the same turn (the
                    // server leaves them visible); drop only the target lane's own rows — the
                    // target answer and its same-lane tool rows.
                    var promptIndex = index;
                    while (promptIndex >= 0 && Messages[promptIndex].Role != MessageRole.User) promptIndex--;
                    var keep = new List<CopilotMessage>();
                    for (var i = 0; i <= promptIndex; i++) keep.Add(Messages[i]);
                    for (var i = promptIndex + 1; i < Messages.Count; i++)
                    {
                        var row = Messages[i];
                        if (row.Role == MessageRole.User || (row.AgentKind ?? "").Trim() != laneAgent) keep.Add(row);
                    }
                    Messages = keep;
                }
                // The replay streams into one bubble, so the turn is single-lane again; the new
                // bubble carries the replayed lane so the next lane check matches history.
                placeholder.AgentKind = laneAgent.Length > 0 ? laneAgent : null;
                ResetLanesLocked();
                Messages.Add(placeholder);
                IsSubmitting = false;
                IsStreaming = true;
                LastTurnOutcome = "";
                ResetTurnUsage();
                _turnControlIds.Clear(); // control-frame dedupe is per turn
                Interlocked.And(ref _tickFlags, ~RowsFlag);
                generation = Interlocked.Increment(ref _streamGeneration);
                Volatile.Write(ref _streamCts, cts);
            }
            Raise(StoreEvent.Messages);
            Raise(StoreEvent.StreamStarted);

            var targetSession = sessionId;
            var sendCts = cts;
            _ = Task.Run(async () =>
            {
                await PumpRegenerateAsync(targetSession, fromMessageId, canonicalMode, laneAgent, placeholder.Id, generation, sendCts);
            }, CancellationToken.None);
            return Task.FromResult(true);
        }
        catch (FachuanException e)
        {
            ResetSubmitting();
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return Task.FromResult(false);
        }
        catch (Exception e)
        {
            // Never leave IsSubmitting stuck on an unexpected failure (e.g. disposed token source).
            ResetSubmitting();
            SetError("内部错误，请重试");
            try { PumpFaulted?.Invoke(e); } catch (Exception) { }
            Raise(StoreEvent.Error);
            return Task.FromResult(false);
        }
    }

    private async Task PumpRegenerateAsync(string sessionId, long fromMessageId, string mode, string laneAgent,
        string bubbleId, long generation, CancellationTokenSource cts)
    {
        try
        {
            // The lane goes on the wire so the server supersedes and re-answers the same one
            // (empty = the legacy unlabelled lane, omitted from the body).
            var agent = laneAgent.Length > 0 ? laneAgent : null;
            await foreach (var frame in _api.RegenerateAsync(sessionId, fromMessageId, mode, agent, cts.Token))
            {
                if (!IsCurrentStreamLocked(generation, sessionId)) return;
                ApplyFrame(frame, sessionId, bubbleId, generation);
            }
        }
        catch (OperationCanceledException)
        {
            TrySetTerminalOutcome(generation, sessionId, "cancelled");
        }
        catch (FachuanException e) when (e.Kind == ErrorKind.Cancelled)
        {
            TrySetTerminalOutcome(generation, sessionId, "cancelled");
        }
        catch (FachuanException e)
        {
            if (TrySetErrorOutcome(generation, sessionId, e.Message)) Raise(StoreEvent.Error);
        }
        catch (Exception e)
        {
            if (TrySetErrorOutcome(generation, sessionId, "内部错误，请重试"))
            {
                try { PumpFaulted?.Invoke(e); } catch (Exception) { }
                Raise(StoreEvent.Error);
            }
        }
        finally
        {
            cts.Dispose();
            var finished = FinishStream(generation, sessionId, cts, out var rowsDirty);
            if (finished && rowsDirty) Raise(StoreEvent.Messages);
            if (finished) Raise(StoreEvent.StreamFinished);
        }
    }

    /// <summary>Steer the running turn (queued for the next segment).</summary>
    public async Task<(bool Success, string Disposition)> SteerAsync(string text, CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (_disposed) return (false, "");
        var trimmed = NormalizeWireText(text);
        if (string.IsNullOrEmpty(sessionId) || trimmed.Length == 0) return (false, "");
        try
        {
            var receipt = await _api.SteerAsync(sessionId, trimmed, ct);
            return (receipt.Success, receipt.Disposition);
        }
        catch (FachuanException e)
        {
            if (_disposed || ActiveSessionId != sessionId) return (false, "");
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return (false, "");
        }
    }

    public async Task<bool> CompactAsync(CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (string.IsNullOrEmpty(sessionId)) return false;
        lock (_lock)
        {
            if (_disposed || IsCompacting || IsStreaming || IsSubmitting || ActiveSessionId != sessionId) return false;
            // Atomic check-then-set: two clicks can never run two compactions or race a send.
            IsCompacting = true;
        }
        Raise(StoreEvent.Status);
        try
        {
            var receipt = await _api.CompactAsync(sessionId, ct);
            if (_disposed) return false;
            // Drop a stale compaction result if the user switched sessions or a new stream started.
            lock (_lock)
            {
                if (ActiveSessionId == sessionId && !IsStreaming)
                    UpdateContextUsage(receipt.ContextUsedTokens, receipt.ContextTotalTokens);
            }
            return receipt.Compacted;
        }
        catch (FachuanException e)
        {
            if (_disposed || ActiveSessionId != sessionId) return false;
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return false;
        }
        finally
        {
            lock (_lock) IsCompacting = false;
            if (!_disposed) Raise(StoreEvent.Status);
        }
    }

    public async Task LoadScopeOptionsAsync(CancellationToken ct = default)
    {
        try
        {
            var options = await _api.FetchScopeOptionsAsync(ct);
            lock (_lock) { ScopeOptions = options; }
            Raise(StoreEvent.ScopeOptions);
        }
        catch (FachuanException)
        {
            // scope options are a nice-to-have
        }
    }

    public async Task RefreshStatsAsync(CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (string.IsNullOrEmpty(sessionId)) return;
        try
        {
            var stats = await _api.SessionStatsAsync(sessionId, ct);
            // Check + write under the lock Select uses to switch and clear Stats.
            lock (_lock) { if (_disposed || ActiveSessionId != sessionId) return; Stats = stats; }
            Raise(StoreEvent.Status);
        }
        catch (FachuanException)
        {
            // stats are best-effort
        }
        catch (OperationCanceledException)
        {
            // superseded by a session switch / caller cancellation
        }
        catch (Exception e)
        {
            // Fire-and-forget caller (select + done): never let an unexpected failure become an
            // unobserved task.
            try { PumpFaulted?.Invoke(e); } catch (Exception) { }
        }
    }

    // MARK: - Mac-parity actions (follow-up / queue / tool cancel / replay)

    /// <summary>
    /// Queues a follow-up message instead of steering it into the running turn. Same receipt and
    /// error contract as <see cref="SteerAsync"/>.
    /// </summary>
    public async Task<(bool Success, string Disposition)> FollowUpAsync(string text, CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (_disposed) return (false, "");
        var trimmed = NormalizeWireText(text);
        if (string.IsNullOrEmpty(sessionId) || trimmed.Length == 0) return (false, "");
        try
        {
            var receipt = await _api.FollowUpAsync(sessionId, trimmed, ct);
            return (receipt.Success, receipt.Disposition);
        }
        catch (FachuanException e)
        {
            if (_disposed || ActiveSessionId != sessionId) return (false, "");
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return (false, "");
        }
    }

    /// <summary>Drops every steer / follow-up still queued for the active session.</summary>
    public async Task<ClearQueueReceipt?> ClearQueueAsync(CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (_disposed || string.IsNullOrEmpty(sessionId)) return null;
        try
        {
            return await _api.ClearQueueAsync(sessionId, ct);
        }
        catch (FachuanException e)
        {
            if (_disposed || ActiveSessionId != sessionId) return null;
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return null;
        }
    }

    /// <summary>
    /// Stops one running tool call without ending the turn. On <c>Ok</c> the matching tool row is
    /// marked <see cref="ToolState.Stopped"/>; <c>Ok=false</c> is not an error and surfaces the
    /// server's reason instead (macOS <c>cancelTool</c> parity).
    /// </summary>
    public async Task<ToolCancelReceipt?> CancelToolAsync(string toolCallId, CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (_disposed || string.IsNullOrEmpty(sessionId) || string.IsNullOrEmpty(toolCallId)) return null;
        try
        {
            var receipt = await _api.CancelToolAsync(sessionId, toolCallId, ct);
            if (_disposed || ActiveSessionId != sessionId) return receipt;
            if (!receipt.Ok)
            {
                if (!string.IsNullOrEmpty(receipt.Reason))
                {
                    SetError(receipt.Reason);
                    Raise(StoreEvent.Error);
                }
                return receipt;
            }
            var changed = false;
            lock (_lock)
            {
                if (_disposed || ActiveSessionId != sessionId) return receipt;
                for (var i = Messages.Count - 1; i >= 0; i--)
                {
                    var msg = Messages[i];
                    if (msg.Role != MessageRole.Tool || msg.ToolCallId != toolCallId) continue;
                    if (msg.ToolState is ToolState.Ok or ToolState.Error or ToolState.Stopped) break;
                    msg.ToolState = ToolState.Stopped;
                    msg.ToolEndedAt ??= DateTime.UtcNow;
                    changed = true;
                    break;
                }
            }
            if (changed) Raise(StoreEvent.Messages);
            return receipt;
        }
        catch (FachuanException e)
        {
            if (_disposed || ActiveSessionId != sessionId) return null;
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return null;
        }
    }

    /// <summary>
    /// Replays the events after <paramref name="lastEventId"/> when a stream dropped. Only the
    /// control frames (approval / question cards) are merged into the pending lists; deltas are
    /// never re-applied, so a recovered stream cannot duplicate transcript text. Returns the
    /// control frames that were considered (deduped by approval / question id).
    /// </summary>
    public async Task<IReadOnlyList<AgentStreamEvent>> ReplayEventsAsync(long lastEventId, CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (_disposed || string.IsNullOrEmpty(sessionId)) return Array.Empty<AgentStreamEvent>();
        try
        {
            var events = await _api.ReplayEventsAsync(sessionId, lastEventId, ct);
            if (_disposed || ActiveSessionId != sessionId) return Array.Empty<AgentStreamEvent>();
            var controls = new List<AgentStreamEvent>();
            var approvalsDirty = false;
            var questionsDirty = false;
            lock (_lock)
            {
                if (_disposed || ActiveSessionId != sessionId) return Array.Empty<AgentStreamEvent>();
                foreach (var evt in events)
                {
                    if (evt.EventType is not ("approval_request" or "question_request")) continue;
                    controls.Add(evt);
                    var beforeApprovals = Approvals.Count;
                    var beforeQuestions = Questions.Count;
                    StreamAccumulator.ApplyToBubble(evt, Messages, null, null, Approvals, Questions);
                    approvalsDirty |= Approvals.Count != beforeApprovals;
                    questionsDirty |= Questions.Count != beforeQuestions;
                }
            }
            if (approvalsDirty) Raise(StoreEvent.Approvals);
            if (questionsDirty) Raise(StoreEvent.Questions);
            return controls;
        }
        catch (FachuanException e)
        {
            if (_disposed || ActiveSessionId != sessionId) return Array.Empty<AgentStreamEvent>();
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return Array.Empty<AgentStreamEvent>();
        }
    }

    // MARK: - Background work / task centre

    /// <summary>
    /// Loads what is still running behind <paramref name="sessionId"/> (turn / subtask / task).
    /// Best-effort: a failed poll keeps the previous snapshot and never raises an error banner.
    /// </summary>
    public async Task<BackgroundOut?> FetchBackgroundAsync(string sessionId, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(sessionId)) return null;
        try
        {
            var background = await _api.FetchBackgroundAsync(sessionId, ct);
            lock (_lock)
            {
                // A stale answer for a session the user already left must not land on the new one.
                if (_disposed || ActiveSessionId != sessionId) return background;
                Background = background;
            }
            Raise(StoreEvent.Tasks);
            return background;
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>
    /// Submits a background task (no SSE connection). A non-empty receipt refreshes the session
    /// list so the task session shows up; an empty session_id / task_id is a failed submit, not a
    /// silent success (macOS <c>sendTask</c> parity).
    /// </summary>
    public async Task<AgentTaskReceipt?> SubmitTaskAsync(string text, string title, SessionScope? scope = null,
        string? botId = null, CancellationToken ct = default)
    {
        if (_disposed) return null;
        var trimmed = NormalizeWireText(text);
        if (trimmed.Length == 0) return null;
        try
        {
            var receipt = await _api.SubmitTaskAsync(trimmed, title ?? "", scope ?? SessionScope.Chat(), ct, botId);
            if (_disposed) return null;
            if (string.IsNullOrEmpty(receipt.SessionId) || string.IsNullOrEmpty(receipt.TaskId)
                || receipt.TaskState is not ("queued" or "running" or "succeeded"))
            {
                SetError("未确认后台任务是否提交，请先核对任务列表。");
                Raise(StoreEvent.Error);
                return null;
            }
            lock (_lock) { LastTaskReceipt = receipt; }
            Raise(StoreEvent.Tasks);
            await RefreshSessionsQuietAsync(ct);
            return receipt;
        }
        catch (FachuanException e)
        {
            if (_disposed) return null;
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return null;
        }
    }

    /// <summary>
    /// Cancels a queued / running task session. The target must be passed explicitly and must be
    /// an active (<c>queued</c> / <c>running</c>) task session in the list — the current selection
    /// is never guessed, so a chat session can never be sent to the task endpoint.
    /// </summary>
    public async Task<TaskCancelReceipt?> CancelTaskAsync(string sessionId, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(sessionId)) return null;
        bool isActiveTask;
        lock (_lock)
        {
            var session = Sessions.FirstOrDefault(s => s.SessionId == sessionId);
            isActiveTask = session != null
                && string.Equals(session.Origin, "task", StringComparison.Ordinal)
                && AgentTaskState.IsActive(session.TaskState);
        }
        if (!isActiveTask)
        {
            if (ActiveSessionId == sessionId)
            {
                SetError("任务已结束或不是后台任务。");
                Raise(StoreEvent.Error);
            }
            return null;
        }
        try
        {
            var receipt = await _api.CancelTaskAsync(sessionId, ct);
            if (_disposed) return receipt;
            lock (_lock)
            {
                if (receipt.Success && !string.IsNullOrEmpty(receipt.TaskState))
                {
                    var session = Sessions.FirstOrDefault(s => s.SessionId == sessionId);
                    if (session != null) session.TaskState = receipt.TaskState;
                    if (LastTaskReceipt != null && LastTaskReceipt.SessionId == sessionId)
                        LastTaskReceipt.TaskState = receipt.TaskState;
                }
            }
            if (!receipt.Success && !string.IsNullOrEmpty(receipt.Message) && ActiveSessionId == sessionId)
            {
                SetError(receipt.Message);
                Raise(StoreEvent.Error);
            }
            Raise(StoreEvent.Tasks);
            await RefreshSessionsQuietAsync(ct);
            return receipt;
        }
        catch (FachuanException e)
        {
            if (_disposed) return null;
            if (ActiveSessionId == sessionId)
            {
                SetError(e.Message);
                Raise(StoreEvent.Error);
            }
            return null;
        }
    }

    /// <summary>
    /// Polls one task's state. Only sessions verified as <c>origin=task</c> in the session list
    /// may call the task endpoint (the backend does not check origin itself), so any other id
    /// returns null without a request. Best-effort and silent on failure.
    /// </summary>
    public async Task<AgentTaskReceipt?> LoadTaskStatusAsync(string sessionId, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(sessionId)) return null;
        lock (_lock)
        {
            var session = Sessions.FirstOrDefault(s => s.SessionId == sessionId);
            if (session == null || !string.Equals(session.Origin, "task", StringComparison.Ordinal)) return null;
        }
        try
        {
            var receipt = await _api.TaskStatusAsync(sessionId, ct);
            if (_disposed) return receipt;
            lock (_lock)
            {
                LastTaskReceipt = receipt;
                var session = Sessions.FirstOrDefault(s => s.SessionId == sessionId);
                if (session != null && !string.IsNullOrEmpty(receipt.TaskState)) session.TaskState = receipt.TaskState;
            }
            Raise(StoreEvent.Tasks);
            return receipt;
        }
        catch (Exception)
        {
            return null;
        }
    }

    // MARK: - Skills / MCP servers / approval mode / usage / bots / search / folders

    /// <summary>Loads the skill list. Silent failure: the drawer keeps the previous list.</summary>
    public async Task LoadSkillsAsync(string? scope = null, CancellationToken ct = default)
    {
        try
        {
            var list = await _api.FetchSkillsAsync(scope, ct);
            lock (_lock)
            {
                if (_disposed) return;
                Skills = list.Skills.ToList();
            }
            Raise(StoreEvent.Skills);
        }
        catch (Exception)
        {
            // best-effort load
        }
    }

    /// <summary>Flips one skill's enabled flag and mirrors the receipt into <see cref="Skills"/>.</summary>
    public async Task<bool> ToggleSkillAsync(string key, bool enabled, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(key)) return false;
        try
        {
            var receipt = await _api.ToggleSkillAsync(key, enabled, ct);
            if (_disposed) return false;
            lock (_lock)
            {
                var skill = Skills.FirstOrDefault(s => s.Key == key);
                if (skill != null) skill.Enabled = receipt.Enabled;
            }
            Raise(StoreEvent.Skills);
            return true;
        }
        catch (Exception)
        {
            return false;
        }
    }

    /// <summary>Creates a skill and reloads the list so scope / shadowing flags stay server-owned.</summary>
    public async Task<SkillDetailOut?> CreateSkillAsync(SkillCreateRequest request, CancellationToken ct = default)
    {
        if (_disposed || request == null) return null;
        try
        {
            var created = await _api.CreateSkillAsync(request, ct);
            await LoadSkillsAsync(null, ct);
            return _disposed ? null : created;
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>Deletes a skill; the row is dropped locally and the list re-loaded.</summary>
    public async Task<bool> DeleteSkillAsync(string key, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(key)) return false;
        try
        {
            await _api.DeleteSkillAsync(key, ct);
            if (_disposed) return false;
            lock (_lock) { Skills = Skills.Where(s => s.Key != key).ToList(); }
            Raise(StoreEvent.Skills);
            await LoadSkillsAsync(null, ct);
            return true;
        }
        catch (Exception)
        {
            return false;
        }
    }

    /// <summary>Loads builtin + external MCP servers. Silent failure keeps the previous overview.</summary>
    public async Task LoadMcpServersAsync(CancellationToken ct = default)
    {
        try
        {
            var list = await _api.FetchMcpServersAsync(ct);
            lock (_lock)
            {
                if (_disposed) return;
                McpServers = list;
            }
            Raise(StoreEvent.McpServers);
        }
        catch (Exception)
        {
            // best-effort load
        }
    }

    /// <summary>Creates an external MCP server, then reloads the overview (server owns slugs / hints).</summary>
    public async Task<ExternalMcpServerOut?> CreateMcpServerAsync(McpServerCreateIn request, CancellationToken ct = default)
    {
        if (_disposed || request == null) return null;
        try
        {
            var created = await _api.CreateMcpServerAsync(request, ct);
            await LoadMcpServersAsync(ct);
            return _disposed ? null : created;
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>Updates an external MCP server and mirrors the receipt into the loaded overview.</summary>
    public async Task<ExternalMcpServerOut?> UpdateMcpServerAsync(string id, McpServerUpdateIn request, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(id) || request == null) return null;
        try
        {
            var updated = await _api.UpdateMcpServerAsync(id, request, ct);
            if (_disposed) return null;
            var replaced = false;
            lock (_lock)
            {
                var list = McpServers.ExternalServers;
                for (var i = 0; i < list.Count; i++)
                {
                    if (list[i].Id != id) continue;
                    list[i] = updated;
                    replaced = true;
                    break;
                }
            }
            if (replaced) Raise(StoreEvent.McpServers);
            else await LoadMcpServersAsync(ct);
            return updated;
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>Enables / disables an external MCP server and mirrors the updated row.</summary>
    public async Task<ExternalMcpServerOut?> ToggleMcpServerAsync(string id, bool enabled, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(id)) return null;
        try
        {
            var updated = await _api.ToggleMcpServerAsync(id, enabled, ct);
            if (_disposed) return null;
            lock (_lock)
            {
                var list = McpServers.ExternalServers;
                for (var i = 0; i < list.Count; i++)
                {
                    if (list[i].Id != id) continue;
                    list[i] = updated;
                    break;
                }
            }
            Raise(StoreEvent.McpServers);
            return updated;
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>
    /// Probes an external MCP server. A failed probe is a 200 with <c>Ok=false</c> + redacted
    /// <c>Error</c>; the receipt's <c>Server</c> row is merged when present.
    /// </summary>
    public async Task<McpServerProbeOut?> ProbeMcpServerAsync(string id, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(id)) return null;
        try
        {
            var outcome = await _api.ProbeMcpServerAsync(id, ct);
            if (_disposed) return null;
            if (outcome.Server != null)
            {
                lock (_lock)
                {
                    var list = McpServers.ExternalServers;
                    for (var i = 0; i < list.Count; i++)
                    {
                        if (list[i].Id != id) continue;
                        list[i] = outcome.Server;
                        break;
                    }
                }
            }
            Raise(StoreEvent.McpServers);
            return outcome;
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>Deletes an external MCP server and drops the row from the loaded overview.</summary>
    public async Task<bool> DeleteMcpServerAsync(string id, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(id)) return false;
        try
        {
            await _api.DeleteMcpServerAsync(id, ct);
            if (_disposed) return false;
            lock (_lock) { McpServers.ExternalServers = McpServers.ExternalServers.Where(s => s.Id != id).ToList(); }
            Raise(StoreEvent.McpServers);
            return true;
        }
        catch (Exception)
        {
            return false;
        }
    }

    /// <summary>
    /// Loads the account-wide approval mode. Only the status flag is maintained: the backend
    /// already enforces <c>allow_all</c>, so the client never auto-approves a pending card.
    /// </summary>
    public async Task LoadApprovalModeAsync(CancellationToken ct = default)
    {
        try
        {
            var mode = await _api.FetchGlobalApprovalModeAsync(ct);
            if (_disposed) return;
            Volatile.Write(ref _approvalMode, new ApprovalModeState(mode.ResolvedMode, mode.CriticalProtected));
            Raise(StoreEvent.Status);
        }
        catch (Exception)
        {
            // best-effort load: the safe default (ask) stays in place
        }
    }

    /// <summary>Switches the account approval mode; a failed switch keeps the previous value.</summary>
    public async Task<bool> SetApprovalModeAsync(GlobalApprovalMode mode, CancellationToken ct = default)
    {
        if (_disposed) return false;
        try
        {
            var saved = await _api.SetGlobalApprovalModeAsync(mode, ct);
            if (_disposed) return false;
            Volatile.Write(ref _approvalMode, new ApprovalModeState(saved.ResolvedMode, saved.CriticalProtected));
            Raise(StoreEvent.Status);
            return true;
        }
        catch (Exception)
        {
            return false;
        }
    }

    /// <summary>Loads the account usage summary for the last <paramref name="days"/> days.</summary>
    public async Task LoadUsageAsync(int days = 30, CancellationToken ct = default)
    {
        try
        {
            var usage = await _api.FetchUsageAsync(days, ct);
            lock (_lock)
            {
                if (_disposed) return;
                Usage = usage;
            }
            Raise(StoreEvent.Usage);
        }
        catch (Exception)
        {
            // best-effort load
        }
    }

    /// <summary>Loads the bot catalogue (professional bots the next session can be bound to).</summary>
    public async Task LoadBotsAsync(CancellationToken ct = default)
    {
        try
        {
            var bots = await _api.FetchBotsAsync(ct);
            lock (_lock)
            {
                if (_disposed) return;
                Bots = bots.ToList();
            }
            Raise(StoreEvent.Bots);
        }
        catch (Exception)
        {
            // best-effort load
        }
    }

    /// <summary>
    /// Global search (<c>GET /search</c>). Blank queries never hit the server; a failed search
    /// keeps the previous result and returns null.
    /// </summary>
    public async Task<GlobalSearchResult?> GlobalSearchAsync(string query, int limit = 5, CancellationToken ct = default)
    {
        var trimmed = (query ?? "").Trim();
        if (_disposed || trimmed.Length == 0) return null;
        try
        {
            var result = await _api.GlobalSearchAsync(trimmed, limit, ct);
            lock (_lock)
            {
                if (_disposed) return null;
                SearchResults = result;
            }
            Raise(StoreEvent.Search);
            return result;
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>
    /// Lists one directory of a bound contract/case folder. Chat scopes have no bound folder and
    /// never issue a request; a non-browsable answer is a normal result, not an error.
    /// </summary>
    public async Task<FolderEntries?> LoadFolderEntriesAsync(SessionScope scope, string? subpath = null, CancellationToken ct = default)
    {
        if (_disposed || scope.Kind == ScopeKind.Chat) return null;
        try
        {
            var entries = await _api.FetchFolderEntriesAsync(scope, subpath ?? "", ct);
            lock (_lock)
            {
                if (_disposed) return null;
                FolderListing = entries;
            }
            Raise(StoreEvent.Folder);
            return entries;
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>
    /// Root listing plus the first six subfolders' files (macOS <c>loadScopeFolderRows</c>), cached
    /// per scope so reopening the mention menu does not re-walk the tree. Silent on failure.
    /// </summary>
    public async Task<IReadOnlyList<FolderFileEntry>> LoadScopeFolderRowsAsync(SessionScope scope, CancellationToken ct = default)
    {
        if (_disposed || scope.Kind == ScopeKind.Chat) return Array.Empty<FolderFileEntry>();
        var key = scope.Origin + ":" + (scope.RefId?.ToString() ?? "0");
        lock (_lock)
        {
            if (_folderRowsCache.TryGetValue(key, out var cached)) return cached.ToList();
        }
        try
        {
            var root = await _api.FetchFolderEntriesAsync(scope, "", ct);
            if (_disposed || !root.Browsable) return Array.Empty<FolderFileEntry>();
            var rows = root.Files.ToList();
            foreach (var folder in root.Folders.Take(6))
            {
                var child = await _api.FetchFolderEntriesAsync(scope, folder.Subpath, ct);
                if (_disposed) return Array.Empty<FolderFileEntry>();
                if (child.Browsable) rows.AddRange(child.Files);
            }
            lock (_lock)
            {
                if (_disposed) return Array.Empty<FolderFileEntry>();
                _folderRowsCache[key] = rows;
            }
            Raise(StoreEvent.Folder);
            return rows;
        }
        catch (Exception)
        {
            return Array.Empty<FolderFileEntry>();
        }
    }

    /// <summary>Downloads one bound folder file (dangerous formats are degraded by the API layer).</summary>
    public async Task<DownloadedFolderFile?> FetchFolderFileAsync(string ownerKind, long ownerId, string subpath, CancellationToken ct = default)
    {
        if (_disposed) return null;
        try
        {
            return await _api.FetchFolderFileAsync(ownerKind, ownerId, subpath, ct);
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>Creates a folder reference attachment on a session (sent as a reference, not an upload).</summary>
    public async Task<AttachmentReceipt?> CreateFolderRefAsync(string sessionId, string kind, long ownerId, string subpath, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(sessionId)) return null;
        try
        {
            return await _api.CreateFolderRefAsync(sessionId, kind, ownerId, subpath, ct);
        }
        catch (Exception)
        {
            return null;
        }
    }

    /// <summary>Loads the recent WeChat intake ledger page (admin-only endpoint).</summary>
    public async Task LoadWeChatIntakeRecordsAsync(int limit = 20, string? status = null, CancellationToken ct = default)
    {
        try
        {
            var page = await _api.FetchWeChatIntakeRecordsAsync(limit, status, ct);
            lock (_lock)
            {
                if (_disposed) return;
                WeChatIntakeRecords = page.Items.ToList();
                WeChatIntakeTotal = page.Total;
            }
            Raise(StoreEvent.Status);
        }
        catch (Exception)
        {
            // best-effort load
        }
    }

    // MARK: - Local device tools

    /// <summary>
    /// Answers a pending <c>device_tool_call</c> and drops it from <see cref="PendingDeviceTools"/>.
    /// Null when the call id is unknown (already answered, or fenced by a session switch) or the
    /// request failed (the pending row is kept so the user can retry a transport failure; a
    /// receipt with <c>Accepted=false</c> still removes the row because the server will not
    /// attribute it to this account).
    /// </summary>
    public async Task<DeviceToolResultReceipt?> RespondDeviceToolAsync(string callId, string status,
        JsonElement? output = null, long durationMs = 0, CancellationToken ct = default)
    {
        if (_disposed || string.IsNullOrEmpty(callId)) return null;
        PendingDeviceTool? pending;
        lock (_lock)
        {
            pending = PendingDeviceTools.FirstOrDefault(t => t.CallId == callId);
        }
        if (pending == null) return null;
        try
        {
            var receipt = await _api.SubmitDeviceToolResultAsync(callId, pending.ToolName, status, output, durationMs, ct);
            if (_disposed) return receipt;
            lock (_lock)
            {
                var remaining = PendingDeviceTools.Where(t => t.CallId != callId).ToList();
                if (remaining.Count == PendingDeviceTools.Count) return receipt; // already removed
                PendingDeviceTools = remaining;
            }
            Raise(StoreEvent.DeviceTools);
            return receipt;
        }
        catch (FachuanException e)
        {
            if (!_disposed)
            {
                SetError(e.Message);
                Raise(StoreEvent.Error);
            }
            return null;
        }
    }

    public async Task StopAsync(CancellationToken ct = default)
    {
        string? sessionId;
        CancellationTokenSource? cts;
        lock (_lock) { if (_disposed) return; sessionId = ActiveSessionId; cts = Volatile.Read(ref _streamCts); }
        if (string.IsNullOrEmpty(sessionId)) return;
        // Cancel the local SSE read first so the UI settles immediately even if the server-side
        // abort request is slow or fails; the abort is still requested so the turn doesn't keep running.
        try
        {
            cts?.Cancel();
        }
        catch (ObjectDisposedException)
        {
            // already settled
        }
        try
        {
            await _api.AbortAsync(sessionId, ct);
        }
        catch (FachuanException e)
        {
            if (e.Kind == ErrorKind.Http && e.Status == 409)
            {
                // 409 not_running is expected when the turn already finished.
            }
            else if (!_disposed && ActiveSessionId == sessionId)
            {
                SetError(e.Message);
                Raise(StoreEvent.Error);
            }
        }
    }

    public void Dispose()
    {
        if (_disposed) return;
        FlushDraft(); // persist the pending draft before fencing the store
        CancellationTokenSource? orphan;
        lock (_lock)
        {
            if (_disposed) return;
            _disposed = true;
            // Orphaned pumps early-out in FinishStream once generation moves, so seal here.
            foreach (var m in Messages)
            {
                if (!m.Streaming) continue;
                m.Streaming = false;
                m.ThinkingDone = true;
                m.SealStreamingText();
            }
            Interlocked.Exchange(ref _tickFlags, 0);
            Interlocked.Increment(ref _streamGeneration);
            orphan = Volatile.Read(ref _streamCts);
            Volatile.Write(ref _streamCts, null);
            IsStreaming = false;
            IsSubmitting = false;
            IsCompacting = false;
        }
        try { _tickTimer?.Dispose(); } catch (ObjectDisposedException) { }
        try
        {
            orphan?.Cancel();
        }
        catch (Exception)
        {
            // Never let a cancellation callback abort orderly teardown.
        }
        try { orphan?.Dispose(); } catch (Exception) { }
    }
}
