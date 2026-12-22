using System.Runtime.InteropServices;
using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;
using Microsoft.Windows.AppLifecycle;

namespace Fachuan.Shell;

public static class Program
{
    private const string SingleInstanceKey = "top.xlaw.fachuan.main";

    [STAThread]
    public static void Main(string[] args)
    {
        AppDomain.CurrentDomain.UnhandledException += (_, e) =>
        {
            var ex = e.ExceptionObject as Exception;
            AppLogger.Error("crash", $"AppDomain unhandled exception (terminating={e.IsTerminating})", ex, includeStack: true);
            if (ex == null && e.ExceptionObject != null)
            {
                AppLogger.Error("crash", $"Non-Exception crash object: {e.ExceptionObject.GetType().FullName}");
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
            var version = typeof(Program).Assembly.GetName().Version?.ToString() ?? "unknown";
            AppLogger.Info("app", $"Fachuan.Shell {version} starting on {Environment.OSVersion.VersionString} ({System.Runtime.InteropServices.RuntimeInformation.ProcessArchitecture})");
        }
        catch (Exception)
        {
            // Diagnostics must never block startup.
        }
    }

    [DllImport("user32.dll")]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool AllowSetForegroundWindow(uint dwProcessId);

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
                var activationArgs = AppInstance.GetCurrent().GetActivatedEventArgs();
                var redirect = Task.Run(() => mainInstance.RedirectActivationToAsync(activationArgs).AsTask());
                if (!redirect.Wait(TimeSpan.FromSeconds(5)))
                {
                    AppLogger.Warn("lifecycle", "RedirectActivationToAsync timed out");
                }
                return false;
            }
            mainInstance.Activated += (_, _) => App.HandleRedirectedActivation();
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
