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
        SelectedModel = model ?? "";
        Raise(StoreEvent.Backends);
    }

    /// <summary>Change the thinking level; unsupported levels are ignored (macOS parity).</summary>
    public void SelectThinkingLevel(string level)
    {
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

    /// <summary>Agent specs for the next send, mirroring macOS <c>agentSpecs</c>.</summary>
    public IReadOnlyList<AgentSpec>? BuildAgentSpecs()
    {
        if (string.IsNullOrEmpty(SelectedBackend)) return null;
        var spec = new AgentSpec { Kind = SelectedBackend };
        if (SelectedModel.Length > 0) spec.Model = SelectedModel;
        if (SelectedThinkingLevel.Length > 0) spec.ThinkingLevel = SelectedThinkingLevel;
        return new[] { spec };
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
            var assistantPlaceholder = new CopilotMessage
            {
                Id = Guid.NewGuid().ToString(),
                Role = MessageRole.Assistant,
                Streaming = true,
                CreatedAt = DateTime.Now,
            };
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
                Messages.Add(userMessage);
                Messages.Add(assistantPlaceholder);
                PendingAttachments = new List<PendingAttachment>();
                IsSubmitting = false;
                IsStreaming = true;
                LastTurnOutcome = "";
                ResetTurnUsage();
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
                await PumpStreamAsync(sendSessionId, wireText, agents, idempotencyKey, assistantPlaceholder.Id, generation, sendCts);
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
        lock (_lock)
        {
            if (!IsCurrentStreamLocked(generation, sessionId)) return;
            if (evt.EventType == "usage")
            {
                var usage = StreamAccumulator.UsageFrom(evt);
                if (usage is { } u) AddTurnUsage(u.Output, u.Input, u.CacheRead, u.CacheWrite);
                return;
            }
            StreamAccumulator.ApplyToBubble(evt, Messages, bubbleId, null, Approvals, Questions);
            if (evt.EventType == "done")
            {
                if (evt.ContextUsedTokens is not null || evt.ContextTotalTokens is not null)
                    UpdateContextUsage(evt.ContextUsedTokens, evt.ContextTotalTokens);
                LastTurnOutcome = (evt.FinishReason ?? "").ToLowerInvariant() switch
                {
                    "cancelled" or "canceled" => "cancelled",
                    "error" or "failed" => "error",
                    _ => "done",
                };
                IsStreaming = false;
            }
            else if (evt.EventType == "error")
            {
                IsStreaming = false;
                // R1 F-05: the error frame carries the human-readable reason (backend projects every
                // failure through errors.py). Surface it so the banner + ErrorClassifier action bar
                // open; a bare "本轮未完成 / 生成失败" badge is a dead end.
                if (!string.IsNullOrWhiteSpace(evt.Message)) SetError(evt.Message);
                // The stream is failing: the pump's FinishStream runs soon, but a SendAsync that
                // slips in before it would bump generation and skip that seal, so seal here too
                // (the message stays Streaming so a late delta/error still attaches).
                foreach (var m in Messages)
                {
                    if (m.Streaming) m.SealStreamingText();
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
                    // second full Messages rebuild after done.
                    Interlocked.And(ref _tickFlags, ~RowsFlag);
                    raise = StoreEvent.Messages;
                    refreshSessionsAfterRaise = true;
                    break;
                case "error":
                    if ((Interlocked.And(ref _tickFlags, ~RowsFlag) & RowsFlag) != 0) raiseRows = true;
                    raise = StoreEvent.Error;
                    break;
                case "meta":
                case "activity":
                case "compaction":
                case "usage":
                case "ui_action":
                case "ui_snapshot_request":
                default:
                    break;
            }
        }
        if (raiseRows) Raise(StoreEvent.Messages);
        if (raiseTick) RaiseStreamTick();
        if (raise is { } r) Raise(r);
        if (refreshSessionsAfterRaise) _ = RefreshSessionsQuietAsync();
    }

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
            lock (_lock)
            {
                if (_disposed || ActiveSessionId != sessionId)
                {
                    IsSubmitting = false;
                    cts.Dispose();
                    return Task.FromResult(false);
                }
                var index = Messages.FindIndex(m => m.ServerId == fromMessageId);
                // Defensive gate: the backend only supersedes the target's (turn_no, lane), while
                // the local truncation below drops everything after the prompting user row. Reject
                // anything but the final single-lane assistant so a reload cannot revive rows the
                // client already dropped (old turns, sibling lanes, trailing other-lane tools).
                if (index < 0 || !MessageReplay.CanStart(Messages, index, replayMode))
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
                    // target assistant bubble; drop the target answer (and any tool rows after
                    // the prompt). The loop leaves cut = userIndex + 1 (or 0 when no user row).
                    var cut = index;
                    while (cut > 0 && Messages[cut - 1].Role != MessageRole.User) cut--;
                    Messages = Messages.Take(cut).ToList();
                }
                Messages.Add(placeholder);
                IsSubmitting = false;
                IsStreaming = true;
                LastTurnOutcome = "";
                ResetTurnUsage();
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
                await PumpRegenerateAsync(targetSession, fromMessageId, canonicalMode, placeholder.Id, generation, sendCts);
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

    private async Task PumpRegenerateAsync(string sessionId, long fromMessageId, string mode,
        string bubbleId, long generation, CancellationTokenSource cts)
    {
        try
        {
            await foreach (var frame in _api.RegenerateAsync(sessionId, fromMessageId, mode, null, cts.Token))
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
