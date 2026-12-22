using Fachuan.Shell.Services;
using Microsoft.UI.Xaml;

namespace Fachuan.Shell;

public partial class App : Application
{
    public static MainWindow? Window { get; private set; }
    private static bool _pendingActivation;

    public App()
    {
        AppLogger.Info("app", "App ctor begin");
        InitializeComponent();
        UnhandledException += (_, args) =>
        {
            AppLogger.Error("crash", $"XAML UnhandledException: {args.Message}", args.Exception, includeStack: true);
        };
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        AppLogger.Info("app", "OnLaunched begin");
        try
        {
            Window = new MainWindow();
            Window.Activate();
            AppLogger.Info("app", "MainWindow activated");
            if (_pendingActivation)
            {
                _pendingActivation = false;
                WindowService.BringToForeground(Window);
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
        window.DispatcherQueue?.TryEnqueue(() => WindowService.BringToForeground(window));
    }

    /// <summary>Called when another launch redirects its activation to this instance.</summary>
    public static void HandleRedirectedActivation()
    {
        if (Window == null)
        {
            // Activation arrived while the window is still being constructed; consume after launch.
            _pendingActivation = true;
            return;
        }
        ActivateExistingWindow();
    }
}
