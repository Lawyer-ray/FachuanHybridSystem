namespace Fachuan.Core;

public enum ErrorKind
{
    Unauthorized,
    Http,
    InvalidResponse,
    Network,
    Cancelled,
    Storage,
}

/// <summary>
/// Error type for all core operations. <see cref="Exception.Message"/> never
/// includes a response body; only a fixed phrase plus (for HTTP errors) the
/// status code. Response bodies can contain business data and must not reach
/// the UI or logs.
/// </summary>
public sealed class FachuanException : Exception
{
    public ErrorKind Kind { get; }
    public int? Status { get; }
    public string? Body { get; }

    public FachuanException(ErrorKind kind, string message, int? status = null, string? body = null)
        : base(message)
    {
        Kind = kind;
        Status = status;
        Body = body;
    }

    public static FachuanException Unauthorized() => new(ErrorKind.Unauthorized, "未登录或登录已过期");

    public static FachuanException Http(int status, string? body = null) =>
        new(ErrorKind.Http, $"请求失败（HTTP {status}）", status, Truncate(body, 2000));

    public static FachuanException Network(string detail) =>
        new(ErrorKind.Network, "网络错误", null, Truncate(detail, 200));

    public static FachuanException InvalidResponse(string detail) =>
        new(ErrorKind.InvalidResponse, "响应格式异常", null, Truncate(detail, 200));

    public static FachuanException Cancelled() =>
        new(ErrorKind.Cancelled, "已取消");

    public static FachuanException Storage() =>
        new(ErrorKind.Storage, "凭证存储失败");

    private static string? Truncate(string? value, int max)
    {
        if (string.IsNullOrEmpty(value)) return value;
        return value.Length <= max ? value : value[..max];
    }
}
