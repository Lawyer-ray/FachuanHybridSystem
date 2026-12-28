using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.Windows.AppLifecycle;
using Microsoft.Windows.AppNotifications;

namespace Fachuan.Shell;

public partial class App : Application
{
    public static MainWindow? Window { get; private set; }

    private static int _exitWatchdogArmed;
    private static System.Threading.Timer? _exitWatchdogTimer;

    /// <summary>
    /// Last-resort exit watchdog: armed only once we are actually exiting (never when hiding to
    /// the tray). Forces Environment.Exit if WinUI/WebView2/native cleanup wedges the shutdown.
    /// The timer is kept in a static field: a local Timer would be collected before it fires.
    /// </summary>
    public static void BeginExitWatchdog(TimeSpan timeout)
    {
        if (Volatile.Read(ref _exitWatchdogArmed) != 0) return;
        if (Interlocked.Exchange(ref _exitWatchdogArmed, 1) != 0) return;
        try
        {
            _exitWatchdogTimer = new System.Threading.Timer(_ =>
            {
                try { AppLogger.Warn("app", "Exit watchdog fired; forcing process exit"); } catch (Exception) { }
                // Hard exit: process teardown is wedged (WebView2/native cleanup); don't wait for
                // finalizers/ProcessExit handlers (which may be what is hanging).
                Environment.Exit(0);
            }, null, timeout, Timeout.InfiniteTimeSpan);
        }
        catch (Exception)
        {
            Volatile.Write(ref _exitWatchdogArmed, 0); // timer failed: allow a later arm attempt
        }
    }

    /// <summary>Clears the static window reference when the last window closes so it can be collected.</summary>
    public static void ClearWindowReference(MainWindow window)
    {
        if (ReferenceEquals(Window, window)) Window = null;
    }
    private static bool _pendingActivation;
    private static NotificationActivation? _pendingNotificationArgs;
    // fachuan:// link that arrived before the window existed: consumed right after it is created.
    private static string? _pendingDeepLink;

    /// <summary>
    /// Hands one parsed command line to the window. A fachuan:// deep link wins; otherwise the
    /// --approval / --session whitelist applies. Returns false when the command line carried nothing
    /// usable (the caller then just brings the existing window forward).
    /// </summary>
    private static bool ApplyLaunchRequest(MainWindow window, AppLaunchRequest request)
    {
        if (!string.IsNullOrEmpty(request.DeepLink))
        {
            window.HandleDeepLink(request.DeepLink!);
            return true;
        }
        if (ToActivation(request) is { } launchActivation)
        {
            window.HandleLaunchNotification(launchActivation);
            return true;
        }
        return false;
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
            // One log line per breadcrumb: LogRedaction folds newlines into spaces, so a single
            // concatenated message would be unreadable.
            foreach (var crumb in AppLogger.DumpBreadcrumbs().Split('\n', StringSplitOptions.RemoveEmptyEntries))
            {
                AppLogger.Error("crash", "recent action: " + crumb);
            }
            // Do not set args.Handled (the process is expected to terminate); show the log path
            // with a native message box when interactive so the user knows where to look.
            Program.ShowFatalMessage(
                $"法穿SI Copilot 遇到严重错误，日志已写入：\n{AppLogger.LogDirectory}\n\n{args.Message}");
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
            if (_pendingDeepLink is { } pendingDeepLink)
            {
                _pendingDeepLink = null;
                Window.HandleDeepLink(pendingDeepLink);
            }
            if (Program.InitialLaunch is { } initialLaunch)
            {
                Program.InitialLaunch = null;
                ApplyLaunchRequest(Window, initialLaunch);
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
        window.DispatcherQueue?.SafeEnqueue(() =>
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
                // inside the handler (the redirecting process exits right after). Keep an already
                // queued AppNotification activation (higher priority) instead of overwriting it.
                try
                {
                    var request = LaunchArguments.ParseCommandLine(pendingLaunch.Arguments);
                    if (!string.IsNullOrEmpty(request.DeepLink))
                    {
                        // Keep an already queued AppNotification activation (higher priority).
                        _pendingDeepLink ??= request.DeepLink;
                    }
                    else
                    {
                        var launchActivation = ToActivation(request);
                        if (launchActivation != null && _pendingNotificationArgs == null) _pendingNotificationArgs = launchActivation;
                    }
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
                if (ApplyLaunchRequest(Window, LaunchArguments.ParseCommandLine(launchArgs.Arguments)))
                {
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
