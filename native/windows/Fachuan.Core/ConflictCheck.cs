using System.Text.Json.Serialization;

namespace Fachuan.Core;

// MARK: - 三色利冲结论

/// <summary>
/// 速问舱 <c>/cc 某甲公司</c> 的利冲红绿灯结论（纯值，不含网络与 UI），移植自 macOS
/// <c>ConflictCheckModels.swift</c>。后端 <c>/api/v1/contracts/conflicts/check</c> 是五档结论
/// （block / approve / review / none / unknown），客户端收口成三色，映射规则见
/// <see cref="ConflictCheckVerdicts.FromBackendVerdict"/>：block → 红灯；none → 绿灯；
/// review / approve / unknown / 降级 / 空 → 黄灯（<b>没查成绝不能亮绿灯</b>）。
/// </summary>
[JsonConverter(typeof(JsonStringEnumConverter))]
public enum ConflictCheckVerdict
{
    Green,
    Yellow,
    Red,
}

/// <summary>三色判定的文案与映射规则（C# 枚举不能挂实例成员，故集中在此静态类）。</summary>
public static class ConflictCheckVerdicts
{
    /// <summary>多主体合并时的严格度：<c>Red &gt; Yellow &gt; Green</c>。</summary>
    public static int SeverityRank(this ConflictCheckVerdict verdict) => verdict switch
    {
        ConflictCheckVerdict.Red => 2,
        ConflictCheckVerdict.Yellow => 1,
        _ => 0,
    };

    /// <summary>卡片主标题（三色各自一句人话）。</summary>
    public static string Title(this ConflictCheckVerdict verdict) => verdict switch
    {
        ConflictCheckVerdict.Green => "无记录",
        ConflictCheckVerdict.Yellow => "潜在关联需核查",
        _ => "直接利益冲突",
    };

    /// <summary>短档位文案（徽标 / 留痕摘要用）。</summary>
    public static string ShortLabel(this ConflictCheckVerdict verdict) => verdict switch
    {
        ConflictCheckVerdict.Green => "绿灯",
        ConflictCheckVerdict.Yellow => "黄灯",
        _ => "红灯",
    };

    /// <summary>后端 <c>advice</c> 为空时的兜底说明（后端有原文时优先展示后端原文）。</summary>
    public static string DefaultAdvice(this ConflictCheckVerdict verdict) => verdict switch
    {
        ConflictCheckVerdict.Green => "现存及历史委托人、对方当事人、关联方均未命中；正式结论仍以 OA 利冲审批为准。",
        ConflictCheckVerdict.Yellow => "命中历史已结案主体或存在同名 / 关联线索，请人工核对后再决定是否承接。",
        _ => "该公司正处本所代理案件的对方当事人席位或存在未结冲突面，未获利冲审批前不得签约。",
    };

    /// <summary>
    /// 后端五档（或本地编码后的三色值）→ 三色；<paramref name="degraded"/> 为真时一律黄灯。
    /// 未知 / 空值走默认分支返回黄灯，绝不亮绿灯。
    /// </summary>
    public static ConflictCheckVerdict FromBackendVerdict(string? raw, bool degraded = false)
    {
        if (degraded) return ConflictCheckVerdict.Yellow;
        switch ((raw ?? "").Trim().ToLowerInvariant())
        {
            case "block":
            case "red":
                return ConflictCheckVerdict.Red;
            case "none":
            case "green":
                return ConflictCheckVerdict.Green;
            // review / approve / unknown / yellow 以及任何无法识别的值。
            default:
                return ConflictCheckVerdict.Yellow;
        }
    }

    /// <summary>多个实体的结论合并：最严的一档决定红绿灯；空集合按绿灯。</summary>
    public static ConflictCheckVerdict Worst(IEnumerable<ConflictCheckVerdict>? verdicts)
    {
        var worst = ConflictCheckVerdict.Green;
        if (verdicts == null) return worst;
        foreach (var verdict in verdicts)
        {
            if (verdict.SeverityRank() > worst.SeverityRank()) worst = verdict;
        }
        return worst;
    }
}

// MARK: - `/cc` 斜杠命令解析

/// <summary>`/cc 某甲公司` 解析出的待查主体清单（已去空、去重、保序）。</summary>
public sealed record ConflictCheckSlashCommand(IReadOnlyList<string> Entities)
{
    public string PrimaryEntity => Entities.Count == 0 ? "" : Entities[0];
}

/// <summary>解析结论档位：调用方据此决定「不是命令 → 照常走 LLM」「缺实体 / 超长 → 原地提示不发起检索」。</summary>
public enum ConflictCheckCommandStatus
{
    NotCommand,
    MissingEntity,
    TooManyEntities,
    EntityTooLong,
    Command,
}

/// <summary>`/cc` 解析结果：<see cref="Command"/> 仅在 <see cref="Status"/> 为 Command 时非空。</summary>
public sealed record ConflictCheckCommandOutcome(ConflictCheckCommandStatus Status, ConflictCheckSlashCommand? Command)
{
    public bool IsCommand => Status == ConflictCheckCommandStatus.Command;

    /// <summary>解析出的主体清单；非 Command 结论返回空表。</summary>
    public IReadOnlyList<string> Entities => Command?.Entities ?? Array.Empty<string>();
}

/// <summary>
/// `/cc 实体名` 解析器（纯函数；与 SlashCommand 同一触发口径：单行、以 `/` 开头）。
/// </summary>
public static class ConflictCheckCommandParser
{
    public const string Prefix = "/cc";
    /// <summary>单个主体名上限（超过视为误粘了整段案情）。</summary>
    public const int MaxEntityLength = 60;
    /// <summary>单次速问最多查几个主体（后端上限 20；速问舱一次 1–5 个足够）。</summary>
    public const int MaxEntityCount = 5;

    /// <summary>
    /// 解析输入文本。只有 `/cc` 后接空白或结尾才算命令（`/compact`、`/ccc`、`/cc某公司` 均不是），
    /// 且整段必须是单行（换行后是正文，不能把整段话当实体）。
    /// </summary>
    public static ConflictCheckCommandOutcome Parse(string? text)
    {
        var trimmed = (text ?? "").Trim();
        if (!trimmed.StartsWith(Prefix, StringComparison.Ordinal)) return Rejected(ConflictCheckCommandStatus.NotCommand);

        var remainder = trimmed[Prefix.Length..];
        if (remainder.Length > 0 && !IsSeparator(remainder[0])) return Rejected(ConflictCheckCommandStatus.NotCommand);
        if (remainder.IndexOf('\n') >= 0 || remainder.IndexOf('\r') >= 0) return Rejected(ConflictCheckCommandStatus.NotCommand);

        var entities = EntityCandidates(remainder);
        if (entities.Count == 0) return Rejected(ConflictCheckCommandStatus.MissingEntity);
        if (entities.Count > MaxEntityCount) return Rejected(ConflictCheckCommandStatus.TooManyEntities);
        foreach (var entity in entities)
        {
            if (entity.Length > MaxEntityLength) return Rejected(ConflictCheckCommandStatus.EntityTooLong);
        }
        return new ConflictCheckCommandOutcome(
            ConflictCheckCommandStatus.Command,
            new ConflictCheckSlashCommand(entities));
    }

    /// <summary>
    /// 把实体串按空白与并列标点（顿号 / 中英文逗号 / 中英文分号）拆成候选，去空、去重保序。
    /// </summary>
    public static IReadOnlyList<string> EntityCandidates(string? raw)
    {
        var text = raw ?? "";
        var seen = new HashSet<string>(StringComparer.Ordinal);
        var result = new List<string>();
        var start = 0;
        for (var i = 0; i <= text.Length; i++)
        {
            if (i < text.Length && !IsEntityBoundary(text[i])) continue;
            var entity = text[start..i].Trim();
            if (entity.Length > 0 && seen.Add(entity)) result.Add(entity);
            start = i + 1;
        }
        return result;
    }

    private static ConflictCheckCommandOutcome Rejected(ConflictCheckCommandStatus status) => new(status, null);

    /// <summary>候选实体的分界字符：任意空白 + 顿号 / 中英文逗号 / 中英文分号。</summary>
    private static bool IsEntityBoundary(char c) =>
        char.IsWhiteSpace(c) || c is '、' or ',' or '，' or ';' or '；';

    /// <summary>`/cc` 之后允许的首字符：半角空格 / 制表符 / 全角空格（`/compact` 不认）。</summary>
    private static bool IsSeparator(char c) => c == ' ' || c == '\t' || c == '\u3000';
}

// MARK: - 利冲命中与结果

/// <summary>一条命中的 OA 案件（对应后端 `hits[]`；snake_case 线缆字段）。</summary>
public sealed class ConflictCheckHit
{
    [JsonPropertyName("project_name")] public string ProjectName { get; set; } = "";
    [JsonPropertyName("project_no")] public string ProjectNo { get; set; } = "";
    [JsonPropertyName("customer_name")] public string CustomerName { get; set; } = "";
    [JsonPropertyName("status")] public string Status { get; set; } = "";
    [JsonPropertyName("status_open")] public bool StatusOpen { get; set; }
    [JsonPropertyName("manager_name")] public string ManagerName { get; set; } = "";
    [JsonPropertyName("relation")] public string Relation { get; set; } = "";
    [JsonPropertyName("apptype")] public string AppType { get; set; } = "";
    [JsonPropertyName("card_no")] public string CardNo { get; set; } = "";
    /// <summary>判定结论：`本所客户` / `案中他方`。</summary>
    [JsonPropertyName("role")] public string Role { get; set; } = "";
    /// <summary>判决依据原文（OA 的身份类型标注，如 `对方当事人`）。</summary>
    [JsonPropertyName("party_type")] public string PartyType { get; set; } = "";
    [JsonPropertyName("manager_is_me")] public bool ManagerIsMe { get; set; }

    /// <summary>列表行去重键（同案同状态同席位视为同一条命中）。</summary>
    [JsonIgnore]
    public string Id => $"{ProjectNo}|{ProjectName}|{Status}|{Role}";
}

/// <summary>
/// 一次 `/cc` 利冲初筛结论，可由后端 `/api/v1/contracts/conflicts/check` 响应直接解码。
/// 线缆上的 `verdict` 是后端五档原文（存进 <see cref="BackendVerdict"/>），三色结论由
/// <see cref="Verdict"/> 现算，因此解码路径不可能绕过「未知 / 降级 → 黄灯」的收口。
/// </summary>
public sealed class ConflictCheckResult
{
    /// <summary>被查主体（本地字段；纯线缆解码时缺省空串，由调用方回填）。</summary>
    [JsonPropertyName("entity")] public string Entity { get; set; } = "";
    /// <summary>后端原始五档值（block / approve / review / none / unknown），留痕与排查用。</summary>
    [JsonPropertyName("verdict")] public string BackendVerdict { get; set; } = "";
    [JsonPropertyName("advice")] public string Advice { get; set; } = "";
    [JsonPropertyName("hits")] public List<ConflictCheckHit> Hits { get; set; } = new();
    /// <summary>后端总数；缺省（或 null）时回落 <see cref="Hits"/>.Count，见 <see cref="TotalCount"/>。</summary>
    [JsonPropertyName("total")] public int? Total { get; set; }
    [JsonPropertyName("degraded_reason")] public string? DegradedReason { get; set; }
    [JsonPropertyName("checked_at")] public DateTimeOffset? CheckedAt { get; set; }

    /// <summary>展示用命中总数：后端没给 total 时用 <see cref="Hits"/>.Count。</summary>
    [JsonIgnore]
    public int TotalCount => Total ?? Hits.Count;

    /// <summary>是否属于「没查成 / 降级」：此时绝不能当作「无冲突」。</summary>
    [JsonIgnore]
    public bool IsDegraded
    {
        get
        {
            var raw = (BackendVerdict ?? "").Trim().ToLowerInvariant();
            return raw.Length == 0 || raw == "unknown" || !string.IsNullOrEmpty(DegradedReason);
        }
    }

    /// <summary>三色结论（由后端五档映射得到，见 <see cref="ConflictCheckVerdicts.FromBackendVerdict"/>）。</summary>
    [JsonIgnore]
    public ConflictCheckVerdict Verdict => ConflictCheckVerdicts.FromBackendVerdict(BackendVerdict, IsDegraded);

    /// <summary>展示用建议：后端原文优先，空时回退到三色兜底句。</summary>
    [JsonIgnore]
    public string DisplayAdvice
    {
        get
        {
            var trimmed = (Advice ?? "").Trim();
            return trimmed.Length == 0 ? Verdict.DefaultAdvice() : trimmed;
        }
    }

    /// <summary>从后端五档结论装配三色结果（`degraded_reason` 非空 / `unknown` / 空串 → 黄灯）。</summary>
    public static ConflictCheckResult FromBackend(
        string entity,
        string? backendVerdict,
        string? advice = null,
        IEnumerable<ConflictCheckHit>? hits = null,
        int? total = null,
        string? degradedReason = null,
        DateTimeOffset? checkedAt = null) => new()
        {
            Entity = entity ?? "",
            BackendVerdict = (backendVerdict ?? "").Trim().ToLowerInvariant(),
            Advice = advice ?? "",
            Hits = hits == null ? new List<ConflictCheckHit>() : new List<ConflictCheckHit>(hits),
            Total = total,
            DegradedReason = degradedReason,
            CheckedAt = checkedAt,
        };

    /// <summary>生成《利冲初筛核查留痕记录》：只带结论与命中条数，不带命中明细。</summary>
    public ConflictCheckRecord MakeRecord(string operatorName = "", string note = "", DateTimeOffset? savedAt = null) => new()
    {
        Entity = Entity ?? "",
        Verdict = Verdict,
        BackendVerdict = BackendVerdict ?? "",
        Advice = DisplayAdvice,
        HitCount = Hits.Count,
        IsDegraded = IsDegraded,
        CheckedAt = CheckedAt ?? DateTimeOffset.UtcNow,
        SavedAt = savedAt ?? DateTimeOffset.UtcNow,
        OperatorName = operatorName ?? "",
        Note = note ?? "",
    };
}

// MARK: - 留痕记录

/// <summary>《利冲初筛核查留痕记录》载体：一键保存本次 `/cc` 结论，供台账、导出与合规留痕。</summary>
public sealed class ConflictCheckRecord
{
    [JsonPropertyName("id")] public string Id { get; set; } = Guid.NewGuid().ToString();
    [JsonPropertyName("entity")] public string Entity { get; set; } = "";
    [JsonPropertyName("verdict")] public ConflictCheckVerdict Verdict { get; set; }
    [JsonPropertyName("backend_verdict")] public string BackendVerdict { get; set; } = "";
    [JsonPropertyName("advice")] public string Advice { get; set; } = "";
    [JsonPropertyName("hit_count")] public int HitCount { get; set; }
    [JsonPropertyName("is_degraded")] public bool IsDegraded { get; set; }
    [JsonPropertyName("checked_at")] public DateTimeOffset CheckedAt { get; set; }
    [JsonPropertyName("saved_at")] public DateTimeOffset SavedAt { get; set; }
    [JsonPropertyName("operator_name")] public string OperatorName { get; set; } = "";
    [JsonPropertyName("note")] public string Note { get; set; } = "";

    /// <summary>一行留痕摘要（列表 / 导出首行用）；不含案件名等命中明细。</summary>
    [JsonIgnore]
    public string SummaryLine
    {
        get
        {
            var degrade = IsDegraded ? "（含降级，请人工核查）" : "";
            return $"{Entity} · {Verdict.ShortLabel()} {Verdict.Title()}{degrade} · 命中 {HitCount} 条";
        }
    }
}
