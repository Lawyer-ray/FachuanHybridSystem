using System.Runtime.InteropServices;

namespace Fachuan.Shell;

/// <summary>
/// Win32 ITaskbarList3 wrapper: shows the Windows taskbar button progress state
/// (TBPF_INDETERMINATE = the spinner you also see in Explorer during file copies).
/// WinUI 3 / Windows App SDK has no taskbar progress API, so this uses the same
/// COM interface every Win11 app (Explorer, Edge, Terminal) uses.
/// </summary>
public static class TaskbarProgress
{
    private const int TBPF_NOPROGRESS = 0x0;
    private const int TBPF_INDETERMINATE = 0x1;
    private const int TBPF_NORMAL = 0x2;
    private const int TBPF_ERROR = 0x4;
    private const int TBPF_PAUSED = 0x8;

    [ComImport, Guid("ea1afb91-9e28-4b86-90e9-9e9f8a5eefaf"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface ITaskbarList3
    {
        // ITaskbarList
        void HrInit();
        void AddTab(IntPtr hwnd);
        void DeleteTab(IntPtr hwnd);
        void ActivateTab(IntPtr hwnd);
        void SetActiveAlt(IntPtr hwnd);
        // ITaskbarList2
        void MarkFullscreenWindow(IntPtr hwnd, [MarshalAs(UnmanagedType.Bool)] bool fFullscreen);
        // ITaskbarList3
        void SetProgressValue(IntPtr hwnd, ulong ullCompleted, ulong ullTotal);
        void SetProgressState(IntPtr hwnd, int tbpFlags);
        void RegisterTab(IntPtr hwndTab, IntPtr hwndMDI);
        void UnregisterTab(IntPtr hwndTab);
        void SetTabOrder(IntPtr hwndTab, IntPtr hwndInsertBefore);
        void SetTabActive(IntPtr hwndTab, IntPtr hwndInsertBefore, uint dwReserved);
        void ThumbBarAddButtons(IntPtr hwnd, uint cButtons, IntPtr pButtons);
        void ThumbBarUpdateButtons(IntPtr hwnd, uint cButtons, IntPtr pButtons);
        void ThumbBarSetImageList(IntPtr hwnd, IntPtr himl);
        void SetOverlayIcon(IntPtr hwnd, IntPtr hIcon, [MarshalAs(UnmanagedType.LPWStr)] string pszDescription);
        void SetThumbnailTooltip(IntPtr hwnd, [MarshalAs(UnmanagedType.LPWStr)] string pszTip);
        void SetThumbnailClip(IntPtr hwnd, IntPtr prcClip);
    }

    [ComImport, Guid("56FDF344-FD6D-11d0-958A-006097C9A090"), ClassInterface(ClassInterfaceType.None)]
    private class TaskbarList { }

    private static ITaskbarList3? _list;
    private static readonly object Gate = new();

    private static ITaskbarList3? GetList()
    {
        lock (Gate)
        {
            if (_list != null) return _list;
            try
            {
                var list = (ITaskbarList3)new TaskbarList();
                list.HrInit();
                _list = list;
            }
            catch (Exception)
            {
                _list = null;
            }
            return _list;
        }
    }

    private static IntPtr Hwnd(Microsoft.UI.Xaml.Window window)
    {
        try
        {
            return WinRT.Interop.WindowNative.GetWindowHandle(window);
        }
        catch (Exception)
        {
            return IntPtr.Zero;
        }
    }

    /// <summary>Indeterminate spinner (streaming) or none.</summary>
    public static void SetIndeterminate(Microsoft.UI.Xaml.Window window, bool on)
    {
        try
        {
            var hwnd = Hwnd(window);
            var list = GetList();
            if (hwnd == IntPtr.Zero || list == null) return;
            list.SetProgressState(hwnd, on ? TBPF_INDETERMINATE : TBPF_NOPROGRESS);
        }
        catch (Exception)
        {
            // taskbar progress is cosmetic
        }
    }

    /// <summary>Fraction 0..1 (e.g. token usage), or clear with <see cref="Clear"/>.</summary>
    public static void SetValue(Microsoft.UI.Xaml.Window window, double fraction)
    {
        try
        {
            var hwnd = Hwnd(window);
            var list = GetList();
            if (hwnd == IntPtr.Zero || list == null) return;
            list.SetProgressState(hwnd, TBPF_NORMAL);
            list.SetProgressValue(hwnd, (ulong)Math.Clamp(fraction * 1000, 0, 1000), 1000);
        }
        catch (Exception)
        {
        }
    }

    public static void Clear(Microsoft.UI.Xaml.Window window)
    {
        try
        {
            var hwnd = Hwnd(window);
            var list = GetList();
            if (hwnd == IntPtr.Zero || list == null) return;
            list.SetProgressState(hwnd, TBPF_NOPROGRESS);
        }
        catch (Exception)
        {
        }
    }
}
