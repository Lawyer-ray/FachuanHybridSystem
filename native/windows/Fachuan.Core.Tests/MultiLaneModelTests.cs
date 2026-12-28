using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// 多栏回答纯模型的行为守卫：选择 / 校验 / 发前拦截 / 栏键映射 / 逐栏状态。
/// 用例逐一对应 native/apple/FachuanKit/Tests/FachuanKitTests/MultiLaneModelTests.swift，
/// 全部为虚构后端与虚构会话数据。
/// </summary>
public class MultiLaneModelTests
{
    private static readonly DateTime T0 = new(2026, 1, 1, 0, 0, 0, DateTimeKind.Utc);

    private static DateTime At(double seconds) => T0.AddSeconds(seconds);

    private static BackendOption Backend(
        string kind,
        string? label = null,
        bool available = true,
        string reason = "",
        string[]? models = null,
        string[]? thinkingLevels = null,
        string? defaultModel = null) => new()
        {
            Kind = kind,
            Label = label ?? kind,
            Description = "",
            Available = available,
            Reason = reason,
            Models = models is null ? new List<string>() : new List<string>(models),
            DefaultModel = defaultModel,
            ThinkingLevels = thinkingLevels is null ? new List<string>() : new List<string>(thinkingLevels),
        };

    private static AgentStreamEvent Event(string type, Action<AgentStreamEvent>? configure = null)
    {
        var evt = new AgentStreamEvent { EventType = type };
        configure?.Invoke(evt);
        return evt;
    }

    private static string Snapshot(MultiLaneRunTracker tracker) =>
        string.Join("|", tracker.Statuses.Select(
            s => $"{s.Kind},{s.Phase},{s.IsClosed},{s.Failure},{s.MessageId},{s.FinishReason},{s.Source.RunId},{s.DurationSeconds}"));

    private static string LaneSnapshot(LaneStatus? status) => status is null
        ? "<none>"
        : $"{status.Kind},{status.Phase},{status.IsClosed},{status.IsDegraded},{status.MessageId},{status.FinishReason},{status.Failure},{status.DurationSeconds}";

    // MARK: - Selection / plan

    [Fact]
    public void DefaultSelection_ResolvesSingleDefaultBackend()
    {
        var catalog = new MultiLaneCatalog(
            new[] { Backend("pi", label: "Pi", models: new[] { "m1" }), Backend("dsh", label: "DeepSeek Harness") },
            defaultKind: "pi");
        var selection = new MultiLaneSelection();
        Assert.False(selection.IsMulti);

        var resolution = selection.Resolve(catalog, hasMaterials: true);
        Assert.True(resolution.CanSend);
        Assert.Equal("pi", resolution.Plan!.Specs[0].Kind);
        Assert.Null(resolution.Plan.Specs[0].Model);
        Assert.Single(resolution.Plan.Specs);
        Assert.Equal(1, resolution.Plan.RequestCount);
        Assert.False(resolution.Plan.IsMulti);
        Assert.Null(resolution.Plan.MaterialsNotice);
        Assert.Null(resolution.Plan.ExtraReviewNotice);
        Assert.Equal("实际参与者：Pi", resolution.Plan.Summary);

        var specs = selection.SendSpecs(catalog);
        Assert.NotNull(specs);
        Assert.Equal("pi", specs![0].Kind);
    }

    [Fact]
    public void Add_CapsAtFive_AndRawOverLimitIsBlockedBeforeSend()
    {
        var kinds = new[] { "pi", "dsh", "openai-agents", "antigravity", "claude-agent", "qoder" };
        var selection = new MultiLaneSelection();
        foreach (var kind in kinds.Take(5))
        {
            var result = selection.Add(kind);
            Assert.Equal(MultiLaneEditKind.Added, result.Kind);
            Assert.Equal(kind, result.Choice!.Kind);
        }
        Assert.Equal(kinds.Take(5), selection.Lanes.Select(l => l.Kind));

        var sixth = selection.Add(kinds[5]);
        Assert.Equal(MultiLaneEditKind.Rejected, sixth.Kind);
        Assert.Equal(MultiLaneIssue.TooManyLanes(5), sixth.Issues[0]);
        Assert.Equal(5, selection.Lanes.Count);

        var raw = new MultiLaneSelection(kinds.Select(k => new MultiLaneChoice(k)));
        var catalog = new MultiLaneCatalog(kinds.Select(k => Backend(k)).ToList(), defaultKind: "pi");
        Assert.Contains(MultiLaneIssue.TooManyLanes(5), raw.Validation(catalog));
        Assert.False(raw.Resolve(catalog).CanSend);
        Assert.Null(raw.SendSpecs(catalog));
    }

    [Fact]
    public void SameKind_KeepsFirstItem_AndRejectsSecondModel()
    {
        var selection = new MultiLaneSelection();
        var first = new MultiLaneChoice("pi", "cheap-model", "low");
        var added = selection.Add(first);
        Assert.Equal(MultiLaneEditKind.Added, added.Kind);
        Assert.Equal(first, added.Choice);

        var duplicate = selection.Add("pi", "expensive-pro", "max");
        Assert.Equal(MultiLaneEditKind.Rejected, duplicate.Kind);
        Assert.Equal(MultiLaneIssue.DuplicateKind("pi"), duplicate.Issues[0]);
        Assert.Equal(first, selection.Lanes[0]);
        Assert.Single(selection.Lanes);

        var raw = new MultiLaneSelection(new[]
        {
            new MultiLaneChoice("pi", "cheap-model"),
            new MultiLaneChoice("pi", "expensive-pro"),
        });
        var normalized = raw.Normalized();
        Assert.Single(normalized.Lanes);
        Assert.Equal("cheap-model", normalized.Lanes[0].Model);
        Assert.False(normalized.IsMulti);

        var catalog = new MultiLaneCatalog(
            new[] { Backend("pi", models: new[] { "cheap-model", "expensive-pro" }) },
            defaultKind: "pi");
        Assert.Contains(MultiLaneIssue.DuplicateKind("pi"), raw.Validation(catalog));
        Assert.False(raw.Resolve(catalog).CanSend);
    }

    [Fact]
    public void Toggle_KeepsOrder_AndExplicitTwoOrThreeKindsAreMulti()
    {
        var selection = new MultiLaneSelection();
        Assert.Equal(MultiLaneEditKind.Added, selection.Toggle("pi").Kind);
        Assert.Equal(MultiLaneEditKind.Added, selection.Toggle("dsh").Kind);
        Assert.Equal(new[] { "pi", "dsh" }, selection.Lanes.Select(l => l.Kind));
        Assert.Equal(MultiLaneEditKind.Removed, selection.Toggle("pi").Kind);
        Assert.Equal(new[] { "dsh" }, selection.Lanes.Select(l => l.Kind));

        var catalog = new MultiLaneCatalog(
            new[] { Backend("pi"), Backend("dsh"), Backend("qoder") },
            defaultKind: "pi");
        Assert.Equal(1, MultiLaneSelection.PickerMinLanes);
        Assert.Equal(3, MultiLaneSelection.PickerMaxLanes);
        Assert.Equal(2, MultiLaneSelection.ExplicitMultiMinLanes);
        Assert.Equal(3, MultiLaneSelection.ExplicitMultiMaxLanes);

        var single = new MultiLaneSelection(new[] { new MultiLaneChoice("pi") });
        Assert.False(single.IsMulti);
        Assert.Equal(1, single.Resolve(catalog).Plan!.RequestCount);

        var two = new MultiLaneSelection(new[] { new MultiLaneChoice("dsh"), new MultiLaneChoice("pi") });
        Assert.True(two.IsMulti);
        Assert.Equal(new[] { "dsh", "pi" }, two.Resolve(catalog).Plan!.Specs.Select(s => s.Kind));
        Assert.Equal(2, two.Resolve(catalog).Plan!.RequestCount);

        var three = new MultiLaneSelection(new[]
        {
            new MultiLaneChoice("pi"),
            new MultiLaneChoice("dsh"),
            new MultiLaneChoice("qoder"),
        });
        Assert.True(three.IsMulti);
        Assert.Equal(new[] { "pi", "dsh", "qoder" }, three.Resolve(catalog).Plan!.Specs.Select(s => s.Kind));
        Assert.Equal(3, three.Resolve(catalog).Plan!.RequestCount);
    }

    [Fact]
    public void PerLaneBackendModelAndThinking_ReachPlanSpecs()
    {
        var catalog = new MultiLaneCatalog(
            new[]
            {
                Backend("pi", label: "Pi", models: new[] { "m1", "m2" }, thinkingLevels: new[] { "off", "high" }),
                Backend("dsh", label: "DeepSeek Harness", models: new[] { "m3" }, thinkingLevels: new[] { "off", "max" }),
            },
            defaultKind: "pi");
        var selection = new MultiLaneSelection(new[]
        {
            new MultiLaneChoice("pi", "m2", "high"),
            new MultiLaneChoice("dsh", "m3", "max"),
        });

        var resolution = selection.Resolve(catalog);
        Assert.True(resolution.CanSend);
        var specs = resolution.Plan!.Specs;
        Assert.Equal("pi", specs[0].Kind);
        Assert.Equal("m2", specs[0].Model);
        Assert.Equal("high", specs[0].ThinkingLevel);
        Assert.Equal("dsh", specs[1].Kind);
        Assert.Equal("m3", specs[1].Model);
        Assert.Equal("max", specs[1].ThinkingLevel);
        Assert.Equal(
            new[] { "Pi", "DeepSeek Harness" },
            resolution.Plan.Participants.Select(p => p.Label));
        Assert.Equal(
            "实际参与者（2 个）：Pi · m2 · 思考 high、DeepSeek Harness · m3 · 思考 max",
            resolution.Plan.Summary);
    }

    [Fact]
    public void SwitchBackend_RevalidatesOldModelAndThinking_WithoutAutoReplacing()
    {
        var catalog = new MultiLaneCatalog(
            new[]
            {
                Backend("pi", models: new[] { "cheap-model" }, thinkingLevels: new[] { "low" }, defaultModel: "cheap-model"),
                Backend(
                    "dsh",
                    models: new[] { "expensive-pro" },
                    thinkingLevels: new[] { "off", "high" },
                    defaultModel: "expensive-pro"),
            },
            defaultKind: "pi");
        var selection = new MultiLaneSelection(new[] { new MultiLaneChoice("pi", "cheap-model", "low") });

        var outcome = selection.SwitchBackend("pi", "dsh", catalog);
        Assert.Equal(MultiLaneSwitchKind.Switched, outcome.Kind);
        Assert.Equal("dsh", outcome.Choice!.Kind);
        Assert.Equal("cheap-model", outcome.Choice.Model);
        Assert.Equal("low", outcome.Choice.ThinkingLevel);
        Assert.Equal(2, outcome.Issues.Count);
        Assert.Equal(MultiLaneIssue.ModelUnavailable("dsh", "cheap-model"), outcome.Issues[0]);
        Assert.Equal(MultiLaneIssue.ThinkingUnavailable("dsh", "low"), outcome.Issues[1]);
        Assert.Equal("cheap-model", selection.Lanes[0].Model);
        Assert.NotEqual("expensive-pro", selection.Lanes[0].Model);

        var resolution = selection.Resolve(catalog);
        Assert.False(resolution.CanSend);
        Assert.Null(resolution.Plan);
        Assert.NotNull(resolution.BlockingMessage);
        Assert.Contains("cheap-model", resolution.BlockingMessage);
        Assert.Contains("不会自动替换", resolution.BlockingMessage);
    }

    [Fact]
    public void SwitchBackend_KeepsStillCompatibleOldValues()
    {
        var catalog = new MultiLaneCatalog(
            new[]
            {
                Backend("pi", models: new[] { "m1" }, thinkingLevels: new[] { "high" }),
                Backend("dsh", models: new[] { "m1" }, thinkingLevels: new[] { "high", "off" }),
            },
            defaultKind: "pi");
        var selection = new MultiLaneSelection(new[] { new MultiLaneChoice("pi", "m1", "high") });

        var outcome = selection.SwitchBackend("pi", "dsh", catalog);
        Assert.Equal(MultiLaneSwitchKind.Switched, outcome.Kind);
        Assert.Empty(outcome.Issues);
        var specs = selection.Resolve(catalog).Plan!.Specs;
        Assert.Equal("dsh", specs[0].Kind);
        Assert.Equal("m1", specs[0].Model);
        Assert.Equal("high", specs[0].ThinkingLevel);
    }

    [Fact]
    public void SwitchBackend_ToAlreadySelectedKind_IsRejected_AndSameKindIsUnchanged()
    {
        var catalog = new MultiLaneCatalog(new[] { Backend("pi"), Backend("dsh") }, defaultKind: "pi");
        var selection = new MultiLaneSelection(new[]
        {
            new MultiLaneChoice("pi", "m1"),
            new MultiLaneChoice("dsh"),
        });

        var rejected = selection.SwitchBackend("pi", "dsh", catalog);
        Assert.Equal(MultiLaneSwitchKind.Rejected, rejected.Kind);
        Assert.Equal(MultiLaneIssue.DuplicateKind("dsh"), rejected.Issues[0]);
        Assert.Equal(new[] { "pi", "dsh" }, selection.Lanes.Select(l => l.Kind));
        Assert.Equal("m1", selection.Lanes[0].Model);

        var unchanged = selection.SwitchBackend("pi", "pi", catalog);
        Assert.Equal(MultiLaneSwitchKind.Unchanged, unchanged.Kind);
        Assert.Equal("m1", unchanged.Choice!.Model);
    }

    [Fact]
    public void UnavailableAndNoPermissionBackends_AreBlockedBeforeSend()
    {
        var catalog = new MultiLaneCatalog(
            new[]
            {
                Backend("pi", models: new[] { "m1" }),
                Backend("dsh", available: false, reason: "缺少 SDK"),
                Backend("qoder"),
            },
            permittedKinds: new HashSet<string>(StringComparer.Ordinal) { "pi", "dsh" },
            defaultKind: "pi");

        var unavailable = new MultiLaneSelection(new[] { new MultiLaneChoice("pi"), new MultiLaneChoice("dsh") });
        var unavailableIssues = unavailable.Validation(catalog);
        Assert.Single(unavailableIssues);
        Assert.Equal(MultiLaneIssue.BackendUnavailable("dsh", "缺少 SDK"), unavailableIssues[0]);
        Assert.Contains("缺少 SDK", unavailableIssues[0].Message);
        Assert.False(unavailable.Resolve(catalog).CanSend);
        Assert.Null(unavailable.SendSpecs(catalog));

        var denied = new MultiLaneSelection(new[] { new MultiLaneChoice("pi"), new MultiLaneChoice("qoder") });
        Assert.Equal(new[] { MultiLaneIssue.NoPermission("qoder") }, denied.Validation(catalog));
        Assert.False(denied.Resolve(catalog).CanSend);

        var deniedDefault = new MultiLaneSelection(defaultKind: "qoder");
        Assert.Equal(new[] { MultiLaneIssue.NoPermission("qoder") }, deniedDefault.Validation(catalog));
        Assert.False(deniedDefault.Resolve(catalog).CanSend);
        Assert.Null(deniedDefault.SendSpecs(catalog));
    }

    [Fact]
    public void MissingBackendModelAndThinking_AreBlockedWithReasons()
    {
        var catalog = new MultiLaneCatalog(
            new[] { Backend("pi", models: new[] { "m1" }, thinkingLevels: new[] { "off", "high" }) },
            defaultKind: "pi");

        var ghost = new MultiLaneSelection(new[] { new MultiLaneChoice("ghost") });
        Assert.Equal(new[] { MultiLaneIssue.UnknownBackend("ghost") }, ghost.Validation(catalog));
        Assert.False(ghost.Resolve(catalog).CanSend);

        var badValues = new MultiLaneSelection(new[] { new MultiLaneChoice("pi", "m9", "max") });
        Assert.Equal(
            new[] { MultiLaneIssue.ModelUnavailable("pi", "m9"), MultiLaneIssue.ThinkingUnavailable("pi", "max") },
            badValues.Validation(catalog));
        var message = badValues.Resolve(catalog).BlockingMessage!;
        Assert.Contains("m9", message);
        Assert.Contains("max", message);

        // Windows BackendOption 的 Models / ThinkingLevels 是非空 List（服务端默认就是 []），
        // 无法表达 Mac 的「旧部署未上报（nil）」：空清单即「不提供」，已存的显式值按不可用拦下。
        var emptyCatalog = new MultiLaneCatalog(new[] { Backend("pi") }, defaultKind: "pi");
        var stale = new MultiLaneSelection(new[] { new MultiLaneChoice("pi", "m-old", "high") });
        Assert.Equal(
            new[]
            {
                MultiLaneIssue.ModelUnavailable("pi", "m-old"),
                MultiLaneIssue.ThinkingUnavailable("pi", "high"),
            },
            stale.Validation(emptyCatalog));
        Assert.False(stale.Resolve(emptyCatalog).CanSend);
    }

    [Fact]
    public void Plan_MaterialsNoticeOnlyForMultiWithMaterials_AndNeverFabricatesCostNumbers()
    {
        var catalog = new MultiLaneCatalog(
            new[]
            {
                Backend("pi", label: "Pi"),
                Backend("dsh", label: "DeepSeek Harness"),
                Backend("qoder", label: "Qoder"),
            },
            defaultKind: "pi");
        var selection = new MultiLaneSelection(new[] { new MultiLaneChoice("pi"), new MultiLaneChoice("dsh") });

        var withMaterials = selection.Resolve(catalog, hasMaterials: true).Plan!;
        Assert.Equal(2, withMaterials.RequestCount);
        Assert.NotNull(withMaterials.MaterialsNotice);
        Assert.Contains("Pi", withMaterials.MaterialsNotice);
        Assert.Contains("DeepSeek Harness", withMaterials.MaterialsNotice);
        // 反向断言：没选的后端不能出现在材料外发名单里。
        Assert.DoesNotContain("Qoder", withMaterials.MaterialsNotice);

        var notice = withMaterials.ExtraReviewNotice!;
        Assert.Contains("额外评审开销", notice);
        Assert.DoesNotContain(notice, char.IsDigit);
        Assert.DoesNotContain("元", notice);
        Assert.DoesNotContain("¥", notice);
        Assert.DoesNotContain("%", notice);

        var withoutMaterials = selection.Resolve(catalog, hasMaterials: false).Plan!;
        Assert.Null(withoutMaterials.MaterialsNotice);
        Assert.NotNull(withoutMaterials.ExtraReviewNotice);

        var single = new MultiLaneSelection(new[] { new MultiLaneChoice("pi") })
            .Resolve(catalog, hasMaterials: true).Plan!;
        Assert.Null(single.MaterialsNotice);
        Assert.Null(single.ExtraReviewNotice);

        var none = new MultiLanePlan(Array.Empty<MultiLaneParticipant>(), hasMaterials: true);
        Assert.Equal("实际参与者：无", none.Summary);
        Assert.False(none.IsMulti);
        Assert.Null(none.MaterialsNotice);
        Assert.Null(none.ExtraReviewNotice);
    }

    // MARK: - LaneKey / mapping / status

    [Fact]
    public void LaneKeyAndRunIdToolCallId_Mappings()
    {
        var plan = new MultiLanePlan(
            new[]
            {
                new MultiLaneParticipant(
                    new AgentSpec { Kind = "dsh", Model = "m2", ThinkingLevel = "high" },
                    "DeepSeek Harness"),
                new MultiLaneParticipant(new AgentSpec { Kind = "pi", Model = "m1" }, "Pi"),
            },
            hasMaterials: false);
        var tracker = new MultiLaneRunTracker("acct-demo", "sess-demo", "turn-7", plan);
        Assert.Equal(new[] { "dsh", "pi" }, tracker.Statuses.Select(s => s.Key.AgentKind));
        Assert.Equal(new[] { 0, 1 }, tracker.Statuses.Select(s => s.Order));
        var dshKey = new LaneKey("acct-demo", "sess-demo", "turn-7", "dsh");
        Assert.Equal(dshKey, tracker.Statuses[0].Key);

        var delta = tracker.Consume(
            Event("delta", e =>
            {
                e.Agent = "dsh";
                e.RunId = "run-dsh";
                e.Content = "甲";
            }),
            T0);
        Assert.Equal(LaneEventKind.Accepted, delta.Kind);
        Assert.Equal(dshKey, delta.Key);
        Assert.Equal(dshKey, tracker.LaneKeyForRunId("run-dsh"));
        Assert.Equal("run-dsh", tracker.RunIdForKind("dsh"));
        Assert.Equal("run-dsh", tracker.Statuses[0].Source.RunId);

        var toolCall = tracker.Consume(
            Event("tool_call", e =>
            {
                e.Agent = "dsh";
                e.RunId = "run-dsh";
                e.ToolCallId = "call-1";
            }),
            At(1));
        Assert.Equal(LaneEventKind.Accepted, toolCall.Kind);
        Assert.Equal(dshKey, tracker.LaneKeyForToolCallId("call-1"));
        Assert.Equal(new[] { "call-1" }, tracker.ToolCallIdsForKind("dsh"));

        // 工具结果帧缺 agent 时凭 tool_call_id 映射回到同一栏。
        var toolResult = tracker.Consume(
            Event("tool_result", e =>
            {
                e.ToolCallId = "call-1";
                e.Result = "ok";
            }),
            At(2));
        Assert.Equal(LaneEventKind.Accepted, toolResult.Kind);
        Assert.Equal(dshKey, toolResult.Key);

        var unknownTool = tracker.Consume(Event("tool_result", e => e.ToolCallId = "unknown"), At(2));
        Assert.Equal(LaneEventKind.Ignored, unknownTool.Kind);
        Assert.Null(unknownTool.Key);
    }

    [Fact]
    public void ConflictingRunIdAndToolCallIdFrames_AreIgnored()
    {
        var tracker = new MultiLaneRunTracker(
            "acct-demo",
            "sess-demo",
            "turn-7",
            new[] { new AgentSpec { Kind = "left" }, new AgentSpec { Kind = "right" } });
        var leftKey = tracker.Statuses[0].Key;
        var rightKey = tracker.Statuses[1].Key;

        Assert.Equal(
            leftKey,
            tracker.Consume(
                Event("delta", e =>
                {
                    e.Agent = "left";
                    e.RunId = "L";
                    e.Content = "左";
                }),
                T0).Key);
        Assert.Equal(
            rightKey,
            tracker.Consume(
                Event("delta", e =>
                {
                    e.Agent = "right";
                    e.RunId = "R";
                    e.Content = "右";
                }),
                T0).Key);
        var before = Snapshot(tracker);

        // 右栏冒用左栏 run_id / 左栏在已绑定后改换 run_id 都不受理。
        var stolenRun = tracker.Consume(
            Event("delta", e =>
            {
                e.Agent = "right";
                e.RunId = "L";
                e.Content = "串";
            }),
            At(1));
        Assert.Equal(LaneEventKind.Ignored, stolenRun.Kind);
        var reboundRun = tracker.Consume(
            Event("delta", e =>
            {
                e.Agent = "left";
                e.RunId = "L2";
                e.Content = "串";
            }),
            At(1));
        Assert.Equal(LaneEventKind.Ignored, reboundRun.Kind);
        Assert.Equal(before, Snapshot(tracker));
        Assert.Null(tracker.LaneKeyForRunId("L2"));
        Assert.Equal("L", tracker.RunIdForKind("left"));

        tracker.Consume(
            Event("tool_call", e =>
            {
                e.Agent = "left";
                e.RunId = "L";
                e.ToolCallId = "call-x";
            }),
            At(2));
        var afterTool = Snapshot(tracker);
        var stolenTool = tracker.Consume(
            Event("tool_result", e =>
            {
                e.Agent = "right";
                e.ToolCallId = "call-x";
            }),
            At(3));
        Assert.Equal(LaneEventKind.Ignored, stolenTool.Kind);
        Assert.Equal(afterTool, Snapshot(tracker));
        Assert.Equal(leftKey, tracker.LaneKeyForToolCallId("call-x"));
    }

    [Fact]
    public void LaneStatus_TracksIndependentDurationSourceFailureAndCompletion_InSelectionOrder()
    {
        var plan = new MultiLanePlan(
            new[]
            {
                new MultiLaneParticipant(
                    new AgentSpec { Kind = "dsh", Model = "m2", ThinkingLevel = "high" },
                    "DeepSeek Harness"),
                new MultiLaneParticipant(new AgentSpec { Kind = "pi", Model = "m1" }, "Pi"),
            },
            hasMaterials: false);
        var tracker = new MultiLaneRunTracker("acct-demo", "sess-demo", "turn-7", plan);
        var dshKey = tracker.Statuses[0].Key;
        var piKey = tracker.Statuses[1].Key;

        // pi 先到、dsh 后到，输出顺序仍按选择 [dsh, pi]。
        Assert.Equal(
            piKey,
            tracker.Consume(
                Event("delta", e =>
                {
                    e.Agent = "pi";
                    e.RunId = "run-pi";
                    e.Content = "P";
                }),
                At(1)).Key);
        Assert.Equal(
            dshKey,
            tracker.Consume(
                Event("delta", e =>
                {
                    e.Agent = "dsh";
                    e.RunId = "run-dsh";
                    e.Content = "D";
                }),
                At(2)).Key);
        Assert.Equal(
            piKey,
            tracker.Consume(
                Event("done", e =>
                {
                    e.Agent = "pi";
                    e.RunId = "run-pi";
                    e.MessageId = 42;
                    e.FinishReason = "ok";
                }),
                At(4)).Key);
        Assert.Equal(
            dshKey,
            tracker.Consume(
                Event("error", e =>
                {
                    e.Agent = "dsh";
                    e.RunId = "run-dsh";
                    e.Message = "限流";
                }),
                At(5)).Key);
        Assert.Equal(
            dshKey,
            tracker.Consume(
                Event("done", e =>
                {
                    e.Agent = "dsh";
                    e.RunId = "run-dsh";
                    e.FinishReason = "error";
                }),
                At(6)).Key);

        Assert.Equal(new[] { "dsh", "pi" }, tracker.Statuses.Select(s => s.Key.AgentKind));
        var pi = tracker.StatusForKind("pi");
        var dsh = tracker.StatusForKind("dsh");
        Assert.Equal(LanePhase.Completed, pi!.Phase);
        Assert.Equal(42, pi.MessageId);
        Assert.Equal("ok", pi.FinishReason);
        Assert.Equal(3d, pi.DurationSeconds!.Value, 3);
        Assert.Equal("pi", pi.Source.Kind);
        Assert.Equal("m1", pi.Source.Model);
        Assert.Equal("run-pi", pi.Source.RunId);
        Assert.Null(pi.Failure);

        Assert.Equal(LanePhase.Failed, dsh!.Phase);
        Assert.Equal("限流", dsh.Failure);
        Assert.Equal("error", dsh.FinishReason);
        Assert.Equal(4d, dsh.DurationSeconds!.Value, 3);
        Assert.Null(dsh.MessageId);
        Assert.Equal("high", dsh.Source.ThinkingLevel);

        Assert.True(tracker.IsSettled);
        Assert.Equal(new[] { "dsh" }, tracker.FailedKinds);
        Assert.Equal(new[] { "pi" }, tracker.CompletedKinds);
    }

    [Fact]
    public void SingleLaneFailure_DoesNotSwallowOtherAnswers()
    {
        var tracker = new MultiLaneRunTracker(
            "acct-demo",
            "sess-demo",
            "turn-7",
            new[] { new AgentSpec { Kind = "left" }, new AgentSpec { Kind = "right" } });
        var leftKey = tracker.Statuses[0].Key;
        var rightKey = tracker.Statuses[1].Key;

        Assert.Equal(
            leftKey,
            tracker.Consume(Event("error", e =>
            {
                e.Agent = "left";
                e.Message = "左栏失败";
            }), At(1)).Key);
        Assert.Equal(
            leftKey,
            tracker.Consume(Event("done", e =>
            {
                e.Agent = "left";
                e.FinishReason = "error";
            }), At(2)).Key);
        Assert.Equal(
            rightKey,
            tracker.Consume(Event("delta", e =>
            {
                e.Agent = "right";
                e.Content = "右栏答案";
            }), At(2.5)).Key);
        Assert.Equal(
            rightKey,
            tracker.Consume(Event("done", e =>
            {
                e.Agent = "right";
                e.MessageId = 9;
                e.FinishReason = "ok";
            }), At(3)).Key);

        Assert.Equal(LanePhase.Failed, tracker.StatusForKind("left")!.Phase);
        Assert.Equal("左栏失败", tracker.StatusForKind("left")!.Failure);
        Assert.Equal(LanePhase.Completed, tracker.StatusForKind("right")!.Phase);
        Assert.Equal(9, tracker.StatusForKind("right")!.MessageId);
        Assert.Equal("right", tracker.StatusForKind("right")!.Source.Kind);
        Assert.Null(tracker.StatusForKind("right")!.Failure);
        Assert.Equal(new[] { "left" }, tracker.FailedKinds);
        Assert.Equal(new[] { "right" }, tracker.CompletedKinds);
        Assert.True(tracker.IsSettled);
    }

    [Fact]
    public void DuplicateDoneAndLateFrames_DoNotPolluteOtherLanes()
    {
        var tracker = new MultiLaneRunTracker(
            "acct-demo",
            "sess-demo",
            "turn-7",
            new[] { new AgentSpec { Kind = "left" }, new AgentSpec { Kind = "right" } });
        var leftKey = tracker.Statuses[0].Key;
        var rightKey = tracker.Statuses[1].Key;

        Assert.Equal(
            leftKey,
            tracker.Consume(Event("delta", e =>
            {
                e.Agent = "left";
                e.Content = "左";
            }), T0).Key);
        Assert.Equal(
            leftKey,
            tracker.Consume(Event("done", e =>
            {
                e.Agent = "left";
                e.MessageId = 5;
                e.FinishReason = "ok";
            }), At(1)).Key);
        var leftAfterDone = LaneSnapshot(tracker.StatusForKind("left"));

        // 重复 done 不改首帧回执、耗时，也不影响右栏。
        var duplicateDone = tracker.Consume(Event("done", e =>
        {
            e.Agent = "left";
            e.MessageId = 99;
            e.FinishReason = "degraded";
        }), At(9));
        Assert.Equal(LaneEventKind.Duplicate, duplicateDone.Kind);
        Assert.Equal(leftKey, duplicateDone.Key);
        Assert.Equal(leftAfterDone, LaneSnapshot(tracker.StatusForKind("left")));
        Assert.Equal(5, tracker.StatusForKind("left")!.MessageId);
        Assert.Equal("ok", tracker.StatusForKind("left")!.FinishReason);

        // 已关闭栏的迟到帧与无 agent 的正文帧都不能落到右栏。
        var late = tracker.Consume(Event("delta", e =>
        {
            e.Agent = "left";
            e.Content = "迟到";
        }), At(10));
        Assert.Equal(LaneEventKind.Late, late.Kind);
        Assert.Equal(leftKey, late.Key);
        var unagented = tracker.Consume(Event("delta", e => e.Content = "无栏"), At(10));
        Assert.Equal(LaneEventKind.Ignored, unagented.Kind);
        Assert.Equal(LanePhase.Pending, tracker.StatusForKind("right")!.Phase);
        Assert.Null(tracker.StatusForKind("right")!.MessageId);

        Assert.Equal(
            rightKey,
            tracker.Consume(Event("delta", e =>
            {
                e.Agent = "right";
                e.Content = "右";
            }), At(11)).Key);
        Assert.Equal(
            rightKey,
            tracker.Consume(Event("done", e =>
            {
                e.Agent = "right";
                e.MessageId = 8;
                e.FinishReason = "ok";
            }), At(12)).Key);
        Assert.Equal(LanePhase.Completed, tracker.StatusForKind("right")!.Phase);
        Assert.Equal(8, tracker.StatusForKind("right")!.MessageId);
        Assert.Equal(5, tracker.StatusForKind("left")!.MessageId);
        Assert.True(tracker.IsSettled);
    }

    [Fact]
    public void UnagentedTurnLevelTodos_AreHandledOnce()
    {
        var tracker = new MultiLaneRunTracker(
            "acct-demo",
            "sess-demo",
            "turn-7",
            new[] { new AgentSpec { Kind = "pi" }, new AgentSpec { Kind = "dsh" } });

        var approval = tracker.Consume(Event("approval_request", e =>
        {
            e.ApprovalId = "a1";
            e.ToolName = "write";
        }), T0);
        Assert.Equal(LaneEventKind.TurnLevelTodo, approval.Kind);
        Assert.Equal("approval:a1", approval.TodoId);
        var duplicateApproval = tracker.Consume(Event("approval_request", e => e.ApprovalId = "a1"), At(1));
        Assert.Equal(LaneEventKind.DuplicateTurnLevelTodo, duplicateApproval.Kind);
        Assert.Equal("approval:a1", duplicateApproval.TodoId);

        var question = tracker.Consume(Event("question_request", e => e.QuestionId = "q1"), At(2));
        Assert.Equal(LaneEventKind.TurnLevelTodo, question.Kind);
        Assert.Equal("question:q1", question.TodoId);
        var duplicateQuestion = tracker.Consume(Event("question_request", e => e.QuestionId = "q1"), At(3));
        Assert.Equal(LaneEventKind.DuplicateTurnLevelTodo, duplicateQuestion.Kind);
        Assert.Equal("question:q1", duplicateQuestion.TodoId);

        Assert.Equal(LaneEventKind.Ignored, tracker.Consume(Event("approval_request"), T0).Kind);
        Assert.Equal(new[] { "approval:a1", "question:q1" }, tracker.TurnTodos);

        Assert.Equal(LaneEventKind.Ignored, tracker.Consume(Event("delta", e => e.Content = "?"), T0).Kind);
        Assert.Equal(LaneEventKind.Ignored, tracker.Consume(Event("done", e => e.MessageId = 3), T0).Kind);
        Assert.All(tracker.Statuses, s =>
        {
            Assert.Equal(LanePhase.Pending, s.Phase);
            Assert.False(s.IsClosed);
        });
    }

    [Fact]
    public void UnagentedTurnError_IsHandledOnce_WithoutSwallowingCompletedLane()
    {
        var tracker = new MultiLaneRunTracker(
            "acct-demo",
            "sess-demo",
            "turn-7",
            new[] { new AgentSpec { Kind = "left" }, new AgentSpec { Kind = "right" } });
        var rightKey = tracker.Statuses[1].Key;

        tracker.Consume(Event("delta", e =>
        {
            e.Agent = "left";
            e.Content = "左";
        }), T0);
        tracker.Consume(Event("done", e =>
        {
            e.Agent = "left";
            e.MessageId = 11;
        }), At(1));

        var turnError = tracker.Consume(Event("error", e => e.Message = "本轮通道断开"), At(2));
        Assert.Equal(LaneEventKind.TurnLevelTodo, turnError.Kind);
        Assert.Equal("error", turnError.TodoId);
        Assert.Equal(LanePhase.Completed, tracker.StatusForKind("left")!.Phase);
        Assert.Equal(11, tracker.StatusForKind("left")!.MessageId);
        Assert.Equal(LanePhase.Failed, tracker.StatusForKind("right")!.Phase);
        Assert.Equal("本轮通道断开", tracker.StatusForKind("right")!.Failure);

        var rightAfterError = LaneSnapshot(tracker.StatusForKind("right"));
        var duplicateError = tracker.Consume(Event("error", e => e.Message = "重复"), At(3));
        Assert.Equal(LaneEventKind.DuplicateTurnLevelTodo, duplicateError.Kind);
        Assert.Equal("error", duplicateError.TodoId);
        Assert.Equal(rightAfterError, LaneSnapshot(tracker.StatusForKind("right")));

        Assert.Equal(
            rightKey,
            tracker.Consume(Event("delta", e =>
            {
                e.Agent = "right";
                e.Content = "迟";
            }), At(4)).Key);
        Assert.Equal(
            rightKey,
            tracker.Consume(Event("done", e =>
            {
                e.Agent = "right";
                e.FinishReason = "error";
            }), At(5)).Key);
        Assert.Equal(LanePhase.Failed, tracker.StatusForKind("right")!.Phase);
        Assert.Equal(LanePhase.Completed, tracker.StatusForKind("left")!.Phase);
        Assert.Null(tracker.StatusForKind("left")!.Failure);
        Assert.Equal(new[] { "left" }, tracker.CompletedKinds);
        Assert.Equal(new[] { "right" }, tracker.FailedKinds);
        Assert.True(tracker.IsSettled);
    }

    [Fact]
    public void TrackerDeduplicatesSpecs_AndOnlySettlesWhenEveryLaneIsClosed()
    {
        var tracker = new MultiLaneRunTracker(
            " acct-demo ",
            "sess-demo",
            " turn-7 ",
            new[]
            {
                new AgentSpec { Kind = "left" },
                new AgentSpec { Kind = " left " },
                new AgentSpec { Kind = "right" },
            });
        Assert.Equal(new[] { "left", "right" }, tracker.Statuses.Select(s => s.Kind));
        Assert.Equal(new[] { 0, 1 }, tracker.Statuses.Select(s => s.Order));
        Assert.Equal(new LaneKey("acct-demo", "sess-demo", "turn-7", "left"), tracker.Statuses[0].Key);
        Assert.False(tracker.IsSettled);

        Assert.Equal(
            tracker.Statuses[0].Key,
            tracker.Consume(Event("done", e => e.Agent = "left"), T0).Key);
        Assert.False(tracker.IsSettled);
        Assert.True(tracker.Statuses[0].IsClosed);
        Assert.False(tracker.Statuses[1].IsClosed);

        Assert.Equal(
            tracker.Statuses[1].Key,
            tracker.Consume(Event("done", e => e.Agent = "right"), At(1)).Key);
        Assert.True(tracker.IsSettled);

        var empty = new MultiLaneRunTracker("acct-demo", "sess-demo", "turn-7", Array.Empty<AgentSpec>());
        Assert.Empty(empty.Statuses);
        Assert.False(empty.IsSettled);
        Assert.Equal(LaneEventKind.Ignored, empty.Consume(Event("delta", e => e.Agent = "left"), T0).Kind);
    }

    [Fact]
    public void DoneFrames_MapCancelledDegradedAndUnknownFinishReasons()
    {
        var tracker = new MultiLaneRunTracker(
            "acct-demo",
            "sess-demo",
            "turn-7",
            new[]
            {
                new AgentSpec { Kind = "cancel" },
                new AgentSpec { Kind = "degrade" },
                new AgentSpec { Kind = "mystery" },
                new AgentSpec { Kind = "zero" },
            });

        tracker.Consume(Event("done", e =>
        {
            e.Agent = "cancel";
            e.FinishReason = "cancelled";
        }), T0);
        tracker.Consume(Event("done", e =>
        {
            e.Agent = "degrade";
            e.MessageId = 7;
            e.FinishReason = "degraded";
        }), T0);
        tracker.Consume(Event("done", e =>
        {
            e.Agent = "mystery";
            e.FinishReason = "truncated";
        }), T0);
        tracker.Consume(Event("done", e =>
        {
            e.Agent = "zero";
            e.MessageId = 0;
            e.FinishReason = "ok";
        }), T0);

        Assert.Equal(LanePhase.Cancelled, tracker.StatusForKind("cancel")!.Phase);
        Assert.True(tracker.StatusForKind("cancel")!.IsClosed);
        Assert.Null(tracker.StatusForKind("cancel")!.MessageId);

        Assert.Equal(LanePhase.Completed, tracker.StatusForKind("degrade")!.Phase);
        Assert.True(tracker.StatusForKind("degrade")!.IsDegraded);
        Assert.Equal(7, tracker.StatusForKind("degrade")!.MessageId);

        var mystery = tracker.StatusForKind("mystery")!;
        Assert.Equal(LanePhase.Failed, mystery.Phase);
        Assert.Equal("回答未完成（truncated）", mystery.Failure);
        Assert.Equal("truncated", mystery.FinishReason);
        Assert.Null(mystery.MessageId);

        // message_id 为 0 视为未回执，不能写成 0。
        Assert.Equal(LanePhase.Completed, tracker.StatusForKind("zero")!.Phase);
        Assert.Null(tracker.StatusForKind("zero")!.MessageId);
        Assert.True(tracker.IsSettled);
        Assert.Equal(new[] { "mystery" }, tracker.FailedKinds);
    }

    [Fact]
    public void LaneError_FallsBackToCodeThenDefaultReason_AndRepeatsAreDuplicates()
    {
        var tracker = new MultiLaneRunTracker(
            "acct-demo",
            "sess-demo",
            "turn-7",
            new[] { new AgentSpec { Kind = "left" }, new AgentSpec { Kind = "right" } });
        var leftKey = tracker.Statuses[0].Key;

        Assert.Equal(
            leftKey,
            tracker.Consume(Event("error", e =>
            {
                e.Agent = "left";
                e.Code = "rate_limited";
            }), At(1)).Key);
        Assert.Equal("rate_limited", tracker.StatusForKind("left")!.Failure);
        Assert.Equal(LanePhase.Failed, tracker.StatusForKind("left")!.Phase);
        // error 只标失败原因，仍等本栏 done 收尾。
        Assert.False(tracker.StatusForKind("left")!.IsClosed);

        var repeated = tracker.Consume(Event("error", e =>
        {
            e.Agent = "left";
            e.Message = "重复";
        }), At(2));
        Assert.Equal(LaneEventKind.Duplicate, repeated.Kind);
        Assert.Equal(leftKey, repeated.Key);
        Assert.Equal("rate_limited", tracker.StatusForKind("left")!.Failure);

        tracker.Consume(Event("error", e => e.Agent = "right"), At(3));
        Assert.Equal("请求失败", tracker.StatusForKind("right")!.Failure);
        Assert.Equal(new[] { "left", "right" }, tracker.FailedKinds);
        Assert.False(tracker.IsSettled);
    }
}
