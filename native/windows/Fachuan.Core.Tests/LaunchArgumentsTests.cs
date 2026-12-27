using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class LaunchArgumentsTests
{
    // 虚构测试 ID（非真实凭据）：俯格式 UUID + 32 位 hex
    private const string SessionA = "3f2c1d4e-5a6b-4c7d-8e9f-0a1b2c3d4e5f"; // pragma: allowlist secret
    private const string SessionB = "9a8b7c6d5e4f4a3b8c2d1e0f9a8b7c6d"; // pragma: allowlist secret

    [Fact]
    public void ParsesSeparatedAndInlineFlags()
    {
        var a = LaunchArguments.Parse(new[] { "Fachuan.Shell.exe", "--session", SessionA });
        Assert.Equal(SessionA, a.SessionId);
        Assert.Null(a.ApprovalId);
        var b = LaunchArguments.Parse(new[] { "exe", "--approval=appr-7", "--session=" + SessionB });
        Assert.Equal("appr-7", b.ApprovalId);
        Assert.Equal(SessionB, b.SessionId);
        Assert.False(b.IsEmpty);
        Assert.True(LaunchArguments.Parse(null).IsEmpty);
        Assert.True(LaunchArguments.Parse(new[] { "exe", "--unknown", "v" }).IsEmpty);
    }

    [Fact]
    public void ParsesRawCommandLineWithQuotesAndExePath()
    {
        var r = LaunchArguments.ParseCommandLine(
            $"\"C:\\Program Files\\Fachuan\\Fachuan.Shell.exe\" --session \"{SessionA}\" --approval a2");
        Assert.Equal(SessionA, r.SessionId);
        Assert.Equal("a2", r.ApprovalId);
        var quoted = LaunchArguments.ParseCommandLine($"Fachuan.Shell.exe --session=\"{SessionB}\"");
        Assert.Equal(SessionB, quoted.SessionId);
    }

    [Fact]
    public void RejectsControlCharsAndOverlongIds()
    {
        Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session", "bad\nid" }).SessionId);
        Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session", new string('a', 200) }).SessionId);
        Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session" }).SessionId);
        Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session", "   " }).SessionId);
    }

    [Fact]
    public void SessionId_MustBeStrictUuid_SoPathTraversalAndQueryCharsAreRejected()
    {
        // C-17: the id is interpolated into agent/sessions/{id}/... paths; anything that can
        // escape the segment (/, ?, #, .., whitespace, braces/URN) must be rejected.
        var rejected = new[]
        {
            "sess-42",
            "x1",
            "x",
            "s 1",
            "../other",
            "..",
            SessionA + "/../users",
            SessionA + "?x=1",
            SessionA + "#frag",
            SessionA + "%2f..",
            "{" + SessionA + "}",
            "urn:uuid:" + SessionA,
        };
        foreach (var bad in rejected)
        {
            Assert.False(LaunchArguments.IsValidSessionId(bad), $"should reject: {bad}");
            Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session", bad }).SessionId);
            Assert.Null(LaunchArguments.Parse(new[] { "exe", "--session=" + bad }).SessionId);
        }
    }

    [Fact]
    public void SessionId_AcceptsCanonicalAndCompactHexUuid()
    {
        var d = SessionA;
        var upper = d.ToUpperInvariant();
        var compact = d.Replace("-", "");
        foreach (var ok in new[] { d, upper, compact, compact.ToUpperInvariant() })
        {
            Assert.True(LaunchArguments.IsValidSessionId(ok), $"should accept: {ok}");
            Assert.Equal(ok, LaunchArguments.Parse(new[] { "exe", "--session", ok }).SessionId);
        }
        Assert.False(LaunchArguments.IsValidSessionId(null));
        Assert.False(LaunchArguments.IsValidSessionId(""));
        // Surrounding whitespace is trimmed by the parser before validation (command lines often quote).
        Assert.Equal(d, LaunchArguments.Parse(new[] { "exe", "--session", d + " " }).SessionId);
    }

    [Fact]
    public void MalformedLaterSessionFlag_DoesNotFallBackToEarlierValidId()
    {
        var r = LaunchArguments.Parse(new[] { "exe", "--session", SessionA, "--session", "../evil" });
        Assert.Null(r.SessionId);
    }
}
