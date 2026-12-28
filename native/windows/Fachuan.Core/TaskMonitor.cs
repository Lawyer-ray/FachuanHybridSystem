using System.Text.Json;

namespace Fachuan.Core;

// MARK: - Global task state

/// <summary>
/// Lifecycle of a background task. The backend enum is <c>queued</c> / <c>running</c> /
/// <c>succeeded</c> / <c>failed</c> / <c>cancelled</c> (<c>session.py</c> TaskState); anything else
/// parses to <see cref="Unknown"/> — in particular the legacy <c>pending</c> spelling that some
/// Windows call sites still treated as active is NOT an active state (macOS <c>TaskItem.State</c>).
/// </summary>
public enum TaskState
{
    Unknown,
    Queued,
    Running,
    Succeeded,
    Failed,
    Cancelled,
}

public static class TaskStates
{
    /// <summary>Trimmed, case-insensitive parse; unknown/blank/<c>pending</c> → <see cref="TaskState.Unknown"/>.</summary>
    public static TaskState Parse(string? raw) => ((raw ?? "").Trim().ToLowerInvariant()) switch
    {
        "queued" => TaskState.Queued,
        "running" => TaskState.Running,
        "succeeded" => TaskState.Succeeded,
        "failed" => TaskState.Failed,
        "cancelled" => TaskState.Cancelled,
        _ => TaskState.Unknown,
    };

    public static bool IsActive(this TaskState state) => state is TaskState.Queued or TaskState.Running;

    public static bool IsTerminal(this TaskState state) =>
        state is TaskState.Succeeded or TaskState.Failed or TaskState.Cancelled;

    /// <summary>Wire spelling used in dedupe keys and copied back into receipts.</summary>
    public static string Wire(this TaskState state) => state switch
    {
        TaskState.Queued => "queued",
        TaskState.Running => "running",
        TaskState.Succeeded => "succeeded",
        TaskState.Failed => "failed",
        TaskState.Cancelled => "cancelled",
        _ => "unknown",
    };
}

/// <summary>Whether the row still reflects a task the server confirms (vs. a 404/renamed task).</summary>
public enum TaskVerification
{
    VerifiedTask,
    Unavailable,
}

// MARK: - Task item

/// <summary>One background task row (macOS <c>TaskItem</c>), keyed by session.</summary>
public sealed class TaskItem
{
    public string SessionId { get; set; } = "";
    public string? TaskId { get; set; }
    public string Title { get; set; } = "";
    public TaskState State { get; set; } = TaskState.Unknown;
    public string? TaskError { get; set; }
    public string? TaskFinishedAt { get; set; }
    public string? UpdatedAt { get; set; }
    public SessionScope? Scope { get; set; }
    public TaskVerification Verification { get; set; } = TaskVerification.VerifiedTask;

    public string Id => SessionId;

    /// <summary>Version used to de-duplicate terminal notices: finish time, else last update.</summary>
    public string TerminalVersion =>
        !string.IsNullOrEmpty(TaskFinishedAt) ? TaskFinishedAt! : UpdatedAt ?? "";

    /// <summary>
    /// Adapts <c>TaskOut</c> (<c>POST /agent/tasks</c>, <c>GET /agent/tasks/{session_id}</c>).
    /// A blank <c>session_id</c> yields null: the receipt carries nothing addressable.
    /// </summary>
    public static TaskItem? FromReceipt(AgentTaskReceipt receipt, SessionScope? scope = null)
    {
        var sessionId = (receipt.SessionId ?? "").Trim();
        if (sessionId.Length == 0) return null;
        var taskId = (receipt.TaskId ?? "").Trim();
        return new TaskItem
        {
            SessionId = sessionId,
            TaskId = taskId.Length == 0 ? null : taskId,
            Title = receipt.Title ?? "",
            State = TaskStates.Parse(receipt.TaskState),
            Scope = scope,
            Verification = TaskVerification.VerifiedTask,
        };
    }

    /// <summary>
    /// Adapts one <c>listSessions</c> row; null unless the row is an <c>origin=task</c> session
    /// (mirrors macOS <c>applySessionRows</c>, which skips every other origin).
    /// </summary>
    public static TaskItem? FromSession(AgentSession row, SessionScope? scope = null)
    {
        if (!string.Equals((row.Origin ?? "").Trim(), "task", StringComparison.OrdinalIgnoreCase)) return null;
        var sessionId = (row.SessionId ?? "").Trim();
        if (sessionId.Length == 0) return null;
        var taskId = (row.TaskId ?? "").Trim();
        return new TaskItem
        {
            SessionId = sessionId,
            TaskId = taskId.Length == 0 ? null : taskId,
            Title = row.Title ?? "",
            State = TaskStates.Parse(row.TaskState),
            TaskError = row.TaskError,
            TaskFinishedAt = row.TaskFinishedAt,
            UpdatedAt = row.UpdatedAt,
            Scope = scope,
            Verification = TaskVerification.VerifiedTask,
        };
    }
}

// MARK: - Application-wide pending index

public enum PendingKind
{
    Approval,
    Question,
}

public static class PendingKinds
{
    public static string Wire(this PendingKind kind) => kind == PendingKind.Approval ? "approval" : "question";
}

public enum PendingSource
{
    Sse,
    Snapshot,
    Observed,
}

public enum PendingOwnership
{
    VerifiedSession,
    UnverifiedSession,
    Unassigned,
}

/// <summary>
/// De-duplication key of a pending item: <c>(account, session_id, type, item_id)</c>. A blank
/// <see cref="SessionId"/> means the server sent no session and never matches any session.
/// </summary>
public readonly record struct PendingKey(string AccountId, string SessionId, PendingKind Kind, string ItemId)
{
    public static PendingKey Create(string accountId, string? sessionId, PendingKind kind, string itemId) =>
        new((accountId ?? "").Trim(), Normalize(sessionId), kind, (itemId ?? "").Trim());

    public static string Normalize(string? sessionId) => (sessionId ?? "").Trim();

    public string Id => $"{SessionId}|{Kind.Wire()}|{ItemId}";
}

public sealed class PendingEntry
{
    public PendingKey Key { get; init; }
    public PendingApproval? Approval { get; set; }
    public PendingQuestion? Question { get; set; }
    public HashSet<PendingSource> Sources { get; init; } = new();
    public PendingOwnership Ownership { get; set; } = PendingOwnership.Unassigned;
    public bool Stale { get; set; }
    /// <summary>Arrival generation; kept when a later SSE/snapshot frame only refreshes fields.</summary>
    public ulong ArrivedSeq { get; init; }

    public string Id => Key.Id;
    public bool IsActionable => Ownership == PendingOwnership.VerifiedSession && !Stale;
}

/// <summary>
/// Application-wide pending index (macOS <c>PendingIndex</c>): SSE frames and full snapshots share
/// one table keyed by <see cref="PendingKey"/>. Locally decided items leave a tombstone so a late
/// older snapshot cannot revive them; a new entry advances <see cref="Sequence"/> (the generation a
/// snapshot pass compares against), refreshed entries keep their first arrival generation.
/// </summary>
public sealed class PendingIndex
{
    private readonly Dictionary<PendingKey, PendingEntry> _entries = new();
    private readonly HashSet<PendingKey> _handled = new();

    public PendingIndex(string accountId = "account")
    {
        AccountId = (accountId ?? "").Trim();
    }

    public string AccountId { get; }
    public ulong Sequence { get; private set; }
    public int Count => _entries.Count;
    public int HandledCount => _handled.Count;
    public IReadOnlyDictionary<PendingKey, PendingEntry> Entries => _entries;

    public IReadOnlyList<PendingEntry> AllEntries =>
        _entries.Values.OrderBy(entry => entry.ArrivedSeq).ToList();

    /// <summary>Generation to hold before a snapshot request; entries arriving later are "in flight".</summary>
    public ulong BeginSnapshot() => Sequence;

    public bool IsHandled(PendingKey key) => _handled.Contains(key);

    public PendingKey KeyFor(PendingKind kind, string? sessionId, string itemId) =>
        PendingKey.Create(AccountId, sessionId, kind, itemId);

    // MARK: Ingestion

    public void IngestSseApproval(PendingApproval row, IReadOnlySet<string> verifiedSessionIds) =>
        UpsertApproval(row, verifiedSessionIds, PendingSource.Sse);

    public void IngestSseQuestion(PendingQuestion row, IReadOnlySet<string> verifiedSessionIds) =>
        UpsertQuestion(row, verifiedSessionIds, PendingSource.Sse);

    /// <summary>
    /// Merges a polled snapshot. With <paramref name="complete"/> false (e.g. the endpoint returned
    /// its maximum page) nothing is removed; otherwise entries this pass did not see and that
    /// arrived before <paramref name="startedAt"/> are dropped. Returns the removed count.
    /// </summary>
    public int MergeApprovalsSnapshot(
        IReadOnlyList<PendingApproval> rows,
        IReadOnlySet<string> verifiedSessionIds,
        ulong startedAt,
        bool complete)
    {
        var seen = new HashSet<PendingKey>();
        foreach (var row in rows)
        {
            var itemId = (row.ApprovalId ?? "").Trim();
            if (itemId.Length > 0) seen.Add(KeyFor(PendingKind.Approval, row.SessionId, itemId));
            UpsertApproval(row, verifiedSessionIds, PendingSource.Snapshot);
        }
        return complete ? RemoveAbsent(PendingKind.Approval, seen, startedAt, confirmedOnly: false) : 0;
    }

    public int MergeQuestionsSnapshot(
        IReadOnlyList<PendingQuestion> rows,
        IReadOnlySet<string> verifiedSessionIds,
        ulong startedAt,
        bool complete)
    {
        var seen = new HashSet<PendingKey>();
        foreach (var row in rows)
        {
            var itemId = (row.QuestionId ?? "").Trim();
            if (itemId.Length > 0) seen.Add(KeyFor(PendingKind.Question, row.SessionId, itemId));
            UpsertQuestion(row, verifiedSessionIds, PendingSource.Snapshot);
        }
        return complete ? RemoveAbsent(PendingKind.Question, seen, startedAt, confirmedOnly: false) : 0;
    }

    /// <summary>Incomplete observation: merge only, never delete.</summary>
    public void ObserveApprovals(IReadOnlyList<PendingApproval> rows, IReadOnlySet<string> verifiedSessionIds)
    {
        foreach (var row in rows) UpsertApproval(row, verifiedSessionIds, PendingSource.Observed);
    }

    public void ObserveQuestions(IReadOnlyList<PendingQuestion> rows, IReadOnlySet<string> verifiedSessionIds)
    {
        foreach (var row in rows) UpsertQuestion(row, verifiedSessionIds, PendingSource.Observed);
    }

    /// <summary>
    /// Observation snapshot with no generation to compare against: only entries a previous server
    /// snapshot already confirmed (source <c>snapshot</c>/<c>observed</c>) may be dropped, so a pure
    /// SSE arrival that landed while the fetch was in flight is never removed.
    /// </summary>
    public int MergeObservedApprovalsSnapshot(
        IReadOnlyList<PendingApproval> rows,
        IReadOnlySet<string> verifiedSessionIds,
        bool complete)
    {
        var seen = new HashSet<PendingKey>();
        foreach (var row in rows)
        {
            var itemId = (row.ApprovalId ?? "").Trim();
            if (itemId.Length > 0) seen.Add(KeyFor(PendingKind.Approval, row.SessionId, itemId));
            UpsertApproval(row, verifiedSessionIds, PendingSource.Observed);
        }
        return complete ? RemoveAbsent(PendingKind.Approval, seen, 0, confirmedOnly: true) : 0;
    }

    public int MergeObservedQuestionsSnapshot(
        IReadOnlyList<PendingQuestion> rows,
        IReadOnlySet<string> verifiedSessionIds,
        bool complete)
    {
        var seen = new HashSet<PendingKey>();
        foreach (var row in rows)
        {
            var itemId = (row.QuestionId ?? "").Trim();
            if (itemId.Length > 0) seen.Add(KeyFor(PendingKind.Question, row.SessionId, itemId));
            UpsertQuestion(row, verifiedSessionIds, PendingSource.Observed);
        }
        return complete ? RemoveAbsent(PendingKind.Question, seen, 0, confirmedOnly: true) : 0;
    }

    // MARK: Ownership / tombstones

    /// <summary>
    /// Once a session's ownership is confirmed, entries parked as
    /// <see cref="PendingOwnership.UnverifiedSession"/> in that session become actionable.
    /// Entries without a session id are never claimed.
    /// </summary>
    public int ClaimVerifiedSessions(IReadOnlySet<string> verifiedSessionIds)
    {
        if (verifiedSessionIds.Count == 0) return 0;
        var claimed = 0;
        foreach (var entry in _entries.Values)
        {
            if (entry.Ownership != PendingOwnership.UnverifiedSession) continue;
            if (entry.Key.SessionId.Length == 0) continue;
            if (!verifiedSessionIds.Contains(entry.Key.SessionId)) continue;
            entry.Ownership = PendingOwnership.VerifiedSession;
            claimed++;
        }
        return claimed;
    }

    /// <summary>Locally decided item: drop the row and leave a tombstone.</summary>
    public void MarkHandled(PendingKey key)
    {
        _entries.Remove(key);
        _handled.Add(key);
        Sequence += 1;
    }

    // MARK: Lookups

    public PendingEntry? FindApproval(PendingApproval row) =>
        Find(PendingKind.Approval, row.ApprovalId, row.SessionId);

    public PendingEntry? FindQuestion(PendingQuestion row) =>
        Find(PendingKind.Question, row.QuestionId, row.SessionId);

    public IReadOnlyList<PendingApproval> Approvals(string? sessionId) =>
        ForSession(PendingKind.Approval, sessionId)
            .Where(entry => entry.Approval is not null)
            .Select(entry => entry.Approval!)
            .ToList();

    public IReadOnlyList<PendingQuestion> Questions(string? sessionId) =>
        ForSession(PendingKind.Question, sessionId)
            .Where(entry => entry.Question is not null)
            .Select(entry => entry.Question!)
            .ToList();

    public IReadOnlyList<PendingEntry> UnassignedEntries =>
        _entries.Values
            .Where(entry => entry.Ownership == PendingOwnership.Unassigned)
            .OrderBy(entry => entry.ArrivedSeq)
            .ToList();

    public IReadOnlyList<PendingEntry> UnverifiedEntries =>
        _entries.Values
            .Where(entry => entry.Ownership == PendingOwnership.UnverifiedSession)
            .OrderBy(entry => entry.ArrivedSeq)
            .ToList();

    private IReadOnlyList<PendingEntry> ForSession(PendingKind kind, string? sessionId)
    {
        var sid = PendingKey.Normalize(sessionId);
        if (sid.Length == 0) return Array.Empty<PendingEntry>();
        return _entries.Values
            .Where(entry => entry.Key.Kind == kind
                && entry.Key.SessionId == sid
                && entry.Ownership == PendingOwnership.VerifiedSession)
            .OrderBy(entry => entry.ArrivedSeq)
            .ToList();
    }

    private PendingEntry? Find(PendingKind kind, string itemId, string? sessionId)
    {
        var id = (itemId ?? "").Trim();
        if (id.Length == 0) return null;
        return _entries.TryGetValue(KeyFor(kind, sessionId, id), out var entry) ? entry : null;
    }

    // MARK: Upsert internals

    private void UpsertApproval(PendingApproval row, IReadOnlySet<string> verifiedSessionIds, PendingSource source)
    {
        var itemId = (row.ApprovalId ?? "").Trim();
        if (itemId.Length == 0) return;
        var sessionId = PendingKey.Normalize(row.SessionId);
        var key = KeyFor(PendingKind.Approval, sessionId, itemId);
        if (_handled.Contains(key)) return;
        _entries.TryGetValue(key, out var existing);
        if (existing is null) Sequence += 1;
        var merged = MergeApproval(existing?.Approval, row, fromSnapshot: source == PendingSource.Snapshot);
        var sources = existing is null
            ? new HashSet<PendingSource>()
            : new HashSet<PendingSource>(existing.Sources);
        sources.Add(source);
        _entries[key] = new PendingEntry
        {
            Key = key,
            Approval = merged,
            Sources = sources,
            Ownership = OwnershipFor(sessionId, verifiedSessionIds),
            Stale = merged.WaiterDead,
            ArrivedSeq = existing?.ArrivedSeq ?? Sequence,
        };
    }

    private void UpsertQuestion(PendingQuestion row, IReadOnlySet<string> verifiedSessionIds, PendingSource source)
    {
        var itemId = (row.QuestionId ?? "").Trim();
        if (itemId.Length == 0) return;
        var sessionId = PendingKey.Normalize(row.SessionId);
        var key = KeyFor(PendingKind.Question, sessionId, itemId);
        if (_handled.Contains(key)) return;
        _entries.TryGetValue(key, out var existing);
        if (existing is null) Sequence += 1;
        var merged = MergeQuestion(existing?.Question, row);
        var sources = existing is null
            ? new HashSet<PendingSource>()
            : new HashSet<PendingSource>(existing.Sources);
        sources.Add(source);
        _entries[key] = new PendingEntry
        {
            Key = key,
            Question = merged,
            Sources = sources,
            Ownership = OwnershipFor(sessionId, verifiedSessionIds),
            Stale = false,
            ArrivedSeq = existing?.ArrivedSeq ?? Sequence,
        };
    }

    private int RemoveAbsent(PendingKind kind, HashSet<PendingKey> seen, ulong startedAt, bool confirmedOnly)
    {
        var victims = new List<PendingKey>();
        foreach (var (key, entry) in _entries)
        {
            if (!string.Equals(key.AccountId, AccountId, StringComparison.Ordinal)) continue;
            if (key.Kind != kind) continue;
            if (seen.Contains(key)) continue;
            if (confirmedOnly)
            {
                var confirmed = entry.Sources.Contains(PendingSource.Snapshot)
                    || entry.Sources.Contains(PendingSource.Observed);
                if (!confirmed) continue;
            }
            else if (entry.ArrivedSeq > startedAt)
            {
                continue;
            }
            victims.Add(key);
        }
        var removed = 0;
        foreach (var key in victims)
        {
            _entries.Remove(key);
            if (!_handled.Contains(key)) removed++;
        }
        return removed;
    }

    private static PendingOwnership OwnershipFor(string sessionId, IReadOnlySet<string> verifiedSessionIds)
    {
        if (sessionId.Length == 0) return PendingOwnership.Unassigned;
        return verifiedSessionIds.Contains(sessionId)
            ? PendingOwnership.VerifiedSession
            : PendingOwnership.UnverifiedSession;
    }

    private static PendingApproval MergeApproval(PendingApproval? existing, PendingApproval incoming, bool fromSnapshot)
    {
        if (existing is null) return CopyApproval(incoming);
        var merged = CopyApproval(existing);
        if (!string.IsNullOrEmpty(incoming.ToolName)) merged.ToolName = incoming.ToolName;
        if (HasToolArgs(incoming.ToolArgs)) merged.ToolArgs = incoming.ToolArgs;
        if (!string.IsNullOrEmpty(incoming.Message)) merged.Message = incoming.Message;
        if (!string.IsNullOrEmpty(incoming.RiskLevel)) merged.RiskLevel = incoming.RiskLevel;
        if (incoming.NeedsSecondConfirmation) merged.NeedsSecondConfirmation = true;
        if (!string.IsNullOrEmpty(incoming.Agent)) merged.Agent = incoming.Agent;
        if (!string.IsNullOrEmpty(incoming.CreatedAt)) merged.CreatedAt = incoming.CreatedAt;
        if (PendingKey.Normalize(merged.SessionId).Length == 0
            && PendingKey.Normalize(incoming.SessionId).Length > 0)
        {
            merged.SessionId = incoming.SessionId;
        }
        if (fromSnapshot) merged.WaiterDead = incoming.WaiterDead;
        else if (incoming.WaiterDead) merged.WaiterDead = true;
        return merged;
    }

    private static PendingQuestion MergeQuestion(PendingQuestion? existing, PendingQuestion incoming)
    {
        if (existing is null) return CopyQuestion(incoming);
        var merged = CopyQuestion(existing);
        if (incoming.Questions.Count > 0 && merged.Questions.Count == 0) merged.Questions = incoming.Questions;
        merged.TimeoutSeconds ??= incoming.TimeoutSeconds;
        if (!string.IsNullOrEmpty(incoming.AgentKind)) merged.AgentKind = incoming.AgentKind;
        if (!string.IsNullOrEmpty(incoming.Submitted)) merged.Submitted = incoming.Submitted;
        if (!string.IsNullOrEmpty(incoming.CreatedAt)) merged.CreatedAt = incoming.CreatedAt;
        if (PendingKey.Normalize(merged.SessionId).Length == 0
            && PendingKey.Normalize(incoming.SessionId).Length > 0)
        {
            merged.SessionId = incoming.SessionId;
        }
        return merged;
    }

    private static bool HasToolArgs(JsonElement args) => args.ValueKind switch
    {
        JsonValueKind.Undefined or JsonValueKind.Null => false,
        JsonValueKind.Object => args.EnumerateObject().Any(),
        JsonValueKind.Array => args.GetArrayLength() > 0,
        JsonValueKind.String => !string.IsNullOrWhiteSpace(args.GetString()),
        _ => true,
    };

    private static PendingApproval CopyApproval(PendingApproval source) => new()
    {
        ApprovalId = source.ApprovalId,
        SessionId = source.SessionId,
        ToolName = source.ToolName,
        ToolArgs = source.ToolArgs,
        Message = source.Message,
        RiskLevel = source.RiskLevel,
        NeedsSecondConfirmation = source.NeedsSecondConfirmation,
        Agent = source.Agent,
        WaiterDead = source.WaiterDead,
        CreatedAt = source.CreatedAt,
    };

    private static PendingQuestion CopyQuestion(PendingQuestion source) => new()
    {
        QuestionId = source.QuestionId,
        SessionId = source.SessionId,
        Questions = new List<QuestionSpec>(source.Questions),
        TimeoutSeconds = source.TimeoutSeconds,
        AgentKind = source.AgentKind,
        Submitted = source.Submitted,
        CreatedAt = source.CreatedAt,
    };
}

// MARK: - Notices

/// <summary>
/// Transition notice for a background task (macOS <c>TaskNotice</c>). Title/body are fixed copy:
/// never interpolate case names, session titles, error text or tool arguments into it
/// (<see cref="ToastCopy"/> shares the same rule).
/// </summary>
public sealed class TaskNotice
{
    public string AccountId { get; init; } = "";
    public string SessionId { get; init; } = "";
    public string? TaskId { get; init; }
    public TaskState State { get; init; } = TaskState.Unknown;
    public string Version { get; init; } = "";

    public string DedupeKey =>
        $"{AccountId}|{SessionId}|{TaskId ?? ""}|{State.Wire()}|{Version}";

    public string Title => State switch
    {
        TaskState.Succeeded => "后台任务已完成",
        TaskState.Failed => "后台任务失败",
        TaskState.Cancelled => "后台任务已取消",
        _ => "后台任务状态更新",
    };

    /// <summary>Generic description only — no case name, session title, error body or tool args.</summary>
    public string Body => State switch
    {
        TaskState.Succeeded => "一项后台任务已完成，打开法穿查看。",
        TaskState.Failed => "一项后台任务未完成，打开法穿查看。",
        TaskState.Cancelled => "一项后台任务已取消。",
        _ => "一项后台任务状态已更新，打开法穿查看。",
    };

    /// <summary>Opaque routing payload for the toast: session/account ids and the notice id only.</summary>
    public IReadOnlyDictionary<string, string> UserInfo => new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["sessionId"] = SessionId,
        ["accountID"] = AccountId,
        ["noticeID"] = DedupeKey,
    };
}

/// <summary>
/// Transition detector behind <see cref="TaskNotice"/> (macOS <c>handleTransition</c>): a task that
/// is first seen active and later observed terminal notifies once per
/// <see cref="TaskNotice.DedupeKey"/>. Tasks that start out terminal never notify.
/// </summary>
public sealed class TaskNoticeEmitter
{
    private readonly HashSet<string> _activeObserved = new(StringComparer.Ordinal);
    private readonly HashSet<string> _notified = new(StringComparer.Ordinal);

    public TaskNoticeEmitter(string accountId)
    {
        AccountId = (accountId ?? "").Trim();
    }

    public string AccountId { get; }

    public bool HasNotified(string dedupeKey) => _notified.Contains(dedupeKey);

    /// <summary>Feeds one observed task state; returns the notice to raise, or null.</summary>
    public TaskNotice? Observe(TaskItem item)
    {
        var sessionId = (item.SessionId ?? "").Trim();
        if (sessionId.Length == 0) return null;
        var baseKey = $"{AccountId}|{sessionId}|{item.TaskId ?? ""}";
        if (item.State.IsActive())
        {
            _activeObserved.Add(baseKey);
            return null;
        }
        if (!item.State.IsTerminal()) return null;
        if (!_activeObserved.Remove(baseKey)) return null;
        var notice = new TaskNotice
        {
            AccountId = AccountId,
            SessionId = sessionId,
            TaskId = item.TaskId,
            State = item.State,
            Version = item.TerminalVersion,
        };
        return _notified.Add(notice.DedupeKey) ? notice : null;
    }

    public void Reset()
    {
        _activeObserved.Clear();
        _notified.Clear();
    }
}

// MARK: - Cancellation receipts

public enum TaskCancelOutcomeKind
{
    Cancelled,
    NotCancelled,
    RunningUnsupported,
    Failed,
}

/// <summary>Outcome of a cancel attempt. Only <see cref="TaskCancelOutcomeKind.Cancelled"/> means the
/// server confirmed the cancel; a 200 response with <c>success=false</c> is never optimistic.</summary>
public sealed record TaskCancelOutcome(TaskCancelOutcomeKind Kind, string Message)
{
    public bool IsCancelled => Kind == TaskCancelOutcomeKind.Cancelled;
    /// <summary>False only for a transport/server failure where the task state is unknown.</summary>
    public bool IsSettled => Kind != TaskCancelOutcomeKind.Failed;
    public bool NeedsResync => Kind == TaskCancelOutcomeKind.Failed;
}

/// <summary>
/// Pure interpretation of <c>DELETE /agent/tasks/{session_id}</c>: 200 <c>{success:false}</c> when
/// the task already reached a terminal state, 409 when the task is running or the queue cannot drop
/// it. There is no idempotency key, so the receipt — not the status code — is the source of truth.
/// </summary>
public static class TaskCancel
{
    public const string MissingTaskMessage = "未找到可取消的任务。";
    public const string AlreadyFinishedMessage = "任务已结束，无需取消。";
    public const string DefaultNotCancelledMessage = "任务未能取消。";
    public const string DefaultRunningMessage = "任务已开始，暂不支持中止。";

    /// <summary>
    /// Guards before sending the request: only a verified, still-active task may be cancelled.
    /// Returns null when the request may proceed.
    /// </summary>
    public static TaskCancelOutcome? Precheck(TaskItem? item)
    {
        if (item is null || item.Verification != TaskVerification.VerifiedTask)
            return new TaskCancelOutcome(TaskCancelOutcomeKind.Failed, MissingTaskMessage);
        if (!item.State.IsActive())
            return new TaskCancelOutcome(TaskCancelOutcomeKind.NotCancelled, AlreadyFinishedMessage);
        return null;
    }

    /// <summary>Interprets the 200 body. <c>success=false</c> stays <see cref="TaskCancelOutcomeKind.NotCancelled"/>.</summary>
    public static TaskCancelOutcome Interpret(TaskCancelReceipt receipt)
    {
        if (receipt.Success) return new TaskCancelOutcome(TaskCancelOutcomeKind.Cancelled, "");
        var message = string.IsNullOrWhiteSpace(receipt.Message)
            ? DefaultNotCancelledMessage
            : receipt.Message.Trim();
        return new TaskCancelOutcome(TaskCancelOutcomeKind.NotCancelled, message);
    }

    /// <summary>
    /// Interprets a non-2xx delete: 409 is the server refusing because the task is running (a
    /// settled outcome, not a transport failure); anything else leaves the state unknown.
    /// </summary>
    public static TaskCancelOutcome InterpretHttpFailure(int statusCode, string? serverMessage)
    {
        var message = string.IsNullOrWhiteSpace(serverMessage) ? null : serverMessage.Trim();
        if (statusCode == 409)
            return new TaskCancelOutcome(TaskCancelOutcomeKind.RunningUnsupported, message ?? DefaultRunningMessage);
        return new TaskCancelOutcome(TaskCancelOutcomeKind.Failed, message ?? $"取消请求失败（HTTP {statusCode}）。");
    }

    /// <summary>
    /// State to write back after a receipt: success takes the receipt's state (cancelled when
    /// blank); a failed cancel only adopts the receipt's state when it is terminal.
    /// </summary>
    public static TaskState ResolveState(TaskCancelReceipt receipt, TaskState current)
    {
        var parsed = TaskStates.Parse(receipt.TaskState);
        if (receipt.Success) return parsed == TaskState.Unknown ? TaskState.Cancelled : parsed;
        return parsed.IsTerminal() ? parsed : current;
    }
}

// MARK: - Polling cadence

/// <summary>
/// Polling cadence model (macOS <c>TaskPollingPolicy</c>): 8s while work is active, 30s when idle,
/// doubling on consecutive failed passes up to a 60s cap. Pure values — no timer is started here.
/// </summary>
public sealed record TaskPollingPolicy
{
    public int ActiveIntervalSeconds { get; init; } = 8;
    public int IdleIntervalSeconds { get; init; } = 30;
    public int MaxBackoffSeconds { get; init; } = 60;
    public int SessionsLimit { get; init; } = 200;
    public int MaxTaskDetailPerPass { get; init; } = 4;
    public int MaxBackgroundPerPass { get; init; } = 4;

    public static TaskPollingPolicy Default { get; } = new();

    /// <summary>Delay before the next pass; the failure exponent is capped at 3 and at the 60s ceiling.</summary>
    public int NextDelaySeconds(bool hasActiveWork, int consecutiveFailures)
    {
        var baseSeconds = hasActiveWork ? ActiveIntervalSeconds : IdleIntervalSeconds;
        var exponent = Math.Min(Math.Max(consecutiveFailures, 0), 3);
        return Math.Min(MaxBackoffSeconds, baseSeconds << exponent);
    }

    /// <summary>Anything worth polling fast for: active task, actionable pending, running background, streaming.</summary>
    public static bool HasActiveWork(
        IEnumerable<TaskItem> tasks,
        PendingIndex pending,
        IEnumerable<BackgroundOut> background,
        bool selectedStreaming)
    {
        if (selectedStreaming) return true;
        if (tasks.Any(task => task.State.IsActive())) return true;
        if (pending.AllEntries.Any(entry => entry.IsActionable)) return true;
        return background.Any(item => item.Running > 0);
    }
}

// MARK: - Task center model

// TaskCenterCategory / TaskCenterEntryKind are declared in ContextMenuPlanner.cs (the menu planner
// needed them before the task center existed); the label tables below extend them here.

public static class TaskCenterCategories
{
    public static string Title(this TaskCenterCategory category) => category switch
    {
        TaskCenterCategory.Pending => "待处理",
        TaskCenterCategory.Running => "运行中",
        _ => "已结束",
    };
}

public enum TaskCenterStatusTone
{
    Pending,
    Running,
    Success,
    Failure,
    Muted,
}

public static class TaskCenterEntryKinds
{
    public static string DisplayName(this TaskCenterEntryKind kind) => kind switch
    {
        TaskCenterEntryKind.Approval => "工具审批",
        TaskCenterEntryKind.Question => "待答提问",
        TaskCenterEntryKind.ChatRun => "在线聊天",
        TaskCenterEntryKind.SessionSubtask => "会话内后台子任务",
        TaskCenterEntryKind.StandaloneTask => "独立任务",
        TaskCenterEntryKind.FollowUpJob => "后续综合",
        _ => "其他后台工作",
    };

    /// <summary>
    /// <c>BackgroundOut.items[].kind</c> only has turn / subtask / task; synthesis-style jobs are
    /// matched by keyword, and an unknown kind never impersonates a synthesis job.
    /// </summary>
    public static TaskCenterEntryKind FromBackgroundKind(string? raw)
    {
        var trimmed = (raw ?? "").Trim();
        switch (trimmed.ToLowerInvariant())
        {
            case "turn": return TaskCenterEntryKind.ChatRun;
            case "subtask": return TaskCenterEntryKind.SessionSubtask;
            case "task": return TaskCenterEntryKind.StandaloneTask;
            case "": return TaskCenterEntryKind.Other;
        }
        var lower = trimmed.ToLowerInvariant();
        if (lower.Contains("synthesis", StringComparison.Ordinal)
            || lower.Contains("job", StringComparison.Ordinal)
            || lower.Contains("follow", StringComparison.Ordinal))
        {
            return TaskCenterEntryKind.FollowUpJob;
        }
        return TaskCenterEntryKind.Other;
    }
}

/// <summary>One row of the task center; every field derives from <see cref="TaskMonitor"/> values.</summary>
public sealed class TaskCenterEntry
{
    public string Id { get; init; } = "";
    public TaskCenterEntryKind Kind { get; init; } = TaskCenterEntryKind.Other;
    public TaskCenterCategory Category { get; init; } = TaskCenterCategory.Ended;
    /// <summary>Non-null only when the entry is unambiguously bound to a case; drives case filtering.</summary>
    public long? CaseId { get; init; }
    public string ScopeText { get; init; } = "";
    public string Title { get; init; } = "";
    public string TypeText { get; init; } = "";
    public string? UpdatedAt { get; init; }
    public string StatusText { get; init; } = "";
    public TaskCenterStatusTone StatusTone { get; init; } = TaskCenterStatusTone.Muted;
    public string NextStepText { get; init; } = "";
    public string? FailureReason { get; init; }
    public string? SessionId { get; init; }
    public bool IsFailed { get; init; }
    public bool SupportsCancel { get; init; }
    public bool RequiresResync { get; init; }

    internal int SortPriority { get; init; }
    internal string SortTimestamp { get; init; } = "";
    internal ulong SortSequence { get; init; }

    public bool CanOpenSession =>
        SessionId is not null && SessionId.Trim().Length > 0;

    /// <summary>
    /// Running standalone tasks cannot be force-stopped (cancel is only offered while queued).
    /// Decided from structured fields, never from display copy.
    /// </summary>
    public bool ShowsRunningLockHint =>
        Kind == TaskCenterEntryKind.StandaloneTask
        && Category == TaskCenterCategory.Running
        && StatusTone == TaskCenterStatusTone.Running;
}

/// <summary>Row feedback for a cancel attempt (macOS <c>TaskCenterCancelFeedback</c>).</summary>
public sealed record TaskCenterCancelFeedback(string Text, TaskCenterStatusTone Tone, bool IsSettled)
{
    /// <summary>True only for a transport/server failure where the task state is unknown.</summary>
    public bool NeedsResync => !IsSettled;
}

/// <summary>
/// Grouping / filtering / sorting / empty-state model over task-monitor values
/// (macOS <c>TaskCenterModel</c>). Entries come from tasks, <c>/background</c> items and pending
/// entries; a task session that also appears as a <c>kind=task</c> background item is kept once.
/// </summary>
public sealed class TaskCenterModel
{
    private readonly List<TaskCenterEntry> _entries = new();

    public TaskCenterModel(
        IReadOnlyList<TaskItem>? tasks = null,
        PendingIndex? pending = null,
        IReadOnlyDictionary<string, BackgroundOut>? background = null,
        IReadOnlyDictionary<string, SessionScope>? sessionScopes = null)
    {
        var taskRows = tasks ?? Array.Empty<TaskItem>();
        var scopes = sessionScopes;

        foreach (var task in taskRows) _entries.Add(TaskEntry(task));

        var taskSessionIds = new HashSet<string>(
            taskRows.Select(task => (task.SessionId ?? "").Trim()),
            StringComparer.Ordinal);
        var taskIds = new HashSet<string>(
            taskRows
                .Select(task => (task.TaskId ?? "").Trim())
                .Where(id => id.Length > 0),
            StringComparer.Ordinal);

        if (background is not null)
        {
            foreach (var sessionId in background.Keys.OrderBy(key => key, StringComparer.Ordinal))
            {
                var outRow = background[sessionId];
                foreach (var item in outRow.Items)
                {
                    var isTaskKind = string.Equals((item.Kind ?? "").Trim(), "task", StringComparison.OrdinalIgnoreCase);
                    if (isTaskKind
                        && (taskSessionIds.Contains(sessionId) || taskIds.Contains((item.Id ?? "").Trim())))
                    {
                        continue;
                    }
                    _entries.Add(BackgroundEntry(item, sessionId, taskRows, scopes));
                }
            }
        }

        if (pending is not null)
        {
            foreach (var entry in pending.AllEntries)
            {
                _entries.Add(PendingRow(entry, taskRows, scopes));
            }
        }
    }

    public IReadOnlyList<TaskCenterEntry> AllEntries => _entries;

    public IReadOnlyList<TaskCenterEntry> Entries(TaskCenterCategory category, long? caseId = null) =>
        _entries
            .Where(entry => entry.Category == category && (caseId is null || entry.CaseId == caseId))
            .OrderBy(entry => entry, Comparer<TaskCenterEntry>.Create(CompareEntries))
            .ToList();

    public int Count(TaskCenterCategory category, long? caseId = null) => Entries(category, caseId).Count;

    public string EmptyStateText(TaskCenterCategory category, long? caseId = null)
    {
        var scoped = caseId is not null;
        return category switch
        {
            TaskCenterCategory.Pending => scoped ? "该案件暂无待处理事项" : "暂无待处理事项",
            TaskCenterCategory.Running => scoped ? "该案件当前没有运行中的任务" : "当前没有运行中的任务",
            _ => scoped ? "该案件还没有已结束的任务" : "还没有已结束的任务",
        };
    }

    /// <summary>Cancel-attempt feedback copy; only a failed request asks for a resync.</summary>
    public static TaskCenterCancelFeedback CancelFeedback(TaskCancelOutcome outcome) => outcome.Kind switch
    {
        TaskCancelOutcomeKind.Cancelled => new TaskCenterCancelFeedback(
            "取消成功（服务端回执已确认）", TaskCenterStatusTone.Muted, true),
        TaskCancelOutcomeKind.NotCancelled => new TaskCenterCancelFeedback(
            outcome.Message.Length == 0 ? "任务未能取消（以服务端回执为准）" : outcome.Message,
            TaskCenterStatusTone.Failure, true),
        TaskCancelOutcomeKind.RunningUnsupported => new TaskCenterCancelFeedback(
            outcome.Message.Length == 0 ? "任务已开始运行，暂不支持强停" : outcome.Message,
            TaskCenterStatusTone.Muted, true),
        _ => new TaskCenterCancelFeedback(
            $"取消请求失败：{TrimPeriod(outcome.Message.Length == 0 ? "网络或服务异常" : outcome.Message)}。请点「重新同步」确认任务状态。",
            TaskCenterStatusTone.Failure, false),
    };

    private static string TrimPeriod(string text) => text.EndsWith('。') ? text[..^1] : text;

    private static TaskCenterEntry TaskEntry(TaskItem task)
    {
        var state = task.State;
        var category = state.IsActive() ? TaskCenterCategory.Running : TaskCenterCategory.Ended;
        var (statusText, tone) = state switch
        {
            TaskState.Queued => ("排队中", TaskCenterStatusTone.Pending),
            TaskState.Running => ("运行中", TaskCenterStatusTone.Running),
            TaskState.Succeeded => ("已完成", TaskCenterStatusTone.Success),
            TaskState.Failed => ("失败", TaskCenterStatusTone.Failure),
            TaskState.Cancelled => ("已取消", TaskCenterStatusTone.Muted),
            _ => ("状态未知", TaskCenterStatusTone.Muted),
        };
        if (task.Verification == TaskVerification.Unavailable)
        {
            statusText = "状态不可用";
            tone = TaskCenterStatusTone.Muted;
        }

        var reason = (task.TaskError ?? "").Trim();
        var failureReason = reason.Length == 0 ? null : reason;
        var title = (task.Title ?? "").Trim();
        if (title.Length == 0)
        {
            var taskId = (task.TaskId ?? "").Trim();
            title = taskId.Length > 0 ? $"任务 {taskId}" : "后台任务";
        }

        string nextStep;
        if (task.Verification == TaskVerification.Unavailable)
        {
            nextStep = "任务状态不可用，请重新同步确认";
        }
        else
        {
            nextStep = state switch
            {
                TaskState.Queued => "等待执行；可取消排队（以服务端回执为准）",
                TaskState.Running => "正在运行，不支持强停；回原会话查看进度",
                TaskState.Succeeded => "已完成；打开原会话查看结果",
                TaskState.Failed => failureReason is null
                    ? "任务失败；可重新同步或查看原会话"
                    : $"失败：{failureReason}；可重新同步或查看原会话",
                TaskState.Cancelled => "已取消，无需处理",
                _ => "状态未知；请重新同步确认",
            };
        }

        // 运行中：真正 running 先于 queued；已结束：失败 → 状态未知/不可用 → 已完成 → 已取消。
        var priority = category == TaskCenterCategory.Running
            ? (state == TaskState.Running ? 0 : 1)
            : state == TaskState.Failed ? 0
            : state == TaskState.Unknown || task.Verification == TaskVerification.Unavailable ? 1
            : state == TaskState.Succeeded ? 2
            : 3;

        var timestamp = !string.IsNullOrEmpty(task.UpdatedAt) ? task.UpdatedAt! : task.TaskFinishedAt ?? "";
        return new TaskCenterEntry
        {
            Id = $"task|{task.SessionId}",
            Kind = TaskCenterEntryKind.StandaloneTask,
            Category = category,
            CaseId = CaseIdOf(task.Scope),
            ScopeText = ScopeText(task.Scope),
            Title = title,
            TypeText = TaskCenterEntryKind.StandaloneTask.DisplayName(),
            UpdatedAt = !string.IsNullOrEmpty(task.UpdatedAt) ? task.UpdatedAt : task.TaskFinishedAt,
            StatusText = statusText,
            StatusTone = tone,
            NextStepText = nextStep,
            FailureReason = failureReason,
            SessionId = task.SessionId,
            IsFailed = state == TaskState.Failed,
            SupportsCancel = state == TaskState.Queued && task.Verification == TaskVerification.VerifiedTask,
            RequiresResync = state == TaskState.Failed
                || state == TaskState.Unknown
                || task.Verification == TaskVerification.Unavailable,
            SortPriority = priority,
            SortTimestamp = timestamp,
            SortSequence = 0,
        };
    }

    private static TaskCenterEntry BackgroundEntry(
        BackgroundItem item,
        string sessionId,
        IReadOnlyList<TaskItem> tasks,
        IReadOnlyDictionary<string, SessionScope>? sessionScopes)
    {
        var kind = TaskCenterEntryKinds.FromBackgroundKind(item.Kind);
        var rawStatus = (item.Status ?? "").Trim();
        var lower = rawStatus.ToLowerInvariant();
        var isActive = lower is "queued" or "running";
        var isFailure = lower is "failed" or "error";
        var isSuccess = lower is "succeeded" or "success" or "done";
        var isCancelled = lower is "cancelled" or "canceled" or "stopped";
        var category = isActive ? TaskCenterCategory.Running : TaskCenterCategory.Ended;

        var (statusText, tone) = lower switch
        {
            "queued" => ("排队中", TaskCenterStatusTone.Pending),
            "running" => ("运行中", TaskCenterStatusTone.Running),
            "succeeded" or "success" or "done" => ("已完成", TaskCenterStatusTone.Success),
            "failed" or "error" => ("失败", TaskCenterStatusTone.Failure),
            "cancelled" or "canceled" or "stopped" => ("已取消", TaskCenterStatusTone.Muted),
            _ => (rawStatus.Length == 0 ? "状态未知" : rawStatus, TaskCenterStatusTone.Muted),
        };

        string nextStep;
        if (lower == "queued")
        {
            nextStep = "排队中；暂不支持在此取消，回原会话查看";
        }
        else if (lower == "running")
        {
            nextStep = kind switch
            {
                TaskCenterEntryKind.ChatRun => "在线聊天轮次仍在后台继续，回原会话查看",
                TaskCenterEntryKind.SessionSubtask => "会话内后台子任务运行中，回原会话查看",
                TaskCenterEntryKind.StandaloneTask => "运行中，不支持强停；回原会话查看进度",
                TaskCenterEntryKind.FollowUpJob => "后续综合任务生成中，完成后回原会话查看",
                _ => "后台工作运行中，回原会话查看",
            };
        }
        else if (isFailure) nextStep = "后台工作失败；可重新同步或回原会话查看";
        else if (isSuccess) nextStep = "已完成；回原会话查看结果";
        else if (isCancelled) nextStep = "已取消，无需处理";
        else nextStep = "状态未知；请重新同步确认";

        var label = (item.Label ?? "").Trim();
        var title = label.Length > 0 ? label : (item.Id ?? "").Trim();
        if (title.Length == 0) title = "后台工作";

        var scope = ScopeOf(sessionId, tasks, sessionScopes);
        var requiresResync = !isActive && !isFailure && !isSuccess && !isCancelled;
        var priority = category == TaskCenterCategory.Running
            ? (lower == "running" ? 0 : 1)
            : isFailure ? 0
            : (!isSuccess && !isCancelled) ? 1
            : isSuccess ? 2
            : 3;

        return new TaskCenterEntry
        {
            Id = $"background|{sessionId}|{item.Kind}|{item.Id}",
            Kind = kind,
            Category = category,
            CaseId = CaseIdOf(scope),
            ScopeText = ScopeText(scope),
            Title = title,
            TypeText = kind.DisplayName(),
            UpdatedAt = item.StartedAt,
            StatusText = statusText,
            StatusTone = tone,
            NextStepText = nextStep,
            FailureReason = null,
            SessionId = sessionId.Length == 0 ? null : sessionId,
            IsFailed = isFailure,
            SupportsCancel = false,
            RequiresResync = requiresResync,
            SortPriority = priority,
            SortTimestamp = item.StartedAt ?? "",
            SortSequence = 0,
        };
    }

    private static TaskCenterEntry PendingRow(
        PendingEntry pending,
        IReadOnlyList<TaskItem> tasks,
        IReadOnlyDictionary<string, SessionScope>? sessionScopes)
    {
        var sid = pending.Key.SessionId;
        var sessionId = sid.Length == 0 ? null : sid;
        var scope = ScopeOf(sid, tasks, sessionScopes);
        var isApproval = pending.Key.Kind == PendingKind.Approval;
        var kind = isApproval ? TaskCenterEntryKind.Approval : TaskCenterEntryKind.Question;
        var waiterDead = isApproval && pending.Approval is not null && pending.Approval.WaiterDead;

        string title;
        string statusText;
        var tone = TaskCenterStatusTone.Muted;
        string? updatedAt;
        if (isApproval)
        {
            var message = (pending.Approval?.Message ?? "").Trim();
            title = message.Length > 0 ? message : "工具审批";
            updatedAt = pending.Approval?.CreatedAt;
            if (waiterDead) { statusText = "等待进程已失效"; tone = TaskCenterStatusTone.Failure; }
            else if (pending.Stale) { statusText = "可能已失效"; tone = TaskCenterStatusTone.Muted; }
            else if (pending.Ownership != PendingOwnership.VerifiedSession) { statusText = "归属未确认"; tone = TaskCenterStatusTone.Muted; }
            else { statusText = "待审批"; tone = TaskCenterStatusTone.Pending; }
        }
        else
        {
            var first = pending.Question?.Questions.Count > 0
                ? (pending.Question.Questions[0].Question ?? "").Trim()
                : "";
            title = first.Length == 0 ? "待答提问" : first;
            updatedAt = pending.Question?.CreatedAt;
            if (pending.Ownership != PendingOwnership.VerifiedSession) { statusText = "归属未确认"; tone = TaskCenterStatusTone.Muted; }
            else if (pending.Stale) { statusText = "可能已失效"; tone = TaskCenterStatusTone.Muted; }
            else { statusText = "待回答"; tone = TaskCenterStatusTone.Pending; }
        }

        string nextStep;
        if (!pending.IsActionable)
        {
            if (pending.Ownership == PendingOwnership.Unassigned) nextStep = "归属不明，暂不能处理；请重新同步确认";
            else if (pending.Ownership == PendingOwnership.UnverifiedSession) nextStep = "会话归属尚未确认，暂不能处理；请回原会话或重新同步";
            else if (waiterDead) nextStep = "等待进程已失效，审批可能已超时；请重新同步确认";
            else if (isApproval) nextStep = "审批可能已超时或失效；请重新同步确认";
            else nextStep = "提问可能已失效；请重新同步确认";
        }
        else
        {
            nextStep = isApproval ? "打开原会话处理审批" : "打开原会话回答问题";
        }

        return new TaskCenterEntry
        {
            Id = $"pending|{pending.Id}",
            Kind = kind,
            Category = TaskCenterCategory.Pending,
            CaseId = CaseIdOf(scope),
            ScopeText = ScopeText(scope),
            Title = title,
            TypeText = kind.DisplayName(),
            UpdatedAt = updatedAt,
            StatusText = statusText,
            StatusTone = tone,
            NextStepText = nextStep,
            FailureReason = null,
            SessionId = sessionId,
            IsFailed = false,
            SupportsCancel = false,
            RequiresResync = !pending.IsActionable,
            SortPriority = pending.IsActionable ? 0 : 1,
            SortTimestamp = updatedAt ?? "",
            SortSequence = pending.ArrivedSeq,
        };
    }

    private static SessionScope? ScopeOf(
        string? sessionId,
        IReadOnlyList<TaskItem> tasks,
        IReadOnlyDictionary<string, SessionScope>? sessionScopes)
    {
        var sid = (sessionId ?? "").Trim();
        if (sid.Length == 0) return null;
        foreach (var task in tasks)
        {
            if (string.Equals((task.SessionId ?? "").Trim(), sid, StringComparison.Ordinal) && task.Scope is not null)
                return task.Scope;
        }
        if (sessionScopes is not null && sessionScopes.TryGetValue(sid, out var scope)) return scope;
        return null;
    }

    private static string ScopeText(SessionScope? scope)
    {
        if (scope is null) return "范围未提供";
        var title = (scope.Title ?? "").Trim();
        switch (scope.Kind)
        {
            case ScopeKind.Contract:
                if (title.Length > 0) return $"合同 · {title}";
                return scope.RefId is not null ? $"合同 #{scope.RefId}" : "合同";
            case ScopeKind.Case:
                if (title.Length > 0) return $"案件 · {title}";
                return scope.RefId is not null ? $"案件 #{scope.RefId}" : "案件";
            default:
                return "通用对话";
        }
    }

    private static long? CaseIdOf(SessionScope? scope) =>
        scope is not null && scope.Kind == ScopeKind.Case ? scope.RefId : null;

    /// <summary>
    /// Ordering: running before ended, failures first, then newest timestamp (blank last), then
    /// later pending arrival, then entry id.
    /// </summary>
    private static int CompareEntries(TaskCenterEntry lhs, TaskCenterEntry rhs)
    {
        var byPriority = lhs.SortPriority.CompareTo(rhs.SortPriority);
        if (byPriority != 0) return byPriority;
        var leftTime = lhs.SortTimestamp.Trim();
        var rightTime = rhs.SortTimestamp.Trim();
        if (!string.Equals(leftTime, rightTime, StringComparison.Ordinal))
        {
            if (leftTime.Length == 0) return 1;
            if (rightTime.Length == 0) return -1;
            return string.CompareOrdinal(rightTime, leftTime);
        }
        var bySequence = rhs.SortSequence.CompareTo(lhs.SortSequence);
        if (bySequence != 0) return bySequence;
        return string.CompareOrdinal(lhs.Id, rhs.Id);
    }
}
