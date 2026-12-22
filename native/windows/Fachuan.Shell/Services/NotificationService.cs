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
    private bool _registered;

    public NotificationService(AppSettings settings, Action onActivated)
    {
        _settings = settings;
        _onActivated = onActivated;
    }

    /// <summary>
    /// Register asynchronously off the UI startup critical path.
    /// Unpackaged WinUI 3 apps can block or fail if <see cref="AppNotificationManager.Register"/>
    /// is invoked synchronously inside <c>MainWindow</c> construction.
    /// </summary>
    public void InitializeAsync()
    {
        _ = Task.Run(TryRegister);
    }

    private void TryRegister()
    {
        try
        {
            var mgr = AppNotificationManager.Default;
            mgr.NotificationInvoked += OnNotificationInvoked;
            mgr.Register();
            _registered = true;
            AppLogger.Info("notify", "AppNotificationManager registered");
        }
        catch (Exception ex)
        {
            _registered = false;
            AppLogger.Warn("notify", $"Toast registration unavailable: {ex.GetType().Name}");
        }
    }

    private void OnNotificationInvoked(AppNotificationManager sender, AppNotificationActivatedEventArgs args)
    {
        try
        {
            _onActivated();
        }
        catch (Exception)
        {
        }
    }

    public void Show(string title, string body, bool windowActive)
    {
        if (!_registered || !_settings.NotificationsEnabled || windowActive) return;
        try
        {
            var notification = new AppNotificationBuilder()
                .AddText(title)
                .AddText(body)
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
        if (!_registered) return;
        try
        {
            AppNotificationManager.Default.NotificationInvoked -= OnNotificationInvoked;
            AppNotificationManager.Default.Unregister();
        }
        catch (Exception)
        {
        }
        _registered = false;
    }
}
