using System.Diagnostics;
using System.Runtime.InteropServices;
using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.Windows.AppLifecycle;

namespace Fachuan.Shell;

public static class Program
{
    private const string SingleInstanceKey = "top.xlaw.fachuan.main";

    /// <summary>Monotonic timestamp captured at the very start of Main (for startup checkpoints).</summary>
    public static long StartupT0 { get; private set; }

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
            if (e.IsTerminating && Environment.UserInteractive)
            {
                // Last-resort native notice (no WinUI dependency): tell the user where the crash log
                // went instead of vanishing silently. Best-effort only.
                try
                {
                    MessageBoxW(IntPtr.Zero,
                        $"法穿SI Copilot 遇到严重错误，日志已写入：\n{AppLogger.LogDirectory}\n\n{(ex != null ? $"{ex.GetType().Name}: {ex.Message}" : "未知错误")}",
                        "法穿SI Copilot", 0x10);
                }
                catch (Exception)
                {
                    // A diagnostic notice must never crash the crash handler.
                }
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
            WinRT.ComWrappersSupport.InitializeComWrappers();

            if (!EnsureSingleInstance())
            {
                return;
            }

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

    private static bool EnsureSingleInstance()
    {
        try
        {
            var mainInstance = AppInstance.FindOrRegisterForKey(SingleInstanceKey);
            if (!mainInstance.IsCurrent)
            {
                // The second launch still holds foreground rights: hand them to the primary so
                // its SetForegroundWindow succeeds instead of only flashing the taskbar.
                try { AllowSetForegroundWindow(mainInstance.ProcessId); } catch (Exception) { }
                // Official pattern: never block the STA thread directly on the WinRT async action;
                // run the redirect on a worker and wait with a bounded timeout so a wedged primary
                // instance cannot hang the second launch forever.
                // Docs: Register before GetActivatedEventArgs so a toast-launched second process
                // can read its activation args instead of timing out. Unregister immediately after
                // reading so this process never competes with the primary for toast routing.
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
                var redirect = Task.Run(() => mainInstance.RedirectActivationToAsync(activationArgs).AsTask());
                if (!redirect.Wait(TimeSpan.FromSeconds(5)))
                {
                    AppLogger.Warn("lifecycle", "RedirectActivationToAsync timed out");
                }
                return false;
            }
            mainInstance.Activated += (_, args) => App.HandleRedirectedActivation(args);
            return true;
        }
        catch (Exception ex)
        {
            // Fall back to allowing launch if AppLifecycle registration is unavailable.
            AppLogger.Warn("lifecycle", $"Single-instance registration skipped: {ex.GetType().Name}");
            return true;
        }
    }
}
