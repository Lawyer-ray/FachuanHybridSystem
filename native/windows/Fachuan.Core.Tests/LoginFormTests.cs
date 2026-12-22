using Fachuan.Core;
using Xunit;

namespace Fachuan.Core.Tests;

public class LoginFormTests
{
    [Fact]
    public void ValidInput_TrimsAndStripsTrailingSlash()
    {
        var check = LoginForm.Validate("  http://127.0.0.1:8002/api/v1/  ", " alice ", "pw");
        Assert.Null(check.Error);
        Assert.Null(check.Field);
        Assert.Equal("http://127.0.0.1:8002/api/v1", check.Server);
        Assert.Equal("alice", check.Username);
    }

    [Theory]
    [InlineData("")]
    [InlineData("   ")]
    [InlineData("abc")]
    [InlineData("127.0.0.1:8002/api/v1")]
    [InlineData("http://")]
    [InlineData("ftp://127.0.0.1:9/api/v1")]
    [InlineData("https://user:pw@app.xlaw.top/api/v1")]
    [InlineData("file:///c:/api")]
    public void InvalidServer_RejectedBeforeAnyRequest(string server)
    {
        var check = LoginForm.Validate(server, "alice", "pw");
        Assert.Equal(LoginField.Server, check.Field);
        Assert.NotNull(check.Error);
        Assert.Equal("", check.Server);
    }

    [Fact]
    public void MissingUsernameAndPassword_ReportedInOrder()
    {
        var noUser = LoginForm.Validate("http://127.0.0.1:8002/api/v1", "", "pw");
        Assert.Equal(LoginField.Username, noUser.Field);
        var noPass = LoginForm.Validate("http://127.0.0.1:8002/api/v1", "alice", "");
        Assert.Equal(LoginField.Password, noPass.Field);
    }
}
