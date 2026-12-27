namespace Fachuan.Core;

/// <summary>
/// Compile-time/privilege gates for developer-only shell affordances. The Shell only reads the
/// dev environment variables inside <c>#if DEBUG</c>; Release builds do not compile those reads
/// and always resolve these gates to off. Pure functions keep the policy unit-testable on any OS.
/// </summary>
public static class DebugBuildGate
{
    /// <summary>FACHUAN_DEV_LOGIN is honored only in Debug builds; Release ignores it entirely.</summary>
    public static string? DevLogin(string? rawValue, bool isDebugBuild)
        => isDebugBuild && !string.IsNullOrEmpty(rawValue) ? rawValue : null;

    /// <summary>Splits "user:pass" (first colon; the password may contain colons); empty user fails.</summary>
    public static bool TryParseDevLogin(string? rawValue, bool isDebugBuild, out string username, out string password)
    {
        username = "";
        password = "";
        if (DevLogin(rawValue, isDebugBuild) is not { } raw) return false;
        var idx = raw.IndexOf(':');
        if (idx <= 0) return false;
        username = raw[..idx];
        password = raw[(idx + 1)..];
        return true;
    }

    /// <summary>FACHUAN_DIAG=1 enables shell.log perf/memory diagnostics only in Debug builds.</summary>
    public static bool DiagnosticsEnabled(string? diagValue, bool isDebugBuild)
        => isDebugBuild && diagValue == "1";

    /// <summary>WebView2 DevTools are available only in a Debug build with an attached debugger.</summary>
    public static bool DevToolsEnabled(bool isDebugBuild, bool debuggerAttached)
        => isDebugBuild && debuggerAttached;
}
