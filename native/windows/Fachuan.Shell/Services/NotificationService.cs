using Microsoft.Windows.AppNotifications;
using Microsoft.Windows.AppNotifications.Builder;

namespace Fachuan.Shell.Services;

/// <summary>Activation payload parsed from a toast click (arguments + optional user input).</summary>
public sealed record NotificationActivation(
    string Kind, string Action, string ApprovalId, string SessionId, string Input);

/// <summary>
/// Native Windows Toast notifications via Windows App SDK <see cref="AppNotificationManager"/>.
/// Fires only when the window is in the background and notifications are enabled in settings
/// (e.g., AI reply completed or a high-risk tool requires lawyer approval).
/// Degrades silently on unpackaged environments where notification registration is unavailable.
/// </summary>
public sealed class NotificationService : IDisposable
{
    private const string ApprovalGroup = Fachuan.Core.ToastIdentity.ApprovalGroup;
    private const string ChatGroup = Fachuan.Core.ToastIdentity.ChatGroup;

    private readonly AppSettings _settings;
    private readonly Action<NotificationActivation> _onActivated;
    private Action<string, string, NotificationActivation>? _balloonFallback;
    private readonly object _gate = new();
    private bool _registered;
    private bool _disposed;
    private bool _loggedFirstShow;
    private static NotificationService? _active;

    public NotificationService(AppSettings settings, Action<NotificationActivation> onActivated)
    {
        _settings = settings;
        _onActivated = onActivated;
    }

    /// <summary>
    /// Optional fallback when the Windows notification platform is unavailable or disabled:
    /// shows a tray balloon instead of silently dropping background completion/approval alerts.
    /// </summary>
    public void SetBalloonFallback(Action<string, string, NotificationActivation>? showBalloon)
    {
        _balloonFallback = showBalloon;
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
                _active = this;
                AppDomain.CurrentDomain.ProcessExit += OnProcessExit;
                // 25H2 (#6821): Register/Show/Setting can all look fine while Shell never displays it;
                // log setting + OS build so a field report can tell "not registered" from "delivered but hidden".
                AppLogger.Info("notify", $"AppNotificationManager registered (setting={mgr.Setting}, build={Environment.OSVersion.Version.Build})");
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
            // Invoked on a background thread: read the payload here, the consumer marshals to UI.
            var activation = ReadActivation(args);
            AppLogger.Info("notify", $"Notification activated (kind={activation.Kind} action={activation.Action})");
            _onActivated(activation);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("notify", $"Notification activation failed: {ex.GetType().Name}");
        }
    }

    private static NotificationActivation ReadActivation(AppNotificationActivatedEventArgs args)
    {
        var input = "";
        try
        {
            if (args.UserInput != null && args.UserInput.TryGetValue("rejectReason", out var value) && value != null)
            {
                input = value;
            }
        }
        catch (Exception)
        {
        }
        return new NotificationActivation(
            GetArgument(args, "kind"),
            GetArgument(args, "action"),
            GetArgument(args, "approval_id"),
            GetArgument(args, "session_id"),
            input);
    }

    private static string GetArgument(AppNotificationActivatedEventArgs args, string key)
    {
        try
        {
            return args.Arguments.TryGetValue(key, out var value) && value != null ? value : "";
        }
        catch (Exception)
        {
            return "";
        }
    }

    public void Show(string title, string body, bool windowActive,
        string kind = "chat", string action = "open", string approvalId = "", string sessionId = "")
    {
        if (windowActive) return;
        var activation = new NotificationActivation(kind, action, approvalId, sessionId, "");
        if (!_registered)
        {
            if (_settings.NotificationsEnabled) TryBalloon(title, body, "not registered", activation);
            return;
        }
        try
        {
            if (!_settings.NotificationsEnabled) return;
            if (AppNotificationManager.Default.Setting != AppNotificationSetting.Enabled)
            {
                AppLogger.Info("notify", $"Toast skipped: system setting={AppNotificationManager.Default.Setting}");
                TryBalloon(title, body, "system setting disabled", activation);
                return;
            }
            var isApproval = kind == "approval";
            // Per-session/approval tag: a fixed tag makes a second session's completion replace the
            // first toast in the notification center (WASDK caps tags at 16 chars).
            var tag = isApproval
                ? Fachuan.Core.ToastIdentity.ApprovalTag(approvalId)
                : Fachuan.Core.ToastIdentity.ChatTag(sessionId);
            var builder = new AppNotificationBuilder()
                .AddArgument("kind", kind)
                .AddArgument("action", action)
                .AddArgument("approval_id", approvalId)
                .AddArgument("session_id", sessionId)
                .SetTag(tag)
                .SetGroup(isApproval ? ApprovalGroup : ChatGroup)
                .AddText(title)
                .AddText(body)
                // Buttons return only their own arguments: repeat the body payload so clicking
                // "查看审批" still carries kind/approval_id/session_id.
                .AddButton(new AppNotificationButton(isApproval ? "查看审批" : "查看")
                    .AddArgument("kind", kind)
                    .AddArgument("action", action)
                    .AddArgument("approval_id", approvalId)
                    .AddArgument("session_id", sessionId));
            // Brand avatar (Android-style circle) for unpackaged toasts; best-effort if asset missing.
            try
            {
                var logo = Path.Combine(AppContext.BaseDirectory, "Assets", "FachuanMark.png");
                if (File.Exists(logo))
                {
                    builder.SetAppLogoOverride(new Uri(logo), AppNotificationImageCrop.Circle);
                }
            }
            catch (Exception)
            {
            }
            var notification = builder.BuildNotification();
            // Toasts are time-sensitive: don't leave stale approvals/replies in the notification center.
            try
            {
                if (isApproval)
                {
                    notification.ExpiresOnReboot = true;
                }
                else
                {
                    notification.Expiration = DateTimeOffset.Now.AddMinutes(30);
                }
            }
            catch (Exception)
            {
                // Expiration metadata is best-effort.
            }
            AppNotificationManager.Default.Show(notification);
            // Read Id in its own try: if the toast was actually delivered and only the Id read
            // throws, falling back to a balloon would double-notify.
            try
            {
                if (notification.Id == 0)
                {
                    AppLogger.Warn("notify", "Toast not shown (Id=0; elevated session or OS notifications disabled)");
                }
                else if (!_loggedFirstShow)
                {
                    _loggedFirstShow = true; // one per process so streaming turns don't spam the log
                    AppLogger.Info("notify", $"First toast accepted by platform (id={notification.Id}, kind={kind}); if nothing appears on build 26100/26200 see WindowsAppSDK #6821");
                }
            }
            catch (Exception ex)
            {
                AppLogger.Warn("notify", $"Toast Id read failed: {ex.GetType().Name}");
            }
        }
        catch (Exception ex)
        {
            AppLogger.Warn("notify", $"Toast show failed: {ex.GetType().Name}");
            TryBalloon(title, body, "show failed", activation);
        }
    }

    private void TryBalloon(string title, string body, string reason, NotificationActivation activation)
    {
        var fallback = _balloonFallback;
        if (fallback == null) return;
        try
        {
            AppLogger.Info("notify", $"Toast fallback to tray balloon ({reason})");
            fallback(title, body, activation);
        }
        catch (Exception ex)
        {
            AppLogger.Warn("notify", $"Balloon fallback failed: {ex.GetType().Name}");
        }
    }

    /// <summary>Removes all approval toasts (every per-approval tag) by group.</summary>
    public void RemoveApprovalToast() => _ = SafeRemoveByGroupAsync(ApprovalGroup);

    /// <summary>Removes chat completion toasts (all per-session tags) once the user is back.</summary>
    public void RemoveChatToasts() => _ = SafeRemoveByGroupAsync(ChatGroup);

    private static async Task SafeRemoveByGroupAsync(string group)
    {
        try
        {
            await AppNotificationManager.Default.RemoveByGroupAsync(group);
        }
        catch (Exception)
        {
            // Best-effort cleanup.
        }
    }

    private static void OnProcessExit(object? sender, EventArgs e)
    {
        // Fail-safe unregister on abnormal exit paths that never reach MainWindow.Closed.
        try { _active?.Dispose(); } catch (Exception) { }
    }

    public enum SystemNotificationState { Unknown, Unsupported, Disabled, DisabledByPolicy, Enabled }

    /// <summary>
    /// Current Windows notification state for this app (so Settings can explain why toasts are
    /// silent when the OS-level toggle is off). Never throws.
    /// </summary>
    public static SystemNotificationState GetSystemNotificationState()
    {
        try
        {
            if (!AppNotificationManager.IsSupported()) return SystemNotificationState.Unsupported;
            return AppNotificationManager.Default.Setting switch
            {
                AppNotificationSetting.Enabled => SystemNotificationState.Enabled,
                AppNotificationSetting.Unsupported => SystemNotificationState.Unsupported,
                AppNotificationSetting.DisabledByGroupPolicy => SystemNotificationState.DisabledByPolicy,
                // DisabledByManifest only applies to packaged apps; treat as a plain disabled state.
                AppNotificationSetting.DisabledByManifest => SystemNotificationState.Disabled,
                AppNotificationSetting.DisabledForApplication or AppNotificationSetting.DisabledForUser
                    => SystemNotificationState.Disabled,
                _ => SystemNotificationState.Unknown,
            };
        }
        catch (Exception)
        {
            return SystemNotificationState.Unknown;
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
            if (ReferenceEquals(_active, this)) _active = null;
            try { AppDomain.CurrentDomain.ProcessExit -= OnProcessExit; } catch (Exception) { }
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
