using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;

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

    /// <summary>True while a dialog is displayed or queued behind the semaphore.</summary>
    public bool HasOpenDialog => _gate.CurrentCount == 0;

    public async Task<ContentDialogResult> ShowAsync(ContentDialog dialog, Action? focusFallback = null)
    {
        await _gate.WaitAsync();
        object? previousFocus = null;
        var dialogAttempted = false;
        try
        {
            if (_root.XamlRoot == null) return ContentDialogResult.None;
            previousFocus = FocusManager.GetFocusedElement(_root.XamlRoot);
            dialog.XamlRoot = _root.XamlRoot;
            dialog.RequestedTheme = _root.ActualTheme;
            dialogAttempted = true;
            return await dialog.ShowAsync();
        }
        catch (Exception ex)
        {
            AppLogger.Warn("dialog", $"ContentDialog failed: {ex.GetType().Name}");
            return ContentDialogResult.None;
        }
        finally
        {
            // WinUI restores focus to the pre-dialog element only if it still exists; theme changes
            // inside Settings rebuild the message list, so restore explicitly or use the fallback.
            if (dialogAttempted)
            {
                var restored = false;
                try
                {
                    if (previousFocus is Control control && control.IsLoaded
                        && control.IsEnabled && control.Visibility == Visibility.Visible)
                    {
                        restored = control.Focus(FocusState.Programmatic);
                    }
                }
                catch (Exception)
                {
                }
                if (!restored)
                {
                    try { focusFallback?.Invoke(); } catch (Exception) { }
                }
            }
            _gate.Release();
        }
    }

    public void Dispose() => _gate.Dispose();
}
