using System.Globalization;
using System.Text;
using System.Text.Json;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

/// <summary>
/// Audit R1 T8/T9: text that is cut by a UTF-16 code-unit slice can split a surrogate pair (lone
/// high surrogate → U+FFFD in the tooltip / approval dialog) and default JSON escaping turns every
/// CJK character into \uXXXX. These tests lock the grapheme-safe truncation helpers and FormatArgs.
/// </summary>
public class TextTruncationTests
{
    private static bool HasNoLoneSurrogate(string text)
    {
        for (var i = 0; i < text.Length; i++)
        {
            if (char.IsHighSurrogate(text[i]))
            {
                if (i + 1 >= text.Length || !char.IsLowSurrogate(text[i + 1])) return false;
                i++;
            }
            else if (char.IsLowSurrogate(text[i]))
            {
                return false;
            }
        }
        return true;
    }

    [Fact]
    public void TruncateSafe_NullEmptyAndWithinLimit()
    {
        Assert.Equal("", DisplayText.TruncateSafe(null, 10));
        Assert.Equal("", DisplayText.TruncateSafe("", 10));
        Assert.Equal("示例", DisplayText.TruncateSafe("示例", 10));
        Assert.Equal("", DisplayText.TruncateSafe("示例", 0));
        Assert.Equal("", DisplayText.TruncateSafe("示例", -3));
    }

    [Fact]
    public void TruncateSafe_NeverSplitsSurrogatePair()
    {
        // 1 ASCII + emoji: limit 2 would cut the emoji at its high surrogate → keep just "a".
        var text = "a" + "\U0001F600" + "tail";
        var cut = DisplayText.TruncateSafe(text, 2);
        Assert.Equal("a", cut);
        Assert.True(HasNoLoneSurrogate(cut));

        // Limit 3 lands exactly after the emoji (a + 2 units) → whole emoji kept.
        Assert.Equal("a\U0001F600", DisplayText.TruncateSafe(text, 3));
    }

    [Fact]
    public void TruncateSafe_KeepsGraphemeClustersWhole()
    {
        // Combining sequence e + U+0301 is 2 UTF-16 units but one text element.
        var combining = "e\u0301xyz";
        Assert.Equal("e\u0301", DisplayText.TruncateSafe(combining, 2));
        // 1 UTF-16 unit cannot hold the 2-unit grapheme → drop the whole cluster (never "e").
        Assert.Equal("", DisplayText.TruncateSafe(combining, 1));
        Assert.True(HasNoLoneSurrogate(DisplayText.TruncateSafe(combining, 1)));

        // Emoji ZWJ sequence (family) is one grapheme spanning several code points.
        var family = "\U0001F468\u200D\U0001F469\u200D\U0001F467";
        Assert.Equal("", DisplayText.TruncateSafe(family, family.Length - 1));
        Assert.Equal(family, DisplayText.TruncateSafe(family, family.Length));
    }

    [Fact]
    public void TruncateSafe_LongCjk_RespectsWcharBudget()
    {
        // Win32 fixed buffers: NOTIFYICONDATAW.szTip 128 WCHAR → 127; THUMBBUTTON.szTip 260 → 259.
        var cjk = new string('示', 400);
        Assert.Equal(new string('示', 127), DisplayText.TruncateSafe(cjk, 127));
        Assert.Equal(new string('示', 259), DisplayText.TruncateSafe(cjk, 259));
        Assert.Equal(127, DisplayText.TruncateSafe(cjk, 127).Length);

        // Emoji at the 127 boundary: 63 emoji + 1 unit leaves a dangling high surrogate → drop it.
        var emoji = string.Concat(Enumerable.Repeat("\U0001F600", 100));
        var cut127 = DisplayText.TruncateSafe(emoji, 127);
        Assert.Equal(126, cut127.Length);
        Assert.True(HasNoLoneSurrogate(cut127));

        var title = string.Concat(Enumerable.Repeat("\U0001F600", 130));
        var cut259 = DisplayText.TruncateSafe(title, 259);
        Assert.Equal(258, cut259.Length);
        Assert.True(HasNoLoneSurrogate(cut259));
    }

    [Fact]
    public void TruncateByTextElements_CountsVisibleCharacters()
    {
        var emoji = string.Concat(Enumerable.Repeat("\U0001F600", 10));
        Assert.Equal(emoji, DisplayText.TruncateByTextElements(emoji, 10));
        var cut = DisplayText.TruncateByTextElements(emoji, 4);
        Assert.Equal(string.Concat(Enumerable.Repeat("\U0001F600", 4)), cut);
        Assert.Equal(4, new StringInfo(cut).LengthInTextElements);
        Assert.True(HasNoLoneSurrogate(cut));

        var combining = "e\u0301xyz";
        Assert.Equal("e\u0301x", DisplayText.TruncateByTextElements(combining, 2));
        Assert.Equal("", DisplayText.TruncateByTextElements(combining, 0));
        Assert.Equal("", DisplayText.TruncateByTextElements(null, 3));
        Assert.Equal("示例", DisplayText.TruncateByTextElements("示例", 5));
    }

    [Fact]
    public void FormatArgs_UndefinedAndEmpty()
    {
        Assert.Equal("{}", ToolView.FormatArgs(null));
        using var doc = JsonDocument.Parse("{}");
        Assert.Equal("{}", ToolView.FormatArgs(doc.RootElement));
        // Undefined (default JsonElement) → "{}"
        Assert.Equal("{}", ToolView.FormatArgs(default(JsonElement?)));
    }

    [Fact]
    public void FormatArgs_KeepsCjkLiteralNoUnicodeEscapes()
    {
        using var doc = JsonDocument.Parse("{\"query\":\"示例甲公司合同审查\",\"count\":3}");
        var text = ToolView.FormatArgs(doc.RootElement);
        Assert.Contains("示例甲公司合同审查", text);
        Assert.DoesNotContain("\\u", text);
        // Pretty (indented) JSON still applies.
        Assert.Contains("\n", text);

        // 10k CJK must not double in size through \uXXXX escaping (30,039 B vs 60,039 B measured).
        var big = new StringBuilder("{\"q\":\"");
        for (var i = 0; i < 10_000; i++) big.Append('示');
        big.Append("\"}");
        using var bigDoc = JsonDocument.Parse(big.ToString());
        var outText = ToolView.FormatArgs(bigDoc.RootElement, maxChars: 200_000);
        Assert.DoesNotContain("\\u", outText);
        Assert.True(Encoding.UTF8.GetByteCount(outText) < 31_000, $"escaped unexpectedly: {Encoding.UTF8.GetByteCount(outText)} B");
    }

    [Fact]
    public void FormatArgs_TruncatesByTextElements_NeverSplitsGraphemes()
    {
        // System.Text.Json escapes non-BMP code points as \uD83D\uDE00 even with relaxed encoders
        // (JSON spec/policy), so the emoji boundary case is covered by the display helpers above;
        // here we exercise FormatArgs' own element-based bound on a CJK payload (1 unit per element).
        // Pretty JSON prefix is "{\n  \"q\": \"" (10 elements); 1990 CJK fills up to element 2000.
        var json = "{\"q\":\"" + new string('示', 5000) + "\"}";
        using var doc = JsonDocument.Parse(json);
        var formatted = ToolView.FormatArgs(doc.RootElement, maxChars: 2000);
        Assert.EndsWith("…", formatted);
        var body = formatted[..^1];
        Assert.True(HasNoLoneSurrogate(body));
        // At most maxChars text elements (ellipsis appended after the bound, never over it).
        Assert.Equal(2000, new StringInfo(body).LengthInTextElements);
        Assert.DoesNotContain("\\u", body);

        // 10 prefix + 1987 CJK + 3 suffix = 2000 elements exactly → not truncated.
        var small = "{\"q\":\"" + new string('示', 1987) + "\"}";
        using var smallDoc = JsonDocument.Parse(small);
        var smallOut = ToolView.FormatArgs(smallDoc.RootElement, maxChars: 2000);
        Assert.DoesNotContain("…", smallOut);
        Assert.Equal(2000, new StringInfo(smallOut).LengthInTextElements);

        // A tiny limit still returns a whole grapheme (never a lone surrogate).
        var tinyJson = "{\"q\":\"\U0001F600\U0001F600\U0001F600\"}";
        using var tinyDoc = JsonDocument.Parse(tinyJson);
        var tiny = ToolView.FormatArgs(tinyDoc.RootElement, maxChars: 1);
        Assert.True(HasNoLoneSurrogate(tiny));
        // 1 text element ("{") + ellipsis; the emoji escapes are excluded entirely.
        Assert.Equal("{\u2026", tiny);
    }

    [Fact]
    public void Shell_UsesDisplayTextTruncateSafe_InsteadOfBareUtf16Slices()
    {
        // Source guard (audit R1 T9): the three Win32 fixed-buffer truncations must go through
        // DisplayText.TruncateSafe, so a title containing an emoji can never leave a lone surrogate.
        var root = RepoRoot();
        var taskbar = File.ReadAllText(Path.Combine(root, "native", "windows", "Fachuan.Shell", "TaskbarProgress.cs"));
        var tray = File.ReadAllText(Path.Combine(root, "native", "windows", "Fachuan.Shell", "Services", "TrayIconService.cs"));
        foreach (var (name, raw) in new[] { ("TaskbarProgress.cs", taskbar), ("TrayIconService.cs", tray) })
        {
            // Strip line comments so the explanatory comments mentioning the old slice do not trip it.
            var src = System.Text.RegularExpressions.Regex.Replace(raw, @"//[^\n]*", "");
            Assert.Contains("DisplayText.TruncateSafe", src);
            Assert.DoesNotContain("[..259]", src);
            Assert.DoesNotContain("[..127]", src);
            Assert.DoesNotContain("[..max]", src);
            Assert.False(string.IsNullOrEmpty(name));
        }
    }

    private static string RepoRoot()
    {
        var dir = new DirectoryInfo(AppContext.BaseDirectory);
        while (dir != null)
        {
            if (File.Exists(Path.Combine(dir.FullName, "native", "windows", "Fachuan.sln")))
            {
                return dir.FullName;
            }
            dir = dir.Parent;
        }
        return "/home/huangsong/Downloads/Coding/AI/FachuanHybridSystem";
    }
}
