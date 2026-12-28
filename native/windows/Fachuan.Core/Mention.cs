// `@` 引用 token 的识别、替换与出站引用块构造（纯函数）。
//
// 端口自 native/apple/FachuanKit/Sources/FachuanKit/Mention.swift（对齐
// frontend/src/features/copilot/domain/mention.ts）。所有偏移都是 UTF-16 code unit，
// 与 C# `string` 索引一一对应（Swift 侧用 NSString，口径相同）。
//
// 只放本机可算的部分：token 边界、插入替换、引用块文本。归属校验与发送拦截在
// OutgoingBuilder（引用块文本是唯一的出站点，解析端在 Transcript.SplitRefBlocks）。

using System.Text;

namespace Fachuan.Core;

/// <summary>`@` 菜单的一条候选（案件 / 合同 / 本案材料）。</summary>
public sealed record MentionCandidate
{
    /// <summary><c>case</c> / <c>contract</c> / <c>document</c> / <c>folder</c>。</summary>
    public string Kind { get; init; } = "";

    /// <summary>仅 <c>case</c> / <c>contract</c> 根对象有值。</summary>
    public long? RefId { get; init; }

    public string Label { get; init; } = "";
    public string? Sublabel { get; init; }

    /// <summary>材料在案件/合同文件夹里的路径；根对象是 <c>"."</c>（与 OutgoingBuilder 校验同口径）。</summary>
    public string? Subpath { get; init; }

    /// <summary><c>case</c> / <c>contract</c>：决定出站块里的 id 键名（<c>case_id</c> / <c>contract_id</c>）。</summary>
    public string OwnerKind { get; init; } = "";

    public long OwnerId { get; init; }
}

/// <summary>
/// 光标前识别出的触发 token。<see cref="Start"/>/<see cref="End"/> 是 UTF-16 offset，
/// <see cref="End"/> 恒等于光标位置。
/// </summary>
public sealed record MentionToken(string Trigger, string Query, int Start, int End);

public static class Mention
{
    /// <summary>
    /// 触发符之前允许的字符（`@`/`/` 只在词首开火）：空白、句读、括号、引号与 `/`。
    /// 反斜杠**不在**表内，所以 <c>\@</c> 这类转义写法不会开火；同理 <c>foo@bar</c> 的
    /// 邮箱中段也不开火（`foo` 的末字符不是边界）。
    /// </summary>
    private static readonly char[] BoundaryBefore =
    {
        ' ', '\t', '\n',
        '\uFF0C', // ，
        '\u3002', // 。
        '\u3001', // 、
        '\uFF1B', // ；
        '\uFF1A', // ：
        '\uFF08', // （
        '(',
        '"',
        '\'',
        '/',
    };

    /// <summary>
    /// 识别光标前的触发 token；遇空白放弃（查询里不能有空格），<c>//</c> 与 <c>:/</c>
    /// （URL 协议头）不算触发。
    /// </summary>
    public static MentionToken? DetectToken(string? text, int caretUtf16)
    {
        var source = text ?? "";
        if (caretUtf16 < 0 || caretUtf16 > source.Length) return null;
        for (var index = caretUtf16 - 1; index >= 0; index--)
        {
            var ch = source[index];
            if (ch is ' ' or '\t' or '\n') return null;
            if (ch is not ('@' or '/')) continue;
            var before = index == 0 ? (char?)null : source[index - 1];
            if (before is { } b && Array.IndexOf(BoundaryBefore, b) < 0) return null;
            if (ch == '/' && before is '/' or ':') return null;
            return new MentionToken(
                ch == '@' ? "@" : "/",
                source[(index + 1)..caretUtf16],
                index,
                caretUtf16);
        }
        return null;
    }

    /// <summary>把 token 替换成插入文本，并给出新光标位置（不合法区间原样返回文本）。</summary>
    public static (string Text, int CaretUtf16) Insert(string? text, MentionToken token, string insertText)
    {
        var source = text ?? "";
        var replacement = insertText ?? "";
        if (token.Start < 0 || token.Start > token.End || token.End > source.Length)
        {
            return (source, token.End);
        }
        var next = source[..token.Start] + replacement + source[token.End..];
        return (next, token.Start + replacement.Length);
    }

    /// <summary>
    /// 出站引用块的唯一构造点：与 <see cref="Transcript.SplitRefBlocks"/> 严格互逆。
    /// 名称里的换行与方括号压成空格、空白压成单空格；subpath 只清掉换行/方括号并把
    /// 双引号换成单引号（路径里的空格必须原样保留）。名称清理后为空时返回空串
    /// （OutgoingBuilder 据此判「引用缺少有效来源」）。
    /// </summary>
    public static string RefBlock(MentionCandidate? candidate, string? attachmentId = null)
    {
        if (candidate is null) return "";
        var name = CollapseName(candidate.Label);
        if (name.Length == 0) return "";
        var subpath = SanitizeSubpath(candidate.Subpath);
        var idKey = candidate.OwnerKind == "case" ? "case_id" : "contract_id";
        var head = string.IsNullOrEmpty(attachmentId) ? "" : $"attachment_id={attachmentId}, ";
        var unit = candidate.Kind is "case" or "contract" or "folder" ? "已引用目录" : "已引用文件";
        return $"[{unit}：{name} ({head}{idKey}={candidate.OwnerId}, subpath=\"{subpath}\")]";
    }

    /// <summary>`[\r\n\[\]]+` → 空格，再 `\s+` → 单空格，最后去首尾空白（两步等效为一次压行）。</summary>
    private static string CollapseName(string? raw)
    {
        var text = raw ?? "";
        var sb = new StringBuilder(text.Length);
        var inRun = false;
        foreach (var ch in text)
        {
            if (char.IsWhiteSpace(ch) || ch is '[' or ']')
            {
                if (!inRun)
                {
                    sb.Append(' ');
                    inRun = true;
                }
                continue;
            }
            sb.Append(ch);
            inRun = false;
        }
        return sb.ToString().Trim();
    }

    /// <summary>`[\r\n\[\]]+` → 空格，`"` → `'`；不做空白折叠也不去首尾（路径原样保留）。</summary>
    private static string SanitizeSubpath(string? raw)
    {
        var text = raw ?? "";
        var sb = new StringBuilder(text.Length);
        var inBreak = false;
        foreach (var ch in text)
        {
            if (ch is '\r' or '\n' or '[' or ']')
            {
                if (!inBreak)
                {
                    sb.Append(' ');
                    inBreak = true;
                }
                continue;
            }
            inBreak = false;
            sb.Append(ch == '"' ? '\'' : ch);
        }
        return sb.ToString();
    }
}
