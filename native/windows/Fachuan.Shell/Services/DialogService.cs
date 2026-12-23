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
    private ContentDialog? _activeDialog;
    private volatile bool _disposed;

    public DialogService(FrameworkElement root)
    {
        _root = root;
        // Runtime OS theme changes (e.g. auto dark mode at sunset) must also repaint an open
        // dialog; RequestedTheme was snapped to ActualTheme at show time.
        _root.ActualThemeChanged += OnRootActualThemeChanged;
    }

    private void OnRootActualThemeChanged(FrameworkElement sender, object args)
    {
        try
        {
            if (_activeDialog is { } dialog) dialog.RequestedTheme = _root.ActualTheme;
        }
        catch (Exception)
        {
        }
    }

    /// <summary>True while a dialog is displayed or queued behind the semaphore.</summary>
    public bool HasOpenDialog => !_disposed && _gate.CurrentCount == 0;

    public async Task<ContentDialogResult> ShowAsync(ContentDialog dialog, Action? focusFallback = null)
    {
        if (_disposed) return ContentDialogResult.None;
        await _gate.WaitAsync();
        if (_disposed)
        {
            // Dispose raced the wait: never touch XAML on a dying window, just release the gate.
            _gate.Release();
            return ContentDialogResult.None;
        }
        object? previousFocus = null;
        var dialogAttempted = false;
        try
        {
            if (_root.XamlRoot == null) return ContentDialogResult.None;
            previousFocus = FocusManager.GetFocusedElement(_root.XamlRoot);
            dialog.XamlRoot = _root.XamlRoot;
            dialog.RequestedTheme = _root.ActualTheme;
            _activeDialog = dialog;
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
            if (ReferenceEquals(_activeDialog, dialog)) _activeDialog = null;
            if (dialogAttempted)
            {
                var restored = false;
                try
                {
                    // Focusable targets include non-Control FrameworkElements (e.g. WebView2); only
                    // Controls expose IsEnabled, so check it for Controls and focus the element.
                    if (previousFocus is FrameworkElement fe
                        && fe.IsLoaded && fe.Visibility == Visibility.Visible
                        && (previousFocus is not Control control || control.IsEnabled))
                    {
                        restored = fe.Focus(FocusState.Programmatic);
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

    public void Dispose()
    {
        if (_disposed) return;
        _disposed = true;
        try { _root.ActualThemeChanged -= OnRootActualThemeChanged; } catch (Exception) { }
        // Deliberately NOT disposed: SemaphoreSlim has no unmanaged resources here (no
        // AvailableWaitHandle), and disposing it while a dialog is open makes the pending
        // ShowAsync finally Release() throw ObjectDisposedException (measured).
    }
}
