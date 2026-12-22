using Microsoft.UI.Dispatching;

namespace Fachuan.Shell.Services;

/// <summary>
/// Guards callbacks that WinUI dispatches outside Application.UnhandledException: exceptions
/// thrown from a DispatcherQueue callback or a DispatcherQueueTimer.Tick terminate the process
/// without reaching XAML's unhandled handler (and therefore without a log line). Everything that
/// runs on those paths funnels through <see cref="Guard"/>. Pattern inspired by Zinc's Ui.cs.
/// </summary>
internal static class Ui
{
    public static void Guard(string where, Action work)
    {
        try
        {
            work();
        }
        catch (Exception ex)
        {
            AppLogger.Error("ui-callback", $"survived {where}", ex, includeStack: true);
        }
    }

    public static bool SafeEnqueue(this DispatcherQueue queue, Action work) =>
        queue.TryEnqueue(() => Guard("queued", work));

    public static bool SafeEnqueue(this DispatcherQueue queue, DispatcherQueuePriority priority, Action work) =>
        queue.TryEnqueue(priority, () => Guard("queued", work));

    /// <summary>Wires a guarded Tick handler. The timer itself must be kept in a field (a timer
    /// referenced only by a local is collected and silently stops firing).</summary>
    public static void OnTick(this DispatcherQueueTimer timer, Action<DispatcherQueueTimer> tick) =>
        timer.Tick += (_, _) => Guard("tick", () => tick(timer));
}
