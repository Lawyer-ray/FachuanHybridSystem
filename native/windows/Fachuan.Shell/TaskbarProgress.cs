using System.Runtime.InteropServices;
using Fachuan.Core;

namespace Fachuan.Shell;

/// <summary>
/// Win32 ITaskbarList3 wrapper: taskbar button progress state (TBPF_INDETERMINATE = the spinner
/// Explorer shows during file copies), the thumbnail toolbar buttons (ThumbBarAddButtons /
/// UpdateButtons) and the taskbar preview tooltip. WinUI 3 / Windows App SDK has no wrapper, so
/// this uses the same COM interface every Win11 app (Explorer, Edge, Terminal) uses.
/// Unpackaged-safe (Win7+ desktop API, no package identity).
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
        void SetThumbnailTooltip(IntPtr hwnd, [MarshalAs(UnmanagedType.LPWStr)] string? pszTip);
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

    private const uint THB_ICON = 0x2, THB_TOOLTIP = 0x4, THB_FLAGS = 0x8;
    private const uint THBF_DISMISSONCLICK = 0x2, THBF_HIDDEN = 0x8, THBF_NONINTERACTIVE = 0x10;
    private const int MaxThumbButtons = 7;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct THUMBBUTTON
    {
        public uint dwMask;
        public uint iId;
        public uint iBitmap;
        public IntPtr hIcon;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string szTip;
        public uint dwFlags;
    }

    /// <summary>
    /// Adds/updates the taskbar thumbnail toolbar (<=7 buttons; ids 0..6 are reported back through
    /// WM_COMMAND HIWORD=THBN_CLICKED by the window subclass). <paramref name="add"/> selects
    /// ThumbBarAddButtons (first call after TaskbarButtonCreated) vs ThumbBarUpdateButtons.
    /// Returns false (never throws) on any failure.
    /// </summary>
    public static bool SetThumbButtons(
        Microsoft.UI.Xaml.Window window,
        int[] ids,
        string[] tips,
        IntPtr icon,
        IntPtr hiddenIcon,
        bool[] visible,
        bool add)
    {
        if (ids.Length == 0 || ids.Length > MaxThumbButtons) return false;
        try
        {
            var hwnd = Hwnd(window);
            var list = GetList();
            if (hwnd == IntPtr.Zero || list == null) return false;
            var size = Marshal.SizeOf<THUMBBUTTON>();
            var ptr = Marshal.AllocHGlobal(size * ids.Length);
            try
            {
                for (var i = 0; i < ids.Length; i++)
                {
                    // szTip is a fixed 260-WCHAR buffer: cap by UTF-16 length without splitting a
                    // surrogate pair / grapheme (a bare [..259] could leave a lone high surrogate).
                    var tip = tips.Length > i ? DisplayText.TruncateSafe(tips[i], 259) : "";
                    var shown = visible.Length > i && visible[i];
                    var btn = new THUMBBUTTON
                    {
                        dwMask = THB_ICON | THB_TOOLTIP | THB_FLAGS,
                        iId = (uint)ids[i],
                        hIcon = shown ? icon : hiddenIcon,
                        szTip = tip,
                        dwFlags = shown ? THBF_DISMISSONCLICK : (THBF_HIDDEN | THBF_NONINTERACTIVE),
                    };
                    Marshal.StructureToPtr(btn, ptr + i * size, false);
                }
                if (add) list.ThumbBarAddButtons(hwnd, (uint)ids.Length, ptr);
                else list.ThumbBarUpdateButtons(hwnd, (uint)ids.Length, ptr);
                return true;
            }
            finally
            {
                Marshal.FreeHGlobal(ptr);
            }
        }
        catch (Exception)
        {
            return false;
        }
    }

    /// <summary>
    /// Taskbar preview tooltip. Only NULL restores the default window title (MS docs); an empty
    /// string has undefined semantics, so blank input is normalized to null.
    /// </summary>
    public static void SetThumbnailTooltip(Microsoft.UI.Xaml.Window window, string? tip)
    {
        try
        {
            var hwnd = Hwnd(window);
            var list = GetList();
            if (hwnd == IntPtr.Zero || list == null) return;
            list.SetThumbnailTooltip(hwnd, string.IsNullOrWhiteSpace(tip) ? null : tip);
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
