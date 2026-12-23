using System.Globalization;
using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class DisplayHelpersTests
{
    [Fact]
    public void MessageClock_UsesInjectedNow()
    {
        var now = new DateTime(2026, 12, 23, 10, 30, 0);
        Assert.Equal("09:05", TimeText.MessageClock(new DateTime(2026, 12, 23, 9, 5, 0), now));
        Assert.Equal("12/22 23:59", TimeText.MessageClock(new DateTime(2026, 12, 22, 23, 59, 0), now));
        Assert.Equal("", TimeText.MessageClock(null, now));
    }

    [Fact]
    public void FileSize_Boundaries_InvariantDecimal()
    {
        Assert.Equal("0 B", FileSize.Format(0, CultureInfo.InvariantCulture));
        Assert.Equal("1023 B", FileSize.Format(1023, CultureInfo.InvariantCulture));
        Assert.Equal("1.0 KB", FileSize.Format(1024, CultureInfo.InvariantCulture));
        Assert.Equal("1.5 KB", FileSize.Format(1536, CultureInfo.InvariantCulture));
        Assert.Equal("1.0 MB", FileSize.Format(1048576, CultureInfo.InvariantCulture));
        Assert.Equal("1.5 MB", FileSize.Format(1572864, CultureInfo.InvariantCulture));
    }

    [Fact]
    public void SessionText_TitleScopeAndOptionIds()
    {
        Assert.Equal("未命名会话", SessionText.DisplayTitle(null));
        Assert.Equal("未命名会话", SessionText.DisplayTitle(""));
        Assert.Equal("案件 · 张三", SessionText.ScopeBadge("case", "张三"));
        Assert.Equal("合同 · 采购", SessionText.ScopeBadge("contract", "采购"));
        Assert.Equal("其他", SessionText.ScopeBadge("other", "其他"));
        Assert.Equal("", SessionText.ScopeBadge("case", ""));
        Assert.True(SessionText.TryParseOptionId("case:123", out var a) && a == 123);
        Assert.True(SessionText.TryParseOptionId("contract:42", out var b) && b == 42);
        Assert.True(SessionText.TryParseOptionId("123", out var c) && c == 123);
        Assert.True(SessionText.TryParseOptionId("case:-5", out var d) && d == -5);
        Assert.False(SessionText.TryParseOptionId("case:abc", out _));
        Assert.False(SessionText.TryParseOptionId("", out _));
    }

    [Fact]
    public void DisplayText_InitialTitleSubtitleAndLabels()
    {
        Assert.Equal("律", DisplayText.Initial("  "));
        Assert.Equal("A", DisplayText.Initial("alice"));
        Assert.Equal("张", DisplayText.Initial("张三"));
        Assert.Equal("😀", DisplayText.Initial("😀abc"));
        Assert.Equal("E\u0301", DisplayText.Initial("e\u0301x"));
        Assert.Equal("https://x", DisplayText.TrimTrailingSlash("https://x///"));
        var exactly24 = new string('a', 24);
        Assert.Equal(exactly24, DisplayText.TitleBarSubtitle(exactly24));
        var longTitle = new string('a', 25);
        Assert.Equal(new string('a', 23) + "…", DisplayText.TitleBarSubtitle(longTitle));
        // 13 emoji = 26 UTF-16 units but 13 text elements: must NOT get an ellipsis at maxChars=24.
        var emoji13 = string.Concat(Enumerable.Repeat("😀", 13));
        Assert.Equal(emoji13, DisplayText.TitleBarSubtitle(emoji13));
        // 25 emoji (> 24 elements) still truncates by elements.
        var emoji25 = string.Concat(Enumerable.Repeat("😀", 25));
        Assert.Equal(string.Concat(Enumerable.Repeat("😀", 23)) + "…", DisplayText.TitleBarSubtitle(emoji25));
        Assert.Equal("默认", ThinkingText.Label(""));
        Assert.Equal("最大", ThinkingText.Label("max"));
        Assert.Equal("custom", ThinkingText.Label("custom"));
        Assert.Equal("A — desc", QuestionText.OptionDisplay(new QuestionOption { Label = "A", Description = "desc" }));
        Assert.Equal("A", QuestionText.OptionDisplay(new QuestionOption { Label = "A", Description = "" }));
    }

    [Fact]
    public void MessageActionsAndUploadLimits()
    {
        Assert.True(MessageActions.CanRegenerate(new CopilotMessage()));
        Assert.True(MessageActions.CanRegenerate(new CopilotMessage { FinishReason = "ok" }));
        Assert.True(MessageActions.CanRegenerate(new CopilotMessage { FinishReason = "degraded" }));
        Assert.False(MessageActions.CanRegenerate(new CopilotMessage { FinishReason = "error" }));
        Assert.True(MessageActions.CanContinue(new CopilotMessage { Truncated = true }));
        Assert.True(MessageActions.CanContinue(new CopilotMessage { FinishReason = "cancelled" }));
        Assert.False(MessageActions.CanContinue(new CopilotMessage { FinishReason = "ok" }));

        Assert.Equal(UploadLimits.SizeCheck.Empty, UploadLimits.Classify(0));
        Assert.Equal(UploadLimits.SizeCheck.Ok, UploadLimits.Classify(1));
        Assert.Equal(UploadLimits.SizeCheck.Ok, UploadLimits.Classify(UploadLimits.MaxAttachmentBytes));
        Assert.Equal(UploadLimits.SizeCheck.TooLarge, UploadLimits.Classify(UploadLimits.MaxAttachmentBytes + 1));

        Assert.Equal(9, UploadLimits.AllowedAttachmentExtensions.Length);
        foreach (var name in new[] { "a.pdf", "A.DOCX", "b.doc", "c.png", "d.jpg", "e.jpeg", "f.tif", "g.tiff", "h.txt" })
        {
            Assert.True(UploadLimits.IsAllowedAttachment(name), name);
        }
        Assert.True(UploadLimits.IsAllowedAttachment("报告.v2.PDF"));
        Assert.False(UploadLimits.IsAllowedAttachment("a."));
        foreach (var name in new[] { "x.exe", "y.zip", "noext", "", "   " })
        {
            Assert.False(UploadLimits.IsAllowedAttachment(name), name);
        }
    }

    [Fact]
    public void AppPaths_DefaultAndOverrideContract()
    {
        // FACHUAN_DATA_DIR override is read at static init; this test only asserts the default
        // shape and the public contract without mutating process env (parallel-safe).
        Assert.Equal("FACHUAN_DATA_DIR", AppPaths.DataDirVariable);
        Assert.False(string.IsNullOrWhiteSpace(AppPaths.DataDirectory));
        Assert.True(Path.IsPathRooted(AppPaths.DataDirectory));
        Assert.Equal(Path.Combine("/home/u/AppData/Local", "top.xlaw.fachuan"),
            AppPaths.DefaultDataDirectory("/home/u/AppData/Local", "/tmp"));
        Assert.Equal(Path.Combine("/tmp", "fachuan-data", "top.xlaw.fachuan"),
            AppPaths.DefaultDataDirectory(null, "/tmp"));
        Assert.Equal(Path.Combine("/tmp", "fachuan-data", "top.xlaw.fachuan"),
            AppPaths.DefaultDataDirectory("   ", "/tmp"));
        Assert.Equal("", AppPaths.NormalizeOverride(null));
        Assert.Equal("", AppPaths.NormalizeOverride("   "));
        Assert.Equal(Path.GetFullPath("/tmp/x"), AppPaths.NormalizeOverride(" /tmp/x "));
        Assert.True(Path.IsPathRooted(AppPaths.NormalizeOverride("rel/dir")));
        // Invalid path chars make GetFullPath throw; fall back to the trimmed raw value.
        Assert.Equal("a\0b", AppPaths.NormalizeOverride("a\0b"));
        Assert.Equal(FileCredentialStore.CredentialDirectory("/d"), Path.Combine("/d", "credentials"));
    }

    [Fact]
    public void MarkdownLayout_TableColumnCount()
    {
        var empty = new MarkdownBlock.Table(Array.Empty<string>(), Array.Empty<IReadOnlyList<string>>());
        Assert.Equal(1, MarkdownLayout.TableColumnCount(empty));
        var odd = new MarkdownBlock.Table(
            new[] { "a", "b" },
            new IReadOnlyList<string>[] { new[] { "1" }, new[] { "1", "2", "3", "4" } });
        Assert.Equal(4, MarkdownLayout.TableColumnCount(odd));
    }
}
