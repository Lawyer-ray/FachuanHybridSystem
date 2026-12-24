using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class LaunchArgumentsTests
{
    [Fact]
    public void ParsesSeparatedAndInlineFlags()
    {
        var a = LaunchArguments.Parse(new[] { "Fachuan.Shell.exe", "--session", "sess-42" });
        Assert.Equal("sess-42", a.SessionId);
        Assert.Null(a.ApprovalId);
        var b = LaunchArguments.Parse(new[] { "exe", "--approval=appr-7", "--session=x1" });
        Assert.Equal("appr-7", b.ApprovalId);
        Assert.Equal("x1", b.SessionId);
        Assert.False(b.IsEmpty);
        Assert.True(LaunchArguments.Parse(null).IsEmpty);
        Assert.True(LaunchArguments.Parse(new[] { "exe", "--unknown", "v" }).IsEmpty);
    }

    [Fact]
    public void ParsesRawCommandLineWithQuotesAndExePath()
    {
        var r = LaunchArguments.ParseCommandLine("\"C:\\Program Files\\Fachuan\\Fachuan.Shell.exe\" --session \"s 1\" --approval a2");
        Assert.Equal("s 1", r.SessionId);
        Assert.Equal("a2", r.ApprovalId);
        var quoted = LaunchArguments.ParseCommandLine("Fachuan.Shell.exe --session=\"x\"");
        Assert.Equal("x", quoted.SessionId);
    }

    [Fact]
    public void RejectsControlCharsAndOverlongIds()
    {
        Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session", "bad\nid" }).SessionId);
        Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session", new string('a', 200) }).SessionId);
        Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session" }).SessionId);
        Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session", "   " }).SessionId);
    }
}
