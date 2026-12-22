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
            AppLogger.Error("crash", "AppDomain unhandled exception", e.ExceptionObject as Exception);
        };
        TaskScheduler.UnobservedTaskException += (_, e) =>
        {
            AppLogger.Error("crash", "Unobserved task exception", e.Exception);
            e.SetObserved();
        };

        try
        {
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
            AppLogger.Error("crash", "Program.Main fatal error", ex);
            throw;
        }
    }

    private static bool EnsureSingleInstance()
    {
        try
        {
            var mainInstance = AppInstance.FindOrRegisterForKey(SingleInstanceKey);
            if (!mainInstance.IsCurrent)
            {
                var activationArgs = AppInstance.GetCurrent().GetActivatedEventArgs();
                mainInstance.RedirectActivationToAsync(activationArgs).AsTask().GetAwaiter().GetResult();
                return false;
            }
            mainInstance.Activated += (_, _) => App.ActivateExistingWindow();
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
