using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class LogRedactionTests
{
    [Fact]
    public void Redact_NullEmptyPlainAndBound()
    {
        Assert.Equal("", LogRedaction.Redact(null));
        Assert.Equal("", LogRedaction.Redact(""));
        Assert.Equal("hello 世界", LogRedaction.Redact("hello 世界"));

        var input = new string('a', LogRedaction.DefaultMaxMessageChars + 50);
        var output = LogRedaction.Redact(input);
        Assert.Equal(LogRedaction.DefaultMaxMessageChars + 1, output.Length);
        Assert.EndsWith("…", output);
    }

    [Fact]
    public void Redact_MasksBearerJwtQueryEmailAndPaths()
    {
        var jwt = "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiIxIn0." + "sig123"; // 虚构测试向量，仅验证脱敏规则
        var text = $"Bearer abc.def-123 {jwt} access_token=secretvalue&x=1 "
            + "alice@example.com C:\\Users\\alice\\起诉状.docx \\\\srv\\share\\a";
        var output = LogRedaction.Redact(text);
        Assert.DoesNotContain("abc.def-123", output);
        Assert.DoesNotContain("eyJhbGciOiJIUzI1NiJ9", output);
        Assert.DoesNotContain("secretvalue", output);
        Assert.DoesNotContain("alice@example.com", output);
        Assert.DoesNotContain("起诉状.docx", output);
        Assert.DoesNotContain("srv\\share", output);
        Assert.Contains("%Secret%", output);
        Assert.Contains("%Email%", output);
        Assert.Contains("%Path%", output);
    }

    [Fact]
    public void Redact_MasksDownloadTicketQuery()
    {
        var output = LogRedaction.Redact("GET https://api.example.com/api/v1/files/1/download?ticket=abc123XYZ&x=1 ok");
        Assert.DoesNotContain("abc123XYZ", output);
        Assert.Contains("%Secret%", output);
        Assert.Contains("x=1", output);
    }

    [Fact]
    public void Redact_CrLfAndCategorySanitized()
    {
        Assert.Equal("a  b", LogRedaction.Redact("a\r\nb"));
        var token = LogRedaction.SanitizeToken("web\r\n[ERR] x]");
        Assert.DoesNotContain("\r", token);
        Assert.DoesNotContain("\n", token);
        Assert.DoesNotContain("[", token);
        Assert.DoesNotContain("]", token);
        Assert.True(token.Length <= 64);
    }

    [Fact]
    public void Redact_ChinesePrefixAndSpacePath_NoLeak()
    {
        var cjk = LogRedaction.Redact("读取C:\\Users\\alice\\起诉状.docx");
        Assert.DoesNotContain("alice", cjk);
        Assert.DoesNotContain("C:\\", cjk);

        var spaced = LogRedaction.Redact("打开 C:\\Users\\Jane Doe\\secret.pdf 失败");
        Assert.DoesNotContain("Jane", spaced);
        Assert.DoesNotContain("secret.pdf", spaced);
    }

    [Fact]
    public void Redact_QuotedSecretsWithSpacesAndNonStringJsonValues()
    {
        var quoted = LogRedaction.Redact("password=\"my secret pass\"");
        Assert.DoesNotContain("secret", quoted);
        Assert.DoesNotContain("hunter2", LogRedaction.Redact("password=\" hunter2\""));
        Assert.DoesNotContain("b\"", LogRedaction.Redact("X-Token: \"a b\""));
        Assert.DoesNotContain("12345", LogRedaction.Redact("{\"password\": 12345}"));
        Assert.DoesNotContain("hunter2", LogRedaction.Redact("{\"password\": \"hunter2\"}"));
        // Path masking stops at ': ' so trailing diagnostics survive.
        var diag = LogRedaction.Redact("Failed to read C:\\Program Files\\App\\config.json: access denied");
        Assert.DoesNotContain("Program Files", diag);
        Assert.Contains("access denied", diag);
    }

    [Fact]
    public void Redact_UnclosedAndEscapedQuotesFailClosed()
    {
        // Unclosed quotes must not leak the tail.
        Assert.DoesNotContain("hunter2", LogRedaction.Redact("password=\"hunter2"));
        Assert.DoesNotContain("secret", LogRedaction.Redact("password=\"my secret"));
        // Escaped quotes inside a value are consumed as part of the value.
        Assert.DoesNotContain("b\"", LogRedaction.Redact("password=\"a\\\"b\""));
        Assert.DoesNotContain("b\"", LogRedaction.Redact("{\"password\": \"a\\\"b\"}"));
        // Two paths on one line: the second path is masked too.
        var two = LogRedaction.Redact("copy C:\\a to D:\\Users\\alice\\secret.txt");
        Assert.DoesNotContain("secret.txt", two);
    }

    [Fact]
    public void Redact_JsonSecretsAndSurrogateSafeTruncation()
    {
        var json = "{\"password\":\"hunter2\",\"token\":\"abc123\",\"refresh_token\":\"r1\"}";
        var output = LogRedaction.Redact(json);
        Assert.DoesNotContain("hunter2", output);
        Assert.DoesNotContain("abc123", output);
        Assert.DoesNotContain("r1", output);

        var emoji = "\U0001F600"; // 2 UTF-16 units
        var input = new string('a', 4095) + emoji + "tail";
        var truncated = LogRedaction.Redact(input, 4096);
        Assert.EndsWith("…", truncated);
        var lastChar = truncated[^2];
        Assert.False(char.IsHighSurrogate(lastChar));
    }
    [Fact]
    public void Redact_MasksUnixHomePaths_AlignedWithLinux()
    {
        var mac = LogRedaction.Redact("读取/Users/alice/起诉状.docx");
        Assert.DoesNotContain("alice", mac);
        Assert.DoesNotContain("起诉状.docx", mac);
        Assert.Contains("%Path%", mac);

        var home = LogRedaction.Redact("open /home/bob/secret.pdf: failed");
        Assert.DoesNotContain("bob", home);
        Assert.DoesNotContain("secret.pdf", home);
        Assert.Contains("%Path%", home);
        Assert.Contains("failed", home);

        var diag = LogRedaction.Redact("read /Users/alice/case.txt: access denied");
        Assert.DoesNotContain("alice", diag);
        Assert.Contains("access denied", diag);
    }

    [Fact]
    public void Redact_AuthorizationBearerAndBroaderSecretKeys_DoNotLeakToken()
    {
        var header = LogRedaction.Redact("Authorization: Bearer plain-token-value api_key=abc123 cookie: sid=xyz");
        Assert.DoesNotContain("plain-token-value", header);
        Assert.DoesNotContain("abc123", header);
        Assert.DoesNotContain("sid=xyz", header);
        Assert.Contains("%Secret%", header);

        var pwd = LogRedaction.Redact("passwd=secretpass secret=s3cr3t");
        Assert.DoesNotContain("secretpass", pwd);
        Assert.DoesNotContain("s3cr3t", pwd);

        // Lookalike keys must not be swallowed.
        Assert.Equal("tokenizer=enabled token_type=bearer", LogRedaction.Redact("tokenizer=enabled token_type=bearer"));
    }

}
