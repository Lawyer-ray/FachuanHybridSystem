using System.Text.Json;
using System.Text.Json.Serialization;

namespace Fachuan.Core;

/// <summary>
/// Nudge 规则类别（后端 <c>NudgeOut.category</c>，移植自 macOS <c>NudgeCategory</c>）。
/// 未知类别按 wire 值原样保留：新规则上线时仍可墓碑 / 静音，不会与已知类别误合并。
/// </summary>
[JsonConverter(typeof(NudgeCategoryConverter))]
public sealed record NudgeCategory
{
    public NudgeCategory(string? rawValue) => RawValue = (rawValue ?? "").Trim();

    /// <summary>后端 wire 值（已去首尾空白）；未知类别保持原样。</summary>
    public string RawValue { get; }

    public static NudgeCategory FilingCorrection { get; } = new("filing_correction");
    public static NudgeCategory ReminderConflict { get; } = new("reminder_conflict");
    public static NudgeCategory ReminderDue { get; } = new("reminder_due");
    public static NudgeCategory RepeatedAction { get; } = new("repeated_action");

    /// <summary>后端 <c>nudge_rules.py</c> 当前启用的 4 个类别（设置页恢复静音按此顺序展示）。</summary>
    public static IReadOnlyList<NudgeCategory> Known { get; } = new[]
    {
        FilingCorrection, ReminderConflict, ReminderDue, RepeatedAction,
    };

    public bool IsKnown => Known.Contains(this);

    /// <summary>设置页 / 静音提示展示用中文名；未知类别退回原始 wire 值。</summary>
    public string Title => RawValue switch
    {
        "filing_correction" => "立案退回补正",
        "reminder_conflict" => "开庭时间撞期",
        "reminder_due" => "提醒临期或逾期",
        "repeated_action" => "重复机械操作",
        _ => RawValue.Length == 0 ? "其他提醒" : RawValue,
    };

    public override string ToString() => RawValue;
}

/// <summary>wire 编解码：类别始终是单个 JSON 字符串（未知值不丢弃）。</summary>
public sealed class NudgeCategoryConverter : JsonConverter<NudgeCategory>
{
    public override NudgeCategory Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        if (reader.TokenType != JsonTokenType.String)
        {
            throw new JsonException("NudgeOut.category 必须是字符串。");
        }
        return new NudgeCategory(reader.GetString());
    }

    public override void Write(Utf8JsonWriter writer, NudgeCategory value, JsonSerializerOptions options)
        => writer.WriteStringValue(value.RawValue);
}

/// <summary>
/// 严重度（后端 <c>NudgeOut.severity</c>：high / medium / low，移植自 macOS <c>NudgeSeverity</c>）。
/// 未知 / 空值收敛为 <see cref="Low"/>：克制表达，不把未知档位当成高优提醒。
/// </summary>
[JsonConverter(typeof(NudgeSeverityConverter))]
public sealed record NudgeSeverity
{
    public NudgeSeverity(string? wireValue)
    {
        RawValue = (wireValue ?? "").Trim().ToLowerInvariant() switch
        {
            "high" => "high",
            "medium" => "medium",
            _ => "low",
        };
    }

    public string RawValue { get; }

    public static NudgeSeverity High { get; } = new("high");
    public static NudgeSeverity Medium { get; } = new("medium");
    public static NudgeSeverity Low { get; } = new("low");

    public int Rank => RawValue switch
    {
        "high" => 3,
        "medium" => 2,
        _ => 1,
    };

    public string Title => RawValue switch
    {
        "high" => "高",
        "medium" => "中",
        _ => "低",
    };

    public override string ToString() => RawValue;
}

/// <summary>wire 编解码：严重度始终是单个 JSON 字符串，未知值收敛为 <c>low</c>。</summary>
public sealed class NudgeSeverityConverter : JsonConverter<NudgeSeverity>
{
    public override NudgeSeverity Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options)
    {
        if (reader.TokenType != JsonTokenType.String)
        {
            throw new JsonException("NudgeOut.severity 必须是字符串。");
        }
        return new NudgeSeverity(reader.GetString());
    }

    public override void Write(Utf8JsonWriter writer, NudgeSeverity value, JsonSerializerOptions options)
        => writer.WriteStringValue(value.RawValue);
}

/// <summary>
/// <c>GET /api/v1/insight/nudges</c> 的单条 Nudge（字段与后端 <c>NudgeOut</c> 一一对应，snake_case）。
/// 只读、纯规则零 LLM；<see cref="FachuanJson.Options"/> 没有 SnakeCase 命名策略，因此每个多词字段都显式标注。
/// </summary>
public sealed record ProactiveNudge
{
    [JsonPropertyName("nudge_dedupe_key")] public string NudgeDedupeKey { get; init; } = "";
    [JsonPropertyName("category")] public NudgeCategory Category { get; init; } = new("");
    [JsonPropertyName("severity")] public NudgeSeverity Severity { get; init; } = NudgeSeverity.Low;
    [JsonPropertyName("title")] public string Title { get; init; } = "";
    [JsonPropertyName("body")] public string Body { get; init; } = "";
    [JsonPropertyName("action_label")] public string ActionLabel { get; init; } = "";
    [JsonPropertyName("case_id")] public long? CaseId { get; init; }
    [JsonPropertyName("created_at")] public string CreatedAt { get; init; } = "";

    /// <summary>稳定标识：就是墓碑键。</summary>
    [JsonIgnore]
    public string Id => NudgeDedupeKey;
}

/// <summary>手动忽略一条 Nudge 的纯值结果。</summary>
public enum NudgeIgnoreOutcome
{
    /// <summary>新墓碑：本次忽略把 <c>nudge_dedupe_key</c> 写入永久墓碑；该类别连续忽略次数尚未触发静音。</summary>
    Tombstoned,

    /// <summary>本次忽略令该类别连续忽略达到 3 次，类别已自动降为静音归档。</summary>
    MutedCategory,

    /// <summary>幂等记录：该 key 已在墓碑中，或该类别已经静音；不改计数、不再提示。</summary>
    Recorded,
}

/// <summary>忽略结果的展示辅助（移植自 macOS <c>NudgeIgnoreOutcome.shouldShowMuteHint</c> / <c>muteHintText</c>）。</summary>
public static class NudgeIgnoreOutcomes
{
    /// <summary>是否应在气泡底部展示自动静音轻提示（仅触发静音的那一次为 true）。</summary>
    public static bool ShouldShowMuteHint(this NudgeIgnoreOutcome outcome)
        => outcome == NudgeIgnoreOutcome.MutedCategory;

    /// <summary>自动静音轻提示文案；未触发静音时为 <c>null</c>。</summary>
    public static string? MuteHintText(this NudgeIgnoreOutcome outcome)
        => outcome == NudgeIgnoreOutcome.MutedCategory ? NudgeCircuitBreaker.MuteHintText : null;
}

/// <summary>
/// 落盘的熔断器状态（移植自 macOS <c>NudgeCircuitBreaker.Codable</c>）。
/// 隐私锁是运行时态，<b>不</b>落盘：启动时由 Shell 按 App 同源状态重新注入。
/// 账号隔离不写进 JSON，而由调用方传入的 <see cref="NudgeCircuitBreaker.StorageKey"/> 命名空间化。
/// </summary>
public sealed record NudgeCircuitBreakerState
{
    [JsonPropertyName("tombstoned_keys")] public IReadOnlyList<string>? TombstonedKeys { get; init; }
    [JsonPropertyName("muted_categories")] public IReadOnlyList<string>? MutedCategories { get; init; }
    [JsonPropertyName("consecutive_ignore_counts")] public IReadOnlyDictionary<string, int>? ConsecutiveIgnoreCounts { get; init; }
}

/// <summary>
/// 客户端主动态势（Proactive Counsel Nudge）防骚扰熔断器（纯值，移植自 macOS <c>NudgeCircuitBreaker</c>）：
/// <list type="bullet">
/// <item>同一 <c>nudge_dedupe_key</c> 被忽略后永久墓碑，不再重弹；</item>
/// <item>同一 <c>category</c> 连续手动忽略达 <see cref="MuteThreshold"/> 次 → 自动静音该类别；</item>
/// <item><see cref="Accept"/> 重置该类别连续计数；<see cref="Restore"/> 解静音并清零计数（不复活已墓碑 key）；</item>
/// <item><see cref="IsPrivacyShielded"/> 为 true 时 <see cref="ShouldPresent"/> 恒为 false。</item>
/// </list>
/// 本类型不读写磁盘：状态编解码走 <see cref="ToJson"/>/<see cref="FromJson"/>，存储位置与账号隔离由
/// Shell 用 <see cref="StorageKey"/> 决定（对应 macOS <c>NudgeCircuitBreakerStore</c> 的 <c>UserDefaults</c>）。
/// </summary>
public sealed class NudgeCircuitBreaker
{
    /// <summary>连续忽略阈值（产品规格：3 次）。</summary>
    public const int MuteThreshold = 3;

    /// <summary>触发静音时气泡底部展示的统一文案。</summary>
    public const string MuteHintText = "已为您自动静音此类提醒（可在设置恢复）";

    /// <summary>持久化 key 前缀（对应 macOS <c>fachuan.nudgeBreaker.v1.&lt;account&gt;</c>）。</summary>
    public const string StorageKeyPrefix = "fachuan.nudgeBreaker";

    public const int SchemaVersion = 1;

    private readonly HashSet<string> tombstonedKeys = new(StringComparer.Ordinal);
    private readonly HashSet<string> mutedCategories = new(StringComparer.Ordinal);
    private readonly Dictionary<string, int> consecutiveIgnoreCounts = new(StringComparer.Ordinal);

    public NudgeCircuitBreaker() { }

    public NudgeCircuitBreaker(NudgeCircuitBreakerState? state) : this() => Load(state);

    /// <summary>隐私锁运行时态：不持久化，由 Shell 在隐私遮罩变化时注入。</summary>
    public bool IsPrivacyShielded { get; set; }

    /// <summary>已忽略的 <c>nudge_dedupe_key</c> 永久墓碑。</summary>
    public IReadOnlyCollection<string> TombstonedKeys => tombstonedKeys;

    /// <summary>已自动静音归档的规则类别 raw 值（设置页可恢复）。</summary>
    public IReadOnlyCollection<string> MutedCategories => mutedCategories;

    /// <summary>
    /// 账号隔离的存储 key（例：<c>fachuan.nudgeBreaker.v1.account-a</c>）。空账号收敛为 <c>anonymous</c>，
    /// 与 macOS <c>NudgeCircuitBreakerStore.storageKey</c> 同构。
    /// </summary>
    public static string StorageKey(string? accountKey)
    {
        var trimmed = (accountKey ?? "").Trim();
        var account = trimmed.Length == 0 ? "anonymous" : trimmed;
        return $"{StorageKeyPrefix}.v{SchemaVersion}.{account}";
    }

    /// <summary>该条 Nudge 是否应当展示：隐私锁 / 已墓碑 key / 已静音类别一律不展示。</summary>
    public bool ShouldPresent(ProactiveNudge nudge)
    {
        ArgumentNullException.ThrowIfNull(nudge);
        if (IsPrivacyShielded) return false;
        if (tombstonedKeys.Contains(nudge.NudgeDedupeKey)) return false;
        if (mutedCategories.Contains(nudge.Category.RawValue)) return false;
        return true;
    }

    /// <summary>某类别当前连续手动忽略次数（供设置页 / 单测观察）。</summary>
    public int ConsecutiveIgnores(NudgeCategory category)
    {
        ArgumentNullException.ThrowIfNull(category);
        return consecutiveIgnoreCounts.TryGetValue(category.RawValue, out var count) ? count : 0;
    }

    /// <summary>手动忽略：立永久墓碑并累计类别连续忽略；第 3 次连续忽略触发类别静音。</summary>
    public NudgeIgnoreOutcome Ignore(ProactiveNudge nudge)
    {
        ArgumentNullException.ThrowIfNull(nudge);
        if (tombstonedKeys.Contains(nudge.NudgeDedupeKey)) return NudgeIgnoreOutcome.Recorded;
        tombstonedKeys.Add(nudge.NudgeDedupeKey);
        if (mutedCategories.Contains(nudge.Category.RawValue)) return NudgeIgnoreOutcome.Recorded;
        var next = ConsecutiveIgnores(nudge.Category) + 1;
        if (next >= MuteThreshold)
        {
            mutedCategories.Add(nudge.Category.RawValue);
            consecutiveIgnoreCounts[nudge.Category.RawValue] = 0;
            return NudgeIgnoreOutcome.MutedCategory;
        }
        consecutiveIgnoreCounts[nudge.Category.RawValue] = next;
        return NudgeIgnoreOutcome.Tombstoned;
    }

    /// <summary>律师接受了该类别的提醒（或执行了有法律效果的动作）：清零该类别连续忽略计数。</summary>
    public void Accept(ProactiveNudge nudge)
    {
        ArgumentNullException.ThrowIfNull(nudge);
        consecutiveIgnoreCounts[nudge.Category.RawValue] = 0;
    }

    /// <summary>设置页恢复入口：解除类别静音并清零连续忽略计数；已墓碑的 dedupeKey 仍永久静默。</summary>
    public void Restore(NudgeCategory category)
    {
        ArgumentNullException.ThrowIfNull(category);
        mutedCategories.Remove(category.RawValue);
        consecutiveIgnoreCounts[category.RawValue] = 0;
    }

    /// <summary>导出可落盘状态（不含隐私锁运行时态）。</summary>
    public NudgeCircuitBreakerState ToState() => new()
    {
        TombstonedKeys = tombstonedKeys.OrderBy(k => k, StringComparer.Ordinal).ToList(),
        MutedCategories = mutedCategories.OrderBy(k => k, StringComparer.Ordinal).ToList(),
        ConsecutiveIgnoreCounts = consecutiveIgnoreCounts
            .OrderBy(kv => kv.Key, StringComparer.Ordinal)
            .ToDictionary(kv => kv.Key, kv => kv.Value, StringComparer.Ordinal),
    };

    /// <summary>载入状态（覆盖当前集合；隐私锁态不受影响）。空 / 空白键与负计数被丢弃，避免脏存档污染计数。</summary>
    public void Load(NudgeCircuitBreakerState? state)
    {
        tombstonedKeys.Clear();
        mutedCategories.Clear();
        consecutiveIgnoreCounts.Clear();
        if (state is null) return;
        if (state.TombstonedKeys is { } keys)
        {
            foreach (var key in keys)
            {
                if (!string.IsNullOrWhiteSpace(key)) tombstonedKeys.Add(key);
            }
        }
        if (state.MutedCategories is { } muted)
        {
            foreach (var category in muted)
            {
                if (!string.IsNullOrWhiteSpace(category)) mutedCategories.Add(category);
            }
        }
        if (state.ConsecutiveIgnoreCounts is { } counts)
        {
            foreach (var pair in counts)
            {
                if (string.IsNullOrWhiteSpace(pair.Key)) continue;
                consecutiveIgnoreCounts[pair.Key] = pair.Value < 0 ? 0 : pair.Value;
            }
        }
    }

    /// <summary>状态序列化（本地存档，snake_case 键）。只含墓碑键 / 静音类别 / 计数，绝不写 Nudge 正文。</summary>
    public string ToJson() => JsonSerializer.Serialize(ToState(), FachuanJson.Options);

    /// <summary>状态反序列化；空串或损坏 JSON 一律退回全新熔断器（与 macOS 解码失败同语义）。</summary>
    public static NudgeCircuitBreaker FromJson(string? json)
    {
        if (string.IsNullOrWhiteSpace(json)) return new NudgeCircuitBreaker();
        try
        {
            var state = JsonSerializer.Deserialize<NudgeCircuitBreakerState>(json, FachuanJson.Options);
            return new NudgeCircuitBreaker(state);
        }
        catch (JsonException)
        {
            return new NudgeCircuitBreaker();
        }
    }
}
