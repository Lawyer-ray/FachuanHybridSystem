using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.Windows.AppLifecycle;
using Microsoft.Windows.AppNotifications;

namespace Fachuan.Shell;

public partial class App : Application
{
    public static MainWindow? Window { get; private set; }

    /// <summary>Clears the static window reference when the last window closes so it can be collected.</summary>
    public static void ClearWindowReference(MainWindow window)
    {
        if (ReferenceEquals(Window, window)) Window = null;
    }
    private static bool _pendingActivation;
    private static NotificationActivation? _pendingNotificationArgs;
    private static AppLaunchRequest? _initialLaunch;

    /// <summary>Whitelisted command-line flags for the first (non-redirected) launch.</summary>
    public static void SetInitialLaunch(AppLaunchRequest request)
    {
        if (!request.IsEmpty) _initialLaunch = request;
    }

    private static NotificationActivation? ToActivation(AppLaunchRequest request)
    {
        if (!string.IsNullOrEmpty(request.ApprovalId))
        {
            return new NotificationActivation("approval", "open-approval", request.ApprovalId, request.SessionId ?? "", "");
        }
        if (!string.IsNullOrEmpty(request.SessionId))
        {
            return new NotificationActivation("session", "open-session", "", request.SessionId, "");
        }
        return null;
    }

    public App()
    {
        AppLogger.Checkpoint("app_ctor_begin", Program.ElapsedMs);
        InitializeComponent();
        UnhandledException += (_, args) =>
        {
            AppLogger.Error("crash", $"XAML UnhandledException: {args.Message}", args.Exception, includeStack: true);
        };
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        AppLogger.Checkpoint("on_launched_begin", Program.ElapsedMs);
        try
        {
            Window = new MainWindow();
            Window.Activate();
            // Only Activate() returned; the real first frame is logged by WaitForFirstFrameAsync.
            AppLogger.Checkpoint("window_activated", Program.ElapsedMs);
            if (_pendingActivation)
            {
                _pendingActivation = false;
                WindowService.BringToForeground(Window);
            }
            if (_pendingNotificationArgs is { } pendingNotification)
            {
                _pendingNotificationArgs = null;
                Window.HandleLaunchNotification(pendingNotification);
            }
            if (_initialLaunch is { } initialLaunch)
            {
                _initialLaunch = null;
                if (ToActivation(initialLaunch) is { } launchActivation)
                {
                    Window.HandleLaunchNotification(launchActivation);
                }
            }
            // Cold start from a toast: Register() already ran in MainWindow ctor, so read the args
            // now and hand them to the window (it consumes them after login).
            try
            {
                var act = AppInstance.GetCurrent().GetActivatedEventArgs();
                if (act?.Kind == ExtendedActivationKind.AppNotification
                    && act.Data is AppNotificationActivatedEventArgs notificationArgs)
                {
                    Window.HandleLaunchNotification(NotificationFromArgs(notificationArgs));
                }

            }
            catch (Exception ex)
            {
                AppLogger.Warn("notify", $"Launch activation read failed: {ex.GetType().Name}");
            }
        }
        catch (Exception ex)
        {
            AppLogger.Error("app", "OnLaunched error", ex, includeStack: true);
            throw;
        }
    }

    public static void ActivateExistingWindow()
    {
        var window = Window;
        if (window == null) return;
        window.DispatcherQueue?.TryEnqueue(() =>
        {
            WindowService.BringToForeground(window);
            window.SyncActivationState();
        });
    }

    /// <summary>Called when another launch redirects its activation to this instance.</summary>
    public static void HandleRedirectedActivation(AppActivationArguments? args = null)
    {
        if (Window == null)
        {
            // Activation arrived while the window is still being constructed; consume after launch.
            _pendingActivation = true;
            if (args?.Kind == ExtendedActivationKind.AppNotification
                && args.Data is AppNotificationActivatedEventArgs pendingArgs)
            {
                _pendingNotificationArgs = NotificationFromArgs(pendingArgs);
            }
            else if (args?.Kind == ExtendedActivationKind.Launch
                && args.Data is Windows.ApplicationModel.Activation.ILaunchActivatedEventArgs pendingLaunch)
            {
                // Read the forwarded command line synchronously here: the COM proxy is only valid
                // inside the handler (the redirecting process exits right after).
                try
                {
                    _pendingNotificationArgs = ToActivation(
                        LaunchArguments.ParseCommandLine(pendingLaunch.Arguments)) ?? _pendingNotificationArgs;
                }
                catch (Exception ex)
                {
                    AppLogger.Warn("lifecycle", $"Launch arguments parse failed: {ex.GetType().Name}");
                }
            }
            return;
        }
        if (args?.Kind == ExtendedActivationKind.AppNotification
            && args.Data is AppNotificationActivatedEventArgs notificationArgs)
        {
            Window.HandleLaunchNotification(NotificationFromArgs(notificationArgs));
            return;
        }
        if (args?.Kind == ExtendedActivationKind.Launch
            && args.Data is Windows.ApplicationModel.Activation.ILaunchActivatedEventArgs launchArgs)
        {
            // Second instance with command-line flags (--session/--approval): parse the forwarded
            // command line synchronously here, before the redirecting process exits (COM proxy).
            try
            {
                if (ToActivation(LaunchArguments.ParseCommandLine(launchArgs.Arguments)) is { } launchActivation)
                {
                    Window.HandleLaunchNotification(launchActivation);
                    return;
                }
            }
            catch (Exception ex)
            {
                AppLogger.Warn("lifecycle", $"Launch arguments parse failed: {ex.GetType().Name}");
            }
        }
        ActivateExistingWindow();
    }

    private static NotificationActivation NotificationFromArgs(AppNotificationActivatedEventArgs args)
    {
        string Get(string key)
        {
            try { return args.Arguments.TryGetValue(key, out var v) && v != null ? v : ""; }
            catch (Exception) { return ""; }
        }
        string input = "";
        try
        {
            if (args.UserInput != null && args.UserInput.TryGetValue("rejectReason", out var r) && r != null) input = r;
        }
        catch (Exception)
        {
        }
        return new NotificationActivation(Get("kind"), Get("action"), Get("approval_id"), Get("session_id"), input);
    }
}
