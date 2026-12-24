using Fachuan.Core;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Input;
using Windows.System;

namespace Fachuan.Shell.Services;

/// <summary>
/// Attaches the shared <see cref="ImeGuard"/> to a dialog TextBox so an IME-confirming Enter/Escape
/// (VK_PROCESSKEY 229, active composition, or the 80ms trailing window after composition end) never
/// triggers the ContentDialog's default button or closes it. Runs in KeyDown (after the TextBox's
/// class handling), never PreviewKeyDown, and only marks IME-sensitive keys as handled.
/// </summary>
internal static class ImeDialogGuard
{
    public static void Attach(TextBox box)
    {
        var guard = new ImeGuard();
        static long Now() => Environment.TickCount64;
        box.TextCompositionStarted += (_, _) => guard.OnStarted();
        box.TextCompositionEnded += (_, _) => guard.OnEnded(Now());
        box.LostFocus += (_, _) => guard.OnLostFocus(Now());
        box.KeyDown += (_, e) =>
        {
            // Only swallow keys that could confirm/close the dialog (Enter/Escape) or the IME
            // process key itself; Tab/arrows/Backspace during composition must still work.
            var isProcessKey = (int)e.Key == ImeGuard.VkProcessKey || (int)e.OriginalKey == ImeGuard.VkProcessKey;
            var sensitive = e.Key is VirtualKey.Enter or VirtualKey.Escape;
            if (isProcessKey || (sensitive && guard.ShouldIgnoreKey(Now(), (int)e.Key, (int)e.OriginalKey, sensitive)))
            {
                e.Handled = true;
            }
        };
    }
}
