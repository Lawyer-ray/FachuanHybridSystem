namespace Fachuan.Shell.Services;

/// <summary>
/// Process-wide UISettings instance (UI thread only). Creating UISettings is a WinRT activation;
/// sharing one instance avoids repeating it on the startup path (WindowService transparency check,
/// BotChatView reduced-motion probe) and lets MainWindow subscribe/unsubscribe to its event.
/// </summary>
internal static class SystemUi
{
    private static Windows.UI.ViewManagement.UISettings? _settings;

    public static Windows.UI.ViewManagement.UISettings UiSettings =>
        _settings ??= new Windows.UI.ViewManagement.UISettings();
}
