using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// 后台任务中心纯模型：移植 Mac <c>TaskCenterTests.swift</c> / <c>StateTaskMonitorTests.swift</c> 的语义断言
/// （状态归类、PendingIndex 去重/墓碑/代次、通知固定文案、取消回执不乐观成功、8s/30s 退避、排序筛选）。
/// 全部为虚构数据。
/// </summary>
public class TaskMonitorTests
{
    private static HashSet<string> Verified(params string[] ids) => new(ids, StringComparer.Ordinal);

    private static PendingApproval Approval(
        string id,
        string? sessionId,
        string toolName = "",
        string message = "",
        bool waiterDead = false,
        string? createdAt = null) => new()
        {
            ApprovalId = id,
            SessionId = sessionId,
            ToolName = toolName,
            Message = message,
            WaiterDead = waiterDead,
            CreatedAt = createdAt,
        };

    private static PendingQuestion Question(string id, string sessionId, string text = "") => new()
    {
        QuestionId = id,
        SessionId = sessionId,
        Questions = text.Length == 0
            ? new List<QuestionSpec>()
            : new List<QuestionSpec> { new() { Id = "q1", Question = text } },
    };

    private static TaskItem Task(
        string sessionId,
        TaskState state,
        string? taskId = null,
        string title = "",
        string? updatedAt = null,
        string? finishedAt = null,
        SessionScope? scope = null,
        TaskVerification verification = TaskVerification.VerifiedTask) => new()
        {
            SessionId = sessionId,
            TaskId = taskId,
            Title = title,
            State = state,
            UpdatedAt = updatedAt,
            TaskFinishedAt = finishedAt,
            Scope = scope,
            Verification = verification,
        };

    // MARK: - 状态归类

    [Fact]
    public void QueuedIsActiveAndLegacyPendingIsNoLongerAnActiveState()
    {
        Assert.True(TaskStates.Parse("queued").IsActive());
        Assert.True(TaskStates.Parse(" RUNNING ").IsActive());
        // Mac 口径：后端枚举只有 queued/running/succeeded/failed/cancelled，pending 不是活跃态。
        var legacyPending = TaskStates.Parse("pending");
        Assert.Equal(TaskState.Unknown, legacyPending);
        Assert.False(legacyPending.IsActive());
        Assert.False(legacyPending.IsTerminal());

        Assert.True(TaskStates.Parse("succeeded").IsTerminal());
        Assert.True(TaskStates.Parse("failed").IsTerminal());
        Assert.True(TaskStates.Parse("cancelled").IsTerminal());
        Assert.False(TaskStates.Parse("queued").IsTerminal());
        Assert.Equal(TaskState.Unknown, TaskStates.Parse(null));
        Assert.Equal("cancelled", TaskState.Cancelled.Wire());
        Assert.Equal("unknown", TaskStates.Parse("weird").Wire());
    }

    [Fact]
    public void TaskItemAdaptsTaskReceiptAndTaskOriginSessionRowsOnly()
    {
        var receipt = new AgentTaskReceipt
        {
            SessionId = "sess-task-1",
            TaskId = "task-9",
            TaskState = "queued",
            Title = "示例任务",
        };
        var fromReceipt = TaskItem.FromReceipt(receipt);
        Assert.NotNull(fromReceipt);
        Assert.Equal("sess-task-1", fromReceipt!.Id);
        Assert.Equal("task-9", fromReceipt.TaskId);
        Assert.Equal(TaskState.Queued, fromReceipt.State);
        Assert.Equal(TaskVerification.VerifiedTask, fromReceipt.Verification);
        Assert.Null(TaskItem.FromReceipt(new AgentTaskReceipt { SessionId = "   " }));

        var chatRow = new AgentSession { SessionId = "sess-chat-1", Origin = "chat", TaskState = "running" };
        Assert.Null(TaskItem.FromSession(chatRow));

        var taskRow = new AgentSession
        {
            SessionId = "sess-task-2",
            Origin = "task",
            TaskId = "task-10",
            Title = "示例任务二",
            TaskState = "pending",
            TaskError = "示例错误",
            TaskFinishedAt = "2026-01-01T10:00:00Z",
            UpdatedAt = "2026-01-01T09:00:00Z",
        };
        var fromSession = TaskItem.FromSession(taskRow);
        Assert.NotNull(fromSession);
        Assert.Equal(TaskState.Unknown, fromSession!.State);
        Assert.Equal("2026-01-01T10:00:00Z", fromSession.TerminalVersion);
        Assert.Equal("示例错误", fromSession.TaskError);
    }

    // MARK: - PendingIndex 去重 / 墓碑 / 代次

    [Fact]
    public void PendingIndexDeduplicatesSseAndSnapshotFramesForTheSameItem()
    {
        var index = new PendingIndex("acct-a");
        var verified = Verified("sess-1");

        index.IngestSseApproval(Approval("appr-1", "sess-1", toolName: "示例工具"), verified);
        index.IngestSseApproval(Approval("appr-1", "sess-1", message: "请确认", waiterDead: false), verified);
        var startedAt = index.BeginSnapshot();
        var removed = index.MergeApprovalsSnapshot(
            new[] { Approval("appr-1", "sess-1", toolName: "示例工具", message: "请确认") },
            verified,
            startedAt,
            complete: true);

        Assert.Equal(0, removed);
        Assert.Equal(1, index.Count);
        Assert.Equal(1UL, index.Sequence);
        var entry = index.AllEntries[0];
        Assert.Equal(new PendingKey("acct-a", "sess-1", PendingKind.Approval, "appr-1"), entry.Key);
        Assert.Equal(1UL, entry.ArrivedSeq);
        Assert.Equal("示例工具", entry.Approval!.ToolName);
        Assert.Equal("请确认", entry.Approval!.Message);
        Assert.Contains(PendingSource.Sse, entry.Sources);
        Assert.Contains(PendingSource.Snapshot, entry.Sources);
        Assert.True(entry.IsActionable);
        Assert.Single(index.Approvals("sess-1"));
    }

    [Fact]
    public void PendingIndexKeysAreScopedByAccountSessionAndType()
    {
        var accountA = new PendingIndex("acct-a");
        var accountB = new PendingIndex("acct-b");
        var verified = Verified("sess-1");

        accountA.IngestSseApproval(Approval("item-1", "sess-1"), verified);
        accountB.IngestSseApproval(Approval("item-1", "sess-1"), verified);
        accountA.MarkHandled(accountA.KeyFor(PendingKind.Approval, "sess-1", "item-1"));

        // 同一 (session, type, itemId) 在两个账号下互不串味：A 的墓碑不影响 B。
        Assert.Equal(0, accountA.Count);
        Assert.Equal(1, accountB.Count);
        Assert.True(accountA.IsHandled(new PendingKey("acct-a", "sess-1", PendingKind.Approval, "item-1")));
        Assert.False(accountB.IsHandled(new PendingKey("acct-b", "sess-1", PendingKind.Approval, "item-1")));
        Assert.NotEqual(
            accountA.KeyFor(PendingKind.Approval, "sess-1", "item-1"),
            accountB.KeyFor(PendingKind.Approval, "sess-1", "item-1"));

        // type 也是键的一部分：同 id 的审批与提问是两条。
        accountB.IngestSseQuestion(Question("item-1", "sess-1", "示例提问"), verified);
        Assert.Equal(2, accountB.Count);

        // 无 session_id 的条目归属不明，任何会话查询都拿不到。
        accountB.IngestSseApproval(Approval("appr-orphan", null), verified);
        Assert.Single(accountB.UnassignedEntries);
        Assert.Single(accountB.Approvals("sess-1"));
        Assert.Empty(accountB.Approvals("other-session"));
    }

    [Fact]
    public void PendingIndexTombstoneBlocksLateSnapshotRevival()
    {
        var index = new PendingIndex("acct-a");
        var verified = Verified("sess-1");
        index.IngestSseApproval(Approval("appr-1", "sess-1"), verified);
        var key = index.KeyFor(PendingKind.Approval, "sess-1", "appr-1");

        index.MarkHandled(key);
        Assert.Equal(0, index.Count);
        Assert.Equal(1, index.HandledCount);
        Assert.True(index.IsHandled(key));
        Assert.Equal(2UL, index.Sequence);

        var startedAt = index.BeginSnapshot();
        index.MergeApprovalsSnapshot(new[] { Approval("appr-1", "sess-1") }, verified, startedAt, complete: true);
        Assert.Equal(0, index.Count);
        Assert.Null(index.FindApproval(Approval("appr-1", "sess-1")));
    }

    [Fact]
    public void PendingIndexSnapshotRemovesAbsentEntriesOnlyForTheGenerationItHeld()
    {
        var index = new PendingIndex("acct-a");
        var verified = Verified("sess-1", "sess-2");
        index.IngestSseApproval(Approval("appr-old", "sess-1"), verified);

        var startedAt = index.BeginSnapshot();
        // 拉取在途期间新到的条目（代次晚于 startedAt）不得被本轮缺席删除。
        index.IngestSseApproval(Approval("appr-inflight", "sess-2"), verified);
        var removed = index.MergeApprovalsSnapshot(
            new[] { Approval("appr-other", "sess-1") }, verified, startedAt, complete: true);

        Assert.Equal(1, removed);
        Assert.Null(index.FindApproval(Approval("appr-old", "sess-1")));
        Assert.NotNull(index.FindApproval(Approval("appr-inflight", "sess-2")));
        Assert.NotNull(index.FindApproval(Approval("appr-other", "sess-1")));
        Assert.Equal(2, index.Count);

        // 满额快照（complete=false）只合并不删除。
        var startedFull = index.BeginSnapshot();
        var removedFull = index.MergeApprovalsSnapshot(Array.Empty<PendingApproval>(), verified, startedFull, complete: false);
        Assert.Equal(0, removedFull);
        Assert.Equal(2, index.Count);
    }

    [Fact]
    public void ObservedSnapshotNeverDropsPureSseArrivals()
    {
        var index = new PendingIndex("acct-a");
        var verified = Verified("sess-1");
        var startedAt = index.BeginSnapshot();
        index.MergeApprovalsSnapshot(new[] { Approval("appr-confirmed", "sess-1") }, verified, startedAt, complete: true);
        // 观察型快照拉取在途期间才到的纯 SSE 条目：没有任何服务端快照确认过它。
        index.IngestSseApproval(Approval("appr-sse-only", "sess-1"), verified);

        var removed = index.MergeObservedApprovalsSnapshot(
            Array.Empty<PendingApproval>(), verified, complete: true);

        Assert.Equal(1, removed);
        Assert.NotNull(index.FindApproval(Approval("appr-sse-only", "sess-1")));
        Assert.Null(index.FindApproval(Approval("appr-confirmed", "sess-1")));

        var removedIncomplete = index.MergeObservedApprovalsSnapshot(
            Array.Empty<PendingApproval>(), verified, complete: false);
        Assert.Equal(0, removedIncomplete);
        Assert.Equal(1, index.Count);
    }

    [Fact]
    public void OwnershipIsUnverifiedUntilTheSessionIsClaimedAndNeverBootstrappedWithoutASession()
    {
        var index = new PendingIndex("acct-a");
        index.IngestSseQuestion(Question("q-1", "sess-new", "示例提问"), Verified());
        index.IngestSseQuestion(Question("q-2", "", "无会话提问"), Verified());

        var entry = index.FindQuestion(Question("q-1", "sess-new"));
        Assert.NotNull(entry);
        Assert.Equal(PendingOwnership.UnverifiedSession, entry!.Ownership);
        Assert.False(entry.IsActionable);
        Assert.Empty(index.Questions("sess-new"));

        Assert.Equal(1, index.ClaimVerifiedSessions(Verified("sess-new")));
        Assert.True(entry.IsActionable);
        Assert.Single(index.Questions("sess-new"));
        Assert.Equal(PendingOwnership.Unassigned, index.FindQuestion(Question("q-2", ""))!.Ownership);
        Assert.Equal(0, index.ClaimVerifiedSessions(Verified("")));
    }

    [Fact]
    public void WaiterDeadAndSnapshotFlagDriveStaleness()
    {
        var index = new PendingIndex("acct-a");
        var verified = Verified("sess-1");
        index.IngestSseApproval(Approval("appr-1", "sess-1", waiterDead: true), verified);
        var entry = index.FindApproval(Approval("appr-1", "sess-1"))!;
        Assert.True(entry.Stale);
        Assert.False(entry.IsActionable);
        // SSE 只置真：后到的 waiter_dead=false 帧不把已失效的审批复活。
        index.IngestSseApproval(Approval("appr-2", "sess-1", waiterDead: true), verified);
        index.MergeApprovalsSnapshot(new[] { Approval("appr-2", "sess-1", waiterDead: false) }, verified, index.BeginSnapshot(), complete: true);
        Assert.False(index.FindApproval(Approval("appr-2", "sess-1"))!.Stale);
        Assert.True(entry.Stale);
    }

    // MARK: - 通知

    [Fact]
    public void NoticeCopyIsFixedAndNeverCarriesCaseTitlesErrorsOrToolArgs()
    {
        var notice = new TaskNotice
        {
            AccountId = "acct-a",
            SessionId = "sess-1",
            TaskId = "task-9",
            State = TaskState.Failed,
            Version = "2026-01-01T10:00:00Z",
        };

        Assert.Equal("后台任务失败", notice.Title);
        Assert.Equal("一项后台任务未完成，打开法穿查看。", notice.Body);
        Assert.Equal("acct-a|sess-1|task-9|failed|2026-01-01T10:00:00Z", notice.DedupeKey);

        // 反向不泄露断言：正文/标题不含案名、会话标题、错误正文、工具参数、会话 id。
        foreach (var leak in new[] { "示例案卷名称", "示例会话标题", "示例错误详情", "示例工具参数", "sess-1", "task-9", "acct-a" })
        {
            Assert.DoesNotContain(leak, notice.Title);
            Assert.DoesNotContain(leak, notice.Body);
        }
        // 跳转载荷只带三个不透明字段。
        Assert.Equal(
            new[] { "accountID", "noticeID", "sessionId" },
            notice.UserInfo.Keys.OrderBy(key => key, StringComparer.Ordinal).ToArray());

        Assert.Equal("后台任务已完成", new TaskNotice { State = TaskState.Succeeded }.Title);
        Assert.Equal("一项后台任务已取消。", new TaskNotice { State = TaskState.Cancelled }.Body);
        Assert.Equal("后台任务状态更新", new TaskNotice { State = TaskState.Running }.Title);
    }

    [Fact]
    public void NoticeEmitterAlertsOnlyOnAnObservedActiveToTerminalTransitionOncePerVersion()
    {
        var emitter = new TaskNoticeEmitter("acct-a");

        // 首次见到即终态：不通知。
        Assert.Null(emitter.Observe(Task("sess-initial", TaskState.Succeeded, taskId: "t-0")));

        Assert.Null(emitter.Observe(Task("sess-1", TaskState.Queued, taskId: "t-1", updatedAt: "2026-01-01T09:00:00Z")));
        var notice = emitter.Observe(Task("sess-1", TaskState.Succeeded, taskId: "t-1",
            updatedAt: "2026-01-01T10:00:00Z", finishedAt: "2026-01-01T10:00:00Z"));
        Assert.NotNull(notice);
        Assert.Equal(TaskState.Succeeded, notice!.State);
        Assert.Equal("2026-01-01T10:00:00Z", notice.Version);

        // 同一版本重复观察不重复提醒。
        Assert.Null(emitter.Observe(Task("sess-1", TaskState.Succeeded, taskId: "t-1",
            finishedAt: "2026-01-01T10:00:00Z")));

        // 重新观察到活跃再终态、且版本变了 → 允许再提醒一次。
        emitter.Observe(Task("sess-1", TaskState.Running, taskId: "t-2"));
        var second = emitter.Observe(Task("sess-1", TaskState.Failed, taskId: "t-2", finishedAt: "2026-01-01T11:00:00Z"));
        Assert.NotNull(second);
        Assert.Equal(TaskState.Failed, second!.State);
        Assert.True(emitter.HasNotified(second.DedupeKey));

        // 账号隔离：换账号后同一会话/任务/版本的去重键不同。
        var otherAccount = new TaskNoticeEmitter("acct-b");
        otherAccount.Observe(Task("sess-1", TaskState.Running, taskId: "t-2"));
        var otherNotice = otherAccount.Observe(Task("sess-1", TaskState.Failed, taskId: "t-2", finishedAt: "2026-01-01T11:00:00Z"));
        Assert.NotNull(otherNotice);
        Assert.NotEqual(second.DedupeKey, otherNotice!.DedupeKey);

        // 非终态/未知状态不提醒。
        Assert.Null(emitter.Observe(Task("sess-3", TaskState.Queued, taskId: "t-3")));
        Assert.Null(emitter.Observe(Task("sess-3", TaskState.Unknown, taskId: "t-3")));
    }

    // MARK: - 取消回执

    [Fact]
    public void CancelReceiptIsNeverOptimisticOnHttp200()
    {
        var notCancelled = TaskCancel.Interpret(new TaskCancelReceipt
        {
            Success = false,
            TaskState = "succeeded",
            Message = "任务已结束，无法取消。",
        });
        Assert.Equal(TaskCancelOutcomeKind.NotCancelled, notCancelled.Kind);
        Assert.False(notCancelled.IsCancelled);
        Assert.True(notCancelled.IsSettled);
        Assert.False(notCancelled.NeedsResync);
        Assert.Equal("任务已结束，无法取消。", notCancelled.Message);
        Assert.Equal(TaskCenterStatusTone.Failure, TaskCenterModel.CancelFeedback(notCancelled).Tone);

        var blankMessage = TaskCancel.Interpret(new TaskCancelReceipt { Success = false, TaskState = "failed" });
        Assert.Equal(TaskCancel.DefaultNotCancelledMessage, blankMessage.Message);

        var cancelled = TaskCancel.Interpret(new TaskCancelReceipt { Success = true, TaskState = "cancelled", Message = "" });
        Assert.Equal(TaskCancelOutcomeKind.Cancelled, cancelled.Kind);
        Assert.True(cancelled.IsCancelled);
        Assert.True(cancelled.IsSettled);
        Assert.Equal(TaskCenterStatusTone.Muted, TaskCenterModel.CancelFeedback(cancelled).Tone);
    }

    [Fact]
    public void Cancel409IsARunningRefusalWhileOtherFailuresNeedResync()
    {
        var conflict = TaskCancel.InterpretHttpFailure(409, null);
        Assert.Equal(TaskCancelOutcomeKind.RunningUnsupported, conflict.Kind);
        Assert.Equal(TaskCancel.DefaultRunningMessage, conflict.Message);
        Assert.True(conflict.IsSettled);
        Assert.False(conflict.NeedsResync);

        var conflictWithBody = TaskCancel.InterpretHttpFailure(409, "任务正在运行。");
        Assert.Equal("任务正在运行。", conflictWithBody.Message);

        var serverError = TaskCancel.InterpretHttpFailure(500, null);
        Assert.Equal(TaskCancelOutcomeKind.Failed, serverError.Kind);
        Assert.False(serverError.IsSettled);
        Assert.True(serverError.NeedsResync);
        var feedback = TaskCenterModel.CancelFeedback(serverError);
        Assert.True(feedback.NeedsResync);
        Assert.Contains("重新同步", feedback.Text);

        Assert.Equal(TaskCancelOutcomeKind.Failed, TaskCancel.InterpretHttpFailure(404, "未找到").Kind);
        Assert.NotEqual(TaskCancelOutcomeKind.Cancelled, TaskCancel.InterpretHttpFailure(400, null).Kind);
    }

    [Fact]
    public void CancelPrecheckAndStateWriteBackFollowTheReceiptOnly()
    {
        Assert.Equal(TaskCancelOutcomeKind.Failed, TaskCancel.Precheck(null)!.Kind);
        Assert.Equal(TaskCancel.MissingTaskMessage, TaskCancel.Precheck(null)!.Message);
        var unavailable = Task("sess-1", TaskState.Running, verification: TaskVerification.Unavailable);
        Assert.Equal(TaskCancelOutcomeKind.Failed, TaskCancel.Precheck(unavailable)!.Kind);

        var finished = TaskCancel.Precheck(Task("sess-1", TaskState.Succeeded))!;
        Assert.Equal(TaskCancelOutcomeKind.NotCancelled, finished.Kind);
        Assert.Equal(TaskCancel.AlreadyFinishedMessage, finished.Message);
        Assert.Null(TaskCancel.Precheck(Task("sess-1", TaskState.Queued)));

        Assert.Equal(
            TaskState.Cancelled,
            TaskCancel.ResolveState(new TaskCancelReceipt { Success = true, TaskState = "" }, TaskState.Queued));
        Assert.Equal(
            TaskState.Cancelled,
            TaskCancel.ResolveState(new TaskCancelReceipt { Success = true, TaskState = "cancelled" }, TaskState.Running));
        // 失败回执只有在服务端给出终态时才改本地状态，否则保持原状态等下一轮同步。
        Assert.Equal(
            TaskState.Succeeded,
            TaskCancel.ResolveState(new TaskCancelReceipt { Success = false, TaskState = "succeeded" }, TaskState.Running));
        Assert.Equal(
            TaskState.Running,
            TaskCancel.ResolveState(new TaskCancelReceipt { Success = false, TaskState = "running" }, TaskState.Running));
    }

    // MARK: - 退避节奏

    [Fact]
    public void PollingCadenceRuns8sActive30sIdleAndDoublesToThe60sCap()
    {
        var policy = TaskPollingPolicy.Default;
        Assert.Equal(8, policy.ActiveIntervalSeconds);
        Assert.Equal(30, policy.IdleIntervalSeconds);
        Assert.Equal(60, policy.MaxBackoffSeconds);

        Assert.Equal(8, policy.NextDelaySeconds(hasActiveWork: true, consecutiveFailures: 0));
        Assert.Equal(30, policy.NextDelaySeconds(hasActiveWork: false, consecutiveFailures: 0));
        Assert.Equal(16, policy.NextDelaySeconds(hasActiveWork: true, consecutiveFailures: 1));
        Assert.Equal(32, policy.NextDelaySeconds(hasActiveWork: true, consecutiveFailures: 2));
        Assert.Equal(60, policy.NextDelaySeconds(hasActiveWork: true, consecutiveFailures: 3));
        Assert.Equal(60, policy.NextDelaySeconds(hasActiveWork: true, consecutiveFailures: 9));
        Assert.Equal(60, policy.NextDelaySeconds(hasActiveWork: false, consecutiveFailures: 1));
        Assert.Equal(8, policy.NextDelaySeconds(hasActiveWork: true, consecutiveFailures: -1));
    }

    [Fact]
    public void ActiveWorkDetectionCoversTasksActionablePendingBackgroundAndStreaming()
    {
        var emptyPending = new PendingIndex("acct-a");
        var running = new BackgroundOut { SessionId = "sess-1", Running = 1 };
        var idle = new BackgroundOut { SessionId = "sess-1", Running = 0 };

        Assert.False(TaskPollingPolicy.HasActiveWork(
            Array.Empty<TaskItem>(), emptyPending, new[] { idle }, selectedStreaming: false));
        Assert.True(TaskPollingPolicy.HasActiveWork(
            new[] { Task("sess-1", TaskState.Queued) }, emptyPending, new[] { idle }, selectedStreaming: false));
        Assert.True(TaskPollingPolicy.HasActiveWork(
            Array.Empty<TaskItem>(), emptyPending, new[] { running }, selectedStreaming: false));
        Assert.True(TaskPollingPolicy.HasActiveWork(
            Array.Empty<TaskItem>(), emptyPending, new[] { idle }, selectedStreaming: true));
        // pending 已被归类为未知态，不算活跃任务。
        Assert.False(TaskPollingPolicy.HasActiveWork(
            new[] { Task("sess-1", TaskStates.Parse("pending")) }, emptyPending, new[] { idle }, selectedStreaming: false));

        var pending = new PendingIndex("acct-a");
        pending.IngestSseApproval(Approval("appr-1", "sess-1"), Verified());
        Assert.False(TaskPollingPolicy.HasActiveWork(
            Array.Empty<TaskItem>(), pending, new[] { idle }, selectedStreaming: false));
        pending.ClaimVerifiedSessions(Verified("sess-1"));
        Assert.True(TaskPollingPolicy.HasActiveWork(
            Array.Empty<TaskItem>(), pending, new[] { idle }, selectedStreaming: false));
    }

    // MARK: - 任务中心合并 / 排序 / 筛选

    [Fact]
    public void TaskCenterMergesBackgroundItemsAndKeepsTaskRowsOnce()
    {
        var tasks = new[]
        {
            Task("sess-task", TaskState.Running, taskId: "task-1", title: "示例任务",
                updatedAt: "2026-01-01T09:00:00Z",
                scope: new SessionScope { Kind = ScopeKind.Case, RefId = 42, Title = "示例案件" }),
        };
        var background = new Dictionary<string, BackgroundOut>(StringComparer.Ordinal)
        {
            ["sess-task"] = new BackgroundOut
            {
                SessionId = "sess-task",
                Running = 1,
                Items = new List<BackgroundItem>
                {
                    // 任务式会话同时出现在 tasks 与 /background(kind=task)：只保留一条。
                    new() { Kind = "task", Id = "task-1", Label = "重复条目", Status = "running" },
                },
            },
            ["sess-other"] = new BackgroundOut
            {
                SessionId = "sess-other",
                Running = 1,
                Items = new List<BackgroundItem>
                {
                    new() { Kind = "turn", Id = "turn-1", Label = "示例轮次", Status = "running", StartedAt = "2026-01-01T09:30:00Z" },
                },
            },
            ["sess-sub"] = new BackgroundOut
            {
                SessionId = "sess-sub",
                Running = 0,
                Items = new List<BackgroundItem>
                {
                    new() { Kind = "subtask", Id = "sub-1", Label = "示例子任务", Status = "succeeded" },
                    new() { Kind = "synthesis", Id = "syn-1", Label = "示例综合", Status = "failed" },
                },
            },
        };

        var sessionScopes = new Dictionary<string, SessionScope>(StringComparer.Ordinal)
        {
            ["sess-other"] = SessionScope.Chat(),
        };
        var model = new TaskCenterModel(tasks, pending: null, background: background, sessionScopes: sessionScopes);
        var running = model.Entries(TaskCenterCategory.Running);

        Assert.Equal(2, running.Count);
        Assert.DoesNotContain(running, entry => entry.Title == "重复条目");
        // 同为运行中优先级 0：时间更新的后台轮次排在前，任务行紧随其后。
        Assert.Equal("background|sess-other|turn|turn-1", running[0].Id);
        Assert.Equal("task|sess-task", running[1].Id);
        Assert.Equal(TaskCenterEntryKind.ChatRun, running[0].Kind);
        Assert.Equal("在线聊天", running[0].TypeText);
        Assert.Equal("通用对话", running[0].ScopeText);
        Assert.Null(running[0].CaseId);
        Assert.False(running[0].ShowsRunningLockHint);
        Assert.True(running[1].ShowsRunningLockHint);
        Assert.False(running[1].SupportsCancel);

        var ended = model.Entries(TaskCenterCategory.Ended);
        Assert.Equal(2, ended.Count);
        // 失败项排在成功项前面。
        Assert.Equal("background|sess-sub|synthesis|syn-1", ended[0].Id);
        Assert.Equal(TaskCenterEntryKind.FollowUpJob, ended[0].Kind);
        Assert.True(ended[0].IsFailed);
        Assert.Equal("background|sess-sub|subtask|sub-1", ended[1].Id);
        Assert.Equal(TaskCenterEntryKind.SessionSubtask, ended[1].Kind);

        // 按案件筛选：只有显式绑定案件的条目命中。
        Assert.Single(model.Entries(TaskCenterCategory.Running, caseId: 42));
        Assert.Empty(model.Entries(TaskCenterCategory.Ended, caseId: 42));
        Assert.Equal("该案件还没有已结束的任务", model.EmptyStateText(TaskCenterCategory.Ended, caseId: 42));
        Assert.Equal("当前没有运行中的任务", model.EmptyStateText(TaskCenterCategory.Running));
    }

    [Fact]
    public void TaskCenterSortsQueuedAfterRunningAndNewestFirstWithinTheSamePriority()
    {
        var tasks = new[]
        {
            Task("sess-new", TaskState.Queued, updatedAt: "2026-01-02T09:00:00Z"),
            Task("sess-old", TaskState.Queued, updatedAt: "2026-01-01T09:00:00Z"),
            Task("sess-run", TaskState.Running, updatedAt: "2026-01-01T08:00:00Z"),
            Task("sess-unknown", TaskState.Unknown, updatedAt: "2026-01-03T09:00:00Z"),
            Task("sess-failed", TaskState.Failed, updatedAt: "2026-01-01T07:00:00Z", finishedAt: "2026-01-01T07:00:00Z"),
            Task("sess-done", TaskState.Succeeded, updatedAt: "2026-01-05T09:00:00Z"),
        };

        var model = new TaskCenterModel(tasks);
        var running = model.Entries(TaskCenterCategory.Running);
        Assert.Equal(new[] { "task|sess-run", "task|sess-new", "task|sess-old" }, running.Select(entry => entry.Id).ToArray());
        Assert.Equal("排队中", running[1].StatusText);
        Assert.True(running[1].SupportsCancel);

        var ended = model.Entries(TaskCenterCategory.Ended);
        Assert.Equal(new[] { "task|sess-failed", "task|sess-unknown", "task|sess-done" }, ended.Select(entry => entry.Id).ToArray());
        Assert.Equal("状态未知", ended[1].StatusText);
        Assert.True(ended[1].RequiresResync);
        Assert.Equal(0, model.Count(TaskCenterCategory.Pending));
        Assert.Equal("暂无待处理事项", model.EmptyStateText(TaskCenterCategory.Pending));
    }

    [Fact]
    public void TaskCenterPendingRowsExplainOwnershipAndStaleness()
    {
        var pending = new PendingIndex("acct-a");
        pending.IngestSseApproval(Approval("appr-1", "sess-1", message: "示例审批事项"), Verified("sess-1"));
        pending.IngestSseApproval(Approval("appr-2", "sess-2", message: "示例待确认"), Verified());
        pending.IngestSseApproval(Approval("appr-3", null, message: "示例无归属"), Verified("sess-1"));
        pending.IngestSseQuestion(Question("q-1", "sess-1", "示例提问"), Verified("sess-1"));

        var model = new TaskCenterModel(Array.Empty<TaskItem>(), pending);
        var rows = model.Entries(TaskCenterCategory.Pending);

        Assert.Equal(4, rows.Count);
        // 可行动项在前（可行动 2 条按到达代次倒序：提问先于审批），不可行动项在后。
        Assert.Equal(new[] { "pending|sess-1|question|q-1", "pending|sess-1|approval|appr-1" },
            rows.Take(2).Select(entry => entry.Id).ToArray());
        Assert.Equal("待审批", rows[1].StatusText);
        Assert.Equal("待回答", rows[0].StatusText);
        Assert.Equal("打开原会话处理审批", rows[1].NextStepText);
        Assert.All(rows.Take(2), entry => Assert.False(entry.RequiresResync));

        var unverified = rows.Single(entry => entry.Id == "pending|sess-2|approval|appr-2");
        Assert.Equal("归属未确认", unverified.StatusText);
        Assert.True(unverified.RequiresResync);
        Assert.Equal("sess-2", unverified.SessionId);

        var orphan = rows.Single(entry => entry.Id == "pending||approval|appr-3");
        Assert.Equal("归属不明，暂不能处理；请重新同步确认", orphan.NextStepText);
        Assert.Null(orphan.SessionId);
        Assert.False(orphan.CanOpenSession);
    }

    [Fact]
    public void CancelFeedbackKeepsSettledOutcomesOutOfTheResyncPath()
    {
        var atCapacity = TaskCenterModel.CancelFeedback(
            new TaskCancelOutcome(TaskCancelOutcomeKind.RunningUnsupported, ""));
        Assert.Equal("任务已开始运行，暂不支持强停", atCapacity.Text);
        Assert.False(atCapacity.NeedsResync);

        var cancelled = TaskCenterModel.CancelFeedback(new TaskCancelOutcome(TaskCancelOutcomeKind.Cancelled, ""));
        Assert.Contains("服务端回执", cancelled.Text);
        Assert.False(cancelled.NeedsResync);

        var failed = TaskCenterModel.CancelFeedback(new TaskCancelOutcome(TaskCancelOutcomeKind.Failed, "网络或服务异常"));
        Assert.Equal("取消请求失败：网络或服务异常。请点「重新同步」确认任务状态。", failed.Text);
        Assert.True(failed.NeedsResync);
    }
}
