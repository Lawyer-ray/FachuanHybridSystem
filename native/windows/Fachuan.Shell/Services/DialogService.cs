using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;

namespace Fachuan.Shell.Services;

/// <summary>
/// Serializes all <see cref="ContentDialog"/> displays through a <see cref="SemaphoreSlim"/>.
/// WinUI 3 throws COMException if two ContentDialogs open concurrently (e.g., an approval
/// request arriving while Settings or a Question dialog is open). Queuing prevents crashes
/// and automatically syncs each dialog's RequestedTheme with the main window.
/// </summary>
public sealed class DialogService : IDisposable
{
    private readonly FrameworkElement _root;
    private readonly SemaphoreSlim _gate = new(1, 1);

    public DialogService(FrameworkElement root)
    {
        _root = root;
    }

    public async Task<ContentDialogResult> ShowAsync(ContentDialog dialog)
    {
        await _gate.WaitAsync();
        try
        {
            if (_root.XamlRoot == null) return ContentDialogResult.None;
            dialog.XamlRoot = _root.XamlRoot;
            dialog.RequestedTheme = _root.ActualTheme;
            return await dialog.ShowAsync();
        }
        catch (Exception ex)
        {
            AppLogger.Warn("dialog", $"ContentDialog failed: {ex.GetType().Name}");
            return ContentDialogResult.None;
        }
        finally
        {
            _gate.Release();
        }
    }

    public void Dispose() => _gate.Dispose();
}
