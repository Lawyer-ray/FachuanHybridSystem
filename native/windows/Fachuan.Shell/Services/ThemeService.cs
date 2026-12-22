using Microsoft.UI;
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

    public ThemeService(Window window, FrameworkElement root)
    {
        _window = window;
        _root = root;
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
            var fg = dark ? Colors.White : Colors.Black;
            bar.ButtonForegroundColor = fg;
            bar.ButtonHoverForegroundColor = fg;
            bar.ButtonHoverBackgroundColor = dark
                ? Windows.UI.Color.FromArgb(24, 255, 255, 255)
                : Windows.UI.Color.FromArgb(24, 0, 0, 0);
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
            if (themeKey != null
                && resources.ThemeDictionaries.TryGetValue(themeKey, out var dictObj)
                && dictObj is ResourceDictionary dict
                && dict.TryGetValue(key, out var value)
                && value is Brush brush)
            {
                return brush;
            }
            if (resources.TryGetValue(key, out var direct) && direct is Brush directBrush)
            {
                return directBrush;
            }
            if (resources.ThemeDictionaries.TryGetValue("Light", out var lightObj)
                && lightObj is ResourceDictionary lightDict
                && lightDict.TryGetValue(key, out var lightVal)
                && lightVal is Brush lightBrush)
            {
                return lightBrush;
            }
        }
        catch (Exception)
        {
        }
        return new SolidColorBrush(Colors.Transparent);
    }

    public FontFamily MonoFont =>
        Application.Current.Resources.TryGetValue("FachuanMono", out var f) && f is FontFamily ff
            ? ff
            : new FontFamily("Consolas");

    private string? ResolveThemeKey()
    {
        try
        {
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
