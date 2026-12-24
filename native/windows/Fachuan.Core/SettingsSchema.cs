namespace Fachuan.Core;

/// <summary>
/// Pure schema-version classifier for persisted settings.json. Lives in Core (no WinUI/IO) so the
/// upgrade/current/future verdict can be unit tested cross-platform.
/// </summary>
public static class SettingsSchema
{
    public const int CurrentVersion = 1;

    public enum Verdict { Upgrade, Current, Future }

    /// <summary>Missing/0/negative = pre-versioning file (upgrade); > current = written by a newer build.</summary>
    public static Verdict Classify(int version) =>
        version > CurrentVersion ? Verdict.Future
        : version == CurrentVersion ? Verdict.Current
        : Verdict.Upgrade;
}
