using Microsoft.Windows.AppNotifications;
using Microsoft.Windows.AppNotifications.Builder;

namespace Fachuan.Shell.Services;

/// <summary>
/// Native Windows Toast notifications via Windows App SDK <see cref="AppNotificationManager"/>.
/// Fires only when the window is in the background and notifications are enabled in settings
/// (e.g., AI reply completed or a high-risk tool requires lawyer approval).
/// Degrades silently on unpackaged environments where notification registration is unavailable.
/// </summary>
public sealed class NotificationService : IDisposable
{
    private readonly AppSettings _settings;
    private readonly Action _onActivated;
    private readonly object _gate = new();
    private bool _registered;
    private bool _disposed;

    public NotificationService(AppSettings settings, Action onActivated)
    {
        _settings = settings;
        _onActivated = onActivated;
    }

    /// <summary>
    /// Subscribe and register with the notification platform. Must run on the UI thread before
    /// <c>AppInstance.GetCurrent().GetActivatedEventArgs()</c> so a cold-start toast activation
    /// is routed into this process instead of spawning a second one (and before the first
    /// notification is shown). All failures are swallowed and logged.
    /// </summary>
    public void Initialize()
    {
        lock (_gate)
        {
            if (_registered || _disposed) return;
            try
            {
                if (!AppNotificationManager.IsSupported())
                {
                    AppLogger.Info("notify", "App notifications not supported on this system");
                    return;
                }
                var mgr = AppNotificationManager.Default;
                // Subscribe before Register(): otherwise Windows may launch a new process to
                // handle the activation instead of raising NotificationInvoked here.
                mgr.NotificationInvoked += OnNotificationInvoked;
                mgr.Register();
                _registered = true;
                AppLogger.Info("notify", "AppNotificationManager registered");
            }
            catch (Exception ex)
            {
                _registered = false;
                try { AppNotificationManager.Default.NotificationInvoked -= OnNotificationInvoked; }
                catch (Exception) { }
                AppLogger.Warn("notify", $"Toast registration unavailable: {ex.GetType().Name}");
            }
        }
    }

    private void OnNotificationInvoked(AppNotificationManager sender, AppNotificationActivatedEventArgs args)
    {
        try
        {
            // Invoked on a background thread; the callback marshals to the UI thread itself.
            AppLogger.Info("notify", $"Notification activated (action={GetArgument(args, "action")})");
            _onActivated();
        }
        catch (Exception)
        {
        }
    }

    private static string GetArgument(AppNotificationActivatedEventArgs args, string key)
    {
        try
        {
            return args.Arguments.TryGetValue(key, out var value) ? value : "";
        }
        catch (Exception)
        {
            return "";
        }
    }

    public void Show(string title, string body, bool windowActive)
    {
        if (!_registered || windowActive) return;
        try
        {
            if (!_settings.NotificationsEnabled) return;
            var notification = new AppNotificationBuilder()
                .AddArgument("kind", "fachuan")
                .AddText(title)
                .AddText(body)
                .AddButton(new AppNotificationButton("查看").AddArgument("action", "open"))
                .BuildNotification();
            AppNotificationManager.Default.Show(notification);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("notify", $"Toast show failed: {ex.GetType().Name}");
        }
    }

    public void Dispose()
    {
        lock (_gate)
        {
            if (_disposed) return;
            _disposed = true;
            if (!_registered) return;
            _registered = false;
            try
            {
                AppNotificationManager.Default.NotificationInvoked -= OnNotificationInvoked;
                AppNotificationManager.Default.Unregister();
            }
            catch (Exception)
            {
            }
        }
    }
}
