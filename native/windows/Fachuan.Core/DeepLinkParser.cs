using System.Globalization;
using System.Text;

namespace Fachuan.Core;

/// <summary>深链目的地类别（对应 macOS <c>FachuanDeepLink.Destination</c>）。</summary>
public enum DeepLinkKind
{
    TaskCenter,
    Session,
    CaseDetail,
    ContractDetail,
    Web,
    WechatIntake,
    NewChat,

    /// <summary>仅 <c>fachuan://new-chat?q=...</c> 产出：非空纯文本预填草稿，由 Shell 写入输入框，绝不自动发送。</summary>
    NewChatPrefill,
}

/// <summary>深链被拒绝的原因（结构化枚举；结果从不回显原始 url 片段）。</summary>
public enum DeepLinkRejection
{
    None,
    Empty,
    ControlCharacter,
    WrongScheme,
    FragmentNotAllowed,
    InvalidHost,
    PathTooLong,
    EncodedSeparator,
    InvalidPercentEncoding,
    UnknownHost,
    TooManyComponents,
    InvalidSegment,
    UnexpectedPath,
    InvalidSessionId,
    InvalidNumericId,
    UnknownWebRoot,
    QueryNotAllowed,
    QueryTooLong,
    PrefillTooLong,
}

/// <summary>解析成功后的导航目的地：只描述目的地，不携带任何「动作」参数。</summary>
public sealed record DeepLinkTarget
{
    public required DeepLinkKind Kind { get; init; }

    /// <summary>仅 <see cref="DeepLinkKind.Session"/> 有值（已按 <see cref="LaunchArguments.IsValidSessionId"/> 校验）。</summary>
    public string? SessionId { get; init; }

    /// <summary>仅 <see cref="DeepLinkKind.CaseDetail"/> / <see cref="DeepLinkKind.ContractDetail"/> 有值（恒 &gt; 0）。</summary>
    public long RefId { get; init; }

    /// <summary>仅 <see cref="DeepLinkKind.Web"/> 有值：以 <c>/</c> 开头的站内路径，首段已过白名单。</summary>
    public string? WebPath { get; init; }

    /// <summary>仅 <see cref="DeepLinkKind.NewChatPrefill"/> 有值：非空预填草稿文本。</summary>
    public string? Prefill { get; init; }
}

/// <summary>解析结果：成功必有 <see cref="Target"/>，失败必有 <see cref="Rejection"/>（枚举，不含原文）。</summary>
public readonly record struct DeepLinkParseResult(DeepLinkTarget? Target, DeepLinkRejection Rejection)
{
    public bool IsAccepted => Target is not null;

    public static DeepLinkParseResult Accepted(DeepLinkTarget target) => new(target, DeepLinkRejection.None);

    public static DeepLinkParseResult Rejected(DeepLinkRejection reason) => new(null, reason);
}

/// <summary>
/// <c>fachuan://</c> 深链解析器（移植自 macOS <c>FachuanDeepLink</c>，HKCU 协议注册后的外部攻击面）。
/// 解析前先在<b>原始编码路径</b>上拒绝百分号编码的路径分隔符 / 点段（<c>%2f</c>/<c>%5c</c>/<c>%2e</c>），
/// 再按解码后的单段做白名单校验，避免解码后绕过段校验；URL 手写逐字符解析，不依赖 <see cref="Uri"/> 的归一化。
/// 与 macOS 的两处有意对齐/收紧：
/// <list type="bullet">
/// <item><c>session</c> 段必须是严格 UUID（<see cref="LaunchArguments.IsValidSessionId"/>）——该 id 会被拼进
/// <c>agent/sessions/{id}/...</c> 接口路径，宽松 id 会打开路径穿越面；</item>
/// <item>Windows 无 App Group 交接目录，故不移植 macOS 的 <c>share-intake</c> 目的地（该 host 一律
/// <see cref="DeepLinkRejection.UnknownHost"/>）。</item>
/// </list>
/// </summary>
public static class DeepLinkParser
{
    public const string Scheme = "fachuan";

    /// <summary>原始（编码态）路径长度上限。</summary>
    public const int MaxPathLength = 256;

    /// <summary>路径段数量上限。</summary>
    public const int MaxComponents = 8;

    /// <summary>单段解码后长度上限。</summary>
    public const int MaxSegmentLength = 128;

    /// <summary><c>new-chat?q=</c> 预填上限（UTF-16 码元，仿 Claude 14,000 字符上限）；超长整条深链拒绝，不静默截断。</summary>
    public const int MaxPrefillLength = 14000;

    /// <summary>
    /// 编码态 query 原始长度硬上限（每个 UTF-16 码元最多 9 个字符的 <c>%XX</c> 编码 + <c>q=</c> 余量），
    /// 在解码前挡住超长输入。
    /// </summary>
    public const int MaxEncodedQueryLength = MaxPrefillLength * 9 + 64;

    private const string Prefix = "fachuan://";
    private const string NewChatHost = "new-chat";

    /// <summary>严格 UTF-8 解码器：非法字节序列直接失败，不产生替换字符。</summary>
    private static readonly UTF8Encoding StrictUtf8 = new(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true);

    /// <summary>与前端 <c>ROUTES</c> 首段对齐的站内路由白名单（大小写敏感）。</summary>
    public static IReadOnlyList<string> AllowedWebRoots { get; } = new[]
    {
        "cases", "projects", "clients", "settings", "bot",
        "material-prep", "inbox", "assistant", "demo",
    };

    /// <summary>解析深链；失败返回结构化拒绝原因，永不抛出。</summary>
    public static DeepLinkParseResult Parse(string? raw)
    {
        var text = (raw ?? "").Trim();
        if (text.Length == 0) return DeepLinkParseResult.Rejected(DeepLinkRejection.Empty);
        foreach (var ch in text)
        {
            if (char.IsControl(ch)) return DeepLinkParseResult.Rejected(DeepLinkRejection.ControlCharacter);
        }
        if (!text.StartsWith(Prefix, StringComparison.OrdinalIgnoreCase))
        {
            return DeepLinkParseResult.Rejected(DeepLinkRejection.WrongScheme);
        }

        var rest = text[Prefix.Length..];
        if (rest.IndexOf('#') >= 0) return DeepLinkParseResult.Rejected(DeepLinkRejection.FragmentNotAllowed);

        var questionMark = rest.IndexOf('?');
        var beforeQuery = questionMark < 0 ? rest : rest[..questionMark];
        var rawQuery = questionMark < 0 ? "" : rest[(questionMark + 1)..];

        var slash = beforeQuery.IndexOf('/');
        var host = (slash < 0 ? beforeQuery : beforeQuery[..slash]).ToLowerInvariant();
        var rawPath = slash < 0 ? "" : beforeQuery[slash..];

        if (!IsValidHost(host)) return DeepLinkParseResult.Rejected(DeepLinkRejection.InvalidHost);

        if (rawPath.Length > MaxPathLength) return DeepLinkParseResult.Rejected(DeepLinkRejection.PathTooLong);
        var loweredPath = rawPath.ToLowerInvariant();
        if (loweredPath.Contains("%2f", StringComparison.Ordinal)
            || loweredPath.Contains("%5c", StringComparison.Ordinal)
            || loweredPath.Contains("%2e", StringComparison.Ordinal))
        {
            return DeepLinkParseResult.Rejected(DeepLinkRejection.EncodedSeparator);
        }

        // 仅 new-chat 放行唯一参数 q；其它 host 的任何 query 一律拒绝（保持既有安全边界）。
        string? prefill = null;
        if (rawQuery.Length > 0)
        {
            if (host != NewChatHost) return DeepLinkParseResult.Rejected(DeepLinkRejection.QueryNotAllowed);
            if (rawQuery.Length > MaxEncodedQueryLength) return DeepLinkParseResult.Rejected(DeepLinkRejection.QueryTooLong);
            if (rawQuery.IndexOf('&') >= 0 || rawQuery.IndexOf(';') >= 0)
            {
                return DeepLinkParseResult.Rejected(DeepLinkRejection.QueryNotAllowed);
            }
            // `?q`（缺等号）与非 q 参数名一律拒绝。
            if (!rawQuery.StartsWith("q=", StringComparison.Ordinal))
            {
                return DeepLinkParseResult.Rejected(DeepLinkRejection.QueryNotAllowed);
            }
            if (!TryPercentDecode(rawQuery[2..], out var decoded))
            {
                return DeepLinkParseResult.Rejected(DeepLinkRejection.InvalidPercentEncoding);
            }
            if (decoded.Length > MaxPrefillLength) return DeepLinkParseResult.Rejected(DeepLinkRejection.PrefillTooLong);
            // `?q=` 空串等同普通 new-chat。
            prefill = decoded.Length == 0 ? null : decoded;
        }

        var rawSegments = rawPath.Split('/', StringSplitOptions.RemoveEmptyEntries);
        if (rawSegments.Length > MaxComponents) return DeepLinkParseResult.Rejected(DeepLinkRejection.TooManyComponents);
        var segments = new List<string>(rawSegments.Length);
        foreach (var rawSegment in rawSegments)
        {
            if (!TryPercentDecode(rawSegment, out var decodedSegment))
            {
                return DeepLinkParseResult.Rejected(DeepLinkRejection.InvalidPercentEncoding);
            }
            if (!IsValidSegment(decodedSegment)) return DeepLinkParseResult.Rejected(DeepLinkRejection.InvalidSegment);
            segments.Add(decodedSegment);
        }

        switch (host)
        {
            case "task-center":
            case "tasks":
                if (segments.Count != 0) return DeepLinkParseResult.Rejected(DeepLinkRejection.UnexpectedPath);
                return DeepLinkParseResult.Accepted(new DeepLinkTarget { Kind = DeepLinkKind.TaskCenter });

            case "session":
                if (segments.Count != 1) return DeepLinkParseResult.Rejected(DeepLinkRejection.UnexpectedPath);
                if (!LaunchArguments.IsValidSessionId(segments[0]))
                {
                    return DeepLinkParseResult.Rejected(DeepLinkRejection.InvalidSessionId);
                }
                return DeepLinkParseResult.Accepted(new DeepLinkTarget
                {
                    Kind = DeepLinkKind.Session,
                    SessionId = segments[0],
                });

            case "case":
                if (segments.Count != 1) return DeepLinkParseResult.Rejected(DeepLinkRejection.UnexpectedPath);
                if (!TryParsePositiveId(segments[0], out var caseId))
                {
                    return DeepLinkParseResult.Rejected(DeepLinkRejection.InvalidNumericId);
                }
                return DeepLinkParseResult.Accepted(new DeepLinkTarget
                {
                    Kind = DeepLinkKind.CaseDetail,
                    RefId = caseId,
                });

            case "contract":
                if (segments.Count != 1) return DeepLinkParseResult.Rejected(DeepLinkRejection.UnexpectedPath);
                if (!TryParsePositiveId(segments[0], out var contractId))
                {
                    return DeepLinkParseResult.Rejected(DeepLinkRejection.InvalidNumericId);
                }
                return DeepLinkParseResult.Accepted(new DeepLinkTarget
                {
                    Kind = DeepLinkKind.ContractDetail,
                    RefId = contractId,
                });

            case "web":
                if (segments.Count == 0) return DeepLinkParseResult.Accepted(new DeepLinkTarget { Kind = DeepLinkKind.Web, WebPath = "/" });
                if (!AllowedWebRoots.Contains(segments[0], StringComparer.Ordinal))
                {
                    return DeepLinkParseResult.Rejected(DeepLinkRejection.UnknownWebRoot);
                }
                return DeepLinkParseResult.Accepted(new DeepLinkTarget
                {
                    Kind = DeepLinkKind.Web,
                    WebPath = "/" + string.Join('/', segments),
                });

            case "wechat-intake":
                if (segments.Count != 0) return DeepLinkParseResult.Rejected(DeepLinkRejection.UnexpectedPath);
                return DeepLinkParseResult.Accepted(new DeepLinkTarget { Kind = DeepLinkKind.WechatIntake });

            case NewChatHost:
                if (segments.Count != 0) return DeepLinkParseResult.Rejected(DeepLinkRejection.UnexpectedPath);
                return DeepLinkParseResult.Accepted(prefill is null
                    ? new DeepLinkTarget { Kind = DeepLinkKind.NewChat }
                    : new DeepLinkTarget { Kind = DeepLinkKind.NewChatPrefill, Prefill = prefill });

            default:
                return DeepLinkParseResult.Rejected(DeepLinkRejection.UnknownHost);
        }
    }

    /// <summary>非抛出版本：成功时 <paramref name="target"/> 非空且 <paramref name="rejection"/> 为 None。</summary>
    public static bool TryParse(string? raw, out DeepLinkTarget? target, out DeepLinkRejection rejection)
    {
        var result = Parse(raw);
        target = result.Target;
        rejection = result.Rejection;
        return result.IsAccepted;
    }

    private static bool IsValidHost(string host)
    {
        if (host.Length == 0 || host.Length > 64) return false;
        foreach (var ch in host)
        {
            var ok = (ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || ch == '-';
            if (!ok) return false;
        }
        return true;
    }

    /// <summary>单段白名单：只允许 ASCII 字母数字与 <c>- . _ ~</c>，拒绝点段、空段与 <c>% / \ ? #</c> 等。</summary>
    private static bool IsValidSegment(string segment)
    {
        if (segment.Length == 0 || segment.Length > MaxSegmentLength) return false;
        if (segment == "." || segment == "..") return false;
        foreach (var ch in segment)
        {
            var ok = (ch >= '0' && ch <= '9')
                     || (ch >= 'A' && ch <= 'Z')
                     || (ch >= 'a' && ch <= 'z')
                     || ch == '-' || ch == '.' || ch == '_' || ch == '~';
            if (!ok) return false;
        }
        return true;
    }

    private static bool TryParsePositiveId(string segment, out long id)
        => long.TryParse(segment, NumberStyles.None, CultureInfo.InvariantCulture, out id) && id > 0;

    /// <summary>严格百分号解码：非法转义与非法 UTF-8 序列一律失败（不产生替换字符）。</summary>
    private static bool TryPercentDecode(string raw, out string decoded)
    {
        decoded = raw;
        if (raw.IndexOf('%') < 0) return true;
        var bytes = new List<byte>(raw.Length);
        for (var i = 0; i < raw.Length; i++)
        {
            var ch = raw[i];
            if (ch == '%')
            {
                if (i + 2 >= raw.Length) return false;
                var high = HexValue(raw[i + 1]);
                var low = HexValue(raw[i + 2]);
                if (high < 0 || low < 0) return false;
                bytes.Add((byte)((high << 4) | low));
                i += 2;
                continue;
            }
            if (ch < 0x80)
            {
                bytes.Add((byte)ch);
                continue;
            }
            if (char.IsHighSurrogate(ch) && i + 1 < raw.Length && char.IsLowSurrogate(raw[i + 1]))
            {
                bytes.AddRange(Encoding.UTF8.GetBytes(raw.Substring(i, 2)));
                i++;
                continue;
            }
            if (char.IsSurrogate(ch)) return false;
            bytes.AddRange(Encoding.UTF8.GetBytes(ch.ToString()));
        }
        try
        {
            decoded = StrictUtf8.GetString(bytes.ToArray());
            return true;
        }
        catch (DecoderFallbackException)
        {
            return false;
        }
    }

    private static int HexValue(char ch)
    {
        if (ch >= '0' && ch <= '9') return ch - '0';
        if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
        if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
        return -1;
    }
}
