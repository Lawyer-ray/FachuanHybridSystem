using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace Fachuan.Core;

/// <summary>
/// 工具详情脱敏：入参敏感键与输出/参数中的凭据、手机号、身份证、银行卡、座机。
/// 规则镜像 Apple <c>FachuanKit/ToolRedaction.swift</c>（其后端原型为 <c>pydantic_ai_mcp.py</c> 的
/// <c>_REDACT_RULES</c>）：只遮蔽号码/凭据，不动案号、金额、日期、法条。
/// 号码形态沿用 <see cref="LocalPseudonymizer"/> 的负向数字边界口径（<c>(?&lt;!\d)…(?!\d)</c>，
/// 否则中文后紧跟数字会因 CJK 属 <c>\w</c> 漏掉词边界）；伪名化走校验位与会话占位符协议，
/// 导出/工具卡只需要同款掩码，不注册会话映射，也不改 <see cref="LocalPseudonymizer"/> 的既有行为。
/// </summary>
public static partial class ToolRedaction
{
    public const string Placeholder = "[已脱敏]";

    private static readonly string[] SensitiveKeyFragments =
    {
        "password", "passwd", "pwd", "secret", "token", "api_key", "apikey", "api-key",
        "authorization", "cookie", "credential", "private_key", "privatekey", "access_key", "accesskey",
    };

    /// <summary>键名（去空白、小写）是否含敏感片段。</summary>
    public static bool IsSensitiveKey(string? key)
    {
        if (string.IsNullOrWhiteSpace(key)) return false;
        var lower = key.Trim().ToLowerInvariant();
        foreach (var fragment in SensitiveKeyFragments)
        {
            if (lower.Contains(fragment, StringComparison.Ordinal)) return true;
        }
        return false;
    }

    /// <summary>递归脱敏入参：敏感键的值整体替换为占位符；其余字符串按文本规则遮蔽。</summary>
    public static JsonElement? RedactArgs(JsonElement? args)
    {
        if (args is not { } value || value.ValueKind is JsonValueKind.Undefined or JsonValueKind.Null) return args;
        using var buffer = new MemoryStream();
        using (var writer = new Utf8JsonWriter(buffer, new JsonWriterOptions { Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping }))
        {
            WriteRedacted(writer, value);
        }
        using var document = JsonDocument.Parse(buffer.ToArray());
        return document.RootElement.Clone();
    }

    private static void WriteRedacted(Utf8JsonWriter writer, JsonElement element)
    {
        switch (element.ValueKind)
        {
            case JsonValueKind.Object:
                writer.WriteStartObject();
                foreach (var property in element.EnumerateObject())
                {
                    writer.WritePropertyName(property.Name);
                    if (IsSensitiveKey(property.Name))
                    {
                        writer.WriteStringValue(Placeholder);
                    }
                    else
                    {
                        WriteRedacted(writer, property.Value);
                    }
                }
                writer.WriteEndObject();
                break;
            case JsonValueKind.Array:
                writer.WriteStartArray();
                foreach (var item in element.EnumerateArray()) WriteRedacted(writer, item);
                writer.WriteEndArray();
                break;
            case JsonValueKind.String:
                writer.WriteStringValue(RedactText(element.GetString()));
                break;
            default:
                element.WriteTo(writer);
                break;
        }
    }

    /// <summary>
    /// 文本规则：身份证（18 位 + 特殊 15 位）→ 银行卡 → 手机号 → 座机 → 凭据串，顺序与 Apple 一致。
    /// <c>$1</c> / <c>$2</c> 为保留首尾段，中间用 <c>*</c> 遮蔽。
    /// </summary>
    public static string RedactText(string? text)
    {
        if (string.IsNullOrEmpty(text)) return "";
        var output = Id18Rx().Replace(text, "$1********$2");
        output = BankCardRx().Replace(output, "$1********$2");
        output = Id15Rx().Replace(output, "$1******$2");
        output = MobileRx().Replace(output, "$1****$2");
        output = LandlineRx().Replace(output, "$1****$2");
        output = BearerRx().Replace(output, "$1 " + Placeholder);
        output = SkRx().Replace(output, "sk-" + Placeholder);
        output = KeywordSecretRx().Replace(output, "$1$2" + Placeholder);
        // 已脱敏占位符再次被后续规则命中时会把 `]` 叠成 `]]` 或留下相邻占位符；统一收回单个占位符。
        output = output.Replace(Placeholder + "]", Placeholder, StringComparison.Ordinal);
        output = output.Replace(Placeholder + " " + Placeholder, Placeholder, StringComparison.Ordinal);
        return output;
    }

    [GeneratedRegex(@"(?<!\d)(\d{6})\d{8}(\d{3}[\dXx])(?!\d)", RegexOptions.None, 100)]
    private static partial Regex Id18Rx();

    [GeneratedRegex(@"(?<!\d)(\d{4})\d{8,11}(\d{4})(?!\d)", RegexOptions.None, 100)]
    private static partial Regex BankCardRx();

    [GeneratedRegex(@"(?<!\d)((?:1[1-5]|2[1-3]|3[1-7]|4[1-6]|5[0-4]|6[1-5])\d{4})[4-9]\d(?:(?:0[13578]|1[02])(?:0[1-9]|[12]\d|3[01])|(?:0[469]|11)(?:0[1-9]|[12]\d|30)|02(?:0[1-9]|1\d|2[0-9]))(\d{3})(?!\d)", RegexOptions.None, 100)]
    private static partial Regex Id15Rx();

    [GeneratedRegex(@"(?<!\d)((?:\+?86[\s\-]?)?1[3-9]\d)[\s\-]?\d{4}[\s\-]?(\d{4})(?!\d)", RegexOptions.None, 100)]
    private static partial Regex MobileRx();

    [GeneratedRegex(@"(?<!\d)(\(?0[1-9]\d{1,2}\)?[\s\-])\d{3,4}(\d{4})(?!\d)", RegexOptions.None, 100)]
    private static partial Regex LandlineRx();

    [GeneratedRegex(@"\b(Bearer)\s+[A-Za-z0-9._~+/=-]{8,}", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant, 100)]
    private static partial Regex BearerRx();

    [GeneratedRegex(@"\bsk-[A-Za-z0-9_-]{8,}", RegexOptions.None, 100)]
    private static partial Regex SkRx();

    [GeneratedRegex(@"\b(password|passwd|pwd|secret|token|api[_-]?key|authorization|cookie)(\s*[:=]\s*)[^\s,;\]\}]+", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant, 100)]
    private static partial Regex KeywordSecretRx();
}
