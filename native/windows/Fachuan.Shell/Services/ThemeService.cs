using Microsoft.UI;
using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;

namespace Fachuan.Shell.Services;

/// <summary>
/// Resolves themed brushes from App.xaml ThemeDictionaries (Light / Dark / HighContrast)
/// and keeps the Win11 titlebar caption buttons synchronized with the active theme.
/// </summary>
public sealed class ThemeService
{
    private readonly FrameworkElement _root;
    private readonly Window _window;
    private readonly Microsoft.UI.System.ThemeSettings? _systemTheme;
    private Windows.Foundation.TypedEventHandler<Microsoft.UI.System.ThemeSettings, object>? _systemThemeHandler;
    private readonly Dictionary<(string Theme, string Key), Brush> _brushCache = new();
    private static readonly Brush TransparentBrush = new SolidColorBrush(Colors.Transparent);
    private FontFamily? _monoFont;

    /// <summary>Raised when Windows contrast theme / system high-contrast state changes.</summary>
    public event Action? SystemThemeChanged;

    public ThemeService(Window window, FrameworkElement root)
    {
        _window = window;
        _root = root;
        try
        {
            _systemTheme = Microsoft.UI.System.ThemeSettings.CreateForWindowId(window.AppWindow.Id);
            _systemThemeHandler = (_, _) =>
            {
                _root.DispatcherQueue.SafeEnqueue(() =>
                {
                    _brushCache.Clear();
                    ApplyCaptionButtons();
                    SystemThemeChanged?.Invoke();
                });
            };
            _systemTheme.Changed += _systemThemeHandler;
        }
        catch (Exception)
        {
            // ThemeSettings is WinAppSDK 1.4+; fall back to ActualTheme only.
            _systemTheme = null;
            _systemThemeHandler = null;
        }
    }

    /// <summary>Unsubscribes from WinRT theme notifications when the window closes.</summary>
    public void Detach()
    {
        try
        {
            if (_systemTheme != null && _systemThemeHandler != null)
            {
                _systemTheme.Changed -= _systemThemeHandler;
            }
        }
        catch (Exception)
        {
        }
        _systemThemeHandler = null;
        SystemThemeChanged = null;
    }

    /// <summary>True when a Windows contrast theme is active (WinAppSDK ThemeSettings).</summary>
    public bool IsHighContrast
    {
        get
        {
            try
            {
                return _systemTheme?.HighContrast ?? false;
            }
            catch (Exception)
            {
                return false;
            }
        }
    }

    public ElementTheme ActualTheme => _root.ActualTheme;

    public ElementTheme RequestedTheme
    {
        get => _root.RequestedTheme;
        set
        {
            _root.RequestedTheme = value;
            ApplyCaptionButtons();
        }
    }

    public void ApplyAppearanceIndex(int index)
    {
        RequestedTheme = index switch
        {
            1 => ElementTheme.Light,
            2 => ElementTheme.Dark,
            _ => ElementTheme.Default,
        };
    }

    public int CurrentAppearanceIndex => RequestedTheme switch
    {
        ElementTheme.Light => 1,
        ElementTheme.Dark => 2,
        _ => 0,
    };

    public void ApplyCaptionButtons()
    {
        try
        {
            var bar = _window.AppWindow.TitleBar;
            var dark = _root.ActualTheme == ElementTheme.Dark;
            // WinAppSDK 1.7 (contract 65543): let the system theme the caption bar too.
            try
            {
                bar.PreferredTheme = _root.ActualTheme == ElementTheme.Dark
                    ? TitleBarTheme.Dark
                    : _root.ActualTheme == ElementTheme.Light
                        ? TitleBarTheme.Light
                        : TitleBarTheme.UseDefaultAppMode;
            }
            catch (Exception)
            {
                // Older runtime: manual colors below still apply.
            }
            if (IsHighContrast)
            {
                // Under contrast themes, hard-coded black/white buttons can become invisible;
                // clear any manual colors (nullable Color?) and let the system HC palette apply.
                bar.ButtonForegroundColor = null;
                bar.ButtonHoverForegroundColor = null;
                bar.ButtonHoverBackgroundColor = null;
                bar.ButtonPressedBackgroundColor = null;
                bar.ButtonPressedForegroundColor = null;
                bar.ButtonInactiveForegroundColor = null;
                bar.ButtonBackgroundColor = null;
                bar.ButtonInactiveBackgroundColor = null;
                return;
            }
            var fg = dark ? Colors.White : Colors.Black;
            var inactiveFg = dark
                ? Windows.UI.Color.FromArgb(160, 255, 255, 255)
                : Windows.UI.Color.FromArgb(160, 0, 0, 0);
            bar.ButtonForegroundColor = fg;
            bar.ButtonHoverForegroundColor = fg;
            bar.ButtonHoverBackgroundColor = dark
                ? Windows.UI.Color.FromArgb(24, 255, 255, 255)
                : Windows.UI.Color.FromArgb(24, 0, 0, 0);
            bar.ButtonPressedBackgroundColor = dark
                ? Windows.UI.Color.FromArgb(48, 255, 255, 255)
                : Windows.UI.Color.FromArgb(48, 0, 0, 0);
            bar.ButtonPressedForegroundColor = fg;
            bar.ButtonInactiveForegroundColor = inactiveFg;
            bar.ButtonBackgroundColor = Colors.Transparent;
            bar.ButtonInactiveBackgroundColor = Colors.Transparent;
        }
        catch (Exception)
        {
            // Cosmetic on Win10 / fallback titlebar.
        }
    }

    public Brush Brush(string key)
    {
        try
        {
            var resources = Application.Current.Resources;
            var themeKey = ResolveThemeKey();
            // Cache by (resolved theme, key): each streaming patch builds rows that query the same
            // handful of tokens, and walking merged dictionaries every time is measurable.
            if (themeKey != null && _brushCache.TryGetValue((themeKey, key), out var cached))
            {
                return cached;
            }
            if (themeKey != null && TryLookupInTheme(resources, themeKey, key, out var brush) && brush != null)
            {
                if (themeKey != null) _brushCache[(themeKey, key)] = brush;
                return brush;
            }
            if (resources.TryGetValue(key, out var direct) && direct is Brush directBrush)
            {
                if (themeKey != null) _brushCache[(themeKey, key)] = directBrush;
                return directBrush;
            }
            if (TryLookupInTheme(resources, "Light", key, out var lightBrush) && lightBrush != null)
            {
                if (themeKey != null) _brushCache[(themeKey, key)] = lightBrush;
                return lightBrush;
            }
        }
        catch (Exception)
        {
        }
        return TransparentBrush;
    }

    /// <summary>
    /// Looks up a key inside the named theme dictionary, walking merged dictionaries
    /// (Tokens.xaml is merged into App.Resources, so its ThemeDictionaries are not
    /// reachable from Application.Current.Resources.ThemeDictionaries directly).
    /// </summary>
    private static bool TryLookupInTheme(ResourceDictionary root, string themeKey, string key, out Brush? brush)
    {
        return TryLookupInThemeCore(root, themeKey, key, out brush, 0);
    }

    private static bool TryLookupInThemeCore(ResourceDictionary dict, string themeKey, string key, out Brush? brush, int depth)
    {
        brush = null;
        if (depth > 8) return false;
        if (dict.ThemeDictionaries.TryGetValue(themeKey, out var themeObj)
            && themeObj is ResourceDictionary themeDict
            && themeDict.TryGetValue(key, out var value)
            && value is Brush found)
        {
            brush = found;
            return true;
        }
        // Framework lookup gives the last merged dictionary the highest priority; walk in reverse
        // so App.Resources -> Tokens.xaml is visited first instead of XamlControlsResources.
        var mergedDictionaries = dict.MergedDictionaries;
        for (var i = mergedDictionaries.Count - 1; i >= 0; i--)
        {
            var merged = mergedDictionaries[i];
            if (merged != null && TryLookupInThemeCore(merged, themeKey, key, out brush, depth + 1))
            {
                return true;
            }
        }
        return false;
    }

    public FontFamily MonoFont => _monoFont ??=
        Application.Current.Resources.TryGetValue("FachuanMono", out var f) && f is FontFamily ff
            ? ff
            : new FontFamily("Cascadia Mono, Consolas, Microsoft YaHei UI");

    private string? ResolveThemeKey()
    {
        try
        {
            if (IsHighContrast) return "HighContrast";
            var theme = _root.ActualTheme;
            if (theme == ElementTheme.Default)
            {
                theme = _root.RequestedTheme == ElementTheme.Default ? ElementTheme.Light : _root.RequestedTheme;
            }
            return theme == ElementTheme.Dark ? "Dark" : "Light";
        }
        catch (Exception)
        {
            return null;
        }
    }
}
