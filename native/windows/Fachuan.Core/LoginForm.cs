namespace Fachuan.Core;

public enum LoginField
{
    Server,
    Username,
    Password,
}

public readonly record struct LoginCheck(LoginField? Field, string? Error, string Server, string Username);

/// <summary>
/// Pure client-side validation for the login form: catches missing fields and malformed server
/// addresses before any HTTP request is made (AuthManager would otherwise throw a non-Fachuan
/// UriFormatException that used to vanish silently). Shares the full deployment URL policy
/// (https or loopback http only, no userinfo/query/fragment) with <see cref="DeploymentUrl"/>.
/// </summary>
public static class LoginForm
{
    public static LoginCheck Validate(string? server, string? username, string? password)
    {
        var s = (server ?? "").Trim();
        if (s.Length == 0) return new LoginCheck(LoginField.Server, "请输入服务器地址", "", "");
        if (!DeploymentUrl.TryValidate(s, out s, out var urlError))
        {
            return new LoginCheck(LoginField.Server, urlError, "", "");
        }
        var name = (username ?? "").Trim();
        if (name.Length == 0) return new LoginCheck(LoginField.Username, "请输入用户名", s, "");
        if (string.IsNullOrEmpty(password)) return new LoginCheck(LoginField.Password, "请输入密码", s, name);
        return new LoginCheck(null, null, s, name);
    }
}
