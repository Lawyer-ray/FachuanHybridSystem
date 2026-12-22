using System.Diagnostics;
using System.Runtime.InteropServices;
using Fachuan.Core;
using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.Windows.AppLifecycle;

namespace Fachuan.Shell;

public static class Program
{
    // Isolated runs (FACHUAN_DATA_DIR set) use a per-directory key so a dev/test instance can
    // run beside the installed app without stealing its activation redirects.
    private static string SingleInstanceKey => Fachuan.Core.AppPaths.IsIsolated
        ? "top.xlaw.fachuan.dev." + StableHash(Fachuan.Core.AppPaths.DataDirectory)
        : "top.xlaw.fachuan.main";

    private static uint StableHash(string text)
    {
        // FNV-1a (deterministic across processes; string.GetHashCode is randomized per process).
        uint hash = 2166136261;
        foreach (var ch in text)
        {
            hash ^= ch;
            hash *= 16777619;
        }
        return hash;
    }

    /// <summary>Monotonic timestamp captured at the very start of Main (for startup checkpoints).</summary>
    public static long StartupT0 { get; private set; }

    /// <summary>Whitelisted launch flags parsed from Environment.CommandLine before WinUI starts.</summary>
    public static Fachuan.Core.AppLaunchRequest? InitialLaunch { get; set; }

    /// <summary>Settings file load started before Application.Start so it overlaps DXaml init.</summary>
    public static Task<Services.AppSettings>? SettingsTask;

    public static double ElapsedMs => Stopwatch.GetElapsedTime(StartupT0).TotalMilliseconds;

    [STAThread]
    public static void Main(string[] args)
    {
        StartupT0 = Stopwatch.GetTimestamp();
        using var startupActivity = AppDiagnostics.StartStartupActivity();
        AppDomain.CurrentDomain.UnhandledException += (_, e) =>
        {
            var ex = e.ExceptionObject as Exception;
            AppLogger.Error("crash", $"AppDomain unhandled exception (terminating={e.IsTerminating})", ex, includeStack: true);
            if (ex == null && e.ExceptionObject != null)
            {
                AppLogger.Error("crash", $"Non-Exception crash object: {e.ExceptionObject.GetType().FullName}");
            }
            if (e.IsTerminating)
            {
                // Last-resort native notice (no WinUI dependency): tell the user where the crash log
                // went instead of vanishing silently. Best-effort only.
                ShowFatalMessage(
                    $"法穿SI Copilot 遇到严重错误，日志已写入：\n{AppLogger.LogDirectory}\n\n{(ex != null ? $"{ex.GetType().Name}: {ex.Message}" : "未知错误")}");
            }
        };
        TaskScheduler.UnobservedTaskException += (_, e) =>
        {
            AppLogger.Error("crash", "Unobserved task exception", e.Exception, includeStack: true);
            e.SetObserved();
        };

        try
        {
            LogStartupEnvironment();
            // Whitelisted launch flags (--session/--approval) also work on a cold first launch.
            // Kept on Program (not App) so no WinUI type is touched before InitializeComWrappers.
            try { InitialLaunch = LaunchArguments.ParseCommandLine(Environment.CommandLine); }
            catch (Exception) { }
            WinRT.ComWrappersSupport.InitializeComWrappers();

            if (!EnsureSingleInstance())
            {
                return;
            }
            AppLogger.Checkpoint("single_instance_done", ElapsedMs);
            // Start the settings.json read before WinUI initializes so it overlaps DXaml startup.
            SettingsTask = Services.AppSettings.LoadAsync();

            Application.Start(p =>
            {
                _ = p;
                var context = new Microsoft.UI.Dispatching.DispatcherQueueSynchronizationContext(
                    Microsoft.UI.Dispatching.DispatcherQueue.GetForCurrentThread());
                SynchronizationContext.SetSynchronizationContext(context);
                _ = new App();
            });
        }
        catch (Exception ex)
        {
            AppLogger.Error("crash", "Program.Main fatal error", ex, includeStack: true);
            throw;
        }
    }

    private static void LogStartupEnvironment()
    {
        try
        {
            var version = Fachuan.Core.AppVersion.Current(typeof(Program).Assembly).ToString();
            AppLogger.Checkpoint("main_entry", ElapsedMs,
                $"version={version} os={Environment.OSVersion.VersionString} arch={System.Runtime.InteropServices.RuntimeInformation.ProcessArchitecture}");
        }
        catch (Exception)
        {
            // Diagnostics must never block startup.
        }
    }

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool AllowSetForegroundWindow(uint dwProcessId);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    private static int _fatalShown;

    /// <summary>Best-effort native message box for fatal errors (never throws). Shown at most once
    /// per process so a re-entrant crash from the modal loop cannot stack dialogs.</summary>
    internal static void ShowFatalMessage(string text)
    {
        try
        {
            if (!Environment.UserInteractive) return;
            if (Interlocked.Exchange(ref _fatalShown, 1) != 0) return;
            MessageBoxW(IntPtr.Zero, text, "法穿SI Copilot", 0x10);
        }
        catch (Exception)
        {
            // A diagnostic notice must never crash the handler.
        }
    }

    private static bool EnsureSingleInstance()
    {
        AppInstance? primary = null;
        try
        {
            // Subscribe before registering the key so the primary can never miss a redirect that
            // arrives right after registration.
            AppInstance.GetCurrent().Activated += (_, args) => App.HandleRedirectedActivation(args);
            primary = AppInstance.FindOrRegisterForKey(SingleInstanceKey);
            if (primary == null)
            {
                // Extreme race: treat AppLifecycle as unavailable and allow launch.
                return true;
            }
            if (primary.IsCurrent) return true;
        }
        catch (Exception ex)
        {
            // Only registration failure falls back to allowing launch; redirect failures below
            // must still exit (never leave a second primary window behind).
            AppLogger.Warn("lifecycle", $"Single-instance registration skipped: {ex.GetType().Name}");
            return true;
        }

        // Second instance: hand foreground rights to the primary, read our activation args, and
        // redirect them. Any failure here still returns false so the second window never opens.
        try
        {
            try { AllowSetForegroundWindow(primary.ProcessId); } catch (Exception) { }
            // Docs: Register before GetActivatedEventArgs so a toast-launched second process can
            // read its activation args instead of timing out; unregister immediately after so this
            // process never competes with the primary for toast routing.
            var notifyRegistered = false;
            try
            {
                if (Microsoft.Windows.AppNotifications.AppNotificationManager.IsSupported())
                {
                    Microsoft.Windows.AppNotifications.AppNotificationManager.Default.Register();
                    notifyRegistered = true;
                }
            }
            catch (Exception ex)
            {
                AppLogger.Warn("lifecycle", $"Notify pre-register skipped: {ex.GetType().Name}");
            }
            Microsoft.Windows.AppLifecycle.AppActivationArguments activationArgs;
            try
            {
                activationArgs = AppInstance.GetCurrent().GetActivatedEventArgs();
            }
            finally
            {
                if (notifyRegistered)
                {
                    try { Microsoft.Windows.AppNotifications.AppNotificationManager.Default.Unregister(); }
                    catch (Exception ex) { AppLogger.Warn("lifecycle", $"Notify pre-unregister failed: {ex.GetType().Name}"); }
                }
            }
            // Official pattern: never block the STA thread directly on the WinRT async action; run
            // the redirect on a worker and wait with a bounded timeout so a wedged primary cannot
            // hang the second launch forever.
            var redirect = Task.Run(() => primary.RedirectActivationToAsync(activationArgs).AsTask());
            if (!redirect.Wait(TimeSpan.FromSeconds(5)))
            {
                AppLogger.Warn("lifecycle", "RedirectActivationToAsync timed out");
            }
        }
        catch (Exception ex)
        {
            var root = ex.GetBaseException();
            AppLogger.Warn("lifecycle", $"Redirect failed (second instance exits): {root.GetType().Name}: {root.Message}");
        }
        return false;
    }
}
