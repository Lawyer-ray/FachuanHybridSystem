using System.Text.Json;
using Fachuan.Core;
using Microsoft.UI;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Controls.Primitives;
using Microsoft.UI.Xaml.Documents;
using Microsoft.UI.Xaml.Input;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Shapes;
using Microsoft.Web.WebView2.Core;
using Windows.System;
using Windows.UI.Text;

namespace Fachuan.Shell;

public sealed partial class MainWindow : Window
{
    private readonly string _apiBaseUrl;
    private readonly string _webUrl;
    private readonly string? _devLogin;

    private AuthManager _auth = null!;
    private LiveCopilotApi _api = null!;
    private CopilotStore _store = null!;
    private LawyerUser? _user;
    private bool _webInitialized;
    private bool _webReady;
    private string? _pendingWebUrl;
    private string _searchQuery = "";
    private bool _dialogOpen;
    private bool _approvalDialogOpen;
    private bool _questionDialogOpen;
    // Streaming fast path: per-bubble render state, keyed by message id (see PatchStreamingBubble).
    private readonly Dictionary<string, StackPanel> _bubbleBodies = new();
    private readonly Dictionary<string, TextBlock> _bubbleThinkingText = new();
    private readonly Dictionary<string, string> _bubbleRenderedContent = new();
    private readonly Dictionary<string, bool> _bubbleRenderedStreaming = new();
    private readonly Dictionary<string, int> _bubbleCitationCount = new();
    private readonly Dictionary<string, ProgressRing> _bubbleRing = new();
    private readonly Dictionary<string, string> _bubbleVisibleContent = new();
    private string? _lastStreamingId;
    private Microsoft.UI.Dispatching.DispatcherQueueTimer? _smoothTimer;

    public MainWindow()
    {
        InitializeComponent();
        Title = "法穿SI Copilot";
        TrySetWindowIcon();
        TryEnableMica();

        _apiBaseUrl = TrimSlash(Environment.GetEnvironmentVariable("FACHUAN_API_BASE_URL") ?? "http://127.0.0.1:8002/api/v1");
        _webUrl = Environment.GetEnvironmentVariable("FACHUAN_WEB_URL") ?? "http://127.0.0.1:5090";
        _devLogin = Environment.GetEnvironmentVariable("FACHUAN_DEV_LOGIN");

        ServerBox.Text = _apiBaseUrl;
        _sessionSubtitle = "";
        RootGrid.RequestedTheme = LoadAppearance() switch
        {
            1 => ElementTheme.Light,
            2 => ElementTheme.Dark,
            _ => ElementTheme.Default,
        };
        RestoreWindowPlacement();
        SettingsButton.PointerEntered += SettingsButton_PointerEntered;
        SettingsButton.PointerExited += SettingsButton_PointerExited;
        Closed += (_, _) =>
        {
            try { SaveWindowPlacement(); } catch (Exception) { }
            try { _store?.Dispose(); } catch (Exception) { }
            try { TaskbarProgress.Clear(this); } catch (Exception) { }
        };

        _ = InitializeAsync();
    }

    private static string TrimSlash(string value) => value.TrimEnd('/');

    /// <summary>
    /// Win11 Fluent: Mica backdrop (Windows 11 22000+), light/dark theme following the
    /// system, and the app content extending into the titlebar. Degrades silently on
    /// Windows 10 where MicaBackdrop throws.
    /// </summary>
    private static void LogBackdrop(string msg)
    {
        try
        {
            var dir = System.IO.Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "top.xlaw.fachuan");
            Directory.CreateDirectory(dir);
            File.AppendAllText(System.IO.Path.Combine(dir, "shell-crash.log"),
                $"[{DateTime.Now:HH:mm:ss}] backdrop: {msg}\n");
        }
        catch (Exception)
        {
        }
    }

    private void TryEnableMica()
    {
        try
        {
            // Follow system light/dark.
            if (Content is FrameworkElement root)
            {
                root.RequestedTheme = ElementTheme.Default;
            }
            SystemBackdrop = new MicaBackdrop { Kind = Microsoft.UI.Composition.SystemBackdrops.MicaKind.BaseAlt };
            LogBackdrop("MicaBackdrop set (BaseAlt)");
        }
        catch (Exception e)
        {
            LogBackdrop("Mica failed: " + e.Message);
        }
        try
        {
            // WinAppSDK 1.7 `TitleBar` control (the one WinUI Gallery uses): the control itself is the
            // titlebar; ExtendsContentIntoTitleBar + SetTitleBar(AppTitleBar) hands it to the system.
            ExtendsContentIntoTitleBar = true;
            SetTitleBar(AppTitleBar);
            // Caption buttons follow the theme; AppWindow TitleBar doesn't refresh caption colors
            // when the theme flips at runtime (WinUI Gallery TitleBarHelper workaround).
            ApplySystemThemeToCaptionButtons(RootGrid.ActualTheme);
            RootGrid.ActualThemeChanged += (_, _) =>
            {
                ApplySystemThemeToCaptionButtons(RootGrid.ActualTheme);
                // Code-built UI holds concrete brushes, so rebuild it with the new palette.
                if (_store != null && MainRoot.Visibility == Visibility.Visible) RefreshAll();
            };
            LogBackdrop("TitleBar control set");
        }
        catch (Exception e)
        {
            LogBackdrop("TitleBar failed: " + e.Message);
        }
    }

    private void ApplySystemThemeToCaptionButtons(ElementTheme theme)
    {
        try
        {
            var bar = AppWindow.TitleBar;
            var dark = theme == ElementTheme.Dark;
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
        }
    }

    // MARK: - Pane toggle / settings / keyboard accelerators

    private bool _sidebarCollapsed;

    private void AppTitleBar_PaneToggleRequested(TitleBar sender, object args)
    {
        _sidebarCollapsed = !_sidebarCollapsed;
        SidebarColumn.Width = _sidebarCollapsed ? new GridLength(0) : new GridLength(272);
    }

    private void SettingsButton_Click(object sender, RoutedEventArgs e) => _ = ShowSettingsDialogAsync();

    private void SettingsButton_PointerEntered(object sender, PointerRoutedEventArgs e)
    {
        try { AnimatedIcon.SetState(SettingsAnimatedIcon, "PointerOver"); } catch (Exception) { }
    }

    private void SettingsButton_PointerExited(object sender, PointerRoutedEventArgs e)
    {
        try { AnimatedIcon.SetState(SettingsAnimatedIcon, "Normal"); } catch (Exception) { }
    }

    private void AccelNewChat_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        args.Handled = true;
        if (MainRoot.Visibility == Visibility.Visible) _ = _store.CreateSessionAsync("", null, SessionScope.Chat());
    }

    private void AccelFocusSearch_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        args.Handled = true;
        if (MainRoot.Visibility == Visibility.Visible) SearchBox.Focus(FocusState.Programmatic);
    }

    private void AccelDismissError_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        args.Handled = true;
        _store?.DismissError();
        RenderStatus();
    }

    private void AccelTabBot_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        args.Handled = true;
        if (MainRoot.Visibility == Visibility.Visible) ShowBotTab();
    }

    private void AccelTabWeb_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        args.Handled = true;
        if (MainRoot.Visibility == Visibility.Visible) ShowWebTab();
    }

    private void AccelSettings_Invoked(KeyboardAccelerator sender, KeyboardAcceleratorInvokedEventArgs args)
    {
        args.Handled = true;
        _ = ShowSettingsDialogAsync();
    }

    private async Task ShowSettingsDialogAsync()
    {
        if (_dialogOpen) return;
        var appearance = new RadioButtons { MaxColumns = 3 };
        appearance.Items.Add("跟随系统");
        appearance.Items.Add("浅色");
        appearance.Items.Add("深色");
        appearance.SelectedIndex = RootGrid.RequestedTheme switch
        {
            ElementTheme.Light => 1,
            ElementTheme.Dark => 2,
            _ => 0,
        };
        // Live preview: switching the radio button flips the theme immediately (Win11 Settings behavior).
        // ContentDialog lives in the popup layer and does not inherit RootGrid.RequestedTheme, so it
        // gets the same theme explicitly or it would stay light over a dark app.
        var dialogRef = new ContentDialog[1];
        void ApplyTheme()
        {
            RootGrid.RequestedTheme = appearance.SelectedIndex switch
            {
                1 => ElementTheme.Light,
                2 => ElementTheme.Dark,
                _ => ElementTheme.Default,
            };
            ApplySystemThemeToCaptionButtons(RootGrid.ActualTheme);
            if (dialogRef[0] != null) dialogRef[0].RequestedTheme = RootGrid.ActualTheme;
            if (_store != null && MainRoot.Visibility == Visibility.Visible) RefreshAll();
        }
        appearance.SelectionChanged += (_, _) =>
        {
            ApplyTheme();
            SaveAppearance(appearance.SelectedIndex);
        };
        var panel = new StackPanel { Spacing = 12 };
        panel.Children.Add(new TextBlock { Text = "外观", FontWeight = FontWeights.SemiBold });
        panel.Children.Add(appearance);
        panel.Children.Add(new TextBlock { Text = "选项即时生效，关闭对话框即保留。", FontSize = 11, Foreground = Res("FachuanMutedForeground") });
        panel.Children.Add(new TextBlock
        {
            Text = "服务器：" + _apiBaseUrl,
            FontSize = 12,
            Foreground = Res("FachuanMutedForeground"),
            TextWrapping = TextWrapping.Wrap,
        });
        panel.Children.Add(new TextBlock
        {
            Text = "Web 入口：" + _webUrl,
            FontSize = 12,
            Foreground = Res("FachuanMutedForeground"),
            TextWrapping = TextWrapping.Wrap,
        });
        var dialog = new ContentDialog
        {
            Title = "设置",
            Content = panel,
            PrimaryButtonText = "完成",
            CloseButtonText = "关闭",
            DefaultButton = ContentDialogButton.Primary,
            XamlRoot = Content.XamlRoot,
            RequestedTheme = RootGrid.ActualTheme,
        };
        dialogRef[0] = dialog;
        _dialogOpen = true;
        try
        {
            await dialog.ShowAsync();
        }
        finally
        {
            _dialogOpen = false;
        }
    }

    // MARK: - Window placement (Win11 remembers where you left the window)

    private static string PlacementPath => System.IO.Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "top.xlaw.fachuan", "window.json");

    private static string AppearancePath => System.IO.Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "top.xlaw.fachuan", "appearance.txt");

    private static void SaveAppearance(int index)
    {
        try
        {
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(AppearancePath)!);
            File.WriteAllText(AppearancePath, index.ToString());
        }
        catch (Exception)
        {
        }
    }

    private static int LoadAppearance()
    {
        try
        {
            if (File.Exists(AppearancePath) && int.TryParse(File.ReadAllText(AppearancePath).Trim(), out var index))
            {
                return Math.Clamp(index, 0, 2);
            }
        }
        catch (Exception)
        {
        }
        return 0;
    }

    private sealed class WindowPlacement
    {
        public int X { get; set; }
        public int Y { get; set; }
        public int Width { get; set; }
        public int Height { get; set; }
        public bool Maximized { get; set; }
    }

    private void RestoreWindowPlacement()
    {
        try
        {
            var appWindow = AppWindow;
            var display = Microsoft.UI.Windowing.DisplayArea.GetFromWindowId(appWindow.Id, Microsoft.UI.Windowing.DisplayAreaFallback.Primary);
            var work = display.WorkArea;
            var minW = 900;
            var minH = 620;
            var w = Math.Min(1280, (int)(work.Width * 0.82));
            var h = Math.Min(860, (int)(work.Height * 0.86));
            var x = (int)(work.X + (work.Width - w) / 2);
            var y = (int)(work.Y + (work.Height - h) / 2);
            var restoreMax = false;
            if (File.Exists(PlacementPath))
            {
                var p = JsonSerializer.Deserialize<WindowPlacement>(File.ReadAllText(PlacementPath));
                if (p != null && p.Width >= minW && p.Height >= minH)
                {
                    // Clamp back on-screen if the monitor layout changed since last run.
                    w = Math.Min(p.Width, (int)work.Width);
                    h = Math.Min(p.Height, (int)work.Height);
                    x = Math.Clamp(p.X, work.X, work.X + Math.Max(0, work.Width - w));
                    y = Math.Clamp(p.Y, work.Y, work.Y + Math.Max(0, work.Height - h));
                    restoreMax = p.Maximized;
                }
            }
            appWindow.MoveAndResize(new Windows.Graphics.RectInt32(x, y, w, h));
            if (restoreMax)
            {
                if (appWindow.Presenter is Microsoft.UI.Windowing.OverlappedPresenter op)
                {
                    op.Maximize();
                }
            }
            // Win11 minimum window size (WinAppSDK 1.7 OverlappedPresenter).
            if (appWindow.Presenter is Microsoft.UI.Windowing.OverlappedPresenter presenter)
            {
                presenter.PreferredMinimumWidth = minW;
                presenter.PreferredMinimumHeight = minH;
            }
        }
        catch (Exception)
        {
            // placement is cosmetic
        }
    }

    private void SaveWindowPlacement()
    {
        try
        {
            var appWindow = AppWindow;
            var maximized = appWindow.Presenter is Microsoft.UI.Windowing.OverlappedPresenter { State: Microsoft.UI.Windowing.OverlappedPresenterState.Maximized };
            var size = appWindow.Size;
            var pos = appWindow.Position;
            var placement = new WindowPlacement
            {
                X = pos.X,
                Y = pos.Y,
                Width = size.Width,
                Height = size.Height,
                Maximized = maximized,
            };
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(PlacementPath)!);
            File.WriteAllText(PlacementPath, JsonSerializer.Serialize(placement));
        }
        catch (Exception)
        {
        }
    }

    /// <summary>Set the titlebar / taskbar icon explicitly (unpackaged WinUI ignores the exe icon in the titlebar).</summary>
    private void TrySetWindowIcon()
    {
        try
        {
            var ico = System.IO.Path.Combine(AppContext.BaseDirectory, "Assets", "Fachuan.ico");
            if (File.Exists(ico))
            {
                AppWindow.SetIcon(ico);
            }
        }
        catch (Exception)
        {
            // icon is cosmetic; fall back to the default
        }
    }

    /// <summary>
    /// Resolve a themed brush from App.xaml's ThemeDictionaries for the window's *actual*
    /// theme. Application.Current.Resources[key] only sees the OS/App theme, so code-built
    /// UI (message bubbles, session rows, status badges) stayed in the light palette while
    /// the XAML {ThemeResource} surfaces had already flipped to dark — i.e. near-black text
    /// on a dark background. This mirrors what {ThemeResource} does for XAML elements.
    /// </summary>
    private Brush Res(string key)
    {
        try
        {
            var resources = Application.Current.Resources;
            var themeKey = ResolveThemeKey();
            if (resources.TryGetValue(key, out var direct) && direct is Brush dbr && themeKey == null)
            {
                return dbr;
            }
            if (themeKey != null
                && resources.ThemeDictionaries.TryGetValue(themeKey, out var dictObj)
                && dictObj is ResourceDictionary dict
                && dict.TryGetValue(key, out var value)
                && value is Brush brush)
            {
                return brush;
            }
            if (resources.TryGetValue(key, out var fallback) && fallback is Brush fb)
            {
                return fb;
            }
            // Fall back to the Light dictionary if the active theme has no entry.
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

    private string? ResolveThemeKey()
    {
        try
        {
            var theme = RootGrid.ActualTheme;
            if (theme == ElementTheme.Default)
            {
                theme = RootGrid.RequestedTheme == ElementTheme.Default ? ElementTheme.Light : RootGrid.RequestedTheme;
            }
            return theme == ElementTheme.Dark ? "Dark" : "Light";
        }
        catch (Exception)
        {
            return null;
        }
    }

    private SolidColorBrush Accent => Res("FachuanPrimary") as SolidColorBrush ?? new SolidColorBrush(Colors.Black);

    private async Task InitializeAsync()
    {
        try
        {
            _auth = new AuthManager(_apiBaseUrl);
            _api = new LiveCopilotApi(_apiBaseUrl, _auth);
            _store = new CopilotStore(_api, _auth);
            _store.Changed += OnStoreChanged;
        }
        catch (Exception e)
        {
            ShowLoginError(e.Message);
            ShowLogin();
            return;
        }

        if (!string.IsNullOrEmpty(_devLogin))
        {
            var idx = _devLogin.IndexOf(':');
            if (idx > 0)
            {
                await DoLoginAsync(_devLogin[..idx], _devLogin[(idx + 1)..]);
                return;
            }
        }

        var restored = await _auth.RestoreSessionAsync();
        if (restored != null)
        {
            EnterMain(restored);
            return;
        }
        ShowLogin();
    }

    // MARK: - Login / tabs

    private static string TitleBarSubtitle(string title)
    {
        // Keep the titlebar clean: elide long session titles (Win11 titlebar is ~32px tall).
        var t = title.Trim();
        return t.Length <= 24 ? t : t[..23] + "…";
    }

    private void ShowLogin()
    {
        try { AppTitleBar.Subtitle = ""; } catch (Exception) { }
        LoginRoot.Visibility = Visibility.Visible;
        MainRoot.Visibility = Visibility.Collapsed;
        AppTitleBar.IsPaneToggleButtonVisible = false;
        BotTabButton.Visibility = Visibility.Collapsed;
        WebTabButton.Visibility = Visibility.Collapsed;
        StreamingIndicator.Visibility = Visibility.Collapsed;
    }

    private void EnterMain(LawyerUser user)
    {
        _user = user;
        LoginRoot.Visibility = Visibility.Collapsed;
        MainRoot.Visibility = Visibility.Visible;
        AppTitleBar.IsPaneToggleButtonVisible = true;
        BotTabButton.Visibility = Visibility.Visible;
        WebTabButton.Visibility = Visibility.Visible;
        var name = user.RealName ?? user.Username;
        SidebarAvatar.Text = Initial(name);
        SidebarUserName.Text = name;
        ShowBotTab();
        _ = BootBotAsync();
    }

    private static string Initial(string? name)
    {
        var t = (name ?? "").Trim();
        return t.Length == 0 ? "律" : t[..1].ToUpperInvariant();
    }

    private string _sessionSubtitle = "";

    private void ShowBotTab()
    {
        BotTabButton.IsChecked = true;
        WebTabButton.IsChecked = false;
        BotPanel.Visibility = Visibility.Visible;
        WebPanel.Visibility = Visibility.Collapsed;
        // The Bot tab owns the session sidebar, so the pane toggle belongs to it only.
        AppTitleBar.IsPaneToggleButtonVisible = true;
        try { AppTitleBar.Subtitle = _sessionSubtitle; } catch (Exception) { }
    }

    private void ShowWebTab()
    {
        BotTabButton.IsChecked = false;
        WebTabButton.IsChecked = true;
        BotPanel.Visibility = Visibility.Collapsed;
        WebPanel.Visibility = Visibility.Visible;
        // Web tab has no native sidebar; hide the hamburger and clear the session subtitle
        // (same as macOS, where the tab switcher is the only chrome around the WKWebView).
        AppTitleBar.IsPaneToggleButtonVisible = false;
        try { AppTitleBar.Subtitle = ""; } catch (Exception) { }
        _ = EnsureWebAsync();
    }

    private void BotTabButton_Click(object sender, RoutedEventArgs e) => ShowBotTab();

    private void WebTabButton_Click(object sender, RoutedEventArgs e) => ShowWebTab();

    private async Task BootBotAsync()
    {
        await _store.LoadSessionsAsync();
        await _store.LoadBackendsAsync();
        await _store.LoadScopeOptionsAsync();
        if (_store.ActiveSessionId == null && _store.Sessions.Count > 0)
        {
            await _store.SelectSessionAsync(_store.Sessions[0].SessionId);
        }
        RefreshAll();
    }

    // MARK: - Login handlers

    private void ShowLoginError(string? message)
    {
        LoginError.Text = message ?? "";
        LoginError.Visibility = string.IsNullOrEmpty(message) ? Visibility.Collapsed : Visibility.Visible;
    }

    private async void LoginButton_Click(object sender, RoutedEventArgs e) => await DoLoginFromFormAsync();

    private async void PasswordBox_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key == VirtualKey.Enter) await DoLoginFromFormAsync();
    }

    private async Task DoLoginFromFormAsync()
    {
        var baseUrl = TrimSlash(ServerBox.Text.Trim());
        if (!string.IsNullOrEmpty(baseUrl) && baseUrl != _apiBaseUrl)
        {
            _auth = new AuthManager(baseUrl);
            _api = new LiveCopilotApi(baseUrl, _auth);
            _store = new CopilotStore(_api, _auth);
            _store.Changed -= OnStoreChanged;
            _store.Changed += OnStoreChanged;
        }
        await DoLoginAsync(UsernameBox.Text.Trim(), PasswordBox.Password);
    }

    private async Task DoLoginAsync(string username, string password)
    {
        ShowLoginError(null);
        LoginProgress.IsActive = true;
        LoginButtonText.Text = "正在登录…";
        LoginButton.IsEnabled = false;
        try
        {
            var user = await _auth.LoginAsync(username, password);
            EnterMain(user);
        }
        catch (FachuanException e)
        {
            ShowLoginError(e.Kind == ErrorKind.Unauthorized ? "用户名或密码错误" : e.Message);
            ShowLogin();
        }
        finally
        {
            LoginProgress.IsActive = false;
            LoginButtonText.Text = "登录";
            LoginButton.IsEnabled = true;
        }
    }

    private void LogoutButton_Click(object sender, RoutedEventArgs e) => _ = LogoutAsync();

    private async Task LogoutAsync()
    {
        await _auth.LogoutAsync();
        _store.Dispose();
        _user = null;
        ShowLogin();
    }

    private void DismissError_Click(InfoBar sender, object args)
    {
        _store.DismissError();
        RenderStatus();
    }

    // MARK: - Store events

    private void OnStoreChanged(StoreEvent evt)
    {
        DispatcherQueue.TryEnqueue(() =>
        {
            if (evt == StoreEvent.Sessions) { RenderSessions(); RenderBackendCombo(); }
            if (evt == StoreEvent.StreamFinished) _smoothTimer?.Stop();
            if (evt == StoreEvent.Messages || evt == StoreEvent.StreamStarted || evt == StoreEvent.StreamFinished) RenderMessages();
            if (evt == StoreEvent.StreamTick) PatchStreamingBubble();
            if (evt == StoreEvent.Approvals) RenderApprovals();
            if (evt == StoreEvent.Questions) RenderQuestions();
            RenderStatus();
        });
    }

    private void RefreshAll()
    {
        RenderSessions();
        RenderMessages();
        RenderBackendCombo();
        RenderStatus();
    }

    // MARK: - Sidebar

    private void SearchBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        _searchQuery = SearchBox.Text.Trim();
        RenderSessions();
    }

    private void RenderSessions()
    {
        SessionList.Items.Clear();
        var query = _searchQuery;
        var activeId = _store.ActiveSessionId;
        var sessions = _store.Sessions
            .Where(s => query.Length == 0 || (s.Title ?? "").Contains(query, StringComparison.OrdinalIgnoreCase))
            .ToList();

        foreach (var session in sessions)
        {
            var isActive = session.SessionId == activeId;
            var row = BuildSessionRow(session, isActive);
            var item = new ListViewItem
            {
                Content = row,
                Tag = session.SessionId,
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(0),
                Background = isActive ? Res("FachuanSidebarActive") : new SolidColorBrush(Colors.Transparent),
                IsSelected = isActive,
            };
            item.PointerEntered += (_, _) =>
            {
                if (session.SessionId != _store.ActiveSessionId)
                    item.Background = Res("FachuanSidebarHover");
            };
            item.PointerExited += (_, _) =>
            {
                item.Background = session.SessionId == _store.ActiveSessionId
                    ? Res("FachuanSidebarActive")
                    : new SolidColorBrush(Colors.Transparent);
            };
            item.ContextFlyout = BuildSessionMenu(session);
            SessionList.Items.Add(item);
        }
        if (activeId != null)
        {
            var activeItem = SessionList.Items.OfType<ListViewItem>().FirstOrDefault(i => (string?)i.Tag == activeId);
            if (activeItem != null && !ReferenceEquals(SessionList.SelectedItem, activeItem))
            {
                SessionList.SelectedItem = activeItem;
            }
        }

        var current = _store.Sessions.FirstOrDefault(s => s.SessionId == _store.ActiveSessionId);
        var sessionTitle = current == null
            ? "新会话"
            : (string.IsNullOrEmpty(current.Title) ? "新会话" : current.Title);
        SessionTitle.Text = sessionTitle;
        _sessionSubtitle = TitleBarSubtitle(sessionTitle);
        if (BotPanel.Visibility == Visibility.Visible)
        {
            try { AppTitleBar.Subtitle = _sessionSubtitle; } catch (Exception) { }
        }
    }

    private FrameworkElement BuildSessionRow(AgentSession session, bool active)
    {
        var grid = new Grid { Padding = new Thickness(10, 7, 8, 7) };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        // Active bar / running indicator (Fluent small progress ring while running)
        FrameworkElement indicator;
        if (session.TaskState is "running" or "pending")
        {
            indicator = new ProgressRing { IsActive = true, Width = 12, Height = 12, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 6, 0) };
        }
        else
        {
            indicator = new Border { Width = 6, Height = 6, CornerRadius = new CornerRadius(3), Background = new SolidColorBrush(Colors.Transparent), VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 6, 0) };
        }
        Grid.SetColumn(indicator, 0);
        grid.Children.Add(indicator);

        var title = new TextBlock
        {
            Text = string.IsNullOrEmpty(session.Title) ? "未命名会话" : session.Title,
            FontSize = 13,
            FontWeight = active ? FontWeights.SemiBold : FontWeights.Normal,
            Foreground = Res("FachuanForeground"),
            TextTrimming = TextTrimming.CharacterEllipsis,
            TextWrapping = TextWrapping.NoWrap,
            VerticalAlignment = VerticalAlignment.Center,
        };
        Grid.SetColumn(title, 1);
        grid.Children.Add(title);

        var time = new TextBlock
        {
            Text = TimeText.ShortDate(session.UpdatedAt),
            FontSize = 10,
            Foreground = Res("FachuanMutedForeground"),
            VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(6, 0, 0, 0),
        };
        Grid.SetColumn(time, 2);
        grid.Children.Add(time);
        return grid;
    }

    private MenuFlyout BuildSessionMenu(AgentSession session)
    {
        var menu = new MenuFlyout();
        var rename = new MenuFlyoutItem { Text = "重命名…" };
        rename.Click += async (_, _) => await PromptRenameAsync(session);
        menu.Items.Add(rename);

        var delete = new MenuFlyoutItem { Text = "删除会话" };
        delete.Click += async (_, _) => await ConfirmDeleteAsync(session);
        menu.Items.Add(delete);
        return menu;
    }

    private async Task PromptRenameAsync(AgentSession session)
    {
        var box = new TextBox { Text = session.Title, PlaceholderText = "会话标题" };
        var dialog = new ContentDialog
        {
            Title = "重命名会话",
            Content = box,
            PrimaryButtonText = "确定",
            CloseButtonText = "取消",
            DefaultButton = ContentDialogButton.Primary,
            XamlRoot = Content.XamlRoot,
        };
        if (await ShowDialogAsync(dialog) != ContentDialogResult.Primary) return;
        var title = box.Text.Trim();
        if (title.Length == 0) return;
        await _store.RenameSessionAsync(session.SessionId, title);
    }

    private async Task ConfirmDeleteAsync(AgentSession session)
    {
        var dialog = new ContentDialog
        {
            Title = "删除会话",
            Content = $"确定删除「{(string.IsNullOrEmpty(session.Title) ? "未命名会话" : session.Title)}」吗？此操作不可撤销。",
            PrimaryButtonText = "删除",
            CloseButtonText = "取消",
            DefaultButton = ContentDialogButton.Close,
            XamlRoot = Content.XamlRoot,
        };
        if (await ShowDialogAsync(dialog) != ContentDialogResult.Primary) return;
        await _store.DeleteSessionAsync(session.SessionId);
    }

    private void SessionList_ItemClick(object sender, ItemClickEventArgs e)
    {
        if (e.ClickedItem is ListViewItem item && item.Tag is string sessionId)
        {
            _ = _store.SelectSessionAsync(sessionId);
        }
    }

    private async void NewChatButton_Click(object sender, RoutedEventArgs e)
    {
        await _store.CreateSessionAsync("", null, SessionScope.Chat());
    }

    private async void ReloadButton_Click(object sender, RoutedEventArgs e)
    {
        if (!string.IsNullOrEmpty(_store.ActiveSessionId))
            await _store.SelectSessionAsync(_store.ActiveSessionId!);
    }

    // MARK: - Agent / model / thinking pills (macOS ComposerView parity)

    private static string ThinkingLabel(string level) => level switch
    {
        "" => "默认",
        "off" => "不思考",
        "minimal" => "极简",
        "low" => "低",
        "medium" => "中",
        "high" => "高",
        "xhigh" => "极高",
        "max" => "最大",
        _ => level,
    };

    private BackendOption? CurrentBackend =>
        _store?.Backends.FirstOrDefault(b => b.Kind == _store.SelectedBackend)
        ?? _store?.Backends.FirstOrDefault(b => b.Available);

    private void RenderBackendCombo()
    {
        if (AgentDropDown == null) return;
        var current = CurrentBackend;
        var kind = current?.Kind ?? _store?.SelectedBackend ?? "";
        var label = current?.Label ?? (kind.Length > 0 ? kind : "Agent");

        // Agent menu: available backends, radio-selected.
        var agentMenu = new MenuFlyout();
        foreach (var b in _store.Backends.Where(x => x.Available))
        {
            var item = new RadioMenuFlyoutItem
            {
                Text = string.IsNullOrEmpty(b.Label) ? b.Kind : b.Label,
                GroupName = "agent",
                IsChecked = b.Kind == kind,
            };
            item.Click += (_, _) => _store.SelectBackend(b.Kind);
            agentMenu.Items.Add(item);
        }
        AgentDropDown.Flyout = agentMenu;
        AgentDropDownText.Text = label;

        // Model menu: "默认模型" + backend.models; hidden when the backend has no list.
        var models = current?.Models ?? new List<string>();
        if (models.Count == 0)
        {
            ModelDropDown.Visibility = Visibility.Collapsed;
        }
        else
        {
            ModelDropDown.Visibility = Visibility.Visible;
            var modelMenu = new MenuFlyout();
            var defaultItem = new RadioMenuFlyoutItem
            {
                Text = "默认模型",
                GroupName = "model",
                IsChecked = string.IsNullOrEmpty(_store.SelectedModel),
            };
            defaultItem.Click += (_, _) => _store.SelectModel("");
            modelMenu.Items.Add(defaultItem);
            foreach (var m in models)
            {
                var item = new RadioMenuFlyoutItem
                {
                    Text = m,
                    GroupName = "model",
                    IsChecked = _store.SelectedModel == m,
                };
                item.Click += (_, _) => _store.SelectModel(m);
                modelMenu.Items.Add(item);
            }
            ModelDropDown.Flyout = modelMenu;
            var shown = string.IsNullOrEmpty(_store.SelectedModel)
                ? (string.IsNullOrEmpty(current?.DefaultModel) ? "默认模型" : current!.DefaultModel!)
                : _store.SelectedModel;
            ModelDropDownText.Text = shown;
        }

        // Thinking menu: backend.thinking_levels (fallback: standard five levels).
        var levels = current?.ThinkingLevels is { Count: > 0 } tl
            ? tl
            : new List<string> { "off", "low", "high", "xhigh", "max" };
        var thinkMenu = new MenuFlyout();
        var defaultThink = new RadioMenuFlyoutItem
        {
            Text = "默认",
            GroupName = "thinking",
            IsChecked = string.IsNullOrEmpty(_store.SelectedThinkingLevel),
        };
        defaultThink.Click += (_, _) => _store.SelectThinkingLevel("");
        thinkMenu.Items.Add(defaultThink);
        thinkMenu.Items.Add(new MenuFlyoutSeparator());
        foreach (var level in levels)
        {
            var item = new RadioMenuFlyoutItem
            {
                Text = ThinkingLabel(level),
                GroupName = "thinking",
                IsChecked = _store.SelectedThinkingLevel == level,
            };
            item.Click += (_, _) => _store.SelectThinkingLevel(level);
            thinkMenu.Items.Add(item);
        }
        ThinkingDropDown.Flyout = thinkMenu;
        ThinkingDropDownText.Text = ThinkingLabel(_store.SelectedThinkingLevel);

    }

    private void UpdateComposerControlStates()
    {
        var streaming = _store.IsStreaming;
        AgentDropDown.IsEnabled = !streaming;
        ModelDropDown.IsEnabled = !streaming;
        ThinkingDropDown.IsEnabled = !streaming;
    }

    // MARK: - Messages

    private void RenderMessages()
    {
        MessagePanel.Children.Clear();
        _bubbleBodies.Clear();
        _bubbleThinkingText.Clear();
        _bubbleRenderedContent.Clear();
        _bubbleRenderedStreaming.Clear();
        _bubbleCitationCount.Clear();
        _bubbleRing.Clear();
        _bubbleVisibleContent.Clear();
        _lastStreamingId = null;
        var messages = _store.Messages;
        if (messages.Count == 0)
        {
            MessagePanel.Children.Add(BuildEmptyState());
            return;
        }

        // Group consecutive tool messages like macOS (B5): collapse runs of tools into a summary row.
        var i = 0;
        while (i < messages.Count)
        {
            var m = messages[i];
            if (m.Role == MessageRole.Tool)
            {
                var run = new List<CopilotMessage>();
                while (i < messages.Count && messages[i].Role == MessageRole.Tool)
                {
                    run.Add(messages[i]);
                    i++;
                }
                if (run.Count >= 2)
                {
                    MessagePanel.Children.Add(BuildToolGroup(run));
                }
                else
                {
                    foreach (var t in run) MessagePanel.Children.Add(BuildToolRow(t));
                }
                continue;
            }
            MessagePanel.Children.Add(m.Role == MessageRole.User ? BuildUserRow(m) : BuildAssistantRow(m));
            i++;
        }

        MessageScroller.UpdateLayout();
        if (_stickToBottom)
        {
            MessageScroller.ChangeView(null, MessageScroller.ScrollableHeight, null, disableAnimation: false);
        }
    }

    private bool _stickToBottom = true;

    /// <summary>
    /// Track whether the reader is at the bottom. When they scroll up to read history we stop
    /// yanking them back down on every stream tick (ChatGPT / Claude / Win11 Terminal habit),
    /// and offer a floating "jump to bottom" pill instead.
    /// </summary>
    private bool _loadingOlder;

    private void MessageScroller_ViewChanged(object? sender, ScrollViewerViewChangedEventArgs e)
    {
        var atBottom = MessageScroller.ScrollableHeight - MessageScroller.VerticalOffset <= 48;
        _stickToBottom = atBottom;
        // Show the floating pill whenever the reader is not at the latest message
        // (browsing history, streaming or idle) — same affordance as Win11 Terminal / Teams.
        ScrollToBottomButton.Visibility = atBottom || MessageScroller.ScrollableHeight <= 48
            ? Visibility.Collapsed
            : Visibility.Visible;

        // Reaching the top pulls the previous page of history (same as the web client).
        if (MessageScroller.VerticalOffset <= 8
            && _store != null
            && _store.ActiveSessionId != null
            && _store.HasMoreHistory
            && !_store.IsLoadingHistory
            && !_loadingOlder)
        {
            _loadingOlder = true;
            _ = LoadOlderAsync();
        }
    }

    private async Task LoadOlderAsync()
    {
        try
        {
            await _store.LoadOlderHistoryAsync();
        }
        catch (Exception)
        {
        }
        finally
        {
            _loadingOlder = false;
        }
    }

    private void ScrollToBottomButton_Click(object sender, RoutedEventArgs e)
    {
        _stickToBottom = true;
        ScrollToBottomButton.Visibility = Visibility.Collapsed;
        MessageScroller.ChangeView(null, MessageScroller.ScrollableHeight, null, disableAnimation: false);
    }

    /// <summary>Win11 feel: smooth scroll-to-bottom with built-in composition animation.</summary>
    private void ScrollToBottom(bool animate)
    {
        if (MessageScroller.ScrollableHeight <= 0) return;
        MessageScroller.ChangeView(null, MessageScroller.ScrollableHeight, null, disableAnimation: !animate);
    }

    /// <summary>
    /// Streaming fast path (33ms coalesced): patch only the streaming bubble's markdown text
    /// (plus thinking text) and scroll to bottom, instead of clearing and rebuilding the whole
    /// transcript. Falls back to a full render when the bubble is not in the map (new turn,
    /// completed turn, or first tick after session switch).
    /// </summary>
    private void PatchStreamingBubble()
    {
        CopilotMessage? streaming = null;
        for (var i = _store.Messages.Count - 1; i >= 0; i--)
        {
            var m = _store.Messages[i];
            if (m.Role == MessageRole.Assistant && m.Streaming) { streaming = m; break; }
        }
        if (streaming == null)
        {
            if (_lastStreamingId != null) RenderMessages();
            return;
        }
        if (_lastStreamingId != streaming.Id)
        {
            // New turn: full render once, then fast-path the rest.
            _lastStreamingId = streaming.Id;
            RenderMessages();
            return;
        }
        if (!_bubbleBodies.TryGetValue(streaming.Id, out var body))
        {
            RenderMessages();
            return;
        }

        // Thinking text (cheap single-property set).
        if (_bubbleThinkingText.TryGetValue(streaming.Id, out var thinkText)
            && thinkText.Text != streaming.Thinking)
        {
            thinkText.Text = streaming.Thinking;
        }

        // Smooth pacing (PIT-007): reveal a prefix that chases the full text in
        // ~30Hz steps instead of dumping a whole SSE burst into the Markdown
        // parser at once. Same pure function as frontend smooth-stream.ts.
        var full = streaming.Content;
        var shown = _bubbleVisibleContent.TryGetValue(streaming.Id, out var s0) ? s0 : "";
        if (shown.Length > full.Length || !full.StartsWith(shown, StringComparison.Ordinal))
        {
            // Snapshot rewrote the text: never show a non-prefix.
            shown = "";
        }
        var visible = SmoothStream.NextVisible(full, shown);
        _bubbleVisibleContent[streaming.Id] = visible;

        var rendered = _bubbleRenderedContent.TryGetValue(streaming.Id, out var rc) ? rc : "";
        if (rendered != visible
            || (_bubbleCitationCount.TryGetValue(streaming.Id, out var cc) && cc != streaming.Citations.Count))
        {
            if (string.IsNullOrEmpty(visible))
            {
                // Still empty: keep the spinner.
            }
            else
            {
                body.Children.Clear();
                body.Children.Add(BuildMarkdownContent(visible, streaming.Citations, streaming.Streaming));
                _bubbleRenderedContent[streaming.Id] = visible;
                _bubbleCitationCount[streaming.Id] = streaming.Citations.Count;
            }
            // Content arrived → hide the initial spinner.
            if (_bubbleRing.TryGetValue(streaming.Id, out var ring) && ring.Visibility == Visibility.Visible)
            {
                ring.Visibility = Visibility.Collapsed;
            }
        }

        EnsureSmoothTimer(visible.Length < full.Length && streaming.Streaming);

        if (_stickToBottom)
        {
            MessageScroller.ChangeView(null, MessageScroller.ScrollableHeight, null, disableAnimation: true);
        }
        else
        {
            ScrollToBottomButton.Visibility = Visibility.Visible;
        }
    }

    /// <summary>
    /// 33ms catch-up ticker: keeps draining the smooth-stream backlog even when
    /// the network goes quiet between deltas (store ticks only fire on arrivals).
    /// </summary>
    private void EnsureSmoothTimer(bool needed)
    {
        if (needed)
        {
            if (_smoothTimer == null)
            {
                _smoothTimer = DispatcherQueue.CreateTimer();
                _smoothTimer.Interval = TimeSpan.FromMilliseconds(33);
                _smoothTimer.IsRepeating = true;
                _smoothTimer.Tick += (_, _) =>
                {
                    if (_store.IsStreaming)
                    {
                        PatchStreamingBubble();
                    }
                    else
                    {
                        _smoothTimer?.Stop();
                    }
                };
            }
            if (!_smoothTimer.IsRunning) _smoothTimer.Start();
        }
        else
        {
            _smoothTimer?.Stop();
        }
    }

    private FrameworkElement BuildEmptyState()
    {
        var panel = new StackPanel
        {
            Spacing = 12,
            HorizontalAlignment = HorizontalAlignment.Center,
            Padding = new Thickness(24, 60, 24, 24),
        };
        panel.Children.Add(new Image
        {
            Source = new Microsoft.UI.Xaml.Media.Imaging.BitmapImage(new Uri("ms-appx:///Assets/FachuanMark.png")),
            Width = 48,
            Height = 48,
            HorizontalAlignment = HorizontalAlignment.Center,
        });
        panel.Children.Add(new TextBlock
        {
            Text = "你好，我是法穿 Bot",
            FontSize = 18,
            FontWeight = FontWeights.SemiBold,
            Foreground = Res("FachuanForeground"),
            HorizontalAlignment = HorizontalAlignment.Center,
        });
        panel.Children.Add(new TextBlock
        {
            Text = "可以帮你检索合同、案件材料，或起草文书。",
            FontSize = 12,
            Foreground = Res("FachuanMutedForeground"),
            HorizontalAlignment = HorizontalAlignment.Center,
            TextWrapping = TextWrapping.Wrap,
        });

        var cards = new (string Icon, string Label, string Prompt)[]
        {
            ("\uE7C3", "今日待跟进", "我今天有哪些需要跟进的事项？"),
            ("\uE787", "到期期限", "近两周有哪些到期的期限？按紧急程度排一下。"),
        };
        var grid = new Grid { MaxWidth = 420, Margin = new Thickness(0, 8, 0, 0) };
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(12) });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        for (var idx = 0; idx < cards.Length; idx++)
        {
            var card = cards[idx];
            var btn = new Button
            {
                HorizontalAlignment = HorizontalAlignment.Stretch,
                HorizontalContentAlignment = HorizontalAlignment.Left,
                Padding = new Thickness(12, 8, 12, 8),
                Background = Res("FachuanCard"),
                BorderBrush = Res("FachuanBorder"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(12),
                Content = BuildQuickCardContent(card.Icon, card.Label),
            };
            btn.Click += (_, _) =>
            {
                ComposerBox.Text = card.Prompt;
                ComposerBox.Focus(FocusState.Programmatic);
            };
            Grid.SetColumn(btn, idx * 2);
            grid.Children.Add(btn);
        }
        panel.Children.Add(grid);

        var newBtn = new Button
        {
            Content = "新建会话",
            HorizontalAlignment = HorizontalAlignment.Center,
            Style = (Style)Application.Current.Resources["AccentButtonStyle"],
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(16, 6, 16, 6),
            Margin = new Thickness(0, 4, 0, 0),
        };
        newBtn.Click += async (_, _) => await _store.CreateSessionAsync("", null, SessionScope.Chat());
        panel.Children.Add(newBtn);
        return panel;
    }

    private FrameworkElement BuildQuickCardContent(string icon, string label)
    {
        var sp = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 8 };
        sp.Children.Add(new FontIcon { Glyph = icon, FontSize = 14, Foreground = Res("FachuanForeground"), VerticalAlignment = VerticalAlignment.Center });
        sp.Children.Add(new TextBlock { Text = label, FontSize = 12, Foreground = Res("FachuanForeground"), VerticalAlignment = VerticalAlignment.Center });
        return sp;
    }

    private FrameworkElement BuildUserRow(CopilotMessage m)
    {
        var outer = new Grid { HorizontalAlignment = HorizontalAlignment.Right, MaxWidth = 640 };
        outer.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        outer.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });

        var col = new StackPanel { Spacing = 4, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 0, 8, 0) };
        Grid.SetColumn(col, 0);

        // Context chips
        if (m.BizHint is { } biz)
        {
            col.Children.Add(BuildChip($"{(biz.Kind == "case" ? "本案" : "本委托")} · {biz.Title} #{biz.RefId}", clear: false, alignRight: true));
        }
        if (!string.IsNullOrEmpty(m.PageHint))
        {
            col.Children.Add(BuildIconChip("\uE707", m.PageHint!, alignRight: true));
        }
        if (m.Quote is { } quote && !string.IsNullOrEmpty(quote.Text))
        {
            col.Children.Add(new Border
            {
                Background = Res("FachuanCard"),
                BorderBrush = Res("FachuanBorder"),
                BorderThickness = new Thickness(1),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 4, 8, 4),
                MaxWidth = 320,
                HorizontalAlignment = HorizontalAlignment.Right,
                Child = new TextBlock
                {
                    Text = $"“{quote.Text}”",
                    FontSize = 11,
                    Foreground = Res("FachuanMutedForeground"),
                    TextWrapping = TextWrapping.Wrap,
                    MaxLines = 2,
                    TextTrimming = TextTrimming.CharacterEllipsis,
                },
            });
        }
        foreach (var r in m.Refs)
        {
            col.Children.Add(BuildIconChip(r.IsFolder ? "\uE8B7" : "\uE7C3", r.Name, alignRight: true));
        }
        foreach (var a in m.AttachmentNames)
        {
            col.Children.Add(BuildIconChip("\uE723", a, alignRight: true));
        }

        if (!string.IsNullOrWhiteSpace(m.Content))
        {
            var bubble = new Border
            {
                Background = Res("FachuanPrimary"),
                CornerRadius = new CornerRadius(12, 12, 4, 12),
                Padding = new Thickness(12, 8, 12, 8),
                HorizontalAlignment = HorizontalAlignment.Right,
            };
            var text = new TextBlock
            {
                Text = m.Content,
                FontSize = 13,
                Foreground = Res("FachuanPrimaryForeground"),
                TextWrapping = TextWrapping.Wrap,
                IsTextSelectionEnabled = true,
            };
            bubble.Child = text;
            col.Children.Add(bubble);
        }

        // Time
        col.Children.Add(new TextBlock
        {
            Text = TimeText.Clock(DateTime.Now),
            FontSize = 10,
            Foreground = Res("FachuanMutedForeground"),
            HorizontalAlignment = HorizontalAlignment.Right,
        });

        outer.Children.Add(col);

        // Avatar
        var avatar = new Border
        {
            Width = 24,
            Height = 24,
            CornerRadius = new CornerRadius(12),
            Background = Res("FachuanMuted"),
            BorderBrush = Res("FachuanBorder"),
            BorderThickness = new Thickness(1),
            VerticalAlignment = VerticalAlignment.Bottom,
            Child = new TextBlock
            {
                Text = Initial(_user?.RealName ?? _user?.Username),
                FontSize = 10,
                Foreground = Res("FachuanMutedForeground"),
                HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center,
            },
        };
        Grid.SetColumn(avatar, 1);
        outer.Children.Add(avatar);
        return outer;
    }

    private FrameworkElement BuildIconChip(string glyph, string text, bool alignRight)
    {
        return new Border
        {
            Background = Res("FachuanCard"),
            BorderBrush = Res("FachuanBorder"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(6),
            Padding = new Thickness(6, 2, 6, 2),
            HorizontalAlignment = alignRight ? HorizontalAlignment.Right : HorizontalAlignment.Left,
            Child = new StackPanel
            {
                Orientation = Orientation.Horizontal,
                Spacing = 4,
                Children =
                {
                    new FontIcon { Glyph = glyph, FontSize = 10, Foreground = Res("FachuanMutedForeground"), VerticalAlignment = VerticalAlignment.Center },
                    new TextBlock
                    {
                        Text = text,
                        FontSize = 10,
                        Foreground = Res("FachuanMutedForeground"),
                        MaxLines = 1,
                        TextTrimming = TextTrimming.CharacterEllipsis,
                        MaxWidth = 260,
                        VerticalAlignment = VerticalAlignment.Center,
                    },
                },
            },
        };
    }

    private FrameworkElement BuildChip(string text, bool clear, bool alignRight)
    {
        return new Border
        {
            Background = Res("FachuanCard"),
            BorderBrush = Res("FachuanBorder"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(6),
            Padding = new Thickness(6, 2, 6, 2),
            HorizontalAlignment = alignRight ? HorizontalAlignment.Right : HorizontalAlignment.Left,
            Child = new TextBlock
            {
                Text = text,
                FontSize = 10,
                Foreground = Res("FachuanMutedForeground"),
                MaxLines = 1,
                TextTrimming = TextTrimming.CharacterEllipsis,
                MaxWidth = 280,
            },
        };
    }

    private FrameworkElement BuildAssistantRow(CopilotMessage m)
    {
        var outer = new Grid { HorizontalAlignment = HorizontalAlignment.Left, MaxWidth = 780 };
        outer.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        outer.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

        var orb = new Image
        {
            Source = new Microsoft.UI.Xaml.Media.Imaging.BitmapImage(new Uri("ms-appx:///Assets/FachuanMark.png")),
            Width = 24,
            Height = 24,
            VerticalAlignment = VerticalAlignment.Top,
            Margin = new Thickness(0, 1, 8, 0),
        };
        Grid.SetColumn(orb, 0);
        outer.Children.Add(orb);

        var col = new StackPanel { Spacing = 6 };
        Grid.SetColumn(col, 1);

        if (!string.IsNullOrEmpty(m.Model))
        {
            col.Children.Add(new TextBlock { Text = m.Model, FontSize = 10, Foreground = Res("FachuanMutedForeground") });
        }

        // Thinking expander
        if (!string.IsNullOrEmpty(m.Thinking) || (m.Streaming && m.ThinkingDone == false && m.Thinking.Length == 0))
        {
            var thinkBody = new TextBlock
            {
                Text = m.Thinking,
                FontSize = 12,
                Foreground = Res("FachuanMutedForeground"),
                TextWrapping = TextWrapping.Wrap,
                IsTextSelectionEnabled = true,
                Padding = new Thickness(0, 4, 0, 0),
            };
            var exp = new Expander
            {
                IsExpanded = !m.ThinkingDone,
                HorizontalAlignment = HorizontalAlignment.Stretch,
                Padding = new Thickness(0),
                Header = new TextBlock
                {
                    Text = m.ThinkingDone ? "思考过程" : "正在思考…",
                    FontSize = 11,
                    Foreground = Res("FachuanMutedForeground"),
                },
                Content = thinkBody,
            };
            col.Children.Add(exp);
            if (m.Streaming) _bubbleThinkingText[m.Id] = thinkBody;
        }

        // Body container is stable for the whole streaming turn: PatchStreamingBubble
        // swaps only its child instead of rebuilding the transcript.
        var bodyPanel = new StackPanel { Spacing = 6 };
        ProgressRing? leadRing = null;
        if (!string.IsNullOrEmpty(m.Content))
        {
            bodyPanel.Children.Add(BuildMarkdownContent(m.Content, m.Citations, m.Streaming));
            _bubbleRenderedContent[m.Id] = m.Content;
            _bubbleVisibleContent[m.Id] = m.Content;
            _bubbleCitationCount[m.Id] = m.Citations.Count;
        }
        else if (m.Streaming)
        {
            leadRing = new ProgressRing
            {
                IsActive = true,
                Width = 16,
                Height = 16,
                HorizontalAlignment = HorizontalAlignment.Left,
                Margin = new Thickness(0, 4, 0, 4),
            };
            bodyPanel.Children.Add(leadRing);
        }
        col.Children.Add(bodyPanel);
        if (m.Streaming)
        {
            _bubbleBodies[m.Id] = bodyPanel;
            _bubbleRenderedStreaming[m.Id] = true;
            if (leadRing != null) _bubbleRing[m.Id] = leadRing;
        }

        if (m.Failed)
        {
            col.Children.Add(StatusBadge("本轮未完成", "FachuanRedBg", "FachuanRedFg"));
        }
        if (m.Truncated)
        {
            col.Children.Add(StatusBadge("回答已中断", "FachuanYellowBg", "FachuanYellowFg"));
        }
        if (!string.IsNullOrEmpty(m.FinishReason) && m.FinishReason is not "ok")
        {
            col.Children.Add(StatusBadge(m.FinishReason == "cancelled" ? "已取消" : m.FinishReason!, "FachuanYellowBg", "FachuanYellowFg"));
        }

        if (m.Citations.Count > 0)
        {
            col.Children.Add(BuildCitationsRow(m));
        }

        if (!m.Streaming && (!string.IsNullOrEmpty(m.Content) || m.ServerId != null))
        {
            col.Children.Add(BuildActionRow(m));
        }

        outer.Children.Add(col);
        return outer;
    }

    private FrameworkElement StatusBadge(string text, string bgKey, string fgKey)
    {
        return new Border
        {
            Background = Res(bgKey),
            CornerRadius = new CornerRadius(999),
            Padding = new Thickness(8, 2, 8, 2),
            HorizontalAlignment = HorizontalAlignment.Left,
            Child = new TextBlock { Text = text, FontSize = 10, Foreground = Res(fgKey) },
        };
    }

    /// <summary>Block-level Markdown renderer mirroring macOS MarkdownContentView.</summary>
    private FrameworkElement BuildMarkdownContent(string text, List<Citation> citations, bool streaming)
    {
        var known = citations.Where(c => c.CiteNo > 0).Select(c => c.CiteNo).ToHashSet();
        var blocks = MarkdownParser.Parse(text, streaming);
        var panel = new StackPanel { Spacing = 10 };

        foreach (var block in blocks)
        {
            switch (block)
            {
                case MarkdownBlock.Heading h:
                {
                    var size = h.Level <= 1 ? 21 : h.Level == 2 ? 18 : h.Level == 3 ? 16 : 14;
                    var tb = new RichTextBlock
                    {
                        FontSize = size,
                        FontWeight = h.Level <= 2 ? FontWeights.SemiBold : FontWeights.Normal,
                        Foreground = Res("FachuanForeground"),
                        IsTextSelectionEnabled = true,
                        TextWrapping = TextWrapping.Wrap,
                    };
                    AddInlineSpans(tb, h.Text, known, null);
                    panel.Children.Add(tb);
                    break;
                }
                case MarkdownBlock.Paragraph p:
                {
                    var tb = new RichTextBlock
                    {
                        FontSize = 13,
                        Foreground = Res("FachuanForeground"),
                        IsTextSelectionEnabled = true,
                        TextWrapping = TextWrapping.Wrap,
                        LineHeight = 21,
                    };
                    AddInlineSpans(tb, p.Text, known, null);
                    panel.Children.Add(tb);
                    break;
                }
                case MarkdownBlock.Code c:
                    panel.Children.Add(BuildCodeBlock(c));
                    break;
                case MarkdownBlock.Table t:
                    panel.Children.Add(BuildTable(t));
                    break;
                case MarkdownBlock.Bullet b:
                {
                    var list = new StackPanel { Spacing = 4 };
                    foreach (var item in b.Items)
                    {
                        list.Children.Add(BuildListItem("•", item, known, null));
                    }
                    panel.Children.Add(list);
                    break;
                }
                case MarkdownBlock.Numbered n:
                {
                    var list = new StackPanel { Spacing = 4 };
                    var idx = 1;
                    foreach (var item in n.Items)
                    {
                        list.Children.Add(BuildListItem($"{idx}.", item, known, null));
                        idx++;
                    }
                    panel.Children.Add(list);
                    break;
                }
                case MarkdownBlock.Quote q:
                {
                    var border = new Border
                    {
                        BorderBrush = Res("FachuanBorder"),
                        BorderThickness = new Thickness(3, 0, 0, 0),
                        Padding = new Thickness(10, 2, 0, 2),
                    };
                    var tb = new RichTextBlock
                    {
                        FontSize = 13,
                        Foreground = Res("FachuanMutedForeground"),
                        IsTextSelectionEnabled = true,
                        TextWrapping = TextWrapping.Wrap,
                    };
                    AddInlineSpans(tb, q.Text, known, null);
                    border.Child = tb;
                    panel.Children.Add(border);
                    break;
                }
                case MarkdownBlock.Divider:
                    panel.Children.Add(new Rectangle
                    {
                        Height = 1,
                        Fill = Res("FachuanBorder"),
                        Margin = new Thickness(0, 4, 0, 4),
                    });
                    break;
            }
        }
        return panel;
    }

    private FrameworkElement BuildListItem(string marker, string item, HashSet<int> known, Action<int>? onCite)
    {
        var grid = new Grid();
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        var markerTb = new TextBlock
        {
            Text = marker,
            FontSize = 13,
            Foreground = Res("FachuanMutedForeground"),
            Margin = new Thickness(0, 0, 8, 0),
            VerticalAlignment = VerticalAlignment.Top,
        };
        Grid.SetColumn(markerTb, 0);
        grid.Children.Add(markerTb);
        var tb = new RichTextBlock
        {
            FontSize = 13,
            Foreground = Res("FachuanForeground"),
            IsTextSelectionEnabled = true,
            TextWrapping = TextWrapping.Wrap,
            LineHeight = 21,
        };
        AddInlineSpans(tb, item, known, onCite);
        Grid.SetColumn(tb, 1);
        grid.Children.Add(tb);
        return grid;
    }

    private void AddInlineSpans(RichTextBlock target, string source, HashSet<int> known, Action<int>? onCite)
    {
        var spans = MarkdownInline.Parse(source, known);
        var para = new Paragraph();
        foreach (var span in spans)
        {
            switch (span.Style)
            {
                case InlineStyle.Bold:
                {
                    var run = new Run { Text = span.Text, FontWeight = FontWeights.Bold };
                    para.Inlines.Add(run);
                    break;
                }
                case InlineStyle.Italic:
                {
                    var run = new Run { Text = span.Text, FontStyle = FontStyle.Italic };
                    para.Inlines.Add(run);
                    break;
                }
                case InlineStyle.BoldItalic:
                {
                    var run = new Run { Text = span.Text, FontWeight = FontWeights.Bold, FontStyle = FontStyle.Italic };
                    para.Inlines.Add(run);
                    break;
                }
                case InlineStyle.Code:
                {
                    // Frontend copilot.css `.copilot-md code`: no red — inherited foreground
                    // in the monospace family on a subtle secondary background. Keep it
                    // neutral so dark mode doesn't glow coral on every identifier.
                    var run = new Run
                    {
                        Text = span.Text,
                        FontFamily = (FontFamily)Application.Current.Resources["FachuanMono"],
                        FontSize = 12,
                        Foreground = Res("FachuanForeground"),
                    };
                    para.Inlines.Add(run);
                    break;
                }
                case InlineStyle.Strike:
                {
                    para.Inlines.Add(new Run { Text = span.Text });
                    break;
                }
                case InlineStyle.Link:
                {
                    var link = new Hyperlink { NavigateUri = Uri.TryCreate(span.Href, UriKind.Absolute, out var u) ? u : null };
                    link.Inlines.Add(new Run { Text = span.Text });
                    para.Inlines.Add(link);
                    break;
                }
                case InlineStyle.Citation:
                {
                    var citeNo = span.CiteNo ?? 0;
                    var hyperlink = new Hyperlink { Foreground = Res("FachuanBlueFg") };
                    hyperlink.Inlines.Add(new Run { Text = span.Text });
                    hyperlink.Click += (_, _) => onCite?.Invoke(citeNo);
                    if (onCite == null)
                    {
                        // Default: no popover; keep as colored text via Run.
                        var colorRun = new Run { Text = span.Text, Foreground = Res("FachuanBlueFg"), FontWeight = FontWeights.SemiBold };
                        para.Inlines.Add(colorRun);
                    }
                    else
                    {
                        para.Inlines.Add(hyperlink);
                    }
                    break;
                }
                default:
                    para.Inlines.Add(new Run { Text = span.Text });
                    break;
            }
        }
        target.Blocks.Add(para);
    }

    private FrameworkElement BuildCodeBlock(MarkdownBlock.Code code)
    {
        var dock = new StackPanel { Spacing = 6 };
        var headerRow = new Grid();
        headerRow.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        headerRow.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        if (!string.IsNullOrEmpty(code.Language))
        {
            headerRow.Children.Add(new TextBlock
            {
                Text = code.Language,
                FontSize = 10,
                Foreground = Res("FachuanMutedForeground"),
                VerticalAlignment = VerticalAlignment.Center,
            });
        }
        var copy = new Button
        {
            Content = "复制",
            FontSize = 10,
            Padding = new Thickness(6, 2, 6, 2),
            Background = new SolidColorBrush(Colors.Transparent),
            BorderThickness = new Thickness(0),
            Foreground = Res("FachuanMutedForeground"),
        };
        copy.Click += (_, _) => CopyText(code.Text);
        Grid.SetColumn(copy, 1);
        headerRow.Children.Add(copy);
        dock.Children.Add(headerRow);

        dock.Children.Add(new Border
        {
            Background = Res("FachuanMuted"),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(10, 8, 10, 8),
            Child = new ScrollViewer
            {
                HorizontalScrollBarVisibility = ScrollBarVisibility.Auto,
                VerticalScrollBarVisibility = ScrollBarVisibility.Disabled,
                Content = new TextBlock
                {
                    Text = code.Text,
                    FontFamily = (FontFamily)Application.Current.Resources["FachuanMono"],
                    FontSize = 12,
                    Foreground = Res("FachuanForeground"),
                    IsTextSelectionEnabled = true,
                },
            },
        });
        return dock;
    }

    private FrameworkElement BuildTable(MarkdownBlock.Table table)
    {
        var border = new Border
        {
            BorderBrush = Res("FachuanBorder"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(0),
            HorizontalAlignment = HorizontalAlignment.Left,
        };
        var grid = new Grid();
        var columns = Math.Max(table.Header.Count, table.Rows.Count == 0 ? 0 : table.Rows.Max(r => r.Count));
        if (columns == 0) columns = 1;
        for (var c = 0; c < columns; c++)
        {
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        }
        var rowIndex = 0;
        void AddRow(IReadOnlyList<string> cells, bool header)
        {
            grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            for (var c = 0; c < columns; c++)
            {
                var text = c < cells.Count ? cells[c] : "";
                var cellBorder = new Border
                {
                    Padding = new Thickness(10, 6, 10, 6),
                    BorderBrush = Res("FachuanBorder"),
                    BorderThickness = new Thickness(0, 0, c < columns - 1 ? 1 : 0, 1),
                    Child = new TextBlock
                    {
                        Text = text,
                        FontSize = 12,
                        FontWeight = header ? FontWeights.SemiBold : FontWeights.Normal,
                        Foreground = Res("FachuanForeground"),
                        TextWrapping = TextWrapping.Wrap,
                        MaxWidth = 280,
                        IsTextSelectionEnabled = true,
                    },
                };
                Grid.SetRow(cellBorder, rowIndex);
                Grid.SetColumn(cellBorder, c);
                grid.Children.Add(cellBorder);
            }
            rowIndex++;
        }
        AddRow(table.Header, true);
        foreach (var row in table.Rows) AddRow(row, false);
        border.Child = grid;
        return border;
    }

    private void CopyText(string text)
    {
        try
        {
            var dp = new Windows.ApplicationModel.DataTransfer.DataPackage();
            dp.SetText(text);
            Windows.ApplicationModel.DataTransfer.Clipboard.SetContent(dp);
        }
        catch (Exception)
        {
            // clipboard is best-effort
        }
    }

    private FrameworkElement BuildCitationsRow(CopilotMessage m)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 4 };
        foreach (var c in m.Citations)
        {
            var btn = new Button
            {
                Padding = new Thickness(6, 2, 6, 2),
                Background = Res("FachuanMuted"),
                BorderThickness = new Thickness(0),
                CornerRadius = new CornerRadius(4),
                Content = new StackPanel
                {
                    Orientation = Orientation.Horizontal,
                    Spacing = 3,
                    Children =
                    {
                        new TextBlock { Text = $"K{c.CiteNo}", FontSize = 10, Foreground = Res("FachuanMutedForeground") },
                        new TextBlock { Text = CitationView.DisplayName(c), FontSize = 10, Foreground = Res("FachuanForeground"), MaxLines = 1, TextTrimming = TextTrimming.CharacterEllipsis, MaxWidth = 200 },
                    },
                },
            };
            btn.Click += async (_, _) => await ShowCitationDialogAsync(c);
            row.Children.Add(btn);
        }
        return row;
    }

    private async Task ShowCitationDialogAsync(Citation c)
    {
        var panel = new StackPanel { Spacing = 8 };
        panel.Children.Add(new TextBlock { Text = $"{CitationView.KindLabel(c.Kind)} · {CitationView.DisplayName(c)}", FontWeight = FontWeights.SemiBold, TextWrapping = TextWrapping.Wrap });
        panel.Children.Add(new TextBlock { Text = CitationView.LocationNote(c.Page, c.Clause, c.Kind), FontSize = 12, Foreground = Res("FachuanMutedForeground") });
        if (!string.IsNullOrEmpty(c.Text))
        {
            panel.Children.Add(new Border
            {
                Background = Res("FachuanMuted"),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(10, 8, 10, 8),
                Child = new TextBlock { Text = c.Text, FontSize = 12, TextWrapping = TextWrapping.Wrap, IsTextSelectionEnabled = true, MaxHeight = 240 },
            });
        }
        var dialog = new ContentDialog
        {
            Title = $"来源 K{c.CiteNo}",
            Content = new ScrollViewer { Content = panel, MaxHeight = 360 },
            CloseButtonText = "关闭",
            XamlRoot = Content.XamlRoot,
        };
        await ShowDialogAsync(dialog);
    }

    private FrameworkElement BuildActionRow(CopilotMessage m)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 2, Margin = new Thickness(0, 2, 0, 0) };
        Button IconButton(string glyph, string tip, Action onClick, bool active = false)
        {
            var icon = new FontIcon
            {
                Glyph = glyph,
                FontSize = 13,
                Foreground = active ? Res("FachuanBlueFg") : Res("FachuanMutedForeground"),
            };
            var b = new Button
            {
                Content = icon,
                Background = new SolidColorBrush(Colors.Transparent),
                BorderThickness = new Thickness(0),
                Padding = new Thickness(7, 4, 7, 4),
                CornerRadius = new CornerRadius(4),
                MinWidth = 0,
                MinHeight = 0,
            };
            ToolTipService.SetToolTip(b, tip);
            b.Click += (_, _) => onClick();
            return b;
        }

        if (m.ServerId is { } sid)
        {
            var canRegenerate = m.FinishReason is null or "ok" or "degraded";
            if (canRegenerate)
            {
                row.Children.Add(IconButton("\uE72C", "重生成", () => _ = _store.RegenerateAsync(sid, "regenerate")));
            }
            var canContinue = m.Truncated || m.FinishReason is "cancelled" or "error";
            if (canContinue)
            {
                row.Children.Add(IconButton("\uE72A", "继续写", () => _ = _store.RegenerateAsync(sid, "continue")));
            }
        }
        if (!string.IsNullOrEmpty(m.Content))
        {
            row.Children.Add(IconButton("\uE8C8", "复制 Markdown", () =>
            {
                CopyText(m.Content);
            }));
            row.Children.Add(IconButton("\uE77F", "复制纯文本", () => CopyText(MarkdownInline.ToPlainText(m.Content))));
        }
        if (m.ServerId is { } rateId)
        {
            row.Children.Add(IconButton("\uE8E1", "赞", () => _ = _store.RateAsync(rateId, m.Rating == "up" ? "none" : "up"), m.Rating == "up"));
            row.Children.Add(IconButton("\uE8E0", "踩", () => _ = _store.RateAsync(rateId, m.Rating == "down" ? "none" : "down"), m.Rating == "down"));
        }
        row.Children.Add(new TextBlock
        {
            Text = TimeText.Clock(DateTime.Now),
            FontSize = 10,
            Foreground = Res("FachuanMutedForeground"),
            VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(4, 0, 0, 0),
        });
        return row;
    }

    // MARK: - Tool rows

    private FrameworkElement BuildToolRow(CopilotMessage m)
    {
        var state = ToolView.StateOf(m);
        var (stateText, tone) = ToolView.Label(state);
        var name = ToolView.ShortName(m.ToolName);
        var duration = ToolView.DurationText(m);
        var expanded = state is ToolState.Running or ToolState.Paused;

        var header = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6 };
        var chevron = new FontIcon { Glyph = expanded ? "\uE70D" : "\uE76C", FontSize = 10, Foreground = Res("FachuanMutedForeground"), VerticalAlignment = VerticalAlignment.Center };
        header.Children.Add(chevron);
        header.Children.Add(new FontIcon { Glyph = StateGlyph(state), FontSize = 12, VerticalAlignment = VerticalAlignment.Center, Foreground = ToneBrush(tone) });
        header.Children.Add(new TextBlock { Text = name, FontSize = 11, FontWeight = FontWeights.Medium, Foreground = Res("FachuanForeground"), VerticalAlignment = VerticalAlignment.Center, MaxWidth = 280, TextTrimming = TextTrimming.CharacterEllipsis });
        header.Children.Add(new TextBlock { Text = stateText, FontSize = 10, Foreground = ToneBrush(tone), VerticalAlignment = VerticalAlignment.Center });
        if (!string.IsNullOrEmpty(duration))
        {
            header.Children.Add(new TextBlock { Text = duration, FontSize = 10, Foreground = Res("FachuanMutedForeground"), VerticalAlignment = VerticalAlignment.Center });
        }

        var body = new StackPanel { Spacing = 6, Margin = new Thickness(16, 6, 0, 0), Visibility = expanded ? Visibility.Visible : Visibility.Collapsed };
        if (m.ToolArgs is { } args && args.ValueKind != JsonValueKind.Undefined && args.ValueKind != JsonValueKind.Null)
        {
            body.Children.Add(new TextBlock { Text = "入参", FontSize = 10, Foreground = Res("FachuanMutedForeground") });
            body.Children.Add(new Border
            {
                Background = Res("FachuanMuted"),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 6, 8, 6),
                Child = new TextBlock
                {
                    Text = ToolView.FormatArgs(args, 2000),
                    FontFamily = (FontFamily)Application.Current.Resources["FachuanMono"],
                    FontSize = 11,
                    TextWrapping = TextWrapping.Wrap,
                    IsTextSelectionEnabled = true,
                    Foreground = Res("FachuanForeground"),
                },
            });
        }
        if (!string.IsNullOrEmpty(m.Content))
        {
            body.Children.Add(new TextBlock { Text = "返回", FontSize = 10, Foreground = Res("FachuanMutedForeground") });
            body.Children.Add(new Border
            {
                Background = Res("FachuanMuted"),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 6, 8, 6),
                Child = new TextBlock
                {
                    Text = ToolView.TruncateContent(m.Content, 2000),
                    FontFamily = (FontFamily)Application.Current.Resources["FachuanMono"],
                    FontSize = 11,
                    TextWrapping = TextWrapping.Wrap,
                    IsTextSelectionEnabled = true,
                    Foreground = Res("FachuanForeground"),
                },
            });
        }

        var container = new Border
        {
            Background = Res("FachuanMuted"),
            BorderBrush = state == ToolState.Error ? Res("FachuanRed") : Res("FachuanBorder"),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(8),
            Padding = new Thickness(10, 8, 10, 8),
            HorizontalAlignment = HorizontalAlignment.Left,
            MaxWidth = 700,
        };
        var stack = new StackPanel();
        stack.Children.Add(header);
        stack.Children.Add(body);
        container.Child = stack;

        container.PointerPressed += (_, _) =>
        {
            expanded = !expanded;
            body.Visibility = expanded ? Visibility.Visible : Visibility.Collapsed;
            chevron.Glyph = expanded ? "\uE70D" : "\uE76C";
        };
        return container;
    }

    private static string StateGlyph(ToolState state) => state switch
    {
        ToolState.Preparing => "\uE9D5",   // Clock
        ToolState.Running => "\uE9D5",     // Clock (running)
        ToolState.Paused => "\uE769",      // Pause
        ToolState.Ok => "\uE73E",          // CheckMark
        ToolState.Error => "\uE711",       // Cancel
        ToolState.Stopped => "\uE71A",     // Stop
        _ => "\uE915",
    };

    private Brush ToneBrush(string tone) => tone switch
    {
        "ok" => Res("FachuanGreenFg"),
        "warn" => Res("FachuanYellowFg"),
        "error" => Res("FachuanRedFg"),
        _ => Res("FachuanMutedForeground"),
    };

    private FrameworkElement BuildToolGroup(List<CopilotMessage> run)
    {
        var ok = run.Count(m => ToolView.StateOf(m) == ToolState.Ok);
        var running = run.Count(m => ToolView.StateOf(m) is ToolState.Running or ToolState.Paused or ToolState.Preparing);
        var failed = run.Count(m => ToolView.StateOf(m) == ToolState.Error);
        var summary = running > 0
            ? $"正在调用 {run.Count} 个工具…"
            : failed > 0
                ? $"调用 {run.Count} 个工具，{failed} 个失败"
                : $"已完成 {run.Count} 个工具调用";

        var list = new StackPanel { Spacing = 6, Visibility = Visibility.Collapsed };
        foreach (var m in run) list.Children.Add(BuildToolRow(m));

        var panel = new StackPanel { Spacing = 6, HorizontalAlignment = HorizontalAlignment.Left, MaxWidth = 700 };
        var groupChevron = new FontIcon { Glyph = "\uE76C", FontSize = 10, Foreground = Res("FachuanMutedForeground"), VerticalAlignment = VerticalAlignment.Center };
        var groupLabel = new TextBlock { Text = summary, FontSize = 11, Foreground = Res("FachuanMutedForeground"), VerticalAlignment = VerticalAlignment.Center };
        var header = new Button
        {
            Content = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 6, Children = { groupChevron, groupLabel } },
            Background = new SolidColorBrush(Colors.Transparent),
            BorderThickness = new Thickness(0),
            Padding = new Thickness(2, 2, 2, 2),
        };
        var expanded = false;
        header.Click += (_, _) =>
        {
            expanded = !expanded;
            list.Visibility = expanded ? Visibility.Visible : Visibility.Collapsed;
            groupChevron.Glyph = expanded ? "\uE70D" : "\uE76C";
        };
        panel.Children.Add(header);
        panel.Children.Add(list);
        return panel;
    }

    // MARK: - Status / composer

    /// <summary>Win11 taskbar integration: spinner in the taskbar button while a turn is streaming.</summary>
    private void UpdateTaskbarProgress(bool streaming)
    {
        // Only flip when the state changes; ITaskbarList3 calls are cheap but this is
        // called from RenderStatus on every store event.
        if (streaming == _taskbarStreaming) return;
        _taskbarStreaming = streaming;
        TaskbarProgress.SetIndeterminate(this, streaming);
    }

    private bool _taskbarStreaming;

    private void RenderStatus()
    {
        StatusLabel.Text = _store.IsLoadingHistory
            ? "加载中…"
            : _store.IsCompacting ? "正在压缩上下文…" : "";
        var used = _store.ContextUsedTokens;
        var total = _store.ContextTotalTokens;
        ContextLabel.Text = used != null && total != null ? $"上下文 {used} / {total}" : "";
        var err = _store.LastError;
        ErrorBanner.Message = err ?? "";
        ErrorBanner.IsOpen = !string.IsNullOrEmpty(err);
        StreamingIndicator.Visibility = _store.IsStreaming ? Visibility.Visible : Visibility.Collapsed;
        UpdateTaskbarProgress(_store.IsStreaming);
        SendButton.Content = _store.IsStreaming ? "停止" : "发送";
        UpdateComposerControlStates();
        CompactButton.IsEnabled = !_store.IsStreaming && !_store.IsCompacting && !string.IsNullOrEmpty(_store.ActiveSessionId);
    }

    private async void ComposerBox_KeyDown(object sender, KeyRoutedEventArgs e)
    {
        if (e.Key == VirtualKey.Enter)
        {
            var ctrl = Microsoft.UI.Input.InputKeyboardSource.GetKeyStateForCurrentThread(VirtualKey.Control)
                .HasFlag(Windows.UI.Core.CoreVirtualKeyStates.Down);
            if (ctrl)
            {
                e.Handled = true;
                await SendFromComposerAsync();
            }
            // Plain Enter inserts a newline (PIT-006: never send on bare Enter).
        }
    }

    private void ComposerBox_TextChanged(object sender, TextChangedEventArgs e)
    {
        _store.SetDraftText(ComposerBox.Text);
    }

    private async void SendButton_Click(object sender, RoutedEventArgs e)
    {
        if (_store.IsStreaming)
        {
            await _store.StopAsync();
            return;
        }
        await SendFromComposerAsync();
    }

    private async Task SendFromComposerAsync()
    {
        var text = ComposerBox.Text;
        if (string.IsNullOrWhiteSpace(text) || _store.IsStreaming) return;
        if (_store.IsStreaming)
        {
            // Steer while streaming: queue for the next segment.
            var (ok, disposition) = await _store.SteerAsync(text);
            if (ok && disposition is "queued" or "follow_up")
            {
                ComposerBox.Text = "";
                StatusLabel.Text = "已加入本轮插话队列";
            }
            return;
        }
        ComposerBox.Text = "";
        var agents = _store.BuildAgentSpecs();
        await _store.SendAsync(text, agents);
    }

    private async void CompactButton_Click(object sender, RoutedEventArgs e)
    {
        await _store.CompactAsync();
    }

    // MARK: - Dialogs

    private async Task<ContentDialogResult> ShowDialogAsync(ContentDialog dialog)
    {
        if (_dialogOpen)
        {
            // One ContentDialog at a time in WinUI; skip collisions.
            return ContentDialogResult.None;
        }
        _dialogOpen = true;
        try
        {
            return await dialog.ShowAsync();
        }
        finally
        {
            _dialogOpen = false;
        }
    }

    private void RenderApprovals()
    {
        if (_store.Approvals.Count == 0 || _approvalDialogOpen) return;
        _ = ShowApprovalDialogAsync(_store.Approvals[0]);
    }

    private async Task ShowApprovalDialogAsync(PendingApproval approval)
    {
        _approvalDialogOpen = true;
        try
        {
            var argsText = ToolView.FormatArgs(approval.ToolArgs, 2000);
            var panel = new StackPanel { Spacing = 8 };
            panel.Children.Add(new TextBlock { Text = $"工具：{approval.ToolName}", FontWeight = FontWeights.SemiBold });
            if (!string.IsNullOrEmpty(approval.RiskLevel))
            {
                panel.Children.Add(new Border
                {
                    Background = Res("FachuanYellowBg"),
                    CornerRadius = new CornerRadius(999),
                    Padding = new Thickness(8, 2, 8, 2),
                    HorizontalAlignment = HorizontalAlignment.Left,
                    Child = new TextBlock { Text = $"风险级别：{approval.RiskLevel}", FontSize = 11, Foreground = Res("FachuanYellowFg") },
                });
            }
            if (!string.IsNullOrEmpty(approval.Message))
            {
                panel.Children.Add(new TextBlock { Text = approval.Message, TextWrapping = TextWrapping.Wrap });
            }
            panel.Children.Add(new Border
            {
                Background = Res("FachuanMuted"),
                CornerRadius = new CornerRadius(6),
                Padding = new Thickness(8, 6, 8, 6),
                Child = new TextBlock
                {
                    Text = argsText,
                    FontFamily = (FontFamily)Application.Current.Resources["FachuanMono"],
                    FontSize = 11,
                    TextWrapping = TextWrapping.Wrap,
                    IsTextSelectionEnabled = true,
                    MaxHeight = 200,
                },
            });
            var reasonBox = new TextBox { PlaceholderText = "拒绝理由（可选）" };
            panel.Children.Add(reasonBox);

            var dialog = new ContentDialog
            {
                Title = "需要你的审批",
                Content = new ScrollViewer { Content = panel, MaxHeight = 420 },
                PrimaryButtonText = approval.NeedsSecondConfirmation ? "同意（需二次确认）" : "同意",
                CloseButtonText = "拒绝",
                DefaultButton = ContentDialogButton.Primary,
                XamlRoot = Content.XamlRoot,
            };
            var result = await dialog.ShowAsync();
            var approved = result == ContentDialogResult.Primary;
            await _store.ApproveAsync(approval.ApprovalId, approved, approved ? null : reasonBox.Text);
        }
        finally
        {
            _approvalDialogOpen = false;
        }
    }

    private void RenderQuestions()
    {
        if (_store.Questions.Count == 0 || _questionDialogOpen) return;
        _ = ShowQuestionDialogAsync(_store.Questions[0]);
    }

    private async Task ShowQuestionDialogAsync(PendingQuestion pending)
    {
        _questionDialogOpen = true;
        try
        {
            var panel = new StackPanel { Spacing = 10 };
            var inputs = new List<(QuestionSpec Spec, RadioButtons? Radio, TextBox? FreeText)>();
            foreach (var spec in pending.Questions)
            {
                panel.Children.Add(new TextBlock { Text = spec.Question, TextWrapping = TextWrapping.Wrap, FontWeight = FontWeights.SemiBold });
                if (!string.IsNullOrEmpty(spec.Context))
                {
                    panel.Children.Add(new TextBlock { Text = spec.Context, TextWrapping = TextWrapping.Wrap, FontSize = 12, Foreground = Res("FachuanMutedForeground") });
                }
                RadioButtons? radio = null;
                if (spec.Options.Count > 0)
                {
                    radio = new RadioButtons { MaxColumns = 1 };
                    foreach (var option in spec.Options)
                    {
                        radio.Items.Add(OptionDisplay(option));
                    }
                    panel.Children.Add(radio);
                }
                TextBox? free = null;
                if (spec.AllowFreeform)
                {
                    free = new TextBox { PlaceholderText = "自由文本" };
                    panel.Children.Add(free);
                }
                inputs.Add((spec, radio, free));
            }

            var dialog = new ContentDialog
            {
                Title = "需要你回答",
                Content = new ScrollViewer { Content = panel, MaxHeight = 420 },
                PrimaryButtonText = "提交",
                CloseButtonText = "跳过",
                DefaultButton = ContentDialogButton.Primary,
                XamlRoot = Content.XamlRoot,
            };
            var result = await dialog.ShowAsync();
            if (result == ContentDialogResult.None) return;
            var skipped = result == ContentDialogResult.Secondary;
            var answers = new List<QuestionAnswerItem>();
            foreach (var (spec, radio, free) in inputs)
            {
                var item = new QuestionAnswerItem { Id = spec.Id };
                if (radio?.SelectedItem is string selected)
                {
                    var label = spec.Options.FirstOrDefault(o => OptionDisplay(o) == selected)?.Label ?? selected;
                    item.Selections.Add(label);
                }
                if (free != null && !string.IsNullOrWhiteSpace(free.Text)) item.Text = free.Text.Trim();
                answers.Add(item);
            }
            await _store.AnswerAsync(pending.QuestionId, answers, skipped);
        }
        finally
        {
            _questionDialogOpen = false;
        }
    }

    private static string OptionDisplay(QuestionOption option) =>
        string.IsNullOrEmpty(option.Description) ? option.Label : $"{option.Label} — {option.Description}";

    // MARK: - WebView2 bridge (unchanged contract)

    private async Task EnsureWebAsync()
    {
        if (_webInitialized) return;
        _webInitialized = true;
        try
        {
            var userDataDir = System.IO.Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "top.xlaw.fachuan", "webview2");
            Directory.CreateDirectory(userDataDir);
            var env = await CoreWebView2Environment.CreateWithOptionsAsync(null, userDataDir, null);
            await WebView.EnsureCoreWebView2Async(env);

            var core = WebView.CoreWebView2;
            core.Settings.IsStatusBarEnabled = false;
            core.WebMessageReceived += OnWebMessageReceived;
            core.NewWindowRequested += OnNewWindowRequested;
            core.NavigationStarting += OnNavigationStarting;

            await core.AddScriptToExecuteOnDocumentCreatedAsync(WebBridge.BootstrapScript(_apiBaseUrl));
            await PushTokensToWebAsync();
            _webReady = true;
            await NavigateWebAsync(_pendingWebUrl ?? _webUrl);
        }
        catch (Exception e)
        {
            WebErrorLabel.Text = $"WebView2 初始化失败：{e.Message}";
            WebErrorPanel.Visibility = Visibility.Visible;
        }
    }

    private async Task PushTokensToWebAsync()
    {
        if (WebView.CoreWebView2 == null) return;
        var tokens = await _auth.CurrentTokensAsync();
        if (tokens == null) return;
        var cookieManager = WebView.CoreWebView2.CookieManager;
        var webUri = new Uri(_webUrl);
        var domain = webUri.Host;
        var access = cookieManager.CreateCookie(WebBridge.AccessCookieName, tokens.Access, domain, "/");
        var refresh = cookieManager.CreateCookie(WebBridge.RefreshCookieName, tokens.Refresh, domain, "/");
        if (webUri.Scheme == "https") { access.IsSecure = true; refresh.IsSecure = true; }
        cookieManager.AddOrUpdateCookie(access);
        cookieManager.AddOrUpdateCookie(refresh);
    }

    private async Task NavigateWebAsync(string url)
    {
        if (!_webReady || WebView.CoreWebView2 == null)
        {
            _pendingWebUrl = url;
            return;
        }
        await PushTokensToWebAsync();
        WebView.CoreWebView2.Navigate(url);
    }

    private void OnNavigationStarting(CoreWebView2 sender, CoreWebView2NavigationStartingEventArgs args)
    {
        if (!IsAllowedWebUrl(args.Uri))
        {
            args.Cancel = true;
            try
            {
                _ = Launcher.LaunchUriAsync(new Uri(args.Uri));
            }
            catch (Exception)
            {
            }
        }
    }

    private bool IsAllowedWebUrl(string url)
    {
        if (!Uri.TryCreate(url, UriKind.Absolute, out var uri)) return false;
        if (uri.Scheme != "http" && uri.Scheme != "https") return false;
        if (!Uri.TryCreate(_webUrl, UriKind.Absolute, out var web)) return false;
        if (SameOrigin(uri, web)) return true;
        var isLoopback = web.Host is "127.0.0.1" or "localhost" or "::1";
        if (isLoopback && uri.Port == web.Port && uri.Scheme == web.Scheme && uri.Host is "127.0.0.1" or "localhost")
        {
            return true;
        }
        return false;
    }

    private static bool SameOrigin(Uri a, Uri b) =>
        a.Scheme == b.Scheme && a.Host == b.Host && a.Port == b.Port;

    private void OnNewWindowRequested(CoreWebView2 sender, CoreWebView2NewWindowRequestedEventArgs args)
    {
        args.Handled = true;
        try
        {
            _ = Launcher.LaunchUriAsync(new Uri(args.Uri));
        }
        catch (Exception)
        {
        }
    }

    private async void OnWebMessageReceived(CoreWebView2 sender, CoreWebView2WebMessageReceivedEventArgs args)
    {
        string raw;
        try
        {
            raw = args.WebMessageAsJson;
        }
        catch (Exception)
        {
            return;
        }
        await HandleWebMessageAsync(raw);
    }

    private async Task HandleWebMessageAsync(string rawJson)
    {
        JsonDocument doc;
        try
        {
            doc = JsonDocument.Parse(rawJson);
        }
        catch (JsonException)
        {
            return;
        }
        using (doc)
        {
            var root = doc.RootElement;
            if (root.ValueKind != JsonValueKind.Object) return;
            var type = root.TryGetProperty("type", out var t) && t.ValueKind == JsonValueKind.String ? t.GetString() : null;
            switch (type)
            {
                case "tokenUpdate":
                {
                    var access = root.TryGetProperty("access", out var a) && a.ValueKind == JsonValueKind.String ? a.GetString() : null;
                    var refresh = root.TryGetProperty("refresh", out var r) && r.ValueKind == JsonValueKind.String ? r.GetString() : null;
                    if (string.IsNullOrEmpty(access) || string.IsNullOrEmpty(refresh)) return;
                    await _auth.SaveTokensAsync(new TokenPair { Access = access!, Refresh = refresh! });
                    await PushTokensToWebAsync();
                    return;
                }
                case "logout":
                {
                    await _auth.LogoutAsync();
                    ShowLogin();
                    return;
                }
                case "refresh":
                {
                    var id = root.TryGetProperty("id", out var idEl)
                        ? (idEl.ValueKind == JsonValueKind.Number ? idEl.GetInt64().ToString() : idEl.GetString())
                        : null;
                    if (string.IsNullOrEmpty(id)) return;
                    string? payload = null;
                    try
                    {
                        var pair = await _auth.RefreshTokensAsync();
                        payload = JsonSerializer.Serialize(new { access = pair.Access, refresh = pair.Refresh });
                        await PushTokensToWebAsync();
                    }
                    catch (FachuanException)
                    {
                        payload = null;
                    }
                    if (WebView.CoreWebView2 != null)
                    {
                        var script = payload != null
                            ? $"window.__fachuanResolveRefresh({id}, {payload});"
                            : $"window.__fachuanResolveRefresh({id}, null);";
                        await WebView.CoreWebView2.ExecuteScriptAsync(script);
                    }
                    return;
                }
            }
        }
    }
}
