using Microsoft.UI.Xaml;

namespace Fachuan.Shell;

public partial class App : Application
{
    public static MainWindow? Window { get; private set; }

    private static void Log(string message)
    {
        try
        {
            var dir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "top.xlaw.fachuan");
            Directory.CreateDirectory(dir);
            File.AppendAllText(Path.Combine(dir, "shell-crash.log"),
                $"[{DateTime.Now:HH:mm:ss}] {message}\n");
        }
        catch (Exception)
        {
        }
    }

    public App()
    {
        Log("App ctor begin");
        InitializeComponent();
        Log("App InitializeComponent done");
        UnhandledException += (_, args) =>
        {
            Log($"UnhandledException: {args.Message}\n{args.Exception}");
        };
    }

    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        Log("OnLaunched begin");
        try
        {
            Window = new MainWindow();
            Log("MainWindow constructed");
            Window.Activate();
            Log("MainWindow activated");
        }
        catch (Exception e)
        {
            Log($"OnLaunched error: {e}");
            throw;
        }
    }
}
