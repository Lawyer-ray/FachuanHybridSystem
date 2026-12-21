using Microsoft.UI.Xaml;

namespace Fachuan.Shell;

public static class Program
{
    [STAThread]
    public static void Main(string[] args)
    {
        try
        {
            WinRT.ComWrappersSupport.InitializeComWrappers();
            Application.Start(p =>
            {
                var context = new Microsoft.UI.Dispatching.DispatcherQueueSynchronizationContext(
                    Microsoft.UI.Dispatching.DispatcherQueue.GetForCurrentThread());
                System.Threading.SynchronizationContext.SetSynchronizationContext(context);
                _ = new App();
            });
        }
        catch (Exception e)
        {
            try
            {
                var dir = Path.Combine(
                    Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                    "top.xlaw.fachuan");
                Directory.CreateDirectory(dir);
                File.AppendAllText(Path.Combine(dir, "shell-crash.log"),
                    $"[{DateTime.Now:HH:mm:ss}] Program.Main error: {e}\n");
            }
            catch (Exception)
            {
            }
            throw;
        }
    }
}
