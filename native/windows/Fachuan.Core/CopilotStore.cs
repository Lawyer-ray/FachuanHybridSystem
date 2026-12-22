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
    private CancellationTokenSource? _streamCts;

    /// <summary>Raised when a stream pump hits an unexpected exception (logged by the Shell).</summary>
    public event Action<Exception>? PumpFaulted;
    private long _streamGeneration;
    private int _tickPending;
    private System.Threading.Timer? _tickTimer;
    private long _sessionsRequest;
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
            if (Interlocked.Exchange(ref _tickPending, 0) != 0)
            {
                Raise(StoreEvent.StreamTick);
            }
        }, null, Timeout.Infinite, Timeout.Infinite);
    }

    /// <summary>
    /// Coalesce streaming updates: at most one StreamTick per 33ms (30fps), matching the macOS
    /// RunRegistry 33ms flush. The last delta always flushes because the timer fires after it.
    /// </summary>
    private void RaiseStreamTick()
    {
        if (Interlocked.Exchange(ref _tickPending, 1) == 0)
        {
            _tickTimer?.Change(33, Timeout.Infinite);
        }
    }

    // MARK: - Snapshot state

    public List<AgentSession> Sessions { get; private set; } = new();
    public List<CopilotMessage> Messages { get; private set; } = new();
    public List<PendingApproval> Approvals { get; private set; } = new();
    public List<PendingQuestion> Questions { get; private set; } = new();
    public List<BackendOption> Backends { get; private set; } = new();
    public string? ActiveSessionId { get; private set; }
    public bool IsStreaming { get; private set; }
    public bool IsLoadingHistory { get; private set; }
    public bool IsSubmitting { get; private set; }
    public string? LastError { get; private set; }
    public string? ErrorMessage { get; private set; }
    /// <summary>How the last streaming turn ended: "done", "error", "cancelled" (empty before any turn).</summary>
    public string LastTurnOutcome { get; private set; } = "";
    public long? ContextUsedTokens { get; private set; }
    public long? ContextTotalTokens { get; private set; }
    public string DraftText { get; private set; } = "";
    /// <summary>Currently chosen backend kind (empty = use backend default).</summary>
    public string SelectedBackend { get; private set; } = "";
    /// <summary>Currently chosen model (empty = backend default_model).</summary>
    public string SelectedModel { get; private set; } = "";
    /// <summary>Thinking level (off/low/high/xhigh/max; empty = backend default).</summary>
    public string SelectedThinkingLevel { get; private set; } = "";
    public bool HasMoreHistory { get; private set; } = true;
    public List<ScopeOption> ScopeOptions { get; private set; } = new();
    public List<PendingAttachment> PendingAttachments { get; private set; } = new();
    public SessionStats? Stats { get; private set; }
    public bool IsCompacting { get; private set; }
    private int _uploadingCount;
    private volatile bool _disposed;
    private readonly HashSet<string> _inflightDecisions = new(StringComparer.Ordinal);
    private bool _draftDirty;
    public bool IsUploadingAttachment => Volatile.Read(ref _uploadingCount) > 0;
    public string? RegeneratingId { get; private set; }

    /// <summary>Latest usage numbers seen this turn (output, input, cache_read, cache_write).</summary>
    public (long Output, long Input, long CacheRead, long CacheWrite) TurnUsage { get; private set; }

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
        if (_sync != null) _sync.Post(_ => Changed?.Invoke(evt), null);
        else Changed?.Invoke(evt);
    }

    private void SetError(string? message, string? code = null)
    {
        LastError = message;
        // Keep ErrorMessage consistent with LastError: clearing an error must not leave the old
        // text behind in the public ErrorMessage property.
        ErrorMessage = message;
        _ = code;
    }

    public void DismissError()
    {
        LastError = null;
        ErrorMessage = null;
    }

    public void SetDraftText(string text)
    {
        DraftText = text ?? "";
        // Defer disk writes: the composer calls this on every keystroke. FlushDraft persists the
        // latest text (debounced timer in the shell, plus session switch / send / close / dispose).
        _draftDirty = true;
    }

    /// <summary>Persists the current composer draft if it changed since the last flush.</summary>
    public void FlushDraft()
    {
        if (!_draftDirty) return;
        _draftDirty = false;
        _drafts.Set(ActiveSessionId, DraftText);
    }

    public string GetDraftForSession(string? sessionId) => _drafts.Get(sessionId);

    public async Task<PendingAttachment?> UploadAttachmentAsync(string filename, string mime, byte[] data, CancellationToken ct = default)
    {
        if (data.Length == 0) return null;
        Interlocked.Increment(ref _uploadingCount);
        Raise(StoreEvent.Status);
        try
        {
            var sessionId = ActiveSessionId;
            var previousSessionId = sessionId;
            if (string.IsNullOrEmpty(sessionId))
            {
                var created = await _api.CreateSessionAsync("", null, SessionScope.Chat(), ct);
                sessionId = created.SessionId;
                if (sessionId != ActiveSessionId && ActiveSessionId != null) return null; // user switched while creating
                ActiveSessionId = sessionId;
                await LoadSessionsAsync(ct);
            }
            if (string.IsNullOrEmpty(sessionId)) return null;

            var receipt = await _api.UploadAttachmentAsync(sessionId, filename, mime, data, ct);
            if (sessionId != ActiveSessionId) return null; // switched sessions mid-upload: don't leak across
            var item = new PendingAttachment
            {
                AttachmentId = receipt.AttachmentId,
                Filename = string.IsNullOrEmpty(receipt.Filename) ? filename : receipt.Filename,
                Size = receipt.Size > 0 ? receipt.Size : data.Length,
                Mime = string.IsNullOrEmpty(receipt.Mime) ? mime : receipt.Mime,
            };
            lock (_lock)
            {
                if (ActiveSessionId != sessionId)
                {
                    // Switched sessions while the upload request was in flight: drop the attachment.
                    return null;
                }
                PendingAttachments.Add(item);
            }
            Raise(StoreEvent.Attachments);
            return item;
        }
        catch (FachuanException e)
        {
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return null;
        }
        finally
        {
            Interlocked.Decrement(ref _uploadingCount);
            Raise(StoreEvent.Status);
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

    public async Task LoadSessionsAsync(CancellationToken ct = default)
    {
        var request = Interlocked.Increment(ref _sessionsRequest);
        try
        {
            var sessions = await _api.ListSessionsAsync(null, ct);
            if (request != Interlocked.Read(ref _sessionsRequest)) return;
            lock (_lock)
            {
                Sessions = sessions;
            }
            Raise(StoreEvent.Sessions);
        }
        catch (FachuanException e)
        {
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
    }

    public async Task SelectSessionAsync(string sessionId, CancellationToken ct = default)
    {
        if (string.IsNullOrEmpty(sessionId)) return;
        var previous = ActiveSessionId;
        // Always persist any pending draft first: a same-session reload (Reload button / duplicate
        // click) must not overwrite the in-memory dirty draft with the older on-disk copy.
        FlushDraft();
        if (previous == sessionId && IsStreaming)
        {
            // Reloading the session that is currently streaming would clear Messages and orphan the
            // live bubble (old pump would keep streaming into nothing, then announce completion).
            // Defer the reload until the turn ends instead of destroying the in-flight answer.
            return;
        }
        if (previous != sessionId)
        {
            // Always bump the generation on a real switch (even if the done frame already cleared
            // IsStreaming but the old pump's finally hasn't run yet): otherwise that finally would
            // still match and raise StreamFinished (toast/announcement) for the NEW session.
            // Leaving a committed session does not abort the server-side run (the SSE pump keeps
            // draining frames but discards them via the generation check). Cancel the local read so
            // the pump, HttpClient response and linked CTS are released promptly instead of piling
            // up while the server is quiet; _streamCts is cleared so StopAsync/Dispose never touch
            // a newer stream.
            Interlocked.Increment(ref _streamGeneration);
            var orphan = _streamCts;
            _streamCts = null;
            try { orphan?.Cancel(); } catch (ObjectDisposedException) { }
            IsStreaming = false;
        }
        SetError(null); // switching sessions must not carry the previous session's error banner
        ActiveSessionId = sessionId;
        DraftText = _drafts.Get(sessionId);
        _draftDirty = false;
        lock (_lock)
        {
            Messages = new List<CopilotMessage>();
            Approvals = new List<PendingApproval>();
            Questions = new List<PendingQuestion>();
            PendingAttachments = new List<PendingAttachment>();
        }
        ContextUsedTokens = null;
        ContextTotalTokens = null;
        HasMoreHistory = true;
        IsLoadingHistory = true;
        Raise(StoreEvent.Messages);
        Raise(StoreEvent.Attachments);
        Raise(StoreEvent.Status);

        var request = Interlocked.Increment(ref _historyRequest);
        try
        {
            var rows = await _api.FetchHistoryAsync(sessionId, 200, null, ct);
            if (request != Interlocked.Read(ref _historyRequest)) return;
            lock (_lock)
            {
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
                        ContextUsedTokens = last.ContextUsedTokens;
                        ContextTotalTokens = last.ContextTotalTokens;
                    }
                }
            }
            IsLoadingHistory = false;
            Raise(StoreEvent.Messages);
            Raise(StoreEvent.Backends);
            _ = LoadPendingAsync(ct);
        }
        catch (FachuanException e)
        {
            if (request != Interlocked.Read(ref _historyRequest)) return; // superseded by a newer selection
            IsLoadingHistory = false;
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
        catch (OperationCanceledException)
        {
            if (request != Interlocked.Read(ref _historyRequest)) return;
            IsLoadingHistory = false;
            Raise(StoreEvent.Status); // let the status row leave "加载中…"
        }
        catch (Exception e)
        {
            if (request != Interlocked.Read(ref _historyRequest)) return;
            IsLoadingHistory = false;
            SetError("内部错误，请重试");
            try { PumpFaulted?.Invoke(e); } catch (Exception) { }
            Raise(StoreEvent.Error);
        }
    }

    public async Task LoadOlderHistoryAsync(CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (string.IsNullOrEmpty(sessionId) || !HasMoreHistory || IsLoadingHistory) return;
        var firstId = Messages.FirstOrDefault(m => m.ServerId != null)?.ServerId;
        if (firstId == null)
        {
            HasMoreHistory = false;
            return;
        }
        IsLoadingHistory = true;
        // Snapshot the history-request generation: a same-session re-select (s1→s2→s1 or Ctrl+R)
        // bumps _historyRequest, so a page from the previous round is stale even if the session id
        // matches again.
        var request = Interlocked.Read(ref _historyRequest);
        // Status-only: RenderStatus reads IsLoadingHistory; raising Messages here would rebuild the
        // whole message list twice per page (start + finally) for no visual change.
        Raise(StoreEvent.Status);
        try
        {
            var rows = await _api.FetchHistoryAsync(sessionId, 200, firstId, ct);
            if (request != Interlocked.Read(ref _historyRequest) || ActiveSessionId != sessionId) return;
            lock (_lock)
            {
                var older = Transcript.HistoryToMessages(rows);
                var existingIds = Messages.Where(m => m.ServerId != null).Select(m => m.ServerId!.Value).ToHashSet();
                var merged = older.Where(m => m.ServerId == null || !existingIds.Contains(m.ServerId.Value)).ToList();
                merged.AddRange(Messages);
                Messages = merged;
                HasMoreHistory = rows.Count >= 200;
            }
        }
        catch (FachuanException e)
        {
            // A stale page (switched session, or same session reloaded meanwhile) must not surface
            // on the newer/refreshed session.
            if (request == Interlocked.Read(ref _historyRequest) && ActiveSessionId == sessionId)
            {
                SetError(e.Message);
                Raise(StoreEvent.Error);
            }
        }
        finally
        {
            // Only the still-current load owns the shared loading flag; a stale page finishing
            // after a switch or reload must not clear the new spinner or rebuild its list.
            if (request == Interlocked.Read(ref _historyRequest) && ActiveSessionId == sessionId)
            {
                IsLoadingHistory = false;
                Raise(StoreEvent.Messages);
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
            await LoadSessionsAsync(ct);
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
            lock (_lock)
            {
                Sessions = Sessions.Where(s => s.SessionId != sessionId).ToList();
            }
            if (ActiveSessionId == sessionId)
            {
                _draftDirty = false;
                _drafts.Clear(sessionId);
                // Deleting the session that is currently streaming must fence/cancel the old pump
                // (otherwise generation would still match and the next session's select would be
                // deferred by the streaming guard, leaving no transcript).
                if (IsStreaming || _streamCts != null)
                {
                    // Also covers the window where a done frame already cleared IsStreaming but
                    // the old pump's finally has not run yet.
                    Interlocked.Increment(ref _streamGeneration);
                    var orphan = _streamCts;
                    _streamCts = null;
                    try { orphan?.Cancel(); } catch (ObjectDisposedException) { }
                    IsStreaming = false;
                }
                string? nextId;
                lock (_lock)
                {
                    nextId = Sessions.FirstOrDefault()?.SessionId;
                    ActiveSessionId = nextId;
                    Messages = new List<CopilotMessage>();
                }
                if (nextId != null)
                {
                    await SelectSessionAsync(nextId, ct);
                }
                else
                {
                    // No session left: drop the deleted session's text from the composer too.
                    DraftText = "";
                }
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
            var active = ActiveSessionId;
            lock (_lock)
            {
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
        lock (_lock)
        {
            if (!_inflightDecisions.Add("a:" + approvalId)) return; // double-click / duplicate submit
        }
        try
        {
            var result = await _api.DecideApprovalAsync(approvalId, approved, reason, ct);
            if (!result.Success)
            {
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
        lock (_lock)
        {
            if (!_inflightDecisions.Add("q:" + questionId)) return; // double-click / duplicate submit
        }
        try
        {
            var result = await _api.AnswerQuestionAsync(questionId, answers, skipped, ct);
            if (!result.Success)
            {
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
        try
        {
            await _api.RateMessageAsync(messageId, rating, ct);
            lock (_lock)
            {
                var msg = Messages.FirstOrDefault(m => m.ServerId == messageId);
                if (msg != null) msg.Rating = rating == "none" ? null : rating;
            }
            Raise(StoreEvent.Messages);
        }
        catch (FachuanException e)
        {
            SetError(e.Message);
            Raise(StoreEvent.Error);
        }
    }

    // MARK: - Send / stream / stop

    public async Task<bool> SendAsync(string text, IReadOnlyList<AgentSpec>? agents = null, CancellationToken ct = default)
    {
        var trimmed = text.Trim();
        List<PendingAttachment> attachments;
        lock (_lock)
        {
            attachments = PendingAttachments.ToList();
        }
        if ((trimmed.Length == 0 && attachments.Count == 0) || IsStreaming || IsSubmitting || IsUploadingAttachment) return false;

        IsSubmitting = true;
        SetError(null);
        LastTurnOutcome = "";
        try
        {
            var sessionId = ActiveSessionId;
            var previousSessionId = sessionId;
            if (string.IsNullOrEmpty(sessionId))
            {
                var created = await _api.CreateSessionAsync("", null, SessionScope.Chat(), ct);
                if (_disposed)
                {
                    IsSubmitting = false;
                    return false;
                }
                sessionId = created.SessionId;
                // Don't override a session the user picked while awaiting; an empty id must not
                // become the stored ActiveSessionId (it would block the next send).
                if (string.IsNullOrEmpty(ActiveSessionId) && !string.IsNullOrEmpty(sessionId))
                {
                    ActiveSessionId = sessionId;
                }
                await LoadSessionsAsync(ct);
                Raise(StoreEvent.Sessions);
            }
            if (string.IsNullOrEmpty(sessionId))
            {
                // Never leak IsSubmitting=true: a subsequent send would be silently rejected until restart.
                IsSubmitting = false;
                return false;
            }
            if (ActiveSessionId != sessionId)
            {
                // The user switched to another session while we were creating/loading one: do not
                // append this message to the wrong transcript or clear the composer/draft (the
                // __new__ draft is still intact for them to resend).
                IsSubmitting = false;
                return false;
            }
            if (string.IsNullOrEmpty(previousSessionId) && sessionId == ActiveSessionId)
            {
                // The message is being sent: drop any leftover no-session draft so it cannot
                // resurface later on a fresh account or empty session list.
                _drafts.Clear(null);
            }

            var wireText = trimmed;
            foreach (var att in attachments)
            {
                wireText = Transcript.AppendAttachmentBlock(wireText, att.Filename, att.AttachmentId);
            }

            var userMessage = Transcript.UserBubble(Guid.NewGuid().ToString(), wireText);
            userMessage.Streaming = false;
            var assistantPlaceholder = new CopilotMessage
            {
                Id = Guid.NewGuid().ToString(),
                Role = MessageRole.Assistant,
                Streaming = true,
                CreatedAt = DateTime.Now,
            };
            lock (_lock)
            {
                Messages.Add(userMessage);
                Messages.Add(assistantPlaceholder);
                PendingAttachments = new List<PendingAttachment>();
            }
            DraftText = "";
            _draftDirty = false;
            _drafts.Clear(sessionId);
            IsSubmitting = false;
            IsStreaming = true;
            TurnUsage = default;
            Raise(StoreEvent.Attachments);
            Raise(StoreEvent.Messages);
            Raise(StoreEvent.StreamStarted);

            var generation = Interlocked.Increment(ref _streamGeneration);
            var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            _streamCts = cts;
            var sendSessionId = sessionId;
            var idempotencyKey = Guid.NewGuid().ToString();

            _ = Task.Run(async () =>
            {
                await PumpStreamAsync(sendSessionId, wireText, agents, idempotencyKey, assistantPlaceholder.Id, generation, cts);
            }, CancellationToken.None);
            return true;
        }
        catch (OperationCanceledException)
        {
            IsSubmitting = false;
            return false;
        }
        catch (FachuanException e)
        {
            IsSubmitting = false;
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return false;
        }
        catch (Exception e)
        {
            // Any unexpected failure must still release the submit lock.
            IsSubmitting = false;
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return false;
        }
    }

    private async Task PumpStreamAsync(string sessionId, string text, IReadOnlyList<AgentSpec>? agents,
        string idempotencyKey, string bubbleId, long generation, CancellationTokenSource cts)
    {
        try
        {
            await foreach (var frame in _api.SendMessageAsync(sessionId, text, agents, idempotencyKey, cts.Token))
            {
                if (generation != Interlocked.Read(ref _streamGeneration)) return;
                ApplyFrame(frame, sessionId, bubbleId);
            }
        }
        catch (OperationCanceledException)
        {
            // User stopped or navigated: settle the bubble without an error. A done frame may have
            // already set the terminal outcome; never flip a completed turn back to cancelled.
            if (generation == Interlocked.Read(ref _streamGeneration) && LastTurnOutcome.Length == 0) LastTurnOutcome = "cancelled";
        }
        catch (FachuanException e) when (e.Kind == ErrorKind.Cancelled)
        {
            if (generation == Interlocked.Read(ref _streamGeneration) && LastTurnOutcome.Length == 0) LastTurnOutcome = "cancelled";
        }
        catch (FachuanException e)
        {
            // A done frame may already have set the terminal outcome; a late network error after
            // completion must not flip it to "error" or show a false error banner.
            if (generation == Interlocked.Read(ref _streamGeneration) && LastTurnOutcome.Length == 0)
            {
                LastTurnOutcome = "error";
                SetError(e.Message);
                Raise(StoreEvent.Error);
            }
        }
        catch (Exception e)
        {
            // Unexpected pump failure: surface as an error turn (instead of an unobserved task that
            // would be misreported as "cancelled") and let the Shell log the exception.
            if (generation == Interlocked.Read(ref _streamGeneration) && LastTurnOutcome.Length == 0)
            {
                LastTurnOutcome = "error";
                SetError("内部错误，请重试");
                try { PumpFaulted?.Invoke(e); } catch (Exception) { }
                Raise(StoreEvent.Error);
            }
        }
        finally
        {
            cts.Dispose();
            if (generation == Interlocked.Read(ref _streamGeneration))
            {
                if (LastTurnOutcome.Length == 0) LastTurnOutcome = "cancelled";
                lock (_lock)
                {
                    foreach (var msg in Messages)
                    {
                        if (msg.Streaming) msg.Streaming = false;
                    }
                }
                IsStreaming = false;
                _streamCts = null;
                // done frame already raised Messages; only raise StreamFinished here to avoid a
                // duplicate full rebuild at the end of every turn.
                Raise(StoreEvent.StreamFinished);
            }
        }
    }

    private void ApplyFrame(SseFrame frame, string sessionId, string bubbleId)
    {
        var evt = frame.Event;
        var needsReload = false;
        switch (evt.EventType)
        {
            case "usage":
                var usage = StreamAccumulator.UsageFrom(evt);
                if (usage is { } u)
                {
                    TurnUsage = (TurnUsage.Output + u.Output, TurnUsage.Input + u.Input,
                        TurnUsage.CacheRead + u.CacheRead, TurnUsage.CacheWrite + u.CacheWrite);
                }
                return;
            case "approval_request":
            case "question_request":
            case "done":
            case "error":
                needsReload = true;
                break;
        }

        lock (_lock)
        {
            if (evt.EventType == "approval_request" && ActiveSessionId != sessionId) return;
            if (evt.EventType == "question_request" && ActiveSessionId != sessionId) return;
            StreamAccumulator.ApplyToBubble(evt, Messages, bubbleId, null, Approvals, Questions);
        }

        if (evt.EventType == "done")
        {
            if (evt.ContextUsedTokens is { } used) ContextUsedTokens = used;
            if (evt.ContextTotalTokens is { } total) ContextTotalTokens = total;
            LastTurnOutcome = (frame.Event.FinishReason ?? "").ToLowerInvariant() switch
            {
                "cancelled" or "canceled" => "cancelled",
                "error" or "failed" => "error",
                _ => "done",
            };
        }
        if (evt.EventType == "done" || evt.EventType == "error")
        {
            IsStreaming = false;
        }
        switch (evt.EventType)
        {
            case "delta":
            case "thinking":
            case "citations":
                // Coalesced: the UI patches the affected bubble only, not the whole transcript.
                RaiseStreamTick();
                break;
            case "tool_call":
            case "tool_result":
            case "tool_cancelled":
                // Tool messages add or update rows outside the assistant text body;
                // raise Messages so live tool cards appear immediately during streaming.
                Raise(StoreEvent.Messages);
                break;
            case "approval_request":
                Raise(StoreEvent.Approvals);
                break;
            case "question_request":
                Raise(StoreEvent.Questions);
                break;
            case "done":
                Raise(StoreEvent.Messages);
                break;
            case "error":
                Raise(StoreEvent.Error);
                break;
            case "meta":
            case "activity":
            case "compaction":
            case "usage":
            case "ui_action":
            case "ui_snapshot_request":
                break;
            default:
                break;
        }
        _ = needsReload;
    }

    // MARK: - Regenerate / continue / steer / compact

    /// <summary>Regenerate (or continue) from a persisted assistant message. Streams into a fresh placeholder.</summary>
    public Task<bool> RegenerateAsync(long fromMessageId, string mode = "regenerate", CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (string.IsNullOrEmpty(sessionId) || IsStreaming || IsSubmitting) return Task.FromResult(false);
        IsSubmitting = true;
        SetError(null);
        LastTurnOutcome = "";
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
            lock (_lock)
            {
                var index = Messages.FindIndex(m => m.ServerId == fromMessageId);
                if (index >= 0)
                {
                    // For regenerate keep the transcript up to the user message before it;
                    // for continue keep everything (append a new bubble after the target).
                    if (mode == "regenerate")
                    {
                        // Keep everything up to and including the user message that prompted the
                        // target assistant bubble; drop the target answer (and any tool rows after
                        // the prompt). The loop leaves cut = userIndex + 1 (or 0 when no user row).
                        var cut = index;
                        while (cut > 0 && Messages[cut - 1].Role != MessageRole.User) cut--;
                        Messages = Messages.Take(cut).ToList();
                    }
                }
                Messages.Add(placeholder);
            }
            IsSubmitting = false;
            IsStreaming = true;
            TurnUsage = default;
            Raise(StoreEvent.Messages);
            Raise(StoreEvent.StreamStarted);

            var generation = Interlocked.Increment(ref _streamGeneration);
            var cts = CancellationTokenSource.CreateLinkedTokenSource(ct);
            _streamCts = cts;
            var targetSession = sessionId;
            _ = Task.Run(async () =>
            {
                await PumpRegenerateAsync(targetSession, fromMessageId, mode, placeholder.Id, generation, cts);
            }, CancellationToken.None);
            return Task.FromResult(true);
        }
        catch (FachuanException e)
        {
            IsSubmitting = false;
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return Task.FromResult(false);
        }
        catch (Exception e)
        {
            // Never leave IsSubmitting stuck on an unexpected failure (e.g. disposed token source).
            IsSubmitting = false;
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
                if (generation != Interlocked.Read(ref _streamGeneration)) return;
                ApplyFrame(frame, sessionId, bubbleId);
            }
        }
        catch (OperationCanceledException)
        {
            if (generation == Interlocked.Read(ref _streamGeneration) && LastTurnOutcome.Length == 0) LastTurnOutcome = "cancelled";
        }
        catch (FachuanException e) when (e.Kind == ErrorKind.Cancelled)
        {
            if (generation == Interlocked.Read(ref _streamGeneration) && LastTurnOutcome.Length == 0) LastTurnOutcome = "cancelled";
        }
        catch (FachuanException e)
        {
            if (generation == Interlocked.Read(ref _streamGeneration) && LastTurnOutcome.Length == 0)
            {
                LastTurnOutcome = "error";
                SetError(e.Message);
                Raise(StoreEvent.Error);
            }
        }
        catch (Exception e)
        {
            if (generation == Interlocked.Read(ref _streamGeneration) && LastTurnOutcome.Length == 0)
            {
                LastTurnOutcome = "error";
                SetError("内部错误，请重试");
                try { PumpFaulted?.Invoke(e); } catch (Exception) { }
                Raise(StoreEvent.Error);
            }
        }
        finally
        {
            cts.Dispose();
            if (generation == Interlocked.Read(ref _streamGeneration))
            {
                if (LastTurnOutcome.Length == 0) LastTurnOutcome = "cancelled";
                lock (_lock)
                {
                    foreach (var msg in Messages)
                    {
                        if (msg.Streaming) msg.Streaming = false;
                    }
                }
                IsStreaming = false;
                _streamCts = null;
                Raise(StoreEvent.StreamFinished);
            }
        }
    }

    /// <summary>Steer the running turn (queued for the next segment).</summary>
    public async Task<(bool Success, string Disposition)> SteerAsync(string text, CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        var trimmed = text.Trim();
        if (string.IsNullOrEmpty(sessionId) || trimmed.Length == 0) return (false, "");
        try
        {
            var receipt = await _api.SteerAsync(sessionId, trimmed, ct);
            return (receipt.Success, receipt.Disposition);
        }
        catch (FachuanException e)
        {
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return (false, "");
        }
    }

    public async Task<bool> CompactAsync(CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (string.IsNullOrEmpty(sessionId) || IsCompacting || IsStreaming) return false;
        IsCompacting = true;
        Raise(StoreEvent.Status);
        try
        {
            var receipt = await _api.CompactAsync(sessionId, ct);
            // Drop a stale compaction result if the user switched sessions while it was running.
            if (ActiveSessionId == sessionId)
            {
                if (receipt.ContextUsedTokens is { } used) ContextUsedTokens = used;
                if (receipt.ContextTotalTokens is { } total) ContextTotalTokens = total;
            }
            return receipt.Compacted;
        }
        catch (FachuanException e)
        {
            SetError(e.Message);
            Raise(StoreEvent.Error);
            return false;
        }
        finally
        {
            IsCompacting = false;
            Raise(StoreEvent.Status);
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
            if (ActiveSessionId != sessionId) return; // switched sessions while loading
            Stats = stats;
            Raise(StoreEvent.Status);
        }
        catch (FachuanException)
        {
            // stats are best-effort
        }
    }

    public async Task StopAsync(CancellationToken ct = default)
    {
        var sessionId = ActiveSessionId;
        if (string.IsNullOrEmpty(sessionId)) return;
        var cts = _streamCts;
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
            else
            {
                SetError(e.Message);
                Raise(StoreEvent.Error);
            }
        }
    }

    public void Dispose()
    {
        _disposed = true;
        FlushDraft();
        Interlocked.Increment(ref _streamGeneration);
        try { _tickTimer?.Dispose(); } catch (ObjectDisposedException) { }
        try
        {
            _streamCts?.Cancel();
        }
        catch (Exception)
        {
            // Never let a cancellation callback abort orderly teardown.
        }
        try { _streamCts?.Dispose(); } catch (Exception) { }
    }
}
