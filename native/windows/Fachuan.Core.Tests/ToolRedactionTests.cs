using System.Text.Json;
using System.Text.RegularExpressions;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// <see cref="ToolRedaction"/> 单测：镜像 Apple <c>R14ComponentTests.testR14ToolRedactionMasksSensitiveKeysAndNumbersButNotLegalFacts</c>，
/// 并钉住工具行/导出接线（<c>MessageRowFactory.BuildToolRow</c> 与 <c>SessionExporter.SanitizeText</c> 必须调用同一函数）。
/// 测试号码全部程序拼接，均为虚构，不含真实个人信息。
/// </summary>
public class ToolRedactionTests
{
    private static readonly string FakePhone = "138" + "0013" + "8000";
    private static readonly string FakeId = "110" + "101" + "19900307" + "1234";
    private static readonly string FakeBankCard = "6222" + "0212" + "3456" + "7890" + "123";
    private static readonly string FakeLandline = "010-" + "12345678";

    private static string RepoRoot()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir != null)
        {
            if (File.Exists(Path.Combine(dir.FullName, "native", "windows", "Fachuan.sln"))) return dir.FullName;
            dir = dir.Parent;
        }
        return "/home/huangsong/Downloads/Coding/AI/FachuanHybridSystem";
    }

    [Fact]
    public void RedactText_MasksIdCardBankCardMobileAndLandline()
    {
        Assert.Equal("身份证110101********1234", ToolRedaction.RedactText("身份证" + FakeId));
        Assert.Equal("110105********002X", ToolRedaction.RedactText("110105" + "19491231" + "002X"));
        Assert.Equal("卡号 6222********0123", ToolRedaction.RedactText("卡号 " + FakeBankCard));
        Assert.Equal("联系电话 138****8000", ToolRedaction.RedactText("联系电话 " + FakePhone));
        Assert.Equal("138****8000", ToolRedaction.RedactText("138 0013 8000"));
        Assert.Equal("+86138****8000", ToolRedaction.RedactText("+8613800138000"));
        Assert.Equal("座机 010-****5678", ToolRedaction.RedactText("座机 " + FakeLandline));
        Assert.Equal("", ToolRedaction.RedactText(null));
        Assert.Equal("", ToolRedaction.RedactText(""));
    }

    [Fact]
    public void RedactText_LeavesCaseNumbersAmountsDatesAndStatutesAlone()
    {
        const string legal = "编号 XX-2026-1234，金额 12345.67 元，日期 2026-12-20，民法典第 577 条。";
        Assert.Equal(legal, ToolRedaction.RedactText(legal));
    }

    [Fact]
    public void RedactText_MasksBearerSkAndKeywordSecretsWithoutStacking()
    {
        Assert.Equal("Bearer [已脱敏]", ToolRedaction.RedactText("Bearer " + "abcdefgh12345678"));
        Assert.Equal("sk-[已脱敏]", ToolRedaction.RedactText("sk-" + "abcdefgh12345"));
        Assert.Equal("password=[已脱敏]", ToolRedaction.RedactText("password=" + "secret123"));
        Assert.Equal("token: [已脱敏]", ToolRedaction.RedactText("token: " + "secret123"));
        var authorization = ToolRedaction.RedactText("Authorization: Bearer " + "abcdefgh12345678");
        Assert.DoesNotContain("abcdefgh12345678", authorization);
        Assert.Contains("[已脱敏]", authorization);

        var once = ToolRedaction.RedactText("token=" + "example-value");
        Assert.Equal(once, ToolRedaction.RedactText(once));
        Assert.DoesNotContain("[已脱敏]]", once);
    }

    [Fact]
    public void IsSensitiveKey_MatchesFragmentsCaseInsensitively()
    {
        Assert.True(ToolRedaction.IsSensitiveKey("Authorization"));
        Assert.True(ToolRedaction.IsSensitiveKey("  api_key "));
        Assert.True(ToolRedaction.IsSensitiveKey("apiKey"));
        Assert.True(ToolRedaction.IsSensitiveKey("access_token"));
        Assert.False(ToolRedaction.IsSensitiveKey("case_no"));
        Assert.False(ToolRedaction.IsSensitiveKey("amount"));
        Assert.False(ToolRedaction.IsSensitiveKey(null));
    }

    [Fact]
    public void RedactArgs_RecursesAndReplacesSensitiveKeys()
    {
        using var doc = JsonDocument.Parse(
            "{\"path\":\"合同.docx\",\"password\":\"虚构密码\",\"plainNumber\":42,"
            + "\"nested\":{\"access_token\":\"abc123\",\"note\":\"手机号 " + FakePhone + "\"},"
            + "\"items\":[\"" + FakePhone + "\",42]}");

        var redacted = ToolRedaction.RedactArgs(doc.RootElement);
        Assert.NotNull(redacted);
        var root = redacted!.Value;
        Assert.Equal("[已脱敏]", root.GetProperty("password").GetString());
        Assert.Equal("合同.docx", root.GetProperty("path").GetString());
        Assert.Equal(42, root.GetProperty("plainNumber").GetInt32());
        Assert.Equal("[已脱敏]", root.GetProperty("nested").GetProperty("access_token").GetString());
        var note = root.GetProperty("nested").GetProperty("note").GetString() ?? "";
        Assert.DoesNotContain(FakePhone, note);
        Assert.Contains("138****8000", note);
        var items = root.GetProperty("items");
        Assert.DoesNotContain(FakePhone, items.GetRawText());
        Assert.Contains("138****8000", items[0].GetString());
        Assert.Equal(42, items[1].GetInt32());
    }

    [Fact]
    public void RedactArgs_UndefinedOrNull_PassThrough()
    {
        Assert.Null(ToolRedaction.RedactArgs(null));
        Assert.Null(ToolRedaction.RedactArgs(default(JsonElement?)));
    }

    [Fact]
    public void ToolView_FormatsRedactedArgsWithoutLeakingNumbers()
    {
        using var doc = JsonDocument.Parse("{\"phone\":\"" + FakePhone + "\",\"id_card\":\"" + FakeId + "\"}");
        var formatted = ToolView.FormatArgs(ToolRedaction.RedactArgs(doc.RootElement), 2000);
        Assert.DoesNotContain(FakePhone, formatted);
        Assert.DoesNotContain(FakeId, formatted);
        Assert.Contains("138****8000", formatted);
        Assert.Contains("110101********1234", formatted);
    }

    [Fact]
    public void RedactText_UsesSourceGeneratedRegexWithTimeout()
    {
        // 与 LogRedaction 同口径：脱敏正则走源生成并带 100ms 超时，避免运行时编译与灾难性回溯。
        var src = File.ReadAllText(Path.Combine(RepoRoot(), "native", "windows", "Fachuan.Core", "ToolRedaction.cs"));
        Assert.Contains("public static partial class ToolRedaction", src);
        var generated = Regex.Matches(src, @"\[GeneratedRegex\(").Count;
        Assert.True(generated >= 8, $"expected >=8 GeneratedRegex attributes, got {generated}");
        Assert.All(Regex.Matches(src, @"\[GeneratedRegex\([\s\S]*?\)\]"), m => Assert.Contains(", 100)]", m.Value));
    }

    [Fact]
    public void Shell_ToolRowAndExport_CallToolRedactionOnArgsAndOutput()
    {
        // 源码守卫：Windows Shell 不参与 Fachuan.Core.Tests 的跨平台编译，用源码断言钉住接线，
        // 避免只有核心纯函数被测试、工具行却回退为直接展示原文。
        var root = RepoRoot();
        var rowFactory = File.ReadAllText(Path.Combine(root, "native", "windows", "Fachuan.Shell", "Rendering", "MessageRowFactory.cs"));
        var rowSrc = Regex.Replace(rowFactory, @"//[^\n]*", "");
        Assert.Contains("ToolView.FormatArgs(ToolRedaction.RedactArgs(args), 2000)", rowSrc);
        Assert.Contains("ToolView.TruncateContent(ToolRedaction.RedactText(m.Content), 2000)", rowSrc);
        Assert.DoesNotContain("ToolView.FormatArgs(args, 2000)", rowSrc);
        Assert.DoesNotContain("ToolView.TruncateContent(m.Content, 2000)", rowSrc);

        var export = File.ReadAllText(Path.Combine(root, "native", "windows", "Fachuan.Core", "SessionExport.cs"));
        Assert.Contains("ToolRedaction.RedactText(output)", export);
    }
}
