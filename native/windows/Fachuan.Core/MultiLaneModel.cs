// 按需多答的纯值模型：选择 / 目录校验 / 发送计划 / 栏键映射 / 逐栏状态。
//
// 端口自 native/apple/FachuanKit/Sources/FachuanKit/MultiLaneModel.swift，与后端
// apps/agent/services/chat/multi.py 的契约对齐：
// - MaxLanes = 5 是硬上限，超过在发送前拦截（服务端同样 400，不静默截断）；
// - 同一 kind 只保留第一项（normalize_agents），不支持同 kind 多模型；
// - 原生按需多答选择器只显式开放 1–3 栏：0 栏 = 会话默认单答，1 栏 = 单答该后端，
//   2–3 栏 = 显式多答（ExplicitMultiMinLanes…ExplicitMultiMaxLanes）；
// - 切后端时保留旧 model / thinkingLevel 并重新校验；不自动替换成新后端的默认模型，
//   否则可能悄悄换成更贵的模型。校验失败只给出缺失 / 不可用原因，由用户显式改选。
//
// 端口差异（Windows 表示能力所限，已尽量按 Mac 语义收口）：
// - BackendOption.Models / ThinkingLevels 是非空 List（服务端 openapi BackendOptionOut 的默认值
//   就是 []），Mac 里 `models == nil`（旧部署未上报）的宽容分支在 Windows 无法区分，按空清单处理；
//   即空清单 = 该后端不提供任何模型 / 思考档位，已存的显式值会被拦下并给出原因。

namespace Fachuan.Core;

/// <summary>多栏值共用的去空白助手（对应 Swift 文件私有的 <c>laneTrim</c>）。</summary>
internal static class LaneText
{
    /// <summary>去掉首尾空白 / 换行；空串归一成 <c>null</c>。</summary>
    public static string? Trim(string? value)
    {
        var trimmed = value?.Trim() ?? "";
        return trimmed.Length == 0 ? null : trimmed;
    }
}

// MARK: - 目录

/// <summary>本轮可用的后端清单 + 账号权限 + 单答默认后端。</summary>
public sealed class MultiLaneCatalog
{
    private static readonly IReadOnlyList<BackendOption> EmptyBackends = Array.Empty<BackendOption>();

    /// <param name="backends">本轮可选后端；<c>null</c> 视为空清单。</param>
    /// <param name="permittedKinds">当前账号有权限使用的后端 kind；<c>null</c> = 不额外限制（以 <c>Available</c> 为准）。</param>
    /// <param name="defaultKind">单答（未显式选栏）时使用的会话默认后端；<c>null</c> = 取清单第一项可用者。</param>
    public MultiLaneCatalog(
        IReadOnlyList<BackendOption>? backends = null,
        IReadOnlySet<string>? permittedKinds = null,
        string? defaultKind = null)
    {
        Backends = backends ?? EmptyBackends;
        PermittedKinds = permittedKinds;
        DefaultKind = LaneText.Trim(defaultKind);
    }

    public IReadOnlyList<BackendOption> Backends { get; }

    /// <summary>当前账号有权限的后端 kind；<c>null</c> = 不额外限制。</summary>
    public IReadOnlySet<string>? PermittedKinds { get; }

    /// <summary>单答时的会话默认后端 kind；<c>null</c> = 取清单第一项可用者。</summary>
    public string? DefaultKind { get; }

    public BackendOption? Backend(string? kind)
    {
        var key = LaneText.Trim(kind);
        return key is null ? null : Backends.FirstOrDefault(b => b.Kind == key);
    }

    public bool IsPermitted(string? kind)
    {
        if (PermittedKinds is null) return true;
        var key = LaneText.Trim(kind);
        return key is not null && PermittedKinds.Contains(key);
    }

    /// <summary>
    /// 单答时实际使用的后端：显式 <see cref="DefaultKind"/> 优先（即便不可用也要在发前报出原因），
    /// 否则取第一项可用且有权限的后端。
    /// </summary>
    public string? ResolvedDefaultKind =>
        DefaultKind ?? Backends.FirstOrDefault(b => b.Available && IsPermitted(b.Kind))?.Kind;
}

// MARK: - 校验问题

public enum MultiLaneIssueKind
{
    DuplicateKind,
    TooManyLanes,
    UnknownBackend,
    BackendUnavailable,
    NoPermission,
    ModelUnavailable,
    ThinkingUnavailable,
    NoDefaultBackend,
}

/// <summary>一条发前拦截原因：任何一条存在就不发送，且只说原因、不静默改选。</summary>
public sealed record MultiLaneIssue
{
    private MultiLaneIssue(
        MultiLaneIssueKind kind,
        string? laneKind = null,
        string? model = null,
        string? thinkingLevel = null,
        string? reason = null,
        int? limit = null)
    {
        Kind = kind;
        LaneKind = laneKind;
        Model = model;
        ThinkingLevel = thinkingLevel;
        Reason = reason;
        Limit = limit;
    }

    public MultiLaneIssueKind Kind { get; }

    /// <summary>问题所属栏的后端 kind；轮级问题（超限 / 无默认后端）为 <c>null</c>。</summary>
    public string? LaneKind { get; }

    /// <summary><see cref="MultiLaneIssueKind.ModelUnavailable"/> 里失效的模型名。</summary>
    public string? Model { get; }

    /// <summary><see cref="MultiLaneIssueKind.ThinkingUnavailable"/> 里失效的思考档位。</summary>
    public string? ThinkingLevel { get; }

    /// <summary><see cref="MultiLaneIssueKind.BackendUnavailable"/> 里后端自检给出的原因。</summary>
    public string? Reason { get; }

    /// <summary><see cref="MultiLaneIssueKind.TooManyLanes"/> 的硬上限。</summary>
    public int? Limit { get; }

    public static MultiLaneIssue DuplicateKind(string kind) =>
        new(MultiLaneIssueKind.DuplicateKind, laneKind: kind);

    public static MultiLaneIssue TooManyLanes(int limit) =>
        new(MultiLaneIssueKind.TooManyLanes, limit: limit);

    public static MultiLaneIssue UnknownBackend(string kind) =>
        new(MultiLaneIssueKind.UnknownBackend, laneKind: kind);

    public static MultiLaneIssue BackendUnavailable(string kind, string reason) =>
        new(MultiLaneIssueKind.BackendUnavailable, laneKind: kind, reason: reason);

    public static MultiLaneIssue NoPermission(string kind) =>
        new(MultiLaneIssueKind.NoPermission, laneKind: kind);

    public static MultiLaneIssue ModelUnavailable(string backend, string model) =>
        new(MultiLaneIssueKind.ModelUnavailable, laneKind: backend, model: model);

    public static MultiLaneIssue ThinkingUnavailable(string backend, string level) =>
        new(MultiLaneIssueKind.ThinkingUnavailable, laneKind: backend, thinkingLevel: level);

    public static MultiLaneIssue NoDefaultBackend { get; } = new(MultiLaneIssueKind.NoDefaultBackend);

    /// <summary>给律师看的一句话原因（措辞与 Mac 端一致，含「不会自动替换」提示）。</summary>
    public string Message => Kind switch
    {
        MultiLaneIssueKind.DuplicateKind => string.IsNullOrEmpty(LaneKind)
            ? "同一后端只能保留一栏"
            : $"同一后端只能保留一栏（{LaneKind} 已选过），不支持同 kind 多模型",
        MultiLaneIssueKind.TooManyLanes => $"最多同时选择 {Limit} 栏回答",
        MultiLaneIssueKind.UnknownBackend => string.IsNullOrEmpty(LaneKind)
            ? "未选择后端"
            : $"后端清单中没有 {LaneKind}",
        MultiLaneIssueKind.BackendUnavailable => string.IsNullOrEmpty(Reason)
            ? $"{LaneKind} 当前不可用"
            : $"{LaneKind} 当前不可用：{Reason}",
        MultiLaneIssueKind.NoPermission => $"当前账号无权限使用 {LaneKind}",
        MultiLaneIssueKind.ModelUnavailable => $"{LaneKind} 不提供模型 {Model}，请重新选择（不会自动替换）",
        MultiLaneIssueKind.ThinkingUnavailable => $"{LaneKind} 不支持思考档位 {ThinkingLevel}，请重新选择（不会自动替换）",
        _ => "没有可用的默认后端",
    };
}

// MARK: - 选择

/// <summary>一栏的选择：后端 + 可选模型 + 可选思考档位（<c>null</c> = 平台默认）。</summary>
public sealed record MultiLaneChoice
{
    private string _kind = "";
    private string? _model;
    private string? _thinkingLevel;

    public MultiLaneChoice(string kind, string? model = null, string? thinkingLevel = null)
    {
        Kind = kind;
        Model = model;
        ThinkingLevel = thinkingLevel;
    }

    /// <summary>后端 kind（栏身份：同轮内 kind 去重）。</summary>
    public string Kind
    {
        get => _kind;
        set => _kind = LaneText.Trim(value) ?? "";
    }

    public string? Model
    {
        get => _model;
        set => _model = LaneText.Trim(value);
    }

    public string? ThinkingLevel
    {
        get => _thinkingLevel;
        set => _thinkingLevel = LaneText.Trim(value);
    }
}

public enum MultiLaneEditKind
{
    Added,
    Removed,
    Rejected,
}

/// <summary>选择器一次编辑的结果：新增 / 移除成功，或被拒（带原因）。</summary>
public sealed class MultiLaneEditResult
{
    private MultiLaneEditResult(MultiLaneEditKind kind, MultiLaneChoice? choice, IReadOnlyList<MultiLaneIssue> issues)
    {
        Kind = kind;
        Choice = choice;
        Issues = issues;
    }

    public MultiLaneEditKind Kind { get; }

    /// <summary>被新增或被移除的那一栏；被拒时为 <c>null</c>。</summary>
    public MultiLaneChoice? Choice { get; }

    /// <summary>被拒原因（仅 <see cref="MultiLaneEditKind.Rejected"/> 非空）。</summary>
    public IReadOnlyList<MultiLaneIssue> Issues { get; }

    public bool IsRejected => Kind == MultiLaneEditKind.Rejected;

    public static MultiLaneEditResult Added(MultiLaneChoice choice) =>
        new(MultiLaneEditKind.Added, choice, Array.Empty<MultiLaneIssue>());

    public static MultiLaneEditResult Removed(MultiLaneChoice choice) =>
        new(MultiLaneEditKind.Removed, choice, Array.Empty<MultiLaneIssue>());

    public static MultiLaneEditResult Rejected(params MultiLaneIssue[] issues) =>
        new(MultiLaneEditKind.Rejected, null, issues);
}

public enum MultiLaneSwitchKind
{
    Switched,
    Unchanged,
    Rejected,
}

/// <summary>切换某栏后端的结果：切换后立即按新后端重校验，把问题一起带出去。</summary>
public sealed class MultiLaneSwitchOutcome
{
    private MultiLaneSwitchOutcome(MultiLaneSwitchKind kind, MultiLaneChoice? choice, IReadOnlyList<MultiLaneIssue> issues)
    {
        Kind = kind;
        Choice = choice;
        Issues = issues;
    }

    public MultiLaneSwitchKind Kind { get; }

    /// <summary>切换后的那栏（模型 / 思考档位保持旧值）；被拒时为 <c>null</c>。</summary>
    public MultiLaneChoice? Choice { get; }

    /// <summary>切换后按新后端重校验的问题；被拒时是拒绝原因。</summary>
    public IReadOnlyList<MultiLaneIssue> Issues { get; }

    public static MultiLaneSwitchOutcome Switched(MultiLaneChoice choice, IReadOnlyList<MultiLaneIssue> issues) =>
        new(MultiLaneSwitchKind.Switched, choice, issues);

    public static MultiLaneSwitchOutcome Unchanged(MultiLaneChoice choice) =>
        new(MultiLaneSwitchKind.Unchanged, choice, Array.Empty<MultiLaneIssue>());

    public static MultiLaneSwitchOutcome Rejected(params MultiLaneIssue[] issues) =>
        new(MultiLaneSwitchKind.Rejected, null, issues);
}

/// <summary>
/// 本轮参与方的值驱动选择。空 <see cref="Lanes"/> = 单答会话默认后端；显式选 1 栏 = 单答该后端；
/// 选 2–3 栏 = 按需多答。所有编辑都只改本对象，不触碰 Store 或 UI。
/// </summary>
public sealed class MultiLaneSelection
{
    /// <summary>与后端 <c>services/chat/multi.py</c> 的 <c>MAX_ANSWERS</c> 同值：硬上限，超过发前拦截。</summary>
    public const int MaxLanes = 5;

    /// <summary>原生按需多答选择器显式开放的栏数下限（1 栏即单答）。</summary>
    public const int PickerMinLanes = 1;

    /// <summary>原生按需多答选择器显式开放的栏数上限。</summary>
    public const int PickerMaxLanes = 3;

    /// <summary>显式多答的栏数下限（1 栏是单答，不叫多答）。</summary>
    public const int ExplicitMultiMinLanes = 2;

    /// <summary>显式多答的栏数上限。</summary>
    public const int ExplicitMultiMaxLanes = 3;

    private readonly List<MultiLaneChoice> _lanes;

    /// <param name="lanes">已选各栏（保持选择顺序；不自动归一化，归一化见 <see cref="Normalized"/>）。</param>
    /// <param name="defaultKind">单答时的会话默认后端 kind。</param>
    public MultiLaneSelection(IEnumerable<MultiLaneChoice>? lanes = null, string? defaultKind = null)
    {
        _lanes = lanes is null ? new List<MultiLaneChoice>() : new List<MultiLaneChoice>(lanes);
        DefaultKind = LaneText.Trim(defaultKind);
    }

    /// <summary>已选各栏，按选择顺序（事件到达顺序不影响这里）。</summary>
    public IReadOnlyList<MultiLaneChoice> Lanes => _lanes;

    public string? DefaultKind { get; }

    /// <summary>去重（同 kind 只保留第一项，含其模型与思考档位）并截到硬上限 5。</summary>
    public MultiLaneSelection Normalized()
    {
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var kept = new List<MultiLaneChoice>();
        foreach (var lane in _lanes)
        {
            var kind = LaneText.Trim(lane.Kind);
            if (kind is null || !seen.Add(kind)) continue;
            kept.Add(new MultiLaneChoice(kind, lane.Model, lane.ThinkingLevel));
            if (kept.Count == MaxLanes) break;
        }
        return new MultiLaneSelection(kept, DefaultKind);
    }

    /// <summary>归一化后是否已达到显式多答（≥2 栏）。</summary>
    public bool IsMulti => Normalized().Lanes.Count >= ExplicitMultiMinLanes;

    /// <summary>追加一栏：同 kind 拒绝并保留第一项；达到硬上限 5 拒绝。</summary>
    public MultiLaneEditResult Add(MultiLaneChoice choice)
    {
        var kind = LaneText.Trim(choice.Kind);
        if (kind is null) return MultiLaneEditResult.Rejected(MultiLaneIssue.UnknownBackend(""));
        if (_lanes.Any(l => LaneText.Trim(l.Kind) == kind))
        {
            return MultiLaneEditResult.Rejected(MultiLaneIssue.DuplicateKind(kind));
        }
        if (_lanes.Count >= MaxLanes)
        {
            return MultiLaneEditResult.Rejected(MultiLaneIssue.TooManyLanes(MaxLanes));
        }
        var added = new MultiLaneChoice(kind, choice.Model, choice.ThinkingLevel);
        _lanes.Add(added);
        return MultiLaneEditResult.Added(added);
    }

    public MultiLaneEditResult Add(string kind, string? model = null, string? thinkingLevel = null) =>
        Add(new MultiLaneChoice(kind, model, thinkingLevel));

    /// <summary>选择器勾选 / 取消：已选则移除，未选则追加（同样受同 kind 与上限约束）。</summary>
    public MultiLaneEditResult Toggle(string kind)
    {
        var key = LaneText.Trim(kind);
        if (key is null) return MultiLaneEditResult.Rejected(MultiLaneIssue.UnknownBackend(""));
        var index = _lanes.FindIndex(l => LaneText.Trim(l.Kind) == key);
        if (index >= 0)
        {
            var removed = _lanes[index];
            _lanes.RemoveAt(index);
            return MultiLaneEditResult.Removed(removed);
        }
        return Add(new MultiLaneChoice(key));
    }

    /// <summary>给已选的一栏换模型；该栏不存在时返回 <c>false</c>。</summary>
    public bool SetModel(string kind, string? model)
    {
        var key = LaneText.Trim(kind);
        if (key is null) return false;
        var index = _lanes.FindIndex(l => LaneText.Trim(l.Kind) == key);
        if (index < 0) return false;
        _lanes[index].Model = model;
        return true;
    }

    /// <summary>给已选的一栏换思考档位；该栏不存在时返回 <c>false</c>。</summary>
    public bool SetThinkingLevel(string kind, string? level)
    {
        var key = LaneText.Trim(kind);
        if (key is null) return false;
        var index = _lanes.FindIndex(l => LaneText.Trim(l.Kind) == key);
        if (index < 0) return false;
        _lanes[index].ThinkingLevel = level;
        return true;
    }

    /// <summary>
    /// 切换某栏后端：旧 model / thinkingLevel 原样保留并立即按新后端重校验。
    /// 不自动替换成新后端的默认模型——新默认可能更贵，必须由用户显式确认。
    /// </summary>
    public MultiLaneSwitchOutcome SwitchBackend(string fromKind, string toKind, MultiLaneCatalog catalog)
    {
        var old = LaneText.Trim(fromKind);
        var index = old is null ? -1 : _lanes.FindIndex(l => LaneText.Trim(l.Kind) == old);
        if (index < 0) return MultiLaneSwitchOutcome.Rejected(MultiLaneIssue.UnknownBackend(old ?? ""));
        var next = LaneText.Trim(toKind);
        if (next is null) return MultiLaneSwitchOutcome.Rejected(MultiLaneIssue.UnknownBackend(""));
        if (next == old) return MultiLaneSwitchOutcome.Unchanged(_lanes[index]);
        if (_lanes.Any(l => LaneText.Trim(l.Kind) == next))
        {
            return MultiLaneSwitchOutcome.Rejected(MultiLaneIssue.DuplicateKind(next));
        }
        var choice = _lanes[index];
        choice.Kind = next;
        return MultiLaneSwitchOutcome.Switched(choice, IssuesFor(choice, catalog));
    }

    /// <summary>发送前校验：重复 kind / 超限 / 不可用 / 无权限 / 模型或档位缺失全部拦截。</summary>
    public IReadOnlyList<MultiLaneIssue> Validation(MultiLaneCatalog catalog)
    {
        if (_lanes.Count == 0)
        {
            var kind = DefaultKind ?? catalog.ResolvedDefaultKind;
            if (kind is null) return new[] { MultiLaneIssue.NoDefaultBackend };
            return BackendIssues(kind, catalog);
        }
        var issues = new List<MultiLaneIssue>();
        if (_lanes.Count > MaxLanes) issues.Add(MultiLaneIssue.TooManyLanes(MaxLanes));
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var lane in _lanes)
        {
            var kind = LaneText.Trim(lane.Kind) ?? "";
            if (!seen.Add(kind))
            {
                issues.Add(MultiLaneIssue.DuplicateKind(kind));
                continue;
            }
            issues.AddRange(IssuesFor(lane, catalog));
        }
        return issues;
    }

    /// <summary>校验通过时给出参与计划；任一问题存在时计划为 <c>null</c>。</summary>
    public MultiLaneResolution Resolve(MultiLaneCatalog catalog, bool hasMaterials = false)
    {
        var issues = Validation(catalog);
        if (issues.Count > 0) return new MultiLaneResolution(issues, null);

        IReadOnlyList<MultiLaneChoice> choices;
        if (_lanes.Count == 0)
        {
            var kind = DefaultKind ?? catalog.ResolvedDefaultKind;
            if (kind is null) return new MultiLaneResolution(new[] { MultiLaneIssue.NoDefaultBackend }, null);
            choices = new[] { new MultiLaneChoice(kind) };
        }
        else
        {
            choices = _lanes;
        }

        var participants = choices.Select(choice => new MultiLaneParticipant(
            new AgentSpec
            {
                Kind = choice.Kind,
                Model = LaneText.Trim(choice.Model),
                ThinkingLevel = LaneText.Trim(choice.ThinkingLevel),
            },
            catalog.Backend(choice.Kind)?.Label ?? choice.Kind)).ToList();
        return new MultiLaneResolution(Array.Empty<MultiLaneIssue>(), new MultiLanePlan(participants, hasMaterials));
    }

    /// <summary>发前拦截入口：有任一问题就返回 <c>null</c>（不发送）。</summary>
    public IReadOnlyList<AgentSpec>? SendSpecs(MultiLaneCatalog catalog) => Resolve(catalog).Plan?.Specs;

    private static List<MultiLaneIssue> BackendIssues(string kind, MultiLaneCatalog catalog)
    {
        var key = LaneText.Trim(kind);
        if (key is null) return new List<MultiLaneIssue> { MultiLaneIssue.UnknownBackend("") };
        var backend = catalog.Backend(key);
        if (backend is null) return new List<MultiLaneIssue> { MultiLaneIssue.UnknownBackend(key) };
        if (!catalog.IsPermitted(key)) return new List<MultiLaneIssue> { MultiLaneIssue.NoPermission(key) };
        if (!backend.Available)
        {
            var reason = LaneText.Trim(backend.Reason) ?? "";
            return new List<MultiLaneIssue>
            {
                MultiLaneIssue.BackendUnavailable(key, reason.Length == 0 ? "后端未就绪" : reason),
            };
        }
        return new List<MultiLaneIssue>();
    }

    private static List<MultiLaneIssue> IssuesFor(MultiLaneChoice choice, MultiLaneCatalog catalog)
    {
        var issues = BackendIssues(choice.Kind, catalog);
        if (issues.Count > 0) return issues;
        var backend = catalog.Backend(choice.Kind);
        if (backend is null) return issues;
        var model = LaneText.Trim(choice.Model);
        if (model is not null && (backend.Models.Count == 0 || !backend.Models.Contains(model)))
        {
            issues.Add(MultiLaneIssue.ModelUnavailable(choice.Kind, model));
        }
        var level = LaneText.Trim(choice.ThinkingLevel);
        if (level is not null && (backend.ThinkingLevels.Count == 0 || !backend.ThinkingLevels.Contains(level)))
        {
            issues.Add(MultiLaneIssue.ThinkingUnavailable(choice.Kind, level));
        }
        return issues;
    }
}

// MARK: - 参与计划

/// <summary>一个参与本轮的后端：发给服务端的规格 + 给用户看的名称。</summary>
public sealed class MultiLaneParticipant
{
    public MultiLaneParticipant(AgentSpec spec, string label)
    {
        Spec = spec;
        Label = label;
    }

    public AgentSpec Spec { get; }

    /// <summary>给律师看的后端名（目录里的 <c>label</c>）；目录缺该项时退化成 kind。</summary>
    public string Label { get; }

    public string Kind => Spec.Kind;

    public string? Model => Spec.Model;

    public string? ThinkingLevel => Spec.ThinkingLevel;

    /// <summary>"label · model · 思考 level"（缺项省略）。</summary>
    public string Summary
    {
        get
        {
            var parts = new List<string> { Label };
            if (Spec.Model is { Length: > 0 } model) parts.Add(model);
            if (Spec.ThinkingLevel is { Length: > 0 } level) parts.Add($"思考 {level}");
            return string.Join(" · ", parts);
        }
    }
}

/// <summary>
/// 发前向律师展示的实际参与计划：实际参与者、真实请求数、材料外发提示与额外评审开销说明。
/// 额外评审开销只做定性提示，不编造金额 / 百分比 / token 数。
/// </summary>
public sealed class MultiLanePlan
{
    public MultiLanePlan(IReadOnlyList<MultiLaneParticipant> participants, bool hasMaterials)
    {
        Participants = participants;
        HasMaterials = hasMaterials;
        IsMulti = participants.Count > 1;
        Specs = participants.Select(p => p.Spec).ToList();
        if (IsMulti && hasMaterials)
        {
            var names = string.Join("、", participants.Select(p => p.Label));
            MaterialsNotice = $"本轮材料会同时发送给 {participants.Count} 个后端：{names}。";
        }
        ExtraReviewNotice = IsMulti
            ? "多答会增加额外评审开销：如需综合评审，评审批次会再调用模型，具体费用以实际用量为准。"
            : null;
    }

    public IReadOnlyList<MultiLaneParticipant> Participants { get; }

    /// <summary>是否多栏（参与后端 &gt; 1）。</summary>
    public bool IsMulti { get; }

    /// <summary>本轮是否带材料（附件 / 检索材料）。</summary>
    public bool HasMaterials { get; }

    /// <summary>多栏且有材料时才出现的材料外发提示：逐一点名材料会发给哪几个后端。</summary>
    public string? MaterialsNotice { get; }

    /// <summary>多栏时才出现的定性开销提示（不含金额 / 百分比 / token 数）。</summary>
    public string? ExtraReviewNotice { get; }

    public IReadOnlyList<AgentSpec> Specs { get; }

    /// <summary>本轮实际会发出的后端请求数（每个参与后端各一次）。</summary>
    public int RequestCount => Participants.Count;

    public string Summary
    {
        get
        {
            var descriptions = Participants.Select(p => p.Summary).ToList();
            if (descriptions.Count == 0) return "实际参与者：无";
            if (descriptions.Count == 1) return $"实际参与者：{descriptions[0]}";
            return $"实际参与者（{descriptions.Count} 个）：{string.Join("、", descriptions)}";
        }
    }
}

/// <summary>发前校验的结果：拦截原因 + （通过时的）参与计划。</summary>
public sealed class MultiLaneResolution
{
    internal MultiLaneResolution(IReadOnlyList<MultiLaneIssue> issues, MultiLanePlan? plan)
    {
        Issues = issues;
        Plan = plan;
    }

    /// <summary>拦截原因；空 = 可以发送。</summary>
    public IReadOnlyList<MultiLaneIssue> Issues { get; }

    /// <summary>通过校验时的参与计划；有任何问题时为 <c>null</c>。</summary>
    public MultiLanePlan? Plan { get; }

    public bool CanSend => Issues.Count == 0 && Plan is not null;

    /// <summary>给律师看的一行拦截原因（多条用「；」连接）；可发送时为 <c>null</c>。</summary>
    public string? BlockingMessage =>
        Issues.Count == 0 ? null : string.Join("；", Issues.Select(i => i.Message));
}

// MARK: - 栏键与逐栏状态

/// <summary>
/// 一栏的全局唯一键：账号 / 会话 / 客户端轮次 / 后端 kind。
/// 不能只用 kind：不同账号、会话或轮次里同一个后端是不同栏；同轮内 kind 去重由选择层保证。
/// </summary>
public sealed record LaneKey
{
    public LaneKey(string account, string session, string clientTurn, string agentKind)
    {
        Account = LaneText.Trim(account) ?? "";
        Session = LaneText.Trim(session) ?? "";
        ClientTurn = LaneText.Trim(clientTurn) ?? "";
        AgentKind = LaneText.Trim(agentKind) ?? "";
    }

    public string Account { get; }

    public string Session { get; }

    public string ClientTurn { get; }

    public string AgentKind { get; }
}

public enum LanePhase
{
    Pending,
    Running,
    Completed,
    Failed,
    Cancelled,
}

/// <summary>这一栏答案的来源：哪个后端、哪个模型、哪个思考档位、服务端 run_id。</summary>
public sealed record LaneSource
{
    private string? _runId;

    public LaneSource(string kind, string? model = null, string? thinkingLevel = null, string? runId = null)
    {
        Kind = kind;
        Model = LaneText.Trim(model);
        ThinkingLevel = LaneText.Trim(thinkingLevel);
        RunId = runId;
    }

    public string Kind { get; }

    public string? Model { get; }

    public string? ThinkingLevel { get; }

    /// <summary>服务端 run_id：本栏首帧绑定后不再变（改换 run_id 的帧在 tracker 层丢弃）。</summary>
    public string? RunId
    {
        get => _runId;
        set => _runId = LaneText.Trim(value);
    }

    /// <summary>"kind · model · 思考 level"（缺项省略）。</summary>
    public string Label
    {
        get
        {
            var parts = new List<string> { Kind };
            if (Model is { Length: > 0 } model) parts.Add(model);
            if (ThinkingLevel is { Length: > 0 } level) parts.Add($"思考 {level}");
            return string.Join(" · ", parts);
        }
    }
}

/// <summary>每栏独立的状态：耗时 / 来源 / 失败原因 / 完成回执，数组顺序按选择顺序。</summary>
public sealed class LaneStatus
{
    internal LaneStatus(LaneKey key, int order, LaneSource source)
    {
        Key = key;
        Order = order;
        Source = source;
    }

    public LaneKey Key { get; }

    /// <summary>选择顺序（0 起）；事件到达顺序不改变它。</summary>
    public int Order { get; }

    public LanePhase Phase { get; internal set; } = LanePhase.Pending;

    public LaneSource Source { get; }

    public DateTime? StartedAt { get; internal set; }

    public DateTime? FinishedAt { get; internal set; }

    /// <summary>本栏独立耗时（秒）：首次受理帧到 error / done 收尾；未收尾为 <c>null</c>。</summary>
    public double? DurationSeconds { get; internal set; }

    public string? Failure { get; internal set; }

    public long? MessageId { get; internal set; }

    public string? FinishReason { get; internal set; }

    public bool IsDegraded { get; internal set; }

    /// <summary>
    /// 收到本栏 <c>done</c> 才关闭；<c>error</c> 只标失败原因，仍等本栏 <c>done</c> 收尾
    /// （与后端失败矩阵一致）。
    /// </summary>
    public bool IsClosed { get; internal set; }

    public string Kind => Key.AgentKind;
}

public enum LaneEventKind
{
    Accepted,
    Duplicate,
    Late,
    TurnLevelTodo,
    DuplicateTurnLevelTodo,
    Ignored,
}

/// <summary>一帧 SSE 在多栏运行里的处置：归到哪一栏 / 是重复或迟到 / 是轮级待办 / 丢弃。</summary>
public sealed record LaneEventDisposition
{
    private LaneEventDisposition(LaneEventKind kind, LaneKey? key, string? todoId)
    {
        Kind = kind;
        Key = key;
        TodoId = todoId;
    }

    public LaneEventKind Kind { get; }

    /// <summary>受理 / 重复 / 迟到帧所属的栏；轮级待办与丢弃帧为 <c>null</c>。</summary>
    public LaneKey? Key { get; }

    /// <summary>轮级待办键（<c>approval:&lt;id&gt;</c> / <c>question:&lt;id&gt;</c> / <c>error</c>）；其余为 <c>null</c>。</summary>
    public string? TodoId { get; }

    public static LaneEventDisposition Accepted(LaneKey key) => new(LaneEventKind.Accepted, key, null);

    public static LaneEventDisposition Duplicate(LaneKey key) => new(LaneEventKind.Duplicate, key, null);

    public static LaneEventDisposition Late(LaneKey key) => new(LaneEventKind.Late, key, null);

    public static LaneEventDisposition TurnLevelTodo(string id) => new(LaneEventKind.TurnLevelTodo, null, id);

    public static LaneEventDisposition DuplicateTurnLevelTodo(string id) =>
        new(LaneEventKind.DuplicateTurnLevelTodo, null, id);

    public static LaneEventDisposition Ignored { get; } = new(LaneEventKind.Ignored, null, null);
}

/// <summary>
/// 一轮多答的运行投影：把 SSE 帧按 agent / run_id / tool_call_id 归到对应栏，
/// 并记录无 agent 的轮级待办（只处理一次）。纯内存模型：输入事件帧 + 调用方注入的时间，
/// 输出每栏状态与是否收束；不依赖 Store、网络或 UI。
/// </summary>
public sealed class MultiLaneRunTracker
{
    private const string DoneEvent = "done";
    private const string ErrorEvent = "error";
    private const string ApprovalRequestEvent = "approval_request";
    private const string QuestionRequestEvent = "question_request";
    private const string TurnErrorKey = "error";

    private readonly List<LaneStatus> _statuses = new();
    private readonly Dictionary<string, LaneKey> _runIds = new(StringComparer.Ordinal);
    private readonly Dictionary<string, LaneKey> _toolCalls = new(StringComparer.Ordinal);
    private readonly List<string> _turnTodos = new();
    private readonly Dictionary<string, string> _laneRunIds = new(StringComparer.Ordinal);
    private readonly HashSet<string> _handledTurnKeys = new(StringComparer.Ordinal);

    /// <param name="account">账号身份（隔离不同账号的同名后端）。</param>
    /// <param name="session">会话 id。</param>
    /// <param name="clientTurn">客户端轮次 id（隔离同会话的不同轮次）。</param>
    /// <param name="specs">本轮实际发出的参与规格；同 kind 只保留第一项。</param>
    public MultiLaneRunTracker(string account, string session, string clientTurn, IEnumerable<AgentSpec> specs)
    {
        Account = LaneText.Trim(account) ?? "";
        Session = LaneText.Trim(session) ?? "";
        ClientTurn = LaneText.Trim(clientTurn) ?? "";
        var seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (var spec in specs)
        {
            var kind = LaneText.Trim(spec.Kind);
            if (kind is null || !seen.Add(kind)) continue;
            _statuses.Add(new LaneStatus(
                new LaneKey(Account, Session, ClientTurn, kind),
                _statuses.Count,
                new LaneSource(kind, spec.Model, spec.ThinkingLevel)));
        }
    }

    public MultiLaneRunTracker(string account, string session, string clientTurn, MultiLanePlan plan)
        : this(account, session, clientTurn, plan.Specs)
    {
    }

    public string Account { get; }

    public string Session { get; }

    public string ClientTurn { get; }

    /// <summary>始终按选择顺序排列；事件到达顺序不改变栏序。</summary>
    public IReadOnlyList<LaneStatus> Statuses => _statuses;

    /// <summary>服务端 run_id → 所属栏。</summary>
    public IReadOnlyDictionary<string, LaneKey> RunIds => _runIds;

    /// <summary>工具调用 tool_call_id → 所属栏（工具帧缺 agent 时仍能归栏）。</summary>
    public IReadOnlyDictionary<string, LaneKey> ToolCalls => _toolCalls;

    /// <summary>无 agent 轮级待办的已受理键（<c>approval:…</c> / <c>question:…</c> / <c>error</c>），到达顺序。</summary>
    public IReadOnlyList<string> TurnTodos => _turnTodos;

    /// <summary>所有栏都收到本栏 <c>done</c> 才算收束；空计划不算收束。</summary>
    public bool IsSettled => _statuses.Count > 0 && _statuses.All(s => s.IsClosed);

    public IReadOnlyList<string> FailedKinds =>
        _statuses.Where(s => s.Phase == LanePhase.Failed).Select(s => s.Kind).ToList();

    public IReadOnlyList<string> CompletedKinds =>
        _statuses.Where(s => s.Phase == LanePhase.Completed).Select(s => s.Kind).ToList();

    public LaneStatus? StatusForKind(string? kind)
    {
        var key = LaneText.Trim(kind);
        return key is null ? null : _statuses.FirstOrDefault(s => s.Kind == key);
    }

    public LaneKey? LaneKeyForRunId(string? runId)
    {
        var key = LaneText.Trim(runId);
        return key is not null && _runIds.TryGetValue(key, out var lane) ? lane : null;
    }

    public LaneKey? LaneKeyForToolCallId(string? toolCallId)
    {
        var key = LaneText.Trim(toolCallId);
        return key is not null && _toolCalls.TryGetValue(key, out var lane) ? lane : null;
    }

    public string? RunIdForKind(string? kind)
    {
        var key = LaneText.Trim(kind);
        return key is not null && _laneRunIds.TryGetValue(key, out var runId) ? runId : null;
    }

    /// <summary>本栏已建立映射的 tool_call_id，按字典序排列（便于稳定比对）。</summary>
    public IReadOnlyList<string> ToolCallIdsForKind(string? kind)
    {
        var key = LaneText.Trim(kind);
        if (key is null) return Array.Empty<string>();
        return _toolCalls
            .Where(p => p.Value.AgentKind == key)
            .Select(p => p.Key)
            .OrderBy(id => id, StringComparer.Ordinal)
            .ToList();
    }

    /// <summary>
    /// 消费一帧 SSE：按 agent / run_id / tool_call_id 归栏并更新该栏状态。
    /// 时间由调用方注入（<paramref name="at"/>），本类型不读系统时钟。
    /// </summary>
    public LaneEventDisposition Consume(AgentStreamEvent evt, DateTime at)
    {
        var kind = LaneText.Trim(evt.Agent);
        var runId = LaneText.Trim(evt.RunId);
        var toolCallId = LaneText.Trim(evt.ToolCallId);

        if (kind is null) return ConsumeUnattributed(evt, runId, toolCallId, at);

        var index = _statuses.FindIndex(s => s.Kind == kind);
        if (index < 0) return LaneEventDisposition.Ignored;
        var key = _statuses[index].Key;

        // 已映射到别栏的 run_id / tool_call_id 不能串栏（重复帧、迟到帧、串轮帧）。
        if (toolCallId is not null
            && _toolCalls.TryGetValue(toolCallId, out var mappedTool)
            && mappedTool != key)
        {
            return LaneEventDisposition.Ignored;
        }
        if (runId is not null)
        {
            if (_runIds.TryGetValue(runId, out var mappedRun) && mappedRun != key)
            {
                return LaneEventDisposition.Ignored;
            }
            if (_laneRunIds.TryGetValue(kind, out var existingRun) && existingRun != runId)
            {
                return LaneEventDisposition.Ignored;
            }
        }
        if (_statuses[index].IsClosed)
        {
            return evt.EventType == DoneEvent ? LaneEventDisposition.Duplicate(key) : LaneEventDisposition.Late(key);
        }
        return Apply(evt, index, runId, toolCallId, at);
    }

    private LaneEventDisposition ConsumeUnattributed(
        AgentStreamEvent evt,
        string? runId,
        string? toolCallId,
        DateTime at)
    {
        // 工具帧可以缺 agent：凭之前 tool_call 建立的 tool_call_id 映射归栏。
        if (toolCallId is not null && _toolCalls.TryGetValue(toolCallId, out var key))
        {
            var index = _statuses.FindIndex(s => s.Key == key);
            if (index >= 0)
            {
                if (_statuses[index].IsClosed)
                {
                    return evt.EventType == DoneEvent
                        ? LaneEventDisposition.Duplicate(key)
                        : LaneEventDisposition.Late(key);
                }
                if (runId is not null)
                {
                    if (_runIds.TryGetValue(runId, out var mappedRun) && mappedRun != key)
                    {
                        return LaneEventDisposition.Ignored;
                    }
                    if (_laneRunIds.TryGetValue(key.AgentKind, out var existingRun) && existingRun != runId)
                    {
                        return LaneEventDisposition.Ignored;
                    }
                }
                return Apply(evt, index, runId, toolCallId, at);
            }
        }

        switch (evt.EventType)
        {
            case ApprovalRequestEvent:
            {
                var raw = LaneText.Trim(evt.ApprovalId);
                return raw is null ? LaneEventDisposition.Ignored : RegisterTurnLevel("approval:" + raw);
            }
            case QuestionRequestEvent:
            {
                var raw = LaneText.Trim(evt.QuestionId);
                return raw is null ? LaneEventDisposition.Ignored : RegisterTurnLevel("question:" + raw);
            }
            case ErrorEvent:
                return RegisterTurnError(evt, at);
            default:
                // 多栏缺 agent 的正文 / 终帧 / usage 不猜栏位，避免污染别的栏。
                return LaneEventDisposition.Ignored;
        }
    }

    private LaneEventDisposition Apply(
        AgentStreamEvent evt,
        int index,
        string? runId,
        string? toolCallId,
        DateTime at)
    {
        var status = _statuses[index];
        var key = status.Key;
        if (runId is not null)
        {
            _runIds[runId] = key;
            _laneRunIds[key.AgentKind] = runId;
            status.Source.RunId = runId;
        }
        if (toolCallId is not null) _toolCalls[toolCallId] = key;

        switch (evt.EventType)
        {
            case ErrorEvent:
                if (status.Failure is not null) return LaneEventDisposition.Duplicate(key);
                EnsureStarted(status, at);
                status.Failure = LaneText.Trim(evt.Message) ?? LaneText.Trim(evt.Code) ?? "请求失败";
                status.Phase = LanePhase.Failed;
                status.FinishedAt = at;
                status.DurationSeconds = ElapsedSeconds(status, at);
                return LaneEventDisposition.Accepted(key);

            case DoneEvent:
                if (status.IsClosed) return LaneEventDisposition.Duplicate(key);
                EnsureStarted(status, at);
                status.FinishedAt = at;
                status.DurationSeconds = ElapsedSeconds(status, at);
                status.IsClosed = true;
                var reason = LaneText.Trim(evt.FinishReason) ?? (status.Failure is null ? "ok" : "error");
                status.FinishReason = reason;
                if (status.Failure is not null)
                {
                    status.Phase = LanePhase.Failed;
                }
                else if (reason == "cancelled")
                {
                    status.Phase = LanePhase.Cancelled;
                }
                else if (reason == "ok" || reason == "degraded")
                {
                    status.Phase = LanePhase.Completed;
                    status.IsDegraded = reason == "degraded";
                    if (evt.MessageId is long messageId && messageId > 0) status.MessageId = messageId;
                }
                else
                {
                    // Windows AgentStreamEvent 尚无 reason 字段（后端降级 / 失败文案），
                    // 未知 finish reason 直接落到兜底文案。
                    status.Phase = LanePhase.Failed;
                    status.Failure = $"回答未完成（{reason}）";
                }
                return LaneEventDisposition.Accepted(key);

            default:
                EnsureStarted(status, at);
                if (status.Phase == LanePhase.Pending) status.Phase = LanePhase.Running;
                return LaneEventDisposition.Accepted(key);
        }
    }

    /// <summary>无 agent 的 turn 级 error 只受理一次；只影响尚未收尾的栏，已完成 / 已失败的答案不被吞。</summary>
    private LaneEventDisposition RegisterTurnError(AgentStreamEvent evt, DateTime at)
    {
        if (!_handledTurnKeys.Add(TurnErrorKey)) return LaneEventDisposition.DuplicateTurnLevelTodo(TurnErrorKey);
        _turnTodos.Add(TurnErrorKey);
        var reason = LaneText.Trim(evt.Message) ?? LaneText.Trim(evt.Code) ?? "请求失败";
        foreach (var status in _statuses)
        {
            if (status.IsClosed || status.Failure is not null) continue;
            EnsureStarted(status, at);
            status.Failure = reason;
            status.Phase = LanePhase.Failed;
            status.FinishedAt = at;
            status.DurationSeconds = ElapsedSeconds(status, at);
        }
        return LaneEventDisposition.TurnLevelTodo(TurnErrorKey);
    }

    private LaneEventDisposition RegisterTurnLevel(string id)
    {
        if (!_handledTurnKeys.Add(id)) return LaneEventDisposition.DuplicateTurnLevelTodo(id);
        _turnTodos.Add(id);
        return LaneEventDisposition.TurnLevelTodo(id);
    }

    private static void EnsureStarted(LaneStatus status, DateTime at)
    {
        status.StartedAt ??= at;
        if (status.Phase == LanePhase.Pending) status.Phase = LanePhase.Running;
    }

    private static double ElapsedSeconds(LaneStatus status, DateTime at) =>
        Math.Max(0, (at - (status.StartedAt ?? at)).TotalSeconds);
}
