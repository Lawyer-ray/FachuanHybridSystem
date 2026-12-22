using System.Reflection;

namespace Fachuan.Core;

/// <summary>
/// SemVer 2.0.0 version with precedence comparison (build metadata ignored). Pure Core type so
/// update checks and version display are cross-platform unit-testable.
/// </summary>
public readonly struct AppVersion : IComparable<AppVersion>, IEquatable<AppVersion>
{
    public int Major { get; }
    public int Minor { get; }
    public int Patch { get; }

    /// <summary>Dot-separated pre-release identifiers ("rc.1"), or "" for a release version.</summary>
    public string PreRelease { get; }

    /// <summary>Build metadata after '+', kept for display but ignored by comparison/equality.</summary>
    public string BuildMetadata { get; }

    public bool IsPrerelease => !string.IsNullOrEmpty(PreRelease);

    public AppVersion(int major, int minor, int patch, string? preRelease = null, string? buildMetadata = null)
    {
        Major = major;
        Minor = minor;
        Patch = patch;
        PreRelease = preRelease ?? "";
        BuildMetadata = buildMetadata ?? "";
    }

    public static bool TryParse(string? text, out AppVersion version)
    {
        version = default;
        if (string.IsNullOrWhiteSpace(text)) return false;
        var s = text.Trim();
        if (s.Length > 0 && (s[0] == 'v' || s[0] == 'V')) s = s[1..];
        if (s.Length == 0) return false;

        string build = "";
        var plus = s.IndexOf('+');
        if (plus >= 0)
        {
            build = s[(plus + 1)..];
            s = s[..plus];
            if (!AreValidIdentifiers(build, allowLeadingZeroNumeric: true)) return false;
        }

        string pre = "";
        var dash = s.IndexOf('-');
        if (dash >= 0)
        {
            pre = s[(dash + 1)..];
            s = s[..dash];
            if (!AreValidIdentifiers(pre, allowLeadingZeroNumeric: false)) return false;
        }

        var parts = s.Split('.');
        if (parts.Length != 3) return false;
        if (!TryParseNumber(parts[0], out var major)
            || !TryParseNumber(parts[1], out var minor)
            || !TryParseNumber(parts[2], out var patch))
        {
            return false;
        }
        version = new AppVersion(major, minor, patch, pre, build);
        return true;
    }

    public static AppVersion Parse(string text)
        => TryParse(text, out var v) ? v : throw new FormatException($"Invalid semantic version: '{text}'");

    private static bool TryParseNumber(string part, out int value)
    {
        value = 0;
        if (part.Length == 0) return false;
        if (part.Length > 1 && part[0] == '0') return false; // no leading zeros
        foreach (var ch in part)
        {
            if (ch < '0' || ch > '9') return false;
        }
        return int.TryParse(part, System.Globalization.NumberStyles.None, System.Globalization.CultureInfo.InvariantCulture, out value);
    }

    private static bool AreValidIdentifiers(string text, bool allowLeadingZeroNumeric)
    {
        if (text.Length == 0) return false;
        foreach (var id in text.Split('.'))
        {
            if (id.Length == 0) return false;
            var allDigits = true;
            foreach (var ch in id)
            {
                var ok = (ch >= '0' && ch <= '9') || (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') || ch == '-';
                if (!ok) return false;
                if (ch < '0' || ch > '9') allDigits = false;
            }
            if (!allowLeadingZeroNumeric && allDigits && id.Length > 1 && id[0] == '0') return false;
        }
        return true;
    }

    public int CompareTo(AppVersion other)
    {
        var c = Major.CompareTo(other.Major);
        if (c != 0) return c;
        c = Minor.CompareTo(other.Minor);
        if (c != 0) return c;
        c = Patch.CompareTo(other.Patch);
        if (c != 0) return c;

        // A release version has higher precedence than any pre-release of the same core.
        if (!IsPrerelease && !other.IsPrerelease) return 0;
        if (!IsPrerelease) return 1;
        if (!other.IsPrerelease) return -1;

        var a = (PreRelease ?? "").Split('.');
        var b = (other.PreRelease ?? "").Split('.');
        var n = Math.Min(a.Length, b.Length);
        for (var i = 0; i < n; i++)
        {
            var ai = a[i];
            var bi = b[i];
            var aDigits = IsDigits(ai);
            var bDigits = IsDigits(bi);
            int seg;
            if (aDigits && bDigits)
            {
                // Numeric identifiers compare by arbitrary-precision integer value (length, then ordinal).
                if (ai.Length != bi.Length) seg = ai.Length.CompareTo(bi.Length);
                else seg = string.CompareOrdinal(ai, bi);
            }
            else if (aDigits != bDigits)
            {
                seg = aDigits ? -1 : 1; // numeric identifiers have lower precedence than alphanumeric
            }
            else
            {
                seg = string.CompareOrdinal(ai, bi);
            }
            if (seg != 0) return seg;
        }
        return a.Length.CompareTo(b.Length);
    }

    private static bool IsDigits(string s)
    {
        if (s.Length == 0) return false;
        foreach (var ch in s)
        {
            if (ch < '0' || ch > '9') return false;
        }
        return true;
    }

    public bool Equals(AppVersion other) => CompareTo(other) == 0;
    public override bool Equals(object? obj) => obj is AppVersion v && Equals(v);
    public override int GetHashCode() => HashCode.Combine(Major, Minor, Patch, IsPrerelease ? PreRelease : "");

    public static bool operator <(AppVersion a, AppVersion b) => a.CompareTo(b) < 0;
    public static bool operator >(AppVersion a, AppVersion b) => a.CompareTo(b) > 0;
    public static bool operator <=(AppVersion a, AppVersion b) => a.CompareTo(b) <= 0;
    public static bool operator >=(AppVersion a, AppVersion b) => a.CompareTo(b) >= 0;
    public static bool operator ==(AppVersion a, AppVersion b) => a.CompareTo(b) == 0;
    public static bool operator !=(AppVersion a, AppVersion b) => a.CompareTo(b) != 0;

    public override string ToString() => ToNormalizedString() + (BuildMetadata is { Length: > 0 } ? "+" + BuildMetadata : "");

    /// <summary>3-part version with optional "-pre", without build metadata (for display).</summary>
    public string ToNormalizedString() => IsPrerelease ? $"{Major}.{Minor}.{Patch}-{PreRelease}" : $"{Major}.{Minor}.{Patch}";

    /// <summary>
    /// Whether <paramref name="latest"/> should be offered to a user on <paramref name="current"/>:
    /// newer, and by default not a pre-release unless the user is already on one.
    /// </summary>
    public static bool IsUpdateAvailable(AppVersion current, AppVersion latest, bool allowPrerelease = false)
    {
        if (latest.CompareTo(current) <= 0) return false;
        return !latest.IsPrerelease || allowPrerelease || current.IsPrerelease;
    }

    /// <summary>
    /// Version of an assembly: prefers InformationalVersion (keeps "-rc.1"), else AssemblyVersion.
    /// </summary>
    public static AppVersion Current(Assembly? assembly = null)
    {
        // Entry assembly first: this helper lives in Fachuan.Core (no <Version>), so calling it
        // from Core without an explicit assembly should still report the app's version.
        assembly ??= Assembly.GetEntryAssembly() ?? Assembly.GetExecutingAssembly();
        try
        {
            var info = assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?.InformationalVersion;
            if (TryParse(info, out var parsed)) return parsed;
        }
        catch (Exception)
        {
        }
        try
        {
            var v = assembly.GetName().Version;
            if (v != null) return new AppVersion(v.Major, v.Minor, Math.Max(v.Build, 0));
        }
        catch (Exception)
        {
        }
        return new AppVersion(0, 0, 0);
    }
}
