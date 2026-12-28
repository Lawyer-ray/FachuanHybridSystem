using System.Text;

namespace Fachuan.Core;

/// <summary>
/// 标准中国法律文书引注与摘录格式器（移植自 <c>FachuanKit/LegalCitationFormatter.swift</c>，MAC-01）：
/// 供 <c>[Kn]</c> 引用胶囊、PDF 选区右键与来源弹层共用，只做纯字符串格式化。
///
/// 引注口径：<c>见证据3《购销合同》第4页第12.2条</c>
/// - 物理页锚（&gt; 0）优先于引用自身页码；
/// - 无页锚时：条款优先；仅 statute / judgment 的引用页码是打印页（第 N 页），其余 kind 的页码是
///   解析分段（第 N 段，与 macOS <c>EvidenceModel.locationKind</c> 同口径）；
/// - 无任何可信定位时降级为只列证据编号与名称，不伪造页码。
///
/// 与 <see cref="CitationView.LocationNote"/> 的已知口径差异（既有胶囊行助手不在此改动，以免破坏现有断言）：
/// 引注用 macOS 的紧凑写法「第4页」「第12.2条」，胶囊行用带空格的「第 4 页」「第 4 段（按解析分段）」。
///
/// 截断按 Unicode scalar 计数（绝不会劈开代理对）；macOS 的 <c>String.count</c> 按 grapheme 计数，
/// 两者只在组合序列上存在差异，emoji / 代理对结论一致。
/// </summary>
public static class LegalCitation
{
    /// <summary>摘录正文最大长度（超出以省略号截断）。</summary>
    public const int MaxExcerptLength = 120;

    /// <summary>引用名称 / 文件名最大长度（超出以省略号截断）。</summary>
    public const int MaxNameLength = 80;

    /// <summary>条款号最大长度（超出以省略号截断）。</summary>
    public const int MaxClauseLength = 24;

    // MARK: - 引注

    /// <summary>
    /// 格式化一条引注。<paramref name="physicalPageAnchor"/> 是可核验的物理页锚（0/负数视为无锚点）；
    /// Windows 暂无 <c>EvidencePageAnchor</c> 模型，只保留其「物理页」语义，日后接入锚点类型时再加转换重载。
    /// </summary>
    public static string Format(Citation citation, int? physicalPageAnchor = null)
    {
        ArgumentNullException.ThrowIfNull(citation);
        return Format(
            citation.CiteNo,
            citation.Kind,
            citation.Name,
            citation.Page,
            citation.Clause,
            conflict: false,
            physicalPageAnchor: physicalPageAnchor);
    }

    /// <summary>
    /// 可扩展重载：镜像 macOS <c>format(evidence:pageAnchor:)</c> 的全字段入口
    /// （证据模型在 Windows 侧尚不存在，因此这里不引入假类型，只暴露同样的字段与 <c>conflict</c> 语义）。
    /// </summary>
    public static string Format(
        int citeNo,
        string? kind,
        string? name,
        int? page,
        string? clause,
        bool conflict,
        int? physicalPageAnchor = null)
    {
        var number = Math.Max(citeNo, 0);
        if (conflict) return number > 0 ? $"证据{number}（来源编号冲突）" : "证据（来源编号冲突）";
        var prefix = number > 0 ? $"见证据{number}" : "见证据";
        var titled = SanitizedInline(name, MaxNameLength) is { } cleanName ? $"《{cleanName}》" : "";
        return prefix + titled + LocationText(kind, page, clause, physicalPageAnchor);
    }

    private static string LocationText(string? kind, int? page, string? clause, int? physicalPageAnchor)
    {
        int? anchorPage = physicalPageAnchor is > 0 ? physicalPageAnchor : null;
        int? citationPage = page is > 0 ? page : null;
        var clausePart = SanitizedInline(clause, MaxClauseLength) is { } cleaned ? ClauseText(cleaned) : null;
        if (anchorPage is { } ap) return $"第{ap}页" + (clausePart ?? "");
        if (clausePart is not null) return clausePart;
        if (citationPage is not { } cp) return "";
        return IsPrintedPageKind(kind) ? $"第{cp}页" : $"第{cp}段";
    }

    private static bool IsPrintedPageKind(string? kind)
    {
        var normalized = (kind ?? "").Trim().ToLowerInvariant();
        return normalized is "statute" or "judgment";
    }

    private static string ClauseText(string cleaned)
    {
        if (cleaned.StartsWith('第')) return cleaned;
        if (cleaned.EndsWith('条')) return "第" + cleaned;
        return $"第{cleaned}条";
    }

    // MARK: - 摘录

    /// <summary>
    /// PDF 选区「复制标准法律摘录（含文件名与第 N 页）」；空选区返回 null，
    /// 负页 / 零页按无页码降级。
    /// </summary>
    public static string? FormatPdfSelection(string? text, string? fileName = null, int? pageNumber = null)
    {
        if (SanitizedInline(text, MaxExcerptLength) is not { } excerpt) return null;
        var cleanName = SanitizedInline(fileName, MaxNameLength);
        int? cleanPage = pageNumber is > 0 ? pageNumber : null;
        var parts = new List<string>(2);
        if (cleanName is not null) parts.Add($"《{cleanName}》");
        if (cleanPage is not null) parts.Add($"第{cleanPage}页");
        return parts.Count == 0 ? excerpt : string.Concat(parts) + "：" + excerpt;
    }

    /// <summary>
    /// 单行化清洗 + 控制字符过滤 + 超长截断（含省略号，总长不超过 <paramref name="maxLength"/> 个
    /// Unicode scalar）。空白折叠覆盖全角空格 U+3000 / NBSP 等 Unicode 空白；全是空白或控制字符时返回 null。
    /// </summary>
    public static string? SanitizedInline(string? raw, int maxLength = MaxExcerptLength)
    {
        if (string.IsNullOrEmpty(raw)) return null;
        var collapsed = CollapseWhitespace(raw!);
        var sb = new StringBuilder(collapsed.Length);
        foreach (var ch in collapsed)
        {
            if (!char.IsControl(ch)) sb.Append(ch);
        }
        if (sb.Length == 0) return null;
        var cleaned = sb.ToString();
        var limit = Math.Max(maxLength, 1);
        var total = ScalarCount(cleaned);
        if (total <= limit) return cleaned;
        if (limit == 1) return "…";
        return PrefixScalars(cleaned, limit - 1) + "…";
    }

    /// <summary>等价于 macOS 的 <c>components(separatedBy: .whitespacesAndNewlines)</c> 折叠：去首尾空白、内部压成单空格。</summary>
    private static string CollapseWhitespace(string raw)
    {
        var sb = new StringBuilder(raw.Length);
        var pendingSeparator = false;
        foreach (var ch in raw)
        {
            if (char.IsWhiteSpace(ch))
            {
                pendingSeparator = sb.Length > 0;
                continue;
            }
            if (pendingSeparator)
            {
                sb.Append(' ');
                pendingSeparator = false;
            }
            sb.Append(ch);
        }
        return sb.ToString();
    }

    /// <summary>Unicode scalar 计数（代理对算 1）。</summary>
    private static int ScalarCount(string text)
    {
        var count = 0;
        for (var i = 0; i < text.Length; i += char.IsSurrogatePair(text, i) ? 2 : 1) count++;
        return count;
    }

    /// <summary>取前 <paramref name="maxScalars"/> 个 Unicode scalar，绝不劈开代理对。</summary>
    private static string PrefixScalars(string text, int maxScalars)
    {
        var count = 0;
        var i = 0;
        while (i < text.Length && count < maxScalars)
        {
            i += char.IsSurrogatePair(text, i) ? 2 : 1;
            count++;
        }
        return text[..i];
    }
}
