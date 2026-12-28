// `/` 命令菜单的纯函数：内置命令 + 技能清单、输入过滤与触发判定。
//
// 端口自 native/apple/FachuanKit/Sources/FachuanKit/SlashCommand.swift（对齐
// frontend/src/features/copilot/domain/slash.ts）。触发口径与 ConflictCheck 的 `/cc`
// 命令同一套：**单行**且以 `/` 开头——多行说明用户已经在写正文，不能再把 `/` 当菜单。

namespace Fachuan.Core;

/// <summary>`/` 菜单的一条：内置命令（<c>command</c>）或技能（<c>skill</c>）。</summary>
public sealed record SlashItem
{
    /// <summary><c>command</c> / <c>skill</c>。</summary>
    public string Kind { get; init; } = "";

    /// <summary>命令 id（<c>compact</c> / <c>manage-skills</c>）或技能名。</summary>
    public string Id { get; init; } = "";

    public string Label { get; init; } = "";

    /// <summary>技能标题；内置命令没有。</summary>
    public string? Title { get; init; }

    public string Description { get; init; } = "";

    /// <summary>技能来源徽标文案（系统 / 我的 / 团队 / 所内）。</summary>
    public string? Badge { get; init; }

    public bool Disabled { get; init; }

    /// <summary>禁用时给用户看的原因（可用时为空）。</summary>
    public string? DisabledHint { get; init; }
}

public static class SlashCommand
{
    /// <summary>内置「压缩上下文」命令的 id（<c>POST /agent/sessions/{id}/compact</c>）。</summary>
    public const string CompactId = "compact";

    /// <summary>内置「管理技能」命令的 id。</summary>
    public const string ManageSkillsId = "manage-skills";

    /// <summary>技能来源 → 徽标文案；未知来源不出徽标（不编造分类）。</summary>
    private static readonly IReadOnlyDictionary<string, string> SourceBadges = new Dictionary<string, string>(StringComparer.Ordinal)
    {
        ["builtin"] = "系统",
        ["user"] = "我的",
        ["team"] = "团队",
        ["law_firm"] = "所内",
    };

    /// <summary>
    /// 内置命令 + 「启用且生效」的技能，命令在前。被停用（<c>enabled=false</c>）或被更靠前
    /// 作用域遮蔽（<c>effective=false</c>）的技能不进菜单——列出来只会选到不生效的技能。
    /// <paramref name="compactionEnabled"/> 跟随后端 <c>manual_compaction</c> 能力位；
    /// 无会话时「压缩上下文」保留但禁用（提示「先开始对话」），不是隐藏。
    /// </summary>
    public static IReadOnlyList<SlashItem> Items(
        IReadOnlyList<SkillOut>? skills,
        bool hasSession,
        bool compactionEnabled = true)
    {
        var result = new List<SlashItem>();
        if (compactionEnabled)
        {
            result.Add(new SlashItem
            {
                Kind = "command",
                Id = CompactId,
                Label = "压缩上下文",
                Description = "总结当前会话历史，释放上下文空间（保留案号/期限等锚点）",
                Disabled = !hasSession,
                DisabledHint = hasSession ? null : "先开始对话",
            });
        }
        result.Add(new SlashItem
        {
            Kind = "command",
            Id = ManageSkillsId,
            Label = "管理技能",
            Description = "查看、新建、编辑与提审技能",
        });
        foreach (var skill in skills ?? Array.Empty<SkillOut>())
        {
            if (skill is null || !skill.Enabled || !skill.Effective) continue;
            result.Add(new SlashItem
            {
                Kind = "skill",
                Id = skill.Name,
                Label = skill.Name,
                Title = skill.Title,
                Description = skill.Description,
                Badge = SourceBadges.TryGetValue(skill.Source ?? "", out var badge) ? badge : null,
            });
        }
        return result;
    }

    /// <summary>
    /// 按 `/` 之后的文本过滤：<c>skill:xxx</c> 只筛技能（按名称/标题），其余按
    /// id / 标题 / 文案不区分大小写的子串；空查询原样返回。
    /// </summary>
    public static IReadOnlyList<SlashItem> Filter(IReadOnlyList<SlashItem>? items, string? query)
    {
        var source = items ?? Array.Empty<SlashItem>();
        var q = (query ?? "").Trim().ToLowerInvariant();
        if (q.StartsWith("skill:", StringComparison.Ordinal))
        {
            var rest = q["skill:".Length..].Trim();
            return source
                .Where(item => item.Kind == "skill" && (rest.Length == 0 || MatchesNameOrTitle(item, rest)))
                .ToList();
        }
        if (q.Length == 0) return source.ToList();
        return source
            .Where(item => MatchesNameOrTitle(item, q)
                || item.Label.ToLowerInvariant().Contains(q, StringComparison.Ordinal)
                || item.Description.ToLowerInvariant().Contains(q, StringComparison.Ordinal))
            .ToList();
    }

    /// <summary>
    /// 输入是否应触发菜单：单行且以 `/` 开头（与 <see cref="ConflictCheckCommandParser.Parse"/>
    /// 同一触发口径）；返回去掉首字符后的剩余文本。
    /// </summary>
    public static string? Query(string? text)
    {
        var source = text ?? "";
        if (!source.StartsWith('/') || source.Contains('\n')) return null;
        return source[1..];
    }

    private static bool MatchesNameOrTitle(SlashItem item, string q) =>
        item.Id.ToLowerInvariant().Contains(q, StringComparison.Ordinal)
        || (item.Title?.ToLowerInvariant().Contains(q, StringComparison.Ordinal) ?? false);
}
